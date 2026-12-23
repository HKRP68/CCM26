"""Mini Test scorecards.

Each innings uses the bot's ordinary batting and bowling images. The match
summary uses the five-day poster from ``services.test_summary_card`` with the
CMU Test identity, or the Mace edition for a Grand Final.
"""

import html

from services import mtest_match as M, mtest_rules as R
from services import scorecard_delivery as delivery
from services.sim_long import _plain           # the card fonts have no emoji


def is_test_card(payload):
    """True for an innings card made here. Two of them are not a finished match."""
    title = str((payload or {}).get("match_title") or "")
    return any(title.startswith(f["label"].upper() + " · ") for f in R.FORMATS.values())


def score_text(inn):
    """``34`` all out, ``34/2 d`` declared, ``34/2`` otherwise."""
    if inn["all_out"]:
        return f"{inn['runs']}"
    return f"{inn['runs']}/{inn['wickets']}{' d' if inn['declared'] else ''}"


def _overs(balls):
    return f"{balls // 6}.{balls % 6}" if balls % 6 else str(balls // 6)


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
              "is_first_innings": inn["bat"] == 0, "match_title": title,
              "stadium": state.get("stadium"), "match_no": state["match_id"]}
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
         "payload": {**shared, "team_name": _plain(bowl["name"]), "opponent_name": _plain(bat["name"]),
                     "team_user_id": bowl["user_id"],
                     "challenge_team_id": bowl.get("challenge_team_id"), "bowlers_rows": _bowling_rows(inn),
                     "opp_score": inn["runs"], "opp_wickets": inn["wickets"],
                     "opp_overs": inn["overs"]}},
    ]


def player_of_the_match(state):
    """Runs plus 15 a wicket (less in longer formats), with a nod to the winners."""
    if not state["archive"] or state["result"]["kind"] == "forfeit":
        return None
    wicket = {"mini": 12, "classic": 16, "grand": 22}[state["fmt"]]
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


def summary_card(state, championship=None):
    """The poster's archived payload."""
    f, result = R.spec(state["fmt"]), state["result"]
    winner = result["winner"]
    names = [_plain(t["name"]) for t in state["teams"]]
    innings = []
    for inn in state["archive"]:
        batters, bowlers = _best(inn)
        innings.append({"team": names[inn["bat"]], "runs": inn["runs"],
                        "wickets": inn["wickets"], "overs": inn["overs"],
                        "score_text": score_text(inn).replace("/", "-"),
                        "meta_text": f"{_label(state, inn)} · {inn['overs']} overs",
                        "batters": batters, "bowlers": bowlers})
    days = [{"label": f"Day {d['day']}", "line": f"{d['code']} {d['runs']}/{d['wickets']}"}
            for d in state["days"]]
    verdict = (f"{state['teams'][winner]['code']} win" if winner is not None
               else "Tied" if result["kind"] == "tie" else "Drawn")
    if len(days) == R.DAYS:
        days[-1].update(line=verdict, final=True)
    else:
        days.append({"label": f"Day {len(days) + 1}", "line": verdict, "final": True})
    payload = {
        "mode": M.MODE, "match_id": state["match_id"], "match_no": state["match_id"],
        "innings": innings, "days": days, "stadium": state.get("stadium"),
        "side_a": names[0], "side_b": names[1],
        "user_a": state["teams"][0]["user_id"], "user_b": state["teams"][1]["user_id"],
        "crest_a": state["teams"][0].get("challenge_team_id"),
        "crest_b": state["teams"][1].get("challenge_team_id"),
        "winner_name": names[winner] if winner is not None else "",
        "win_margin_text": (result["text"].split(" win ", 1)[1] if winner is not None else ""),
        "result_headline": (None if winner is not None else
                            "MATCH TIED" if result["kind"] == "tie" else "MATCH DRAWN"),
        "result": result["text"], "header_left": "GRAND" if state.get("mtc_final") else "CMU",
        "header_right": "FINAL" if state.get("mtc_final") else "TEST",
        "tagline": ("THE MACE|ONE FINAL|CMU TEST CHAMPIONSHIP" if state.get("mtc_final") else
                    f"{f['label'].upper()}|TWO INNINGS|CMU TEST CHAMPIONSHIP"),
        "mace": (championship or {}).get("mace"),
    }
    best = player_of_the_match(state)
    if best:
        bits = ([f"{best['runs']} ({best['balls']})"] if best["batted"] else []) + (
            [f"{best['wickets']}/{best['conceded']}"] if best["bowled"] else [])
        payload.update(
            potm_name=best["name"], potm_team=names[best["idx"]], potm_stats=" & ".join(bits),
            **({"potm_runs": best["runs"], "potm_balls": best["balls"],
                "potm_fours": best["fours"], "potm_sixes": best["sixes"]} if best["batted"] else {}),
            **({"potm_wickets": best["wickets"], "potm_conceded": best["conceded"],
                "potm_overs": _overs(best["bowl_balls"])} if best["bowled"] else {}))
    title = "Grand Final" if state.get("mtc_final") else f["label"]
    return {"card_type": delivery.CARD_SUMMARY, "innings": delivery.WHOLE_MATCH,
            "caption": f"🏆 <b>{title}</b> · {html.escape(result['text'])}", "payload": payload}


def final_cards(state, championship=None):
    """Every innings card, then the poster, which is always last."""
    cards = [c for inn in state["archive"] for c in innings_cards(state, inn)]
    return cards + [summary_card(state, championship)]


def render_summary(payload):
    """Poster PNG for an archived payload, with today's crests and colours."""
    from services import card_identity
    from services.test_summary_card import generate_test_summary
    visuals = {}
    try:
        session = card_identity.open_session()
        try:
            visuals = card_identity.summary_visuals(
                session, inn1_team=payload["side_a"], inn2_team=payload["side_b"],
                inn1_user_id=payload.get("user_a"), inn2_user_id=payload.get("user_b"),
                inn1_challenge_team_id=payload.get("crest_a"),
                inn2_challenge_team_id=payload.get("crest_b"),
                potm_name=payload.get("potm_name"),
                potm_card=delivery.potm_card_inline(), include_style=False)
        finally:
            session.close()
    except Exception:
        delivery.logger.exception("mtest: poster branding lookup failed, drawing plain")
    return generate_test_summary(**{**payload, **visuals})


def text_summary(payload):
    """HTML stand-in for the poster when no image can be sent."""
    lines = [f"🏆 <b>{html.escape(payload['header_left'].title())} "
             f"{html.escape(payload['header_right'].title())}</b>"]
    lines += [f"{html.escape(i['team'])} {i['score_text'].replace('-', '/')} ({i['overs']})"
              for i in payload["innings"]]
    lines.append(f"<b>{html.escape(payload['result'])}</b>")
    if payload.get("potm_name"):
        lines.append(f"⭐ {html.escape(payload['potm_name'])} {html.escape(payload['potm_stats'])}")
    return "\n".join(lines)
