"""``/sim Test``: a whole five-day match in one call.

Both sides are run by ``services.fiveday_captain`` on the engine two real
captains play, so what a simulated Test shows is what a Classic Test is like.
The result has the shape every simulated match has
(``engine.sim.report.build_result``), plus the overs in a day and who won each
session.
"""

from types import SimpleNamespace

from engine import pitch_registry
from engine.sim import factors, report, stadium as stadium_mod
from engine.sim.config import get_config
from engine.sim.player_adapter import _pid
from engine.sim.rng import SimRng
from services import fiveday_captain as C
from services import fiveday_match as T
from services import fiveday_rules as D
from services import fiveday_story as story
from services import mtest_match as M

#: Bowl first here and let the grass and the bounce do the talking.
_BOWL_FIRST = ("Green", "Bouncy")


def simulate(setup):
    """Play ``engine.sim.match.MatchSetup`` as a Test. ``overs`` is overs a day."""
    fmt = D.key_for(int(setup.overs or D.FULL_DAY))
    if fmt is None:
        raise ValueError(f"A day has {', '.join(map(str, D.PACE))} overs, not {setup.overs}.")
    rng, pitch = SimRng(setup.seed), pitch_registry.normalise(setup.pitch)
    toss = rng.derive("toss")
    winner = toss.randint(0, 1)
    call = "bowl" if pitch in _BOWL_FIRST else "bat"
    first = winner if call == "bat" else 1 - winner
    sides = [_team(setup.team1, 1), _team(setup.team2, 2)]
    state = T.build_state(
        0, fmt, [sides[first], sides[1 - first]], 0, pitch_type=pitch, rng_seed=rng.seed,
        stadium=setup.stadium.name if setup.stadium else None, sky=setup.weather,
        day_night=setup.time.is_day_night if setup.time else None, grass=setup.grass)
    log = SimpleNamespace(lines=None, effects=[], wagon={})
    books, told = {}, []
    while not M.is_completed(state):
        book = books.setdefault(state["innings_no"], ([], {}))
        log.lines, log.wagon = (book[0] if setup.commentary else None), book[1]
        spell = C.step(state, log)
        if spell:
            told.append(spell)
            if spell["innings_end"] == "declared" and setup.commentary:
                done = state["archive"][-1]
                book[0].append(f"{done['overs']} {state['teams'][done['bat']]['name']} declare "
                               f"at {done['runs']}/{done['wickets']}")
    return _result(state, told, books, log.effects, (sides[winner]["name"], call),
                   [s["name"] for s in sides])


def _team(team, n):
    """The side as the engine wants it: eleven players, each with their own id."""
    xi, used = [], set()
    for i, player in enumerate(team.players):
        rid = _pid(player)
        if rid in used or rid == "?":
            rid = f"{rid}-{i}"
        used.add(rid)
        xi.append(dict(player, roster_id=rid))
    return M.build_team(n, n, n, team.name, xi, code=team.name)


# ── the result ───────────────────────────────────────────────────────

def _result(state, told, books, effects, toss, teams):
    out, ground, sky, night = get_config()["output"], T._ground(state), state["weather"], state["night"]
    name = lambda i: state["teams"][i]["name"]
    innings = [_innings(state, inn, *books[inn["n"]]) for inn in state["archive"]]
    points, drama = _story(state, told)
    influences = factors.top_effects(effects, n=out["topInfluences"],
                                     pitch_slots=out.get("pitchInfluenceSlots", 2))
    for item in influences:
        item["overs"] = round(item["balls"] / 6, 1)
    return {
        "seed": state["rng_seed"], "format": "Test", "pitch": state["pitch_type"],
        "overs_a_day": T.per_day(state),
        "stadium": stadium_mod.to_dict(ground),
        "time": {"session": "Afternoon" if night else "Morning", "day_night": night,
                 "ball": "Pink" if night else "Red", "start_hour": 14.0 if night else 10.5},
        "final_weather": {"cloudCover": round(sky["cloud_cover"]), "humidity": round(sky["humidity"]),
                          "temperatureC": round(sky["temperature_c"], 1),
                          "windKPH": round(sky["wind_kph"])},
        "teams": teams, "toss": {"winner": toss[0], "decision": toss[1]},
        "innings": innings, "result": _verdict(state, name), "dls_target": None,
        "rain": [dict(innings=spell["innings"], over=spell["to_over"], overs_lost=stop["overs"],
                      day=stop["day"], text=f"Day {stop['day']}: {_plain(story.lost_line(stop))}")
                 for spell in told for stop in spell["lost"]],
        "stumps": [{"day": d["day"], "text": story.close_line(d),
                    "team": name(d["bat"]), "runs": d["runs"], "wickets": d["wickets"],
                    "innings": d["innings"]}
                   for d in state["days"] if d["day"] < D.DAYS],
        "sessions": [{"day": s["day"], "name": s["name"], "washed": s["washed"],
                      "winner": None if s["winner"] is None else name(s["winner"])}
                     for s in state["sessions"]],
        "days_played": state["clock"]["day"], "drama": drama,
        "turning_points": sorted(points[:out["topTurningPoints"]],
                                 key=lambda e: (e["innings"], e["over"])),
        "influences": influences, "impact": report.impact_ratings(innings, "Test"),
    }


def _plain(line):
    return line.split(" ", 1)[1]


def _innings(state, inn, lines, wagon):
    x = get_config()
    overs = lambda balls: f"{balls // 6}.{balls % 6}"
    return {
        "number": inn["n"], "team": state["teams"][inn["bat"]]["name"],
        "bowling_team": state["teams"][inn["bowl"]]["name"],
        "runs": inn["runs"], "wickets": inn["wickets"], "overs": inn["overs"],
        "legal_balls": inn["balls"], "extras": inn["extras_total"],
        "declared": inn["declared"], "all_out": inn["all_out"],
        "target": _target(state, inn), "max_overs": None,
        "batting": [
            {"name": p["name"], "runs": s["runs"], "balls": s["balls"], "fours": s["fours"],
             "sixes": s["sixes"], "out": s.get("dismissal") if s["out"] else None, "position": i + 1}
            for i, p in enumerate(inn["batting_order"]) for s in [inn["bat_stats"][p["roster_id"]]]],
        "bowling": [
            {"name": p["name"], "balls": s["balls"], "runs": s["runs"], "wkts": s["wickets"],
             "maidens": s["maidens"], "dots": s["dots"], "overs": overs(s["balls"]),
             "kind": "spin" if T.is_spinner(p.get("bowl_style"), x) else "pace"}
            for p in inn["bowl_xi"] for s in [inn["bowl_stats"][p["roster_id"]]] if s["balls"]],
        "fow": [{"wicket": w, "runs": r, "over": at, "batter": who,
                 "bowler": _bowler(inn, who)} for r, w, who, at in inn["fow"]],
        "over_runs": inn["over_runs"], "over_wkts": inn["over_wkts"],
        "partnerships": [{"wicket": p["wicket"], "runs": p["runs"]}
                         for p in inn["partnership_history"]],
        "wagon": wagon, "commentary": lines,
    }


def _bowler(inn, batter):
    """Who took that wicket, read back from how it was scored."""
    how = next((s.get("dismissal") or "" for p in inn["batting_order"] if p["name"] == batter
                for s in [inn["bat_stats"][p["roster_id"]]]), "")
    return f" {how}".rsplit(" b ", 1)[1] if " b " in f" {how}" else ""


def _target(state, inn):
    if inn["n"] != M.R.INNINGS:
        return None
    return 1 + sum(i["runs"] if i["bat"] != inn["bat"] else -i["runs"]
                   for i in state["archive"] if i["n"] < M.R.INNINGS)


def _verdict(state, name):
    res = state["result"]
    if res["winner"] is None:
        tied = res["kind"] == M.TIE
        return {"winner": None, "margin": "tie" if tied else "draw", "text": res["text"]}
    margin = res["text"].split(" win by ", 1)[1]
    return {"winner": name(res["winner"]), "margin": margin,
            "text": f"{name(res['winner'])} won by {margin}"}


# ── the story ────────────────────────────────────────────────────────

def _story(state, told):
    """``(turning points, biggest first; smaller drama in order)``."""
    par, points, drama = D.PACE[T.per_day(state)]["par"], [], []
    archive = {inn["n"]: inn for inn in state["archive"]}

    def add(innings, over, score, text):
        points.append({"innings": innings, "over": over, "score": round(score, 1), "text": text})

    for spell in told:
        n = spell["innings"]
        for e in spell["events"]:
            over, kind, size = int(e["at"].split(".")[0]) + 1, e["k"], e["size"]
            if kind == "drop":
                made = archive[n]["bat_stats"][e["who"]]["runs"]
                if made - size >= 1.5 * par:
                    add(n, over, 10 + 0.7 * (made - size),
                        f"{e['text'].split('! ', 1)[1]}. That let-off ended on {made}")
                    continue
            if kind in ("drop", "review") and "Not out" in e["text"] or kind == "drop":
                drama.append({"innings": n, "over": over, "kind": kind, "text": e["text"]})
            elif kind == "hat":
                add(n, over, 120, e["text"])
            elif kind == "five":
                add(n, over, 40 + 4 * size, e["text"])
            elif kind == "hundred":
                add(n, over, 25 + 0.25 * size, e["text"])
            elif kind == "stand" and size >= 5 * par:
                add(n, over, 0.4 * size, e["text"])
            elif kind == "wicket" and size >= 3 * par:
                add(n, over, 0.4 * size, e["text"])
            elif kind in ("lead", "safe"):
                add(n, over, 24, e["text"])
        for stop in spell["lost"]:
            if stop["overs"] >= T.per_day(state) / 3:
                add(n, spell["to_over"], 30, f"Day {stop['day']}: {_plain(story.lost_line(stop))}")
    for inn in state["archive"]:
        fall = _collapse(inn, par)
        if fall:
            add(inn["n"], fall[0], 22 * fall[1] - fall[2],
                f"Collapse: {state['teams'][inn['bat']]['name']} lost {fall[1]} wickets for {fall[2]} runs")
    if state["follow_on"]:
        first = state["archive"][0]
        add(2, archive[2]["balls"] // 6 + 1, 40,
            f"{state['teams'][first['bat']]['name']} enforced the follow-on, "
            f"{first['runs'] - archive[2]['runs']} ahead")
    points.sort(key=lambda e: -e["score"])
    return points, drama


def _collapse(inn, par):
    """``(over, wickets, runs)`` of the worst slide in an innings, or ``None``."""
    falls, worst = [[0, 0, "", "0.0"], *inn["fow"]], None
    for i, start in enumerate(falls):
        for end in falls[i + 1:]:
            lost, runs = end[1] - start[1], end[0] - start[0]
            if lost >= 4 and runs <= 1.4 * par and (worst is None or lost > worst[1]):
                worst = (int(end[3].split(".")[0]) + 1, lost, runs)
    return worst
