"""Top 8 Double Chance Playoffs (``services.double_chance``)."""
from collections import Counter
from datetime import datetime
import io
import random
import shutil

from PIL import Image
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import database
from models import ChallengeLeague, Tournament, TournamentMatch as F, TournamentTeam
from services import (bracket_image, double_chance as D, home_ground, knockout_service as K, league_schedule_service as L,
                      match_days, qualification, tournament_match_settings as S, tournament_service as TS)
from test_team_sheet import empty  # noqa: F401  (fixture)

FIRST = {"qualifier_1": (1, 4), "qualifier_2": (2, 3), "eliminator_1": (5, 8), "eliminator_2": (6, 7)}


class Season:
    def __init__(self, db, teams):
        self.db = db
        league = ChallengeLeague(mode_id=1, name="CMU", short_code="CMU")
        db.add(league)
        db.flush()
        self.tour = Tournament(name="CMU League Season 7", league_id=league.id, league_name="CMU", status="active", overs=20, max_teams=teams,
                               league_format="double_rr", knockout_type=D.TYPE, pitch_mode="ground", special_graphics_type=4, points_win=2, points_tie=1, points_loss=0, points_no_result=1)
        db.add(self.tour)
        db.flush()
        self.teams = [TournamentTeam(tournament_id=self.tour.id, name=f"Team {n}", short_name=f"T{n}", sort_order=n, points=100 - 2 * n) for n in range(1, teams + 1)]
        db.add_all(self.teams)
        db.commit()
        self.place = {t.id: n for n, t in enumerate(self.teams, 1)}

    def draw(self, monkeypatch=None):
        """The bracket from a table in which team 1 is first, team 2 second and so on."""
        made = K.generate_knockout(self.db, self.tour.id)
        self.db.commit()
        return made

    def m(self, stage):
        self.db.expire_all()
        return self.db.query(F).filter_by(tournament_id=self.tour.id, stage=stage).one()

    def sides(self, stage):
        m = self.m(stage)
        return tuple(self.place.get(i) for i in (m.team1_id, m.team2_id))

    def home(self, stage):
        return self.place.get(self.m(stage).home_team_id)

    def win(self, stage, place):
        """``place``: where the winner finished in the league."""
        m = self.m(stage)
        assert place in self.sides(stage)
        TS.simulate_fixture(self.db, m.id, "1" if self.place[m.team1_id] == place else "2", random.Random(5))
        self.db.commit()


@pytest.fixture
def season(monkeypatch, tmp_path, empty):  # noqa: F811
    engine = create_engine(f"sqlite:///{shutil.copy(empty, tmp_path)}", connect_args={"check_same_thread": False})
    factory = sessionmaker(bind=engine)
    for name, value in dict(engine=engine, SessionLocal=factory, get_session=factory).items():
        monkeypatch.setattr(database, name, value)
    db = factory()
    yield lambda teams=15: Season(db, teams)
    db.close()
    engine.dispose()


def test_fifteen_teams_from_the_first_match_to_the_title(season):
    """210 league matches, 28 a team with 14 at home, then the nine playoffs make themselves."""
    s = season()
    L.generate_schedule(s.db, s.tour.id)
    s.db.commit()
    league = s.db.query(F).filter_by(tournament_id=s.tour.id).all()
    assert len(league) == 210
    assert set(Counter(i for f in league for i in (f.team1_id, f.team2_id)).values()) == {28}
    assert set(Counter(f.home_team_id for f in league).values()) == {14}
    assert qualification.spots_for(s.tour) == 8
    rng = random.Random(7)
    for f in league[:-1]:           # results without the slow scorecards
        f.status, f.completed_at, f.result_type = "completed", datetime.utcnow(), "win"
        f.inn1_runs, f.inn1_wickets, f.inn1_balls, f.inn2_runs, f.inn2_wickets, f.inn2_balls = 160 + rng.randrange(9), 5, 120, 140, 7, 120
        f.winner_team_id = f.team1_id
    s.tour.fixtures_all_at_once = True
    s.db.commit()
    TS.simulate_fixture(s.db, league[-1].id, "1", rng)
    s.db.commit()
    s.db.expire_all()
    playoffs = s.db.query(F).filter(F.tournament_id == s.tour.id, F.stage.in_(K.KNOCKOUT_STAGES)).order_by(F.match_no).all()
    assert [p.match_no for p in playoffs] == list(range(211, 220)) and s.tour.knockout_generated
    s.place = {t.id: n for n, t in enumerate(TS.points_table(s.db, s.tour.id), 1)}
    assert {stage: s.sides(stage) for stage in FIRST} == FIRST
    for stage, *_rest in D.MATCHES:
        s.win(stage, min(s.sides(stage)))
    assert s.db.query(F).filter_by(tournament_id=s.tour.id, status="completed").count() == 219
    assert s.place[TS.tournament_champion(s.db, s.tour.id).id] == 1


@pytest.fixture
def drawn(season):
    s = season(15)
    assert s.draw() == 9
    return s


def test_who_meets_whom_and_who_is_at_home(drawn):
    s = drawn
    assert {stage: s.sides(stage) for stage in FIRST} == FIRST
    assert [s.home(stage) for stage in FIRST] == [1, 2, 5, 6]
    assert s.sides("knockout_1") == (None, None) and s.home("knockout_1") is None and s.m("knockout_1").pitch_type is None
    s.win("eliminator_1", 8)                         # results in any order still find their own side
    assert s.sides("knockout_1") == (None, 8) and s.home("knockout_1") is None
    s.win("qualifier_1", 4)                          # an upset: first loses, and gets the second chance
    assert s.sides("knockout_1") == (1, 8) and s.home("knockout_1") == 1
    s.win("qualifier_2", 2)
    s.win("eliminator_2", 6)
    assert s.sides("knockout_2") == (3, 6) and s.home("knockout_2") == 3
    s.win("knockout_2", 3)
    assert s.sides("semifinal_1") == (4, 3) and s.home("semifinal_1") == 3      # the first seed of the two, not the first name
    s.win("knockout_1", 1)
    assert s.sides("semifinal_2") == (2, 1) and s.home("semifinal_2") == 1
    s.win("semifinal_1", 4)
    s.win("semifinal_2", 1)
    assert s.sides("final") == (4, 1) and s.home("final") is None
    L.assign_fixture_venues(s.db, s.tour.id)         # nothing gives the final a home team later
    s.db.commit()
    assert s.home("final") is None


def test_home_playoffs_use_the_home_pitch_and_stadium_and_the_final_the_neutral_list(season):
    from services.tournament_stadiums import all_rows
    s = season(8)
    names = [row["name"] for row in all_rows()][:3]
    s.teams[0].home_stadium, s.teams[4].home_stadium = names[0], names[1]
    s.db.commit()
    s.draw()
    S.save_playoff_settings(s.db, s.tour, ["Dusty"], [names[2]])
    s.db.commit()
    assert s.m("qualifier_1").venue == names[0] and s.m("eliminator_1").venue == names[1]
    assert home_ground.hosted(s.tour, s.m("qualifier_1")) and s.m("qualifier_1").pitch_type is None        # its owner may choose
    assert (s.m("final").venue, s.m("final").pitch_type) == (names[2], "Dusty") and not home_ground.hosted(s.tour, s.m("final"))
    q1 = s.m("qualifier_1")
    before = home_ground.freshest(home_ground.pitches(s.db, s.tour, s.teams[0]))
    assert home_ground.take(s.db, s.tour, q1)["type"] == before.type
    s.db.commit()
    s.win("qualifier_1", 1)
    assert any(p.wear for p in home_ground.pitches(s.db, s.tour, s.teams[0]))                              # and it wears


def test_taking_a_result_back_opens_the_next_match_again(drawn):
    s = drawn
    s.win("qualifier_1", 1)
    s.win("eliminator_1", 5)
    assert s.sides("knockout_1") == (4, 5) and s.home("knockout_1") == 4
    m = s.m("qualifier_1")
    K.retract_bracket(s.db, m)
    m.winner_team_id = m.team2_id                    # the other team won after all
    K.advance_bracket(s.db, m)
    s.db.commit()
    assert s.sides("knockout_1") == (1, 5) and s.home("knockout_1") == 1 and s.sides("semifinal_1") == (4, None)


def test_the_calendar_and_who_is_out(drawn):
    from services.stats_hub.owner_news import fates
    s = drawn
    s.tour.fixture_release_mode, s.tour.match_playoffs_per_day = "matchday", 2
    s.db.commit()
    match_days.sync(s.db, s.tour, start=datetime(2027, 1, 30))
    s.db.commit()
    days = {}
    for f in s.db.query(F).order_by(F.match_no):
        days.setdefault(f.match_day, []).append(f.stage)
    assert list(days.values()) == [["qualifier_1", "qualifier_2"], ["eliminator_1", "eliminator_2"], ["knockout_1", "knockout_2"], ["semifinal_1", "semifinal_2"], ["final"]]
    s.tour.fixture_release_mode = "all"
    s.db.query(F).update({F.opens_at: None})         # the days are checked, so play them now
    s.db.commit()
    s.win("qualifier_1", 4)
    s.win("qualifier_2", 3)
    s.win("eliminator_1", 5)
    now = {s.place[team]: state for team, (state, _words) in fates(s.db, s.tour).items()}
    assert now[1] == now[2] == "through" and now[8] == "out" and now[9] == "out"


def test_the_race_and_the_guide_know_the_format(season):
    from services import qualification_race as R
    from services.stats_hub import views
    s = season(15)
    assert R._cutoffs(s.db, s.tour, None) == [("Playoffs", 8), (R.SECOND_CHANCE, 4)]
    assert "top four can lose once" in views.guide(s.db, s.tour)["knockout"]
    s.draw()
    assert R.snapshot(s.db, s.tour)["published"][R.SECOND_CHANCE] == {t.id for t in s.teams[:4]}


def test_the_pictures(drawn):
    s = drawn
    for stage, place in (("qualifier_1", 4), ("eliminator_1", 5)):
        s.win(stage, place)
    from services.s7 import playoffs
    view = playoffs.view_of(s.db, s.tour)
    assert [[m["label"].split("  ")[0] for m in column] for column in view["rounds"]][1:] == [["KNOCKOUT 1", "KNOCKOUT 2"], ["SEMIFINAL 1", "SEMIFINAL 2"], ["FINAL"]]
    ids = {stage: s.m(stage).id for stage, *_ in D.MATCHES}
    assert (ids["qualifier_1"], ids["knockout_1"], 0, True, True) in view["lines"] and (ids["knockout_1"], ids["semifinal_2"], 1, False, False) in view["lines"]
    for kind in (4, 0):          # the Season 7 look, and the plain one
        s.tour.special_graphics_type = kind
        s.db.commit()
        assert Image.open(io.BytesIO(bracket_image.render(s.db, s.tour))).width > 900


def test_too_few_teams(season):
    with pytest.raises(ValueError, match="at least 8"):
        season(7).draw()


def test_the_old_formats_stay_as_they_were(season):
    s = season(8)
    s.tour.knockout_type = "ipl_playoffs"
    s.db.commit()
    assert s.draw() == 4
    assert [s.home(stage) for stage in ("qualifier1", "eliminator")] == [1, 3]
    s.win("qualifier1", 2)
    s.win("eliminator", 3)
    assert s.sides("final") == (2, None) and s.sides("qualifier2") == (1, 3)
