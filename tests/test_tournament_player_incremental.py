from services.tournament_player_incremental import merge_contribution
from services.tournament_service import _aggregate_player_stats

def test_contribution_fold_matches_full_rebuild():
    first = {"roster_id": 1, "player_id": 10, "user_id": 2, "name": "Old",
             "team_name": "A", "batted": True, "bat_runs": 50, "bat_balls": 30,
             "bat_out": True, "bowled": True, "bowl_wickets": 2, "bowl_runs": 22,
             "bowl_balls": 24, "hattricks": 0}
    later = dict(first, name="New", user_id=3, bat_runs=50, bat_out=False,
                 bowl_wickets=2, bowl_runs=20, hattricks=None)
    scorecards = [(11, [first]), (12, [later])]
    expected = _aggregate_player_stats(scorecards)[("r", 1)]
    a = _aggregate_player_stats(scorecards[:1])[("r", 1)]
    b = _aggregate_player_stats(scorecards[1:])[("r", 1)]
    actual = merge_contribution(merge_contribution(None, a), b)
    assert actual == expected
    assert actual["user_id"] == 2 and actual["name"] == "New"
    assert actual["highest_score_not_out"] and actual["best_bowl_runs"] == 20


def test_out_of_order_append_and_correction_match_full_rebuild(tmp_path):
    import json
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from models import Base, Tournament, TournamentMatch, TournamentPlayerStats, User
    from services import tournament_service as ts
    engine = create_engine(f"sqlite:///{tmp_path / 'stats.sqlite'}")
    Base.metadata.create_all(engine)
    try:
        with Session(engine, autoflush=False) as session:
            user = User(telegram_id=99)
            tour = Tournament(name="Incremental test")
            session.add_all([user, tour])
            session.flush()
            first = TournamentMatch(tournament_id=tour.id, status="scheduled")
            later = TournamentMatch(tournament_id=tour.id, status="completed")
            def line(name, runs):
                return {"user_id":user.id, "roster_id":5, "name":name,
                        "team_name":"A", "batted":True, "bat_runs":runs,
                        "bat_balls":30, "bat_out":True}
            later.scorecard_json = json.dumps([line("Later", 70)])
            session.add_all([first, later])
            session.flush()
            ts.recompute_player_stats(session, tour.id)
            first.status = "completed"
            first.scorecard_json = json.dumps([line("Earlier", 50)])
            session.flush()
            ts.recompute_player_stats(session, tour.id, appended_match=first)
            session.flush()
            row = session.query(TournamentPlayerStats).one()
            assert (row.name, row.bat_runs, row.matches) == ("Later", 120, 2)
            preserved_id = row.id
            ts.recompute_player_stats(session, tour.id, appended_match=first)
            session.flush()
            row = session.query(TournamentPlayerStats).one()
            assert (row.name, row.bat_runs, row.matches) == ("Later", 120, 2)
            first.scorecard_json = json.dumps([line("Earlier", 30)])
            session.flush()
            ts.recompute_player_stats(session, tour.id)
            session.flush()
            assert session.query(TournamentPlayerStats).one().bat_runs == 100
    finally:
        engine.dispose()
