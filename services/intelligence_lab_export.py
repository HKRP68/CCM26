"""Export selected public league snapshots, outside the main app.

No import of this module is required on the match path. Provision a separate
read-only DB role or replica; this process never initializes schema or commits.
"""
import argparse
import json
import os
from pathlib import Path
import tempfile
import time

MAX_BYTES = 20 * 1024 * 1024
PLAYER_FIELDS = ("name", "team", "teams", "ambiguous_identity", "aggregate_only_seasons",
    "matches", "innings", "runs", "balls", "outs", "fours", "sixes", "average", "sr",
    "wickets", "bowled", "conceded", "economy", "bowling_average", "bowling_strike_rate",
    "fifties", "hundreds", "highest_score", "best_bowling", "three_fers", "five_fers",
    "ducks", "dot_percentage", "boundary_percentage", "unknown_fields")
FIXTURE_FIELDS = ("id", "match_id", "season_id", "season", "stage", "status", "date",
    "team1", "team2", "runs1", "runs2", "wickets1", "wickets2", "winner", "result",
    "venue", "pitch", "round_no", "match_no", "simulated", "result_type")
TABLE_FIELDS = ("name", "played", "won", "lost", "tied", "no_result", "points", "nrr")
SCORE_FIELDS = ("name", "team_name", "bat_runs", "bat_balls", "bat_out",
    "bat_fours", "bat_sixes", "bowl_runs", "bowl_balls", "bowl_wickets")


def project(row, fields):
    return {k: row[k] for k in fields if k in row}


def archive_story(game):
    """Archive highlights only when event totals reconcile with official figures."""
    from dataclasses import asdict
    from engine.context_commentary import build_feed
    if (game.get("analytics") or {}).get("invalid_reason"):
        return []
    detail = next((l.get("record_detail") for l in game.get("lines", [])
                   if isinstance(l.get("record_detail"), dict)), None)
    if detail is None:
        return []
    output = []
    for innings in (1, 2):
        lines = build_feed(detail, innings=innings, runs=game.get(f"runs{innings}"),
                           wickets=game.get(f"inn{innings}_wickets"),
                           legal_balls=game.get(f"inn{innings}_balls"), limit=30)
        significant = [line for line in lines if line.topic != "routine"]
        output.extend({k:v for k,v in asdict(line).items() if k not in ("evidence","broadcast")}
                      for line in significant[-6:])
    return output




def build(session, ids):
    from services import live_records as L, cricket_portal_statistics as S
    from services import cricket_portal_competitions as C, league_season_service as LS
    from services import league_records as R
    from services.commentary_context import rivalry, player_history
    result = []
    for sid in ids:
        series = L.public_series(session, sid)
        if series is None:
            continue
        seasons, raw_fixtures, _ = C._fixture_context(session, series, None)
        fixtures = [project(f, FIXTURE_FIELDS) for f in raw_fixtures]
        games = S._games(session, series)
        pairs, legacy = S._pairs(games), S._legacy_rows(session, series, None, games)

        def aggregate(p, l):
            return [project(r, PLAYER_FIELDS) for r in S._rows(session, p, legacy=l)]

        players = aggregate(pairs, legacy)
        live = L.live_snapshot(session, series, include_context=True)["matches"]
        for match in live:
            match["rivalry"] = rivalry(fixtures, match)
            match["player_history"] = [h for p in match.get("batting", [])
                if (h := player_history(players, p["name"])) is not None]
        season_rows = []
        for season in seasons:
            sid2 = season.id
            selected = [(g, l) for g, l in pairs if g.get("season_id") == sid2]
            old = [r for r in legacy if r.get("season_id") == sid2]
            tour = LS.season_tournament(session, season)
            from models import NewsArticle
            editorial = []
            if tour is not None:
                prefix = f"director:{tour.id}:"
                for story in (session.query(NewsArticle).filter(
                        NewsArticle.status == "published",
                        NewsArticle.dedupe_key.like(prefix + "%"))
                        .order_by(NewsArticle.published_at.desc(), NewsArticle.id.desc()).limit(30)):
                    editorial.append({"headline": story.headline, "body": story.body,
                                      "published_at": story.published_at.isoformat() if story.published_at else None})
            from services.cmu_gpt_evidence import rules as ai_rules, recorded_roles
            from services.tournament_director_sources import award_facts
            season_rows.append(dict(id=sid2, name=LS.season_title(season),
                ai_rules=ai_rules(session,tour) if tour else [],
                ai_roles=recorded_roles(session,tour) if tour and tour.status=="active" else [],
                ai_honours=award_facts(session,tour) if tour and tour.status=="completed" else [],
                tournament_id=tour.id if tour else None,
                tournament_active=bool(tour and tour.status == "active"),
                editorial=editorial,
                status=LS.season_stage(session, season)["label"],
                standings=[project(r, TABLE_FIELDS) for r in R.standings_view(session, season)
                           if isinstance(r, dict)],
                players=aggregate(selected, old), coverage=S._coverage(
                    [g for g in games if g.get("season_id") == sid2], old)))
        match_cards = []
        for g in games:
            match_cards.append(dict(season_id=g.get("season_id"), match_id=g.get("match_id"),
                fixture_id=g.get("fixture_id"), team1=g.get("team1"), team2=g.get("team2"),
                result=g.get("result"), date=g.get("date"), pitch=g.get("pitch"),
                venue=g.get("venue"), ball_format=g.get("ball_format"),
                players=[project(l, SCORE_FIELDS) for l in g.get("lines", [])],
                commentary=archive_story(g)))
        result.append(dict(id=series.id, name=series.name, seasons=season_rows,
                           players=players, fixtures=fixtures, live=live, matches=match_cards,
                           coverage=S._coverage(games, legacy)))
    return dict(schema=1, generated_at=int(time.time()), series=result)


def atomic_write(path, data):
    raw = json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8")
    if len(raw) > MAX_BYTES:
        raise ValueError("Snapshot exceeds size budget; split published series")
    dest = Path(path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as f:
        temp = f.name
        try:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
            f.close()
            os.replace(temp, dest)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--interval", type=int, default=0, help="Seconds between exports; 0 exports once")
    args = parser.parse_args()
    ids = sorted(set(int(x) for x in os.environ["CMU_LAB_SERIES_IDS"].split(",")))
    if not ids or len(ids) > 10 or min(ids) < 1:
        raise ValueError("Specify 1–10 explicitly public series IDs")
    path = os.environ["CMU_LAB_SNAPSHOT"]
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import Session
    url = os.environ["CMU_LAB_READ_DATABASE_URL"]
    engine = create_engine(url, pool_size=1, max_overflow=0) if url.startswith("postgres") else create_engine(url)
    while True:
        try:
            with Session(engine, autoflush=False) as session:
                if engine.dialect.name == "postgresql":
                    session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
                    session.execute(text("SET LOCAL statement_timeout = '15s'"))
                elif engine.dialect.name == "sqlite":
                    session.execute(text("PRAGMA query_only=ON"))
                else:
                    raise ValueError("Unsupported read-only source")
                data = build(session, ids)
                session.rollback()
            atomic_write(path, data)
        except Exception:
            if not args.interval:
                raise
            import logging
            logging.exception("Lab snapshot failed; previous verified snapshot retained")
        if not args.interval:
            break
        time.sleep(max(60, args.interval))


if __name__ == "__main__":
    main()
