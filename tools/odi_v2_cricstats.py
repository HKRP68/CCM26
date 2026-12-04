"""Validate the Cricsheet-derived CricStats archive as a historical test source.

Reads only the Cricsheet match, innings and delivery tables. DuckDB is an
optional offline dependency. Wikipedia tables are outside this adapter.
"""

import argparse
from collections import Counter, defaultdict
from itertools import groupby
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from tools.odi_v2_reference import (
    ATTRIBUTION, LICENCE, TRAIN_START, VALIDATION_START, TEST_START, TEST_END,
    Cohort, digest, encoded, read_regulation, sha, write,
)


TABLES = ("matches", "innings", "deliveries")
SOURCE = "https://github.com/patilamay/cricstats/releases/tag/data"


def archive_tables(connection, archive_path, directory):
    with ZipFile(archive_path) as archive:
        notice = archive.read("README.md").decode()
        if "Cricsheet" not in notice or "ODC-BY 1.0" not in notice:
            raise ValueError("Missing Cricsheet provenance in archive README")
        for table in TABLES:
            name = f"parquet/{table}.parquet"
            file = Path(directory) / f"{table}.parquet"
            file.write_bytes(archive.read(name))
            connection.register(table, connection.read_parquet(str(file)))
    return notice


def select(connection, query, parameters):
    cursor = connection.execute(query, parameters)
    columns = [field[0] for field in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def innings_doc(row, balls):
    entries = []
    if len({(b["over_no"], b["ball_in_over"]) for b in balls}) != len(balls):
        raise ValueError("duplicate_delivery_position")
    for number, deliveries in groupby(balls, key=lambda ball: ball["over_no"]):
        over = []
        for ball in deliveries:
            extras = {key: ball[key] for key in ("wides", "noballs", "byes", "legbyes", "penalty") if ball[key]}
            if (ball["legal_ball"] is None) != bool(extras.get("wides") or extras.get("noballs")):
                raise ValueError("legal_ball_mismatch")
            batter = ball["batter_id"] or ball["batter"]
            bowler = ball["bowler_id"] or ball["bowler"]
            non_striker = ball["non_striker_id"] or ball["non_striker"]
            event = {"batter": batter, "bowler": bowler, "non_striker": non_striker,
                     "runs": {"batter": ball["runs_batter"], "extras": ball["runs_extras"],
                              "total": ball["runs_total"], "non_boundary": bool(ball["non_boundary"])}}
            if not all((batter, bowler, non_striker)):
                raise ValueError("missing_player")
            if extras:
                event["extras"] = extras
            if ball["is_wicket"]:
                kind = ball["wicket_kind"]
                out = ball["player_out_id"] or ball["player_out"]
                if not kind or not out:
                    raise ValueError("missing_dismissal")
                event["wickets"] = [{"kind": kind, "player_out": out}]
            over.append(event)
        entries.append({"over": number, "deliveries": over})
    result = {"team": row["batting_team"], "overs": entries}
    if row["target_overs"] is not None:
        result["target"] = {"overs": row["target_overs"], "runs": row["target_runs"]}
    return result


def reconcile(match, rows, balls, completion):
    if match["is_no_result"] or not (match["winner"] or match["is_tie"]):
        raise ValueError("incomplete")
    outcome = {"winner": match["winner"], "result": "tie" if match["is_tie"] else None}
    if any(mark in (match["result"] or "").lower() for mark in ("d/l", "dls", "duckworth", "vjd")):
        outcome["method"] = True
    innings = []
    for row in rows:
        number = row["innings_no"]
        entry = innings_doc(row, balls[number])
        verified = completion.get(str(number))
        if verified:
            if verified["unavailable"] != 1 or row["wickets"] != 9 or not verified.get("source"):
                raise ValueError("invalid_completion_annotation")
            entry["unavailable_batters"] = 1
        innings.append(entry)
    doc = {"info": {"overs": 50, "balls_per_over": match["balls_per_over"], "outcome": outcome,
                    "teams": [match["team1"], match["team2"]], "venue": match["venue"],
                    "event": {"name": match["event"]}}, "innings": innings}
    _, records = read_regulation(doc)
    for row, (_, legal, runs, wickets) in zip(rows, records):
        if (row["legal_balls"], row["runs"], row["wickets"]) != (legal, runs, wickets):
            raise ValueError("innings_total_mismatch")
        if row["penalty"] != sum(ball["penalty"] for ball in balls[row["innings_no"]]):
            raise ValueError("off_delivery_penalty")
    players = {}
    for i, rows in enumerate(balls.values()):
        batting = innings[i]["team"]
        players[batting] = list(dict.fromkeys(
            [p["batter_id"] or p["batter"] for p in rows] + [p["non_striker_id"] or p["non_striker"] for p in rows]))
    doc["info"]["players"] = players
    return doc, records


def strength_updates(by_day, strength):
    deltas = Counter()
    for match in by_day:
        a, b = match["team1"], match["team2"]
        result = match["winner"]
        if match["is_tie"] or result in (a, b):
            edge = max(-3.0, min(3.0, (strength[a] - strength[b]) / 15))
            win = 0.5 if match["is_tie"] else float(result == a)
            change = 1.6 * (win - 1 / (1 + 2.71828 ** -edge))
            deltas[a] += change
            deltas[b] -= change
    for name, shift in deltas.items():
        strength[name] += shift


def build(connection, split_name, pins, completions):
    first, end = (TEST_START, TEST_END) if split_name == "test" else (VALIDATION_START, TEST_START)
    matches = select(connection,
                     "SELECT * FROM matches WHERE competition_id='odi-m' AND start_date >= ? AND start_date < ? "
                     "ORDER BY start_date, match_id", [TRAIN_START, end])
    innings_data = select(connection, "SELECT i.* FROM innings i JOIN matches m USING(match_id) "
                          "WHERE m.competition_id='odi-m' AND m.start_date >= ? AND m.start_date < ? "
                          "AND NOT i.is_super_over ORDER BY i.match_id, i.innings_no", [first, end])
    deliveries = select(connection, "SELECT d.* FROM deliveries d JOIN matches m USING(match_id) "
                        "JOIN innings i ON i.match_id=d.match_id AND i.innings_no=d.innings_no "
                        "WHERE m.competition_id='odi-m' AND m.start_date >= ? AND m.start_date < ? "
                        "AND NOT i.is_super_over ORDER BY d.match_id, d.innings_no, d.over_no, d.ball_in_over", [first, end])
    innings_by_id = {key: list(group) for key, group in groupby(innings_data, key=lambda row: row["match_id"])}
    by_id = {key: {inn: list(ds) for inn, ds in groupby(group, key=lambda row: row["innings_no"])}
             for key, group in groupby(deliveries, key=lambda row: row["match_id"])}
    cohort, excluded, strength = Cohort(), Counter(), defaultdict(float)
    used_ids, fingerprints = set(), set()
    forbidden_ids = set(pins["training_ids"])
    if split_name == "test":
        forbidden_ids.update(pins["development_ids"])
    for day, group in groupby(matches, key=lambda row: row["start_date"].isoformat()):
        by_day = list(group)
        if day >= first:
            for match in by_day:
                mid = match["match_id"]
                if mid in forbidden_ids:
                    raise ValueError(f"Match {mid} appears in the frozen development data and {split_name}")
                if mid in used_ids:
                    excluded["duplicate_id"] += 1
                    continue
                used_ids.add(mid)
                try:
                    doc, records = reconcile(match, innings_by_id.get(mid, []), by_id.get(mid, {}), completions.get(mid, {}))
                except (KeyError, ValueError, TypeError) as exc:
                    key = str(exc) if type(exc) is ValueError and str(exc).isidentifier() else "unreconciled"
                    excluded[key] += 1
                    continue
                fingerprint = sha(encoded([day, doc["innings"]]))
                if fingerprint in fingerprints:
                    excluded["duplicate_deliveries"] += 1
                    continue
                fingerprints.add(fingerprint)
                cohort.add(mid, day, doc, doc["innings"], records, 0, fingerprint, strength)
        strength_updates(by_day, strength)
    return cohort, dict(excluded), len(used_ids)


def main():
    import duckdb

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--archive", type=Path, required=True)
    p.add_argument("--reference", type=Path, required=True)
    p.add_argument("--split", choices=("validation", "test"), required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--completions", type=Path, help="verified unavailable batters at an innings finish")
    args = p.parse_args()
    connection = duckdb.connect(config={"threads": 1})
    with TemporaryDirectory(prefix="ccm26-cricsheet-") as temp:
        notice = archive_tables(connection, args.archive, temp)
        ref = json.loads(args.reference.read_bytes())
        completions = json.loads(args.completions.read_bytes()) if args.completions else {}
        cohort, exclusions, source_n = build(connection, args.split, ref, completions)
    info = {"source": SOURCE, "archive_sha256": digest(args.archive), "base_reference_sha256": digest(args.reference),
            "source_notice": notice, "attribution": ATTRIBUTION, "license": LICENCE, "exclusions": exclusions,
            "source_matches": source_n,
            "verified_completions": completions,
            "splits": {args.split: {"matches": len(cohort.matches), "sha256": sha(encoded(cohort.manifest_rows)),
                                    "dates": [min(cohort.dates), max(cohort.dates)] if cohort.dates else []}}}
    write(args.out, dict(cohort.summary(), provenance=info))
    print(json.dumps({"eligible": len(cohort.matches), "source_matches": source_n,
            "verified_completions": completions, "exclusions": exclusions,
                      "dates": info["splits"][args.split]["dates"]}, indent=2))


if __name__ == "__main__":
    main()
