"""The 3-Team Cricket lobby: three captains, three franchises, three XIs.

3TC has no toss. **Join order is pick order is batting order** — that single
rule is what the whole setup hangs off, so it is pinned here end to end: the
third joiner becomes ``p3`` and bats third, each captain may only act on their
own turn, a franchise can be used once, and an illegal eleven is refused by the
same league rulebook ``/cipl`` uses.

Follows the throwaway-sqlite pattern from ``tests/test_ciplbot_team_pick.py``
and the fake-callback pattern from ``tests/test_cipl_multi_league.py``.
"""

import asyncio
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _module_swap  # noqa: E402  (sibling helper; see its docstring)


_PREV_DATABASE_URL = None
_SAVED_MODULES = {}
_TMP = None
_ENGINE = None
_MODULE_NAMES = ("database", "models", "models_events", "config",
                 "handlers.challenge", "handlers.match", "handlers.threetc",
                 # match_state_store binds ``get_session``/``MatchState`` at import
                 # time, so a suite that imported it (or anything pulling it in,
                 # such as services.threetc_match) before this swap leaves it
                 # pointed at the wrong engine: every state save then fails and
                 # the dirty-flush retries drag the suite out to minutes.
                 "services.match_state_store", "services.cipl_match",
                 "services.cipl_picks", "services.threetc_match",
                 # rich_message holds a module reference to config, so it has to
                 # be reloaded against the fresh one or RICH_TEXT=0 below is
                 # ignored when another suite imported it first.
                 "services.rich_message")

HOST_TG, P2_TG, P3_TG, OUTSIDER_TG = 9001, 9002, 9003, 9009
NAMES = {HOST_TG: "Ana", P2_TG: "Bo", P3_TG: "Cal", OUTSIDER_TG: "Dee"}
CHAT_ID = -100777

# Four franchises so "a taken team disappears from the next captain's keyboard"
# is observable with a choice still left.
LEAGUE_KEY = "tst"
TEAMS = ("Alpha FC", "Beta FC", "Gamma FC", "Delta FC")

# One keeper, nine batters, four bowlers, one all-rounder: exactly five bowling
# options, so a legal XI exists and dropping the keeper makes an illegal one.
ROLES = (["Wicket Keeper"] + ["Batsman"] * 9 + ["Bowler"] * 4 + ["All-rounder"])


def setUpModule():
    """Point the real SQLAlchemy models at a throwaway sqlite file."""
    global _PREV_DATABASE_URL, _SAVED_MODULES, _TMP, _ENGINE

    _PREV_DATABASE_URL = os.environ.get("DATABASE_URL")
    # The fake bot cannot serve Telegram's custom rich-message endpoint, so the
    # handlers must take their plain-HTML path. Set before config is reloaded.
    os.environ["RICH_TEXT"] = "0"
    _SAVED_MODULES = _module_swap.save(_MODULE_NAMES)
    _module_swap.unload(_MODULE_NAMES)

    _TMP = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    _TMP.close()
    os.environ["DATABASE_URL"] = f"sqlite:///{_TMP.name}"

    from database import Base, engine
    import models  # noqa: F401  (registers the tables on Base)
    # The per-user busy guard reaches into the Event Studio fixtures too, so
    # those tables have to exist even though 3TC never writes them.
    import models_events  # noqa: F401

    _ENGINE = engine
    Base.metadata.create_all(bind=engine)
    _seed()


def tearDownModule():
    if _ENGINE is not None:
        _ENGINE.dispose()
    if _PREV_DATABASE_URL is None:
        os.environ.pop("DATABASE_URL", None)
    else:
        os.environ["DATABASE_URL"] = _PREV_DATABASE_URL
    os.environ.pop("RICH_TEXT", None)
    _module_swap.restore(_SAVED_MODULES)
    try:
        os.unlink(_TMP.name)
    except OSError:
        pass


def _seed():
    """One league of four fieldable franchises, plus three debuted captains."""
    from database import get_session
    from models import (ChallengeLeague, ChallengeMode, ChallengePlayer,
                        ChallengeTeam, User)

    session = get_session()
    try:
        mode = ChallengeMode(name="Leagues", is_active=True)
        session.add(mode)
        session.flush()
        league = ChallengeLeague(mode_id=mode.id, name="Test League",
                                 short_code="tst", is_active=True)
        session.add(league)
        session.flush()
        for name in TEAMS:
            team = ChallengeTeam(league_id=league.id, name=name, is_active=True)
            session.add(team)
            session.flush()
            # 15 players whose roles can form a legal eleven (one keeper and
            # five bowling options) and also an illegal one (eleven with no
            # keeper) — the rulebook is what the confirm step is tested against.
            # The role lives in ``details_json``, which is where
            # ``services.xi_rules.challenge_player_category`` reads it.
            for i, role in enumerate(ROLES):
                session.add(ChallengePlayer(
                    team_id=team.id, name=f"{name[:1]}{i:02d}",
                    sort_order=i, details_json=json.dumps({"role": role})))
        for tg, label in NAMES.items():
            session.add(User(telegram_id=tg, first_name=label,
                             username=label.lower()))
        session.commit()
        _seed_rosters(session)
    finally:
        session.close()


# A legal personal-roster XI: 5 batters, 1 keeper, 2 all-rounders, 3 bowlers.
# The third-all-rounder rule does not bite at two, so this is the simplest shape
# that ``services.xi_rules.validate_roster_xi`` accepts.
ROSTER_SHAPE = (["Batsman"] * 5 + ["Wicket Keeper"] + ["All-rounder"] * 2
                + ["Bowler"] * 3)


def _seed_rosters(session):
    """Give the three captains a legal eleven of their own, for own-squad mode.

    Only ``p1`` and ``p2`` get a full eleven at first; ``p3`` is seeded short so
    the "a captain without eleven blocks own-squad mode" case has something to
    fail on, then topped up by the test that needs all three.
    """
    from models import Player, User, UserRoster

    for tg in (HOST_TG, P2_TG, P3_TG):
        user = session.query(User).filter(User.telegram_id == tg).first()
        shape = ROSTER_SHAPE if tg != P3_TG else ROSTER_SHAPE[:10]
        for pos, category in enumerate(shape):
            player = Player(
                name=f"{NAMES[tg]} {category[:3]}{pos}", rating=70,
                category=category, country="India", bat_hand="Right",
                bowl_hand="Right", bowl_style="Medium",
                bat_rating=70, bowl_rating=60)
            session.add(player)
            session.flush()
            session.add(UserRoster(user_id=user.id, player_id=player.id,
                                   order_position=pos))
    session.commit()


def _top_up_roster(tg_id):
    """Add the eleventh player so this captain can field an own-squad XI."""
    from database import get_session
    from models import Player, User, UserRoster

    session = get_session()
    try:
        user = session.query(User).filter(User.telegram_id == tg_id).first()
        held = (session.query(UserRoster)
                .filter(UserRoster.user_id == user.id).count())
        if held >= 11:
            return
        player = Player(name=f"{NAMES[tg_id]} Bowl-late", rating=70,
                        category="Bowler", country="India", bat_hand="Right",
                        bowl_hand="Right", bowl_style="Medium",
                        bat_rating=40, bowl_rating=65)
        session.add(player)
        session.flush()
        session.add(UserRoster(user_id=user.id, player_id=player.id,
                               order_position=held))
        session.commit()
    finally:
        session.close()


# ════════════════════════════════════════════════════════════════════
# Fakes
# ════════════════════════════════════════════════════════════════════

def _query(data, from_id):
    q = MagicMock()
    q.data = data
    # Real strings, not MagicMocks: the handlers pass ``from_user`` to
    # ``sync_telegram_user``, which writes username/first_name to the database.
    q.from_user.id = from_id
    q.from_user.username = NAMES.get(from_id, "x").lower()
    q.from_user.first_name = NAMES.get(from_id, "X")
    q.answer = AsyncMock()
    q.edit_message_text = AsyncMock()
    q.edit_message_caption = AsyncMock()
    q.message = MagicMock()
    q.message.message_id = 1
    q.message.reply_text = AsyncMock(return_value=MagicMock(message_id=2))
    return q


def _context():
    ctx = MagicMock()
    ctx.job_queue = None          # no expiry job in tests
    ctx.bot_data = {}
    ctx.args = []
    return ctx


def _message(text="/3tc"):
    msg = MagicMock()
    msg.text = text
    msg.message_id = 1
    msg.entities = []
    msg.reply_text = AsyncMock(return_value=MagicMock(message_id=2))
    return msg


def _update(message=None, tg_id=HOST_TG, chat_type="supergroup"):
    upd = MagicMock()
    upd.effective_message = message if message is not None else _message()
    upd.effective_chat.id = CHAT_ID
    upd.effective_chat.type = chat_type
    upd.effective_user.id = tg_id
    upd.effective_user.username = NAMES.get(tg_id, "x").lower()
    upd.effective_user.first_name = NAMES.get(tg_id, "X")
    return upd


def _alerted(q):
    """True when the callback answered with an alert (i.e. refused)."""
    return bool(q.answer.call_args and q.answer.call_args.kwargs.get("show_alert"))


def _run(coro):
    return asyncio.run(coro)


# ════════════════════════════════════════════════════════════════════
# A full league-mode walk, reused by several cases
# ════════════════════════════════════════════════════════════════════

class _Lobby:
    """Drives `/3tc` through the lobby for a test, exposing the live draft."""

    def __init__(self, test, *, overs=None, entities=None, league=LEAGUE_KEY,
                 mentions=(), expect=True):
        import handlers.threetc as tc
        self.tc = tc
        self.ctx = _context()
        # An explicit league bypasses the host picker.
        self.ctx.args = ([f"@{m}" for m in mentions]
                         + ([str(overs)] if overs else [])
                         + ([league] if league else []))
        self.msg = _message()
        if entities:
            self.msg.entities = entities
        _run(tc.threetc_handler(_update(self.msg), self.ctx))
        self.said = " ".join(str(c.args[0])
                             for c in self.msg.reply_text.call_args_list)
        self.draft = tc.active_draft_in_chat(self.ctx, CHAT_ID)
        if expect:
            test.assertIsNotNone(self.draft, "the /3tc lobby was not created")
            self.did = self.draft["draft_id"]

    def join(self, tg_id):
        q = _query(f"tc_join_{self.did}", tg_id)
        _run(self.tc.tc_join_callback(MagicMock(callback_query=q), self.ctx))
        return q

    def source(self, source, tg_id=HOST_TG):
        q = _query(f"tc_source_{self.did}_{source}", tg_id)
        _run(self.tc.tc_source_callback(MagicMock(callback_query=q), self.ctx))
        return q

    def team_data(self, name):
        return f"tc_team_{self.did}_{self.draft['league_id']}_{self.draft['team_ids'][name]}"

    def team(self, name, tg_id):
        q = _query(self.team_data(name), tg_id)
        _run(self.tc.tc_team_callback(MagicMock(callback_query=q), self.ctx))
        return q

    def team_buttons(self):
        markup = self.tc.team_keyboard(self.draft)
        return [b.text for row in markup.inline_keyboard for b in row]

    def squad(self, side):
        return self.tc._load_squad(self.draft, side)[0]

    def set_xi(self, side, player_ids):
        import handlers.challenge as ch
        ch._challenge_xi_selection(self.draft, side)["player_ids"] = list(player_ids)

    def confirm(self, side, tg_id):
        q = _query(f"tc_confirm_{self.did}_{side}", tg_id)
        _run(self.tc.tc_confirm_callback(MagicMock(callback_query=q), self.ctx))
        return q

    def pick(self, side, tg_id, player_id):
        q = _query(f"tc_pick_{self.did}_{side}_{player_id}", tg_id)
        _run(self.tc.tc_pick_callback(MagicMock(callback_query=q), self.ctx))
        return q

    def fill(self):
        """Three captains in, league mode, a franchise each."""
        self.join(P2_TG)
        self.join(P3_TG)
        self.source("league")
        for side, name in zip(("p1", "p2", "p3"), TEAMS):
            self.team(name, self.draft[side]["tg_id"])
        return self


# ════════════════════════════════════════════════════════════════════
# Arguments
# ════════════════════════════════════════════════════════════════════

class ArgumentTests(unittest.TestCase):
    def setUp(self):
        import handlers.threetc as tc
        self.tc = tc

    def test_overs_and_league_in_any_order(self):
        self.assertEqual(self.tc._parse_args(["6", "tst"])[:2], (6, "tst"))
        self.assertEqual(self.tc._parse_args(["tst", "6"])[:2], (6, "tst"))

    def test_no_arguments_means_the_default_length(self):
        self.assertEqual(self.tc._parse_args([]), (None, None, None))

    def test_overs_outside_the_range_are_refused(self):
        for bad in ("0", "21", "99"):
            self.assertIsNotNone(self.tc._parse_args([bad])[2], bad)

    def test_two_over_counts_are_refused(self):
        self.assertIsNotNone(self.tc._parse_args(["6", "8"])[2])


# ════════════════════════════════════════════════════════════════════
# Joining — three slots, and join order is batting order
# ════════════════════════════════════════════════════════════════════

class JoinTests(unittest.TestCase):
    def test_private_chat_is_refused(self):
        import handlers.threetc as tc
        ctx = _context()
        msg = _message()
        _run(tc.threetc_handler(_update(msg, chat_type="private"), ctx))
        self.assertIsNone(tc.active_draft_in_chat(ctx, CHAT_ID))
        self.assertIn("group", msg.reply_text.call_args.args[0].lower())

    def test_host_takes_p1_and_the_default_length_applies(self):
        lobby = _Lobby(self)
        self.assertEqual(lobby.draft["p1"]["tg_id"], HOST_TG)
        self.assertEqual(lobby.draft["overs"], lobby.tc.DEFAULT_OVERS)
        self.assertEqual(lobby.tc.filled_sides(lobby.draft), ["p1"])

    def test_join_order_is_the_batting_order(self):
        lobby = _Lobby(self)
        lobby.join(P3_TG)      # Cal taps first, so Cal bats second
        lobby.join(P2_TG)
        self.assertEqual(lobby.draft["p2"]["tg_id"], P3_TG)
        self.assertEqual(lobby.draft["p3"]["tg_id"], P2_TG)
        self.assertEqual(lobby.tc.filled_sides(lobby.draft), ["p1", "p2", "p3"])

    def test_exactly_three_slots(self):
        lobby = _Lobby(self)
        lobby.join(P2_TG)
        lobby.join(P3_TG)
        self.assertTrue(lobby.tc.is_full(lobby.draft))
        q = lobby.join(OUTSIDER_TG)
        self.assertTrue(_alerted(q))
        self.assertIsNone(lobby.tc.side_for_user(lobby.draft, OUTSIDER_TG))

    def test_a_duplicate_join_is_refused(self):
        lobby = _Lobby(self)
        lobby.join(P2_TG)
        q = lobby.join(P2_TG)
        self.assertTrue(_alerted(q))
        self.assertEqual(lobby.tc.filled_sides(lobby.draft), ["p1", "p2"])

    def test_the_host_cannot_join_their_own_slot_twice(self):
        lobby = _Lobby(self)
        q = lobby.join(HOST_TG)
        self.assertTrue(_alerted(q))
        self.assertEqual(lobby.tc.filled_sides(lobby.draft), ["p1"])

    def test_mentions_reserve_the_open_slots(self):
        import handlers.threetc as tc
        mention = MagicMock()
        mention.type = "text_mention"
        mention.user = MagicMock()
        mention.user.id = P2_TG
        lobby = _Lobby(self, entities=[mention])
        self.assertEqual(lobby.draft["reserved"], [P2_TG])
        refused = lobby.join(P3_TG)
        self.assertTrue(_alerted(refused))
        lobby.join(P2_TG)
        self.assertEqual(lobby.draft["p2"]["tg_id"], P2_TG)
        # Once the reservation is honoured the remaining slot is open to anyone.
        self.assertEqual(lobby.draft["reserved"], [])
        lobby.join(P3_TG)
        self.assertEqual(lobby.draft["p3"]["tg_id"], P3_TG)
        self.assertEqual(lobby.draft["phase"], tc.PHASE_SOURCE)

    def test_an_at_username_invitation_reserves_the_slots(self):
        """The documented ``/3tc @bo @cal`` opens a lobby for those two.

        The mentions used to be fed to the argument parser, which read the first
        as a league key and rejected the second with "Name one league." — so the
        advertised invitation never created a lobby at all.
        """
        lobby = _Lobby(self, overs=6, mentions=("bo", "cal"))
        self.assertEqual(sorted(lobby.draft["reserved"]), sorted([P2_TG, P3_TG]))
        self.assertEqual(lobby.draft["overs"], 6)
        self.assertEqual(lobby.draft["league_key"], LEAGUE_KEY)
        self.assertNotIn("league", lobby.said.lower())
        # The reservation is honoured: an outsider cannot take a held slot.
        self.assertTrue(_alerted(lobby.join(OUTSIDER_TG)))
        lobby.join(P2_TG)
        lobby.join(P3_TG)
        self.assertEqual(lobby.draft["p2"]["tg_id"], P2_TG)
        self.assertEqual(lobby.draft["p3"]["tg_id"], P3_TG)

    def test_one_mention_reserves_one_slot_and_leaves_the_other_open(self):
        lobby = _Lobby(self, mentions=("bo",))
        self.assertEqual(lobby.draft["reserved"], [P2_TG])

    def test_the_host_mentioning_themselves_is_ignored(self):
        lobby = _Lobby(self, mentions=("ana", "bo"))
        self.assertEqual(lobby.draft["reserved"], [P2_TG])

    def test_an_unknown_username_is_reported_not_swallowed(self):
        lobby = _Lobby(self, mentions=("bo", "nobodyhere"))
        self.assertEqual(lobby.draft["reserved"], [P2_TG])
        self.assertIn("nobodyhere", lobby.said)
        self.assertIn("/debut", lobby.said)

    def test_a_mention_and_both_format_arguments_coexist(self):
        """Codex's other half: a real league argument failed too."""
        lobby = _Lobby(self, overs=3, league=LEAGUE_KEY, mentions=("cal",))
        self.assertEqual(lobby.draft["overs"], 3)
        self.assertEqual(lobby.draft["league_key"], LEAGUE_KEY)
        self.assertEqual(lobby.draft["reserved"], [P3_TG])

    def test_a_second_lobby_in_the_same_chat_is_refused(self):
        lobby = _Lobby(self)
        msg = _message()
        _run(lobby.tc.threetc_handler(_update(msg), lobby.ctx))
        self.assertIn("already running", msg.reply_text.call_args.args[0])
        self.assertIs(lobby.tc.active_draft_in_chat(lobby.ctx, CHAT_ID), lobby.draft)

    def test_cancel_releases_the_chat(self):
        lobby = _Lobby(self)
        q = _query(f"tc_cancel_{lobby.did}", HOST_TG)
        _run(lobby.tc.tc_cancel_callback(MagicMock(callback_query=q), lobby.ctx))
        self.assertIsNone(lobby.tc.active_draft_in_chat(lobby.ctx, CHAT_ID))

    def test_an_outsider_cannot_cancel(self):
        lobby = _Lobby(self)
        q = _query(f"tc_cancel_{lobby.did}", OUTSIDER_TG)
        _run(lobby.tc.tc_cancel_callback(MagicMock(callback_query=q), lobby.ctx))
        self.assertTrue(_alerted(q))
        self.assertIsNotNone(lobby.tc.active_draft_in_chat(lobby.ctx, CHAT_ID))


# ════════════════════════════════════════════════════════════════════
# Squad source and the franchise pick
# ════════════════════════════════════════════════════════════════════

class LeaguePickerTests(unittest.TestCase):
    def open(self, league=None):
        self.lobby = _Lobby(self, league=league)
        self.lobby.join(P2_TG)
        self.lobby.join(P3_TG)
        return self.lobby.source("league")

    def choose(self, choice, actor=HOST_TG):
        q = _query(f"tc_league_{self.lobby.did}_{choice}", actor)
        _run(self.lobby.tc.tc_league_callback(MagicMock(callback_query=q), self.lobby.ctx))
        return q

    def test_default_shows_real_leagues_and_only_host_can_choose(self):
        q = self.open()
        draft = self.lobby.draft
        self.assertEqual(draft["phase"], "league")
        lid, = draft["league_options"]
        self.assertEqual(draft["league_options"][lid], ("Test League", 4))
        button = q.edit_message_text.call_args.kwargs["reply_markup"].inline_keyboard[0][0]
        self.assertIn("Test League", button.text)
        self.assertEqual(button.callback_data, f"tc_league_{self.lobby.did}_{lid}")
        self.assertTrue(_alerted(self.choose(lid, P2_TG)))
        self.assertTrue(_alerted(self.choose(-1)))
        self.choose(lid)
        self.assertEqual(draft["league_id"], lid)
        self.assertEqual(draft["turn"], "p1")
        self.choose("back")
        self.assertEqual(draft["phase"], "league")
        self.choose(lid)
        self.lobby.team("Beta FC", HOST_TG)
        self.assertTrue(_alerted(self.choose("back")))
        self.assertEqual(draft["turn"], "p2")
        self.assertEqual(draft["p1_team_id"], draft["team_ids"]["Beta FC"])

    def test_old_franchise_button_cannot_pick_after_switching_leagues(self):
        import handlers.threetc as tc
        options = tc._league_options()
        first, = options
        other = first + 100
        # Two leagues can display the same team names in the same order.
        options[other] = dict(options[first], league_id=other, league_name="Another League",
                              league_key="alt", team_ids={n: i + 100 for n, i in
                                                          options[first]["team_ids"].items()})
        with patch.object(tc, "_league_options", return_value=options):
            self.open()
            self.choose(first)
            draft = self.lobby.draft
            stale = tc.team_keyboard(draft).inline_keyboard[0][0].callback_data
            self.choose("back")
            self.choose(other)

        def tap(data):
            q = _query(data, HOST_TG)
            _run(tc.tc_team_callback(MagicMock(callback_query=q), self.lobby.ctx))
            return q

        self.assertTrue(_alerted(tap(stale)))
        self.assertTrue(_alerted(tap(f"tc_team_{self.lobby.did}_0")))
        self.assertEqual(draft["turn"], "p1")
        self.assertIsNone(draft.get("p1_team"))
        current = tc.team_keyboard(draft).inline_keyboard[0][0].callback_data
        self.assertFalse(_alerted(tap(current)))
        self.assertEqual(draft["p1_league_id"], other)
        self.assertEqual(draft["p1_team_id"], options[other]["team_ids"][draft["teams"][0]])
        self.assertEqual(draft["turn"], "p2")

    def test_command_prefix_shortcut_and_unknown_key_recovery(self):
        self.open("/ctst")
        self.assertEqual(self.lobby.draft["league_key"], LEAGUE_KEY)
        self.assertEqual(self.lobby.draft["phase"], "team")
        self.open("missing")
        self.assertEqual(self.lobby.draft["phase"], "league")
        self.choose("squads")
        self.assertEqual(self.lobby.draft["phase"], "source")

    def test_deactivated_league_is_rechecked_before_entering(self):
        from database import get_session
        from models import ChallengeLeague
        self.open()
        lid, = self.lobby.draft["league_options"]
        with get_session() as session:
            record = session.get(ChallengeLeague, lid)
            record.is_active = False
            session.commit()
            try:
                self.assertTrue(_alerted(self.choose(lid)))
                self.assertEqual(self.lobby.draft["phase"], "league")
            finally:
                record.is_active = True
                session.commit()


class TeamPickTests(unittest.TestCase):
    def setUp(self):
        self.lobby = _Lobby(self)
        self.lobby.join(P2_TG)
        self.lobby.join(P3_TG)

    def test_only_the_host_chooses_the_squad_source(self):
        q = self.lobby.source("league", P2_TG)
        self.assertTrue(_alerted(q))
        self.assertIsNone(self.lobby.draft["squad_source"])

    def test_league_mode_opens_the_pick_with_p1(self):
        self.lobby.source("league")
        import handlers.threetc as tc
        self.assertEqual(self.lobby.draft["phase"], tc.PHASE_TEAM)
        self.assertEqual(self.lobby.draft["turn"], "p1")
        self.assertEqual(len(self.lobby.draft["teams"]), len(TEAMS))

    def test_out_of_turn_picks_are_refused(self):
        self.lobby.source("league")
        q = self.lobby.team("Beta FC", P2_TG)     # p2 jumping ahead of p1
        self.assertTrue(_alerted(q))
        self.assertIsNone(self.lobby.draft.get("p2_team"))

    def test_the_pick_rotates_p1_p2_p3_then_opens_the_xi_stage(self):
        import handlers.threetc as tc
        self.lobby.source("league")
        self.lobby.team("Alpha FC", HOST_TG)
        self.assertEqual(self.lobby.draft["turn"], "p2")
        self.lobby.team("Beta FC", P2_TG)
        self.assertEqual(self.lobby.draft["turn"], "p3")
        self.lobby.team("Gamma FC", P3_TG)
        self.assertIsNone(self.lobby.draft["turn"])
        self.assertEqual(self.lobby.draft["phase"], tc.PHASE_XI)
        self.assertTrue(tc.teams_chosen(self.lobby.draft))

    def test_a_franchise_can_only_be_used_once(self):
        self.lobby.source("league")
        self.lobby.team("Alpha FC", HOST_TG)
        # Gone from the next captain's keyboard...
        self.assertNotIn("Alpha FC", "".join(self.lobby.team_buttons()))
        # ...and refused even if the stale button is tapped.
        q = _query(self.lobby.team_data("Alpha FC"), P2_TG)
        _run(self.lobby.tc.tc_team_callback(
            MagicMock(callback_query=q), self.lobby.ctx))
        self.assertTrue(_alerted(q))
        self.assertIsNone(self.lobby.draft.get("p2_team"))

    def test_the_pick_pins_the_team_id(self):
        self.lobby.source("league")
        self.lobby.team("Alpha FC", HOST_TG)
        import handlers.challenge as ch
        self.assertIsNotNone(ch._side_team_id(self.lobby.draft, "p1"))


# ════════════════════════════════════════════════════════════════════
# The eleven-player picker
# ════════════════════════════════════════════════════════════════════

class XiTests(unittest.TestCase):
    def setUp(self):
        self.lobby = _Lobby(self).fill()

    def _legal_eleven(self, side):
        """Eleven from this side's squad that satisfies the league rulebook:
        the keeper, every bowling option, and batters to fill up."""
        from services import xi_rules
        players = self.lobby.squad(side)
        keepers = [p for p in players if xi_rules.challenge_is_wicket_keeper(p)]
        bowling = [p for p in players
                   if xi_rules.challenge_is_bowling_option(p)]
        rest = [p for p in players if p not in keepers and p not in bowling]
        xi = (keepers[:1] + bowling[:5] + rest)[:11]
        self.assertEqual(len(xi), 11, "the fixture cannot field eleven")
        valid, error = xi_rules.validate_challenge_xi(xi)
        self.assertTrue(valid, f"fixture XI is not legal: {error}")
        return [int(p.id) for p in xi]

    def test_each_side_loads_its_own_franchise_squad(self):
        for side, name in zip(("p1", "p2", "p3"), TEAMS):
            players = self.lobby.squad(side)
            self.assertEqual(len(players), len(ROLES), side)
            self.assertTrue(all(p.name.startswith(name[:1]) for p in players), side)

    def test_a_captain_cannot_touch_another_captains_xi(self):
        players = self.lobby.squad("p1")
        q = self.lobby.pick("p1", P2_TG, int(players[0].id))
        self.assertTrue(_alerted(q))

    def test_picking_appends_so_selection_order_is_batting_order(self):
        import handlers.challenge as ch
        players = self.lobby.squad("p1")
        wanted = [int(p.id) for p in players[4::-1]]      # deliberately not sorted
        for pid in wanted:
            self.lobby.pick("p1", HOST_TG, pid)
        self.assertEqual(
            ch._challenge_xi_selection(self.lobby.draft, "p1")["player_ids"],
            wanted)

    def test_a_twelfth_pick_is_refused(self):
        import handlers.challenge as ch
        players = self.lobby.squad("p1")
        for p in players[:11]:
            self.lobby.pick("p1", HOST_TG, int(p.id))
        q = self.lobby.pick("p1", HOST_TG, int(players[11].id))
        self.assertTrue(_alerted(q))
        self.assertEqual(
            len(ch._challenge_xi_selection(self.lobby.draft, "p1")["player_ids"]), 11)

    def test_a_short_xi_is_refused_on_confirm(self):
        self.lobby.set_xi("p1", self._legal_eleven("p1")[:10])
        q = self.lobby.confirm("p1", HOST_TG)
        self.assertTrue(_alerted(q))
        self.assertIn("eleven", q.answer.call_args.args[0].lower())

    def test_an_illegal_eleven_is_refused_by_the_league_rulebook(self):
        # Eleven players but no wicket keeper — the same rulebook /cipl uses.
        from services import xi_rules
        players = self.lobby.squad("p1")
        illegal = [int(p.id) for p in players
                   if not xi_rules.challenge_is_wicket_keeper(p)][:11]
        self.assertEqual(len(illegal), 11)
        self.lobby.set_xi("p1", illegal)
        q = self.lobby.confirm("p1", HOST_TG)
        self.assertTrue(_alerted(q))
        self.assertIn("Wicket Keeper", q.answer.call_args.args[0])

    def test_three_confirmed_elevens_open_the_pitch_step(self):
        import handlers.threetc as tc
        for side, tg in (("p1", HOST_TG), ("p2", P2_TG), ("p3", P3_TG)):
            self.lobby.set_xi(side, self._legal_eleven(side))
            q = self.lobby.confirm(side, tg)
            self.assertFalse(_alerted(q), f"{side} confirm was refused")
        self.assertTrue(tc.xi_ready(self.lobby.draft))
        self.assertEqual(self.lobby.draft["phase"], tc.PHASE_PITCH)

    def test_the_pitch_then_ready_is_host_only(self):
        import handlers.threetc as tc
        for side, tg in (("p1", HOST_TG), ("p2", P2_TG), ("p3", P3_TG)):
            self.lobby.set_xi(side, self._legal_eleven(side))
            self.lobby.confirm(side, tg)
        pitch = tc.PITCH_TYPES[0]
        q = _query(f"tc_pitch_{self.lobby.did}_{pitch}", P2_TG)
        _run(tc.tc_pitch_callback(MagicMock(callback_query=q), self.lobby.ctx))
        self.assertTrue(_alerted(q))
        q = _query(f"tc_pitch_{self.lobby.did}_{pitch}", HOST_TG)
        _run(tc.tc_pitch_callback(MagicMock(callback_query=q), self.lobby.ctx))
        self.assertEqual(self.lobby.draft["pitch_type"], pitch)
        self.assertEqual(self.lobby.draft["phase"], tc.PHASE_READY)


# ════════════════════════════════════════════════════════════════════
# Own-squad mode — no picker; each captain brings their Playing XI
# ════════════════════════════════════════════════════════════════════

class RosterModeTests(unittest.TestCase):
    def setUp(self):
        self.lobby = _Lobby(self)
        self.lobby.join(P2_TG)
        self.lobby.join(P3_TG)

    def test_a_captain_without_eleven_blocks_own_squad_mode(self):
        import handlers.threetc as tc
        q = self.lobby.source(tc.SRC_ROSTER)
        self.assertTrue(_alerted(q))
        self.assertEqual(self.lobby.draft["phase"], tc.PHASE_SOURCE)
        # The alert names the captain who is short, not a generic failure.
        alert = q.answer.call_args.args[0]
        self.assertIn("cal", alert.lower())
        self.assertIn("10 players", alert)

    def test_own_squads_skip_the_picker_and_go_straight_to_the_pitch(self):
        import handlers.threetc as tc
        _top_up_roster(P3_TG)
        q = self.lobby.source(tc.SRC_ROSTER)
        self.assertFalse(_alerted(q), q.answer.call_args)
        self.assertEqual(self.lobby.draft["phase"], tc.PHASE_PITCH)
        self.assertTrue(tc.xi_ready(self.lobby.draft))
        self.assertIsNone(self.lobby.draft.get("p1_team"))

    def test_each_captain_brings_their_own_ordered_eleven(self):
        import handlers.threetc as tc
        _top_up_roster(P3_TG)
        self.lobby.source(tc.SRC_ROSTER)
        squads = self.lobby.draft["roster_xi"]
        self.assertEqual(set(squads), set(tc.SIDES))
        for side, tg in (("p1", HOST_TG), ("p2", P2_TG), ("p3", P3_TG)):
            xi = squads[side]
            self.assertEqual(len(xi), 11, side)
            # Each XI is that captain's own players, in roster order.
            self.assertTrue(all(p["name"].startswith(NAMES[tg]) for p in xi), side)
            self.assertEqual([p["name"] for p in xi],
                             sorted({p["name"] for p in xi},
                                    key=[q["name"] for q in xi].index))


# ════════════════════════════════════════════════════════════════════
# Cards — the format and the batting order must be on screen
# ════════════════════════════════════════════════════════════════════

class CardTests(unittest.TestCase):
    def test_the_lobby_card_states_the_length(self):
        lobby = _Lobby(self, overs=4)
        text = lobby.tc.lobby_text(lobby.draft)
        self.assertIn("4 overs each", text)
        self.assertIn("12 overs total", text)

    def test_the_ready_card_names_the_batting_order(self):
        """Franchise, captain and position, in the order they joined."""
        lobby = _Lobby(self).fill()
        text = lobby.tc.ready_text(lobby.draft)
        for position, (team, tg) in enumerate(
                zip(TEAMS, (HOST_TG, P2_TG, P3_TG)), start=1):
            self.assertIn(f"{position}. <b>{team}</b>", text)
            # Each line carries the captain's own Telegram mention.
            line = next(l for l in text.splitlines()
                        if l.startswith(f"{position}. "))
            self.assertIn(f"tg://user?id={tg}", line)
        self.assertLess(text.index(TEAMS[0]), text.index(TEAMS[1]))
        self.assertLess(text.index(TEAMS[1]), text.index(TEAMS[2]))
        # No toss: the card says so by naming the order outright.
        self.assertIn("Batting order", text)
        self.assertNotIn("toss", text.lower())


class LaunchGuardTests(unittest.TestCase):
    """Availability is re-checked when Start is tapped, not only at setup.

    Picking three XIs takes as long as three people take, and nothing is
    reserved for the draft while they do it: the busy guards read the
    ``matches`` table and a ``tc_draft_*`` is not in it. A captain who starts a
    /cipl game in the meantime would otherwise end up in two live matches, each
    blocking the other's commands.
    """

    def setUp(self):
        from database import get_session
        from models import Match
        session = get_session()
        try:
            session.query(Match).delete()
            session.commit()
        finally:
            session.close()

    @staticmethod
    def _ready_draft(ctx):
        """A draft parked at the ready step, as the pitch choice leaves it."""
        import handlers.threetc as tc
        from database import get_session
        from models import User

        session = get_session()
        try:
            ids = {tg: session.query(User)
                   .filter(User.telegram_id == tg).first().id
                   for tg in (HOST_TG, P2_TG, P3_TG)}
        finally:
            session.close()
        draft = {
            "draft_id": 515151, "chat_id": CHAT_ID, "overs": 6,
            "phase": tc.PHASE_READY, "squad_source": tc.SRC_ROSTER,
            "pitch_type": tc.PITCH_TYPES[0], "conditions": None,
            "league_key": None, "reserved": [], "turn": None,
            "xi_selections": {}, "setup_msg_ids": [],
            "roster_xi": {}, "roster_bench": {},
        }
        for side, tg in (("p1", HOST_TG), ("p2", P2_TG), ("p3", P3_TG)):
            draft[side] = {"user_id": ids[tg], "tg_id": tg, "name": NAMES[tg]}
            draft[f"{side}_team"] = f"{NAMES[tg]}'s XI"
        ctx.bot_data[tc._draft_key(draft["draft_id"])] = draft
        ctx.bot_data[tc._chat_key(CHAT_ID)] = draft["draft_id"]
        return draft, ids

    @staticmethod
    def _busy(user_id, chat_id):
        from database import get_session
        from models import Match
        session = get_session()
        try:
            session.add(Match(user1_id=user_id, user2_id=user_id,
                              status="playing", chat_id=chat_id))
            session.commit()
        finally:
            session.close()

    def _tap_start(self, ctx, draft):
        import handlers.threetc as tc
        q = _query(f"tc_start_{draft['draft_id']}", HOST_TG)
        q.message = _message()
        _run(tc.tc_start_callback(MagicMock(callback_query=q), ctx))
        said = " ".join(str(c.args[0])
                        for c in q.message.reply_text.call_args_list)
        return q, said

    @staticmethod
    def _match_count():
        from database import get_session
        from models import Match
        session = get_session()
        try:
            return session.query(Match).count()
        finally:
            session.close()

    def test_a_captain_who_joined_another_match_blocks_the_start(self):
        ctx = _context()
        draft, ids = self._ready_draft(ctx)
        self._busy(ids[P2_TG], -100888)      # Bo slipped into another game
        before = self._match_count()

        q, said = self._tap_start(ctx, draft)
        self.assertTrue(_alerted(q), "Start was accepted while a captain was busy")
        self.assertIn("Bo", said)
        self.assertIn("already in a match", said)
        self.assertEqual(self._match_count(), before,
                         "a second active match was created for a busy captain")
        # The draft survives, so they can finish that game and tap Start again.
        import handlers.threetc as tc
        self.assertEqual(draft["phase"], tc.PHASE_READY)

    def test_a_match_that_started_in_this_chat_blocks_the_start(self):
        ctx = _context()
        draft, _ids = self._ready_draft(ctx)
        from database import get_session
        from models import User
        session = get_session()
        try:
            outsider = session.query(User).filter(
                User.telegram_id == OUTSIDER_TG).first().id
        finally:
            session.close()
        self._busy(outsider, CHAT_ID)
        before = self._match_count()

        q, said = self._tap_start(ctx, draft)
        self.assertTrue(_alerted(q))
        self.assertEqual(self._match_count(), before)
        self.assertTrue(said.strip(), "the chat-busy reason was never given")

    def test_with_everyone_free_the_blocker_stands_aside(self):
        import handlers.threetc as tc
        ctx = _context()
        draft, _ids = self._ready_draft(ctx)
        self.assertIsNone(tc._launch_blocker(draft))


if __name__ == "__main__":
    unittest.main()


async def _both(first, second):
    """Run two handler coroutines concurrently on one loop, as PTB would.

    ``_run`` is ``asyncio.run``, so ``gather`` has to be called from inside the
    coroutine it starts rather than before it.
    """
    return await asyncio.gather(first, second)


def _slow_query(data, from_id):
    """A query whose ``answer`` actually yields to the event loop.

    ``AsyncMock`` returns without suspending, so a second tap could never
    interleave with the first in a test even where the live bot lets it: the
    real ``answer`` is a network call. One ``sleep(0)`` is the smallest faithful
    stand-in, and it is enough — a handler that mutates the draft after
    answering has handed the loop over by then.
    """
    q = _query(data, from_id)

    async def answer(*_a, **_k):
        q.answered.append((_a, _k))
        await asyncio.sleep(0)

    q.answered = []
    q.answer = answer
    return q


class DoubleTapTests(unittest.TestCase):
    """Two taps on one button must not get two turns.

    Telegram will happily deliver a double tap as two updates, and PTB runs
    them concurrently. Every mutation that decides *whose turn it is* therefore
    has to land before the handler's first await, or the second tap re-reads
    the old turn and acts on it.
    """

    def setUp(self):
        from database import get_session
        from models import Match
        session = get_session()
        try:
            session.query(Match).delete()
            session.commit()
        finally:
            session.close()

    def test_two_taps_on_the_franchise_picker_do_not_skip_the_next_captain(self):
        import handlers.threetc as tc

        lobby = _Lobby(self)
        lobby.join(P2_TG)
        lobby.join(P3_TG)
        lobby.source(tc.SRC_LEAGUE)
        draft = lobby.draft
        self.assertEqual(draft["turn"], "p1")
        teams = list(draft["teams"])

        q1 = _slow_query(lobby.team_data(teams[0]), HOST_TG)
        q2 = _slow_query(lobby.team_data(teams[1]), HOST_TG)
        _run(_both(
            tc.tc_team_callback(MagicMock(callback_query=q1), lobby.ctx),
            tc.tc_team_callback(MagicMock(callback_query=q2), lobby.ctx)))

        # One pick for the host, and the turn moved on exactly once. The old
        # order — answer, then advance — let the second tap overwrite the
        # franchise and advance a second time, so p2 never got to pick at all.
        self.assertEqual(draft["p1_team"], teams[0])
        self.assertIsNone(draft.get("p2_team"),
                          "the host's second tap picked for the next captain")
        self.assertEqual(draft["turn"], "p2",
                         "the turn skipped a captain on a double tap")

    def test_two_taps_on_start_do_not_launch_two_matches(self):
        import handlers.threetc as tc

        ctx = _context()
        draft, _ids = LaunchGuardTests._ready_draft(ctx)
        started = []

        async def fake_begin(_ctx, _draft, _message):
            started.append(_draft["draft_id"])

        # Patch the launch itself: this is about how many times Start gets
        # through, not about what it then builds.
        from handlers import threetc_play as play
        real = play.begin_threetc_match
        play.begin_threetc_match = fake_begin
        try:
            q1 = _slow_query(f"tc_start_{draft['draft_id']}", HOST_TG)
            q2 = _slow_query(f"tc_start_{draft['draft_id']}", HOST_TG)
            for q in (q1, q2):
                q.message = _message()
            _run(_both(
                tc.tc_start_callback(MagicMock(callback_query=q1), ctx),
                tc.tc_start_callback(MagicMock(callback_query=q2), ctx)))
        finally:
            play.begin_threetc_match = real

        self.assertEqual(len(started), 1,
                         f"Start ran {len(started)} times for one draft")
        self.assertEqual(draft["phase"], tc.PHASE_DONE)

    def test_a_blocked_start_hands_the_draft_back(self):
        """Claiming the draft before the availability check must not strand it:
        a captain who is busy has to be able to finish and tap Start again."""
        import handlers.threetc as tc

        ctx = _context()
        draft, ids = LaunchGuardTests._ready_draft(ctx)
        LaunchGuardTests._busy(ids[P2_TG], -100999)

        q = _slow_query(f"tc_start_{draft['draft_id']}", HOST_TG)
        q.message = _message()
        _run(tc.tc_start_callback(MagicMock(callback_query=q), ctx))

        self.assertEqual(draft["phase"], tc.PHASE_READY)
        said = " ".join(str(c.args[0])
                        for c in q.message.reply_text.call_args_list)
        self.assertIn("already in a match", said)


class LaunchFailureTests(unittest.TestCase):
    """PHASE_DONE is a claim, not a conclusion.

    Claiming the draft before the availability check is what stops a double tap
    launching twice — but a draft left claimed with no match behind it is beyond
    rescue: Start is refused ("that step is already done"), so is Cancel, and
    the expiry job skips it, so the lobby sits in the chat for ever. Everything
    between the claim and a successful launch therefore has to hand the draft
    back, including the two calls that are easy to forget: the threaded
    availability read and ``query.answer`` itself.
    """

    def setUp(self):
        from database import get_session
        from models import Match
        session = get_session()
        try:
            session.query(Match).delete()
            session.commit()
        finally:
            session.close()

    def _tap(self, ctx, draft, *, answer_raises=False, blocker_raises=False,
             launch_raises=False):
        import handlers.threetc as tc
        from handlers import threetc_play

        q = _slow_query(f"tc_start_{draft['draft_id']}", HOST_TG)
        q.message = _message()
        if answer_raises:
            async def boom(*_a, **_k):
                raise RuntimeError("answerCallbackQuery timed out")
            q.answer = boom

        real_blocker = tc._launch_blocker
        real_begin = threetc_play.begin_threetc_match
        if blocker_raises:
            def blocker_boom(_draft):
                raise RuntimeError("db down")
            tc._launch_blocker = blocker_boom
        if launch_raises:
            async def begin_boom(*_a, **_k):
                raise RuntimeError("launch failed")
            threetc_play.begin_threetc_match = begin_boom
        try:
            _run(tc.tc_start_callback(MagicMock(callback_query=q), ctx))
        finally:
            tc._launch_blocker = real_blocker
            threetc_play.begin_threetc_match = real_begin
        return q

    def test_a_failed_answer_does_not_strand_the_draft(self):
        import handlers.threetc as tc

        ctx = _context()
        draft, _ids = LaunchGuardTests._ready_draft(ctx)
        self._tap(ctx, draft, answer_raises=True)
        self.assertEqual(draft["phase"], tc.PHASE_READY,
                         "the draft was left claimed after a failed answer")

    def test_a_failed_availability_check_does_not_strand_the_draft(self):
        import handlers.threetc as tc

        ctx = _context()
        draft, _ids = LaunchGuardTests._ready_draft(ctx)
        self._tap(ctx, draft, blocker_raises=True)
        self.assertEqual(draft["phase"], tc.PHASE_READY)

    def test_a_failed_launch_still_hands_the_draft_back(self):
        """Already covered by the caller's except; pinned here so the finally
        that now owns it cannot regress."""
        import handlers.threetc as tc

        ctx = _context()
        draft, _ids = LaunchGuardTests._ready_draft(ctx)
        q = self._tap(ctx, draft, launch_raises=True)
        self.assertEqual(draft["phase"], tc.PHASE_READY)
        said = " ".join(str(c.args[0])
                        for c in q.message.reply_text.call_args_list)
        self.assertIn("could not be started", said)

    def test_a_successful_launch_keeps_the_draft_claimed(self):
        """The other half: a launch that worked must NOT be handed back, or a
        second tap would start a second match."""
        import handlers.threetc as tc
        from handlers import threetc_play

        ctx = _context()
        draft, _ids = LaunchGuardTests._ready_draft(ctx)
        started = []

        async def fake_begin(_ctx, _draft, _message):
            started.append(_draft["draft_id"])

        real = threetc_play.begin_threetc_match
        threetc_play.begin_threetc_match = fake_begin
        try:
            q = _slow_query(f"tc_start_{draft['draft_id']}", HOST_TG)
            q.message = _message()
            _run(tc.tc_start_callback(MagicMock(callback_query=q), ctx))
        finally:
            threetc_play.begin_threetc_match = real
        self.assertEqual(started, [draft["draft_id"]])
        self.assertEqual(draft["phase"], tc.PHASE_DONE)


class _Job:
    """The slice of a PTB job the expiry code touches."""

    def __init__(self, queue, callback, data, name):
        self.queue, self.callback, self.data, self.name = queue, callback, data, name
        self.removed = False

    def schedule_removal(self):
        self.removed = True
        self.queue.jobs = [j for j in self.queue.jobs if j is not self]


class _JobQueue:
    def __init__(self):
        self.jobs = []
        self.scheduled = []

    def run_once(self, callback, _when, name=None, data=None):
        job = _Job(self, callback, data, name)
        self.jobs.append(job)
        self.scheduled.append(name)
        return job

    def get_jobs_by_name(self, name):
        return tuple(j for j in self.jobs if j.name == name)


class DraftExpiryTests(unittest.TestCase):
    """An expiry that fires mid-launch is spent, and the launch may still fail.

    ``_expire_draft`` deliberately returns without freeing anything while the
    draft is PHASE_DONE — expiring a draft whose match is being created would
    pull the lobby out from under it. But the job is one-shot, so if the launch
    then fails and hands the draft back to PHASE_READY, nothing is left to free
    it: ``active_draft_in_chat`` keeps refusing /3tc for the life of the
    process. Every failure path therefore re-arms the job, and arming is
    idempotent so repeated Start taps cannot stack jobs up.
    """

    def _draft(self):
        ctx = _context()
        ctx.job_queue = _JobQueue()
        draft, _ids = LaunchGuardTests._ready_draft(ctx)
        import handlers.threetc as tc
        tc._arm_expiry(ctx, draft)          # as /3tc does when it posts the card
        return ctx, draft

    @staticmethod
    def _fire(ctx, job):
        """Run the job as PTB would — and then drop it, because run_once is
        one-shot: this is the whole point. A spent job cannot free anything
        later, so the queue must be empty afterwards or the test proves
        nothing."""
        job_ctx = MagicMock()
        job_ctx.job = job
        job_ctx.bot_data = ctx.bot_data
        job_ctx.bot = ctx.bot
        import handlers.threetc as tc
        try:
            _run(tc._expire_draft(job_ctx))
        finally:
            ctx.job_queue.jobs = [j for j in ctx.job_queue.jobs if j is not job]

    def test_an_expiry_spent_during_a_failed_launch_is_rearmed(self):
        import handlers.threetc as tc

        ctx, draft = self._draft()
        name = f"tc_draft_{draft['draft_id']}"
        armed = ctx.job_queue.get_jobs_by_name(name)[0]

        # The job fires while the launch holds the draft — it returns untouched.
        draft["phase"] = tc.PHASE_DONE
        self._fire(ctx, armed)
        self.assertIn(tc._chat_key(draft["chat_id"]), ctx.bot_data,
                      "expiry freed a draft that was mid-launch")

        # …and then the launch fails.
        draft["phase"] = tc.PHASE_READY
        LaunchFailureTests._tap(self, ctx, draft, launch_raises=True)

        fresh = ctx.job_queue.get_jobs_by_name(name)
        self.assertEqual(len(fresh), 1, f"expiry not re-armed: {ctx.job_queue.scheduled}")
        # And it works: the draft and its chat lock go when the new job fires.
        self._fire(ctx, fresh[0])
        self.assertNotIn(tc._chat_key(draft["chat_id"]), ctx.bot_data,
                         "the chat stayed locked to an abandoned draft")
        self.assertNotIn(tc._draft_key(draft["draft_id"]), ctx.bot_data)

    def test_repeated_failures_do_not_stack_expiry_jobs(self):
        import handlers.threetc as tc

        ctx, draft = self._draft()
        name = f"tc_draft_{draft['draft_id']}"
        for _ in range(3):
            draft["phase"] = tc.PHASE_READY
            LaunchFailureTests._tap(self, ctx, draft, launch_raises=True)
        # Each failure armed one (1 from /3tc + 3 retries)…
        self.assertEqual(len(ctx.job_queue.scheduled), 4,
                         f"a failed Start did not re-arm expiry: {ctx.job_queue.scheduled}")
        # …but only the newest is live.
        self.assertEqual(len(ctx.job_queue.get_jobs_by_name(name)), 1,
                         f"jobs piled up: {ctx.job_queue.scheduled}")

    def test_a_successful_launch_leaves_no_expiry_behind(self):
        """The draft is released on launch, so a surviving job is harmless —
        but it must not resurrect a message about an expired setup."""
        import handlers.threetc as tc
        from handlers import threetc_play

        ctx, draft = self._draft()
        async def fake_begin(*_a, **_k):
            pass
        real = threetc_play.begin_threetc_match
        threetc_play.begin_threetc_match = fake_begin
        try:
            q = _slow_query(f"tc_start_{draft['draft_id']}", HOST_TG)
            q.message = _message()
            _run(tc.tc_start_callback(MagicMock(callback_query=q), ctx))
        finally:
            threetc_play.begin_threetc_match = real

        self.assertEqual(draft["phase"], tc.PHASE_DONE)
        for job in ctx.job_queue.get_jobs_by_name(f"tc_draft_{draft['draft_id']}"):
            before = len(ctx.bot.sent)
            self._fire(ctx, job)
            self.assertEqual(len(ctx.bot.sent), before,
                             "a spent expiry announced an expiry anyway")
