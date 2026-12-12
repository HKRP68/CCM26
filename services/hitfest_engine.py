"""Pure HitFest state transitions. Never writes official match data."""
import math
import random

FORMATS = (1, 2, 3, 5)
SHOTS = ("Defend", "Drive", "Pull", "Loft", "Sweep", "Slog", "Cut")
TURN_SECONDS = 30
MAX_PARTICIPANTS = 10
# HitFest 2.0: two wickets per round (was three in the preview).
WICKET_LIMIT = 2
MAX_EXTRA_DELIVERIES = 12
LEGAL_BALLS = 6
SCHEMA_VERSION = 2
DEFAULT_PITCH = "Flat"

# ── HitFest 2.0 lifecycle state machine ──────────────────────────────────────
# Persistent, validated, idempotent transitions. Status codes are all <=16
# chars (the DB column is String(16)); the preview codes "setup",
# "registration", "active", "rewarding", "completed", "cancelled" are retained
# so pre-2.0 records stay valid. "active" is LIVE BATTLE, "rewarding" is REWARD
# DISTRIBUTION, "completed" is the terminal REMATCH-OR-CLOSED state. Reaching
# "results" is competitive completion: the global match-protection slot is freed
# there while the reward/award tail runs asynchronously, keyed by battle id.
LIFECYCLE = (
    "setup", "registration", "reg_closed", "allocation", "ready_check",
    "prediction", "batting_order", "active", "round_done", "results",
    "rewarding", "awards", "completed",
)
TERMINAL = ("completed", "cancelled", "expired")
ALLOWED = {
    "setup": {"registration", "cancelled"},
    "registration": {"reg_closed", "cancelled", "expired"},
    "reg_closed": {"allocation", "cancelled"},
    "allocation": {"ready_check", "cancelled"},
    "ready_check": {"prediction", "cancelled", "expired"},
    "prediction": {"batting_order", "cancelled"},
    "batting_order": {"active", "cancelled"},
    "active": {"active", "round_done", "results", "interrupted", "cancelled"},
    "round_done": {"active", "results", "cancelled"},
    "results": {"rewarding"},
    "rewarding": {"awards", "completed"},
    "awards": {"completed"},
    "interrupted": {"recovery", "cancelled"},
    "recovery": {"active", "results", "cancelled"},
    # Terminal states accept no outgoing transition.
    "completed": set(), "cancelled": set(), "expired": set(),
}
# Phases that free the global match-protection slot (competitive play is over).
COMPETITIVE_DONE = ("results", "rewarding", "awards", "completed")
# Async tail the sweeper keeps driving even after the slot is freed.
ASYNC_TAIL = ("results", "rewarding", "awards")


def can_transition(frm, to):
    """True when ``frm → to`` is a declared move, or an idempotent self-stay."""
    if frm == to:
        return True
    return to in ALLOWED.get(frm, set())


def participant(tg_id, user_id, name, joined_at=None):
    import time as _t
    return dict(tg=tg_id, user=user_id, name=name, runs=0, bonus=0,
                balls=0, wickets=0, fours=0, sixes=0, nines=0, manual=0,
                deliveries=[], double_used=False, best_over=0, superstar=None,
                joined_at=int(joined_at if joined_at is not None else _t.time()))


def total(p):
    return p["runs"] + p["bonus"]


def ranking_key(p):
    return (-total(p), p["wickets"], -p["sixes"])


def standings(state):
    result = []
    previous = None
    rank = 0
    for i, p in enumerate(sorted(state["players"], key=ranking_key), 1):
        key = ranking_key(p)
        if key != previous:
            rank = i
        result.append((rank, p))
        previous = key
    return result


def active(state):
    return state["players"][state["index"]]


def over_kind(state):
    if state["mode"] != "street":
        return "Normal"
    if state["overs"] == 5 and state["round"] == 0:
        return "Powerplay"
    if state["overs"] >= 3 and state["round"] == 1:
        return "Swing Ball"
    return "Normal"


def double_available(state):
    p = active(state)
    return (state["mode"] == "street" and not p["double_used"]
            and not state["over"] and over_kind(state) == "Normal")


def double_adjustment(runs):
    return runs if runs >= 10 else runs // 2 - runs


def allocate(state, seed):
    """SUPERSTAR ALLOCATION — give each manager a real 92+ OVR batting superstar
    and prepare the round's real 92+ AI bowlers. Deterministic for ``seed`` so
    recovery/re-render never reshuffle. Falls back to the synthetic engine (and
    records the shortfall for reporting) when the database cannot supply enough
    92+ players — HitFest still runs rather than failing. Idempotent.
    """
    from services import hitfest_players as P
    n_players = len(state["players"])
    n_rounds = state.get("overs", 1)
    batters, bat_short = P.pick_batters(n_players, seed)
    bowlers, bowl_short = P.pick_bowlers(max(1, n_rounds), seed)
    for i, p in enumerate(state["players"]):
        p["superstar"] = batters[i] if i < len(batters) else None
    state["bowlers"] = bowlers
    state["alloc_shortfall"] = {"bat": bat_short, "bowl": bowl_short}
    engine = ("v4" if not bat_short and not bowl_short and batters and bowlers
              else "legacy")
    state["engine"] = engine
    return engine, state["alloc_shortfall"]


# Short, entertainment-first holding windows for the placeholder phases.
PHASE_SECONDS = {"ready_check": 15, "prediction": 20}


def set_batting_order(state):
    """BATTING ORDER — PLACEHOLDER (ordering topic): a fair random order gives
    every manager an equal shot. Returns the ordered names."""
    random.shuffle(state["players"])
    return [p["name"] for p in state["players"]]


def freeze(state):
    """Snapshot the final participants and ruleset as an immutable record once
    prediction voting has closed, before live play begins."""
    state["frozen"] = dict(
        players=[dict(tg=p["tg"], user=p["user"], name=p["name"]) for p in state["players"]],
        mode=state.get("mode"), overs=state.get("overs"),
        pitch=state.get("pitch", DEFAULT_PITCH), engine=state.get("engine", "legacy"))
    return state["frozen"]


def community_awards(state):
    """COMMUNITY AWARDS — PLACEHOLDER (awards topic): no extra accolades yet.
    Idempotent marker so the async tail can advance safely."""
    state["community_awards_done"] = True
    return state


def start(state, now):
    # Preserve the preview's shuffle for direct starts; when the lifecycle has
    # already fixed (and frozen) the batting order, keep it as the play order.
    if not state.get("frozen"):
        random.shuffle(state["players"])
    state.update(round=0, index=0, over=[], double=False, started=now,
                 v=SCHEMA_VERSION)
    state.setdefault("engine", "legacy")
    state.setdefault("pitch", DEFAULT_PITCH)
    # Same prepared bowling variation/length for each participant, independent outcomes.
    from cricket_simulation_engine import Bowler, BowlingType
    schedule = []
    for i in range(state["overs"]):
        kind = BowlingType.FAST_RIGHT if i % 2 == 0 or i == 1 else BowlingType.LEG_SPIN
        bowler = Bowler("AI Pace" if kind == BowlingType.FAST_RIGHT else "AI Spin", 90, "Bowler", bowling_type=kind)
        schedule.append(dict(kind=kind.name, name=bowler.name, balls=[
            [bowler.get_random_variation(), random.choice(("Good Length", "Full Length", "Yorker", "Bouncer", "Hard Length")) if kind == BowlingType.FAST_RIGHT else None]
            for _ in range(6 + MAX_EXTRA_DELIVERIES)]))
    state["schedule"] = schedule


def next_delivery(state):
    schedule = state["schedule"][state["round"]]
    return schedule["balls"][min(len(state["over"]), len(schedule["balls"])-1)]


def _extra_streak(state):
    return len(state["over"]) - sum(d["legal"] for d in state["over"])


def _free_hit(p):
    free_hit = False
    for d in p["deliveries"]:
        if d["outcome"] == "noball":
            free_hit = True
        elif d["legal"]:
            free_hit = False
    return free_hit


def _maybe_nine(state, outcome, runs):
    """Street flavour: a slice of sixes become nines (shared by both engines)."""
    if outcome == "6" and state.get("mode") == "street":
        if random.random() < 0.125:
            return "9", 9
    return outcome, runs


def _apply_delivery(state, p, *, outcome, runs, legal, manual, shot,
                    is_wicket=None, is_four=None, is_six=None, is_nine=None,
                    variation=None, length=None):
    """Commit one resolved delivery to the over and the batter's aggregates.

    Flags default to the outcome-string reading used by the legacy preview, so
    both engines share one scoring tail and interoperate on the same records.
    """
    is_wicket = (outcome == "wicket") if is_wicket is None else is_wicket
    is_four = (outcome == "4") if is_four is None else is_four
    is_six = (outcome == "6") if is_six is None else is_six
    is_nine = (outcome == "9") if is_nine is None else is_nine
    delivery = dict(outcome=outcome, runs=runs, legal=legal, manual=manual,
                    shot=shot, batter=p["wickets"], round=state["round"])
    if variation is not None:
        delivery["variation"] = variation
    if length is not None:
        delivery["length"] = length
    p["deliveries"].append(delivery)
    state["over"].append(delivery)
    p["runs"] += runs
    p["balls"] += int(legal)
    p["manual"] += int(manual and legal)
    p["wickets"] += int(is_wicket)
    p["fours"] += int(is_four)
    p["sixes"] += int(is_six)
    p["nines"] += int(is_nine)
    return delivery


def simulate(state, shot, manual=True):
    """Resolve one HitFest delivery. Routes real deliveries through the Super
    Over V4 ball engine when the battle was allocated real 92+ players; otherwise
    uses the synthetic preview engine. Both share ``_apply_delivery``."""
    if state.get("engine") == "v4" and state.get("bowlers") and active(state).get("superstar"):
        return _resolve_v4(state, shot, manual)
    return _simulate_legacy(state, shot, manual)


def _simulate_legacy(state, shot, manual=True):
    from cricket_simulation_engine import (Batsman, Bowler, BowlingType, CricketSimulationEngine,
                                           MatchState, PitchType, ShotType)
    p = active(state)
    schedule = state["schedule"][state["round"]]
    kind = over_kind(state)
    bowler = Bowler(schedule["name"], 94 if kind == "Swing Ball" else 86 if kind == "Powerplay" else 90,
                    "Bowler", bowling_type=BowlingType[schedule["kind"]])
    recent = [d for d in p["deliveries"] if d["batter"] == p["wickets"] and d["legal"]]
    bat = Batsman("Batter " + str(p["wickets"] + 1), 90, "Batsman",
                  balls_faced=len(recent), runs_scored=sum(d["runs"] for d in recent),
                  recent_balls=[d["runs"] for d in recent][-10:])
    free_hit = _free_hit(p)
    match = MatchState(total_overs=state["overs"], current_over=state["round"],
                       current_ball=sum(d["legal"] for d in state["over"]),
                       runs_scored=p["runs"], wickets_lost=p["wickets"], free_hit=free_hit)
    variation, length = next_delivery(state)
    result = CricketSimulationEngine(PitchType.FLAT).simulate_ball(
        bowler, bat, ShotType(shot), variation=variation, length=length,
        match_state=match, on_free_hit=free_hit)
    outcome = result["outcome"]
    # Bound pathological extra streaks without fabricating a scoring ball:
    # after twelve extras, resolve the next delivery as a legal dot.
    if _extra_streak(state) >= MAX_EXTRA_DELIVERIES and result["is_extra"]:
        outcome = "dot"
    runs = 0 if outcome in ("dot", "wicket") else int(result["runs"])
    if outcome == "6" and state["mode"] == "street":
        chance = max(0.10, min(0.15, 0.125 + 0.025 * result.get("delta", 0)))
        if random.random() < chance:
            outcome, runs = "9", 9
    legal = outcome not in ("wide", "noball")
    return _apply_delivery(state, p, outcome=outcome, runs=runs, legal=legal,
                           manual=manual, shot=shot)


def _resolve_v4(state, shot, manual=True):
    """Resolve one delivery through tactical Super Over V4 with the conditional
    70% attacking-shot boundary reference and real 92+ players (compressed
    ratings → minimal influence)."""
    from services import hitfest_ball as B
    from services import super_over_auto_choices as C
    p = active(state)
    bowlers = state["bowlers"]
    bowler_card = bowlers[state["round"] % len(bowlers)]
    batter_card = p["superstar"]
    pitch = state.get("pitch", DEFAULT_PITCH)
    over = state["over"]
    legal = sum(d["legal"] for d in over)
    runs_over = sum(d["runs"] for d in over)
    history = [dict(legal=d["legal"], runs=d["runs"], batter=d.get("batter"),
                    variation=d.get("variation"), length=d.get("length")) for d in over]
    # Independent, observable AI delivery choice (no outcome peeking).
    variation, length = C.choose_delivery(
        bowler_card.get("bowl_style"), bowler_card.get("bowl_hand"), pitch, history)
    # Bound pathological extra streaks: force a legal dot after twelve extras.
    if _extra_streak(state) >= MAX_EXTRA_DELIVERIES:
        return _apply_delivery(state, p, outcome="dot", runs=0, legal=True,
                               manual=manual, shot=shot,
                               variation=variation, length=length)
    recent = [d for d in p["deliveries"] if d["batter"] == p["wickets"] and d["legal"]]
    repeat = 1
    for d in reversed(over):
        if (d.get("variation"), d.get("length")) == (variation, length):
            repeat += 1
        else:
            break
    oc = B.resolve(
        batter_card, bowler_card, pitch, shot=shot, variation=variation, length=length,
        legal=legal, runs=runs_over, wickets=p["wickets"],
        balls_faced=len(recent), batter_runs=sum(d["runs"] for d in recent),
        free_hit=_free_hit(p), delivery_repeat=repeat,
        history=history, striker_key=p["wickets"])
    t = oc.get("type")
    runs = int(oc.get("runs") or 0)
    is_wicket = bool(oc.get("batter_out")) or t == "wicket"
    if t == "extra":
        et = (oc.get("extra_type") or "").lower()
        if "wide" in et:
            outcome, legal = "wide", False
        elif "no" in et and "ball" in et:
            outcome, legal = "noball", False
        else:  # leg bye / bye: a legal delivery, runs not off the bat
            outcome, legal = "lb", True
    elif t == "wicket":
        outcome, legal, runs = "wicket", True, runs
    else:  # run
        legal = True
        outcome = {0: "dot", 4: "4", 6: "6"}.get(runs, str(runs))
    outcome, runs = _maybe_nine(state, outcome, runs)
    return _apply_delivery(
        state, p, outcome=outcome, runs=runs, legal=legal, manual=manual, shot=shot,
        is_wicket=is_wicket, is_four=(outcome == "4"), is_six=(outcome == "6"),
        is_nine=(outcome == "9"), variation=variation, length=length)


def over_done(state):
    return sum(d["legal"] for d in state["over"]) >= 6 or active(state)["wickets"] >= WICKET_LIMIT


def finish_turn(state):
    p = active(state)
    runs = sum(d["runs"] for d in state["over"])
    p["best_over"] = max(p["best_over"], runs)
    if state["double"]:
        p["bonus"] += double_adjustment(runs)
    state["last"] = f'{p["name"]}: {runs} runs' + (f' ({double_adjustment(runs):+d} Double Trouble)' if state["double"] else "")
    state["over"] = []
    state["double"] = False
    while True:
        state["index"] += 1
        if state["index"] >= len(state["players"]):
            state["index"] = 0
            state["round"] += 1
        if state["round"] >= state["overs"] or all(p["wickets"] >= WICKET_LIMIT for p in state["players"]):
            return False
        if active(state)["wickets"] < WICKET_LIMIT:
            return True


def auto_over(state):
    while not over_done(state):
        simulate(state, random.choice(("Drive", "Cut", "Pull")), manual=False)


def reward_plan(state):
    # Shared ranks split occupied podium slots. Participation is >= half of legal balls.
    ordered = standings(state)
    result = {}
    awards = {1: 100, 2: 60, 3: 30}
    for rank in sorted({r for r, _ in ordered}):
        group = [p for r, p in ordered if r == rank]
        amount = sum(awards.get(i, 0) for i in range(rank, rank + len(group))) // len(group)
        for p in group:
            if amount and p["balls"] and p["manual"] * 2 >= p["balls"]:
                result[p["user"]] = amount
    return result
