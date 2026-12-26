"""Public, read-only presentation of the tournament's recorded evidence.

Both Telegram and web use the same scorecard selection and aggregation. Never
serialize raw evidence, user identifiers, or qualification snapshot inputs.
"""
import json
from collections import Counter

from services import qualification_history as Q, tournament_stats_evidence as E
from services import tournament_service as TS

BOARD = {"positions", "impact", "fights", "rating", "gender", "hands", "overs",
         "firstball", "toss", "manager", "coverage"}
CATEGORIES = BOARD | {"fielding", "qual", "qualmin", "fairplay", "dependency", "investment"}


def cards(session, tour, category):
    from models import TournamentMatch
    eligible = session.query(TournamentMatch.id, TournamentMatch.match_id).filter(
        TournamentMatch.tournament_id == tour.id, TournamentMatch.status == "completed",
        TournamentMatch.is_simulated.is_(False),
        (TournamentMatch.result_type != "no_result") | TournamentMatch.result_type.is_(None)).all()
    duplicates = Counter(m.match_id for m in eligible if m.match_id is not None)
    ids = {m.id for m in eligible if m.match_id is None or duplicates[m.match_id] == 1}
    full = category in ("coverage", "overs", "hands", "firstball")
    return ((m, lines) for m, lines in TS.match_scorecards(session, tour.id, short=not full)
            if m.id in ids and lines), len(eligible)


def qualification_snapshot(session, tour, fixture=None):
    """Newest revision for a selected fixture, or newest snapshot overall."""
    from models import TournamentQualificationSnapshot as Snapshot
    query = session.query(Snapshot).filter_by(tournament_id=tour.id)
    if fixture is not None:
        query = query.filter_by(fixture_id=fixture)
    return query.order_by(Snapshot.id.desc()).first()


def fairplay_rows(session, tour):
    from models import TournamentStrictDay, TournamentTeam
    by_team = {}
    for row in session.query(TournamentStrictDay).filter_by(tournament_id=tour.id):
        counts = by_team.setdefault(row.team_id, Counter())
        if row.status == "missed" and row.decided_at is not None:
            counts["confirmed"] += 1
        elif row.status in ("excused", "completed"):
            counts[row.status] += 1
        else:
            counts["other"] += 1
        counts["recorded"] += 1
    teams = {t.id: t.name for t in session.query(TournamentTeam).filter_by(tournament_id=tour.id)}
    return [(teams.get(tid, "Team"), c) for tid, c in
            sorted(by_team.items(), key=lambda item: (item[1]["confirmed"], teams.get(item[0], "")))]


def table(title, columns, rows):
    return dict(title=title, columns=columns, rows=list(rows))


def _payload(category, tables=(), note="", **more):
    return dict(category=category, tables=list(tables), note=note, **more)


def _rank(rows, group, metric, title, *, minimum=1, matches=0, limit=30, label="Player", extra=(), heading=None):
    eligible = [r for r in rows.get(group, ()) if r[metric] >= minimum and r["matches"] >= matches]
    ranked = E._figures(eligible, metric, limit)
    return table(title, [label, heading or metric.title(), *(name for name, _ in extra)],
                 ([r["name"], r[metric], *(r[key] for _, key in extra)] for r in ranked))


def _board(session, tour, category, rating_limit):
    selected, total = cards(session, tour, category)
    data = E.summarize(selected, category, rating_limit=rating_limit)
    rows, counts = data["groups"], data["counts"]
    tables = []
    note = "Only recorded evidence is included. Missing observations are not zero."
    if category == "positions":
        def lead():
            for pos, players in sorted(rows.items()):
                for p in E._figures(players, "runs", 5):
                    yield [pos, p["name"], p["runs"], p["matches"]]
        tables.append(table("Leading batters at each position", ["Position", "Player", "Runs", "Innings"], lead()))
        positions = sorted({p for values in counts.values() for p, _ in values})
        tables.append(table("Distinct batters tried by team", ["Team", *[f"No. {p}" for p in positions], "Extra batters*"],
                            ([team, *[tally.get(p) for p in positions], sum(max(0, n-1) for n in tally.values())]
                             for team, tally in sorted((team, Counter(pos for pos, _ in values))
                                                       for team, values in counts.items()))))
        note += " *Additional distinct batters per observed position beyond the first; not chronological changes."
    elif category == "impact":
        for metric, title in (("runs", "Runs as Impact Player"), ("wickets", "Wickets as Impact Player"),
                              ("wins", "Wins after entering as Impact Player"), ("potm", "POTM as Impact Player")):
            tables.append(_rank(rows, "impact", metric, title, extra=(("Appearances", "matches"),)))
        note += " Counts only explicitly recorded substitutes, never ordinary XI appearances."
    elif category == "rating":
        for metric in ("runs", "wickets"):
            tables.append(_rank(rows, "rating", metric, f"Most {metric} at ≤{rating_limit} OVR",
                                extra=(("Appearances", "matches"),)))
        note += " Ratings are match-time card ratings, not today's revised rating."
    elif category == "gender":
        tables.append(table("Recorded male and female players", ["Gender", "Appearances", "Runs", "Wickets", "Batting SR"],
                            ([r["name"], r["matches"], r["runs"], r["wickets"],
                              round(100*r["runs"]/r["balls"], 1) if r["balls"] else None]
                             for r in rows.get("gender", []))))
        note += " Only explicitly recorded male/female metadata; unknowns excluded."
    elif category == "fights":
        tables.append(_rank(rows, "fights", "matches", "Repeated escalated exchanges", label="Players", heading="Exchanges"))
        tables.append(table("Most involved cards", ["Player", "Team", "Exchanges"],
                            ([name, team, n] for (team, _, name), n in counts["players"].most_common(30))))
        note += " Fictional CMU simulated incidents, not real-world player behaviour."
    elif category == "hands":
        for hand in ("RHB", "LHB"):
            tables.append(_rank(rows, hand, "wickets", f"Most wickets against {hand}",
                                extra=(("Legal balls", "balls"), ("Runs conceded", "conceded"))))
        note += " Uses reconciled innings with explicit batting-hand data."
    elif category == "overs":
        numbers = sorted({int(k.split()[1]) for k in rows})
        for prefix, metric in (("bat", "runs"), ("bowl", "wickets")):
            tables.append(table(f"Most {metric} by over", ["Over", "Player", metric.title()],
                                ([over, r["name"], r[metric]] for over in numbers
                                 for r in E._figures([p for p in rows.get(f"{prefix} {over}", [])
                                                      if p[metric] > 0], metric, 5))))
        note += " Reconciled innings only; up to five leaders per over."
    elif category == "firstball":
        for group, title in (("match", "First legal ball of the match"),
                             ("bowler", "First legal ball of a bowler's innings"),
                             ("spell", "First legal ball of a spell")):
            tables.append(_rank(rows, group, "wickets", title, extra=(("Opportunities", "balls"),)))
        note += " Wides/no-balls do not consume the first legal ball. Spell boundaries require recorded evidence."
    elif category == "toss":
        entries = E._figures(rows.get("toss", []), "wins", 100)
        columns = ["Team", "Won", "Lost", "Recorded tosses"]
        values = lambda r: [r["name"], r["wins"], r["matches"]-r["wins"], r["matches"]]
        tables.append(table("Most tosses won", columns, (values(r) for r in entries)))
        tables.append(table("Most tosses lost", columns, (values(r) for r in
                            sorted(entries, key=lambda r: (r["wins"]-r["matches"], r["name"])))))
    elif category == "manager":
        eligible = [r for r in rows.get("manager", []) if r["matches"] >= 2]
        columns = ["Manager", "Matches", "Wins", "Runs", "Wickets", "Win %"]
        values = lambda r: [r["name"], r["matches"], r["wins"], r["runs"], r["wickets"],
                            round(100*r["wins"]/r["matches"], 1)]
        for metric in ("runs", "wickets"):
            tables.append(table(f"Most {metric}", columns, (values(r) for r in E._figures(eligible, metric, 30))))
            tables.append(table(f"Least {metric}", columns, (values(r) for r in
                                sorted(eligible, key=lambda r: (r[metric], r["name"]))[:30])))
        tables.append(table("Most wins", columns, (values(r) for r in E._figures(eligible, "wins", 30))))
        note += " Minimum two managed matches; sides with recorded handovers excluded. Totals are not ability ratings."
    elif category == "coverage":
        tables.append(table("Recorded fields", ["Evidence", "Matches", "Eligible matches"],
                            ([field.replace("_", " ").title(), counts["coverage"][field], total]
                             for field in ("match_evidence", "record_detail", "match_potm", "sledging",
                                           "impact", "batting_positions", "toss"))))
    return _payload(category, tables, note, covered=data["covered"], total=total)


def _fielding(session, tour):
    from services import statstour_fielding as F, statstour_advanced as A
    boards, coverage = F.leaderboards(session, tour, A.Query(), ((), (), ()), "")
    tables = []
    for key, (title, metric, _) in F.BOARDS.items():
        cols = ["Player", "Team", metric]
        if key == "costly":
            cols += ["Batter", "Dropped on", "Final score"]
            extra = ("batter", "on", "final")
        else:
            cols += ["Recorded matches"]
            extra = ("coverage",)
            if key == "safe":
                cols += ["Chances"]
                extra += ("chances",)
        tables.append(table(title, cols, ([r["name"], r["team"], r["value"], *(r[k] for k in extra)]
                                         for r in boards[key])))
    return _payload("fielding", tables,
                    f"Drop evidence: {coverage['drops']}/{coverage['matches']} matches. Catch-rate ranking needs {F.MIN_CHANCES} recorded chances. "
                    "Cost is the batter's final score minus their score before the drop (including runs on the drop ball), not team runs. "
                    "Repeated chances are separate events; never add overlapping costs.",
                    covered=coverage["evidence"], total=coverage["matches"])


def _qualification(session, tour, category, model, fixture):
    from models import TournamentQualificationSnapshot as Snapshot
    if category == "qualmin":
        rows, computed, recorded = Q.minimum_qualified(session, tour, model)
        return _payload(category, [table("Lowest saved estimate among eventual qualifiers",
                        ["Team", "Stage", "After match", "Chance %", "Lower %", "Upper %", "Proof"],
                        ([r[k] for k in ("team", "stage", "fixture", "chance", "lower", "upper", "proof")]
                         for r in rows))],
                        "Only published receiving-stage membership proves qualification. Forecast estimates, not NRR probabilities.",
                        covered=computed, total=recorded)
    snapshots = session.query(Snapshot.fixture_id, Snapshot.fixture_no).filter_by(tournament_id=tour.id).order_by(Snapshot.id.desc()).all()
    options = dict()
    for fid, number in snapshots:
        options.setdefault(fid, number or fid)
    snap = qualification_snapshot(session, tour, fixture)
    result = _payload(category, fixtures=[dict(id=fid, number=no) for fid, no in options.items()])
    if snap is None:
        result["note"] = "No captured forecast for this fixture/tournament. Historic odds are not invented."
    elif snap.computed_at is None:
        result["note"] = "Forecast inputs saved; the background worker has not calculated the estimates yet."
    else:
        try:
            data = json.loads(snap.forecast_json or "{}")
        except (ValueError, TypeError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        forecast = (data.get("models") or {}).get(model)
        if not data.get("available") or not forecast:
            result["note"] = "Forecast unavailable for this snapshot/model."
        else:
            labels = list(dict.fromkeys(c["label"] for row in forecast["teams"] for c in row["cutoffs"]))
            def chance(row, label):
                entry = next((e for e in row["cutoffs"] if e["label"] == label), {})
                return entry.get("chance")
            def value(row):
                return chance(row, forecast["primary"])
            ordered = sorted(forecast["teams"], key=lambda r: -(value(r) if value(r) is not None else -1))
            result["tables"] = [table(f"{data['stage']} · after M{snap.fixture_no or snap.fixture_id}",
                                      ["Team", *[f"{label} %" for label in labels]],
                                      ([data["teams"].get(str(r["id"]), "Team"), *(chance(r, label) for label in labels)]
                                       for r in ordered))]
            result["note"] = f"{model.title()} model · {data['samples']:,} samples. {forecast['nrr_note']} A sampled zero is not proof of elimination."
    if snap:
        result["fixture"] = snap.fixture_id
        result["captured_at"] = snap.captured_at.isoformat()
    return result


def _dependency(session, tour, team, players, threshold):
    from models import TournamentTeam
    if team is None and not players:
        return _payload("dependency", note="Choose a team and players who must all have batted at or below your run threshold.")
    selected = session.query(TournamentTeam).filter_by(tournament_id=tour.id, id=team).one_or_none()
    if selected is None or not players:
        raise ValueError("Choose a team in this tournament and at least one player.")
    chosen, total = cards(session, tour, "dependency")
    wins, losses, ties, unknown = E.dependency(chosen, selected.name, players, threshold)
    return _payload("dependency", [table("Matching fixtures", ["Match", "Result", *players],
                    ([f"M{no}", label, *scores] for label, matches in (("Win", wins), ("Loss", losses), ("Tie", ties))
                     for no, scores in matches))],
                    "Every selected player must actually bat and score at or below the threshold. Did-not-bat and unknown evidence are not treated as zero.",
                    summary={"Wins": len(wins), "Losses": len(losses), "Ties": len(ties),
                             "Team matches with missing batting evidence": unknown}, total=total)


def report(session, tour, category, *, rating_limit=85, model="neutral", fixture=None, team=None,
           players=(), threshold=30, source="all"):
    """Validated request args in; compact, public presentation out."""
    if category == "investment":
        from services.stats_hub import investment
        return investment.report(session, tour, source)
    if category in BOARD:
        return _board(session, tour, category, rating_limit)
    if category == "fielding":
        return _fielding(session, tour)
    if category in ("qual", "qualmin"):
        return _qualification(session, tour, category, model, fixture)
    if category == "fairplay":
        data = fairplay_rows(session, tour)
        return _payload(category, [table("Verified daily discipline",
                        ["Team", "Confirmed breaches", "Recorded days", "Completed", "Excused", "Other"],
                        ([name, c["confirmed"], c["recorded"], c["completed"], c["excused"], c["other"]]
                         for name, c in data))],
                        "Unresolved days are not breaches. This is not an automatic award; an approved scoring policy is required.")
    if category == "dependency":
        return _dependency(session, tour, team, players, threshold)
    raise ValueError("Unknown evidence category.")
