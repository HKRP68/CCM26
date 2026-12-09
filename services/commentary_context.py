"""Deterministic cricket context facts; no new query on match path."""


def tournament_story(tour):
    if tour.get("official_final") or tour.get("recorded"):
        return []
    names = {r["id"]: r["short_name"] for r in tour.get("rows", [])}
    rows = []
    for team, preview in tour.get("point_preview", {}).items():
        if team not in names:
            continue
        points, best, worst = preview
        if team in points:
            rows.append(f"{names[team]}: a win in this fixture gives {points[team]:g} points; "
                        f"position {best}–{worst} on points before tiebreaks, with other results unchanged.")
    return rows[:2]


def rivalry(fixtures, live):
    pair = {live.get("batting_team"), live.get("bowling_team")}
    if None in pair or len(pair) != 2:
        return None
    games = [g for g in fixtures if g.get("status") == "completed"
             and g.get("match_id") != live.get("id")
             and not g.get("simulated") and g.get("result_type") == "win"
             and {g.get("team1"), g.get("team2")} == pair
             and g.get("winner") in pair]
    if not games:
        return None
    wins = {team: sum(g["winner"] == team for g in games) for team in sorted(pair)}
    return {"matches": len(games), "wins": wins,
            "note": "Recorded decisive meetings in this series only; ties, no-results and simulated fixtures excluded."}


def player_history(players, name):
    rows = [r for r in players if r.get("name", "").casefold() == name.casefold()]
    if len(rows) != 1 or rows[0].get("ambiguous_identity") is not False:
        return None
    row = rows[0]
    return {"name": row["name"], "runs": row.get("runs"), "wickets": row.get("wickets"),
            "matches": row.get("matches"), "note": "Published recorded totals only; current live score not added."}
