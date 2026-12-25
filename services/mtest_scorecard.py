"""Test scorecards.

Builds the archived payloads; ``services.mtest_graphics`` draws them. They keep
the ordinary batting and bowling shape, so the text scorecard reads them too.
"""

import html
import json

from services import cipl_match as cm
from services import fiveday_match as T, fiveday_rules as D, fiveday_story as story
from services import mtest_forecast, mtest_match as M, mtest_rules as R
from services import scorecard_delivery as delivery
from services.match_outcome import TYPE_MTEST
from services.sim_long import _plain           # the card fonts have no emoji


def is_test_card(payload):
    """True for an innings card made here. Two of them are not a finished match."""
    title = str((payload or {}).get("match_title") or "")
    return any(title.startswith(label.upper() + " · ") for label in R.labels())


def score_text(inn):
    """``34`` all out, ``34/2 d`` declared, ``34/2`` otherwise."""
    if inn["all_out"]:
        return f"{inn['runs']}"
    return f"{inn['runs']}/{inn['wickets']}{' d' if inn['declared'] else ''}"


def saved_scores(session, match):
    """``["151 & 236", "279/8 d & 90/9"]`` in batting order, off a finished Test's
    poster. ``None`` for any other match, or when there is no poster to read."""
    if getattr(match, "match_type", None) != TYPE_MTEST:
        return None
    from models import MatchScorecardImage as Card
    saved = (session.query(Card.payload_json)
             .filter(Card.match_id == match.id, Card.card_type == delivery.CARD_SUMMARY).first())
    try:
        innings = json.loads(saved[0])["innings"]
        return [" & ".join(i["score_text"] for i in innings if i["side"] == side) or "did not bat"
                for side in (0, 1)]
    except (TypeError, ValueError, KeyError):
        return None


def _overs(balls):
    return f"{balls // 6}.{balls % 6}" if balls % 6 else str(balls // 6)


def _run_rate(inn):
    overs, _, balls = str(inn["overs"]).partition(".")
    bowled = int(overs) * 6 + int(balls or 0)
    return round(6 * inn["runs"] / bowled, 2) if bowled else 0.0


def _label(state, inn):
    return M.innings_label(state, inn["n"])


def _batted(stat):
    return bool(stat.get("balls") or stat.get("out") or stat.get("batted"))


def _batting_rows(inn):
    rows = []
    for pos, p in enumerate(inn["batting_order"]):
        s = inn["bat_stats"].get(str(p["roster_id"])) or {}
        played = _batted(s) or pos < (inn.get("next_batsman_idx") or 0)
        rows.append({
            "rating": p.get("rating", 0), "name": p["name"], "runs": s.get("runs", 0),
            "balls": s.get("balls", 0), "fours": s.get("fours", 0), "sixes": s.get("sixes", 0),
            "dots": s.get("dots", 0),
            "strike_rate": round(100 * s["runs"] / s["balls"], 1) if s.get("balls") else 0.0,
            "status": "out" if s.get("out") else "not_out" if played else "dnb",
            "dismissal": (s.get("dismissal") or s.get("how_out") or "out" if s.get("out")
                          else "not out" if played else "did not bat")})
    return rows


def _bowling_rows(inn):
    rows = []
    for p in inn["bowl_xi"]:
        s = inn["bowl_stats"].get(str(p["roster_id"])) or {}
        balls, wickets = s.get("balls", 0), s.get("wickets", 0)
        if not balls and not s.get("runs"):
            continue
        rows.append({"name": p["name"], "overs": _overs(balls), "maidens": s.get("maidens", 0),
                     "dots": s.get("dots", 0), "runs_conceded": s.get("runs", 0),
                     "wickets": wickets,
                     "economy": round(6 * s.get("runs", 0) / balls, 2) if balls else 0.0,
                     "strike_rate": round(balls / wickets, 1) if wickets else None})
    return rows


def innings_cards(state, inn):
    """The batting and bowling card of one finished innings."""
    bat, bowl = state["teams"][inn["bat"]], state["teams"][inn["bowl"]]
    title = f"{R.spec(state['fmt'])['label']} · {_label(state, inn)}".upper()
    shared = {"fall_of_wickets": [(w, runs, over) for runs, w, _, over in inn["fow"]],
              "fow_names": [name for _, _, name, _ in inn["fow"]],
              "is_first_innings": inn["bat"] == 0, "match_title": title,
              "stadium": state.get("stadium"), "match_no": state["match_id"],
              "place": _place(state), "final": bool(state.get("mtc_final")),
              "board_title": "GRAND FINAL" if state.get("mtc_final") else "CMU TEST",
              "score_note": f"{inn['wickets']} wkts dec" if inn["declared"]
              else "all out" if inn["all_out"] else f"for {inn['wickets']}",
              "run_rate": _run_rate(inn), **_look(state)}
    head = html.escape(f"{bat['name']} {score_text(inn)} ({inn['overs']}) · {_label(state, inn)}")
    return [
        {"card_type": delivery.CARD_BATTING, "innings": inn["n"],
         "caption": f"🏏 <b>{head}</b>",
         "payload": {**shared, "team_name": _plain(bat["name"]), "opponent_name": _plain(bowl["name"]),
                     "team_user_id": bat["user_id"],
                     "challenge_team_id": bat.get("challenge_team_id"), "total_runs": inn["runs"],
                     "total_wickets": inn["wickets"], "overs_str": inn["overs"],
                     "batsmen_rows": _batting_rows(inn),
                     "extras_dict": {"total": inn["extras_total"]}}},
        {"card_type": delivery.CARD_BOWLING, "innings": inn["n"],
         "caption": f"🎳 <b>{html.escape(bowl['name'])}</b> · Bowling",
         "payload": {**shared, "is_first_innings": inn["bowl"] == 0,
                     "team_name": _plain(bowl["name"]), "opponent_name": _plain(bat["name"]),
                     "team_user_id": bowl["user_id"],
                     "challenge_team_id": bowl.get("challenge_team_id"), "bowlers_rows": _bowling_rows(inn),
                     "opp_score": inn["runs"], "opp_wickets": inn["wickets"],
                     "opp_overs": inn["overs"]}},
    ]


def player_of_the_match(state):
    """Runs, and what a wicket is worth in this format, with a nod to the winners."""
    if not state["archive"] or state["result"]["kind"] == "forfeit":
        return None
    wicket = R.spec(state["fmt"])["wicket_worth"]
    totals = {}

    def row(idx, p):
        return totals.setdefault((idx, p["roster_id"]), dict(
            name=p["name"], idx=idx, runs=0, balls=0, fours=0,
            sixes=0, wickets=0, conceded=0, bowl_balls=0, batted=False, bowled=False))

    for inn in state["archive"]:
        for p in inn["batting_order"]:
            s = inn["bat_stats"].get(str(p["roster_id"])) or {}
            if _batted(s):
                r = row(inn["bat"], p)
                r["batted"] = True
                for key in ("runs", "balls", "fours", "sixes"):
                    r[key] += s.get(key, 0)
        for p in inn["bowl_xi"]:
            s = inn["bowl_stats"].get(str(p["roster_id"])) or {}
            if s.get("balls"):
                r = row(inn["bowl"], p)
                r["bowled"] = True
                r["wickets"] += s["wickets"]
                r["conceded"] += s["runs"]
                r["bowl_balls"] += s["balls"]
    return max(totals.values(), default=None, key=lambda r: (
        (r["runs"] + wicket * r["wickets"]) * (1.15 if r["idx"] == state["result"]["winner"] else 1),
        r["name"]))


def _best(inn):
    bat = sorted((r for r in _batting_rows(inn) if r["status"] != "dnb"),
                 key=lambda r: (-r["runs"], r["balls"]))[:4]
    bowl = sorted(_bowling_rows(inn), key=lambda r: (-r["wickets"], r["runs_conceded"]))[:4]
    return ([{"name": r["name"], "runs": r["runs"], "balls": r["balls"],
              "out": r["status"] == "out"} for r in bat],
            [{"name": r["name"], "wickets": r["wickets"], "runs": r["runs_conceded"],
              "overs": r["overs"]} for r in bowl])


def _look(state):
    """What a five-day Test's cards have that a Mini Test's don't."""
    return {"fiveday": True, "pink": state["night"]} if D.is_fiveday(state["fmt"]) else {}


def _place(state):
    return " · ".join(str(v) for v in (state.get("stadium"), f"Match {state['match_id']}") if v)


def _sides(state):
    """Who is playing, in the shape both big cards read."""
    people = state.get("user_names") or {}
    return {"sides": [_plain(t["name"]) for t in state["teams"]],
            "captains": [_plain(str(people.get(str(t["user_tg"])) or "").lstrip("@"))
                         for t in state["teams"]],
            "users": [t["user_id"] for t in state["teams"]],
            "crests": [t.get("challenge_team_id") for t in state["teams"]]}


def days_played(state):
    """Close of play each day, with whose session each was in a Classic."""
    out = []
    for d in state["days"]:
        out.append({"day": d["day"], "score": f"{d['code']} {d['runs']}/{d['wickets']}",
                    "note": d["situation"], "sessions": []})
    if T.is_state(state):
        for s in state["sessions"]:
            day = next((d for d in out if d["day"] == s["day"]), None)
            if day is None:
                day = {"day": s["day"], "score": "", "note": "", "sessions": []}
                out.append(day)
            played, verdict = story.session_parts(state, s)
            day["sessions"].append({"name": s["name"], "played": " · ".join(played),
                                    "verdict": verdict, "winner": s["winner"]})
    return out


def summary_card(state, championship=None):
    """The poster's archived payload."""
    f, result, final = R.spec(state["fmt"]), state["result"], bool(state.get("mtc_final"))
    winner, sides = result["winner"], _sides(state)
    names = sides["sides"]
    innings, batted = [], [0, 0]
    for inn in M.innings_played(state):
        batters, bowlers = _best(inn)
        batted[inn["bat"]] += 1
        innings.append({"side": inn["bat"], "turn": batted[inn["bat"]], "team": names[inn["bat"]],
                        "runs": inn["runs"], "wickets": inn["wickets"], "overs": inn["overs"],
                        "declared": inn["declared"], "all_out": inn["all_out"],
                        "follow_on": inn["n"] == 3 and bool(state.get("follow_on")),
                        "score_text": score_text(inn), "batters": batters, "bowlers": bowlers})
    fiveday = D.is_fiveday(state["fmt"])
    days = [{"line": f"{d['code']} {d['runs']}/{d['wickets']}"} for d in state["days"]]
    verdict = (f"{state['teams'][winner]['code']} win" if winner is not None
               else "Tied" if result["kind"] == "tie" else "Drawn")
    if len(days) == R.DAYS:
        days[-1].update(line=verdict, final=True)
    else:
        days.append({"line": verdict, "final": True})
    if fiveday:
        played = {d["day"]: {"log": d["sessions"], "note": d["note"]} for d in days_played(state)}
        for number, day in enumerate(days, 1):
            day.update(played.get(number, {}))
            day["sessions"] = ["rain" if s["washed"] else s["winner"]
                               for s in state["sessions"] if s["day"] == number]
    title = "Grand Final" if final else f["label"]
    best = player_of_the_match(state)
    # A tailender's 1 is no reason to be Player of the Match.
    bat = best and best["batted"] and (best["runs"] >= 10 or not best["wickets"])
    cells = ([[f"{best['runs']}", f"{best['balls']} balls"]] if bat else []) + (
        [[f"{best['wickets']}/{best['conceded']}", f"{_overs(best['bowl_balls'])} overs"]]
        if best and best["bowled"] else [])
    payload = {
        "mode": M.MODE, "match_id": state["match_id"], "final": final,
        "title": "GRAND FINAL" if final else "CMU TEST",
        "place": f"{'Test Mace' if final else f['label']} · {_place(state)}", **sides,
        "innings": innings, "days": days, "winner": winner, **_look(state),
        "note": story.finish_line(state) if fiveday else "",
        "forfeit": result["kind"] == "forfeit",
        "result": _plain(result["text"]), "heading": title,
        "mace": (championship or {}).get("mace"),
        "potm_name": best["name"] if best else None, "potm_side": best["idx"] if best else None,
        "potm_cells": cells, "potm_stats": " & ".join(c[0] for c in cells),
    }
    return {"card_type": delivery.CARD_SUMMARY, "innings": delivery.WHOLE_MATCH,
            "caption": f"🏆 <b>{title}</b> · {html.escape(result['text'])}", "payload": payload}


def _score_row(state, inn, live=False):
    """An innings as the board at Stumps shows it."""
    return {"side": inn["bat"], "runs": inn["runs"], "wickets": inn["wickets"],
            "overs": inn["overs"], "declared": inn["declared"], "all_out": inn["all_out"],
            "follow_on": inn["n"] == 3 and bool(state.get("follow_on")), "live": live}


def _sky_kind(sky):
    return ("rain" if sky["rain_chance"] >= 45 else "cloud" if sky["cloud_cover"] >= 60 else
            "part" if sky["cloud_cover"] >= 25 or sky["rain_chance"] >= 25 else "sun")


def stumps_payload(state, day):
    """The board at the end of ``day`` (an entry of ``state["days"]``) of a five-day
    Test that goes on tomorrow."""
    view, final = state["view"], bool(state.get("mtc_final"))
    codes = [t["code"] for t in state["teams"]]
    innings = [_score_row(state, i) for i in state["archive"]]
    if view:
        idx, order = M.batting_idx(state), view["batting_order"]
        innings.append(_score_row(state, {
            "bat": idx, "n": state["innings_no"], "runs": view["total_runs"],
            "wickets": view["total_wickets"], "overs": cm.format_overs(view),
            "declared": False, "all_out": False}, live=True))
        crease = [[p["name"], f"{s['runs']}*", f"{s['balls']} balls"] for p, s in (
            (order[i], view["bat_stats"][str(order[i]["roster_id"])])
            for i in dict.fromkeys((view["striker_idx"], view["non_striker_idx"])))]
        title, foot = "At the crease", (f"Stand of {view['partnership_runs']} from "
                                        f"{view['partnership_balls']} balls")
    else:
        crease, title = [], "Innings break"
        foot = (f"{codes[M.actor_idx(state)]} to decide on the follow-on"
                if state["next_action"] == M.A_FOLLOW_ON else
                f"{codes[M.batting_idx(state)]} start their {M.innings_label(state)} tomorrow")
    bat, bowl = day["stars"]
    won = [s["winner"] for s in state["sessions"] if not s["washed"]]
    sessions = []
    for s in (s for s in state["sessions"] if s["day"] == day["day"]):
        played, verdict = story.session_parts(state, s)
        sessions.append({"name": s["name"], "winner": s["winner"],
                         "score": " · ".join(played) or ("No runs" if s["overs"] else verdict),
                         "verdict": verdict if s["overs"] else "",
                         "overs": story.count(s["overs"], "over")})
    odds = mtest_forecast.forecast(state)
    if odds:
        pair = (odds["bat"], odds["bowl"])
        odds = [pair[M.batting_idx(state)], odds["draw"], pair[1 - M.batting_idx(state)]]
    sky, verdict = state["sky"][day["day"]], story.day_line(state, day["day"])
    opening = state["innings_no"] == 1          # nobody leads or trails yet
    return {
        "mode": M.MODE, "match_id": state["match_id"], "final": final, "day": day["day"],
        "live": True, "title": f"STUMPS, DAY {day['day']}",
        "place": f"{'Test Mace' if final else R.spec(state['fmt'])['label']} · {_place(state)}",
        **_sides(state), **_look(state), "codes": codes, "innings": innings, "winner": None,
        "forfeit": False, "result": verdict if opening else M.situation(state),
        "note": "" if opening else verdict, "sessions": sessions,
        "crease_title": title, "crease": crease, "crease_foot": foot,
        "best": ([[bat[0], str(bat[2]), "runs"]] if bat else []) + (
            [[bowl[0], f"{bowl[2]}/{bowl[3]}", "wickets"]] if bowl else []),
        "best_foot": f"Sessions won: {codes[0]} {won.count(0)} · {codes[1]} {won.count(1)}"
                     f" · shared {won.count(None)}",
        "odds": odds, "foot": [_sky_kind(sky), f"Day {day['day'] + 1}: {story.sky_words(sky)}",
                               f"{T.overs_left(state)} overs left in the match"]}


def final_cards(state, championship=None):
    """Every innings card, then the poster, which is always last."""
    cards = [c for inn in M.innings_played(state) for c in innings_cards(state, inn)]
    return cards + [summary_card(state, championship)]


def _visuals(find):
    """Today's crests and colours, or nothing when they can't be looked up."""
    from services import card_identity
    try:
        session = card_identity.open_session()
        try:
            return find(card_identity, session)
        finally:
            session.close()
    except Exception:
        delivery.logger.exception("mtest: card branding lookup failed, drawing plain")
        return {}


def render_summary(payload):
    """Poster PNG for an archived payload."""
    from services import mtest_graphics

    def find(identity, session):
        v = identity.summary_visuals(
            session, inn1_team=payload["sides"][0], inn2_team=payload["sides"][1],
            inn1_user_id=payload["users"][0], inn2_user_id=payload["users"][1],
            inn1_challenge_team_id=payload["crests"][0],
            inn2_challenge_team_id=payload["crests"][1], potm_name=payload.get("potm_name"),
            potm_card=delivery.potm_card_inline(), include_style=False)
        return {"logo0": v.get("inn1_logo_png"), "logo1": v.get("inn2_logo_png"),
                "colour0": v.get("inn1_color"), "colour1": v.get("inn2_color"),
                "card": v.get("potm_card_png"), "photo": v.get("potm_photo_png")}
    return mtest_graphics.poster(payload, _visuals(find))


def render_stumps(payload):
    """PNG of the board at Stumps."""
    from services import mtest_graphics

    def find(identity, session):
        v = identity.summary_visuals(
            session, inn1_team=payload["sides"][0], inn2_team=payload["sides"][1],
            inn1_user_id=payload["users"][0], inn2_user_id=payload["users"][1],
            inn1_challenge_team_id=payload["crests"][0],
            inn2_challenge_team_id=payload["crests"][1], include_style=False)
        return {"logo0": v.get("inn1_logo_png"), "logo1": v.get("inn2_logo_png"),
                "colour0": v.get("inn1_color"), "colour1": v.get("inn2_color")}
    return mtest_graphics.stumps(payload, _visuals(find))


def render_innings(card_type, payload):
    """Batting or bowling PNG for an archived payload."""
    from services import mtest_graphics
    draw = mtest_graphics.batting if card_type == delivery.CARD_BATTING else mtest_graphics.bowling
    return draw(payload, _visuals(lambda identity, session: identity.innings_visuals(
        session, team_name=payload["team_name"], user_id=payload.get("team_user_id"),
        challenge_team_id=payload.get("challenge_team_id"),
        is_first_innings=payload["is_first_innings"], include_style=False)))


def text_summary(payload):
    """HTML stand-in for the poster when no image can be sent."""
    lines = [f"🏆 <b>{html.escape(payload['heading'])}</b>"]
    lines += [f"{html.escape(i['team'])} {i['score_text']} ({i['overs']})"
              for i in payload["innings"]]
    lines.append(f"<b>{html.escape(payload['result'])}</b>")
    if payload.get("potm_name"):
        lines.append(f"⭐ {html.escape(payload['potm_name'])} {html.escape(payload['potm_stats'])}")
    return "\n".join(lines)
