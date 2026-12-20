"""The 3-Team Cricket play loop: actor routing, the pick chain, and the result.

The risk this mode carries is **who may tap what**. Two-sided cricket has one
bowling captain; 3TC has two, alternating overs, so the bowler and the bowling
approach belong to whichever of the pair is bowling *this* over while the
batting approach stays with the batting captain throughout. That routing is
pinned here by driving ``handlers.threetc_play.submit_pick`` with fake callback
queries from all three captains, over by over, to a finished match.

Runs against a throwaway sqlite database (the ``tests/test_ciplbot_team_pick.py``
pattern) because the launch writes a real ``Match`` row and the result reads it
back.
"""

import asyncio
import contextlib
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
                 "handlers.challenge", "handlers.match", "handlers.cipl_play",
                 "handlers.threetc", "handlers.threetc_play",
                 "services.post_match", "services.ranked_service",
                 "services.season_service", "services.threetc_scorecard",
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

TGS = (8101, 8102, 8103)
NAMES = {8101: "Ana", 8102: "Bo", 8103: "Cal"}
CHAT_ID = -100555
OVERS = 2          # two overs each keeps a full three-innings drive quick


def setUpModule():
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
    import models  # noqa: F401
    import models_events  # noqa: F401

    _ENGINE = engine
    Base.metadata.create_all(bind=engine)

    global _LOOP
    _LOOP = asyncio.new_event_loop()
    asyncio.set_event_loop(_LOOP)

    from database import get_session
    from models import User
    session = get_session()
    try:
        for tg, label in NAMES.items():
            session.add(User(telegram_id=tg, first_name=label,
                             username=label.lower()))
        session.commit()
    finally:
        session.close()


def tearDownModule():
    global _LOOP
    if _LOOP is not None:
        # Drop anything the handlers scheduled and never awaited, so the loop
        # closes cleanly instead of warning.
        for task in asyncio.all_tasks(_LOOP):
            task.cancel()
        _LOOP.close()
        _LOOP = None
    asyncio.set_event_loop(None)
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


# ════════════════════════════════════════════════════════════════════
# Fakes
# ════════════════════════════════════════════════════════════════════

def _mk_xi(prefix, base_rid):
    """Eleven engine player dicts: five batters, two all-rounders, four bowlers."""
    cats = ["Batsman"] * 5 + ["All-rounder"] * 2 + ["Bowler"] * 4
    return [{
        "roster_id": base_rid + i, "player_id": None, "name": f"{prefix}{i + 1}",
        "rating": 72, "bat_rating": 78 if i < 7 else 42,
        "bowl_rating": 78 if i >= 6 else 34,
        "card_rating": 72, "card_bat_rating": 78, "card_bowl_rating": 78,
        "category": cats[i], "is_overseas": False,
        "bowl_style": "Fast" if i >= 7 else ("Off Spin" if i == 6 else ""),
        "bowl_hand": "Right", "bat_hand": "Right",
    } for i in range(11)]


def _query(data, from_id):
    q = MagicMock()
    q.data = data
    q.from_user.id = from_id
    q.from_user.username = NAMES.get(from_id, "x").lower()
    q.from_user.first_name = NAMES.get(from_id, "X")
    q.answer = AsyncMock()
    q.edit_message_text = AsyncMock()
    q.edit_message_reply_markup = AsyncMock()
    q.message = MagicMock()
    q.message.message_id = 1
    q.message.reply_text = AsyncMock(return_value=MagicMock(message_id=2))
    return q


class _Bot:
    """Just enough Telegram to let the play loop post its cards."""

    def __init__(self):
        self.sent = []
        self.photos = []
        self.to = []            # the chat each send_message went to
        self._next_id = 100
        # PTB reads bot.defaults when parsing a Message; the catch-all below
        # would otherwise hand it a function and break the rich-message path.
        self.defaults = None

    async def send_photo(self, chat_id, photo, **kwargs):
        self.photos.append(photo if isinstance(photo, str) else photo.getvalue())
        return MagicMock(photo=[MagicMock(file_id=f"photo-{len(self.photos)}")])

    async def send_message(self, chat_id, text, **kwargs):
        self._next_id += 1
        self.sent.append(text)
        self.to.append(chat_id)
        return MagicMock(message_id=self._next_id)

    async def edit_message_text(self, text, **kwargs):
        self.sent.append(text)
        return MagicMock(message_id=kwargs.get("message_id") or 1)

    async def delete_message(self, *args, **kwargs):
        return True

    async def edit_message_reply_markup(self, *args, **kwargs):
        return True

    async def pin_chat_message(self, *args, **kwargs):
        return True

    def __getattr__(self, _name):
        async def _anything(*args, **kwargs):
            return MagicMock(message_id=1)
        return _anything


def _context():
    ctx = MagicMock()
    ctx.bot = _Bot()
    ctx.bot_data = {}
    ctx.job_queue = None
    ctx.args = []
    return ctx


def _alerted(q):
    return bool(q.answer.call_args and q.answer.call_args.kwargs.get("show_alert"))


# ── One event loop for the whole module ─────────────────────────────
# NOT asyncio.run() per call. ``match_state_store`` keeps a process-global
# ``asyncio.Lock`` per match, and the play loop takes it on every pick; a lock
# touched from one loop and then awaited from a fresh one can wait on a future
# nothing will ever resolve, which deadlocks the suite (seen: both the main
# thread and the executor idle, no progress). The real bot runs every handler
# on a single loop, so the tests do too.
_LOOP = None


def _run(coro):
    return _LOOP.run_until_complete(coro)


def _draft(overs=OVERS):
    """A finished own-squad draft, the shape ``tc_start_callback`` hands over."""
    from database import get_session
    from models import User

    session = get_session()
    try:
        ids = {tg: session.query(User)
               .filter(User.telegram_id == tg).first().id for tg in TGS}
    finally:
        session.close()
    draft = {
        "draft_id": 424242, "chat_id": CHAT_ID, "overs": overs,
        "squad_source": "roster", "pitch_type": "Hard", "conditions": None,
        "setup_msg_ids": [], "xi_selections": {},
        "roster_xi": {}, "roster_bench": {},
        # Pinned so a full-match drive gives the same scores every run; the
        # engine is reproducible from its seed (see services/threetc_match.py).
        "rng_seed": 20200718,       # the date of the first professional 3TC
    }
    for side, tg, prefix, base in zip(("p1", "p2", "p3"), TGS,
                                      ("A", "B", "C"), (100, 200, 300)):
        draft[side] = {"user_id": ids[tg], "tg_id": tg, "name": NAMES[tg]}
        draft[f"{side}_team"] = f"{NAMES[tg]}'s XI"
        draft["roster_xi"][side] = _mk_xi(prefix, base)
        draft["roster_bench"][side] = []
    return draft


# ════════════════════════════════════════════════════════════════════
# A driver that plays a real match through the callbacks
# ════════════════════════════════════════════════════════════════════

class _Match:
    """Launches a 3TC match and taps through it as the three captains would."""

    def __init__(self, test=None, overs=OVERS, *, classic=False):
        from handlers import threetc_play as play
        self.test = test
        self.play = play
        self.ctx = _context()
        self.draft = _draft(12 if classic else overs)
        if classic:
            self.draft["classic"] = True
            for side, players in self.draft["roster_xi"].items():
                self.draft["xi_selections"][side] = dict(
                    confirmed=True, player_ids=[p["roster_id"] for p in players[-8:]])
        _run(play.begin_threetc_match(self.ctx, self.draft, MagicMock()))
        self.mid = self._find_match_id()
        # The last state seen while the match was live. A finished match clears
        # its saved state (``cleanup_state``), so this is how a test reads the
        # final figures afterwards.
        self.last_state = self.state

    def _find_match_id(self):
        from database import get_session
        from models import Match
        session = get_session()
        try:
            row = (session.query(Match)
                   .filter(Match.chat_id == CHAT_ID)
                   .order_by(Match.id.desc()).first())
            assert row is not None, "no match row was written"
            return int(row.id)
        finally:
            session.close()

    # ── reading the live state ──────────────────────────────────────
    @property
    def state(self):
        live = _run(self.play.cp._gs(self.ctx, self.mid))
        if live is not None:
            self.last_state = live
        return live

    @property
    def view(self):
        return self.state["view"]

    def action(self):
        return self.state.get("next_action")

    def bowl_tg(self):
        from services import threetc_match as T
        return T.bowling_captain_tg(self.state)

    def bat_tg(self):
        from services import threetc_match as T
        return T.batting_captain_tg(self.state)

    def other_tgs(self, tg):
        return [t for t in TGS if t != tg]

    # ── tapping ─────────────────────────────────────────────────────
    def tap(self, action, value, tg_id):
        q = _query(f"tcp_{action}_{self.mid}_{value}", tg_id)
        _run(self.play.submit_pick(MagicMock(callback_query=q), self.ctx))
        return q

    def next_innings(self, tg_id):
        period = self.state["current_innings"] if self.draft.get("classic") else 0
        q = _query(f"tcp_next_{self.mid}_{period}", tg_id)
        _run(self.play.next_innings_callback(
            MagicMock(callback_query=q), self.ctx))
        return q

    def first_eligible_bowler(self):
        from services import cipl_match as cm
        return cm.eligible_bowlers(self.view)[0]["roster_id"]

    def play_over(self):
        """One complete over, each pick by the captain entitled to make it."""
        bowl, bat = self.bowl_tg(), self.bat_tg()
        self.tap("bowler", self.first_eligible_bowler(), bowl)
        self.tap("bowlapp", 0, bowl)
        self.tap("batapp", 0, bat)

    def play_to_the_end(self, limit=60):
        """Play every over of all three innings, crossing the breaks.

        Returns the final state. A completed match has had its saved state
        cleared, so the answer is the last snapshot seen, not a fresh read.
        """
        from services import threetc_match as T
        for _ in range(limit):
            state = self.state
            if state is None or T.is_completed(state):
                return self.last_state
            if state.get("view") is None:
                nxt = T.current_bat_idx(state)
                self.next_innings(state["teams"][nxt]["user_tg"])
                continue
            self.play_over()
        raise AssertionError("the 3TC match did not finish")


# ════════════════════════════════════════════════════════════════════
# Launch
# ════════════════════════════════════════════════════════════════════

class LaunchTests(unittest.TestCase):
    def test_the_match_row_carries_all_three_captains(self):
        from database import get_session
        from models import Match
        from services.match_outcome import TYPE_THREETC

        match = _Match(self)
        session = get_session()
        try:
            row = session.get(Match, match.mid)
            self.assertEqual(row.match_type, TYPE_THREETC)
            self.assertEqual(row.overs, OVERS)
            self.assertEqual(row.chat_id, CHAT_ID)
            for column in ("user1_id", "user2_id", "user3_id"):
                self.assertIsNotNone(getattr(row, column), column)
            self.assertEqual(
                len({row.user1_id, row.user2_id, row.user3_id}), 3)
        finally:
            session.close()

    def test_the_first_innings_opens_with_a_bowler_pick(self):
        from services.match_state_store import A_PICK_CIPL_BOWLER
        match = _Match(self)
        self.assertEqual(match.action(), A_PICK_CIPL_BOWLER)
        self.assertIsNotNone(match.view)

    def test_pick_order_is_the_batting_order(self):
        match = _Match(self)
        state = match.state
        self.assertEqual(state["bat_order"], [0, 1, 2])
        self.assertEqual([t["user_tg"] for t in state["teams"]], list(TGS))
        # p1 bats first, so p1's captain owns the batting approach right away.
        self.assertEqual(match.bat_tg(), TGS[0])

    def test_the_mode_keeps_the_challenge_league_machinery_away(self):
        match = _Match(self)
        state = match.state
        self.assertTrue(match.play.is_threetc_state(state))
        self.assertFalse(match.play.cp.is_cipl_state(state))

    def test_every_prompt_names_the_captain_it_is_waiting_on(self):
        """The reused cipl_play renderers read mentions off the *view*, which
        the engine rebuilds each innings — so a missing name table would make
        every card address a nameless "Player"."""
        match = _Match(self)
        bowl, bat = match.bowl_tg(), match.bat_tg()
        sent = lambda: "\n".join(match.ctx.bot.sent)

        self.assertIn(f"tg://user?id={bowl}", sent())      # bowler picker
        before = len(match.ctx.bot.sent)
        match.tap("bowler", match.first_eligible_bowler(), bowl)
        bowl_card = "\n".join(match.ctx.bot.sent[before:])
        self.assertIn(f"tg://user?id={bowl}", bowl_card)   # bowling approach
        before = len(match.ctx.bot.sent)
        match.tap("bowlapp", 0, bowl)
        bat_card = "\n".join(match.ctx.bot.sent[before:])
        self.assertIn(f"tg://user?id={bat}", bat_card)     # batting approach
        self.assertNotIn(">Player<", sent())
        for tg in TGS:
            self.assertNotIn(f'id={tg}">Player', sent())

    def test_the_announcement_names_the_batting_order(self):
        match = _Match(self)
        card = next(t for t in match.ctx.bot.sent if "3-TEAM CRICKET" in t)
        for position, tg in enumerate(TGS, start=1):
            self.assertIn(f"{position}. ", card)
            self.assertIn(f"tg://user?id={tg}", card)


# ════════════════════════════════════════════════════════════════════
# Who may tap what
# ════════════════════════════════════════════════════════════════════

class ActorRoutingTests(unittest.TestCase):
    def setUp(self):
        self.match = _Match(self)

    def test_only_the_bowling_captain_picks_the_bowler(self):
        from services.match_state_store import A_PICK_CIPL_BOWLER
        rid = self.match.first_eligible_bowler()
        for intruder in self.match.other_tgs(self.match.bowl_tg()):
            q = self.match.tap("bowler", rid, intruder)
            self.assertTrue(_alerted(q), intruder)
        self.assertEqual(self.match.action(), A_PICK_CIPL_BOWLER)
        q = self.match.tap("bowler", rid, self.match.bowl_tg())
        self.assertFalse(_alerted(q))

    def test_the_batting_captain_cannot_pick_the_bowling_approach(self):
        from services.match_state_store import A_PICK_BOWL_APPROACH
        bowl = self.match.bowl_tg()
        self.match.tap("bowler", self.match.first_eligible_bowler(), bowl)
        self.assertEqual(self.match.action(), A_PICK_BOWL_APPROACH)
        q = self.match.tap("bowlapp", 0, self.match.bat_tg())
        self.assertTrue(_alerted(q))
        self.assertEqual(self.match.action(), A_PICK_BOWL_APPROACH)

    def test_only_the_batting_captain_picks_the_batting_approach(self):
        from services.match_state_store import A_PICK_BAT_APPROACH
        bowl = self.match.bowl_tg()
        self.match.tap("bowler", self.match.first_eligible_bowler(), bowl)
        self.match.tap("bowlapp", 0, bowl)
        self.assertEqual(self.match.action(), A_PICK_BAT_APPROACH)
        for intruder in self.match.other_tgs(self.match.bat_tg()):
            q = self.match.tap("batapp", 0, intruder)
            self.assertTrue(_alerted(q), intruder)
        self.assertEqual(self.match.action(), A_PICK_BAT_APPROACH)

    def test_a_refusal_names_whose_turn_it_is(self):
        alert = self.match.tap(
            "bowler", self.match.first_eligible_bowler(),
            self.match.bat_tg()).answer.call_args.args[0]
        self.assertIn("bowling this over", alert)

    def test_the_third_captain_is_idle_while_the_other_two_play(self):
        """The team that is neither batting nor bowling this over taps nothing."""
        idle = [t for t in TGS
                if t not in (self.match.bat_tg(), self.match.bowl_tg())]
        self.assertEqual(len(idle), 1)
        rid = self.match.first_eligible_bowler()
        for action, value in (("bowler", rid), ("bowlapp", 0), ("batapp", 0)):
            q = self.match.tap(action, value, idle[0])
            self.assertTrue(_alerted(q), action)

    def test_a_pick_out_of_sequence_is_refused(self):
        # The batting approach cannot come before a bowler is named.
        q = self.match.tap("batapp", 0, self.match.bat_tg())
        self.assertTrue(_alerted(q))

    def test_an_ineligible_bowler_is_refused(self):
        bowl = self.match.bowl_tg()
        q = self.match.tap("bowler", 999999, bowl)
        self.assertTrue(_alerted(q))
        self.assertIn("eligible", q.answer.call_args.args[0])

    def test_a_malformed_button_is_refused(self):
        q = _query("tcp_bowler_nonsense", self.match.bowl_tg())
        _run(self.match.play.submit_pick(
            MagicMock(callback_query=q), self.match.ctx))
        self.assertTrue(_alerted(q))


# ════════════════════════════════════════════════════════════════════
# The over, the alternation and the breaks
# ════════════════════════════════════════════════════════════════════

class OverLoopTests(unittest.TestCase):
    def test_one_over_advances_the_pick_chain_and_the_over_count(self):
        from services.match_state_store import A_PICK_CIPL_BOWLER
        match = _Match(self)
        before = match.view["current_over"]
        match.play_over()
        state = match.state
        if state.get("view") is not None:     # not an innings of one over
            self.assertEqual(state["view"]["current_over"], before + 1)
            self.assertEqual(state["next_action"], A_PICK_CIPL_BOWLER)

    def test_the_two_bowling_teams_alternate_and_never_bowl_to_themselves(self):
        from services import threetc_match as T
        match = _Match(self, overs=3)
        seen = []
        for _ in range(60):
            state = match.state
            if state is None or T.is_completed(state):
                break
            if state.get("view") is None:
                nxt = T.current_bat_idx(state)
                match.next_innings(state["teams"][nxt]["user_tg"])
                continue
            view = state["view"]
            bat_idx = view["threetc"]["bat_idx"]
            bowl_idx = view["threetc"]["bowl_now"]
            seen.append((bat_idx, view["current_over"], bowl_idx))
            self.assertNotEqual(bat_idx, bowl_idx,
                                "a team bowled to its own batting")
            self.assertEqual(
                bowl_idx,
                T.bowling_team_for_over(view["threetc"]["pair"],
                                        view["current_over"]))
            match.play_over()
        self.assertTrue(seen)
        # Every innings counts its overs 1, 2, 3 … with none skipped. Capped at
        # the scheduled three rather than fixed at three, because a side bowled
        # out early ends its innings short — rare at this squad strength, but
        # legal, and not what this test is about.
        for bat_idx in range(3):
            overs = [o for (b, o, _) in seen if b == bat_idx]
            self.assertTrue(overs, bat_idx)
            self.assertEqual(overs, list(range(1, len(overs) + 1)), bat_idx)
            self.assertLessEqual(len(overs), 3, bat_idx)
        # And the share is what the format promises: the first team of the pair
        # bowls the odd overs, the second the even ones.
        for bat_idx, over_no, bowl_idx in seen:
            pair = T.bowl_pair_for(bat_idx)
            self.assertEqual(bowl_idx, pair[(over_no - 1) % 2])

    def test_the_innings_break_hands_over_to_the_next_batting_captain(self):
        from services import threetc_match as T
        match = _Match(self)
        for _ in range(OVERS):
            match.play_over()
        state = match.state
        self.assertIsNone(state.get("view"), "the innings did not close")
        self.assertEqual(state["next_action"], T.A_INNINGS_BREAK)
        # The first team's line is recorded; the next team is named.
        self.assertTrue(state["teams"][0]["batted"])
        self.assertEqual(T.current_bat_idx(state), 1)
        break_card = next(t for t in match.ctx.bot.sent if "BREAK" in t)
        self.assertIn("bat next", break_card)

    def test_only_the_next_batting_captain_starts_the_next_innings(self):
        match = _Match(self)
        for _ in range(OVERS):
            match.play_over()
        for intruder in (TGS[0], TGS[2]):
            q = match.next_innings(intruder)
            self.assertTrue(_alerted(q), intruder)
        self.assertIsNone(match.state.get("view"))
        q = match.next_innings(TGS[1])
        self.assertFalse(_alerted(q))
        self.assertIsNotNone(match.state["view"])
        self.assertEqual(match.bat_tg(), TGS[1])

    def test_the_innings_closing_over_still_gets_its_recap(self):
        """The over that ends an innings clears the view, so its card has to be
        rendered from the archive — otherwise the most interesting over of the
        innings is the one nobody sees."""
        match = _Match(self)
        before = len(match.ctx.bot.sent)
        for _ in range(OVERS):
            match.play_over()
        posted = match.ctx.bot.sent[before:]
        self.assertIsNone(match.state.get("view"), "the innings did not close")
        # Exactly one recap per over bowled. A recap is an over card ("End of
        # Over …") carrying the running 3TC scoreboard. The decision cards now
        # lead with a compact standings strip that also names the teams "yet to
        # bat", so the "End of Over" header is what tells a recap from a picker.
        recaps = [t for t in posted if "End of Over" in t and "yet to bat" in t]
        self.assertEqual(len(recaps), OVERS, recaps)

    def test_the_over_card_does_not_offer_an_impact_player(self):
        """3TC has no Impact Player — no engine support for a third side, and
        the cipl_imp* callbacks are not registered — so the Challenge League
        card's offer of one must not reach a 3TC chat."""
        match = _Match(self)
        before = len(match.ctx.bot.sent)
        match.play_over()
        posted = "\n".join(match.ctx.bot.sent[before:])
        self.assertIn("End of Over", posted, "no over card was posted")
        self.assertNotIn("Impact Player", posted)

    def test_a_pick_during_the_break_is_refused(self):
        match = _Match(self)
        for _ in range(OVERS):
            match.play_over()
        q = match.tap("bowler", 101, TGS[1])
        self.assertTrue(_alerted(q))


# ════════════════════════════════════════════════════════════════════
# A full match, start to result
# ════════════════════════════════════════════════════════════════════

class FullMatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.match = _Match(overs=OVERS)
        cls.final = cls.match.play_to_the_end()

    def test_all_three_teams_batted_once(self):
        for team in self.final["teams"]:
            self.assertTrue(team["batted"], team["name"])
            self.assertEqual(team["bat_overs"], f"{OVERS}.0")

    def test_the_match_completed_with_standings(self):
        from services.match_state_store import A_COMPLETED
        self.assertEqual(self.final["status"], "completed")
        self.assertEqual(self.final["next_action"], A_COMPLETED)
        self.assertEqual(sorted(self.final["standings"]), [0, 1, 2])

    def test_the_winner_is_the_team_with_most_runs(self):
        runs = [t["bat_runs"] for t in self.final["teams"]]
        best = max(runs)
        self.assertEqual(runs.count(best), 1,
                         "the pinned seed should not produce a tie on runs")
        self.assertEqual(self.final["winner_team_idx"], runs.index(best))
        # And the standings rank every team by that order.
        self.assertEqual(self.final["standings"][0], runs.index(best))

    def test_the_result_card_ranks_every_team(self):
        import html as _html
        card = self.match.play.result_card(self.final)
        # The seed produces 18/0, 10/0 and 10/0. Share second place.
        self.assertEqual(card.count("🥇"), 1)
        self.assertEqual(card.count("🥈"), 2)
        self.assertNotIn("🥉", card)
        for team in self.final["teams"]:
            # The card is HTML, so a name with an apostrophe arrives escaped.
            self.assertIn(_html.escape(team["name"]), card)
            self.assertIn(f"{team['bat_runs']}/{team['bat_wickets']}", card)
        self.assertIn("Unranked", card)
        # Best first: the gold line is the top of the standings.
        top = self.final["teams"][(self.final["standings"])[0]]
        self.assertIn(f"🥇 <b>{_html.escape(top['name'])}</b>", card)

    def test_innings_and_podium_survive_cleanup_with_both_bowling_teams(self):
        from services import scorecard_delivery as sd
        from database import get_session
        from models import Match
        cards = sd.load_cards(self.match.mid)
        self.assertEqual([c["innings"] for c in cards], [1, 2, 3, 0])
        self.assertEqual([c["file_id"] for c in cards], [f"photo-{i}" for i in range(1, 5)])
        self.assertEqual(len(self.match.ctx.bot.photos), 4)
        for card, photo in zip(cards, self.match.ctx.bot.photos):
            self.assertTrue(photo.startswith(b"\x89PNG"))
            self.assertTrue(sd.render_card(card["card_type"], card["payload"]).startswith(b"\x89PNG"))
        for card in cards[:3]:
            inn = card["payload"]
            self.assertEqual(sum(r["runs"] for r in inn["batting"]) + inn["extras"], inn["runs"])
            self.assertEqual({group["idx"] for group in inn["bowling"]}, {0, 1, 2} - {inn["idx"]})
            self.assertEqual(sum(r["balls"] for g in inn["bowling"] for r in g["rows"]), inn["balls"])
        summary = cards[-1]["payload"]
        self.assertEqual([t["place"] for t in summary["teams"]], [1, 2, 2])
        for team in summary["teams"]:
            self.assertEqual(team["bowl"]["balls"], 12)
        with get_session() as session:
            third = session.get(Match, self.match.mid).user3_id
            self.assertEqual(sd.latest_match_id_for_user(third, session), self.match.mid)

    def test_captain_labels_use_one_at_sign_and_escape_html(self):
        names = {"user_names": {"1": "@ana", "2": "A&B"}}
        self.assertIn(">@ana</a>", self.match.play._mention(names, 1))
        self.assertIn(">@A&amp;B</a>", self.match.play._mention(names, 2))

    def test_a_3tc_archive_cannot_be_imported_as_a_duel(self):
        from database import get_session
        from services import scorecard_import as importer
        with get_session() as session:
            with self.assertRaisesRegex(importer.ScorecardError, "three-team"):
                importer.card_text_for_match(session, self.match.mid)

    def test_partial_3tc_does_not_invent_a_duel_summary(self):
        from services import scorecard_delivery as sd
        cards = sd.load_cards(self.match.mid)[:2]
        with patch.object(sd, "derive_summary_payload") as derive:
            self.assertEqual(sd.ensure_summary_card(self.match.mid, cards), cards)
            derive.assert_not_called()

    def test_render_failure_falls_back_to_text_and_cards_can_be_rebuilt(self):
        from services import scorecard_delivery as sd
        game = _Match(overs=1)
        with patch.object(sd, "render_card", return_value=None):
            game.play_to_the_end()
        self.assertEqual(game.ctx.bot.photos, [])
        self.assertIn("Extras ", " ".join(game.ctx.bot.sent))
        self.assertIn("3TC · Match Summary", " ".join(game.ctx.bot.sent))
        cards = sd.load_cards(game.mid)
        self.assertEqual(len(cards), 4)
        self.assertTrue(all(not c["delivered"] for c in cards))
        self.assertEqual(_run(sd.deliver_cards(game.ctx.bot, CHAT_ID, cards)), 4)

    def test_the_match_row_records_the_winner_and_how_it_ended(self):
        from database import get_session
        from models import Match, User
        from services.match_outcome import END_COMPLETED

        session = get_session()
        try:
            row = session.get(Match, self.match.mid)
            self.assertEqual(row.status, "completed")
            self.assertEqual(row.end_reason, END_COMPLETED)
            self.assertIsNotNone(row.completed_at)
            win_idx = self.final["winner_team_idx"]
            if win_idx is None:
                self.assertIsNone(row.winner_id)
                return
            winner_tg = self.final["teams"][win_idx]["user_tg"]
            expected = (session.query(User)
                        .filter(User.telegram_id == winner_tg).first())
            self.assertEqual(row.winner_id, expected.id)
            self.assertEqual(row.margin_type, "runs")
        finally:
            session.close()

    def test_nothing_is_tappable_once_the_match_is_over(self):
        q = self.match.tap("bowler", 101, TGS[0])
        self.assertTrue(_alerted(q))
        self.assertIn("over", q.answer.call_args.args[0].lower())


# ════════════════════════════════════════════════════════════════════
# Resume and forfeit — 3TC has no heartbeat in v1
# ════════════════════════════════════════════════════════════════════

class CommandTests(unittest.TestCase):
    def _update(self, tg_id, text="/3tcresume"):
        upd = MagicMock()
        msg = MagicMock()
        msg.text = text
        msg.reply_text = AsyncMock(return_value=MagicMock(message_id=9))
        upd.effective_message = upd.message = msg
        upd.effective_chat.id = CHAT_ID
        upd.effective_chat.type = "supergroup"
        upd.effective_user.id = tg_id
        upd.effective_user.username = NAMES.get(tg_id, "x").lower()
        upd.effective_user.first_name = NAMES.get(tg_id, "X")
        return upd, msg

    def test_classic_restart_at_halftime_and_four_archived_cards(self):
        from services import threetc_match as T, scorecard_delivery
        from models import MatchPostResult
        from database import get_session

        from handlers import match as commands
        from services import threetc_scorecard

        match = _Match(self, classic=True)
        for period in range(3):
            if period:
                match.next_innings(match.state["teams"][T.current_bat_idx(match.state)]["user_tg"])
            for _ in range(6):
                match.play_over()
        self.assertIsNone(match.view)
        self.assertEqual(match.state["current_innings"], 3)
        self.assertEqual(match.ctx.bot.photos, [])
        match.ctx = _context()
        upd, msg = self._update(TGS[2], "/matchinfo")
        _run(commands.info_handler(upd, match.ctx))
        self.assertIn("Half 2", msg.reply_text.call_args.args[0])
        self.assertIn("start play", msg.reply_text.call_args.args[0])
        upd, _ = self._update(TGS[2], "/rcl")
        _run(match.play.cp.rcl_handler(upd, match.ctx))
        self.assertIn("Halftime", match.ctx.bot.sent[-1])
        state = match.state
        nxt = state["teams"][T.current_bat_idx(state)]
        stale = _query(f"tcp_next_{match.mid}_1", nxt["user_tg"])
        _run(match.play.next_innings_callback(MagicMock(callback_query=stale), match.ctx))
        self.assertTrue(_alerted(stale))
        match.next_innings(nxt["user_tg"])
        self.assertEqual(match.view["current_over"], 7)  # next over to bowl
        self.assertEqual(match.view["total_runs"], nxt["half_runs"])
        upd, msg = self._update(TGS[2], "/mi")
        _run(commands.info_handler(upd, match.ctx))
        self.assertIn("pick a bowler", msg.reply_text.call_args.args[0])
        match.play_to_the_end()
        cards = scorecard_delivery.load_cards(match.mid)
        self.assertEqual([c["innings"] for c in cards], [1, 2, 3, 0])
        self.assertEqual(len(match.ctx.bot.photos), 4)
        self.assertIn("3TC Classic", match.ctx.bot.sent[-1])
        with get_session() as session:
            result = session.query(MatchPostResult).filter_by(match_id=match.mid).one()
            self.assertTrue(result.rated)

        summary = cards[-1]["payload"]
        self.assertTrue(summary["classic"])
        self.assertIn("3TC Classic", cards[-1]["caption"])
        self.assertIn("Half 1", threetc_scorecard.text_card(summary))
        for card in cards[:3]:
            innings = card["payload"]
            team = state["teams"][innings["idx"]]
            self.assertEqual(innings["half_runs"], team["half_runs"])
            self.assertEqual(len(innings["bowling"]), 2)
        for command, handler in (("/lastmatch", commands.lastmatch_handler),
                                 ("/recentmatches", commands.recentmatches_handler),
                                 ("/lsc", commands.lastscorecard_handler)):
            upd, msg = self._update(TGS[2], command)
            upd.effective_chat.type = "private"
            upd.effective_chat.id = TGS[2]
            _run(handler(upd, match.ctx))
            if command == "/lsc":
                self.assertEqual(len(match.ctx.bot.photos), 8)
                self.assertEqual(match.ctx.bot.photos[-1], "photo-4")
            else:
                reply = msg.reply_text.call_args.args[0]
                self.assertIn(f"/lsc {match.mid}", reply)
                for tg in TGS:
                    self.assertIn(NAMES[tg].lower(), reply.lower())
                if command == "/lastmatch":
                    self.assertIn("3TC Classic · Match Summary", reply)

    def test_classic_gold_decider_uses_captain_picks_and_archives_regulation_scores(self):
        from services import threetc_match as T, cipl_match as cm, scorecard_delivery
        from models import Match, User
        from database import get_session

        match = _Match(self, classic=True)
        for period in range(8):
            state = match.state
            self.assertEqual(state["current_innings"], period)
            bat, bowl = T.classic_period(state)
            if period:
                match.next_innings(state["teams"][bat]["user_tg"])
            if period == 6:
                self.assertIn("Gold Super Over", match.ctx.bot.sent[-1])
                self.assertEqual(match.view["wicket_limit"], 2)
                self.assertTrue(_alerted(match.tap("bowler", match.first_eligible_bowler(),
                                                   state["teams"][3 - bat - bowl]["user_tg"])))
            if period == 7:
                self.assertEqual(match.view["target"], 1)
            # Two teams tie on 144. The third stays on zero. One scoring shot
            # then wins the decider for the chasing team.
            runs = 2 if (period < 6 and bat != 2) or period == 7 else 0
            with patch.object(cm, "calculate_outcome", return_value=dict(type="runs", runs=runs)):
                for _ in range(6 if period < 6 else 1):
                    match.play_over()
        cards = scorecard_delivery.load_cards(match.mid)
        summary = cards[-1]["payload"]
        self.assertEqual([t["runs"] for t in summary["teams"]], [144, 144, 0])
        self.assertEqual(summary["shootouts"][0][1]["overs"], "0.1")
        self.assertIn("Super Over", summary["result"])
        with get_session() as session:
            row = session.get(Match, match.mid)
            self.assertEqual(row.margin_type, "super_over")
            self.assertEqual(session.get(User, row.winner_id).telegram_id, TGS[bat])

    def test_rcl_reloads_the_batting_pick_after_a_restart_for_third_captain(self):
        from services.match_state_store import A_PICK_BAT_APPROACH
        match = _Match(self)
        match.play_over()
        bowl = match.bowl_tg()
        match.tap("bowler", match.first_eligible_bowler(), bowl)
        match.tap("bowlapp", 0, bowl)
        before = match.view
        score = before["total_runs"], before["total_wickets"], before["current_over"]
        match.ctx = _context()
        upd, msg = self._update(TGS[2], "/rcl")
        _run(match.play.cp.rcl_handler(upd, match.ctx))
        self.assertTrue(match.ctx.bot.sent)
        self.assertEqual(match.action(), A_PICK_BAT_APPROACH)
        after = match.view
        self.assertEqual(score, (after["total_runs"], after["total_wickets"], after["current_over"]))
        self.assertEqual(before["action_msg_id"], after["action_msg_id"])
        self.assertEqual(before["current_bowler"], after["current_bowler"])
        self.assertEqual(before["bowling_approach"], after["bowling_approach"])
        _run(match.play.cp.rcl_handler(upd, match.ctx))
        self.assertIn("wait", msg.reply_text.call_args.args[0].lower())
        self.assertEqual(len(match.ctx.bot.sent), 1)

    def test_resume_from_dm_by_id_replaces_a_deleted_picker_in_the_group(self):
        from telegram.error import BadRequest
        from handlers.match import resume_handler
        match = _Match(self)
        prev = match.view["action_msg_id"]
        match.ctx.bot.edit_message_text = AsyncMock(side_effect=BadRequest("Message to edit not found"))
        match.ctx.args = [f"M#{match.mid}"]
        upd, msg = self._update(TGS[1], f"/resume M#{match.mid}")
        upd.effective_chat.id = TGS[1]
        upd.effective_chat.type = "private"
        count = len(match.ctx.bot.to)
        _run(resume_handler(upd, match.ctx))
        self.assertEqual(match.ctx.bot.to[count:], [CHAT_ID])
        self.assertNotEqual(match.view["action_msg_id"], prev)
        self.assertIn(f"#{match.mid}", msg.reply_text.call_args.args[0])

    def test_bare_resume_restores_break_without_running_the_next_innings(self):
        from handlers.match import resume_handler
        match = _Match(self, overs=1)
        match.play_over()
        match.ctx = _context()
        upd, _ = self._update(TGS[0], "/r")
        _run(resume_handler(upd, match.ctx))
        self.assertIn("BREAK", match.ctx.bot.sent[-1])
        self.assertIsNone(match.state["view"])
        self.assertEqual(match.state["current_innings"], 1)
        match.next_innings(TGS[1])
        self.assertEqual(match.bat_tg(), TGS[1])

    def test_rcl_rejects_an_outsider_and_a_stale_checkpoint(self):
        from database import get_session
        from models import Match
        match = _Match(self)
        match.ctx.args = [str(match.mid)]
        before = len(match.ctx.bot.sent)
        upd, msg = self._update(999999, "/rcl")
        _run(match.play.cp.rcl_handler(upd, match.ctx))
        self.assertIn("captain", msg.reply_text.call_args.args[0])
        self.assertNotIn(f"rcl_cd_{match.mid}", match.ctx.bot_data)
        with get_session() as session:
            session.get(Match, match.mid).status = "completed"
            session.commit()
        upd, msg = self._update(TGS[2], "/rcl")
        _run(match.play.cp.rcl_handler(upd, match.ctx))
        self.assertEqual(len(match.ctx.bot.sent), before)
        self.assertIn("over", msg.reply_text.call_args.args[0])
        self.assertIsNone(match.state)

    def test_rcl_reports_delivery_failure_and_allows_retry(self):
        match = _Match(self)
        upd, msg = self._update(TGS[0], "/rcl")
        with patch.object(match.play.cp, "_edit_action_message", side_effect=RuntimeError("network")):
            _run(match.play.cp.rcl_handler(upd, match.ctx))
        self.assertIn("retry", msg.reply_text.call_args.args[0].lower())
        before = len(match.ctx.bot.sent)
        _run(match.play.cp.rcl_handler(upd, match.ctx))
        self.assertGreater(len(match.ctx.bot.sent), before)

    def test_resume_reprompts_the_pending_pick(self):
        from services.match_state_store import A_PICK_BAT_APPROACH
        match = _Match(self)
        bowl = match.bowl_tg()
        match.tap("bowler", match.first_eligible_bowler(), bowl)
        match.tap("bowlapp", 0, bowl)
        self.assertEqual(match.action(), A_PICK_BAT_APPROACH)
        before = len(match.ctx.bot.sent)
        upd, _msg = self._update(match.bat_tg())
        _run(match.play.threetc_resume_handler(upd, match.ctx))
        # The pending pick is unchanged and a fresh picker went out.
        self.assertEqual(match.action(), A_PICK_BAT_APPROACH)
        self.assertGreater(len(match.ctx.bot.sent), before)

    def test_only_a_captain_may_resume(self):
        match = _Match(self)
        upd, msg = self._update(999999)
        _run(match.play.threetc_resume_handler(upd, match.ctx))
        self.assertIn("captain", msg.reply_text.call_args.args[0])

    def test_resume_outside_a_match_says_so(self):
        from handlers import threetc_play as play
        ctx = _context()
        upd, msg = self._update(TGS[0])
        upd.effective_chat.id = -100999999      # a chat with no 3TC match
        _run(play.threetc_resume_handler(upd, ctx))
        self.assertIn("No 3-Team Cricket", msg.reply_text.call_args.args[0])

    def test_a_captain_can_end_the_match(self):
        from database import get_session
        from models import Match
        from services.match_outcome import END_ENDED_BY_USER

        match = _Match(self)
        upd, msg = self._update(TGS[2], text="/3tcend")
        _run(match.play.threetc_end_handler(upd, match.ctx))
        self.assertIn("abandoned", msg.reply_text.call_args.args[0])
        session = get_session()
        try:
            row = session.get(Match, match.mid)
            self.assertEqual(row.status, "completed")
            self.assertEqual(row.end_reason, END_ENDED_BY_USER)
            self.assertEqual(row.margin_type, "forfeit")
        finally:
            session.close()

    def test_an_outsider_cannot_end_the_match(self):
        from database import get_session
        from models import Match

        match = _Match(self)
        upd, msg = self._update(999999, text="/3tcend")
        _run(match.play.threetc_end_handler(upd, match.ctx))
        self.assertIn("captain", msg.reply_text.call_args.args[0])
        session = get_session()
        try:
            self.assertEqual(session.get(Match, match.mid).status, "playing")
        finally:
            session.close()


class SharedResumeCommandTests(unittest.TestCase):
    """The general resume commands (/rcl, /resume) reach a 3TC match too.

    3TC keeps its state out of the CIPL resume machinery (mode "threetc", which
    ``is_cipl_state`` rejects), so the documented "buttons vanished → /rcl"
    promise silently failed for a 3TC game: /rcl reported "no match". These
    drive the real ``cipl_play.rcl_handler`` and ``match.resume_handler`` against
    a live match and check the picker comes back.
    """

    def _update(self, tg_id, chat_id=CHAT_ID):
        upd = MagicMock()
        msg = MagicMock()
        msg.reply_text = AsyncMock(return_value=MagicMock(message_id=9))
        upd.effective_message = msg
        upd.message = msg
        upd.effective_chat.id = chat_id
        upd.effective_chat.type = "supergroup"
        upd.effective_user.id = tg_id
        return upd, msg

    @contextlib.contextmanager
    def _no_event_bridge(self):
        # A bare resume command declines at the Live Event bridge anyway, but
        # pinning it keeps these tests about the 3TC routing, not the bridge.
        with patch("handlers.event_studio.handle_match_command",
                   new=AsyncMock(return_value=False)):
            yield

    def test_rcl_with_no_args_resumes_the_in_chat_3tc_match(self):
        from handlers import cipl_play
        match = _Match(self)
        before = len(match.ctx.bot.sent)
        upd, _msg = self._update(match.bat_tg())
        match.ctx.args = []
        with self._no_event_bridge():
            _run(cipl_play.rcl_handler(upd, match.ctx))
        # A fresh picker went out, and the match is still the live 3TC game.
        self.assertGreater(len(match.ctx.bot.sent), before)
        self.assertTrue(match.play.is_threetc_state(match.state))

    def test_rcl_by_match_id_resumes_a_3tc_match(self):
        from handlers import cipl_play
        match = _Match(self)
        before = len(match.ctx.bot.sent)
        upd, _msg = self._update(match.bat_tg())
        match.ctx.args = [str(match.mid)]
        with self._no_event_bridge():
            _run(cipl_play.rcl_handler(upd, match.ctx))
        self.assertGreater(len(match.ctx.bot.sent), before)

    def test_rcl_by_id_from_another_chat_tells_the_caller_where_it_landed(self):
        from handlers import cipl_play
        match = _Match(self)
        before = len(match.ctx.bot.sent)
        upd, msg = self._update(match.bat_tg(), chat_id=-100424242)
        match.ctx.args = [str(match.mid)]
        with self._no_event_bridge():
            _run(cipl_play.rcl_handler(upd, match.ctx))
        # The picker goes to the match's own chat; the caller is told so.
        self.assertGreater(len(match.ctx.bot.sent), before)
        self.assertIn("that match's chat", msg.reply_text.call_args.args[0])

    def test_resume_command_resumes_the_in_chat_3tc_match(self):
        from handlers import match as match_handlers
        match = _Match(self)
        before = len(match.ctx.bot.sent)
        upd, _msg = self._update(match.bat_tg())
        match.ctx.args = []
        with self._no_event_bridge():
            _run(match_handlers.resume_handler(upd, match.ctx))
        self.assertGreater(len(match.ctx.bot.sent), before)

    def test_rcl_only_a_captain_may_resume_a_3tc_match(self):
        from handlers import cipl_play
        match = _Match(self)
        upd, msg = self._update(999999)
        match.ctx.args = []
        with self._no_event_bridge():
            _run(cipl_play.rcl_handler(upd, match.ctx))
        self.assertIn("captain", msg.reply_text.call_args.args[0])


class DecisionCardContextTests(unittest.TestCase):
    """Every decision card carries the three-team standings and a 3TC-aware
    goal — the two-team card body it borrows shows only the batting side and
    the one team bowling this over, so without these a captain picks blind to
    the other two.
    """

    def test_first_bowler_card_shows_standings_and_batting_first_goal(self):
        match = _Match(self)
        card = "\n".join(match.ctx.bot.sent)
        self.assertIn("📊", card)
        self.assertIn("Most runs wins", card)
        # Nobody has a finished total yet, so the goal is to post one.
        self.assertIn("batting first", card)
        # All three captains' teams appear, two of them still to bat.
        self.assertEqual(card.count("yet to bat"), 2)
        # The heading counts the 3TC innings, not the view's always-1 innings.
        self.assertIn("Innings 1 of 3", card)

    def test_the_batting_approach_card_carries_the_standings(self):
        from services.match_state_store import A_PICK_BAT_APPROACH
        match = _Match(self)
        bowl = match.bowl_tg()
        match.tap("bowler", match.first_eligible_bowler(), bowl)
        match.tap("bowlapp", 0, bowl)
        self.assertEqual(match.action(), A_PICK_BAT_APPROACH)
        self.assertIn("📊", match.ctx.bot.sent[-1])
        self.assertIn("Most runs wins", match.ctx.bot.sent[-1])

    def test_a_later_innings_frames_the_gap_against_the_finished_team(self):
        from services import threetc_match as T
        match = _Match(self)
        # Play the first innings to its break.
        for _ in range(40):
            state = match.state
            if state is None or state.get("view") is None:
                break
            match.play_over()
        state = match.state
        self.assertIsNotNone(state)
        nxt = T.current_bat_idx(state)
        self.assertIsNotNone(nxt)
        before = len(match.ctx.bot.sent)
        match.next_innings(state["teams"][nxt]["user_tg"])
        card = "\n".join(match.ctx.bot.sent[before:])
        # The first team's total is now a benchmark, so the card frames a gap,
        # ranks the teams, and no longer says "batting first".
        self.assertIn("📊", card)
        self.assertIn("🥇", card)
        self.assertTrue(any(word in card for word in ("trail", "lead", "level")),
                        card)
        self.assertNotIn("batting first", card)
        # The heading advances with the 3TC innings instead of the misleading
        # "Innings 1" the fresh two-team view would otherwise report.
        self.assertIn("Innings 2 of 3", card)
        self.assertNotIn("Innings 1 of 3", card)


@contextlib.contextmanager
def _db_failing(play):
    """Break the outcome write from inside its own transaction.

    ``mark_end`` is called between opening the session and committing, so
    raising there is what a transient DB failure looks like to
    ``_write_result`` / ``_write_forfeit``: their ``except`` runs, the session
    is rolled back, and they report the failure to their caller.
    """
    real = play.mark_end

    def boom(*_a, **_k):
        raise RuntimeError("db down")

    play.mark_end = boom
    try:
        yield
    finally:
        play.mark_end = real


class WriteFailureTests(unittest.TestCase):
    """A failed outcome write must not strand the match.

    ``_write_result`` used to swallow its exception while ``_finish`` cleared the
    state regardless. The row then stayed ``playing`` with nothing behind it:
    the active-match guards kept all three captains out of every other match,
    and neither ``/3tcresume`` nor ``/3tcend`` could reach this one to close it.
    """

    def _update(self, tg_id, text="/3tcresume"):
        upd = MagicMock()
        msg = MagicMock()
        msg.text = text
        msg.reply_text = AsyncMock(return_value=MagicMock(message_id=9))
        upd.effective_message = msg
        upd.message = msg
        upd.effective_chat.id = CHAT_ID
        upd.effective_chat.type = "supergroup"
        upd.effective_user.id = tg_id
        upd.effective_user.username = NAMES.get(tg_id, "x").lower()
        upd.effective_user.first_name = NAMES.get(tg_id, "X")
        return upd, msg

    @staticmethod
    def _row(mid):
        from database import get_session
        from models import Match
        session = get_session()
        try:
            row = session.get(Match, mid)
            return (row.status, row.end_reason) if row else (None, None)
        finally:
            session.close()

    def test_ranked_finish_rolls_back_with_archive_and_retries_once(self):
        from database import get_session
        from models import Match, MatchPostResult, RankedRating, User
        from services import scorecard_delivery as sd
        game = _Match(overs=6)

        def totals():
            with get_session() as session:
                return {u.telegram_id: (r.played if r else 0, u.season_wins or 0)
                        for u, r in session.query(User, RankedRating)
                        .outerjoin(RankedRating, RankedRating.user_id == User.id)
                        .filter(User.telegram_id.in_(TGS))}

        before = totals()
        real_stage = sd.stage_cards

        def fail_final(*args, **kwargs):
            if kwargs.get("keep_existing"):
                raise RuntimeError("archive temporarily offline")
            return real_stage(*args, **kwargs)

        with patch.object(sd, "stage_cards", side_effect=fail_final):
            final = game.play_to_the_end()
        self.assertEqual(totals(), before)
        self.assertEqual(self._row(game.mid)[0], "playing")
        self.assertEqual(len(sd.load_cards(game.mid)), 2)
        update, _ = self._update(TGS[2])
        _run(game.play.threetc_resume_handler(update, game.ctx))
        self.assertIsNone(game.state)
        self.assertIn("/rank", game.ctx.bot.sent[-1])
        cards = sd.load_cards(game.mid)
        self.assertEqual(len(cards), 4)
        self.assertTrue(cards[-1]["payload"]["ranked"])
        self.assertTrue(all(t["rating"] for t in cards[-1]["payload"]["teams"]))
        game.play._write_result(game.mid, final)
        with get_session() as session:
            row = session.get(Match, game.mid)
            winner = session.get(User, row.winner_id).telegram_id
            self.assertTrue(session.query(MatchPostResult).filter_by(match_id=game.mid).one().rated)
        self.assertEqual(totals(), {tg: (n + 1, w + int(tg == winner))
                                    for tg, (n, w) in before.items()})

    def test_a_failed_result_write_keeps_the_match_reachable(self):
        from handlers import threetc_play as play

        match = _Match(self)
        mid = match.mid
        # A real finish: play it out with the write failing inside its own
        # transaction, so the rollback-and-report path runs for real.
        with _db_failing(play):
            match.play_to_the_end()

        # The row never completed, so the state has to still be there.
        self.assertEqual(self._row(mid)[0], "playing")
        self.assertTrue(play.is_threetc_state(_run(play.cp._gs(match.ctx, mid))),
                        "the state was cleared over a row that is still playing")
        said = " ".join(match.ctx.bot.sent)
        self.assertIn("could not be saved", said)
        self.assertIn("/3tcresume", said)

    def test_resume_writes_the_result_the_failed_attempt_could_not(self):
        from handlers import threetc_play as play
        from services.match_outcome import END_COMPLETED

        match = _Match(self)
        mid = match.mid
        with _db_failing(play):
            match.play_to_the_end()
        self.assertEqual(self._row(mid)[0], "playing")

        # The DB is back: /3tcresume is the retry path.
        upd, msg = self._update(TGS[0])
        _run(play.threetc_resume_handler(upd, match.ctx))
        self.assertEqual(self._row(mid), ("completed", END_COMPLETED))
        said = " ".join(str(c.args[0]) for c in msg.reply_text.call_args_list)
        self.assertNotIn("could not be saved", said)
        self.assertIsNone(_run(play.cp._gs(match.ctx, mid)),
                          "the state should be cleared once the row is settled")

    def test_a_failed_forfeit_leaves_the_match_exactly_as_it_was(self):
        """/3tcend writes before it marks, so a failure costs nothing."""
        from handlers import threetc_play as play
        from services.match_state_store import A_PICK_CIPL_BOWLER

        match = _Match(self)
        mid = match.mid
        upd, msg = self._update(TGS[1], text="/3tcend")
        with _db_failing(play):
            _run(play.threetc_end_handler(upd, match.ctx))

        self.assertEqual(self._row(mid)[0], "playing")
        said = " ".join(str(c.args[0]) for c in msg.reply_text.call_args_list)
        self.assertIn("could not be saved", said)
        self.assertNotIn("abandoned", said)
        # The match is untouched: still live, still waiting on the same pick.
        state = _run(play.cp._gs(match.ctx, mid))
        self.assertTrue(play.is_threetc_state(state))
        self.assertEqual(state.get("next_action"), A_PICK_CIPL_BOWLER)
        self.assertNotEqual(state.get("status"), "abandoned")

        # And simply running it again closes the match.
        upd2, msg2 = self._update(TGS[1], text="/3tcend")
        _run(play.threetc_end_handler(upd2, match.ctx))
        self.assertEqual(self._row(mid)[0], "completed")
        self.assertIn("abandoned",
                      " ".join(str(c.args[0]) for c in msg2.reply_text.call_args_list))

    def test_a_vanished_row_does_not_hold_the_state_forever(self):
        """Nothing left to write — the captains must not stay blocked."""
        from database import get_session
        from models import Match
        from handlers import threetc_play as play

        match = _Match(self)
        mid = match.mid
        session = get_session()
        try:
            session.query(Match).filter(Match.id == mid).delete()
            session.commit()
        finally:
            session.close()

        match.play_to_the_end()
        self.assertIsNone(_run(play.cp._gs(match.ctx, mid)))
        self.assertNotIn("could not be saved", " ".join(match.ctx.bot.sent))


class GenericEndMatchTests(unittest.TestCase):
    """``/endmatch`` must not charge a captain for abandoning a 3TC game.

    The generic command falls back to a DB lookup for matches whose state it
    cannot find in memory, which is every 3TC match (the super-state nests its
    CIPL view, so the scan for ``bat_user_tg`` misses it). That fallback used to
    hand the row to the ordinary forfeiture path: a fine of coins plus five gems
    for a mode with a no-fine abandonment policy, and a two-sided result
    written over a three-sided match. It also never found the third captain,
    whose id is in ``user3_id``.
    """

    def _update(self, tg_id):
        upd = MagicMock()
        msg = MagicMock()
        msg.text = "/endmatch"
        msg.reply_text = AsyncMock(return_value=MagicMock(message_id=9))
        upd.effective_message = msg
        upd.message = msg
        upd.effective_chat.id = CHAT_ID
        upd.effective_chat.type = "supergroup"
        upd.effective_user.id = tg_id
        upd.effective_user.username = NAMES.get(tg_id, "x").lower()
        upd.effective_user.first_name = NAMES.get(tg_id, "X")
        return upd, msg

    def _endmatch(self, match, tg_id):
        from handlers import match as match_mod
        upd, msg = self._update(tg_id)
        _run(match_mod.endmatch_handler(upd, match.ctx))
        return msg, " ".join(str(c.args[0]) for c in msg.reply_text.call_args_list)

    def test_endmatch_never_offers_to_fine_a_3tc_captain(self):
        for tg_id in TGS:
            with self.subTest(captain=tg_id):
                match = _Match(self)
                _msg, text = self._endmatch(match, tg_id)
                self.assertNotIn("fined", text.lower(),
                                 "3TC abandonment must not offer a fine")
                self.assertNotIn("Gems", text)

    def test_endmatch_ends_the_3tc_match_without_a_duel_result(self):
        from database import get_session
        from models import Match
        from services.match_outcome import END_ENDED_BY_USER

        match = _Match(self)
        _msg, text = self._endmatch(match, TGS[0])
        self.assertIn("abandoned", text)
        session = get_session()
        try:
            row = session.get(Match, match.mid)
            self.assertEqual(row.status, "completed")
            self.assertEqual(row.end_reason, END_ENDED_BY_USER)
        finally:
            session.close()

    def test_endmatch_finds_the_third_captain(self):
        """p3 is in ``user3_id`` only, so the pair query never saw them."""
        match = _Match(self)
        _msg, text = self._endmatch(match, TGS[2])
        self.assertNotIn("No active match found", text)
        self.assertIn("abandoned", text)


if __name__ == "__main__":
    unittest.main()


class LaunchSaveTests(unittest.TestCase):
    """The opening save must land before any captain is shown a button.

    ``force=True`` permits the insert but tolerates a failed write: it schedules
    a retry and returns, which would post a bowler picker for a match whose
    state never reached the database — and the next save would come back
    SAVE_GONE and take the in-memory copy with it. ``initial=True`` is the flag
    that demands success, and /cipl's own launch uses it.
    """

    @staticmethod
    def _row(mid):
        from database import get_session
        from models import Match
        session = get_session()
        try:
            row = session.get(Match, mid)
            return row.status if row else None
        finally:
            session.close()

    @staticmethod
    def _latest_match_id():
        from database import get_session
        from models import Match
        session = get_session()
        try:
            row = (session.query(Match).order_by(Match.id.desc()).first())
            return int(row.id) if row else None
        finally:
            session.close()

    def test_a_failed_opening_save_raises_and_releases_the_row(self):
        from handlers import threetc_play as play
        from services.match_state_store import SAVE_FAILED

        ctx = _context()
        draft = _draft()
        real = play.cp._persist

        async def failing(*_a, **_k):
            return SAVE_FAILED

        play.cp._persist = failing
        try:
            with self.assertRaises(RuntimeError):
                _run(play.begin_threetc_match(ctx, draft, MagicMock()))
        finally:
            play.cp._persist = real

        mid = self._latest_match_id()
        # _build_match has already committed the row, so leaving it "playing"
        # would block all three captains out of every other match for good —
        # and _launch_blocker would then refuse the retry the caller offers.
        self.assertEqual(self._row(mid), "abandoned")
        self.assertIsNone(_run(play.cp._gs(ctx, mid)),
                          "no state should survive a launch that failed")
        # Nothing was promised to the chat: no picker, no announcement.
        self.assertFalse([t for t in ctx.bot.sent if "bowler" in t.lower()],
                         f"a picker was posted anyway: {ctx.bot.sent}")

    def test_the_match_lock_is_still_held_when_the_first_picker_goes_out(self):
        """/cipl holds the lock across the announcement and the opening picker,
        and 3TC must too: between the save and the picker the match is live in
        the store but no captain has been told whose turn it is, so a /3tcresume
        or a stray tap arriving in that window would act on a half-launched
        match."""
        from handlers import threetc_play as play
        from services.match_state_store import get_match_lock

        ctx = _context()
        held = {}
        real = play._prompt_bowler

        async def watching(context, mid, state, first=False):
            held[mid] = get_match_lock(mid).locked()
            return await real(context, mid, state, first=first)

        play._prompt_bowler = watching
        try:
            _run(play.begin_threetc_match(ctx, _draft(), MagicMock()))
        finally:
            play._prompt_bowler = real

        self.assertTrue(held, "the opening picker was never posted")
        for mid, locked in held.items():
            self.assertTrue(locked, f"match {mid} was unlocked before its picker")


class TerminalCleanupTests(unittest.TestCase):
    """A settled row must never leave its live state behind.

    ``cp._gs`` reconciles against ``MatchState``, not ``Match.status``, so a
    state that outlives a completed row is a match every handler still believes
    is live. Cleanup therefore runs in ``finally`` once the write has landed —
    and only then: a *failed* write must keep the state, which
    ``WriteFailureTests`` covers.
    """

    def _update(self, tg_id, text, chat_id=CHAT_ID, chat_type="supergroup"):
        upd = MagicMock()
        msg = MagicMock()
        msg.text = text
        msg.reply_text = AsyncMock(return_value=MagicMock(message_id=9))
        upd.effective_message = msg
        upd.message = msg
        upd.effective_chat.id = chat_id
        upd.effective_chat.type = chat_type
        upd.effective_user.id = tg_id
        upd.effective_user.username = NAMES.get(tg_id, "x").lower()
        upd.effective_user.first_name = NAMES.get(tg_id, "X")
        return upd, msg

    @staticmethod
    def _row(mid):
        from database import get_session
        from models import Match
        session = get_session()
        try:
            row = session.get(Match, mid)
            return row.status if row else None
        finally:
            session.close()

    def test_a_failed_reply_still_clears_an_abandoned_match(self):
        from handlers import threetc_play as play

        match = _Match(self)
        mid = match.mid
        upd, msg = self._update(TGS[1], "/3tcend")
        msg.reply_text = AsyncMock(side_effect=RuntimeError("telegram down"))

        with self.assertRaises(RuntimeError):
            _run(play.threetc_end_handler(upd, match.ctx))

        self.assertEqual(self._row(mid), "completed")
        self.assertIsNone(_run(play.cp._gs(match.ctx, mid)),
                          "the state outlived its settled row")

    def test_endmatch_from_a_dm_ends_the_match_it_resolved(self):
        """/endmatch finds the match by USER, so from a DM it holds the right
        id while a search of that chat would find nothing. It hands the id
        over; the handler must use it instead of re-searching."""
        from handlers import threetc_play as play

        match = _Match(self)
        mid = match.mid
        dm_id = TGS[0]                      # a private chat with the captain
        upd, msg = self._update(TGS[0], "/endmatch", chat_id=dm_id,
                                chat_type="private")
        _run(play.threetc_end_handler(upd, match.ctx, mid=mid))

        self.assertEqual(self._row(mid), "completed")
        said = " ".join(str(c.args[0]) for c in msg.reply_text.call_args_list)
        self.assertIn("abandoned", said)
        # The other two captains are in the group, not the DM.
        self.assertIn(CHAT_ID, match.ctx.bot.to,
                      "the group was never told the match was over")

    def test_without_the_id_a_dm_still_reports_nothing_running(self):
        """The fallback is unchanged: /3tcend typed in a DM has no match."""
        from handlers import threetc_play as play

        match = _Match(self)
        upd, msg = self._update(TGS[0], "/3tcend", chat_id=TGS[0],
                                chat_type="private")
        _run(play.threetc_end_handler(upd, match.ctx))
        said = " ".join(str(c.args[0]) for c in msg.reply_text.call_args_list)
        self.assertIn("No 3-Team Cricket match", said)
        self.assertEqual(self._row(match.mid), "playing")


class DurableEndTests(unittest.TestCase):
    """The row decides, not the checkpoint.

    Every terminal path commits the ``Match`` row and *then* clears the state,
    so a cleanup that fails — or a process that stops between the two — leaves a
    live-looking checkpoint over a settled row. The state's own ``status`` is no
    help: it is exactly what was not saved. Without a row check, the next pick
    resumed a match that a captain had already ended, and the result writer
    replaced the forfeit with a played-out result.
    """

    @staticmethod
    def _row(mid):
        from database import get_session
        from models import Match
        session = get_session()
        try:
            row = session.get(Match, mid)
            return (row.status, row.margin_type, row.end_reason) if row else None
        finally:
            session.close()

    @staticmethod
    def _settle(mid, margin_type="forfeit"):
        """Complete the row behind the state's back, as /3tcend does."""
        from database import get_session
        from models import Match
        from services.match_outcome import END_ENDED_BY_USER, mark_end
        session = get_session()
        try:
            row = session.get(Match, mid)
            row.status = "completed"
            row.margin_type = margin_type
            mark_end(row, END_ENDED_BY_USER)
            session.commit()
        finally:
            session.close()

    def test_a_pick_is_refused_once_the_row_says_the_match_ended(self):
        from handlers import threetc_play as play

        match = _Match(self)
        mid = match.mid
        self._settle(mid)

        # The state is still live — this is the stale checkpoint.
        self.assertTrue(play.is_threetc_state(_run(play.cp._gs(match.ctx, mid))))

        q = _query(f"tcp_bowler_{mid}_0", TGS[1])
        _run(play.submit_pick(MagicMock(callback_query=q), match.ctx))

        self.assertTrue(_alerted(q), "the pick was accepted on an ended match")
        self.assertIn("already over", str(q.answer.call_args.args[0]))
        # And the stale checkpoint is gone, which is what unblocks the captains.
        self.assertIsNone(_run(play.cp._gs(match.ctx, mid)))

    def test_the_innings_break_button_is_refused_too(self):
        from handlers import threetc_play as play

        match = _Match(self)
        mid = match.mid
        self._settle(mid)

        q = _query(f"tcp_next_{mid}_0", TGS[0])
        _run(play.next_innings_callback(MagicMock(callback_query=q), match.ctx))
        self.assertTrue(_alerted(q))
        self.assertIsNone(_run(play.cp._gs(match.ctx, mid)))

    def test_a_forfeit_is_not_rewritten_as_a_played_out_result(self):
        """The half that made the stale checkpoint costly: even if play did
        continue, the recorded outcome must stay the one that settled it."""
        from handlers import threetc_play as play

        from services.match_outcome import END_ENDED_BY_USER

        match = _Match(self)
        mid = match.mid
        # A finished state with a winner, which is what the writer acts on —
        # played out with the DB write failing, so the state stays and the row
        # does not. Then the row is settled behind its back, as /3tcend does.
        with _db_failing(play):
            match.play_to_the_end()
        state = match.state
        self.assertIsNotNone(state.get("winner_team_idx"),
                             "the state must carry a winner to be a real test")
        self._settle(mid)

        saved = play._write_result(mid, state)
        self.assertTrue(saved, "a settled row counts as settled")
        status, margin, reason = self._row(mid)
        self.assertEqual(status, "completed")
        self.assertEqual(margin, "forfeit",
                         "the forfeit margin was overwritten by a result")
        self.assertEqual(reason, END_ENDED_BY_USER,
                         "the forfeit's end reason was overwritten")

    def test_a_live_row_is_still_written_normally(self):
        """The guard must not block the ordinary finish."""
        from handlers import threetc_play as play
        from services.match_outcome import END_COMPLETED

        match = _Match(self)
        match.play_to_the_end()
        status, _margin, reason = self._row(match.mid)
        self.assertEqual((status, reason), ("completed", END_COMPLETED))
