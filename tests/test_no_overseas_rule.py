"""Regression coverage for disabled overseas enforcement from settings to play."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from services import bot_captain, bot_xi_builder, impact_player, xi_rules
from services.match_state_store import A_PICK_CIPL_BOWLER
from test_impact_xi_rules import _p, _state, _use, _xi


def _cards(overseas_count):
    return [SimpleNamespace(
        id=player["roster_id"], name=player["name"],
        is_overseas=index < overseas_count, details_json=json.dumps(player))
        for index, player in enumerate(_xi())]


@pytest.mark.parametrize("overseas_count", [0, 6, 11])
def test_disabled_manual_and_auto_xi_ignore_stored_limits(overseas_count):
    squad = _cards(overseas_count)
    assert xi_rules.validate_challenge_xi(
        squad, 2, 4, overseas_rule_mode="none") == (True, "")
    xi = bot_xi_builder.build_challenge_bot_xi(squad, 2, 4, overseas_rule_mode="none")
    assert len(xi) == 11
    assert sum(player.is_overseas for player in xi) == overseas_count


@pytest.mark.parametrize(("overseas_count", "reserve_overseas"), [
    (0, True), (11, True), (11, False), (6, True), (6, False),
])
def test_disabled_impact_allows_any_nationality_and_keeps_eleven_active(
        overseas_count, reserve_overseas):
    reserve = _p(50, "Reserve", "Batsman", 93, overseas=reserve_overseas)
    state = _state([reserve], overseas_rule_mode="none")
    for index, player in enumerate(state["bowl_xi"]):
        player["is_overseas"] = index < overseas_count

    opts = impact_player.cipl_options(state, 2, A_PICK_CIPL_BOWLER)
    assert opts["incoming_options"] == [reserve]
    assert impact_player.overseas_status(state, "bowl") is None
    assert impact_player.overseas_status_line(state, "bowl") == "Overseas Rule: Disabled"

    ok, message, _ = _use(state, 50, 2)
    assert ok, message
    assert len(impact_player.active_players(state["bowl_xi"])) == 11
    assert len({p["roster_id"] for p in state["bowl_xi"]}) == 12
    if overseas_count == 11 and reserve_overseas:
        assert all(player["is_overseas"] for player in state["bowl_xi"])
    assert not _use(state, 50, 3)[0]  # A second Impact Player is still forbidden.


@pytest.mark.parametrize(("outgoing", "failure"), [
    (1, "Wicket Keeper"), (8, "Bowling"), (4, "rated ≤83"),
])
def test_disabled_impact_preserves_other_xi_rules(outgoing, failure):
    state = _state([_p(50, "Reserve", rating=96, overseas=True)], overseas_rule_mode="none")
    ok, error, _ = _use(state, 50, outgoing)
    assert not ok
    assert failure in error


def test_disabled_xi_still_requires_exactly_eleven():
    assert not xi_rules.validate_challenge_xi(_cards(11)[:-1], overseas_rule_mode="none")[0]


@pytest.mark.parametrize(("mode", "allowed"), [("none", True), ("custom", False)])
def test_human_miniapp_and_ai_impact_use_the_same_rule(mode, allowed):
    from services.crickidex_arena import _approach_impact_payload

    reserve = _p(50, "Overseas bowler", "Bowler", 97, overseas=True, bowl=99)
    state = _state([reserve], overseas_rule_mode=mode, max_overseas=11)
    state.update(innings=2, current_over=1)
    for player in state["bowl_xi"]:
        player["is_overseas"] = True

    picker = _approach_impact_payload(state, 2, A_PICK_CIPL_BOWLER)
    assert picker["canUse"] is allowed
    choice = bot_captain.pick_impact_swap(state, 2, A_PICK_CIPL_BOWLER)
    assert bool(choice) is allowed
    if allowed:
        assert picker["overseas"] == {"mode": "none", "text": "Overseas Rule: Disabled"}
        assert picker["incomingOptions"][0]["id"] == choice[0] == 50
        assert _use(state, *choice[:2])[0]
    else:
        assert "fewer than 11 overseas" in _use(state, 50, 2)[1]


@pytest.fixture
def store(monkeypatch, tmp_path):
    import database
    import models  # noqa: F401

    engine = create_engine(f"sqlite:///{tmp_path / 'overseas.db'}")
    database.Base.metadata.create_all(engine)
    maker = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(database, "engine", engine)
    monkeypatch.setattr(database, "_is_postgres", False)
    yield maker
    engine.dispose()


@pytest.fixture
def competition(store):
    from models import (ChallengeLeague, ChallengeMode, ChallengePlayer, ChallengeTeam,
                        Player, Tournament, TournamentTeam, User)

    with store.begin() as db:
        mode = ChallengeMode(name="Test cricket")
        db.add(mode)
        db.flush()
        restricted = ChallengeLeague(mode_id=mode.id, name="Restricted League",
                                     home_country="India", min_overseas=2, max_overseas=4)
        unrestricted = ChallengeLeague(mode_id=mode.id, name="Open League",
                                       overseas_rule_mode="none", min_overseas=2, max_overseas=4)
        host = User(telegram_id=10301, first_name="Host")
        guest = User(telegram_id=10302, first_name="Guest")
        source = Player(name="Overseas card", country="Australia", rating=95, category="Bowler",
                        bat_hand="Right", bowl_hand="Right", bowl_style="Fast")
        db.add_all([restricted, unrestricted, host, guest, source])
        db.flush()
        host_team = ChallengeTeam(league_id=restricted.id, name="Comets")
        guest_team = ChallengeTeam(league_id=restricted.id, name="Stars")
        open_team = ChallengeTeam(league_id=unrestricted.id, name="Meteors")
        db.add_all([host_team, guest_team, open_team])
        db.flush()
        selected = {}
        for team, count in [(host_team, 11), (guest_team, 4), (open_team, 11)]:
            players = [ChallengePlayer(team_id=team.id, name=p.name, details_json=p.details_json,
                                       is_overseas=p.is_overseas)
                       for p in _cards(count)]
            db.add_all(players)
            db.add(ChallengePlayer(team_id=team.id, name="Reserve", source_player_id=source.id,
                                   is_overseas=True, details_json='{"category":"Batsman","rating":95}'))
            db.flush()
            selected[team.name] = [p.id for p in players]

        disabled = Tournament(name="Disabled Cup", league_id=restricted.id,
                              overseas_rule_mode="none", min_overseas=1, max_overseas=3)
        inherited = Tournament(name="Inherited Cup", league_id=restricted.id)
        custom = Tournament(name="Custom Cup", league_id=unrestricted.id,
                            overseas_rule_mode="custom", min_overseas=1, max_overseas=4)
        db.add_all([disabled, inherited, custom])
        db.flush()
        db.add_all([TournamentTeam(tournament_id=disabled.id, challenge_team_id=team.id,
                                   name=team.name) for team in (host_team, guest_team)])
    return SimpleNamespace(
        host=host, guest=guest, host_team=host_team, guest_team=guest_team,
        open_team=open_team, restricted=restricted, unrestricted=unrestricted,
        disabled=disabled, inherited=inherited, custom=custom,
        selected=selected, source=source,
    )


def test_tournament_priority_and_isolation(store, competition):
    from services import tournament_service, tournament_webapp

    c = competition
    resolve = tournament_service.tournament_overseas_rule
    with store() as db:
        assert resolve(db, c.disabled).disabled
        assert resolve(db, c.inherited).limits == (2, 4)
        assert not resolve(db, c.inherited).disabled
        assert resolve(db, c.custom).limits == (1, 4)
        assert not resolve(db, c.custom).disabled
        assert xi_rules.resolve_overseas_rule(c.unrestricted).disabled
        tournament = tournament_webapp.tournament_payload(db, c.disabled)["tournament"]
        assert tournament["overseas_rule"] == "Disabled"


def test_tournament_franchise_suggests_all_overseas_when_allowed(store, competition):
    from models import ChallengePlayer
    from services.tournament_franchise import _suggest

    c = competition
    with store() as db:
        players = db.query(ChallengePlayer).filter_by(team_id=c.host_team.id).all()
        suggestion = _suggest(db, c.disabled, players)
        assert len(suggestion) == 11
        assert all(player.is_overseas for player in players)
        assert _suggest(db, c.inherited, players) is None


@pytest.mark.parametrize("scenario", ["tournament", "restricted", "cross_league"])
def test_match_launch_rechecks_rules_and_snapshots_them(
        store, competition, monkeypatch, scenario):
    from handlers import cipl_play

    c = competition
    host_team = c.open_team if scenario == "cross_league" else c.host_team
    draft = {
        "chat_id": -1405, "league_id": c.restricted.id,
        "host_user_id": c.host.id, "target_user_id": c.guest.id,
        "host_team": host_team.name, "target_team": c.guest_team.name,
        "host": {"tg_id": c.host.telegram_id}, "target": {"tg_id": c.guest.telegram_id},
        "xi_selections": {
            "host": {"player_ids": c.selected[host_team.name], "confirmed": True},
            "target": {"player_ids": c.selected[c.guest_team.name], "confirmed": True},
        },
        # Simulate settings changing after both lineups were confirmed.
        "overseas_rule_mode": "none" if scenario == "restricted" else "custom",
        "overseas_max": 4,
        "conditions": {"day_night": "Night"},
    }
    if scenario == "cross_league":
        draft.update(multi=True, host_league_id=c.unrestricted.id,
                     target_league_id=c.restricted.id)
    elif scenario == "tournament":
        draft.update(is_tournament=True, tournament_id=c.disabled.id)
    save = AsyncMock()
    monkeypatch.setattr(cipl_play, "get_session", store)
    monkeypatch.setattr(cipl_play, "_ss", save)
    monkeypatch.setattr(cipl_play, "_cleanup_setup_and_announce", AsyncMock())
    monkeypatch.setattr(cipl_play, "_prompt_bowler", AsyncMock())
    context = SimpleNamespace(bot_data={}, bot=SimpleNamespace(send_message=AsyncMock()))
    callback = SimpleNamespace(answer=AsyncMock(), edit_message_text=AsyncMock(), message=None)

    asyncio.run(cipl_play._launch_after_toss(context, callback, draft, 9, "bowl", "host"))

    if scenario == "restricted":
        save.assert_not_awaited()
        assert "Max 4 overseas" in callback.answer.await_args.args[0]
        return

    save.assert_awaited_once()
    state = save.await_args.args[2]
    assert state["bowl_user_tg"] == c.host.telegram_id
    assert impact_player.overseas_rule_disabled(state, "bowl")
    assert sum(p["is_overseas"] for p in state["bowl_xi"]) == 11
    incoming = state["bowl_bench"][0]
    ok, error, _ = impact_player.cipl_use(
        state, c.host.id, incoming["roster_id"], c.selected[host_team.name][1],
        A_PICK_CIPL_BOWLER)
    assert ok, error
    if scenario == "cross_league":
        assert impact_player.overseas_status(state, "bat") == (4, 4)
        assert impact_player.overseas_rule_disabled(state, "bat") is False
        cipl_play.cipl_match.end_first_innings(state)
        assert impact_player.overseas_rule_disabled(state, "bat")
        assert impact_player.overseas_status(state, "bowl") == (4, 4)


def test_admin_settings_restore_limits_and_keep_tournament_registration(
        store, competition, monkeypatch):
    import admin
    from models import ChallengeLeague, Tournament, TournamentTeam

    c = competition
    monkeypatch.setattr(admin, "get_session", store)
    monkeypatch.setitem(admin.app.config, "TESTING", True)
    monkeypatch.setitem(admin.app.config, "WTF_CSRF_ENABLED", False)
    client = admin.app.test_client()
    with client.session_transaction() as browser_session:
        browser_session["admin"] = True
    league_path = f"/challenge-data/leagues/{c.restricted.id}"
    tour_path = f"/tournaments/{c.disabled.id}"

    def save_league(mode):
        response = client.post(league_path, data={
            "action": "save_league", "league_is_active": "on", "overseas_rule_mode": mode,
        })
        assert response.status_code == 302

    def save_tour(mode):
        response = client.post(tour_path, data={
            "action": "save_settings", "overseas_rule_mode": mode,
        })
        assert response.status_code == 302

    save_league("none")
    with store() as db:
        league = db.get(ChallengeLeague, c.restricted.id)
        assert league.overseas_rule_mode == "none"
        assert (league.min_overseas, league.max_overseas, league.home_country) == (2, 4, "India")
    league_page = client.get(league_path).get_data(as_text=True)
    assert 'value="none" selected' in league_page
    assert 'data-overseas-disabled>Overseas Rule: Disabled' in league_page

    save_tour("inherit")
    tournament_page = client.get(tour_path).get_data(as_text=True)
    assert 'value="inherit" selected' in tournament_page
    assert "Inherited Overseas Rule: Disabled" in tournament_page
    assert "Inherit League Rules" in client.get("/tournaments").get_data(as_text=True)

    response = client.post("/tournaments", data={
        "action": "create_tournament", "name": "New Cup",
        "league_id": str(c.restricted.id), "overseas_rule_mode": "none",
        "team_ids": [str(c.host_team.id), str(c.guest_team.id)],
    })
    assert response.status_code == 302
    with store() as db:
        created = db.query(Tournament).filter_by(name="New Cup").one()
        assert created.overseas_rule_mode == "none"
        enrolled = db.query(TournamentTeam).filter_by(tournament_id=created.id).all()
        assert {team.challenge_team_id for team in enrolled} == {c.host_team.id, c.guest_team.id}

    save_tour("custom")
    save_tour("none")
    save_tour("custom")
    save_league("custom")
    with store() as db:
        league = db.get(ChallengeLeague, c.restricted.id)
        tournament = db.get(Tournament, c.disabled.id)
        assert (league.overseas_rule_mode, league.min_overseas, league.max_overseas) == ("custom", 2, 4)
        assert (tournament.overseas_rule_mode, tournament.min_overseas,
                tournament.max_overseas) == ("custom", 1, 3)
        assert db.get(Tournament, c.inherited.id).overseas_rule_mode == "inherit"


def test_migration_preserves_existing_limits_teams_players_and_countries(store, competition):
    import database
    from models import ChallengeLeague, Tournament
    from services.tournament_service import tournament_overseas_rule

    c = competition
    historical_queries = (
        "SELECT id, home_country, min_overseas, max_overseas FROM challenge_leagues ORDER BY id",
        "SELECT id, league_id, min_overseas, max_overseas FROM tournaments ORDER BY id",
        "SELECT id, league_id, name FROM challenge_teams ORDER BY id",
        "SELECT id, team_id, source_player_id, details_json, is_overseas FROM challenge_players ORDER BY id",
        "SELECT id, country FROM players ORDER BY id",
        "SELECT id, tournament_id, challenge_team_id FROM tournament_teams ORDER BY id",
    )
    with database.engine.begin() as conn:
        conn.execute(text("UPDATE tournaments SET min_overseas = 0, max_overseas = NULL WHERE id = :id"),
                     {"id": c.disabled.id})
        before = [conn.execute(text(query)).all() for query in historical_queries]
        for table in ("challenge_leagues", "tournaments"):
            conn.execute(text(f"ALTER TABLE {table} DROP COLUMN overseas_rule_mode"))

    database._migrate_add_columns()
    with store.begin() as db:
        assert db.get(ChallengeLeague, c.restricted.id).overseas_rule_mode == "custom"
        assert db.get(Tournament, c.inherited.id).overseas_rule_mode == "inherit"
        legacy = db.get(Tournament, c.disabled.id)
        assert legacy.overseas_rule_mode == "custom"
        assert tournament_overseas_rule(db, legacy).limits == (0, 4)
        legacy.overseas_rule_mode = "none"

    database._migrate_add_columns()
    with store() as db:
        assert db.get(Tournament, c.disabled.id).overseas_rule_mode == "none"
        assert [db.execute(text(query)).all() for query in historical_queries] == before


def test_auction_league_simulated_lineup_uses_xi_mode_with_existing_squad_cap():
    from services import auction_league_service as auction

    league = {"name": "Auction League", "home_country": "India",
              "overseas_min": 2, "overseas_max": 4, "overseas_rule_mode": "none"}
    roles = ["Batsman"] * 4 + ["Wicket Keeper"] + ["All-rounder"] * 3 + ["Bowler"] * 3
    cards = [auction.make_card(index, f"Player {index}", category=role, rating=rating,
                               is_overseas=rating == 95)
             for rating in (95, 80)
             for index, role in enumerate(roles, start=1 if rating == 95 else 12)]
    teams = [{"name": "Alpha", "players": cards}]
    teams.extend({"name": name, "players": []} for name in ("Beta", "Gamma", "Delta"))
    state = auction.new_state(league, teams, "Alpha", seed=1)
    state["teams"]["Alpha"]["squad"] = [{"pid": card["id"]} for card in cards]

    assert state["overseas_cap"] == auction.OVERSEAS_SQUAD_CAP
    assert auction.required_domestic(state) == 7
    assert sum(p["is_overseas"] for p in auction._engine_xi(state, "Alpha")) == 11

    state["league"]["overseas_rule_mode"] = "custom"
    assert sum(p["is_overseas"] for p in auction._engine_xi(state, "Alpha")) == 4


def test_disabled_cl_tour_squad_eligibility(store, competition):
    from handlers.cl_tour import _team_xi_issue

    c = competition
    with store() as db:
        assert _team_xi_issue(db, c.host_team.id, c.host_team.name,
                              xi_rules.resolve_overseas_rule(c.restricted))
        assert not _team_xi_issue(db, c.open_team.id, c.open_team.name,
                                  xi_rules.resolve_overseas_rule(c.unrestricted))


def test_disabled_medical_replacement_preserves_role_and_rating_checks():
    from services.concussion_substitute import swap_error

    incoming = _p(50, "Domestic reserve", "Batsman", 90)
    state = _state([incoming], overseas_rule_mode="none")
    outgoing = state["bowl_xi"][1]
    assert outgoing["is_overseas"] and not incoming["is_overseas"]
    assert swap_error(state, "bowl", outgoing, incoming) == ""
    assert "same role" in swap_error(state, "bowl", outgoing, dict(incoming, category="Bowler"))
    assert "within 10 points" in swap_error(state, "bowl", outgoing, dict(incoming, bat_rating=70))


def test_saved_xi_can_confirm_all_overseas_players(store, competition, monkeypatch):
    from handlers import challenge

    c = competition
    selected = c.selected[c.open_team.name]
    draft = {
        "league_id": c.unrestricted.id, "host_team": c.open_team.name,
        "turn": "complete", "host": {"tg_id": c.host.telegram_id},
        "saved_xi": {"host": selected},
    }
    with store() as db:
        challenge.refresh_challenge_xi_rules(db, draft, "host")
        players = challenge._query_team_players(db, draft, "host")
        picker = challenge._challenge_xi_text(draft, "host", c.open_team.name, players, selected)
        rich_picker = challenge._challenge_xi_picker_tree(
            draft, "host", c.open_team.name, players, selected)
    assert "Overseas Rule: Disabled" in picker
    assert "min 2 / max 4" not in picker
    assert "Overseas Rule: Disabled" in json.dumps(rich_picker)

    monkeypatch.setattr(challenge, "get_session", store)
    monkeypatch.setattr(challenge, "_touch_selection_timer", AsyncMock())
    confirm = AsyncMock()
    monkeypatch.setattr(challenge, "_finalize_xi_confirm", confirm)
    callback = SimpleNamespace(
        data="cl_useprev_9_host", from_user=SimpleNamespace(id=c.host.telegram_id),
        answer=AsyncMock(),
    )
    context = SimpleNamespace(bot_data={challenge._challenge_team_draft_key(9): draft})

    asyncio.run(challenge.challenge_xi_useprev_callback(SimpleNamespace(callback_query=callback), context))

    confirm.assert_awaited_once()
    assert confirm.await_args.args[-1] == selected
