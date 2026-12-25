"""What the Mini App shows of a Test: ``/api/match`` for every CMU Test.

A Test is played in the chat, so this is read-only for everyone, both captains
included. ``build`` reads a live match. Its state goes when the result is in,
and ``finished`` then reads the same page off the match's stored cards.
``static/cricket/test-match.js`` draws both.

Only what the chat already shows belongs here. A plan stays secret until it is
bowled: ``desk``, ``view["field"]`` and the ``*_approach`` keys are never sent.
"""

from services import cipl_match as cm
from services import fiveday_match as T, fiveday_rich as X, fiveday_rules as D
from services import fiveday_story as story
from services import mtest_forecast, mtest_match as M, mtest_rules as R
from services import mtest_form as F, mtest_scorecard as S
from services import scorecard_delivery as delivery

#: Newest entries of the innings in progress the page gets.
FEED = 90
#: Spells of a Classic Test ``state["spells"]`` keeps, and events a spell keeps.
SPELLS, EVENTS = 40, 7
#: Overs in the "recent overs" strip.
RECENT = 12

#: ``commentary_log`` types that are not a ball.
_CARDS = {"wicket": "wicket", "new_batsman": "batter", "new_bowler": "bowler",
          "returning_bowler": "bowler", "end_of_over": "over", "sledge": "chat"}
_EXTRAS = {"wide": "Wd", "no_ball": "Nb", "legbye": "Lb", "bye": "B"}


def is_test(state):
    return isinstance(state, dict) and state.get("mode") == M.MODE


def log_spell(state, view, report):
    """Keep a Classic Test spell for the commentary. ``view``: the innings it was in."""
    if not report["overs"] and report["innings_end"] != "declared":
        return
    kept = state.setdefault("spells", [])
    kept.append({
        "n": report["innings"], "day": report["day"], "session": report["session"],
        "from": report["from_over"], "to": report["to_over"],
        "runs": report["runs"], "wickets": report["wickets"],
        "score": (f"{view['total_runs']} all out" if view["total_wickets"] >= view["wicket_limit"]
                  else f"{view['total_runs']}/{view['total_wickets']}"),
        "head": story.headline(state, view, report),
        "plan": D.PLANS[report["plan"]]["label"] if report["overs"] else None,
        "tempo": D.TEMPOS[report["tempo"]]["label"] if report["overs"] else None,
        "events": [[e["at"], e["k"], e["text"]] for e in story.biggest(report["events"], EVENTS)]})
    del kept[:-SPELLS]


# ════════════════════════════════════════════════════════════════════
# A live match
# ════════════════════════════════════════════════════════════════════

def build(state):
    """The page of a match whose state is still there."""
    label, done = R.spec(state["fmt"])["label"], M.is_completed(state)
    live = None if state["view"] is None else state["innings_no"]
    innings = [_innings(state, inn, inn["n"] == live)
               for inn in _all_innings(state)]
    return _page(
        state["match_id"], label=label, final=bool(state.get("mtc_final")),
        league=state.get("league_name"), describe=R.describe(state["fmt"]),
        venue=state.get("stadium"), status="completed" if done else "live",
        chat_id=state.get("chat_id"),
        teams=[_team(state, i) for i in (0, 1)], innings=innings,
        now=None if done else _now(state), feed=_feed(state), days=_days(state),
        result=_result(state) if done else None)


def _page(match_id, *, chat_id=None, teams, innings, status, **rest):
    """The envelope the Mini App expects round the Test's own data."""
    for idx, team in enumerate(teams):
        team["scores"] = [i["score"] for i in innings if i["bat"] == idx]
        team["batting"] = any(i["live"] for i in innings if i["bat"] == idx)
    return {"id": str(match_id), "type": "pvp", "chatId": chat_id, "status": status,
            "ballSeq": 0, "myRole": "spectator", "isMyTurn": False,
            "testMatch": {"status": status, "teams": teams, "innings": innings, **rest}}


def _team(state, idx):
    team, people = state["teams"][idx], state.get("user_names") or {}
    return {"name": team["name"], "code": team["code"], "emoji": team["emoji"],
            "captain": str(people.get(str(team["user_tg"])) or "").lstrip("@"),
            "xi": [{"name": p["name"], "rating": p.get("rating"), "role": p.get("category") or "",
                    "bowls": p.get("bowl_style") or ""} for p in team["xi"]]}


def _all_innings(state):
    """Every innings begun, the one in progress last and in the archive's shape."""
    view = state["view"]
    return [*M.innings_played(state), *([M._filed(state, view)] if view is not None else [])]


def _innings(state, inn, live):
    batting, view = S._batting_rows(inn), state["view"]
    if live:
        for i in (view["striker_idx"], view["non_striker_idx"]):
            batting[i].update(here=True, status="not_out", dismissal="not out",
                              strike=i == view["striker_idx"])
    score = S.score_text(inn)
    return {
        "n": inn["n"], "bat": inn["bat"], "label": M.innings_label(state, inn["n"]),
        "runs": inn["runs"], "wickets": inn["wickets"], "overs": inn["overs"],
        "score": f"{inn['runs']}/{inn['wickets']}" if live else score, "live": live,
        "how": _how(inn, live, bool(state.get("follow_on"))), "rate": S._run_rate(inn),
        "batting": batting, "bowling": S._bowling_rows(inn), "extras": inn["extras_total"],
        "fow": [{"runs": runs, "wicket": w, "name": name, "over": over}
                for runs, w, name, over in inn["fow"]],
        "stands": [{"wicket": p["wicket"], "runs": p["runs"], "balls": p["balls"],
                    "names": [p.get("batsman1"), p.get("batsman2")],
                    "unbroken": bool(p.get("notout"))}
                   for p in inn.get("partnership_history") or []]}


def _how(inn, live, follow_on):
    how = ("in progress" if live else "declared" if inn["declared"] else
           "all out" if inn["all_out"] else "closed")
    return f"{how} · follow-on" if follow_on and inn["n"] == 3 else how


def _now(state):
    """What the match is waiting for, and the state of play."""
    view, classic, actor = state["view"], T.is_state(state), M.actor_idx(state)
    text, more = X.situation(state) if classic else (M.situation(state), [])
    asked = {"PICK_CIPL_BOWLER": "set the field" if classic else "pick a bowler",
             "PICK_BOWL_APPROACH": "set the bowling plan",
             "PICK_BAT_APPROACH": "choose how to bat" if classic else "set the batting plan",
             M.A_BREAK: "start the innings", M.A_FOLLOW_ON: "decide on the follow-on"}
    waiting = asked.get(state["next_action"])
    return {
        "situation": text, "more": more,
        "waiting": f"{state['teams'][actor]['name']} to {waiting}" if waiting else None,
        "title": None if view is not None else "Innings break", **_clock(state),
        "odds": _odds(state), "crease": _crease(state) if view is not None else None,
        "target": M.target(state)}


def _clock(state):
    """The day, how far it has gone, and what the ball and pitch are doing."""
    view = state["view"]
    if T.is_state(state):
        day, per_day = state["clock"]["day"], T.per_day(state)
        sky = dict(state["sky"][day - 1], **state["weather"])
        facts = [["Pitch", f"{state['pitch_type']} · {T.pitch_label(state)}"],
                 ["Sky", story.sky_words(sky)], ["Next break", X.until_break(state)],
                 ["Left in the match", story.count(T.overs_left(state), "over")]]
        if view is not None:
            facts.insert(1, ["Ball", X.ball(state)[2:].strip()])
        return {"day": day, "days": D.DAYS, "session": T.session_name(state),
                "over": min(per_day, state["clock"]["pos"] + 1), "of": per_day,
                "night": bool(state["night"]), "facts": facts}
    used, total = M.match_overs_bowled(state), R.match_overs(state["fmt"])
    facts = [["Pitch", state["pitch_type"]
              + (f" · {R.pitch_label(R.wear(view))}" if view is not None else "")],
             ["Left in the match", story.count(total - used, "over")]]
    if view is not None:
        facts.insert(1, ["Ball", R.BALL_LABELS[R.ball_state(view)]])
    return {"day": min(R.DAYS, R.days_done(state["fmt"], used) + 1), "days": R.DAYS,
            "session": None, "over": min(total, used + 1), "of": total, "night": False,
            "facts": facts}


def _odds(state):
    """``[first side wins, draw, second side wins]`` in per cent, or ``None``."""
    odds = mtest_forecast.forecast(state)
    if not odds:
        return None
    pair = (odds["bat"], odds["bowl"])
    bat = M.batting_idx(state)
    return [pair[bat], odds["draw"], pair[1 - bat]]


def _crease(state):
    view, classic = state["view"], T.is_state(state)
    batters = []
    for i in dict.fromkeys((view["striker_idx"], view["non_striker_idx"])):
        p = view["batting_order"][i]
        rid, stat = str(p["roster_id"]), view["bat_stats"].get(str(p["roster_id"])) or {}
        value = F.confidence(view, rid)
        batters.append({"name": p["name"], "runs": stat.get("runs", 0), "balls": stat.get("balls", 0),
                        "fours": stat.get("fours", 0), "sixes": stat.get("sixes", 0),
                        "strike": i == view["striker_idx"], "meter": round(value),
                        "mood": F.confidence_label(value)})
    # The two who bowled last. The pair for the next spell is not known to the
    # other side until it is bowled.
    ids = view["pair"] if classic else [
        str(rid) for rid in dict.fromkeys((
            (view.get("current_bowler") or {}).get("roster_id"), view.get("prev_bowler_rid")))
        if rid is not None]
    bowlers = []
    for rid in ids:
        p = next((p for p in view["bowl_xi"] if str(p["roster_id"]) == str(rid)), None)
        stat = view["bowl_stats"].get(str(rid)) or {}
        if p is None or not (stat.get("balls") or stat.get("runs")):
            continue
        value = F.stamina(view, p["roster_id"])
        bowlers.append({"name": p["name"], "wickets": stat.get("wickets", 0),
                        "runs": stat.get("runs", 0), "overs": S._overs(stat.get("balls", 0)),
                        "maidens": stat.get("maidens", 0), "meter": round(value),
                        "mood": F.stamina_label(value)})
    n = len(view["over_runs"])
    first = max(0, n - RECENT)
    return {"batters": batters, "bowlers": bowlers,
            "stand": [view.get("partnership_runs", 0), view.get("partnership_balls", 0)],
            "overs": [{"n": i + 1, "runs": view["over_runs"][i], "wickets": view["over_wkts"][i]}
                      for i in range(first, n)]}


# ── commentary ───────────────────────────────────────────────────────

def _feed(state):
    """Newest first, an innings at a time: ball by ball for the innings in
    progress of a Mini Test, spells for a Classic, the wickets of any other."""
    groups, view = [], state["view"]
    for inn in reversed(_all_innings(state)):
        live = view is not None and inn["n"] == state["innings_no"]
        if T.is_state(state):
            items = [_spell_item(s) for s in state.get("spells") or [] if s["n"] == inn["n"]]
        else:
            items = [i for i in map(_ball_item, view.get("commentary_log") or []) if i] if live else []
        items = list(reversed(items))[:FEED] or _wickets(inn)
        if items or live:
            groups.append({"title": f"{state['teams'][inn['bat']]['name']} · "
                                    f"{M.innings_label(state, inn['n'])}", "items": items})
    return groups


def _wickets(inn):
    """The fall of wickets as commentary, for an innings whose balls are gone."""
    how = {p["name"]: (inn["bat_stats"].get(str(p["roster_id"])) or {})
           for p in inn["batting_order"]}
    return [{"kind": "wicket", "at": over, "score": f"{runs}/{w}",
             "text": f"{name} {_out(how.get(name) or {})}".strip()}
            for runs, w, name, over in reversed(inn["fow"])]


def _out(stat):
    said = stat.get("dismissal") or stat.get("how_out") or "out"
    return f"{said} {stat.get('runs', 0)} ({stat.get('balls', 0)})"


def _spell_item(s):
    overs = s["to"] - s["from"] + 1
    return {"kind": "spell", "at": f"Day {s['day']} · {s['session']}", "score": s["score"],
            "text": s["head"],
            "note": (f"Overs {s['from']}–{s['to']} · {s['runs']}/{s['wickets']}" if overs > 0 else ""),
            "plans": f"{s['plan']} field v {s['tempo']}" if s.get("plan") else "",
            "events": [{"at": at, "icon": story.emoji(k), "text": text}
                       for at, k, text in s["events"]]}


def _ball_item(e):
    kind = _CARDS.get(e.get("type"))
    if kind == "over":
        return {"kind": "over", "at": str(e["overNumber"]), "text": story.count(e["runsScored"], "run"),
                "score": f"{e['totalRuns']}/{e['totalWickets']}"}
    if kind or e.get("runs") is None:               # a line with no ball to it
        return {"kind": kind, "at": e.get("over"), "text": e.get("text") or ""} if kind else None
    runs = int(e["runs"])
    extra = _EXTRAS.get(e.get("eventKey"))
    badge = "W" if e.get("isWicket") else extra or str(runs)
    look = ("wicket" if e.get("isWicket") else "extra" if extra else
            {0: "dot", 4: "four", 6: "six"}.get(runs, "run"))
    return {"kind": "ball", "at": e["over"], "badge": badge, "look": look,
            "text": e.get("text") or "", "score": e.get("score")}


# ── days and result ──────────────────────────────────────────────────

def _days(state):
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


def _result(state):
    best = S.player_of_the_match(state)
    return {"text": state["result"]["text"], "winner": state["result"]["winner"],
            "note": story.finish_line(state) if T.is_state(state) else "",
            "potm": {"name": best["name"], "side": best["idx"],
                     "stats": _figures(best)} if best else None}


def _figures(best):
    return " & ".join(
        ([f"{best['runs']} ({best['balls']})"] if best["batted"] else [])
        + ([f"{best['wickets']}/{best['conceded']}"] if best["bowled"] else []))


# ════════════════════════════════════════════════════════════════════
# A finished match, off its cards
# ════════════════════════════════════════════════════════════════════

def finished(session, match):
    """The same page from the stored cards, or ``None`` when there are none."""
    cards = delivery.load_cards(match.id, session)
    poster = next((c["payload"] for c in cards if c["card_type"] == delivery.CARD_SUMMARY), None)
    if not poster:
        return None
    pairs = {}
    for card in cards:
        if card["card_type"] in (delivery.CARD_BATTING, delivery.CARD_BOWLING):
            pairs.setdefault(card["innings"], {})[card["card_type"]] = card["payload"]
    teams = [{"name": name, "code": name, "emoji": "", "captain": poster["captains"][i], "xi": []}
             for i, name in enumerate(poster["sides"])]
    innings = []
    for n, inn in enumerate(poster["innings"], 1):
        bat = pairs.get(n, {}).get(delivery.CARD_BATTING) or {}
        bowl = pairs.get(n, {}).get(delivery.CARD_BOWLING) or {}
        innings.append(_stored_innings(n, inn, bat, bowl))
        if not teams[inn["side"]]["xi"]:
            teams[inn["side"]]["xi"] = [{"name": r["name"], "rating": r.get("rating"), "role": "",
                                         "bowls": ""} for r in bat.get("batsmen_rows") or []]
    label = ("Grand Final" if poster.get("final") else
             next((name for name in sorted(R.labels(), key=len, reverse=True)
                   if name.lower() in str(poster.get("place") or "").lower()), "Test"))
    return _page(
        match.id, label=label, final=bool(poster.get("final")), league=None, describe="",
        venue=match.stadium, status="completed", teams=teams, innings=innings, now=None,
        chat_id=match.chat_id,
        feed=[{"title": f"{teams[i['bat']]['name']} · {i['label']}", "items": [
            {"kind": "wicket", "at": w["over"], "score": f"{w['runs']}/{w['wicket']}",
             "text": f"{w['name']} {_stored_out(i, w['name'])}"}
            for w in reversed(i["fow"]) if w["name"]]}
            for i in reversed(innings) if any(w["name"] for w in i["fow"])],
        days=[{"day": n, "score": d["line"], "note": "", "sessions": []}
              for n, d in enumerate(poster["days"], 1)],
        result={"text": poster["result"], "winner": poster["winner"], "note": poster.get("note") or "",
                "potm": {"name": poster["potm_name"], "side": poster["potm_side"],
                         "stats": poster["potm_stats"]} if poster.get("potm_name") else None})


def _stored_innings(n, inn, bat, bowl):
    names = bat.get("fow_names") or []
    fow = [{"runs": runs, "wicket": w, "name": names[i] if i < len(names) else "", "over": over}
           for i, (w, runs, over) in enumerate(bat.get("fall_of_wickets") or [])]
    return {
        "n": n, "bat": inn["side"], "label": f"{'1st' if inn['turn'] == 1 else '2nd'} innings",
        "runs": inn["runs"], "wickets": inn["wickets"], "overs": inn["overs"],
        "score": inn["score_text"], "live": False,
        "how": _how({**inn, "n": n}, False, inn.get("follow_on")),
        "rate": bat.get("run_rate"), "batting": bat.get("batsmen_rows") or [],
        "bowling": bowl.get("bowlers_rows") or [],
        "extras": (bat.get("extras_dict") or {}).get("total"), "fow": fow, "stands": []}


def _stored_out(inn, name):
    row = next((r for r in inn["batting"] if r["name"] == name), None)
    return f"{row['dismissal']} {row['runs']} ({row['balls']})" if row else "out"
