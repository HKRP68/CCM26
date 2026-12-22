"""Official match adapter around the shared Approach batting and bowling loop."""

from copy import deepcopy
from typing import TypedDict
from hashlib import sha256
import hmac
import random

from engine import match_random
from engine.approach_modifiers import BATTING_APPROACHES, BOWLING_APPROACHES
from services import bot_captain as captain, cipl_match as match, cipl_picks as picks, pitch_report
from services.match_state_store import A_INNINGS_BREAK
from services.event_studio_rules import FORMATS, evaluate
from services import event_studio_missions as missions


class EventMatchContext(TypedDict):
    event_id: int
    enrollment_id: int
    game_id: int
    fixture: str
    attempt: int
    revision: int
    squad_keys: list[str]
    track: str
    difficulty: str
    format: str
    deadline: str
    grace_until: str
    reward_tier: str
    statistics: str


def difficulty(config, mode):
    return config.get("difficulty") or ("hard_plus" if mode == "own_roster" else "hard")


def pin_difficulty(state, config, mode):
    level = difficulty(config, mode)
    state["bot_difficulty"] = "hard" if level == "hard_plus" else level
    state["event_ai_policy"] = "hard-plus-v1" if level == "hard_plus" else f"{level}-v1"


def rng_for(seed, label):
    material = hmac.digest(bytes.fromhex(seed), label.encode(), "sha256")
    return random.Random(int.from_bytes(material))


def fixture_conditions(config, seed):
    if not seed or not config.get("weather"):
        return None
    conditions = pitch_report.generate_conditions(config["pitch"], rng_for(seed, "conditions"), weather=config["weather"])
    conditions["timeline"] = []
    return conditions



def _engine_available(fmt, version, settings):
    spec = FORMATS.get(fmt)
    if not spec:
        return False
    if fmt == "ODI":
        from engine.realism import odi, odi_v2

        return (version in (spec["engine"], odi_v2.VERSION) and
                version == odi.settings({"odi_settings": settings})["version"])
    return version == spec["engine"]

def build_state(config, game_id, home, away, xis, seed, *, human=None, mode=None, batting=None,
                toss_winner=None, toss_decision=None, benches=None):
    spec = FORMATS.get(config["format"])
    if not _engine_available(config["format"], config["engine"], config.get("odi_settings")):
        raise RuntimeError("This match requires an unavailable engine version.")
    rng = rng_for(seed, "toss")
    first = batting or rng.choice((home, away))
    second = away if first == home else home
    teams = config["snapshot"]
    benches = benches or {}
    conditions = fixture_conditions(config, seed)
    with match_random.use(rng):
        state = match.build_cipl_state(
            game_id, spec["overs"], first, second, None, None, deepcopy(xis[first]), deepcopy(xis[second]),
            teams[first]["name"], teams[second]["name"], None, pitch_type=config["pitch"],
            stadium=config.get("venue") or None, conditions=conditions,
            bat_bench=deepcopy(benches.get(first)), bowl_bench=deepcopy(benches.get(second)),
            ball_format=config["format"], odi_settings=deepcopy(config.get("odi_settings")),
            rng_seed=seed)
        # The published crests, keyed by team name — the same string the summary
        # payload carries as inn1_team/inn2_team. A Live Event side has no
        # ChallengeTeam row and no owning manager, so the card pipeline has
        # nothing to look a crest up by unless the revision's own URL travels
        # with the match.
        state["event_crests"] = {
            teams[key]["name"]: teams[key].get("logo_url")
            for key in (home, away) if teams.get(key, {}).get("logo_url")}
        state.update(official_event=True, is_bot_match=True, bot_difficulty="hard",
                     event_engine_version=config["engine"], toss_batting=first,
                     ground_reference=config.get("ground_reference"), reference_hash=config["reference_hash"],
                     toss_winner=toss_winner or first, toss_decision=toss_decision or "bat",
                     stats_disabled=True, is_vsbot=True, event_impact=bool(benches),
                     xi_rules={"min_overseas": config.get("min_overseas", 0), "max_overseas": config.get("max_overseas", 11)})
        if config.get("realism_profile"):
            state["event_realism_profile"] = deepcopy(config["realism_profile"])
            state["event_realism_profile_hash"] = config["realism_profile_hash"]
        pin_difficulty(state, config, mode)
        opponent = (away if human == home else home) if human else second
        state["bot_user_id"] = opponent
        captain.assign_persona(state)
    return state


def public_choices(state, team):
    batting = state["bat_team_id"] == team
    stage = state.get("event_next_action")
    options = BATTING_APPROACHES if batting else BOWLING_APPROACHES
    return {
        "role": "bat" if batting else "bowl",
        "stage": stage,
        "bowler": (state.get("current_bowler") or {}).get("name"),
        "incoming": [{"id": p["roster_id"], "name": p["name"]} for p in match.available_batsmen(state)]
        if stage == picks.PICK_ACTION[picks.PICK_NEW_BATSMAN] else [],
        "approaches": [{"key": key, "label": label} for key, _, label in options],
        "bowlers": [] if batting else
        [{"id": p["roster_id"], "name": p["name"], "overs_left": match.overs_left(state, p)}
         for p in match.eligible_bowlers(state)],
    }


def _automated_choices(state):
    # AI-only fixtures use a bounded, observable phase and quota policy.
    bowlers = match.eligible_bowlers(state)
    phase = match.approach_phase(state)
    bowler = bowlers[0]
    chase = match.chase(state)
    chase_rate = 6.5 if state["ball_format"] == "ODI" else 9
    bat = "aggressive" if phase == "death" or (chase and chase["rrr"] > chase_rate) else "balanced"
    bowl = "variation" if phase == "death" else "aggressive" if phase == "powerplay" else "mixed"
    return bat, bowl, bowler


def prepare_pick(state, seed, step, human):
    """At an over boundary, commit the AI's bowler and private plan before prompting."""
    if state.get("event_pvp"):
        state["event_next_action"] = picks.PICK_ACTION[picks.PICK_BOWLER]
        return
    if state.get("event_impact"):
        from services import impact_player
        bot = state["bot_user_id"]
        stage = picks.PICK_ACTION[picks.PICK_BOWLER]
        swap = captain.pick_impact_swap(state, bot, stage)
        if swap:
            incoming, outgoing, position = swap
            impact_player.cipl_use(state, bot, incoming, outgoing, stage, position)
    if state["bat_team_id"] == human:
        with match_random.use(rng_for(seed, f"captain:{step}")):
            bowler = captain.pick_bowler(state)
            if bowler is None:
                raise RuntimeError("Official bowling capacity was exhausted.")
            state["current_bowler"] = bowler
            state["bowling_approach"] = captain.pick_bowling_approach(state)
        state["event_next_action"] = picks.PICK_ACTION[picks.PICK_BAT_APPROACH]
    else:
        state["event_next_action"] = picks.PICK_ACTION[picks.PICK_BOWLER]


def submit(state, seed, step, human, kind, value):
    selected = picks.validate(state, state.get("event_next_action"), kind, value)
    return apply_pick(state, seed, step, human, kind, selected)


def apply_pick(state, seed, step, human, kind, selected):
    picks.apply(state, kind, selected)
    if kind == picks.PICK_BOWLER:
        if not state.get("event_pvp"):
            with match_random.use(rng_for(seed, f"captain:{step}")):
                state["batting_approach"] = captain.pick_batting_approach(state)
        state["event_next_action"] = picks.PICK_ACTION[picks.PICK_BOWL_APPROACH]
        return None
    if kind == picks.PICK_BOWL_APPROACH and state.get("event_pvp"):
        state["event_next_action"] = picks.PICK_ACTION[picks.PICK_BAT_APPROACH]
        return None
    return resolve_over(state, seed, step, human=human, moment=state.get("event_moment"))


def resolve_over(state, seed, step, *, human=None, moment=None):
    if not _engine_available(state["ball_format"], state.get("event_engine_version"), state.get("odi_settings")):
        raise RuntimeError("This match requires an unavailable engine version.")
    pause = human is not None and picks.human_picks_batsman(state)
    presentation = state.get("event_broadcast") and not moment
    if presentation:
        from handlers import cipl_play as cipl
        from services import event_studio_broadcast as broadcast, milestones
        before = state.pop("event_over_milestones", None) or milestones.snapshot(state)
    # The final over of a live chase is revealed ball by ball, as /cipl reveals
    # it (cipl_play._simulate_live_final_over). The engine already steps one
    # delivery at a time for a Moment, so this reuses that; the difference from
    # the ordinary game is that a Live Event over is one transaction, so the
    # balls are captured for delivery rather than persisted individually. The
    # seed makes a replay identical, so nothing a spectator saw can change.
    ball_by_ball = bool(presentation and cipl._live_final_over(state))
    with match_random.use(rng_for(seed, f"delivery:{step}:{state.get('_rng_tick', 0)}")):
        while True:
            summary = match.simulate_over(state, pause_on_wicket=pause,
                                          pause_after_delivery=moment is not None or ball_by_ball)
            if moment and moment["goal_type"] == "segment" and _moment_measure(state, moment) >= moment["goal"]:
                return "success"
            if ball_by_ball:
                broadcast.final_ball(state, summary)
            if not summary.get("delivery_paused"):
                break
        if summary.get("paused"):
            if presentation:
                state["event_over_milestones"] = before
            state["event_next_action"] = picks.PICK_ACTION[picks.PICK_NEW_BATSMAN]
            return None
        if human is not None and not state.get("event_pvp"):
            captain.observe_over(state, summary)
        if presentation and summary.get("over_timeline"):
            broadcast.over(state, summary, before)
        if moment:
            if match.is_innings_over(state):
                if moment["goal_type"] == "chase":
                    winner, _ = match_result(state)
                    return "success" if winner == human else "failed"
                return "failed"
            if match.balls_bowled(state) >= moment["end_ball"]:
                return "failed"
        elif match.is_innings_over(state):
            if state["innings"] == 2:
                if state.get("event_super_over_allowed") and _super_over(state, seed, step, human):
                    return None
                if presentation:
                    broadcast.result(state)
                return "completed"
            if state.get("event_super_over_round"):
                state["event_super_over_first_balls"] = state.get("last_over_commentary", [])
            scorecard = cipl._innings_scorecard(state, innings_label="1st Innings") if presentation else None
            match.end_first_innings(state)
            if presentation:
                broadcast.innings_break(state, scorecard)
            if human is not None:
                state["event_next_action"] = A_INNINGS_BREAK
                return None
    if human is not None:
        prepare_pick(state, seed, step + 1, human)
    return None


def _super_over(state, seed, step, human):
    """Continue a tied tournament fixture through the normal Approach picks."""
    from services import event_studio_broadcast as broadcast, impact_player, match_dynamics
    from services.crickidex_arena import _ball_rows
    from services.match_webapp_service import approach_scorecard

    result = match.compute_result(state)
    number = state.get("event_super_over_round", 0)
    if not number and not result["tie"]:
        return False
    regulation = state.get("event_regulation") or dict(state)
    scorecard = state.get("event_super_over_innings", [])
    first, second = state["bat_team_id"], state["bowl_team_id"]
    if number:
        extra = approach_scorecard(state, official_event=True)["innings"]
        for i, inning in enumerate(extra, 1):
            record = _ball_rows(state.get("event_super_over_first_balls" if i == 1 else "last_over_commentary"))
            inning.update(number=len(scorecard) + 3, label=f"Super Over {number} · Innings {i}",
                          round=number, team=inning["bat_team"], super_over=True,
                          deliveries=[{"ball": ball["over"], "runs": ball["runs"], "wicket": ball["isWicket"],
                                       "commentary": ball["text"]}
                                      for ball in record])
            scorecard.append(inning)
        winner = None if result["tie"] else first if result["margin_type"] == "wickets" else second
        if winner is None:
            counts = [tuple(sum(b[key] for b in inning["batting"]) for key in ("sixes", "fours"))
                      for inning in extra]
            if counts[0] != counts[1]:
                winner = second if counts[0] > counts[1] else first
        if winner or number >= match_dynamics.SO_MAX_REPEATS:
            regulation.pop("_event_broadcasts", None)
            regulation.update(play_mode=state.get("play_mode"), event_paused=state.get("event_paused", False),
                              _event_broadcasts=state.pop("_event_broadcasts", []))
            regulation["event_super_over"] = {
                "innings": scorecard, "winner_key": winner,
                "winner": (state["bat_team_name"] if winner == first else state["bowl_team_name"]) if winner else None,
                "marginText": "in the Super Over",
            }
            state.clear()
            state.update(regulation)
            return False
    extras = state.pop("_event_broadcasts", [])
    regulation.pop("_event_broadcasts", None)
    decider_seed = sha256(f"{seed}:super-over:{number + 1}".encode()).hexdigest()
    with match_random.use(rng_for(seed, f"super-over:{number + 1}")):
        decider = match.build_cipl_state(
            state["match_id"], match_dynamics.SO_BALLS // 6, first, second,
            state.get("bat_user_tg"), state.get("bowl_user_tg"),
            deepcopy(impact_player.active_players(state["bat_xi"])),
            deepcopy(impact_player.active_players(state["bowl_xi"])),
            state["bat_team_name"], state["bowl_team_name"], state.get("chat_id"),
            pitch_type=state["pitch_type"], stadium=state.get("stadium"), rng_seed=decider_seed,
        )
    decider.update({key: state[key] for key in (
        "official_event", "is_bot_match", "is_vsbot", "bot_user_id", "bot_difficulty", "bot_persona",
        "event_ai_policy", "event_ai_managers", "event_ai_blend", "event_broadcast", "event_pvp",
        "event_human_teams", "event_match_key", "play_mode", "is_private", "user_names",
        "toss_winner", "toss_decision", "toss_batting", "event_crests",
    ) if key in state})
    decider.update(event_super_over_allowed=True, event_super_over_round=number + 1,
                   event_super_over_innings=scorecard, event_regulation=regulation,
                   event_engine_version=FORMATS["T20"]["engine"], stats_disabled=True, event_impact=False,
                   wicket_limit=match_dynamics.SO_WICKET_LIMIT, _event_broadcasts=extras)
    if human is not None:
        prepare_pick(decider, seed, step + 1, human)
    if decider.get("event_broadcast"):
        broadcast.super_over_intro(decider)
    state.clear()
    state.update(decider)
    return True


def advance(state, seed, step):
    """Simulate an over for an AI-only fixture or a reproducible Moment prefix."""
    bat, bowl, bowler = _automated_choices(state)
    if state.get("event_ai_managers") and state.get("event_ai_blend"):
        from services import competition_ai

        phase = match.approach_phase(state)
        rng = rng_for(seed, f"automatic-captains:{step}")
        for side, batting, initial, choices in (
            ("bowl_team_id", False, bowl, competition_ai.BOWL),
            ("bat_team_id", True, bat, competition_ai.BAT),
        ):
            if state[side] not in state["event_ai_managers"]:
                continue
            # This path has an existing phase policy rather than a solver mix.
            # Take a bounded sample of departures from that policy.
            weights = competition_ai.mix(state, {key: 1 if key == initial else .001 for key in choices},
                                         batting=batting, phase=phase, controller=state[side])
            choice = rng.choices(tuple(weights), weights=tuple(weights.values()), k=1)[0]
            if batting:
                bat = choice
            else:
                bowl = choice
    state.update(batting_approach=bat, bowling_approach=bowl, current_bowler=bowler)
    return resolve_over(state, seed, step)


def _wickets(stats):
    return sum(row.get("wickets", 0) for row in stats.values())


def _boundaries(stats):
    return sum(row.get("fours", 0) + row.get("sixes", 0) for row in stats.values())


def _moment_measure(state, moment):
    if moment["side"] == "bat" or moment["goal_type"] == "chase":
        return state["total_runs"] - moment["start_runs"]
    return _wickets(state["bowl_stats"]) - moment["start_bowling_wickets"]


def build_moment(config):
    """Derive a real, reproducible first-innings checkpoint through Approach."""
    teams = config["snapshot"]
    home, away = (team["key"] for team in config["teams"])
    definition = config["moment"]
    seed = sha256(f"studio-prefix-v1:{definition['seed']}".encode()).hexdigest()
    chasing = definition["goal_type"] == "chase"
    checkpoint = definition.get("checkpoint")
    second_innings = chasing or bool(checkpoint and checkpoint.get("first_innings") is not None)
    user_bats_first = (definition["side"] == "bat") != second_innings
    state = build_state(config, 0, home, away, {key: t["default_xi"] for key, t in teams.items()},
                        seed, batting=home if user_bats_first else away)
    if checkpoint is not None:
        from services.event_studio_checkpoint import load
        if set(checkpoint) - {"current", "first_innings", "target"} or "current" not in checkpoint:
            raise ValueError("A recorded Moment requires a current scorecard.")
        prior = checkpoint.get("first_innings")
        if second_innings:
            load(state, prior, complete=True)
            match.end_first_innings(state)
            if type(checkpoint.get("target")) is not int or checkpoint["target"] != state["target"]:
                raise ValueError("Moment target must be one more than the first-innings score.")
        elif checkpoint.get("target") is not None:
            raise ValueError("A first-innings Moment cannot have a target.")
        load(state, checkpoint["current"])
        if match.balls_bowled(state) != definition["start_over"] * 6 or match.is_innings_over(state):
            raise ValueError("The Moment start must match the configured over and remain playable.")
    else:
        step = 0
        while chasing and state["innings"] == 1:
            advance(state, seed, step)
            step += 1
        expected_innings = 2 if chasing else 1
        for _ in range(definition["start_over"]):
            end = advance(state, seed, step)
            step += 1
            if end or state["innings"] != expected_innings or match.is_innings_over(state):
                raise ValueError("The simulated innings ended before the Moment checkpoint. Change the prefix seed or start over.")
    remaining_wickets = 10 - state["total_wickets"]
    if definition["side"] == "bowl":
        baseline = (_wickets(state["bowl_stats"]) if definition.get("objective_baseline") == "inclusive" else 0)
        targets = [row["threshold"] - baseline for row in config["objectives"]]
        if not chasing:
            targets.append(definition["goal"])
        if targets and max(targets) > min(remaining_wickets, definition["overs"] * 6):
            raise ValueError("The Moment cannot take the required wickets from this checkpoint.")
    goal = state["target"] - state["total_runs"] if chasing else definition["goal"]
    if chasing and definition["side"] == "bat" and goal > definition["overs"] * 36:
        raise ValueError("The chase target exceeds the legal-ball window. Increase the window or adjust the checkpoint.")
    state["event_moment"] = {
        **{key: value for key, value in definition.items() if key != "checkpoint"}, "goal": goal, "target": state["target"], "start_runs": state["total_runs"], "start_wickets": state["total_wickets"],
        "start_bowling_wickets": _wickets(state["bowl_stats"]),
        "start_boundaries": _boundaries(state["bat_stats"]),
        "start_ball": match.balls_bowled(state),
        "end_ball": match.balls_bowled(state) + definition["overs"] * 6,
    }
    state["event_preset_stats"] = {"batting": deepcopy(state["bat_stats"]), "bowling": deepcopy(state["bowl_stats"])}
    return state


def start_moment(config, game_id, seed, away):
    state = deepcopy(config["moment_state"])
    state.update(match_id=game_id, bot_user_id=away, rng_seed=seed)
    if "event_preset_stats" not in state:
        state["event_preset_stats"] = {"batting": deepcopy(state["bat_stats"]),
                                       "bowling": deepcopy(state["bowl_stats"])}
    with match_random.use(rng_for(seed, "persona")):
        captain.assign_persona(state)
    return state


def match_result(state):
    result = match.compute_result(state)
    first, second = state["inn1_bat_team_id"], state["bat_team_id"]
    innings = [
        {"team": first, "runs": state["inn1_runs"], "wickets": state["inn1_wickets"], "balls": state["inn1_balls"]},
        {"team": second, "runs": state["total_runs"], "wickets": state["total_wickets"], "balls": match.balls_bowled(state)},
    ]
    winner = None if result["tie"] else (second if result["margin_type"] == "wickets" else first)
    if (super_over := state.get("event_super_over")) and super_over["winner_key"]:
        return super_over["winner_key"], {"innings": innings, "margin": None, "margin_type": "super_over"}
    return winner, {"innings": innings, "margin": result["margin"], "margin_type": result["margin_type"]}


def presentation_result(state):
    super_over = state.get("event_super_over")
    if super_over and super_over["winner"]:
        return {"tie": False, "winner": super_over["winner"], "margin_text": "won in the Super Over"}
    return match.compute_result(state)



def news_facts(state):
    """Keep only verifiable facts needed for the event newsroom."""
    streaks, hat_tricks = {}, []
    for delivery in state.get("record_deliveries", []):
        if not delivery["legal"]:
            continue
        key = (delivery["innings"], delivery["bid"])
        streaks[key] = streaks.get(key, 0) + 1 if delivery["bowler_wicket"] else 0
        if streaks[key] == 3:
            bowling_team = state["bat_team_id"] if delivery["innings"] == 1 else state["inn1_bat_team_id"]
            hat_tricks.append({"name": delivery["bowler"], "team": bowling_team,
                               "delivery": delivery["seq"]})
    return {"chase_last_over": match.total_balls(state) - match.balls_bowled(state) < 6,
            "hat_tricks": hat_tricks}


def objective_progress(config, state, team, *, won=False, final=False):
    if any(row["key"] in missions.MATCH for row in config["objectives"]):
        return missions.game_values(config["objectives"], state, team, won, final,
                                    match.balls_bowled(state), match.total_balls(state))
    moment = state.get("event_moment")
    if moment:
        inclusive = moment.get("objective_baseline") == "inclusive"
        metrics = {"win": int(won), "runs": state["total_runs"],
                   "wickets": _wickets(state["bowl_stats"]), "boundaries": _boundaries(state["bat_stats"])}
        if not inclusive:
            for key, baseline in (("runs", "start_runs"), ("wickets", "start_bowling_wickets"),
                                  ("boundaries", "start_boundaries")):
                metrics[key] -= moment[baseline]
        batting_balls = bowling_balls = match.balls_bowled(state) - (0 if inclusive else moment["start_ball"])
    else:
        batting = state["bat_team_id"] == team
        batting_stats = state["bat_stats"] if batting else state.get("inn1_bat_stats", {})
        bowling_stats = state.get("inn1_bowl_stats", {}) if batting else state["bowl_stats"]
        metrics = {"win": int(won),
                   "runs": state["total_runs"] if batting else state["inn1_runs"],
                   "boundaries": _boundaries(batting_stats), "wickets": _wickets(bowling_stats)}
        first, current = state.get("inn1_balls", 0), match.balls_bowled(state)
        batting_balls, bowling_balls = (current, first) if batting else (first, current)
    return evaluate(config["objectives"], metrics,
                    {"runs": batting_balls, "boundaries": batting_balls, "wickets": bowling_balls})


def objectives(config, state, team, status, winner):
    moment = state.get("event_moment")
    values = objective_progress(config, state, team,
                                won=status == "success" if moment else winner == team, final=True)
    stars = (1 if moment and status == "success" else 0) + sum(value["met"] for value in values)
    return {"objectives": values, "stars": 0 if moment and status != "success" else stars}


def view(state, human):
    public = {"innings": state["innings"], "batting": state["bat_team_name"],
              "runs": state["total_runs"], "wickets": state["total_wickets"],
              "overs": match.format_overs(state), "target": state.get("target"),
              "last_over": state.get("last_over_timeline") or [],
              "choices": public_choices(state, human) if not match.is_innings_over(state) else None}
    moment = state.get("event_moment")
    if moment:
        public["moment"] = {
            "start_runs": moment["start_runs"], "start_wickets": moment["start_wickets"],
            "start_ball": moment["start_ball"], "goal": moment["goal"], "side": moment["side"],
            "goal_type": moment["goal_type"],
            "progress": _moment_measure(state, moment),
            "balls_left": max(0, moment["end_ball"] - match.balls_bowled(state)),
        }
    return public
