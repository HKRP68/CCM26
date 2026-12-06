"""The universal match resolver: which match is a bare command about?

These drive the real Events services — no stubbed rows — because the whole point
of ``services/match_resolver`` is that it agrees with the services that own each
match container. A fake row would pass while the real join did not.
"""

import asyncio
from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select

from models import MatchState, User
from models_events import StudioCompetition, StudioFixture, StudioGame
from services import event_studio as studio
from services import event_studio_competition as competitions
from services import event_studio_participation as participation
from services import event_studio_play as play
from services import match_resolver as mr
from tests.test_event_competitions import _new, _users  # noqa: F401
from tests.test_event_studio import CLOCK, NOW, _seed, sessions  # noqa: F401


# ════════════════════════════════════════════════════════════════════
# parse_token — pure, no database
# ════════════════════════════════════════════════════════════════════

@pytest.mark.parametrize(("text", "expected"), [
    ("123", (mr.NS_MATCH, 123)),
    ("#123", (mr.NS_MATCH, 123)),
    ("M123", (mr.NS_MATCH, 123)),
    ("m7", (mr.NS_MATCH, 7)),
    ("  42  ", (mr.NS_MATCH, 42)),
    ("event-12", (mr.NS_EVENT, 12)),
    ("competition-7", (mr.NS_COMPETITION, 7)),
    ("EVENT-3", (mr.NS_EVENT, 3)),
    ("#competition-9", (mr.NS_COMPETITION, 9)),
    # Not tokens. The 11-digit id is refused on purpose: the id regex is bounded
    # so a pasted phone number can never become a database lookup.
    ("event-", None),
    ("competition-", None),
    ("competition-99999999999", None),
    ("event-1x", None),
    ("", None),
    (None, None),
    ("garbage", None),
    ("12x", None),
])
def test_parse_token_accepts_every_shape_a_player_can_type(text, expected):
    assert mr.parse_token(text) == expected


def test_token_for_round_trips_every_namespace():
    for namespace in (mr.NS_MATCH, mr.NS_EVENT, mr.NS_COMPETITION):
        token = mr.token_for(namespace, 7)
        assert mr.parse_token(token) == (namespace, 7)


def test_ordinary_match_ref_is_not_official():
    ref = mr.MatchRef(namespace=mr.NS_MATCH, id=5, token="5")
    assert not ref.official and not ref.is_live_event
    assert ref.version is None and ref.state is None


# ════════════════════════════════════════════════════════════════════
# Fixtures that reach `in_progress` through the real services
# ════════════════════════════════════════════════════════════════════

def _publish_as(db, config, name, slug):
    event = studio.create(db, name, slug, "operator", deepcopy(config))
    studio.publish(db, event, 1, "operator", NOW)
    db.commit()
    return event


def _campaign_config(db):
    """Seed users, players and teams once — ``_seed`` inserts fixed Telegram ids."""
    return _seed(db, 2)


def _tournament_config(campaign):
    config = deepcopy(campaign)
    config.update(objective_scope="tournament", objective_preset="custom",
                  tournament_objectives=[
                      {"id": "matches", "metric": "played_matches", "target": 1, "stars": 4}],
                  objectives=[], mode=["tournament_team"])
    config["competition"]["match_rewards"] = False
    config["milestones"] = [{"stars": 4, "free": {"coins": 20}, "diamond": {"coins": 40}}]
    return studio.generate(studio.normalize(config), "all")


def _tournament(db, *, name="Summer Cup", slug="summer-cup"):
    return _publish_as(db, _tournament_config(_campaign_config(db)), name, slug)


def _play_fixture(db, fixture, captains):
    """Take a fixture all the way to ``in_progress`` the way a captain would."""
    now = max(NOW, fixture.opens_at)

    def act(user, name, value=None):
        # source="chat": these captains are playing in Telegram, so the
        # fixture's play_mode must end up "chat" like a /cipl match.
        return competitions.setup(db, user, fixture.id, now, action=name,
                                  version=fixture.version, value=value, source="chat")

    for user in captains:
        act(user, "ready")
    act(captains[0], "coin", "heads")
    act(captains[0], "elect", "bat")
    for user in captains:
        panel = competitions.setup(db, user, fixture.id, now)
        act(user, "xi", panel["default_xi"])
    for user in captains:
        act(user, "start")
    db.commit()
    assert fixture.status == mr.LIVE_STATUS
    return fixture


def _solo(db, user, event, *, chat_id=None):
    room = competitions.create(db, user, event.id, "solo", "team-0", NOW, chat_id=chat_id)
    db.commit()
    # Scope to this room: with two events published, the fixtures table holds
    # more than one round 1 and the wrong one is still waiting on its window.
    fixture = db.scalar(select(StudioFixture)
                        .where(StudioFixture.competition_id == room.id,
                               (StudioFixture.home == "team-0")
                               | (StudioFixture.away == "team-0"))
                        .order_by(StudioFixture.id))
    return _play_fixture(db, fixture, [user])


# ════════════════════════════════════════════════════════════════════
# Auto-detect
# ════════════════════════════════════════════════════════════════════

def test_solo_fixture_is_found_with_no_token_typed(sessions, monkeypatch):
    monkeypatch.setattr(competitions, "randbelow", lambda _: 0)
    with sessions() as db:
        event = _tournament(db)
        host = _users(db)[0]
        fixture = _solo(db, host, event)
        event_id, fixture_id, version, host_tg = (
            event.id, fixture.id, fixture.version, host.telegram_id)

        ref = mr.event_fallback(host_tg, db=db)

        assert ref is not None
        assert (ref.namespace, ref.id) == (mr.NS_COMPETITION, fixture_id)
        assert ref.token == f"competition-{fixture_id}"
        assert ref.version == version
        assert ref.event_id == event_id
        assert ref.actor_tgs == (host_tg,)
        assert ref.may_act(host_tg)
        assert ref.official and ref.play_mode == "chat" and not ref.paused
        # The state is the shared CIPL checkpoint, not an Events-only shape.
        assert ref.state["mode"] == "cipl_approach"
        assert ref.next_action == ref.state["event_next_action"]


def test_multiplayer_fixture_resolves_for_both_captains(sessions, monkeypatch):
    monkeypatch.setenv("EVENT_STUDIO_MULTIPLAYER", "1")
    monkeypatch.setattr(competitions, "randbelow", lambda _: 0)
    with sessions() as db:
        event = _tournament(db)
        first, second = _users(db)
        room = competitions.create(db, first, event.id, "multi", "team-0", NOW, chat_id=-42)
        competitions.change_lobby(db, second, room.id, "claim", NOW,
                                  team="team-1", invite=room.invite)
        db.commit()
        fixture = _play_fixture(db, db.scalar(select(StudioFixture)), [first, second])

        refs = [mr.event_fallback(u.telegram_id, db=db) for u in (first, second)]

    for ref in refs:
        assert ref is not None and ref.id == fixture.id
        assert ref.pvp is True
        assert ref.chat_id == -42
        # Both captains are actors, so the off-turn one still reaches the match.
        assert set(ref.actor_tgs) == {first.telegram_id, second.telegram_id}


def test_another_live_event_is_refused_while_a_fixture_is_active(sessions, monkeypatch):
    monkeypatch.setattr(competitions, "randbelow", lambda _: 0)
    with sessions() as db:
        config = _tournament_config(_campaign_config(db))
        here = _publish_as(db, config, "Here Cup", "here-cup")
        elsewhere = _publish_as(db, config, "Away Cup", "away-cup")
        host = _users(db)[0]
        live = _solo(db, host, here, chat_id=-691)

        with pytest.raises(participation.AlreadyParticipating) as blocked:
            _solo(db, host, elsewhere, chat_id=-999)
        assert blocked.value.current["event_id"] == here.id
        db.rollback()

        assert mr.event_fallback(host.telegram_id, chat_id=-691, db=db).id == live.id


def test_a_fixture_hosted_in_this_group_is_preferred(sessions, monkeypatch):
    """Ranking defence: if two live fixtures ever coexist, this group's wins.

    The services forbid two (see the test above), so this drives the ranking
    against rows put into that state directly — an admin repair, a legacy row or
    a future rule change. ``with_state=False`` because the busy guard and the
    ranking only need the cheap probe.
    """
    monkeypatch.setattr(competitions, "randbelow", lambda _: 0)
    with sessions() as db:
        config = _tournament_config(_campaign_config(db))
        here = _publish_as(db, config, "Here Cup", "here-cup")
        elsewhere = _publish_as(db, config, "Away Cup", "away-cup")
        host = _users(db)[0]
        in_group = _solo(db, host, here, chat_id=-691)

        # A second live fixture for the same captain, hosted in another group,
        # with a higher id so "newest first" alone would pick it.
        with monkeypatch.context() as legacy:
            legacy.setattr(participation, "active", lambda *_: [])
            competitions.create(db, host, elsewhere.id, "solo", "team-0", NOW, chat_id=-999)
        db.commit()
        other = db.scalar(select(StudioFixture)
                          .where(StudioFixture.id != in_group.id,
                                 StudioFixture.status != mr.LIVE_STATUS,
                                 (StudioFixture.home == "team-0")
                                 | (StudioFixture.away == "team-0"))
                          .order_by(StudioFixture.id.desc()))
        other.status = mr.LIVE_STATUS
        db.commit()
        assert other.id > in_group.id

        probe = lambda chat: mr.event_fallback(
            host.telegram_id, chat_id=chat, with_state=False, db=db).id

        assert probe(-691) == in_group.id        # this group overrides newest-first
        assert probe(-999) == other.id
        # A direct chat is not a hosting group: fall back to newest first.
        assert probe(host.telegram_id) == other.id


def test_a_stranger_resolves_nothing_and_cannot_claim_a_token(sessions, monkeypatch):
    monkeypatch.setattr(competitions, "randbelow", lambda _: 0)
    with sessions() as db:
        event = _tournament(db)
        host, stranger = _users(db)
        fixture = _solo(db, host, event)

        assert mr.event_fallback(stranger.telegram_id, db=db) is None
        # A token is an address, never permission.
        with pytest.raises(ValueError, match="captain in this fixture"):
            mr.resolve_token(stranger.telegram_id, f"competition-{fixture.id}", db=db)
        # The owner reaches the same fixture by token.
        ref = mr.resolve_token(host.telegram_id, f"competition-{fixture.id}", db=db)
        assert ref.id == fixture.id and ref.state["mode"] == "cipl_approach"


def test_a_scheduled_fixture_is_not_live(sessions, monkeypatch):
    """Toss and XI setup must not lock a captain out of starting another match."""
    monkeypatch.setattr(competitions, "randbelow", lambda _: 0)
    with sessions() as db:
        event = _tournament(db)
        host = _users(db)[0]
        competitions.create(db, host, event.id, "solo", "team-0", NOW)
        db.commit()
        assert db.scalar(select(func.count(StudioFixture.id))) > 0
        assert mr.event_fallback(host.telegram_id, db=db) is None
        assert mr.active_event_match_for_user_id(db, host.id) is None


def test_resolve_token_passes_an_ordinary_match_straight_through(sessions):
    with sessions() as db:
        ref = mr.resolve_token(None, "#44", db=db)
    assert (ref.namespace, ref.id, ref.token) == (mr.NS_MATCH, 44, "44")
    assert ref.state is None and ref.version is None


def test_unparseable_text_is_not_a_match(sessions):
    with sessions() as db:
        assert mr.resolve_token(1, "garbage", db=db) is None


# ════════════════════════════════════════════════════════════════════
# The legacy campaign container
# ════════════════════════════════════════════════════════════════════

def _campaign_game(db, campaign=None):
    event = _publish_as(db, campaign or _campaign_config(db),
                        "Campaign Cup", "campaign-cup")
    user = _users(db)[0]
    play.join(db, user, event.id, "team-0", "tournament_team", NOW)
    db.commit()
    game = db.scalar(select(StudioGame).order_by(StudioGame.id))
    play.start_fixture(db, user, game.id, None, CLOCK)
    db.commit()
    return event, user, game


def test_campaign_game_is_found_and_a_legacy_checkpoint_is_back_filled(sessions):
    with sessions() as db:
        event, user, game = _campaign_game(db)
        event_id = event.id
        # A save written before `event_next_action` existed. _checkpoint must
        # rebuild the pending pick rather than hand back a stalled state, which
        # is what keeps matches started before this change playable.
        state = dict(game.state)
        state.pop("event_next_action", None)
        game.state = state
        db.commit()

        ref = mr.event_fallback(user.telegram_id, db=db)

        assert ref is not None
        assert (ref.namespace, ref.id) == (mr.NS_EVENT, game.id)
        assert ref.token == f"event-{game.id}"
        assert ref.event_id == event_id
        assert ref.next_action, "a legacy checkpoint must come back with a pending pick"
        assert ref.state["event_next_action"] == ref.next_action
        # The back-fill is a read: the stored row keeps its legacy shape.
        db.expire_all()
        assert "event_next_action" not in db.get(StudioGame, game.id).state


def test_a_tournament_fixture_outranks_a_campaign_game(sessions, monkeypatch):
    monkeypatch.setattr(competitions, "randbelow", lambda _: 0)
    with sessions() as db:
        campaign = _campaign_config(db)
        _event, user, game = _campaign_game(db, campaign)
        tournament = _publish_as(db, _tournament_config(campaign),
                                 "Both Cup", "both-cup")
        with monkeypatch.context() as legacy:
            legacy.setattr(participation, "active", lambda *_: [])
            fixture = _solo(db, user, tournament)
        assert game.status == mr.LIVE_STATUS

        ref = mr.event_fallback(user.telegram_id, db=db)

        assert (ref.namespace, ref.id) == (mr.NS_COMPETITION, fixture.id)


# ════════════════════════════════════════════════════════════════════
# Cost and isolation
# ════════════════════════════════════════════════════════════════════

def test_the_probe_loads_neither_state_nor_seed(sessions, monkeypatch):
    """The busy guard runs this on every match launch; it must stay an index hit."""
    monkeypatch.setattr(competitions, "randbelow", lambda _: 0)
    with sessions() as db:
        event = _tournament(db)
        host = _users(db)[0]
        fixture = _solo(db, host, event)
        db.expire_all()

        ref = mr.event_fallback(host.telegram_id, with_state=False, db=db)
        assert ref.id == fixture.id and ref.state is None
        assert ref.version == fixture.version

        probe = mr.active_event_match_for_user_id(db, host.id)
        assert probe.id == fixture.id and probe.state is None

        # Nothing pulled the row itself into the session, so neither large
        # column was fetched.
        assert db.identity_map.get((StudioFixture, (fixture.id,))) is None


def test_resolving_never_creates_ordinary_match_state(sessions, monkeypatch):
    """A Live Event id must never reach the ms_*/match_state world.

    Those are keyed on Match.id, so a StudioFixture.id written there would
    collide with an unrelated ordinary match and duplicate its checkpoint.
    """
    monkeypatch.setattr(competitions, "randbelow", lambda _: 0)
    bot_data = {}
    with sessions() as db:
        event = _tournament(db)
        host = _users(db)[0]
        fixture = _solo(db, host, event)

        for _ in range(3):
            mr.event_fallback(host.telegram_id, db=db)
            mr.resolve_token(host.telegram_id, f"competition-{fixture.id}", db=db)
            mr.active_event_match_for_user_id(db, host.id)

        assert db.scalar(select(func.count(MatchState.id))) == 0
        assert not [key for key in bot_data if str(key).startswith("ms_")]


def test_state_snapshot_does_not_write_back_to_the_row(sessions, monkeypatch):
    monkeypatch.setattr(competitions, "randbelow", lambda _: 0)
    with sessions() as db:
        event = _tournament(db)
        host = _users(db)[0]
        fixture = _solo(db, host, event)
        before = fixture.version

        ref = mr.event_fallback(host.telegram_id, db=db)
        ref.state["total_runs"] = 999
        ref.state["event_paused"] = True
        db.commit()
        db.expire_all()

        row = db.get(StudioFixture, fixture.id)
        assert row.version == before
        assert row.state["total_runs"] != 999
        assert not row.state.get("event_paused")


def test_a_borrowed_session_is_left_open_and_uncommitted(sessions, monkeypatch):
    """The busy guard calls in mid-transaction; the resolver must not commit it."""
    monkeypatch.setattr(competitions, "randbelow", lambda _: 0)
    with sessions() as db:
        event = _tournament(db)
        host = _users(db)[0]
        _solo(db, host, event)

        marker = db.get(StudioCompetition, 1)
        marker.message_id = 4242                      # uncommitted change
        assert mr.event_fallback(host.telegram_id, db=db) is not None
        db.rollback()
        db.expire_all()

        assert db.get(StudioCompetition, 1).message_id != 4242
        assert db.is_active


def test_paused_and_app_surface_are_reported(sessions, monkeypatch):
    monkeypatch.setattr(competitions, "randbelow", lambda _: 0)
    with sessions() as db:
        event = _tournament(db)
        host = _users(db)[0]
        fixture = _solo(db, host, event)
        now = max(NOW, fixture.opens_at) + timedelta(seconds=1)
        competitions.action(db, host, fixture.id, fixture.version, "pause", None,
                            now, source="chat")
        db.commit()

        ref = mr.event_fallback(host.telegram_id, db=db)

    assert ref.paused is True and ref.play_mode == "chat"


# ════════════════════════════════════════════════════════════════════
# The surface switch — /playapp has to be able to reach the Mini App
# ════════════════════════════════════════════════════════════════════

def test_a_telegram_switch_can_move_a_fixture_to_the_mini_app(sessions, monkeypatch):
    """Before this, the chat transport could only ever set play_mode="chat".

    ``action`` took the new surface from ``source``, and the Telegram path always
    passes ``source="chat"``, so ``/playapp`` on a tournament fixture could not
    work even once it was routed.
    """
    monkeypatch.setattr(competitions, "randbelow", lambda _: 0)
    with sessions() as db:
        event = _tournament(db)
        host = _users(db)[0]
        fixture = _solo(db, host, event)
        now = max(NOW, fixture.opens_at) + timedelta(seconds=1)

        competitions.action(db, host, fixture.id, fixture.version, "switch", None,
                            now, source="chat", surface="app")
        db.commit()
        assert fixture.state["play_mode"] == "app"
        assert mr.event_fallback(host.telegram_id, db=db).play_mode == "app"

        competitions.action(db, host, fixture.id, fixture.version, "switch", None,
                            now, source="app", surface="chat")
        db.commit()
        assert fixture.state["play_mode"] == "chat"


def test_switch_defaults_to_the_calling_surface(sessions, monkeypatch):
    """The Mini App switches to wherever it is calling from and passes no surface."""
    monkeypatch.setattr(competitions, "randbelow", lambda _: 0)
    with sessions() as db:
        event = _tournament(db)
        host = _users(db)[0]
        fixture = _solo(db, host, event)
        now = max(NOW, fixture.opens_at) + timedelta(seconds=1)

        competitions.action(db, host, fixture.id, fixture.version, "switch", None,
                            now, source="app")
        db.commit()
        assert fixture.state["play_mode"] == "app"


def test_a_nonsense_surface_is_refused(sessions, monkeypatch):
    monkeypatch.setattr(competitions, "randbelow", lambda _: 0)
    with sessions() as db:
        event = _tournament(db)
        host = _users(db)[0]
        fixture = _solo(db, host, event)
        now = max(NOW, fixture.opens_at) + timedelta(seconds=1)
        before = fixture.state["play_mode"]

        with pytest.raises(ValueError, match="chat or the Mini App"):
            competitions.action(db, host, fixture.id, fixture.version, "switch", None,
                                now, source="chat", surface="telepathy")
        db.rollback()
        assert fixture.state["play_mode"] == before


# ════════════════════════════════════════════════════════════════════
# The bridge: handle_match_command's auto= flag
# ════════════════════════════════════════════════════════════════════

def _update(telegram_id, chat_id, *, chat_type="private"):
    sent = []

    async def reply_text(text, **_options):
        sent.append(text)
        return SimpleNamespace(message_id=len(sent))

    message = SimpleNamespace(reply_text=reply_text, text="/rcl")
    return SimpleNamespace(
        effective_chat=SimpleNamespace(id=chat_id, type=chat_type),
        effective_user=SimpleNamespace(id=telegram_id),
        effective_message=message,
        message=message,
    ), sent


def _context(args, bot=None):
    return SimpleNamespace(args=list(args), bot=bot or SimpleNamespace(), bot_data={})


def _bind(monkeypatch, sessions):
    """Point the resolver's own session factory at the test database.

    ``event_fallback`` opens a session when no caller lends it one, so
    ``match_resolver`` belongs in the same bound-module list as the other Events
    services.
    """
    monkeypatch.setattr(mr, "get_session", sessions)


@pytest.mark.parametrize("args", [[], ["123"], ["#44"], ["M7"], ["garbage"], ["event-"]])
def test_the_bridge_declines_without_auto(sessions, monkeypatch, args):
    """Every command that already calls the bridge at the top keeps today's path.

    This is the regression pin for precedence: with auto=False the bridge must
    never take a bare command, or a Live Event would beat the ordinary match in
    the current chat.
    """
    from handlers import event_studio as bridge

    monkeypatch.setattr(competitions, "randbelow", lambda _: 0)
    with sessions() as db:
        event = _tournament(db)
        host = _users(db)[0]
        _solo(db, host, event)
        host_tg = host.telegram_id

    update, sent = _update(host_tg, host_tg)
    assert asyncio.run(bridge.handle_match_command(update, _context(args), "match")) is False
    assert sent == []


@pytest.mark.parametrize("args", [["123"], ["garbage"]])
def test_an_argument_is_never_auto_detected(sessions, monkeypatch, args):
    """Only a genuinely bare command auto-detects: text belongs to its command."""
    from handlers import event_studio as bridge

    monkeypatch.setattr(competitions, "randbelow", lambda _: 0)
    with sessions() as db:
        event = _tournament(db)
        host = _users(db)[0]
        _solo(db, host, event)
        host_tg = host.telegram_id

    update, sent = _update(host_tg, host_tg)
    taken = asyncio.run(bridge.handle_match_command(update, _context(args), "match", auto=True))
    assert taken is False and sent == []


def test_a_bare_command_is_auto_detected_onto_the_live_fixture(sessions, monkeypatch):
    from handlers import event_studio as bridge

    monkeypatch.setattr(competitions, "randbelow", lambda _: 0)
    seen = {}

    async def match_command(update, context, match, action):
        seen.update(match=match, action=action)

    monkeypatch.setattr("handlers.event_competitions.match_command", match_command)
    _bind(monkeypatch, sessions)
    with sessions() as db:
        event = _tournament(db)
        host = _users(db)[0]
        fixture = _solo(db, host, event)
        host_tg, fixture_id = host.telegram_id, fixture.id

    update, _sent = _update(host_tg, host_tg)
    assert asyncio.run(bridge.handle_match_command(update, _context([]), "recover", auto=True))
    assert seen == {"match": fixture_id, "action": "recover"}


def test_a_typed_token_is_taken_without_auto(sessions, monkeypatch):
    from handlers import event_studio as bridge

    monkeypatch.setattr(competitions, "randbelow", lambda _: 0)
    seen = {}

    async def match_command(update, context, match, action):
        seen.update(match=match, action=action)

    monkeypatch.setattr("handlers.event_competitions.match_command", match_command)
    _bind(monkeypatch, sessions)
    with sessions() as db:
        event = _tournament(db)
        host = _users(db)[0]
        fixture = _solo(db, host, event)
        host_tg, fixture_id = host.telegram_id, fixture.id

    update, _sent = _update(host_tg, host_tg)
    args = [f"competition-{fixture_id}"]
    assert asyncio.run(bridge.handle_match_command(update, _context(args), "impact"))
    assert seen == {"match": fixture_id, "action": "impact"}


def test_impact_and_bat_reach_their_own_campaign_screens():
    """They have to be named in the panel map or the command silently no-ops."""
    from handlers.event_studio import _PANEL_ACTION

    assert _PANEL_ACTION["impact"] == "impact"
    assert _PANEL_ACTION["bat"] == "bat"
    assert _PANEL_ACTION.get("recover", "match") == "match"


@pytest.mark.parametrize("handler", ["rcl", "resume", "impact", "managebatting"])
def test_each_command_routes_a_typed_token_to_the_events_bridge(
        sessions, monkeypatch, handler):
    """The four commands that had no Live Event bridge at all now have one.

    Driven at the routing seam: each handler must consult the bridge before its
    own ``Match``-table lookup, or a typed ``competition-N`` is rejected as a
    bad match id before the bridge ever sees it.
    """
    from handlers import cipl_play, live_batting, match as match_handlers

    monkeypatch.setattr(competitions, "randbelow", lambda _: 0)
    seen = {}

    async def match_command(update, context, match, action):
        seen.update(match=match, action=action)

    monkeypatch.setattr("handlers.event_competitions.match_command", match_command)
    _bind(monkeypatch, sessions)
    with sessions() as db:
        event = _tournament(db)
        host = _users(db)[0]
        fixture = _solo(db, host, event)
        host_tg, fixture_id = host.telegram_id, fixture.id

    entry = {"rcl": cipl_play.rcl_handler, "resume": match_handlers.resume_handler,
             "impact": cipl_play.impact_handler,
             "managebatting": live_batting.manage_handler}[handler]
    expected = {"rcl": "recover", "resume": "recover",
                "impact": "impact", "managebatting": "bat"}[handler]

    update, sent = _update(host_tg, host_tg)
    context = _context([f"competition-{fixture_id}"])
    asyncio.run(entry(update, context))

    assert seen == {"match": fixture_id, "action": expected}, sent


def test_the_lookup_fails_open(monkeypatch):
    """A database hiccup must not turn "no live match" into a crash.

    This is the policy services/roster_lock documents for the same question. It
    also matters for the busy guard: an unreachable database must never stop a
    player from starting a match.
    """
    def boom():
        raise RuntimeError("database is down")

    monkeypatch.setattr(mr, "get_session", boom)
    assert mr.event_fallback(1000) is None

    class Broken:
        def scalar(self, *_a, **_k):
            raise RuntimeError("database is down")

    assert mr.active_event_match_for_user_id(Broken(), 1) is None


def test_a_typed_token_still_reports_its_own_failures(sessions, monkeypatch):
    """Only the auto-detect fails open. A token the caller cannot use must say so."""
    monkeypatch.setattr(competitions, "randbelow", lambda _: 0)
    with sessions() as db:
        event = _tournament(db)
        host, stranger = _users(db)
        fixture = _solo(db, host, event)

        with pytest.raises(ValueError):
            mr.resolve_token(stranger.telegram_id, f"competition-{fixture.id}", db=db)
