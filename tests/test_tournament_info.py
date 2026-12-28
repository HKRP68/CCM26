"""The file with everything about a tournament (``services.tournament_info``)."""
import json

from models import AuctionFranchise, AuctionLot, AuctionSeason, ChallengePlayer, TournamentHonour, Tournament
from services import club_coaches, home_ground, tournament_info as I
from test_team_sheet import empty, world  # noqa: F401  (fixtures)


def test_everything_and_no_telegram_ids(world):  # noqa: F811
    db, tour, team = world.db, world.tour, world.team
    team.owner_tg_id, team.owner_name, team.home_stadium, tour.pitch_mode = 555000111, "Asha", "Eden Gardens", "ground"
    db.commit()
    home_ground.set_types(db, tour, team, ["Dry", "Green", "Flat"])
    tour.league_id = tour.league_id or 1
    before = Tournament(name="Season 6", league_id=tour.league_id, league_name="L", status="completed")
    db.add(before)
    db.flush()
    db.add(TournamentHonour(tournament_id=before.id, tournament_name="Season 6", award="champion", team_name="Alpha"))
    db.commit()
    made = I.collect(db, db.merge(tour))
    text = json.dumps(made, default=str)
    alpha = next(t for t in made["teams"] if t["name"] == team.name)
    assert (alpha["owner"], alpha["home_stadium"], alpha["home_pitches"]) == ("Asha", "Eden Gardens", ["Dry", "Green", "Flat"])
    assert len(alpha["players"]) == db.query(ChallengePlayer).filter_by(team_id=team.challenge_team_id).count() > 11
    assert {"name", "role", "rating", "overseas", "captain"} <= set(alpha["players"][0])
    assert made["matches"] and made["matches"][0]["team1"] and made["not_available"] == []
    assert made["past_winners"][0]["team"] == "Alpha" and "555000111" not in text
    assert any("no coaches" in line for line in made["still_missing"])


def test_a_part_that_fails_is_named_and_the_rest_is_there(world, monkeypatch):  # noqa: F811
    monkeypatch.setattr(club_coaches, "world", lambda *a: 1 / 0)
    made = I.collect(world.db, world.tour)
    assert made["not_available"] == ["coaches"] and made["teams"][0]["players"]


def test_the_captain_is_the_one_the_owner_named(world):  # noqa: F811
    from services import team_captain
    db, tour, team = world.db, world.tour, world.team
    player = db.query(ChallengePlayer).filter_by(team_id=team.challenge_team_id).order_by(ChallengePlayer.id).offset(2).first()
    db.commit()
    team_captain.choose(db, tour, team, player.id)
    db.expire_all()
    found = next(t for t in I.collect(db, tour)["teams"] if t["name"] == team.name)
    assert found["captain"] == player.name and [p["name"] for p in found["players"] if p["captain"]] == [player.name]


def test_auction_prices(world):  # noqa: F811
    db, tour, team = world.db, world.tour, world.team
    player = db.query(ChallengePlayer).filter_by(team_id=team.challenge_team_id).first()
    season = AuctionSeason(name="S7", league_id=tour.league_id)
    db.add(season)
    db.flush()
    club = AuctionFranchise(season_id=season.id, name=team.name, short_name="ALP")
    db.add(club)
    db.flush()
    db.add(AuctionLot(season_id=season.id, name=player.name, lot_no=1, base_price_lakh=20, status="sold", sold_to_id=club.id, sold_price_lakh=725))
    db.commit()
    found = next(t for t in I.collect(db, tour)["teams"] if t["name"] == team.name)["players"]
    assert next(p for p in found if p["name"] == player.name)["price"] == 72_500_000
