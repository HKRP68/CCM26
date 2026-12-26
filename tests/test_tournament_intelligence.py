"""Integration checks using isolated tournament fixtures and actual ORM services."""

from datetime import datetime, timedelta
import json
import hashlib
import hmac
import time
from urllib.parse import urlencode

import pytest
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker

from database import Base
from handlers.tournament_intelligence import parse_query
from models import (ChallengeLeague, ChallengeMode, Player, StatsSeason, StatsSeasonPlayer, Tournament, TournamentChannelPost,
                    TournamentGroup, TournamentIntelligenceSettings, TournamentMatch, TournamentPlayerStats,
                    TournamentTeam, User)
from services import tournament_coordination as coordination
from services import tournament_franchise as franchise
from services import tournament_history as history
from services import tournament_intelligence as intel
from services import tournament_pulse as pulse
from services import tournament_queries as queries
from services import tournament_scenarios as scenarios
from services import tournament_service as ts
from services import tournament_spectators as spectators

NOW = datetime(2026, 12, 6, 7, 0)
CHAT = -10012345


@pytest.fixture
def competition(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'intelligence.db'}")
    Base.metadata.create_all(engine)
    maker = sessionmaker(engine)
    with maker() as db:
        league = ChallengeLeague(name="Example League", mode=ChallengeMode(name="Mode"))
        tour = Tournament(name="Example season", kind="letsplay", status="active", is_active=True,
                          league=league, schedule_generated=True, knockout_type="top_n",
                          knockout_config_json='{"qualifiers": 2}', announce_chat_id=CHAT,
                          fixtures_all_at_once=True, fixture_release_mode="all", activated_at=NOW)
        db.add(tour)
        db.flush()
        users = [User(telegram_id=101 + n, username=f"user{n}") for n in range(3)]
        teams = [TournamentTeam(tournament_id=tour.id, name=name, user_tg_id=user.telegram_id)
                 for name, user in zip(("Alpha", "Beta", "Gamma"), users)]
        db.add_all(users + teams)
        db.flush()
        yield db, tour, teams, users, maker
    engine.dispose()


def _match(db, tour, a, b=None, **data):
    fields = dict(stage="league", status="scheduled", match_no=1, round_no=1)
    fields.update(data)
    row = TournamentMatch(tournament_id=tour.id, team1_id=a.id, team2_id=b.id if b else None, **fields)
    db.add(row)
    db.flush()
    return row


def test_additive_schema_feature_defaults_and_scope(competition):
    db, tour, teams, _, _ = competition
    assert "tournament_fan_votes" in inspect(db.connection()).get_table_names()
    assert intel.settings(db, tour) == {}
    with pytest.raises(ValueError, match="not enabled"):
        queries.get(db, tour, {}, 101, "hub")
    db.add(TournamentIntelligenceSettings(tournament_id=tour.id, tournament_created_at=tour.created_at, options_json='{"hub":true}'))
    db.flush()
    assert intel.resolve_telegram(db, 101, CHAT, True)[0] is tour
    assert intel.resolve_telegram(db, 101, CHAT - 1, True)[0] is None
    assert intel.resolve_telegram(db, 999, 999, False, tour.id)[0] is None
    assert intel.resolve_telegram(db, 101, 101, False, tour.id)[0] is tour
    assert franchise.owned_team(db, tour, teams[1].id, 101) is None
    assert not intel.enabled(intel.settings(db, tour), "history")


def test_hub_out_of_order_with_live_and_tbd_and_pause(competition):
    db, tour, (a, b, c), _, _ = competition
    live = _match(db, tour, a, b, status="live", match_no=4)
    _match(db, tour, b, c, status="completed", match_no=3, completed_at=NOW)
    latest = _match(db, tour, a, c, status="completed", match_no=2, completed_at=NOW + timedelta(minutes=2))
    tbd = _match(db, tour, a, stage="final", match_no=5)
    pending = _match(db, tour, a, b, match_no=6)
    data = intel.hub(db, tour, a.user_tg_id)
    assert data["progress"] == {"stage": "League stage", "completed": 2, "live": 1, "remaining": 2,
                                "confirmed": 4, "unresolved": 1,
                                "schedule_open_ended": False, "playoffs_unseeded": True}
    assert data["results"]["fixtures"][0]["id"] == latest.id
    assert data["live"]["fixtures"][0]["id"] == live.id
    statuses = {row["id"]: row["status"] for row in data["mine"]["fixtures"]}
    assert statuses[tbd.id] == "awaiting opponents" and statuses[pending.id] == "open"
    tour.status = "paused"
    assert intel.fixture_status(tour, pending, None) == "unavailable"


def test_qualification_respects_no_results_negative_points_and_bracket(competition):
    db, tour, (a, b, c), _, _ = competition
    tour.points_win, tour.points_loss, tour.points_tie, tour.points_no_result = 2, -1, 0, 4
    a.points, b.points, c.points = 3, 0, 3
    fx = _match(db, tour, b, c)
    before = scenarios.calculate(db, tour, a)
    assert before["status"] == "in_contention"
    assert before["worst_rank"] == 3
    assert scenarios.calculate(db, tour, a, fixture_id=fx.id, outcome="home")["status"] == "qualified"
    assert scenarios.calculate(db, tour, a, fixture_id=fx.id, outcome="no_result")["status"] == "eliminated"
    _match(db, tour, b, c, stage="final")
    tour.knockout_generated = True
    assert scenarios.calculate(db, tour, a)["method"] == "seeded_bracket"
    assert scenarios.calculate(db, tour, c)["status"] == "qualified"


def test_group_playoffs_use_the_seed_groups(competition):
    db, tour, (a, b, c), _, _ = competition
    tour.league_format, tour.group_points_mode, tour.knockout_type = "groups", "combined", "groups_top2_sf"
    first = TournamentGroup(tournament_id=tour.id, name="First")
    second = TournamentGroup(tournament_id=tour.id, name="Second")
    db.add_all([first, second])
    db.flush()
    a.group_id = b.group_id = first.id
    c.group_id = second.id
    own = _match(db, tour, a, b, group_id=first.id, stage="group")
    other = TournamentTeam(tournament_id=tour.id, name="Delta", group_id=second.id)
    db.add(other)
    db.flush()
    _match(db, tour, c, other, group_id=second.id, stage="group")
    payload = scenarios.calculate(db, tour, a)
    assert payload["status"] == "qualified"
    assert [row["id"] for row in payload["fixtures"]] == [own.id]


def test_nrr_margin_uses_authoritative_table_and_flags_drift(competition):
    db, tour, (a, b, c), _, _ = competition
    tour.knockout_config_json = '{"qualifiers": 2}'
    for first, second, winner in [(a, c, c), (b, c, c)]:
        _match(db, tour, first, second, status="completed", winner_team_id=winner.id,
               inn1_runs=119, inn2_runs=120, inn1_balls=120, inn2_balls=110)
    fx = _match(db, tour, a, b)
    ts.recompute_standings(db, tour.id)
    data = scenarios.defending_margin(db, tour, a, fx.id, 140, 120)
    assert data["available"] and data["margin"] == 1 and data["rank"] == 2
    b.points += 20
    assert "differs" in scenarios.defending_margin(db, tour, a, fx.id, 140, 120)["reason"]


def test_expiring_availability_stale_buttons_and_duplicate_challenges(competition):
    db, tour, (a, b, c), _, _ = competition
    fx = _match(db, tour, a, b)
    _match(db, tour, b, a, match_no=2)
    _match(db, tour, a, c)
    for actor in (101, 102):
        coordination.set_ready(db, tour, actor, CHAT, {"availability_minutes": 5}, True, NOW)
    assert [(entry[0].id, entry[3]) for entry in coordination.eligible(db, tour, 101, CHAT, NOW)] == [(fx.id, 102)]
    assert not coordination.eligible(db, tour, 101, CHAT - 1, NOW)
    token, _ = coordination.invite(db, tour, 101, CHAT, fx.id, 102, NOW)
    with pytest.raises(ValueError, match="covers"):
        coordination.invite(db, tour, 102, CHAT, fx.id, 101, NOW)
    with pytest.raises(ValueError, match="another player"):
        coordination.respond(db, tour, 103, CHAT, fx.id, token, True, NOW)
    with pytest.raises(ValueError, match="no longer available"):
        coordination.respond(db, tour, 102, CHAT, fx.id, token, True, NOW + timedelta(minutes=5))
    assert coordination.respond(db, tour, 102, CHAT, fx.id, token, True, NOW)[0].id == fx.id
    assert fx.status == "scheduled"


def test_player_history_resolves_card_family_and_separates_formats(competition):
    db, tour, (a, _, _), (user, *_), _ = competition
    tour.kind = "challenge"
    card_fields = dict(rating=82, category="Batsman", country="India", bat_hand="Right",
                       bowl_hand="Right", bowl_style="Pace")
    base = Player(name="Virat Kohli", **card_fields)
    other = Player(name="Vikram Kohli", **card_fields)
    db.add_all([base, other])
    db.flush()
    variant = Player(name="Virat Kohli", version="Gold", parent_player_id=base.id, **card_fields)
    db.add(variant)
    different = Tournament(name="Short season", league_id=tour.league_id, status="completed", overs=10)
    db.add(different)
    db.flush()
    saved = StatsSeason(name="Archived season", kind="challenge", league_id=tour.league_id, source_tournament_id=77)
    dupe = StatsSeason(name="Earlier copy", kind="challenge", league_id=tour.league_id, source_tournament_id=77,
                       archived_at=NOW - timedelta(days=1))
    db.add_all([saved, dupe])
    db.flush()
    for season, card, runs in [(tour, base, 30), (tour, variant, 24), (tour, other, 50), (different, base, 90)]:
        db.add(TournamentPlayerStats(tournament_id=season.id, user_id=user.id, name=card.name,
                                     team_name=a.name, player_id=card.id, bat_runs=runs, bat_outs=1, matches=1))
    for row in (saved, dupe):
        db.add(StatsSeasonPlayer(season_id=row.id, player_id=base.id, name=base.name, bat_runs=100, matches=1))
    db.flush()
    assert len(history.player(db, tour, "Kohli")["candidates"]) == 2
    result = history.player(db, tour, "V Kohli | Gold")
    assert result["total"]["batting"]["runs"] == 24
    family = history.player(db, tour, "Virat Kohli")
    assert family["card_ids"] == [base.id, variant.id]
    assert family["total"]["batting"]["average"] == 27
    assert sum(not s["included_in_total"] for s in family["seasons"]) == 2
    assert not history.player(db, tour, "Virat Kohli", season="S99")["available"]


def test_delivery_analytics_exclude_unverified_duplicates_and_void_results(competition):
    db, tour, (a, b, c), _, _ = competition
    detail = {"version": 1, "overs": 20, "ball_format": "T20",
              "innings_starts": {"1": {"complete": True}}, "deliveries": [
                  {"innings": 1, "wicket_number": 1, "phase": "powerplay", "team": a.name,
                   "opponent": b.name, "batter": "One", "bowler": "Two", "batter_id": 1, "bowler_id": 2,
                   "pair": [{"name": "One"}, {"name": "Three"}], "legal": True, "team_runs": 4, "faced": 1,
                   "bat_runs": 4, "conceded": 4, "wicket": False, "bowler_wicket": False}]}
    lines = [{"player_id": 1, "name": "One", "team_name": a.name, "batted": True,
              "bat_runs": 4, "bat_balls": 1, "record_detail": detail}]
    card = json.dumps(lines)
    _match(db, tour, a, b, status="completed", scorecard_json=card)
    for _ in range(2):
        _match(db, tour, a, b, status="completed", match_id=777, scorecard_json=card)
    _match(db, tour, a, c, status="completed", result_type="no_result", scorecard_json=card)
    out = history.analytics(db, tour, {"min_phase_balls": 1})
    assert out["scorecards"] == out["delivery_scorecards"] == 1
    assert out["partnerships"][0]["runs"] == 4
    assert next(row for row in out["phases"] if row["side"] == "bat")["balls"] == 1


def test_fan_votes_are_idempotent_and_show_only_on_completed_fixture(competition):
    db, tour, (a, b, _), _, _ = competition
    fx = _match(db, tour, a, b)
    with pytest.raises(ValueError, match="No completed"):
        spectators.vote(db, tour, 999, fx.id, b.id)
    fx.status = "completed"
    for team in (a, a, b):
        spectators.vote(db, tour, 999, fx.id, team.id)
    assert spectators.ballot(db, tour, fx.id)[1] == [(a.id, a.name, 0), (b.id, b.name, 1)]
    assert fx.winner_team_id is None and (a.points, b.points) == (0, 0)
    fx.status = "scheduled"
    with pytest.raises(ValueError):
        spectators.ballot(db, tour, fx.id)


def test_pulse_consumes_committed_results_and_respects_cooldown(competition, monkeypatch):
    db, tour, (a, b, c), _, maker = competition
    tour.channels_json = '["@test_channel"]'
    config = TournamentIntelligenceSettings(tournament_id=tour.id, tournament_created_at=tour.created_at, options_json=json.dumps(
        {"pulse": True, "pulse_started_at": NOW.isoformat(), "pulse_every": 1, "pulse_percentages": False}))
    db.add(config)
    _match(db, tour, a, b, status="completed", completed_at=NOW, result_text="Alpha won")
    _match(db, tour, a, c, status="live")
    db.commit()
    monkeypatch.setattr("database.get_session", maker)
    for _ in range(3):
        pulse.scan(NOW)
    db.expire_all()
    posts = db.query(TournamentChannelPost).all()
    assert len(posts) == 1 and "1 of 2 confirmed" in posts[0].caption
    assert "Alpha won" in posts[0].caption
    assert "live" not in posts[0].caption
    assert pulse.activity(db, tour)["progress"]["live"] == 1


def test_flask_auth_notes_admin_settings_and_safe_missing_views(competition, monkeypatch):
    import admin
    db, tour, (a, b, _), _, maker = competition
    db.commit()
    tid, aid, bid = tour.id, a.id, b.id
    query_url = "/api/webapp/tournament/intelligence"
    token = "local-intelligence-test-token"
    monkeypatch.setenv("BOT_TOKEN", token)
    monkeypatch.setattr(admin, "_miniapp_access_config", lambda: {})
    monkeypatch.setattr(admin, "get_session", maker)
    monkeypatch.setattr("handlers.tournament_intelligence._throttled", lambda *_: False)
    client = admin.app.test_client()
    fields = {"auth_date": str(int(time.time())), "user": json.dumps({"id": 101})}
    check = "\n".join(f"{key}={value}" for key, value in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    headers = {"Authorization": "tma " + urlencode(fields)}
    assert client.post(query_url, json={}).status_code == 401
    assert client.post(query_url, headers=headers, json={"tournament_id": tid, "view": "hub"}).status_code == 400
    cfg = TournamentIntelligenceSettings(tournament_id=tid, tournament_created_at=tour.created_at, options_json='{"franchise":true,"hub":true}')
    db.add(cfg)
    db.commit()
    assert client.post(query_url, headers=headers, json={
        "tournament_id": tid, "view": "franchise", "team_id": bid}).status_code == 404
    assert client.post(query_url, headers=headers, json={
        "tournament_id": tid, "view": "note", "team_id": aid, "note": "<private>"}).status_code == 200
    report = client.post(query_url, headers=headers, json={"tournament_id": tid, "view": "franchise", "team_id": aid})
    assert report.status_code == 200 and report.json["data"]["note"] == "<private>"
    assert report.headers["Cache-Control"] == "no-store"
    assert client.get(f"/tournaments/{tid}/intelligence").status_code == 302
    with client.session_transaction() as browser:
        browser["admin"] = True
    page = client.get(f"/tournaments/{tid}/intelligence")
    assert page.status_code == 200 and b"Tournament Intelligence" in page.data
    # The Fair Play Award: points are checked, other settings stay, and it is only approved on purpose.
    assert b"Fair Play Award" in page.data and b"Provisional" in page.data
    import re
    csrf = re.search(rb'name="csrf_token" value="([^"]*)"', page.data)[1].decode()
    form = dict(csrf_token=csrf, section="fair_play", start="100", completed="2", missed="-15", excused="0", exchange="0", days="3")
    saved = lambda: json.loads(db.query(TournamentIntelligenceSettings).populate_existing().get(tid).options_json)
    assert client.post(f"/tournaments/{tid}/intelligence", data={**form, "missed": "lots"}).status_code == 302
    assert "fair_play" not in saved()
    assert client.post(f"/tournaments/{tid}/intelligence", data=form).status_code == 302
    assert saved()["franchise"] is True and saved()["fair_play"] == dict(start=100, completed=2, missed=-15, excused=0, exchange=0, days=3, approved=False)
    client.post(f"/tournaments/{tid}/intelligence", data={**form, "approved": "on"})
    assert saved()["fair_play"]["approved"] is True
    assert client.get(query_url).status_code == 405


def test_smart_query_is_explicit_and_never_actionable():
    assert parse_query("Can Alpha finish in the top two?") == ("qualification", "Alpha", {"top": 2})
    assert parse_query("Show Kohli S5 stats") == ("player", "Kohli", {"season": "s5"})
    assert parse_query("Set a 2-hour deadline") is None
    assert parse_query("Accept the challenge") is None


def test_accepted_letsplay_challenge_reuses_existing_setup(competition, monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from handlers import letsplay, tournament_intelligence as handler

    db, tour, (requester, recipient, _), _, maker = competition
    match = _match(db, tour, requester, recipient)
    db.add(TournamentIntelligenceSettings(tournament_id=tour.id, tournament_created_at=tour.created_at, options_json='{"availability":true}'))
    now = datetime.utcnow()
    for actor in (101, 102):
        coordination.set_ready(db, tour, actor, CHAT, {}, True, now)
    token, _ = coordination.invite(db, tour, 101, CHAT, match.id, 102, now)
    tid, fid = tour.id, match.id
    db.commit()

    monkeypatch.setattr(handler, "get_session", maker)
    monkeypatch.setattr(letsplay, "letsplay_handler", AsyncMock())
    launch = handler._respond(tid, 102, CHAT, fid, token, True)
    update = SimpleNamespace(effective_user=SimpleNamespace(id=102), effective_chat=SimpleNamespace(id=CHAT))
    asyncio.run(handler._start_setup(update, object(), launch))
    assert letsplay.letsplay_handler.await_args.kwargs["tour_ctx"]["tournament_id"] == tid
    assert letsplay.letsplay_handler.await_args.kwargs["tour_ctx"]["host_team_id"] == recipient.id
    db.refresh(match)
    assert match.status == "scheduled"
    with pytest.raises(ValueError, match="stale"):
        handler._respond(tid, 102, CHAT, fid, token, True)


def test_same_command_alias_keeps_existing_league_route(competition):
    from handlers import tournament_intelligence as handler

    db, tour, _, _, _ = competition
    tour.league.tournament_view_commands_json = '{"table":"ttable"}'
    db.flush()
    assert handler._command_conflict(db, "ttable")
    assert not handler._command_conflict(db, "thub")


def test_additive_tables_can_be_installed_over_a_preupgrade_database(tmp_path):
    import database

    engine = create_engine(f"sqlite:///{tmp_path / 'old.sqlite'}")
    intelligence_tables = {"tournament_intelligence_settings", "tournament_availability", "tournament_challenges",
                           "tournament_strategy_notes", "tournament_fan_votes"}
    old_schema = [table for table in Base.metadata.tables.values() if table.name not in intelligence_tables]
    Base.metadata.create_all(engine, tables=old_schema)
    with sessionmaker(engine)() as db:
        db.add(Tournament(name="Ongoing", status="active", is_active=True))
        db.commit()
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setattr(database, "engine", engine)
        database._create_missing_tables()
        database._create_missing_tables()
    assert intelligence_tables.issubset(inspect(engine).get_table_names())
    with sessionmaker(engine)() as db:
        assert db.query(Tournament).one().name == "Ongoing"
        assert not db.query(TournamentIntelligenceSettings).count()
    engine.dispose()


def test_recycled_sqlite_ids_cannot_inherit_private_state(competition):
    from models import TournamentFanVote, TournamentStrategyNote

    db, tour, (a, b, _), _, _ = competition
    row = _match(db, tour, a, b, status="completed")
    previous = tour.created_at - timedelta(days=1)
    db.add_all([
        TournamentIntelligenceSettings(tournament_id=tour.id, tournament_created_at=previous,
                                       options_json='{"franchise":true}'),
        TournamentStrategyNote(team_id=a.id, team_created_at=previous, text="Older franchise note", updated_at=NOW),
        TournamentFanVote(fixture_id=row.id, fixture_created_at=previous, team_id=b.id, telegram_id=101),
    ])
    db.flush()
    assert intel.settings(db, tour) == {}
    assert franchise.report(db, tour, a)["note"] == ""
    assert spectators.ballot(db, tour, row.id)[1] == [(a.id, a.name, 0), (b.id, b.name, 0)]
    franchise.save_note(db, a, "Current franchise note")
    assert franchise.report(db, tour, a)["note"] == "Current franchise note"


def test_locked_fixture_stays_hidden_until_existing_release_opens(competition):
    db, tour, (a, b, c), _, _ = competition
    tour.fixture_release_mode = "manual"
    tour.fixtures_all_at_once = False
    tour.fixture_open_through = 1
    early = _match(db, tour, a, b, round_no=1)
    late = _match(db, tour, a, c, match_no=2, round_no=2)
    result = intel.fixture_list(db, tour, "mine", a.user_tg_id)
    assert [row["id"] for row in result["fixtures"]] == [early.id]
    assert result["locked"] == 1
    assert intel.fixture_status(tour, late, 1) == "pending release"
    tour.fixture_open_through = 2
    assert intel.fixture_list(db, tour, "mine", a.user_tg_id)["total"] == 2


def test_studio_hub_reads_stage_standings_and_scopes_coordination(competition):
    from models import TournamentStage, TournamentStageMembership

    db, tour, (a, b, c), _, _ = competition
    old = TournamentStage(tournament_id=tour.id, position=1, name="Opening Field", state="completed",
                          config={"format": "single"})
    active = TournamentStage(tournament_id=tour.id, position=2, name="Gold Round", state="active",
                             config={"format": "single", "points": {"win": 5}})
    next_stage = TournamentStage(tournament_id=tour.id, position=3, name="Finals", state="draft",
                                 config={"format": "elimination"})
    db.add_all([old, active, next_stage])
    db.flush()
    db.add_all([TournamentStageMembership(stage_id=active.id, team_id=team.id, seed=i, starting_points=carry)
                for i, (team, carry) in enumerate([(a, 0), (b, 3.5), (c, 1)], 1)])
    stale = _match(db, tour, a, b, tournament_stage_id=old.id)
    playable = _match(db, tour, a, b, tournament_stage_id=active.id, match_no=2)
    _match(db, tour, b, c, tournament_stage_id=active.id, match_no=3, status="completed", winner_team_id=b.id)
    coordination.set_ready(db, tour, 102, CHAT, {}, True, NOW)
    eligible = coordination.eligible(db, tour, 101, CHAT, NOW)
    assert [row[0].id for row in eligible] == [playable.id]
    data = intel.hub(db, tour, 101)
    assert data["progress"]["stage"] == "Gold Round"
    assert data["progress"]["playoffs_unseeded"]
    assert data["tables"][0]["teams"][0]["points"] == 8.5
    status = {row["id"]: row["status"] for row in data["mine"]["fixtures"]}
    assert status[stale.id] == "unavailable"
    assert scenarios.calculate(db, tour, a)["status"] == "uncertain"


def test_challenge_history_uses_the_odi_engine_format_for_fifty_overs(competition):
    _, tour, _, _, _ = competition
    tour.kind, tour.overs = "challenge", 50
    assert history._format(tour) == ("ODI", 50)


def test_odi_analytics_projects_phases_from_verified_legal_delivery_positions(competition):
    db, tour, (a, b, _), _, _ = competition
    tour.kind, tour.overs = "challenge", 50
    event = {"innings": 1, "wicket_number": 1, "phase": "powerplay", "team": a.name,
             "opponent": b.name, "batter": "One", "bowler": "Two", "batter_id": 1, "bowler_id": 2,
             "pair": [{"name": "One"}, {"name": "Three"}], "legal": True, "team_runs": 1, "faced": 1,
             "bat_runs": 1, "conceded": 1, "wicket": False, "bowler_wicket": False}
    detail = {"version": 1, "overs": 50, "ball_format": "ODI", "innings_starts": {"1": {"complete": True}},
              "deliveries": [dict(event, seq=index) for index in range(1, 62)]}
    lines = [{"player_id": 1, "name": "One", "team_name": a.name, "batted": True,
              "bat_runs": 61, "bat_balls": 61, "record_detail": detail}]
    _match(db, tour, a, b, status="completed", scorecard_json=json.dumps(lines))
    result = history.analytics(db, tour, {"min_phase_balls": 1})
    assert {row["phase"]: row["balls"] for row in result["phases"] if row["side"] == "bat"} == {
        "powerplay": 60, "middle": 1,
    }
