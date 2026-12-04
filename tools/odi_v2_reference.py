"""Build the chronological ODI V2 reference from Cricsheet JSON archives.

Example: python -m tools.odi_v2_reference --zip INPUT.zip --source SOURCE_URL
    --out DATA_DIR --evaluation-dir PRIVATE_DIR

The published directory contains training data only. Evaluation files are
written outside it, and the independent split requires an explicit --test run.
"""

import argparse
from collections import Counter, defaultdict
from datetime import date
import hashlib
import json
from pathlib import Path
from statistics import mean, pstdev
from zipfile import ZipFile

from engine.realism.context import chase_bucket, wickets_bucket
from tools.odi_reference import ATTRIBUTION, LICENCE, classify, digest, quantiles

TRAIN_START = "2016-01-01"
VALIDATION_START = "2025-01-01"
TEST_START = "2026-01-01"
TEST_END = "2026-12-01"
BALL_CHANGE = "2025-07-02"
WIDE_CHANGE = "2026-10-01"
CREDITED = {"bowled", "caught", "caught and bowled", "lbw", "stumped", "hit wicket"}
OUTCOMES = ("Dot", "Single", "Double", "Three", "Four", "Six", "Wicket", "Extras")


def encoded(data):
    return (json.dumps(data, sort_keys=True, separators=(",", ":")) + "\n").encode()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def split(day):
    if TRAIN_START <= day < VALIDATION_START:
        return "train"
    if VALIDATION_START <= day < TEST_START:
        return "validation"
    if TEST_START <= day < TEST_END:
        return "test"
    return None


def era(day):
    return "current_wide" if day >= WIDE_CHANGE else "one_ball_finish" if day >= BALL_CHANGE else "two_balls"


def verified_matches(paths, requested):
    """Resolve archive revisions before counting any delivery in a split."""
    indexed = defaultdict(list)
    exclusions = Counter()
    archives = []
    notices = set()
    for path in paths:
        archives.append({"file": path.name, "sha256": digest(path)})
        with ZipFile(path) as archive:
            for name in sorted(archive.namelist()):
                if not name.endswith(".json"):
                    if Path(name).name.lower() in {"readme.txt", "license.txt", "licence.txt"}:
                        notices.add(archive.read(name).decode("utf-8", errors="replace"))
                    continue
                match_id = Path(name).stem
                try:
                    doc = json.loads(archive.read(name))
                    info = doc["info"]
                    day = date.fromisoformat(info["dates"][0]).isoformat()
                    revision = int(doc["meta"]["revision"])
                    if not match_id.isdigit():
                        raise ValueError("noncanonical match id")
                except (KeyError, TypeError, ValueError, IndexError, UnicodeError):
                    exclusions["invalid_document"] += 1
                    continue
                if split(day) not in requested:
                    continue
                if (info.get("match_type"), info.get("gender"), info.get("team_type")) != (
                    "ODI", "male", "international"
                ):
                    exclusions["population"] += 1
                    continue
                indexed[match_id].append((revision, day, path, name, sha(encoded(doc))))
    return indexed, exclusions, archives, notices


def read_regulation(doc):
    info = doc["info"]
    innings = [row for row in doc.get("innings", []) if not row.get("super_over")]
    result = info.get("outcome", {})
    if info.get("balls_per_over") != 6 or len(innings) != 2 or not (
        result.get("winner") or result.get("result") == "tie"
    ):
        raise ValueError("incomplete")
    if set(info["teams"]) != {x["team"] for x in innings}:
        raise ValueError("team_mismatch")
    reduced = (info.get("overs") != 50 or bool(result.get("method"))
               or any(x.get("target", {}).get("overs", 50) != 50 for x in innings))
    if reduced:
        raise ValueError("reduced_or_adjusted")
    all_balls = []
    for innings_row in innings:
        if innings_row.get("miscounted_overs") or innings_row.get("penalty_runs"):
            raise ValueError("special_scoring")
        legal = runs = wickets = 0
        free_hit = False
        rows = []
        for over_no, over in enumerate(innings_row["overs"]):
            if over["over"] != over_no or legal != 6 * over_no or over_no >= 50:
                raise ValueError("over_sequence")
            for ball in over["deliveries"]:
                primary, is_legal, extra, outs = classify(ball, free_hit)
                scored = ball["runs"]
                ex = ball.get("extras") or {}
                if (scored["batter"] + scored["extras"] != scored["total"]
                        or sum(ex.values()) != scored["extras"]
                        or min(scored["batter"], scored["extras"]) < 0
                        or legal >= 300 or wickets >= 10 or len(outs) > 1):
                    raise ValueError("delivery_accounting")
                legal += is_legal
                runs += scored["total"]
                wickets += len(outs)
                rows.append((ball, primary, is_legal, extra, outs))
                free_hit = extra == "noballs" or (free_hit and extra == "wides")
        all_balls.append((rows, legal, runs, wickets))
    (_, b1, r1, w1), (_, b2, r2, w2) = all_balls
    chase = innings[1]
    exhausted_first = w1 + int(innings[0].get("unavailable_batters", 0)) >= 10
    exhausted_chase = w2 + int(innings[1].get("unavailable_batters", 0)) >= 10
    if (b1 < 300 and not exhausted_first) or (b2 < 300 and not exhausted_chase and r2 <= r1):
        raise ValueError("truncated")
    if chase.get("target", {}).get("runs", r1 + 1) != r1 + 1:
        raise ValueError("revised_target")
    if r1 != r2 and result.get("winner") != innings[int(r2 > r1)]["team"]:
        raise ValueError("result_mismatch")
    return innings, all_balls


def add_row(counter, primary, ball, legal, extra, outs):
    runs = ball["runs"]
    boundary = runs["batter"] in (4, 6) and not runs.get("non_boundary", False)
    counter.update({primary: 1, "deliveries": 1, "legal": int(legal), "runs": runs["total"],
                    "bat_runs": runs["batter"], "extras_runs": runs["extras"],
                    "wickets": len(outs), "bowler_wickets": sum(w["kind"] in CREDITED for w in outs),
                    "balls_faced": int(extra != "wides"), "boundaries": int(boundary)})


class Cohort:
    def __init__(self):
        self.nodes = defaultdict(Counter)
        self.extras = defaultdict(Counter)
        self.run_variants = defaultdict(Counter)
        self.metrics = defaultdict(Counter)
        self.dates = []
        self.manifest_rows = []
        self.matches = []
        self.snapshots = []

    def add(self, match_id, day, doc, regulation, records, revision, fingerprint, strengths):
        historical_era = era(day)
        info = doc["info"]
        self.dates.append(day)
        self.manifest_rows.append([match_id, day, revision, fingerprint])
        target = None
        summaries = []
        population = doc["info"].get("registry", {}).get("people", {})
        for index, (innings, record) in enumerate(zip(regulation, records), 1):
            rows, balls, total, wickets_total = record
            batting = innings["team"]
            bowling = regulation[2 - index]["team"]
            roster = info.get("players", {})
            strength_gap = strengths[batting] - strengths[bowling]
            self.metrics[f"era/{historical_era}"]["innings"] += 1
            done = score = wickets = stand = last_snapshot = 0
            faced, hits, outs_by, conceded, credited = (Counter() for _ in range(5))
            stands, falls, recent = [], [], [0]
            for ball, primary, legal, extra, outs in rows:
                w = min(9, done // 30)
                req = (target - score) * 6 / max(1, 300 - done) if target else None
                wicket_band = wickets_bucket(wickets)
                chase = chase_bucket(req, "ODI")
                group = [str(w), str(index), wicket_band]
                if chase:
                    group.append(chase)
                for prefix in ("", f"{historical_era}/"):
                    self.nodes[prefix.rstrip("/") or "all"][primary] += 1
                    for n in range(1, len(group) + 1):
                        self.nodes[prefix + "/".join(group[:n])][primary] += 1
                for key in ("all", f"window/{w}", f"innings/{index}", f"innings/{index}/{w}",
                            f"era/{historical_era}", f"faced/{min(5, faced[ball['batter']] // 15)}"):
                    add_row(self.metrics[key], primary, ball, legal, extra, outs)
                if extra:
                    runs = ball["runs"]
                    ex = ball.get("extras") or {}
                    dismissal = outs[0]["kind"] if outs else ""
                    row = (extra, runs["extras"], runs["batter"], ex.get("byes", 0) + ex.get("legbyes", 0),
                           dismissal, int(bool(outs and outs[0]["player_out"] != ball["batter"])))
                    self.extras[str(w)][row] += 1
                    self.extras["all"][row] += 1
                elif primary in {"Four", "Six"}:
                    self.run_variants[primary][(ball["runs"]["batter"], int(bool(ball["runs"].get("non_boundary"))))] += 1
                elif primary == "Wicket":
                    out = outs[0]
                    self.extras["wickets"][(out["kind"], ball["runs"]["batter"],
                                            int(out["player_out"] != ball["batter"]))] += 1
                if done % 30 == 0 and done != last_snapshot and done < 300:
                    last_snapshot = done
                    self.snapshots.append([match_id, index, done, score, wickets, score - recent[max(0, done - 30)],
                                           target, strength_gap, total, int(bool(target and total >= target))])
                runs = ball["runs"]
                score += runs["total"]
                stand += runs["total"]
                if not legal:
                    recent[-1] = score
                else:
                    recent.append(score)
                done += legal
                wickets += len(outs)
                hits[ball["batter"]] += runs["batter"]
                faced[ball["batter"]] += extra != "wides"
                conceded[ball["bowler"]] += runs["total"] - sum(
                    ball.get("extras", {}).get(k, 0) for k in ("byes", "legbyes", "penalty"))
                for out in outs:
                    outs_by[out["player_out"]] += 1
                    credited[ball["bowler"]] += out["kind"] in CREDITED
                    falls.append([done, score])
                    stands.append(stand)
                    stand = 0
            stands.append(stand)
            summaries.append({"score": total, "balls": balls, "wickets": wickets_total, "stands": stands,
                              "falls": falls,
                              "all_out": wickets_total + int(innings.get("unavailable_batters", 0)) >= 10,
                              "batting": [[hits[p], faced[p], outs_by[p]] for p in hits],
                              "bowling": [[conceded[p], credited[p]] for p in conceded]})
            if index == 1:
                target = total + 1
        self.matches.append({"id": match_id, "date": day, "era": historical_era, "venue": info.get("venue"),
                             "competition": (info.get("event") or {}).get("name"), "teams": [r["team"] for r in regulation],
                             "lineups": [[population.get(p, p) for p in roster.get(r["team"], [])] for r in regulation],
                             "strength_gap": strengths[regulation[0]["team"]] - strengths[regulation[1]["team"]],
                             "innings": summaries})

    def summary(self):
        def innings_summary(index):
            rows = [m["innings"][index] for m in self.matches]
            scores = [row["score"] for row in rows]
            return {"mean": mean(scores), "sd": pstdev(scores), "quantiles": quantiles(scores),
                    "all_out": mean(r["all_out"] for r in rows)} if scores else {}

        return {"n": len(self.matches), "innings": [innings_summary(0), innings_summary(1)],
                "metrics": self.metrics, "chase_wins": sum(m["innings"][1]["score"] > m["innings"][0]["score"] for m in self.matches),
                "matches": self.matches, "snapshots": self.snapshots}


def build(paths, requested):
    indexed, exclusions, archives, notices = verified_matches(paths, requested)
    cohorts = {key: Cohort() for key in sorted(requested)}
    signatures = set()
    strengths = defaultdict(lambda: 0.0)
    day = None
    ratings_updates = Counter()
    from contextlib import ExitStack
    with ExitStack() as stack:
        readers = {p: stack.enter_context(ZipFile(p)) for p in paths}
        for match_id, revisions in sorted(indexed.items(), key=lambda row: (max(r[1] for r in row[1]), int(row[0]))):
            revisions.sort(reverse=True)
            revision, current, path, name, _ = revisions[0]
            if len({r[4] for r in revisions if r[0] == revision}) > 1:
                exclusions["conflicting_revision"] += 1
                continue
            exclusions["duplicate_revision"] += len(revisions) - 1
            doc = json.loads(readers[path].read(name))
            try:
                regulation, records = read_regulation(doc)
            except (KeyError, IndexError, TypeError, ValueError) as exc:
                why = str(exc) if type(exc) is ValueError and str(exc).isidentifier() else "invalid_delivery"
                exclusions[why] += 1
                continue
            signature = sha(encoded([current, regulation]))
            if signature in signatures:
                exclusions["duplicate_deliveries"] += 1
                continue
            signatures.add(signature)
            if day != current:
                strengths.update({key: strengths[key] + value for key, value in ratings_updates.items()})
                ratings_updates.clear()
                day = current
            a, b = [row["team"] for row in regulation]
            cohorts[split(current)].add(match_id, current, doc, regulation, records, revision, signature, strengths)
            edge = max(-3.0, min(3.0, (strengths[a] - strengths[b]) / 15))
            won = 0.5 if records[0][2] == records[1][2] else float(records[0][2] > records[1][2])
            change = 1.6 * (won - 1 / (1 + 2.71828 ** -edge))
            ratings_updates[a] += change
            ratings_updates[b] -= change
    return cohorts, dict(exclusions), archives, notices


def write(path, data):
    payload = encoded(data)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return sha(payload)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--zip", type=Path, action="append", required=True)
    parser.add_argument("--source", required=True, help="URL and version of the obtained archive")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--evaluation-dir", type=Path, required=True)
    parser.add_argument("--test", action="store_true", help="Open the independent test split after freezing")
    args = parser.parse_args()
    requested = {"train", "validation", "test"} if args.test else {"train", "validation"}
    cohorts, excluded, archives, notices = build(args.zip, requested)
    provenance = {"source": args.source, "upstream": "https://cricsheet.org/downloads/", "archives": archives,
                  "attribution": ATTRIBUTION, "license": LICENCE, "exclusions": excluded,
                  "splits": {key: {"matches": len(c.matches), "sha256": sha(encoded(c.manifest_rows)),
                                    "dates": [min(c.dates), max(c.dates)] if c.dates else []}
                             for key, c in cohorts.items()}}
    if not cohorts["train"].matches:
        parser.error("no eligible training matches")
    if args.test:
        if not (args.out / "reference.json").exists():
            parser.error("build and freeze the training reference first")
        payload = json.loads((args.out / "reference.json").read_bytes())
        same_source = payload["provenance"]["archives"] == archives
        if same_source and payload["provenance"]["splits"]["train"]["sha256"] != provenance["splits"]["train"]["sha256"]:
            parser.error("the frozen training split does not match the test archive")
        trained_ids = set(payload["training_ids"])
        trained_signatures = set(payload["training_fingerprints"])
        seen_development = set(payload["development_ids"])
        seen_development_signatures = set(payload["development_fingerprints"])
        test = cohorts["test"]
        if any(row[0] in trained_ids | seen_development or row[3] in trained_signatures | seen_development_signatures
               for row in test.manifest_rows):
            parser.error("test contains a training or development match")
        write(args.evaluation_dir / "test.json", dict(test.summary(), provenance=provenance))
        print(json.dumps(provenance, indent=2))
        return
    train = cohorts["train"]
    reference = {"schema": 2, "version": "odi-modern-1", "provenance": provenance, "nodes": train.nodes,
                 "extras": {key: [list(row) + [n] for row, n in sorted(rows.items())]
                            for key, rows in train.extras.items()},
                 "run_variants": {key: [list(row) + [n] for row, n in sorted(rows.items())]
                                  for key, rows in train.run_variants.items()},
                 "training_ids": [row[0] for row in train.manifest_rows],
                 "training_fingerprints": [row[3] for row in train.manifest_rows],
                 "development_ids": [row[0] for row in cohorts["validation"].manifest_rows],
                 "development_fingerprints": [row[3] for row in cohorts["validation"].manifest_rows]}
    ref_hash = write(args.out / "reference.json", reference)
    write(args.out / "manifest.json", dict(provenance, reference_sha256=ref_hash))
    for key, cohort in cohorts.items():
        write(args.evaluation_dir / f"{key}.json", dict(cohort.summary(), provenance=provenance))
    licence_file = Path(__file__).resolve().parents[1] / "data/simulation_reference/odi_wc_experiment/CRICSHEET-LICENSE.txt"
    (args.out / "CRICSHEET-LICENSE.txt").write_bytes(licence_file.read_bytes())
    if notices:
        (args.out / "CRICSHEET-NOTICES.txt").write_text("\n\n".join(sorted(notices)), encoding="utf-8")
    print(json.dumps(provenance, indent=2))


if __name__ == "__main__":
    main()
