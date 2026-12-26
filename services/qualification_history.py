"""Append-only qualification forecasts, calculated away from result recording.

A post-result snapshot freezes the official stage and known remaining fixtures.
Forecasts are estimates (not observed future outcomes or NRR predictions).
Corrections never retroactively replace an earlier projection.
"""
import asyncio
import json
import logging
from datetime import datetime

logger = logging.getLogger(__name__)
METHOD_VERSION = 1
BATCH = 2


def capture(session, tour, fixture):
    """Best-effort transactional capture; a forecast cannot block a result."""
    if tour is None or fixture.stage not in ("league", "group"):
        return
    from models import TournamentQualificationSnapshot as Snapshot
    from services import qualification_race, qualification_forecast
    try:
        with session.begin_nested():
            data = qualification_race.snapshot(session, tour)
            if not data.get("supported") or data["stage_id"] != fixture.tournament_stage_id:
                return
            if len(data["fixtures"]) > 400 or len(data["table"]) > 32:
                return
            if session.query(Snapshot.id).filter_by(tournament_id=tour.id, revision=data["revision"]).first():
                return
            # Keep the actual input revision; no prior reconstruction or conditional
            # live-fixture queries are necessary for the historical team estimates.
            data["forecast_previous"] = None
            data["published"] = {label: sorted(ids) for label, ids in data["published"].items()}
            data["fixture_rows"] = [{**f, "status": "scheduled"} for f in data["fixture_rows"]]
            envelope = dict(method_version=METHOD_VERSION, samples=qualification_forecast.SAMPLES,
                            data=data)
            session.add(Snapshot(tournament_id=tour.id, stage_id=data["stage_id"],
                                 fixture_id=fixture.id, fixture_no=fixture.match_no,
                                 revision=data["revision"], inputs_json=json.dumps(envelope)))
            session.flush()
    except Exception:
        logger.exception("Could not capture qualification history for fixture %s", fixture.id)


def calculate(inputs):
    """Use exactly the existing /ctqual forecast model and frozen inputs."""
    from services import qualification_forecast as forecast
    envelope = json.loads(inputs)
    if envelope["method_version"] != METHOD_VERSION or envelope["samples"] != forecast.SAMPLES:
        return {"available": False, "reason": "Historical forecast model version unavailable."}
    data = envelope["data"]
    for field in ("base", "fixtures", "forecast_records"):
        data[field] = tuple(tuple(row) for row in data[field])
    data["points"] = tuple(data["points"])
    data["published"] = {label: set(ids) for label, ids in data["published"].items()}
    output = {"available": True, "method_version": METHOD_VERSION, "samples": envelope["samples"],
              "stage": data["stage"], "teams": {str(t["id"]): t["name"] for t in data["table"]},
              "models": {}}
    for model in forecast.MODELS:
        result = forecast.forecast(data, model=model)
        if not result.get("available"):
            return {"available": False, "reason": result.get("reason")}
        output["models"][model] = {"primary": result["primary"], "teams": result["teams"],
                                   "assumption": result["assumption"], "nrr_note": result["nrr_note"]}
    return output


def process_pending(session_factory=None, limit=BATCH):
    """Read inputs, release connection, compute, then commit a tiny update.

    Multiple workers may calculate the same deterministic row safely; the
    first committed result wins. A restart leaves any pending rows intact.
    """
    from models import TournamentQualificationSnapshot as Snapshot
    if session_factory is None:
        from database import get_session as session_factory
    with session_factory() as session:
        pending = session.query(Snapshot.id, Snapshot.inputs_json).filter(
            Snapshot.computed_at.is_(None)).order_by(Snapshot.id).limit(limit).all()
    for ident, inputs in pending:
        try:
            result = calculate(inputs)
        except Exception:
            logger.exception("Qualification history calculation failed for snapshot %s", ident)
            # A malformed snapshot should not block all later rows.
            result = {"available": False, "reason": "Forecast calculation failed; see worker log."}
        with session_factory() as session:
            session.query(Snapshot).filter(Snapshot.id == ident, Snapshot.computed_at.is_(None)).update({
                Snapshot.forecast_json: json.dumps(result), Snapshot.computed_at: datetime.utcnow()})
            session.commit()
    return len(pending)


async def job(context):
    try:
        await asyncio.to_thread(process_pending)
    except Exception:
        logger.exception("Qualification history worker failed")


def published_qualifiers(session, tour, stage_id, cutoff_label=None):
    """Only actual published receiving-stage membership proves qualification."""
    from models import TournamentMatch, TournamentStage, TournamentStageMembership
    if stage_id is not None:
        stage = session.get(TournamentStage, stage_id)
        if stage is None or stage.tournament_id != tour.id:
            return set()
        successor = session.query(TournamentStage).filter_by(
            tournament_id=tour.id, position=stage.position + 1).first()
        if (successor is None or successor.state not in ("active", "completed", "archived")
                or (cutoff_label is not None and successor.name != cutoff_label)):
            return set()
        return {r.team_id for r in session.query(TournamentStageMembership).filter_by(stage_id=successor.id)}
    if not tour.knockout_generated or cutoff_label not in (None, "Playoffs"):
        return set()
    return {i for f in session.query(TournamentMatch).filter(
        TournamentMatch.tournament_id == tour.id,
        TournamentMatch.stage.notin_(("league", "group")))
        for i in (f.team1_id, f.team2_id) if i is not None}


def minimum_qualified(session, tour, model="neutral"):
    """Lowest saved primary-cutoff estimate per actually qualified team/stage."""
    from models import TournamentQualificationSnapshot as Snapshot
    rows = session.query(Snapshot).filter_by(tournament_id=tour.id).order_by(Snapshot.id).all()
    qualified = {}
    minima = {}
    computed = 0
    for row in rows:
        try:
            data = json.loads(row.forecast_json or "{}")
            forecast = data["models"][model]
        except (ValueError, KeyError, TypeError):
            continue
        computed += 1
        scope = row.stage_id, forecast["primary"]
        if scope not in qualified:
            qualified[scope] = published_qualifiers(session, tour, row.stage_id, forecast["primary"])
        for team in forecast["teams"]:
            if team["id"] not in qualified[scope]:
                continue
            entry = next((e for e in team["cutoffs"] if e["label"] == forecast["primary"]), None)
            if entry is None or entry["chance"] is None:
                continue
            key = row.stage_id, team["id"]
            if key not in minima or entry["chance"] < minima[key]["chance"]:
                minima[key] = dict(team=data["teams"].get(str(team["id"]), str(team["id"])),
                                   stage=data["stage"], fixture=row.fixture_no or row.fixture_id,
                                   chance=entry["chance"], lower=entry["lower"], upper=entry["upper"],
                                   proof=entry["proof"])
    return sorted(minima.values(), key=lambda row: row["chance"]), computed, len(rows)
