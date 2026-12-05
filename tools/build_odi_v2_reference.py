"""Build ODI V2's offline reference from Bouncer's Cricsheet Parquet release."""
import argparse
from collections import Counter, defaultdict
from datetime import date
from itertools import groupby
import json
from pathlib import Path
import shutil
import unicodedata

from engine.realism.baselines import OUTCOMES
from engine.realism.phases import phase_for_ball
from tools.build_realism_reference import _counts_to_nodes
from tools.odi_reference import ATTRIBUTION, LICENCE, Sample, classify, digest

VERSION = "odi-international-v2"
SOURCE = "https://github.com/peteowen1/bouncerdata/releases/tag/cricsheet"
VALIDATION_FROM = date(2022, 1, 1)
HOLDOUT_FROM = date(2025, 1, 1)
EXTRAS = ("wides", "noballs", "byes", "legbyes", "penalty")


def buckets(position, faced, stand, recent):
    return min(3, (max(1, position) - 1) // 3), min(3, faced // 15), min(3, stand // 24), min(3, recent // 5)


def canonical_name(name):
    return "".join(c for c in unicodedata.normalize("NFKD", name.casefold()) if c.isalnum())


def write(path, data):
    path.write_text(json.dumps(data, sort_keys=True, separators=(",", ":")) + "\n", encoding="utf-8")


class HistoricalSample(Sample):
    def __init__(self):
        super().__init__()
        self.windows = defaultdict(Counter)
        self.contexts = defaultdict(Counter)
        self.players = defaultdict(Counter)
        self.pairs = defaultdict(Counter)
        self.countries = set()
        self.venues = set()
        self.events = set()
        self.prediction_rows = []

    def learn_context(self, number, winning_target, deliveries):
        legal = runs = wickets = stand = over_before = recent = 0
        faced, positions = Counter(), {}
        free_hit = False
        for ball in deliveries:
            batter, bowler = ball["batter"], ball["bowler"]
            positions.setdefault(batter, len(positions) + 1)
            phase = phase_for_ball(legal, 300, "ODI")
            window = min(9, legal // 30)
            outcome, is_legal, extra, outs = classify(ball, free_hit)
            self.windows[f"{number}/{window}"][outcome] += 1
            for key, value in zip(("position", "faced", "stand", "recent"),
                                  buckets(positions[batter], faced[batter], stand, recent)):
                self.contexts[f"{number}/{phase}/{key}/{value}"][outcome] += 1
            if is_legal:
                runs_off_bat = ball["runs"]["batter"]
                for key in (("bat", batter), ("bowl", bowler), ("pair", batter, bowler)):
                    line = self.pairs[key[1:]] if key[0] == "pair" else self.players[key]
                    line.update(balls=1, runs=runs_off_bat, dots=int(outcome == "Dot"),
                                boundaries=int(outcome in ("Four", "Six")),
                                dismissals=sum(w["player_out"] == batter and w["kind"] not in
                                               ("run out", "obstructing the field", "retired out")
                                               for w in outs))
            runs += ball["runs"]["total"]
            wickets += len(outs)
            stand = stand + 1 if not outs else 0
            faced[batter] += extra != "wides"
            legal += is_legal
            if is_legal and legal % 6 == 0:
                recent, over_before = runs - over_before, runs
                if winning_target and legal in (60, 120, 180, 240, 270) and runs < winning_target:
                    self.prediction_rows.append([legal, runs, wickets, winning_target])
            free_hit = extra == "noballs" or (free_hit and extra == "wides")


def rows(connection, directory, gender):
    files = ("matches", "match_innings", f"deliveries_odi_{gender}")
    for name in files:
        connection.read_parquet(str(directory / f"{name}.parquet")).create_view(name, replace=True)
    return connection.sql(f"""
        WITH eligible AS (
            SELECT m.match_id, m.match_date, m.venue, m.team1, m.team2, m.event_name,
                   i.target_runs
            FROM matches m
            JOIN match_innings i ON i.match_id = m.match_id AND i.innings = 2
            JOIN match_innings first ON first.match_id = m.match_id AND first.innings = 1
            WHERE m.match_type = 'ODI' AND m.gender = '{gender}' AND m.team_type = 'international'
              AND m.overs_per_innings = 50 AND m.balls_per_over = 6
              AND coalesce(m.outcome_method, '') = ''
              AND (m.outcome_winner IS NOT NULL OR m.outcome_type = 'tie')
              AND coalesce(i.target_overs, 50) = 50
              AND coalesce(i.target_runs, first.total_runs + 1) = first.total_runs + 1
        )
        SELECT e.*, d.innings, d.over, d.batter_id, d.bowler_id, d.runs_batter, d.runs_extras,
               d.runs_total, d.is_boundary, d.wides, d.noballs, d.byes, d.legbyes, d.penalty,
               d.wicket_kind, d.player_out_id
        FROM deliveries_odi_{gender} d JOIN eligible e ON e.match_id = d.match_id
        WHERE d.innings IN (1, 2)
        ORDER BY e.match_date, d.match_id, d.innings, d.over, d.ball
    """).fetchall()


def ingest(connection, directory, gender):
    samples = {key: HistoricalSample() for key in ("earlier", "training", "development", "holdout")}
    exclusions = Counter()
    for match_id, group in groupby(rows(connection, directory, gender), key=lambda row: row[0]):
        deliveries = list(group)
        _, day, venue, team1, team2, event, target = deliveries[0][:7]
        split = ("holdout" if day >= HOLDOUT_FROM else "development" if day >= VALIDATION_FROM
                 else "training" if day.year >= 2015 else "earlier")
        innings = {}
        for row in deliveries:
            _, _, _, _, _, _, _, number, over, batter, bowler, bat, ex, total, boundary, *tail = row
            extras = dict(zip(EXTRAS, tail[:5]))
            kind, dismissed = tail[5:]
            innings.setdefault(number, {}).setdefault(over, []).append({
                "batter": batter, "bowler": bowler, "extras": extras,
                "runs": {"batter": bat, "extras": ex, "total": total, "non_boundary": not boundary},
                "wickets": [{"kind": kind, "player_out": dismissed}] if kind else [],
            })
        if len(innings) != 2 or any(not overs for overs in innings.values()):
            exclusions["missing innings"] += 1
            continue
        structured = [{"overs": [{"deliveries": balls} for balls in overs.values()]}
                      for overs in innings.values()]
        first, second = ([ball for balls in overs.values() for ball in balls] for overs in innings.values())
        target = sum(ball["runs"]["total"] for ball in first) + 1
        # Reject incomplete or retrospectively shortened matches with missing DLS metadata.
        first_legal = sum(not (b["extras"]["wides"] or b["extras"]["noballs"]) for b in first)
        first_wickets = sum(w["kind"] not in ("retired hurt", "retired not out")
                            for b in first for w in b["wickets"])
        if first_legal < 300 and first_wickets < 10:
            exclusions["incomplete first innings"] += 1
            continue
        # Historical umpire miscounts can leave deliveries after ball 300.
        if any(sum(not (b["extras"]["wides"] or b["extras"]["noballs"]) for b in balls) > 300
               for balls in (first, second)):
            exclusions["over-length innings"] += 1
            continue
        try:
            for balls in (first, second):
                free_hit = False
                legal = 0
                for ball in balls:
                    if legal >= 300:
                        raise ValueError("delivery after scheduled innings")
                    _, counted, extra, _ = classify(ball, free_hit)
                    legal += counted
                    free_hit = extra == "noballs" or (free_hit and extra == "wides")
        except ValueError:
            exclusions["ambiguous free hit attribution"] += 1
            continue
        sample = samples[split]
        sample.count_match(match_id, {"info": {"match_type": "ODI", "team_type": "international",
                                              "gender": gender, "dates": [day.isoformat()]},
                                      "innings": structured})
        sample.countries.update((team1, team2))
        if venue:
            sample.venues.add(venue)
        if event:
            sample.events.add(event)
        sample.learn_context(1, None, first)
        start = len(sample.prediction_rows)
        sample.learn_context(2, target, second)
        won = sum(ball["runs"]["total"] for ball in second) >= target
        for row in sample.prediction_rows[start:]:
            row.append(int(won))
    return samples, exclusions



def build_form(connection, directory, match_ids, player_ids):
    """Recent and career phase residuals from the training population only."""
    relation = connection.read_parquet(str(directory / "deliveries_odi_male.parquet"))
    relation.create_view("odi_deliveries", replace=True)
    observed = connection.execute("""
        WITH balls AS (
            SELECT batter_id, bowler_id, runs_batter AS runs, match_date,
                   CASE WHEN over < 10 THEN 'powerplay'
                        WHEN over < 40 THEN 'middle' ELSE 'death' END AS phase,
                   wicket_kind IS NOT NULL AND wicket_kind NOT IN
                       ('retired hurt', 'retired not out', 'run out', 'obstructing the field',
                        'retired out') AS dismissal
            FROM odi_deliveries
            WHERE match_id IN (SELECT unnest(?)) AND innings IN (1, 2)
              AND wides = 0 AND noballs = 0
        ), prior AS (
            SELECT phase, avg(runs) AS avg_runs, avg(dismissal::INT) AS avg_wickets
            FROM balls GROUP BY phase
        ), samples AS (
            SELECT player, role, phase, runs - avg_runs AS residual,
                   dismissal::INT - avg_wickets AS wicket_residual, match_date
            FROM balls JOIN prior USING (phase)
            CROSS JOIN LATERAL (VALUES (batter_id, 'bat'), (bowler_id, 'bowl')) p(player, role)
            WHERE player IN (SELECT unnest(?))
        )
        SELECT player, role, phase, count(*), avg(residual), stddev_pop(residual),
               avg(wicket_residual), count(*) FILTER (WHERE match_date >= DATE '2019-01-01'),
               avg(residual) FILTER (WHERE match_date >= DATE '2019-01-01')
        FROM samples GROUP BY player, role, phase HAVING count(*) >= 60
        ORDER BY player, role, phase
    """, [match_ids, sorted(player_ids)]).fetchall()
    result = {}
    for player, role, phase, n, residual, deviation, wickets, recent_n, recent in observed:
        shrink = n / (n + 300)
        form = (recent - residual) * recent_n / (recent_n + 250) if recent is not None else 0.0
        result[f"{role}/{player}/{phase}"] = {"balls": n, "run_residual": round(residual * shrink, 4),
            "wicket_residual": round(wickets * shrink, 4), "consistency_sd": round(deviation, 4),
            "recent_balls": recent_n, "recent_run_residual": round(form, 4)}
    return result

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--parquet", required=True, type=Path)
    parser.add_argument("--out", default=Path("data/simulation_reference") / VERSION, type=Path)
    args = parser.parse_args()
    import duckdb

    args.out.mkdir(parents=True, exist_ok=True)
    connection = duckdb.connect()
    source_files = {p.name: digest(p) for p in args.parquet.glob("*.parquet")}
    attribution = {"source": SOURCE, "url": "https://cricsheet.org/", "data_licence": LICENCE,
                   "attribution": ATTRIBUTION, "license_file": "CRICSHEET-LICENSE.txt"}
    shutil.copyfile(Path(__file__).resolve().parents[1] /
                    "data/simulation_reference/odi_wc_experiment/CRICSHEET-LICENSE.txt",
                    args.out / attribution["license_file"])
    manifest = {"schema_version": 1, "model_version": VERSION, "inputs": source_files,
                "formats": {}, "populations": {}, "licensing": attribution}
    for gender, filename in (("female", "women_baselines.json"), ("male", "odi_baselines.json")):
        samples, exclusions = ingest(connection, args.parquet, gender)
        train = samples["training"]
        competition = next(key.split("/")[1] for key in train.counts if key.count("/") == 1)
        nodes = _counts_to_nodes(train.counts, "ODI", 120)
        profile = {"schema_version": 1, "model_version": VERSION, "format": "ODI",
                   "outcomes": list(OUTCOMES), "nodes": nodes, "default_competition": competition,
                   "extras_variants": train.extra_variants(), "windows": train.windows,
                   "contexts": train.contexts,
                   "provenance": dict(attribution, mode="cricsheet", all_nodes_observed=True,
                                      gender=gender, level_measured=True, shape_measured=True)}
        write(args.out / filename, profile)
        if gender == "male":
            manifest["formats"]["ODI"] = {"file": filename, "mode": "cricsheet",
                                           "sha256": digest(args.out / filename)}
        coverage = {}
        for split, sample in samples.items():
            report = sample.report()
            report.pop("nodes")
            for innings in report["innings"].values():
                innings.pop("innings")
            report.update(countries=sorted(sample.countries), venues=sorted(sample.venues),
                          competitions=sorted(sample.events))
            if split != "training":
                report["prediction_rows"] = sample.prediction_rows
            write(args.out / f"{gender}_{split}.json", report)
            coverage[split] = {"matches": len(sample.match_ids), "dates": report["dates"],
                               "deliveries": report["metrics"]["all"]["deliveries"]}
        manifest["populations"][gender] = {"splits": coverage, "excluded": dict(exclusions)}
        if gender == "male":
            names = defaultdict(set)
            for pid, name in connection.read_parquet(str(args.parquet / "players.parquet")).select(
                    "player_id, player_name").fetchall():
                if name:
                    names[canonical_name(name)].add(pid)
            roster = json.loads((Path(__file__).resolve().parents[1] / "data/players.json").read_bytes())
            resolved = {}
            for card in roster:
                name = canonical_name(card["Player Name"])
                ids = names.get(name, set())
                if len(ids) == 1:
                    resolved[name] = next(iter(ids))
            known = set(resolved.values())
            pairs = {f"{bat}/{bowl}": dict(row) for (bat, bowl), row in train.pairs.items()
                     if bat in known and bowl in known and row["balls"] >= 24}
            players = {f"{role}/{pid}": dict(row) for (role, pid), row in train.players.items()
                       if pid in known and row["balls"] >= 60}
            write(args.out / "intelligence.json", {"version": "odi-intelligence-v1",
                  "identities": resolved, "players": players, "matchups": pairs,
                  "form": build_form(connection, args.parquet, train.match_ids, known)})
        print(gender, coverage, dict(exclusions), flush=True)
    manifest["intelligence_sha256"] = digest(args.out / "intelligence.json")
    write(args.out / "manifest.json", manifest)


if __name__ == "__main__":
    main()
