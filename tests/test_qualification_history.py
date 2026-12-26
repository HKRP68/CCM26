"""Frozen post-match inputs, durable worker and published qualification proof."""
import json
from sqlalchemy.orm import Session, sessionmaker
from models import TournamentQualificationSnapshot as Snapshot
from services import qualification_history as H, tournament_studio as studio
from services import tournament_service as ts
from tests.test_qualification_race import database, make_tour


def test_manual_result_snapshots_inputs_and_worker_survive_new_results(database):
    factory = sessionmaker(bind=database, autoflush=False)
    with factory() as s:
        tour = make_tour(s, count=4)
        studio.save_plan(s, tour.id, [
            dict(name="League", teams=4, format="single", qualification={"overall": 2}),
            dict(name="Final", teams=2, format="elimination")])
        studio.publish(s, tour.id, 1)
        s.flush()
        stage = studio.active_stage(s, tour.id)
        fixtures = studio.match_query(s, stage).order_by("match_no").all()
        def finish(f):
            ts.record_manual_result(s, f.id, inn1_runs=160, inn1_wickets=4, inn1_overs=20,
                                   inn2_runs=130, inn2_wickets=7, inn2_overs=20)
        finish(fixtures[0])
        first = s.query(Snapshot).one()
        frozen = first.inputs_json
        assert len(json.loads(frozen)["data"]["fixtures"]) == 5
        assert first.forecast_json is None
        H.capture(s, tour, fixtures[0])  # idempotent on revision
        assert s.query(Snapshot).count() == 1
        finish(fixtures[1])
        assert s.query(Snapshot).count() == 2
        assert first.inputs_json == frozen
        tid = tour.id
        stage_id = stage.id
        s.commit()
    assert H.process_pending(factory, limit=1) == 1
    with factory() as s:
        first = s.query(Snapshot).order_by(Snapshot.id).first()
        data = json.loads(first.forecast_json)
        assert data["available"] and set(data["models"]) == {"neutral", "strength"}
        assert abs(sum(t["cutoffs"][0]["chance"] for t in data["models"]["neutral"]["teams"]) - 200) <= 1
        assert first.inputs_json == frozen
        from models import Tournament
        tour = s.get(Tournament, tid)
        result, computed, recorded = H.minimum_qualified(s, tour)
        assert (result, computed, recorded) == ([], 1, 2)
        stage = s.get(__import__("models").TournamentStage, stage_id)
        for f in studio.match_query(s, stage).filter_by(status="scheduled").all():
            finish(f)
        studio.advance(s, tid)
        studio.publish(s, tid, 2)
        s.commit()
    assert H.process_pending(factory, limit=10) >= 1
    with factory() as s:
        tour = s.get(Tournament, tid)
        ranked, computed, recorded = H.minimum_qualified(s, tour)
        assert len(ranked) == 2 and computed == recorded == 6
        assert all(r["stage"] == "League" for r in ranked)
        assert ranked == sorted(ranked, key=lambda row: row["chance"])
