import json
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session
from models import (Base, Player, ChallengeMode, ChallengeLeague, ChallengeTeam,
                    ChallengePlayer, PlayerCatalogueRevision, Tournament,
                    TournamentMatch, TournamentPlayerStats, User)
from services import player_catalogue_sync as sync
from services.tournament_service import recompute_player_stats


def test_catalogue_edit_updates_all_linked_leagues_and_preserves_history(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'catalogue.db'}")
    Base.metadata.create_all(engine)
    try:
        with Session(engine, autoflush=False) as db:
            event.listen(db, "before_flush", sync.before_flush)
            player = Player(name="Original", version="Base", country="India",
                            category="Batsman", rating=85, bat_rating=85,
                            bowl_rating=30, bat_hand="Right", bowl_hand="Right",
                            bowl_style="Medium Pacer")
            variant = Player(name="Original", version="Legend", country="India",
                             category="Batsman", rating=95, bat_hand="Right",
                             bowl_hand="Right", bowl_style="Medium Pacer")
            mode = ChallengeMode(name="Sync test")
            user = User(telegram_id=9025046)
            tour = Tournament(name="Sync test")
            db.add_all([player, variant, mode, user, tour])
            db.flush()
            linked = []
            for home in ("India", "Australia"):
                league = ChallengeLeague(mode_id=mode.id, name=home, home_country=home)
                db.add(league)
                db.flush()
                team = ChallengeTeam(league_id=league.id, name="Team")
                db.add(team)
                db.flush()
                cp = ChallengePlayer(team_id=team.id, source_player_id=player.id,
                                     name="Original", is_overseas=home!="India",
                                     details_json=json.dumps({"auction_price_lakh": 1800,
                                                              "tier": "Gold", "rating": 85}))
                db.add(cp)
                linked.append(cp)
            db.flush()
            original_ids = [cp.id for cp in linked]
            fixture = TournamentMatch(tournament_id=tour.id, status="completed",
                scorecard_json=json.dumps([{"user_id":user.id, "roster_id":linked[0].id,
                    "player_id":player.id,"name":"Original","team_name":"Team",
                    "batted":True,"bat_runs":55,"bat_balls":30}]))
            db.add(fixture)
            db.flush()
            original_card = fixture.scorecard_json
            recompute_player_stats(db, tour.id)
            db.commit()
            revision = db.get(PlayerCatalogueRevision, 1).revision
            player.name = "Renamed"
            player.rating = 92
            player.bat_rating = 93
            player.country = "Australia"
            player.gender = "Female"
            player.gen_card_file_id = "old-card"
            db.commit()
            assert [cp.id for cp in linked] == original_ids
            for cp in linked:
                details = json.loads(cp.details_json)
                assert cp.name == "Renamed" and details["rating"] == 92
                assert details["bat_rating"] == 93 and details["gender"] == "Female"
                assert details["auction_price_lakh"] == 1800 and details["tier"] == "Gold"
            assert [cp.is_overseas for cp in linked] == [True, False]
            assert variant.name == "Original" and variant.rating == 95
            assert player.gen_card_file_id is None
            assert db.get(PlayerCatalogueRevision, 1).revision > revision
            assert fixture.scorecard_json == original_card
            recompute_player_stats(db, tour.id)
            db.flush()
            stat = db.query(TournamentPlayerStats).one()
            assert stat.name == "Renamed" and stat.bat_runs == 55
            # A failed edit cannot leave only half the linked copies changed.
            player.name = "Not committed"
            db.flush()
            db.rollback()
            assert player.name == "Renamed"
            assert all(cp.name == "Renamed" for cp in linked)
    finally:
        engine.dispose()
