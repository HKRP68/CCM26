"""Integration tests for the opt-in tournament stages on isolated SQLite databases."""

from concurrent.futures import ThreadPoolExecutor
from itertools import combinations
from threading import Barrier

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from services import pot_round_robin as pbrr
from services import tournament_studio as studio


def setup_tour(session, count=15, *, plan=None):
    from models import Tournament, TournamentTeam, User

    tour = Tournament(name="Studio test cup", kind="letsplay", format="League",
                      status="active", is_active=True, overs=20)
    session.add(tour)
    session.flush()
    for i in range(count):
        session.add(User(telegram_id=101 + i))
        session.add(TournamentTeam(tournament_id=tour.id, user_tg_id=101 + i,
                                   name=f"Team {i + 1}"))
    session.flush()
    if plan is not None:
        studio.save_plan(session, tour.id, plan)
    return tour


@pytest.fixture
def database(tmp_path):
    from models import Base

    engine = create_engine(f"sqlite:///{tmp_path / 'studio.sqlite'}")
    Base.metadata.create_all(engine)
    try:
        yield engine
    finally:
        engine.dispose()


def result(session, fixture, winner="1"):
    from services.tournament_service import record_manual_result

    return record_manual_result(session, fixture.id, inn1_runs=160, inn1_wickets=4, inn1_overs=20,
                                inn2_runs=130, inn2_wickets=8, inn2_overs=20, winner_slot=winner)


def finish_stage(session, stage):
    for fixture in studio.match_query(session, stage).order_by("match_no").all():
        result(session, fixture)


def test_preset_end_to_end_and_independent_stats(database):
    from models import Tournament, TournamentHonour, TournamentMatch, TournamentPrizePayout, TournamentTeam
    from services import tournament_awards, tournament_service as ts, tournament_webapp as webapp
    from services.scorecard_import import record_import

    with Session(database, autoflush=False) as session:
        plan = studio.preset()
        plan[1]["automatic"] = True
        plan[2]["automatic"] = True
        tour = setup_tour(session, plan=plan)
        tournament_awards.set_prize(tour, "champion", 100, 0)
        tid = tour.id
        assert studio.publish(session, tid, 1) == 165
        session.commit()
    with Session(database, autoflush=False) as session:
        tour = session.get(Tournament, tid)
        first, middle, bracket = studio.stages(session, tid)
        ids = studio._team_ids(session, tid)
        assert len(ids) == 15
        members = studio._members(session, first)
        assert {pot: sum(m.pot_no == pot for m in members) for pot in (1, 2, 3)} == {1: 5, 2: 5, 3: 5}
        assert {m.group_no for m in members} == {1}
        report = studio.published_fairness(session, first)
        assert report["total_fixtures"] == 165
        assert all((row["matches"], row["home"], row["away"]) == (22, 11, 11)
                   for row in report["teams"].values())
        assert studio.publish(session, tid, 1) == 0
        with pytest.raises(ValueError, match="previous stage"):
            studio.preview(session, middle)
        fixtures = studio.match_query(session, first).order_by("match_no").all()
        player = session.query(TournamentTeam).filter_by(id=fixtures[0].team1_id).one()
        user_id = session.query(TournamentTeam).filter_by(id=player.id).one().user_tg_id
        from models import User
        player_id = session.query(User).filter_by(telegram_id=user_id).one().id
        for stage in (first, middle):
            fixtures = studio.match_query(session, stage).order_by("match_no").all()
            assert len(fixtures) == (165 if stage.position == 1 else 28)
            if stage.position == 2:
                table = studio.stage_table(session, stage)
                assert len(table) == 8
                assert sorted(row["starting_points"] for row in table) == [0, 0, 1, 1, 2, 2, 3, 4]
                assert all(row["played"] == row["nrr"] == row["match_points"] == 0 for row in table)
            sample = fixtures[0]
            teams = [session.get(TournamentTeam, pk) for pk in (sample.team1_id, sample.team2_id)]
            record_import(session, dict(
                fixture=sample, swap_sides=False, winner_team_id=sample.team1_id, result_text="Won",
                innings=[dict(team=team, runs=runs, wickets=5, balls=120)
                         for team, runs in zip(teams, (160, 130))],
                lines=[dict(user_id=player_id, name="Test batter", team_name=player.name,
                            batted=True, bat_runs=55, bat_balls=38)]
            ))
            for fixture in fixtures[1:]:
                result(session, fixture)
            assert ts.tournament_champion(session, tid) is None
            assert session.query(TournamentPrizePayout).count() == 0
            assert session.query(TournamentHonour).count() == 0
        q1, elim, q2, final = studio.match_query(session, bracket).order_by("match_no").all()
        assert len(studio._members(session, bracket)) == 4
        # Reverse completion order exercises the named bracket slots.
        result(session, elim)
        result(session, q1)
        assert (q2.team1_id, q2.team2_id) == (q1.team2_id, elim.winner_team_id)
        result(session, q2)
        assert (final.team1_id, final.team2_id) == (q1.winner_team_id, q2.winner_team_id)
        assert session.query(TournamentPrizePayout).count() == 0
        result(session, final)
        assert ts.tournament_champion(session, tid).id == final.winner_team_id
        assert session.query(TournamentHonour).filter_by(tournament_id=tid, award="champion").count() == 1
        payouts = session.query(TournamentPrizePayout).filter_by(tournament_id=tid).all()
        assert len(payouts) == 1 and payouts[0].status == "paid"
        tournament_awards.finalize(session, tour)
        assert session.get(User, payouts[0].user_id).total_coins == 100
        assert session.query(TournamentPrizePayout).filter_by(tournament_id=tid).count() == 1
        assert [s.state for s in studio.stages(session, tid)] == ["completed"] * 3
        assert session.query(TournamentMatch).filter_by(tournament_id=tid, status="completed").count() == 197
        assert [n for n, in session.query(TournamentMatch.match_no).order_by(TournamentMatch.match_no)] == list(range(1, 198))
        assert studio._team_ids(session, tid) == ids
        ts.recompute_player_stats(session, tid)
        session.flush()
        overall = ts.stat_leaders(session, tid)["most_runs"][0]
        assert (overall.bat_runs, overall.matches) == (110, 2)
        assert ts.stat_leaders(session, tid, stage_id=middle.id)["most_runs"][0].bat_runs == 55
        assert len(first.final_table) == 15 and all(row["played"] == 22 for row in first.final_table)
        assert len(middle.final_table) == 8 and all(row["played"] == 7 for row in middle.final_table)
        payload = webapp.tournament_payload(session, tour)
        assert [stage["fixtures"] for stage in payload["competition_stages"]] == [165, 28, 4]
        assert len(payload["fixtures"]) == 197


def test_reciprocal_pots_and_custom_feasibility():
    pots = [[1, 2], [3, 4, 5, 6]]
    quotas = [[1, 2], [1, 2]]
    rounds = pbrr.build_schedule(pots, quotas, target=8, seed=190)
    assert rounds == pbrr.build_schedule(pots, quotas, target=8, seed=190)
    report = pbrr.fairness_report(range(1, 7), rounds, pots=pots)
    matrix = report["opponent_matrix"]
    assert report["total_fixtures"] == 24
    for a, b in combinations(matrix, 2):
        assert matrix[a][b] == matrix[b][a] in {1, 2}
    assert all(row["home"] == row["away"] == 4 for row in report["teams"].values())
    assert report["teams"][1]["matches_by_pot"] == [2, 6]
    assert report["teams"][3]["matches_by_pot"] == [3, 5]
    with pytest.raises(ValueError, match="reciprocal"):
        pbrr.build_schedule(pots, [[1, 1], [1, 2]])
    with pytest.raises(ValueError, match="internal repeat slots"):
        pbrr.build_schedule([[1, 2, 3]], [[1]])
    with pytest.raises(ValueError, match="match target"):
        pbrr.build_schedule(pots, quotas, target=9)
    with pytest.raises(ValueError, match="rounds between rematches"):
        pbrr.build_schedule(pots, quotas, min_spacing=100)


def test_concurrent_last_results_and_publication_retry(database):
    from models import TournamentMatch
    with Session(database, autoflush=False) as session:
        tour = setup_tour(session, 4, plan=[
            dict(name="League", teams=4, format="single", qualification={"overall": 2}),
            dict(name="Final", teams=2, format="elimination", automatic=True),
        ])
        tid = tour.id
        studio.publish(session, tid, 1)
        league = studio.active_stage(session, tid)
        fixtures = studio.match_query(session, league).order_by("match_no").all()
        for fixture in fixtures[:-2]:
            result(session, fixture)
        last_ids = [f.id for f in fixtures[-2:]]
        session.commit()

    barrier = Barrier(2)
    def finish(pk):
        with Session(database, autoflush=False) as session:
            fixture = session.get(TournamentMatch, pk)
            barrier.wait(timeout=10)
            result(session, fixture)
            session.commit()
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(finish, last_ids))

    with Session(database, autoflush=False) as session:
        stages = studio.stages(session, tid)
        assert [s.state for s in stages] == ["completed", "active"]
        assert studio.match_query(session, stages[1]).count() == 1
        assert studio.publish(session, tid, 2) == 0
        assert studio.advance(session, tid) == 0


def test_correction_invalidates_qualification_and_protects_played_stages(database):
    from services.tournament_service import delete_tournament_match

    with Session(database, autoflush=False) as session:
        tour = setup_tour(session, 4, plan=[
            dict(name="League", teams=4, format="single", qualification={"overall": 3}),
            dict(name="Championship", teams=3, format="single", automatic=True),
        ])
        studio.publish(session, tour.id, 1)
        league, championship = studio.stages(session, tour.id)
        finish_stage(session, league)
        original = studio.match_query(session, league).order_by("match_no").first()
        stale_revision = championship.source_revision
        delete_tournament_match(session, original.id)
        assert championship.state == "locked"
        assert studio.match_query(session, championship).count() == 0
        result(session, original, "2")
        assert championship.state == "ready"
        with pytest.raises(ValueError, match="preview changed"):
            studio.publish(session, tour.id, 2, expected_revision=stale_revision)
        studio.publish(session, tour.id, 2, expected_revision=championship.source_revision)
        second_fixture = studio.match_query(session, championship).order_by("match_no").first()
        result(session, second_fixture)
        with pytest.raises(ValueError, match="has started"):
            delete_tournament_match(session, original.id)
        assert studio.match_query(session, championship).count() == 3
        assert original.status == "completed"


def test_preview_release_and_legacy_opt_in(database):
    from services import cl_tournament_view as telegram, league_schedule_service as scheduler
    from services.tournament_service import points_table

    with Session(database, autoflush=False) as session:
        legacy = setup_tour(session, 4)
        legacy.league_format = "single_rr"
        assert scheduler.generate_schedule(session, legacy.id) == 6
        with pytest.raises(ValueError, match="no existing fixtures"):
            studio.save_plan(session, legacy.id, [dict(name="League", teams=4, format="single")])
        assert not studio.is_enabled(session, legacy.id)
        assert len(points_table(session, legacy.id)) == 4

        from models import Tournament, TournamentTeam
        staged = Tournament(name="Another cup", status="active", kind="letsplay")
        session.add(staged)
        session.flush()
        for i in range(4):
            session.add(TournamentTeam(tournament_id=staged.id, user_tg_id=i + 101, name=f"Team {i}"))
        session.flush()
        studio.save_plan(session, staged.id, [dict(name="Custom League", teams=4, format="single",
                                                  release_mode="manual", deadline_hours=48)])
        studio.publish(session, staged.id, 1)
        stage = studio.active_stage(session, staged.id)
        locked = studio.match_query(session, stage).filter_by(round_no=2).first()
        assert not scheduler.fixture_in_open_round(session, locked)
        assert scheduler.reserve_fixture(session, staged.id, locked.team1_id, locked.team2_id) is None
        assert "Custom League" in telegram.render_studio(session, staged, "overview")
        assert "Custom League" in telegram.render_studio(session, staged, "table")
        # The schedule shows the whole road: a round that has not opened for play
        # is kept and tagged 🔒, not hidden, so players can see what is coming.
        def _fixture_line(text):
            return next(ln for ln in text.splitlines() if f"#{locked.match_no} ·" in ln)

        locked_view = telegram.render_studio(session, staged, "fixtures", round_no=2)
        assert "No released fixtures" not in locked_view
        assert _fixture_line(locked_view).startswith("🔒")  # a later round
        assert scheduler.open_next_rounds(session, staged, 1)
        assert scheduler.fixture_in_open_round(session, locked)
        # Once the round opens, the fixture is tagged 🔓 (open) rather than 🔒.
        opened_view = telegram.render_studio(session, staged, "fixtures", round_no=2)
        assert _fixture_line(opened_view).startswith("🔓")  # open now


def test_studio_admin_preview_and_exports(database, monkeypatch):
    from admin import app
    import admin

    original = app.config["WTF_CSRF_ENABLED"]
    app.config["WTF_CSRF_ENABLED"] = False
    monkeypatch.setattr(admin, "get_session", lambda: Session(database, autoflush=False))
    try:
        with Session(database, autoflush=False) as session:
            tour = setup_tour(session)
            tid = tour.id
            session.commit()
        with app.test_client() as client:
            with client.session_transaction() as auth:
                auth["admin"] = True
                auth["admin_user"] = "studio-test"
            url = f"/tournaments/{tid}"
            manage = client.get(url)
            assert b"Stage plan" in manage.data
            assert b"Manage</a>" in manage.data
            assert f"{url}/studio".encode() not in manage.data
            assert client.get(url + "/studio").location == url
            import json
            response = client.post(url, data={"action": "stage_save", "plan": json.dumps(studio.preset())},
                                   follow_redirects=True)
            assert response.status_code == 200 and b"Preview schedule" in response.data
            preview = client.get(url + "/schedule/preview")
            assert b"165 fixtures" in preview.data and b"Opponent matrix" in preview.data
            assert b"Confirm and save 165 fixtures" in preview.data
            response = client.post(url, data={"action": "generate_schedule", "position": 1, "revision": 0,
                                              "return_to": "preview"}, follow_redirects=True)
            assert response.status_code == 200 and b"League Fixtures" in response.data
            assert b"Round opening controls" in response.data
            assert b"Add a fixture" not in response.data
            export = client.get(url + "/schedule?stage=1&export=fixtures")
            assert export.mimetype == "text/csv"
            assert len(export.get_data(as_text=True).splitlines()) == 166
            overview = client.get(url + "/dashboard?stage=1")
            assert overview.status_code == 200 and b"Points Table" in overview.data
            assert b"Starting 0" in overview.data
    finally:
        app.config["WTF_CSRF_ENABLED"] = original


def test_seeded_quota_only_coverage_and_protected_opponent():
    rounds = pbrr.build_schedule([[1, 2, 3, 4], [5, 6, 7, 8]], [[1, 1], [1, 1]],
                                 target=2, base_coverage="quota_only", max_meetings=1,
                                 protected=[(1, 5)], seed=2)
    report = pbrr.fairness_report(range(1, 9), rounds)
    assert report["total_fixtures"] == 8
    assert report["opponent_matrix"][1][5] == 1
    assert all(row["home"] == row["away"] == 1 for row in report["teams"].values())


def test_rank_normalization_and_head_to_head():
    from types import SimpleNamespace
    match = SimpleNamespace(team1_id=1, team2_id=2, winner_team_id=2, result_type="win",
                            inn1_runs=160, inn1_balls=120, inn2_runs=161, inn2_balls=120)
    rows = studio.standings.tally([(1, "One", 0), (2, "Two", 0)], [match])
    for row in rows.values():
        row.points = 2
        row.sort_order = row.id
        row.points_percentage = 0.5
    assert [row.id for row in studio._rank_by_rules(list(rows.values()),
            ["points_percentage", "head_to_head", "priority"], [match], (2, 1, 0, 1))] == [2, 1]


def test_miniapp_stage_navigation_uses_dynamic_names(database):
    import json
    from pathlib import Path
    import shutil
    import subprocess
    from services.tournament_webapp import tournament_payload

    node = shutil.which("node")
    if not node:
        pytest.skip("MiniApp render test requires Node.js")
    with Session(database, autoflush=False) as session:
        tour = setup_tour(session, 4, plan=[
            dict(name="Opening Field", teams=4, format="single"),
            dict(name="Gold Round", teams=3, format="single"),
        ])
        studio.publish(session, tour.id, 1)
        finish_stage(session, studio.active_stage(session, tour.id))
        studio.publish(session, tour.id, 2)
        payload = tournament_payload(session, tour)
    script = r"""
    const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict');
    const page = fs.readFileSync(process.argv[1], 'utf8');
    const payload = JSON.parse(fs.readFileSync(0, 'utf8'));
    const content = {innerHTML:''};
    const context = vm.createContext({document:{getElementById:() => content,addEventListener:() => {}},
      window:{addEventListener:() => {}}, sessionStorage:{getItem:() => null}, escapeHtml:String, payload});
    vm.runInContext(page.slice(page.indexOf('const TN_SUBS ='),
      page.indexOf('// Scorecard for a tournament fixture')), context);
    vm.runInContext("tnData=payload; tnSub='overview'; renderTournament()", context);
    assert.match(content.innerHTML,/Road to the Final/);
    vm.runInContext("tnSub='table'; tnTableStage=payload.competition_stages[1].id; renderTournament()", context);
    assert.match(content.innerHTML,/Gold Round/);
    assert.match(content.innerHTML,/Starting 0/);
    assert.doesNotMatch(content.innerHTML,/tnSetSub\('stage-/);
    vm.runInContext("tnSub='matches'; tnFixtureStage=payload.competition_stages[1].id; renderTournament()", context);
    assert.match(content.innerHTML,/All stages/);
    assert.match(content.innerHTML,/Gold Round/);
    """
    template = Path(__file__).resolve().parents[1] / "templates/webapp.html"
    run = subprocess.run([node, "-e", script, str(template)], input=json.dumps(payload),
                         text=True, capture_output=True, timeout=15)
    assert run.returncode == 0, run.stderr


def test_additive_migration_keeps_legacy_fixture(monkeypatch, database):
    import database as db
    from sqlalchemy import inspect, text

    monkeypatch.setattr(db, "engine", database)
    from models import Tournament, TournamentMatch
    with Session(database) as session:
        session.add(Tournament(id=9, name="Legacy", status="completed"))
        session.flush()
        session.add(TournamentMatch(id=99, tournament_id=9, status="completed", stage="league",
                                    match_no=7, round_no=3, inn1_runs=184))
        session.commit()
    with database.begin() as conn:
        old_schema = conn.execute(text("SELECT sql FROM sqlite_master WHERE name='tournament_matches'")).scalar()
        old_schema = "\n".join(line for line in old_schema.splitlines()
                               if "tournament_stage_id" not in line)
        conn.execute(text(old_schema.replace("CREATE TABLE tournament_matches", "CREATE TABLE old_matches")))
        conn.execute(text("INSERT INTO old_matches (id, tournament_id, status, stage, match_no, round_no, inn1_runs) "
                          "SELECT id, tournament_id, status, stage, match_no, round_no, inn1_runs FROM tournament_matches"))
        conn.execute(text("DROP TABLE tournament_matches"))
        conn.execute(text("ALTER TABLE old_matches RENAME TO tournament_matches"))
    db._migrate_add_columns()
    db._migrate_add_columns()
    with database.connect() as conn:
        row = conn.execute(text("SELECT status, match_no, round_no, inn1_runs, tournament_stage_id "
                                "FROM tournament_matches WHERE id=99")).one()
        assert tuple(row) == ("completed", 7, 3, 184, None)
    indices = {index["name"] for index in inspect(database).get_indexes("tournament_matches")}
    assert {"ix_tournament_matches_tournament_stage_id", "uq_tournament_studio_match_no"} <= indices


def test_stage_publication_outbox_is_deduplicated(database, monkeypatch):
    from models import Tournament, TournamentChannelPost
    from services import tournament_channels as channels

    monkeypatch.setattr(channels, "fallback_card", lambda caption: b"card")
    with Session(database, autoflush=False) as session:
        tour = setup_tour(session, 4, plan=[dict(name="Round", teams=4, format="single")])
        tid = tour.id
        channels.set_channels(tour, "@studio_test")
        assert studio.publish(session, tid, 1) == 6
        session.commit()
    with Session(database, autoflush=False) as session:
        assert studio.publish(session, tid, 1) == 0
        posts = session.query(TournamentChannelPost).filter_by(tournament_id=tid).all()
        assert {post.event_key.rsplit(":", 1)[-1] for post in posts} == {"format", "fixtures"}
        assert {post.chat_id for post in posts} == {"@studio_test"}
        studio.rollback(session, tid, 1)
        assert all(post.status == "cancelled" for post in posts)
        assert session.get(Tournament, tid).schedule_generated is False


@pytest.mark.parametrize("automatic", [False, True])
def test_later_stage_publication_with_channels(database, monkeypatch, automatic):
    from models import TournamentChannelPost
    from services import tournament_channels as channels

    monkeypatch.setattr(channels, "fallback_card", lambda caption: b"card")
    with Session(database, autoflush=False) as session:
        tour = setup_tour(session, 4, plan=[
            dict(name="Initial League", teams=4, format="single", qualification={"overall": 3}),
            dict(name="Next League", teams=3, format="single", automatic=automatic,
                 carry={"mode": "rank", "bonuses": [2, 1, 0]}),
        ])
        tid = tour.id
        assert studio.publish(session, tid, 1) == 6
        # Enable channels for the transition, which exercises the code path
        # skipped by earlier tests without configured publication channels.
        channels.set_channels(tour, "@studio_test")
        finish_stage(session, studio.active_stage(session, tid))
        first, following = studio.stages(session, tid)
        assert first.state == "completed"
        if not automatic:
            assert following.state == "ready"
            assert studio.publish(session, tid, 2) == 3
        assert following.state == "active"
        assert studio.match_query(session, following).count() == 3
        session.commit()

    with Session(database, autoflush=False) as session:
        first, following = studio.stages(session, tid)
        posts = session.query(TournamentChannelPost).filter_by(
            tournament_id=tid, kind="stage", chat_id="@studio_test").filter(
            TournamentChannelPost.event_key.like(f"studio:{following.id}:%")).all()
        by_kind = {post.event_key.rsplit(":", 1)[-1]: post.caption for post in posts}
        assert len(posts) == 3
        assert set(by_kind) == {"qualified", "eliminated", "fixtures"}
        assert "starting points" in by_kind["qualified"]
        assert "3 fixtures" in by_kind["fixtures"]
        assert studio.publish(session, tid, 2) == 0
        assert session.query(TournamentChannelPost).filter_by(
            tournament_id=tid, kind="stage").count() == 3


def test_create_studio_tournament_from_admin_team_selection(database, monkeypatch):
    from admin import app
    import admin
    from models import ChallengeLeague, ChallengeMode, ChallengeTeam, Tournament, TournamentMatch

    monkeypatch.setitem(app.config, "WTF_CSRF_ENABLED", False)
    monkeypatch.setattr(admin, "get_session", lambda: Session(database, autoflush=False))
    with Session(database) as session:
        mode = ChallengeMode(name="Studio Mode")
        session.add(mode)
        session.flush()
        league = ChallengeLeague(mode_id=mode.id, name="Studio League", short_code="STU")
        session.add(league)
        session.flush()
        field = [ChallengeTeam(league_id=league.id, name=f"Franchise {index}") for index in range(4)]
        session.add_all(field)
        session.flush()
        league_id, field_ids = league.id, [team.id for team in field]
        session.commit()
    with app.test_client() as client:
        with client.session_transaction() as auth:
            auth["admin"] = True
        response = client.post("/tournaments", data={
            "action": "create_tournament", "tour_format": "tournament_studio",
            "name": "New Studio Cup", "league_id": league_id, "team_ids": field_ids,
        })
        assert response.status_code == 302 and response.location.endswith("#stage-plan")
        assert "/studio" not in response.location
    with Session(database) as session:
        tour = session.query(Tournament).filter_by(name="New Studio Cup").one()
        stage, = studio.stages(session, tour.id)
        assert stage.state == "draft" and stage.config["teams"] == 4
        assert session.query(TournamentMatch).filter_by(tournament_id=tour.id).count() == 0


def test_studio_rich_blocks_show_locked_schedule(database):
    """Multi-stage tournaments get native rich tables, and the schedule keeps a
    locked round or a locked future stage rather than hiding it."""
    import json
    from services import cl_tournament_rich as rich, cl_tournament_view as V

    with Session(database, autoflush=False) as session:
        from models import Tournament, TournamentTeam
        tour = Tournament(name="Blocks cup", status="active", kind="letsplay", is_active=True)
        session.add(tour)
        session.flush()
        for i in range(4):
            session.add(TournamentTeam(tournament_id=tour.id, user_tg_id=i + 201, name=f"Team {i}"))
        session.flush()
        studio.save_plan(session, tour.id, [
            dict(name="Group Stage", teams=4, format="single",
                 release_mode="manual", deadline_hours=48),
            dict(name="Final", teams=2, format="single"),
        ])
        studio.publish(session, tour.id, 1)

        # Fixtures render as a native table (not <code>-padded text). Under manual
        # release round 1 is open (🔓) and the later rounds are locked (🔒) — the
        # whole road is shown, both glyphs present.
        blocks = rich.studio_blocks(session, tour, "fixtures")
        assert blocks is not None
        assert any(isinstance(b, dict) and b.get("type") == "table" for b in blocks)
        flat_fx = json.dumps(blocks, default=str, ensure_ascii=False)
        assert "🔓" in flat_fx and "🔒" in flat_fx

        # The points table renders as a native table too.
        tblocks = rich.studio_blocks(session, tour, "table")
        assert tblocks is not None
        assert any(isinstance(b, dict) and b.get("type") == "table" for b in tblocks)

        # The still-unpublished Final is a stage still to come (🔐): it is
        # selectable from the schedule and shows a lock message, not an empty list.
        final = studio.stages(session, tour.id)[1]
        assert V.studio_stage_locked(final)
        locked = rich.studio_blocks(session, tour, "fixtures", position=final.position)
        flat = json.dumps(locked, default=str, ensure_ascii=False).lower()
        assert "🔐" in flat and "still to come" in flat

        # Views without a block twin fall through to the plain HTML renderer.
        assert rich.studio_blocks(session, tour, "overview") is None

        # /clsd for a Studio tournament lists every match (not a summary) grouped
        # by stage, with the lock vocabulary.
        team = session.query(TournamentTeam).filter_by(tournament_id=tour.id).first()
        sched = rich.team_schedule_blocks(session, tour, team)
        assert sched is not None
        assert any(isinstance(b, dict) and b.get("type") == "table" for b in sched)
        flat_sched = json.dumps(sched, default=str, ensure_ascii=False)
        assert "🔓" in flat_sched and "🔒" in flat_sched


def test_extend_active_league_preserves_all_fixtures_and_results(database):
    from collections import Counter
    from models import TournamentMatch
    from services import tournament_league_extension as extension
    from services import league_schedule_service as scheduler

    with Session(database, autoflush=False) as session:
        tour = setup_tour(session, 4, plan=[
            dict(name="Initial League", teams=4, format="single", qualification={"overall": 2}),
            dict(name="Final", teams=2, format="elimination"),
        ])
        tour.pitch_mode = "round"
        tour.points_win = 3
        session.flush()
        assert studio.publish(session, tour.id, 1) == 6
        stage = studio.active_stage(session, tour.id)
        assert tour.pitch_mode == "round"
        assert stage.config["points"]["win"] == 3
        original = studio.match_query(session, stage).order_by(TournamentMatch.match_no).all()
        result(session, original[0])
        original[1].status = "live"
        session.flush()
        def snapshot(f):
            return (f.match_no, f.round_no, f.team1_id, f.team2_id, f.home_team_id,
                    f.status, f.inn1_runs, f.inn2_runs, f.winner_team_id, f.pitch_type, f.venue)
        saved = {f.id: snapshot(f) for f in original}
        table = studio.stage_table(session, stage)
        assert extension.extend(session, tour.id, 1, "partial",
                                expected_revision=stage.source_revision) == 3
        assert extension.extend(session, tour.id, 1, "double",
                                expected_revision=stage.source_revision) == 3
        assert extension.extend(session, tour.id, 1, "double",
                                expected_revision=stage.source_revision) == 0
        assert studio.stage_table(session, stage) == table
        assert all(snapshot(session.get(TournamentMatch, pk)) == old for pk, old in saved.items())
        rows = studio.match_query(session, stage).all()
        assert len(rows) == 12
        assert set(Counter(frozenset((f.team1_id, f.team2_id)) for f in rows).values()) == {2}
        assert set(Counter(t for f in rows for t in (f.team1_id, f.team2_id)).values()) == {6}
        assert all(len({f.pitch_type for f in rows if f.round_no == rnd}) == 1
                   for rnd in {f.round_no for f in rows})
        assert all(f.pitch_type in scheduler.FIXTURE_PITCHES for f in rows)
        assert studio.stages(session, tour.id)[1].state == "locked"
        session.commit()


def test_extension_preserves_home_legs_for_odd_team_count():
    from types import SimpleNamespace
    from collections import Counter
    from services import tournament_league_extension as extension
    from services.league_schedule_service import round_robin_rounds

    ids = list(range(1, 16))
    rows = [SimpleNamespace(team1_id=b, team2_id=a, home_team_id=a, round_no=rno)
            for rno, pairs in enumerate(round_robin_rounds(ids), 1) for a,b in pairs]
    extra = extension.extension_rounds(ids, rows, "partial")
    assert sum(map(len, extra)) == 53
    home = {frozenset((f.team1_id, f.team2_id)): f.home_team_id for f in rows}
    assert all(home[frozenset((a,b))] == b for pairs in extra for a,b in pairs)
    counts = Counter(t for pairs in extra for pair in pairs for t in pair)
    assert sorted(counts.values()) == [7]*14 + [8]
    rows.extend(SimpleNamespace(team1_id=a, team2_id=b, home_team_id=a, round_no=rno)
                for rno, pairs in enumerate(extra, 16) for a,b in pairs)
    assert sum(map(len, extension.extension_rounds(ids, rows, "double"))) == 52


def test_new_stage_inherits_preferred_pitch_policy(database):
    from services import league_schedule_service as scheduler

    with Session(database, autoflush=False) as session:
        tour = setup_tour(session, 4, plan=[dict(name="League", teams=4, format="single")])
        tour.pitch_mode = "tour_preferred"
        tour.preferred_pitch_pct = 100
        scheduler.set_tour_preferred_pitches(tour, ["Green", "Dry"])
        session.flush()
        studio.publish(session, tour.id, 1)
        stage = studio.active_stage(session, tour.id)
        assert tour.pitch_mode == "tour_preferred"
        assert {f.pitch_type for f in studio.match_query(session, stage).all()} <= {"Green", "Dry"}


def test_super8_round_pitch_regeneration_preserves_schedule(database):
    from random import Random
    from models import TournamentMatch
    from services.league_schedule_service import FIXTURE_PITCHES

    with Session(database, autoflush=False) as session:
        tour = setup_tour(session, 8, plan=[dict(name="Super 8", teams=8,
            format="single", pitch="Flat", pitch_mode="fixture")])
        assert studio.publish(session, tour.id, 1) == 28
        stage = studio.active_stage(session, tour.id)
        rows = studio.match_query(session, stage).order_by(TournamentMatch.match_no).all()
        def snapshot(f):
            return (f.match_no, f.round_no, f.team1_id, f.team2_id, f.home_team_id,
                    f.venue, f.status, f.winner_team_id, f.inn1_runs, f.inn2_runs)
        before = {f.id: snapshot(f) for f in rows}
        revision = stage.source_revision
        plan = studio.regenerate_round_pitches(session, tour.id, 1,
                                             expected_revision=revision, rng=Random(7))
        assert plan["fixtures"] == 28
        assert set(plan["pitches"].values()) == set(FIXTURE_PITCHES)
        assert len(plan["pitches"]) == 7
        assert tour.pitch_mode == stage.config["pitch_mode"] == "round"
        assert "pitch" not in stage.config
        assert {f.id: snapshot(f) for f in rows} == before
        assert all(f.pitch_type == plan["pitches"][f.round_no] for f in rows)
        with pytest.raises(ValueError, match="stage has changed"):
            studio.regenerate_round_pitches(session, tour.id, 1, expected_revision=revision)
        result(session, rows[0])
        frozen = {f.id: f.pitch_type for f in rows if f.round_no == 1}
        before = {f.id: snapshot(f) for f in rows}
        next_plan = studio.regenerate_round_pitches(session, tour.id, 1,
            expected_revision=stage.source_revision, rng=Random(17))
        assert next_plan["fixtures"] == 24
        assert set(next_plan["locked_rounds"]) == {1}
        assert all(f.pitch_type == frozen[f.id] for f in rows if f.id in frozen)
        assert {f.id: snapshot(f) for f in rows} == before
        session.commit()


def test_upcoming_stage_round_pitch_policy_does_not_change_active_stage(database):
    from random import Random

    with Session(database, autoflush=False) as session:
        tour = setup_tour(session, 4, plan=[
            dict(name="Initial League", teams=4, format="single", qualification={"overall": 3},
                 pitch="Flat"),
            dict(name="Super stage", teams=3, format="single", pitch="Green"),
        ])
        studio.publish(session, tour.id, 1)
        first, following = studio.stages(session, tour.id)
        assert studio.regenerate_round_pitches(session, tour.id, 2,
            expected_revision=following.source_revision, rng=Random(7)) is None
        assert following.config["pitch_mode"] == "round"
        assert "pitch" not in following.config
        assert tour.pitch_mode == "fixture"
        assert all(f.pitch_type == "Flat" for f in studio.match_query(session, first))
        finish_stage(session, first)
        assert studio.publish(session, tour.id, 2) == 3
        assert len({f.pitch_type for f in studio.match_query(session, following)}) == 3
        assert all(f.pitch_type == "Flat" for f in studio.match_query(session, first))


def test_stage_transition_labels_fit_postgresql_column(database):
    """SQLite does not enforce VARCHAR(n); exercise the real model limit."""
    from models import TournamentStageTransition

    with Session(database, autoflush=False) as session:
        tour = setup_tour(session, 4, plan=[
            dict(name="Initial League", teams=4, format="single", qualification={"overall": 3}),
            dict(name="Super stage", teams=3, format="single"),
        ])
        first, following = studio.stages(session, tour.id)
        studio.regenerate_round_pitches(session, tour.id, 2,
                                        expected_revision=following.source_revision)
        studio.publish(session, tour.id, 1)
        studio.regenerate_round_pitches(session, tour.id, 1,
                                        expected_revision=first.source_revision)
        session.flush()
        events = session.query(TournamentStageTransition).filter(
            TournamentStageTransition.stage_id.in_([first.id, following.id])).all()
        limit = TournamentStageTransition.__table__.c.action.type.length
        assert all(0 < len(e.action) <= limit for e in events)
        labels = {e.action for e in events}
        assert {"round pitch policy set", "round pitches redrawn"} <= labels
        redraw = next(e for e in events if e.action == "round pitches redrawn")
        assert len(redraw.details["pitches"]) == 3
        with pytest.raises(ValueError, match="Stage transition action"):
            studio._event(session, first, "x" * (limit + 1))
        session.commit()
