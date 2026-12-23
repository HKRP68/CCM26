"""3TC scorecards. Keep both opposing bowling sides on each innings card."""

import html

from services import scorecard_delivery as delivery, threetc_match as T
from services.threetc_theme import colours


def _figures(stat, fields):
    return {key: int(stat.get(key) or 0) for key in fields}


def _title(data):
    return "3TC Classic" if data.get("classic") else "3TC"


def half_line(team):
    return f"Half 1  {team['half_runs']}/{team['half_wickets']}"


def innings_card(state, number):
    idx = state["bat_order"][number - 1]
    team = state["teams"][idx]
    paint = colours(state["teams"])
    view = state["innings_archive"][str(idx)]
    batting = []
    for pos, player in enumerate(view["batting_order"]):
        stat = view["bat_stats"][str(player["roster_id"])]
        if (pos >= view["next_batsman_idx"] and not stat["balls"]
                and not stat.get("out") and not stat.get("batted")):
            continue
        dismissal = (stat.get("dismissal") or stat.get("how_out") or "out"
                     if stat.get("out") else "not out")
        batting.append(dict(name=player["name"], dismissal=dismissal,
                            **_figures(stat, ("runs", "balls", "fours", "sixes"))))

    bowling = []
    tc = view["threetc"]
    for opponent in tc["pair"]:
        pool = tc["pools"][str(opponent)]
        rows = []
        for player in pool["xi"]:
            rid = str(player["roster_id"])
            stat = pool["stats"][rid]
            if stat["balls"] or stat["runs"] or stat["wickets"]:
                rows.append(dict(name=player["name"], rid=rid,
                                 **_figures(stat, ("balls", "runs", "wickets", "maidens", "dots"))))
        if rows:
            bowling.append(dict(name=state["teams"][opponent]["name"], idx=opponent,
                                color=paint[opponent], rows=rows))

    payload = dict(mode=T.MODE, number=number, match_id=state["match_id"], idx=idx,
                   name=team["name"], runs=team["bat_runs"], wickets=team["bat_wickets"],
                   overs=team["bat_overs"], balls=team["bat_balls"], extras=view["extras_total"],
                   batting=batting, bowling=bowling, fow=view.get("fow") or [],
                   color=paint[idx], total_overs=state["overs"])
    if state.get("classic"):
        payload.update(classic=True, half_runs=team["half_runs"], half_wickets=team["half_wickets"])
    return dict(match_id=state["match_id"], card_type=delivery.CARD_BATTING,
                innings=number, payload=payload,
                caption=f"🏏 <b>{_title(state)} · Innings {number}</b> · {html.escape(team['name'])} "
                        f"{team['bat_runs']}/{team['bat_wickets']} ({team['bat_overs']})")


def final_cards(state, ranking=None):
    """Rebuild all three innings on finish, including any missed at a break."""
    cards = [innings_card(state, i + 1) for i in range(T.NUM_TEAMS)]
    by_team = {c["payload"]["idx"]: c["payload"] for c in cards}
    # Roster IDs can overlap across teams. Within a team the same bowler can
    # appear in two innings. Add legal balls before formatting the overs.
    figures = [{} for _ in state["teams"]]
    for innings in by_team.values():
        for group in innings["bowling"]:
            for row in group["rows"]:
                stats = figures[group["idx"]].setdefault(
                    row["rid"], dict(name=row["name"], balls=0, runs=0, wickets=0))
                for key in ("balls", "runs", "wickets"):
                    stats[key] += row[key]

    ranking = ranking or {}
    teams = []
    for idx, place in T.placements(state).items():
        inn = by_team[idx]
        bats = sorted(inn["batting"], key=lambda r: (-r["runs"], r["balls"]))[:2]
        bowls = sorted(figures[idx].values(),
                       key=lambda r: (-r["wickets"], r["runs"], -r["balls"]))[:2]
        captain = (state.get("user_names") or {}).get(str(state["teams"][idx]["user_tg"]))
        teams.append(dict(name=inn["name"], idx=idx, captain=captain, place=place,
                          runs=inn["runs"], wickets=inn["wickets"], overs=inn["overs"],
                          balls=inn["balls"], color=inn["color"],
                          bat=bats[0] if bats else None, bowl=bowls[0] if bowls else None,
                          bats=bats, bowls=bowls,
                          fours=sum(r["fours"] for r in inn["batting"]),
                          sixes=sum(r["sixes"] for r in inn["batting"]), rating=ranking.get("by_team", {}).get(idx)))
        if state.get("classic"):
            teams[-1].update(half_runs=inn["half_runs"], half_wickets=inn["half_wickets"])
    payload = dict(mode=T.MODE, match_id=state["match_id"], teams=teams,
                   league=state.get("league_name"), pitch=state.get("pitch_type"),
                   overs=state["overs"], result=state["result_text"], ranked=ranking.get("rated"))
    if state.get("classic"):
        payload.update(classic=True, shootouts=state.get("shootouts", []))
    cards.append(dict(match_id=state["match_id"], card_type=delivery.CARD_SUMMARY,
                      innings=delivery.WHOLE_MATCH, payload=payload,
                      caption=f"🏆 <b>{_title(state)} · Match Summary</b> · #{state['match_id']}"))
    return cards


def overs(balls):
    return f"{balls // 6}.{balls % 6}"


def bat_line(row):
    star = "*" if row["dismissal"] == "not out" else ""
    return f"{row['runs']}{star} ({row['balls']})"


def bowl_line(row):
    return f"{row['wickets']}/{row['runs']} ({overs(row['balls'])})"


def text_card(data):
    """Telegram HTML fallback for one photo, bounded even with long names."""
    def label(name):
        return html.escape(str(name)[:45], quote=False)

    if "teams" in data:
        lines = [f"🏆 <b>{_title(data)} · Match Summary</b>"]
        for team in data["teams"]:
            lines.append(f"{team['place']}. {label(team['name'])}  "
                         f"{team['runs']}/{team['wickets']} ({team['overs']})")
            if data.get("classic"):
                lines[-1] += " · " + half_line(team)
            info = team.get("rating")
            if info:
                lines[-1] += f" · {info['after']} ({info['delta']:+d})"
        lines.append(html.escape(data["result"], quote=False))
    else:
        lines = [f"<b>{label(data['name'])} · {data['runs']}/{data['wickets']} "
                 f"({data['overs']})</b>"]
        if data.get("classic"):
            lines.insert(0, "3TC Classic · " + half_line(data))
        for row in data["batting"]:
            lines.append(f"{label(row['name'])}  {bat_line(row)}  {label(row['dismissal'])}")
        lines.append(f"Extras {data['extras']}")
        for group in data["bowling"]:
            lines.append(f"\n<b>{label(group['name'])} · Bowling</b>")
            for row in group["rows"]:
                lines.append(f"{label(row['name'])}  {bowl_line(row)}")
    return "\n".join(lines)
