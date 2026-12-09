"""Deleted catalogue IDs must not block accounting or erase match evidence."""
import json
from types import SimpleNamespace
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session
from models import Base, Player, PlayerGameStats, Tournament, TournamentMatch, TournamentPlayerStats, User
from services.cipl_match import cp_to_player_dict
from services.player_stats_service import persist_player_game_stats
from services import tournament_service as ts


def test_challenge_master_link_is_authoritative():
    cp = SimpleNamespace(id=22, source_player_id=None, name="Unlinked",
                         details_json='{"source_player_id": 1414}', is_overseas=False)
    assert cp_to_player_dict(cp)["player_id"] is None
    cp.source_player_id = 20
    assert cp_to_player_dict(cp)["player_id"] == 20


def test_missing_card_does_not_block_career_or_tournament_stats(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'recovery.sqlite'}")
    @event.listens_for(engine, "connect")
    def fk(connection, record):
        connection.execute("PRAGMA foreign_keys=ON")
    Base.metadata.create_all(engine)
    try:
        with Session(engine, autoflush=False) as db:
            user = User(telegram_id=9025045)
            player = Player(name="Present", rating=85, category="Batsman",
                            country="India", bat_hand="Right", bowl_hand="Right",
                            bowl_style="Medium Pacer")
            tour = Tournament(name="Recovery")
            db.add_all([user, player, tour])
            db.flush()
            absent = 999999
            state = {"match_id":25045,"innings":2,"bat_team_id":user.id,
                     "bat_xi":[{"roster_id":1,"player_id":absent},
                               {"roster_id":2,"player_id":player.id}],
                     "bat_stats":{"1":{"balls":20,"runs":35},"2":{"balls":30,"runs":60}}}
            counts = persist_player_game_stats(db, state)
            db.flush()
            assert counts["batting"] == 1
            assert db.query(PlayerGameStats).one().runs == 60
            line = {"user_id":user.id,"roster_id":1,"player_id":absent,
                    "name":"Deleted card","team_name":"A","batted":True,
                    "bat_balls":20,"bat_runs":35}
            first = TournamentMatch(tournament_id=tour.id,status="completed",
                                    scorecard_json=json.dumps([line]))
            db.add(first)
            db.flush()
            ts.recompute_player_stats(db,tour.id)
            db.flush()
            row = db.query(TournamentPlayerStats).one()
            assert (row.player_id,row.roster_id,row.bat_runs) == (None,1,35)
            second = TournamentMatch(tournament_id=tour.id,status="completed",
                                     scorecard_json=json.dumps([dict(line,bat_runs=40)]))
            db.add(second)
            db.flush()
            ts.recompute_player_stats(db,tour.id,appended_match=second)
            db.flush()
            row = db.query(TournamentPlayerStats).one()
            assert (row.player_id,row.bat_runs) == (None,75)
            assert json.loads(first.scorecard_json)[0]["player_id"] == absent
            db.commit()
    finally:
        engine.dispose()
