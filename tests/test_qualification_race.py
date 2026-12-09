"""Regression tests for the Qualification Race read model and ownership."""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from services import qualification_race as race, standings
from services.qualification_race_scenarios import Projection, scenario_match

POINTS = (2, 1, 0, 1)


def test_fixture_branch_is_joint_and_clinch_elimination_are_conservative():
    # A and B cannot both win against one another, but a shared point
    # can leave both tied with C. Equal points remain unresolved.
    base = ((1, 4), (2, 4), (3, 5))
    fixtures = ((9, 1, 2),)
    best, worst, wins, _ = race._solve(base, fixtures, (2,0,0,0), 3, 2)
    assert (best, worst, wins) == (1, 2, 0)
    best, worst, _, _ = race._solve(base, fixtures, POINTS, 3, 2)
    assert worst == 3  # tie or no-result gives both rivals 5
    assert race._status(best, worst, None, 2) == "Still open"
    # If both rivals have 4, a win gives one 6, and the other 4.
    best, worst, _, _ = race._solve(base, fixtures, POINTS, 3, 2, ((9, 0),))
    assert (best, worst) == (2, 2)
    assert race._status(best, worst, None, 2) == "Qualified"
    best, worst, _, _ = race._solve(((1, 9), (2, 8), (3, 2)), (), POINTS, 3, 2)
    assert race._status(best, worst, None, 2) == "Eliminated"


def test_paths_require_both_results_and_never_resolve_ties_by_guessing():
    # A must beat D and B must lose to C. A cannot overtake C.
    base = ((1, 4), (2, 5), (3, 10), (4, 0))
    fixtures = ((11, 1, 4), (12, 2, 3))
    proof = race._paths(base, fixtures, POINTS, 1, 2)
    assert proof["needs_help"]  # a rival win eliminates A regardless of A's result
    assert any({(x["fixture_id"], x["outcome"]) for x in path} ==
               {(11, "team1"), (12, "team2")} for path in proof["paths"])
    assert not proof["controls"]


def test_exact_proof_of_other_results_dependency():
    base = ((1, 4), (2, 5), (3, 10), (4, 0))
    fixtures = ((11, 1, 4), (12, 2, 3))
    proof = race._paths(base, fixtures, (3, 1, 0, 1), 1, 2)
    assert proof["needs_help"] and not proof["controls"]


def test_nonstandard_points_and_large_schedule_safe_bounds():
    base = tuple((i, 0) for i in range(1, 16))
    fixtures = tuple((i, i % 14 + 1, 15) for i in range(1, 23))
    best, worst, wins, method = race._solve(base, fixtures, (2, 4, -1, 1), 15, 8)
    assert method == "safe point bounds"
    assert 1 <= best <= worst <= 15
    assert wins is None  # a win isn't the highest configured award


def test_scorecard_validation_all_out_chase_no_result_and_super_over():
    f = SimpleNamespace(team1_id=1, team2_id=2)
    score = dict(batting_first=1, runs1=180, balls1=113, wickets1=10,
                 runs2=185, balls2=98, wickets2=4)
    match, known = scenario_match(f, {"outcome": "team2", "scorecard": score}, 120)
    assert known and match.inn1_balls == 113 and match.inn2_balls == 98
    rows = standings.tally([(1, "A", 0), (2, "B", 0)], [match])
    assert standings.nrr(rows[2]) == pytest.approx(185 / (98/6) - 180 / (120/6))
    with pytest.raises(ValueError):
        scenario_match(f, {"outcome": "team1", "scorecard": score}, 120)
    with pytest.raises(ValueError):
        scenario_match(f, {"outcome": "team2", "scorecard": dict(score, runs2=187)}, 120)
    with pytest.raises(ValueError):
        scenario_match(f, {"outcome": "team2", "scorecard": dict(score, wickets1=4)}, 120)
    nr, known = scenario_match(f, {"outcome": "no_result"}, 120)
    assert known and standings.tally([(1,"A",0)], [nr])[1].balls_for == 0
    tied = dict(score, runs2=180, balls2=120, super_over=True)
    match, known = scenario_match(f, {"outcome": "team2", "scorecard": tied}, 120)
    assert known and match.winner_team_id == 2


def test_unrounded_nrr_decides_display_tie():
    def row(id, runs):
        return SimpleNamespace(id=id, points=8, won=4, runs_for=runs,
                               balls_for=60000, runs_against=10000, balls_against=60000,
                               sort_order=id)
    a, b = row(1, 10001), row(2, 10002)
    ordered = standings.order([a,b], "nrr_wins_h2h")
    assert a._nrr == b._nrr == 0
    assert [r.id for r in ordered] == [2,1]


@pytest.fixture
def database(tmp_path):
    from models import Base
    engine = create_engine(f"sqlite:///{tmp_path / 'race.sqlite'}")
    Base.metadata.create_all(engine)
    try:
        yield engine
    finally:
        engine.dispose()


def make_tour(session, name="Season 6", count=15, offset=0):
    from models import Tournament, TournamentTeam, User
    tour = Tournament(name=name, kind="letsplay", format="League",
                      status="active", is_active=True, overs=20)
    session.add(tour); session.flush()
    for i in range(count):
        tg = 101 + i + offset
        session.add(User(telegram_id=tg))
        session.add(TournamentTeam(tournament_id=tour.id, user_tg_id=tg,
                                   name=f"Team {i+1}", short_name=f"T{i+1}"))
    session.flush()
    return tour


def test_season_six_actual_preset_parity_corrections_and_carry(database):
    from services import tournament_service as ts, tournament_studio as studio
    with Session(database, autoflush=False) as session:
        tour = make_tour(session)
        studio.save_plan(session, tour.id, studio.preset())
        assert studio.publish(session, tour.id, 1) == 165
        session.flush()
        first = studio.active_stage(session, tour.id)
        snap = race.snapshot(session, tour)
        assert snap["cutoffs"] == [("Super 8",8)]
        assert len(snap["fixtures"]) == 165
        assert all(r["max_points"] == 44 for r in snap["table"])
        team = snap["table"][0]["id"]
        assert race.detail(snap, team)["cutoffs"][0]["method"] == "safe point bounds"
        matches = studio.match_query(session, first).order_by("match_no").all()
        def complete(f, i):
            f.status = "completed"
            f.result_type = "win"
            f.winner_team_id = f.team1_id if i % 3 else f.team2_id
            f.inn1_runs, f.inn2_runs = (180,145) if i % 3 else (150,151)
            f.inn1_balls, f.inn2_balls = (120,120) if i % 3 else (120,101)
        for i, f in enumerate(matches[:-6]):
            complete(f,i)
        session.flush()
        snap = race.snapshot(session, tour)
        assert len(snap["fixtures"]) == 6
        assert [(r["id"], r["points"], round(r["nrr"],3)) for r in snap["table"]] == [
            (r.id,r.points,r._nrr) for r in ts.points_table(session,tour.id)]
        team = snap["table"][7]["id"]
        assert race.detail(snap,team)["cutoffs"][0]["method"] == "enumerated points"
        projection = Projection(session,tour,snap)
        fixture = matches[-1]
        scenario = dict(fixture_id=fixture.id,outcome="team1")
        hypothetical = projection.project([scenario])
        assert hypothetical["unknown_nrr"] == sorted((fixture.team1_id,fixture.team2_id))
        assert not session.dirty
        with pytest.raises(ValueError):
            projection.project([scenario,scenario])
        with pytest.raises(ValueError):
            projection.project([dict(fixture_id=matches[0].id,outcome="team1")])
        matches[0].inn2_runs += 1
        session.flush()
        assert race.snapshot(session,tour)["revision"] != snap["revision"]
        for i,f in enumerate(matches[-6:]):
            complete(f,i)
        session.flush()
        studio.advance(session,tour.id)
        assert studio.publish(session,tour.id,2) == 28
        session.flush()
        super8 = race.snapshot(session,tour)
        assert super8["cutoffs"] == [("IPL Playoffs",4),("Qualifier 1",2)]
        assert sorted(r["points"] for r in super8["table"]) == [0,0,1,1,2,2,3,4]
        assert all(r["max_points"] == r["points"]+14 for r in super8["table"])


def test_duplicate_team_names_do_not_leak_into_other_tournament(database):
    from services import tournament_studio as studio
    with Session(database, autoflush=False) as session:
        a = make_tour(session,"One",4)
        b = make_tour(session,"Two",4,offset=100)
        b.is_active = False
        session.flush()
        plan = [dict(name="League",teams=4,format="single",qualification={"overall":2}),
                dict(name="Final",teams=2,format="elimination")]
        for t in (a,b):
            studio.save_plan(session,t.id,plan)
            studio.publish(session,t.id,1)
        sa,sb = race.snapshot(session,a),race.snapshot(session,b)
        assert {r["name"] for r in sa["table"]} == {r["name"] for r in sb["table"]}
        assert not {r["id"] for r in sa["table"]} & {r["id"] for r in sb["table"]}
        with pytest.raises(ValueError):
            race.detail(sa,sb["table"][0]["id"])


@pytest.mark.asyncio
async def test_telegram_button_owner_only(monkeypatch):
    from handlers import qualification_race as handler
    q = SimpleNamespace(data="ctq:100:7:0:0",from_user=SimpleNamespace(id=101),
                        answer=AsyncMock(),edit_message_text=AsyncMock())
    load = AsyncMock()
    monkeypatch.setattr(handler,"_load",load)
    await handler.ctqual_callback(SimpleNamespace(callback_query=q),None)
    q.answer.assert_awaited_once_with("Only the requester can use these buttons.",show_alert=True)
    load.assert_not_called()
    q.edit_message_text.assert_not_called()


def test_conditional_nrr_defend_and_chase_example():
    p = Projection.__new__(Projection)
    p.data = {"cutoffs":[("Playoffs",2)]}
    p.stage = None
    p.points = POINTS
    p.quota = 120
    p.kind = "nrr_wins_h2h"
    p.rules = None
    def row(id, name, pts, rf):
        return SimpleNamespace(id=id,name=name,sort_order=id,played=4,won=pts//2,
            lost=0,tied=0,no_result=0,points=pts,runs_for=rf,balls_for=480,
            runs_against=600,balls_against=480)
    p.rows = [row(1,"Leader",10,650),row(2,"Trichy",6,600),
              row(3,"Rajasthan",6,610),row(4,"Gujarat",4,580)]
    p.fixtures = {11:SimpleNamespace(team1_id=2,team2_id=4),
                  12:SimpleNamespace(team1_id=3,team2_id=1)}
    p.completed = [SimpleNamespace(team1_id=3,team2_id=2,winner_team_id=3,result_type="win")]
    rival = dict(fixture_id=12,outcome="team1",scorecard=dict(batting_first=3,
                 runs1=160,balls1=120,wickets1=4,runs2=140,balls2=120,wickets2=6))
    result = p.target(2,11,2,180,"defend",[rival])
    assert result["available"] and result["max_value"] == 149
    result = p.target(2,11,2,180,"chase",[rival])
    assert result["available"] and result["max_value"] == 98
    assert p.target(2,11,2,180,"defend",[dict(fixture_id=12,outcome="team1")])["available"] is False


def test_live_extras_correction_and_official_cutoff(monkeypatch):
    from services import tournament_webapp
    data = {"fixture_rows": [{"status":"live", "id":12, "team1":3,
                             "team2":1, "match_no":12}]}
    card = {"ok":True, "innings":[{"bat_team":"Rajasthan", "runs":140,
            "wickets":3, "overs":"18.0"}], "total_overs":20,
            "current_innings":2, "target":141, "ball_format":"T20"}
    monkeypatch.setattr(tournament_webapp, "fixture_scorecard", lambda *a: card)
    tour = SimpleNamespace(overs=20)
    assert race.live_scores(None,tour,data)[0]["legal_balls_remaining"] == 12
    card["innings"][0]["runs"] = 141
    live = race.live_scores(None,tour,data)[0]
    assert (live["runs"],live["legal_balls_remaining"]) == (141,12)
    card["innings"][0]["runs"] = 140
    assert race.live_scores(None,tour,data)[0]["runs"] == 140
    data["fixture_rows"][0]["status"] = "completed"
    assert race.live_scores(None,tour,data) == []
    base = ((1,10),(2,6),(3,6),(4,4))
    fixtures = ((11,2,4),(12,3,1))
    # Own win and rival loss guarantees top two, rival win leaves NRR open.
    assert race._solve(base,fixtures,POINTS,2,2,((11,0),(12,1)))[:2] == (2,2)
    assert race._solve(base,fixtures,POINTS,2,2,((11,0),(12,0)))[:2] == (2,3)
    # Once the rival wins officially, it cannot be branched again.
    assert race._solve(((1,10),(2,6),(3,8),(4,4)),((11,2,4),),
                       POINTS,2,2,((11,0),))[:2] == (2,3)
