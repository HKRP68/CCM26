"""Instant ODI V2 adapter for the shared Approach innings runner."""

from dataclasses import asdict
from time import thread_time_ns
from types import SimpleNamespace

from engine.realism import odi_v2
from engine.realism.styles import bowling_family
from engine.sim import ball_aging, factors, weather as weather_engine
from engine.sim.hook import conditions_for
from engine.sim.player_adapter import to_bowler
from engine.sim.time_of_day import dew_intensity
from services import bot_captain, cipl_match as cm, odi_approach, rain_interruption


def _xi(players, side):
    xi = []
    for i, original in enumerate(players):
        p = dict(original)
        p.setdefault("name", f"Player {i + 1}")
        p.setdefault("bat_rating", p.get("batting_rating", p.get("rating", 50)))
        p.setdefault("bowl_rating", p.get("bowling_rating", 50))
        if not p.get("category"):
            p["category"] = "Bowler" if p.get("bowl_style") and p["bowl_rating"] >= 50 else "Batsman"
        p["roster_id"] = 100 * side + i
        p.setdefault("player_id", p["roster_id"])
        xi.append(p)
    return xi


def _sky(weather):
    if weather.rain_chance >= 55:
        return "Light Rain Earlier"
    if weather.cloud_cover >= 70:
        return "Overcast"
    if weather.temperature_c >= 34:
        return "Hot and Dry"
    if weather.humidity >= 75:
        return "Humid"
    return "Partly Cloudy" if weather.cloud_cover >= 30 else "Clear and Sunny"


def _conditions(match):
    weather = match.weather
    return {"weather": _sky(weather), "temperature": weather.temperature_c,
            "climate": dict(match.stadium.climate), "timeline": [],
            "day_night": "Night" if match.time.is_day_night else "Day",
            "grass": match.grass, "_odi_weather": asdict(weather), "_odi_hour": match.time.start_hour}


def _innings(state, commentary):
    number = state["innings"]
    batting = []
    for position, player in enumerate(state["batting_order"], 1):
        p = state["bat_stats"][str(player["roster_id"])]
        batting.append({"name": player["name"], "runs": p["runs"], "balls": p["balls"],
                        "fours": p["fours"], "sixes": p["sixes"],
                        "out": p.get("dismissal") if p.get("out") else None, "position": position})
    bowling = []
    for player in state["bowl_xi"]:
        p = state["bowl_stats"][str(player["roster_id"])]
        balls = p["balls"]
        if balls or p["runs"] or p["wickets"]:
            bowling.append({"name": player["name"], "runs": p["runs"], "balls": balls,
                            "overs": f"{balls // 6}.{balls % 6}", "wkts": p["wickets"],
                            "maidens": p.get("maidens", 0), "dots": p.get("dots", 0),
                            "kind": bowling_family(cm.approach_bowling_type(player))})
    dismissed = {p["name"]: state["bat_stats"][str(p["roster_id"])].get("bowled_by", "")
                 for p in state["batting_order"] if state["bat_stats"][str(p["roster_id"])].get("out")}
    return {"number": number, "team": state["bat_team_name"], "bowling_team": state["bowl_team_name"],
            "runs": state["total_runs"], "wickets": state["total_wickets"], "overs": cm.format_overs(state),
            "legal_balls": cm.balls_bowled(state), "extras": state["extras_total"],
            "declared": False, "all_out": state["total_wickets"] >= state["wicket_limit"],
            "target": state.get("target"), "max_overs": state["overs"], "batting": batting, "bowling": bowling,
            "fow": [{"runs": score, "wicket": wicket, "batter": batter, "over": over, "bowler": dismissed.get(batter, "")}
                    for score, wicket, batter, over in state["fow"]],
            "over_runs": list(state["over_runs"]), "over_wkts": list(state["over_wkts"]),
            "partnerships": [*state["partnership_history"], {"runs": state["partnership_runs"]}],
            "wagon": dict(state.get("_odi_wagon", {})), "commentary": commentary}


def _result(first, chase, dls):
    suffix = " (DLS)" if dls else ""
    if chase["runs"] >= chase["target"]:
        n = 10 - chase["wickets"]
        team = chase["team"]
        balls = 6 * chase["max_overs"] - chase["legal_balls"]
        margin = f"{n} wicket{'s' if n != 1 else ''}"
        return {"winner": team, "margin": margin, "text": f"{team} won by {margin} ({balls} balls left){suffix}"}
    if chase["runs"] == chase["target"] - 1:
        return {"winner": None, "margin": "tie", "text": "Match tied" + suffix}
    n = chase["target"] - 1 - chase["runs"]
    team = first["team"]
    margin = f"{n} run{'s' if n != 1 else ''}"
    return {"winner": team, "margin": margin, "text": f"{team} won by {margin}{suffix}"}


def run(match, settings):
    from engine.sim import report
    from engine.sim.rng import SimRng

    toss, call, first = match.toss()
    second = match.setup.team2 if first is match.setup.team1 else match.setup.team1
    match.toss_info = {"winner": toss.name, "decision": call}
    state = cm.build_cipl_state(str(match.seed), match.overs, 1, 2, 1, 2, _xi(first.players, 1),
                                _xi(second.players, 2), first.name, second.name, 0,
                                pitch_type=match.pitch, stadium=match.stadium.name, conditions=_conditions(match),
                                ball_format="ODI", odi_settings=settings, rng_seed=match.seed)
    state.update(scheduled_overs=match.overs, _odi_instant=True, _odi_commentary=match.setup.commentary,
                 _odi_stadium=match.stadium, bot_difficulty="normal")
    observer = match.setup.odi_observer
    results = []
    for number in (1, 2):
        lines = []
        while not cm.is_innings_over(state):
            over = state["current_over"]
            length = state["overs"]
            t0 = thread_time_ns()
            bowler = bot_captain.pick_bowler(state)
            if bowler is None:
                raise cm.odi.ODIUnavailable("The instant ODI requires a legal bowling allocation.")
            state["current_bowler"] = bowler
            model = odi_approach.delivery_model(state, bowler)
            state["batting_approach"] = bot_captain._odi_v2_approach(state, batting=True, model=model)
            state["bowling_approach"] = bot_captain._odi_v2_approach(state, batting=False, model=model)
            cm.simulate_over(state)
            elapsed = (thread_time_ns() - t0) // 1000
            row = state["approach_log"][-1]
            if observer:
                observer((number, over - 1, length, row["odi_outcomes"], row["runs"], row["balls"],
                          row["wickets"], row["bat"], row["bowl"]), elapsed)
            if match.setup.commentary:
                cond, _ = conditions_for(state, over - 1, number, match.cfg, include_ball=False)
                age = odi_v2.ball_age(over - 1, match.overs, settings["ball_rules"])
                ball = ball_aging.ball_at(age, cond.pitch, match.cfg, dew=dew_intensity(cond, match.cfg))
                bowler_profile = to_bowler(bowler, match.cfg)
                influence = factors.compose(cond, ball, match.cfg, bowler=bowler_profile, include_pitch=False)
                match._record_effects(state, over - 1, influence, bowler_profile)
                for event in state["last_over_commentary"]:
                    if event.get("type") not in ("card", "wicket") and event.get("text"):
                        lines.append(event["text"])
            if row["wickets"] >= 2 or row["runs"] >= 16:
                match.events.append({"innings": number, "over": over, "score": 20 * row["wickets"] + row["runs"],
                                     "text": f"Over {over}: {row['runs']} runs, {row['wickets']} wickets ({bowler['name']})"})
            new = match.rng.derive("wx", number, over)
            match.weather = weather_engine.drift(match.weather, new, match.cfg)
            state["conditions"].update(_conditions(match))
            if not cm.is_innings_over(state):
                rain_rng = SimRng(f"{match.seed}/rain/{number}/{state['current_over']}")
                lost = rain_interruption.roll(state, rain_rng)
                if lost:
                    interruption = rain_interruption.apply(state, lost)
                    if interruption:
                        interruption["text"] = f"Rain cost {lost} overs. {state['overs']} overs available."
        snapshot = _innings(state, lines)
        results.append(snapshot)
        match.innings.append(SimpleNamespace(summary=lambda value=snapshot: value))
        if number == 1:
            cm.end_first_innings(state)
            state["_odi_wagon"] = {}
    match.rain_events = state.get("rain", [])
    match.dls_target = state.get("dls_target")
    output = report.build_result(match, _result(*results, match.dls_target))
    output["engine_version"] = settings["version"]
    output["reference_sha256"] = settings["reference_sha256"]
    return output
