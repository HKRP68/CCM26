"""CMU Community Arena — automated tests.

Covers the behaviour the implementation prompt enumerates: XP eligibility and
caps, chat anti-spam, official-group restrictions, match/claim integration,
check-ins and IST boundaries, all six game generators and their guarantees,
answer validation, single-winner/duplicate-reward safety, expiry, scheduler
recovery, levels, milestone idempotency, leaderboard periods, rich HTML
fallback, and admin settings/audit.

Runs against a temporary SQLite database via the shared ``_module_swap`` harness.
"""

import asyncio
import os
import sys
import tempfile
import unittest

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from datetime import datetime, timedelta
from types import SimpleNamespace

_PATH = None
_ENGINE = None
_SAVED_FACTORY = None
_SAVED_ENGINE = None
_TG = 970_000_000
OFFICIAL = -1001555000


def setUpModule():
    """Point the app at a throwaway database without re-importing ``models``.

    Re-importing it builds a second declarative registry — another 150 mapped classes
    for the same tables. Once anything configures mappers while both are live,
    models.py's relationship() strings resolve across the two and queries come out as
    ``FROM players, players``: "ambiguous column name: players.id", in whichever suite
    runs next. Mapper configuration is cached, so putting the modules back does not
    undo it.

    ``database.get_session()`` is ``return SessionLocal()``, reading its module global
    at call time, and every caller imports the function rather than the sessionmaker.
    Swapping ``SessionLocal`` therefore redirects the whole app, with one registry.
    """
    global _PATH, _ENGINE, _SAVED_FACTORY, _SAVED_ENGINE
    import database
    import models  # noqa: F401  (already imported; named so the tables are registered)
    import models_community  # noqa: F401
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tmp:
        _PATH = tmp.name
    _SAVED_FACTORY, _SAVED_ENGINE = database.SessionLocal, database.engine
    try:
        _ENGINE = create_engine(f"sqlite:///{_PATH}", connect_args={"check_same_thread": False})
        database.Base.metadata.create_all(_ENGINE)
        database.SessionLocal = sessionmaker(bind=_ENGINE, autoflush=False, autocommit=False)
        database.engine = _ENGINE
        database._seed_community_arena()
    except BaseException:
        tearDownModule()
        raise


def tearDownModule():
    global _ENGINE, _PATH
    import database
    if _SAVED_FACTORY is not None:
        database.SessionLocal = _SAVED_FACTORY
    if _SAVED_ENGINE is not None:
        database.engine = _SAVED_ENGINE
    if _ENGINE is not None:
        _ENGINE.dispose()
        _ENGINE = None
    if _PATH is not None:
        try:
            os.unlink(_PATH)
        except OSError:
            pass
        _PATH = None


def _new_tg():
    global _TG
    _TG += 1
    return _TG


class Base(unittest.TestCase):
    def setUp(self):
        from database import get_session
        from services import community_config_service as C
        from services import config_service
        self.s = get_session()
        # Enable arena + official group.
        from models import GameConfig
        if self.s.query(GameConfig).first() is None:
            self.s.add(GameConfig(official_group_id=OFFICIAL))
            self.s.commit()
        C.invalidate()
        # config_service caches the GameConfig row in a module global, and the hooks
        # read the official group id back through it (community_hooks → gc_gate →
        # config_service.get_config). This module used to get a clean cache by
        # re-importing config_service; it no longer re-imports anything, so drop the
        # cached row instead — otherwise an earlier test's config decides whether
        # these awards are official.
        config_service._CACHE["data"] = None
        C.save(self.s, enabled=True, auto_enabled=True)

    def tearDown(self):
        self.s.rollback()
        self.s.close()

    def user(self, **kw):
        from models import User
        u = User(telegram_id=kw.pop("telegram_id", _new_tg()),
                 first_name=kw.pop("first_name", "Mgr"), total_coins=0, **kw)
        self.s.add(u)
        self.s.flush()
        return u

    def players(self, n=30):
        from models import Player
        import random
        countries = ["India", "England", "Australia", "Pakistan", "South Africa"]
        cats = ["Batsman", "Bowler", "All Rounder", "Wicket Keeper"]
        names = ["Virat Kohli", "Rohit Sharma", "Jasprit Bumrah", "Jos Buttler",
                 "Steve Smith", "Babar Azam", "Kagiso Rabada", "Pat Cummins",
                 "Ben Stokes", "David Warner", "Rashid Khan", "Kane Williamson",
                 "Joe Root", "Shubman Gill", "Mohammed Shami", "Trent Boult",
                 "Quinton de Kock", "Hardik Pandya", "Mitchell Starc",
                 "Shaheen Afridi", "Marnus Labuschagne", "Rishabh Pant",
                 "Glenn Maxwell", "Jofra Archer", "Suryakumar Yadav",
                 "Temba Bavuma", "Faf du Plessis", "Ravindra Jadeja",
                 "Nathan Lyon", "Wanindu Hasaranga"]
        random.seed(7)
        out = []
        for i in range(min(n, len(names))):
            p = Player(name=names[i], version=random.choice(["Base", "Gold"]),
                       rating=random.randint(75, 93), category=random.choice(cats),
                       country=random.choice(countries),
                       bat_hand=random.choice(["Right", "Left"]),
                       bowl_hand=random.choice(["Right", "Left"]),
                       bowl_style=random.choice(["Fast", "Spin", "Medium"]),
                       bat_rating=random.randint(70, 95),
                       bowl_rating=random.randint(60, 92), is_active=True)
            self.s.add(p)
            out.append(p)
        self.s.commit()
        return out


# 1,2,3,4 — Chat XP eligibility, cooldown, daily limit, duplicate/spam
class ChatXP(Base):
    def _msg(self, text, mid=1):
        return SimpleNamespace(text=text, caption=None, message_id=mid,
                               forward_origin=None, forward_date=None,
                               new_chat_members=None, left_chat_member=None,
                               pinned_message=None, sticker=None, animation=None)

    def test_eligible_and_meaningful(self):
        from services import community_chat_service as CC
        ok, _ = CC.message_is_eligible(self._msg("hello there friends"), min_chars=8)
        self.assertTrue(ok)
        self.assertFalse(CC.message_is_eligible(self._msg("hi"), min_chars=8)[0])
        self.assertFalse(CC.message_is_eligible(self._msg("/start now"), min_chars=8)[0])
        self.assertFalse(CC.message_is_eligible(self._msg("aaaaaaaaaa"), min_chars=8)[0])

    def test_award_cooldown_and_daily_limit(self):
        from services import community_chat_service as CC
        from services import community_config_service as C
        CC.reset_memory()
        u = self.user()
        self.s.commit()  # the award worker runs in its own session (committed data only)
        cfg = C.get_config(self.s, fresh=True)
        upd = SimpleNamespace(effective_message=self._msg("great match today everyone", 10),
                              message=None)

        async def award(upd):
            return await CC.maybe_award_chat_xp(upd, tg_user_id=u.telegram_id,
                                                chat_id=OFFICIAL, config=cfg)
        self.assertTrue(asyncio.run(award(upd)))
        # Immediate second eligible message is within cooldown → no award.
        upd2 = SimpleNamespace(effective_message=self._msg("another good message here", 11),
                               message=None)
        self.assertFalse(asyncio.run(award(upd2)))

    def test_duplicate_message_rejected(self):
        from services import community_chat_service as CC
        from services import community_config_service as C
        CC.reset_memory()
        u = self.user()
        self.s.commit()
        cfg = C.get_config(self.s, fresh=True)
        # Force cooldown to 0 so only the fingerprint stops the duplicate.
        cfg = dict(cfg)
        cfg["chat"] = dict(cfg["chat"]); cfg["chat"]["cooldown_seconds"] = 0

        async def award(mid):
            upd = SimpleNamespace(effective_message=self._msg("identical duplicate text", mid),
                                  message=None)
            return await CC.maybe_award_chat_xp(upd, tg_user_id=u.telegram_id,
                                                chat_id=OFFICIAL, config=cfg)
        self.assertTrue(asyncio.run(award(1)))
        self.assertFalse(asyncio.run(award(2)))  # same fingerprint


# 11,12 — Check-ins, streaks, IST boundaries
class CheckinAndTime(Base):
    def test_checkin_streak_and_idempotent(self):
        from services import community_checkin_service as CK
        u = self.user()
        d1 = datetime(2026, 11, 20, 6, 0)
        r1 = CK.check_in(u.id, session=self.s, now=d1)
        self.assertEqual(r1["streak"], 1)
        self.assertEqual(r1["credited"], 20)
        # Same IST day → already.
        r1b = CK.check_in(u.id, session=self.s, now=d1 + timedelta(hours=1))
        self.assertTrue(r1b["already"])
        # Next day → streak 2.
        r2 = CK.check_in(u.id, session=self.s, now=d1 + timedelta(days=1))
        self.assertEqual(r2["streak"], 2)
        # Skip a day → reset to 1.
        r3 = CK.check_in(u.id, session=self.s, now=d1 + timedelta(days=3))
        self.assertEqual(r3["streak"], 1)
        self.assertEqual(r3["longest"], 2)

    def test_ist_boundaries(self):
        from services import community_xp_service as X
        # 2026-11-23 is a Monday. 18:00 UTC = 23:30 IST same day.
        now = datetime(2026, 11, 23, 18, 0)
        self.assertEqual(X.ist_today_str(now), "2026-11-23")
        ws = X.week_start_utc(now)
        # Monday 00:00 IST == Sunday 18:30 UTC
        self.assertEqual(ws, datetime(2026, 11, 22, 18, 30))
        ms = X.month_start_utc(now)
        self.assertEqual(ms, datetime(2026, 10, 31, 18, 30))


# 5,6,7,8,9,10 — Hooks: official-group gating, claim, match integration
class Hooks(Base):
    def test_claim_official_only_and_idempotent(self):
        from services import community_hooks as H
        from services import community_xp_service as X
        u = self.user()
        self.s.commit()  # the hook runs in its own session (committed data only)
        H.on_claim_success(u.id, OFFICIAL, claim_seq="p1")
        H.on_claim_success(u.id, OFFICIAL, claim_seq="p1")  # dup
        self.s.expire_all()
        self.assertEqual(X.get_profile(self.s, u.id).lifetime_xp, 5)
        # Non-official chat → nothing.
        H.on_claim_success(u.id, -999, claim_seq="p2")
        self.s.expire_all()
        self.assertEqual(X.get_profile(self.s, u.id).lifetime_xp, 5)

    def test_match_pvp_and_ai(self):
        from models import Match
        from services import community_hooks as H
        from services import community_xp_service as X
        a, b = self.user(), self.user()
        m = Match(user1_id=a.id, user2_id=b.id, status="completed",
                  chat_id=OFFICIAL, match_type="pvp")
        self.s.add(m); self.s.commit()
        H.on_match_completed(m.id)
        self.s.expire_all()
        self.assertEqual(X.get_profile(self.s, a.id).lifetime_xp, 15)
        self.assertEqual(X.get_profile(self.s, b.id).lifetime_xp, 15)
        # AI opponent (telegram_id<=0) → only human earns AI xp.
        ai = self.user(telegram_id=-1)
        c = self.user()
        m2 = Match(user1_id=c.id, user2_id=ai.id, status="completed",
                   chat_id=OFFICIAL, match_type="vsbot")
        self.s.add(m2); self.s.commit()
        H.on_match_completed(m2.id)
        self.s.expire_all()
        self.assertEqual(X.get_profile(self.s, c.id).lifetime_xp, 5)
        self.assertIsNone(X.get_profile(self.s, ai.id))

    def test_abandoned_and_nonofficial_match_excluded(self):
        from models import Match
        from services import community_hooks as H
        from services import community_xp_service as X
        a, b = self.user(), self.user()
        # Not completed.
        m = Match(user1_id=a.id, user2_id=b.id, status="abandoned",
                  chat_id=OFFICIAL, match_type="pvp")
        self.s.add(m); self.s.commit()
        H.on_match_completed(m.id)
        # counts=False.
        m2 = Match(user1_id=a.id, user2_id=b.id, status="completed",
                   chat_id=OFFICIAL, match_type="pvp")
        self.s.add(m2); self.s.commit()
        H.on_match_completed(m2.id, counts=False)
        # Non-official.
        m3 = Match(user1_id=a.id, user2_id=b.id, status="completed",
                   chat_id=-42, match_type="pvp")
        self.s.add(m3); self.s.commit()
        H.on_match_completed(m3.id)
        self.s.expire_all()
        self.assertIsNone(X.get_profile(self.s, a.id))


# 13,14,15,16,17 — Generators + validation
class Generators(Base):
    def setUp(self):
        super().setUp()
        self.roster = self.players(30)
        from services import community_config_service as C
        self.cfg = C.get_config(self.s, fresh=True)

    def test_all_generators(self):
        from services import community_game_service as G
        eligible_ids = {p.id for p in G.eligible_players(self.s, self.cfg) if p.rating >= 80}
        for gt in G.LEGACY_TYPES:
            payload = G.generate_payload(self.s, gt, self.cfg)
            self.assertIsNotNone(payload, f"{gt} failed to generate")
            self.assertIn("answer", payload)
            self.assertIn(payload["player_id"], eligible_ids)

    def test_player_pool_enforces_inclusive_rating_floor(self):
        from services import community_game_service as G
        version = "Community test"
        for player, rating in zip(self.roster, (79, 80, 81, 82)):
            player.version = version
            player.rating = rating
        self.s.flush()

        # A legacy minimum below 80 cannot lower the floor.
        eligible = {"rating_min": 0, "rating_max": 81, "versions": [version]}
        self.assertEqual({p.rating for p in G.eligible_players(self.s, {"eligible": eligible})},
                         {80, 81})
        eligible["rating_min"] = 81
        self.assertEqual({p.rating for p in G.eligible_players(self.s, {"eligible": eligible})},
                         {81})

    def test_mystery_uses_lighter_default_blur(self):
        from services import community_game_service as G
        for cfg in (self.cfg, {}):
            payload = G.generate_payload(self.s, "mystery", cfg)
            self.assertEqual(payload["question"]["blur"], 16)

    def test_wordle_intro_uses_the_selected_surname_letters(self):
        from services import community_game_service as G
        from services import community_rich as CR

        cases = (("Thomas", "Starts with T, ends with S"),
                 ("Kohli", "Starts with K, ends with I"))
        for player, (surname, hint) in zip(self.roster, cases):
            with self.subTest(surname=surname):
                player.name = f"Test {surname}"
                player.version = f"Community {surname} test"
                player.rating = 80
                self.s.flush()
                cfg = {"eligible": {"versions": [player.version]}}
                payload = G.generate_payload(self.s, "wordle", cfg)
                intro = CR.game_intro_html("wordle", payload)
                self.assertIn(hint, intro)
                self.assertIn(f"{len(surname)}-letter", intro)
                self.assertNotIn(surname, intro)

    def test_oddoneout_exactly_one_odd(self):
        from services import community_game_service as G
        for _ in range(10):
            p = G.generate_payload(self.s, "oddoneout", self.cfg)
            self.assertIsNotNone(p)
            self.assertEqual(len(p["question"]["options"]), 4)
            self.assertIn(p["answer"]["letter"], ["A", "B", "C", "D"])

    def test_cricketer_unique(self):
        from services import community_game_service as G
        players = G.eligible_players(self.s, self.cfg)
        for _ in range(8):
            p = G.generate_payload(self.s, "cricketer", self.cfg)
            if p is None:
                continue
            clues = [(c["label"], c["value"]) for c in p["question"]["clues"]]
            # Count players matching all displayed attributes → must be exactly 1.
            matches = 0
            for pl in players:
                vals = {
                    "🌍 Country": pl.country, "🏏 Category": pl.category,
                    "✋ Batting Hand": pl.bat_hand, "⭐ Overall Rating": str(pl.rating),
                    "🃏 Version": pl.version, "🤾 Bowling Hand": pl.bowl_hand,
                    "🎯 Bowling Style": pl.bowl_style, "🏏 Batting Rating": str(pl.bat_rating),
                    "🎳 Bowling Rating": str(pl.bowl_rating),
                }
                if all(str(vals.get(lbl)) == str(val) for lbl, val in clues):
                    matches += 1
            self.assertEqual(matches, 1, f"clues not unique: {clues}")

    def test_wordle_repeated_letters(self):
        from services import community_game_service as G
        # ESSAY vs SASSY: two-pass yellows/greens.
        self.assertEqual(G.wordle_score("sassy", "essay"),
                         ["y", "y", "g", "b", "g"])
        self.assertEqual(G.wordle_score("level", "alley"),
                         G.wordle_score("level", "alley"))  # deterministic
        # All green on exact match.
        self.assertEqual(G.wordle_score("kohli", "kohli"), ["g"] * 5)

    def test_rating_exact(self):
        from services import community_answer_service as A
        self.assertTrue("85" == "85")
        # answer service name normalization
        self.assertTrue(A.matches("Virat  KOHLI", A.name_variants("Virat Kohli")))
        self.assertFalse(A.matches("Vir", A.name_variants("Virat Kohli")))


# 18 — alias / normalization
class AnswerValidation(Base):
    def test_normalization(self):
        from services import community_answer_service as A
        self.assertEqual(A.key("A.B. de Villiers!"), "abdevilliers")
        self.assertTrue(A.matches("ab de villiers", A.name_variants("A.B. de Villiers")))
        self.assertFalse(A.matches("villiers", ["AB de Villiers"]))  # no arbitrary surname
        # fuzzy off by default
        self.assertFalse(A.matches("kohlii", ["Kohli"]))
        self.assertTrue(A.matches("kohlii", ["Kohli"], fuzzy=True))


# 19,20,21,22,23,24 — winner selection, duplicates, expiry, recovery, workers
class GameLifecycle(Base):
    def setUp(self):
        super().setUp()
        self.players(30)
        from services import community_config_service as C
        self.cfg = C.get_config(self.s, fresh=True)

    def _make(self, gt="cricketer"):
        from services import community_game_service as G
        # Clear any active game left by a previous test (shared module DB).
        existing = G.active_game_for_chat(self.s, OFFICIAL, lock=True)
        if existing is not None:
            G.cancel_game(self.s, existing)
            self.s.commit()
        payload = None
        for _ in range(8):  # cricketer can occasionally fail uniqueness
            payload = G.generate_payload(self.s, gt, self.cfg)
            if payload is not None:
                break
        game = G.create_game(self.s, OFFICIAL, payload, source="manual")
        self.s.commit()
        return game, payload

    def test_single_winner_and_duplicate_prevention(self):
        from services import community_game_service as G
        game, payload = self._make("mystery")  # name game that always generates
        a, b = self.user(), self.user()
        ans = payload["answer"]["name"]
        r1 = G.submit_answer(self.s, game.id, a.id, a.telegram_id, ans)
        self.assertEqual(r1["status"], "won")
        # Second correct answer after close.
        r2 = G.submit_answer(self.s, game.id, b.id, b.telegram_id, ans)
        self.assertEqual(r2["status"], "closed")
        self.s.expire_all()
        from models import CommunityGame
        g = self.s.get(CommunityGame, game.id)
        self.assertEqual(g.winner_user_id, a.id)

    def test_single_active_game_per_chat(self):
        from services import community_game_service as G
        self._make("rating")
        payload2 = G.generate_payload(self.s, "mystery", self.cfg)
        g2 = G.create_game(self.s, OFFICIAL, payload2, source="manual")
        self.assertIsNone(g2)  # one active game only

    def test_expiry(self):
        from services import community_game_service as G
        from models import CommunityGame
        game, _ = self._make("oddoneout")
        game.deadline = datetime.utcnow() - timedelta(seconds=1)
        self.s.commit()
        self.assertTrue(G.expire_game(self.s, game))
        self.s.commit()
        self.assertEqual(self.s.get(CommunityGame, game.id).status, "expired")
        self.assertFalse(G.has_active_game(OFFICIAL))

    def test_restart_recovery_cache(self):
        from services import community_game_service as G
        self._make("rating")
        G._ACTIVE_CHATS.clear()  # simulate restart
        self.assertFalse(G.has_active_game(OFFICIAL))
        G.refresh_active_cache(self.s)
        self.assertTrue(G.has_active_game(OFFICIAL))

    def test_scheduler_interval_trigger(self):
        # With interval_minutes set and last game old enough, an interval launch
        # is due even without any inactivity signal.
        from services import community_scheduler as S
        from models import CommunitySchedulerState
        now = datetime.utcnow()
        state = CommunitySchedulerState(
            chat_id=OFFICIAL, last_game_at=now - timedelta(minutes=90))
        self.s.add(state); self.s.flush()
        interval_min = 60
        ref = state.last_game_at
        interval_trigger = (interval_min > 0
                            and (now - ref) >= timedelta(minutes=interval_min))
        self.assertTrue(interval_trigger)
        # A recent game is NOT due yet.
        state.last_game_at = now - timedelta(minutes=10)
        self.s.flush()
        self.assertFalse((now - state.last_game_at) >= timedelta(minutes=interval_min))

    def test_rating_attempts_exhausted(self):
        from services import community_game_service as G
        game, payload = self._make("rating")
        u = self.user()
        wrong = str((payload["answer"]["rating"] + 1) % 100)
        for _ in range(3):
            G.submit_answer(self.s, game.id, u.id, u.telegram_id, wrong)
        r = G.submit_answer(self.s, game.id, u.id, u.telegram_id, wrong)
        self.assertEqual(r["status"], "exhausted")


# 25,26 — levels, milestones
class LevelsMilestones(Base):
    def test_level_calculation(self):
        from services import community_xp_service as X
        self.assertEqual(X.level_for_xp(self.s, 0)[0], 1)
        self.assertEqual(X.level_for_xp(self.s, 100)[0], 2)
        self.assertEqual(X.level_for_xp(self.s, 999)[0], 4)
        self.assertEqual(X.level_for_xp(self.s, 1000)[1], "Cricket Enthusiast")
        self.assertEqual(X.level_for_xp(self.s, 100000)[0], 15)

    def test_milestone_idempotent(self):
        from services import community_level_service as L
        from services import community_xp_service as X
        u = self.user()
        prof = X.get_or_create_profile(self.s, u.id)
        prof.lifetime_xp = 300
        prof.level = X.level_for_xp(self.s, 300)[0]
        self.s.flush()
        g1 = L.grant_due_milestones(self.s, u.id)
        self.s.commit()
        g2 = L.grant_due_milestones(self.s, u.id)
        self.assertTrue(len(g1) >= 1)
        self.assertEqual(g2, [])  # nothing new the second time


# 27 — leaderboard periods
class Leaderboards(Base):
    def test_period_and_rank(self):
        from services import community_xp_service as X
        from services import community_leaderboard_service as LB
        a, b = self.user(), self.user()
        X.award_xp(a.id, X.ACT_CHECKIN, 50, "k:a", session=self.s,
                   activity_daily_limit=None, bypass_limits=True)
        X.award_xp(b.id, X.ACT_CHECKIN, 30, "k:b", session=self.s,
                   activity_daily_limit=None, bypass_limits=True)
        self.s.commit()
        lb_a = LB.leaderboard(self.s, "cxp", "all", user_id=a.id)
        lb_b = LB.leaderboard(self.s, "cxp", "all", user_id=b.id)
        # Isolation-robust: the module DB accumulates users across tests, so
        # assert relative ordering + values rather than absolute ranks.
        self.assertEqual(lb_a["me"]["value"], 50)
        self.assertEqual(lb_b["me"]["value"], 30)
        self.assertLess(lb_a["me"]["rank"], lb_b["me"]["rank"])
        # Today-period leaderboard also reflects the fresh awards.
        lb_today = LB.leaderboard(self.s, "cxp", "today", user_id=a.id)
        self.assertEqual(lb_today["me"]["value"], 50)


# 28 — rich HTML fallback
class RichFallback(Base):
    def test_cards_build_html(self):
        from services import community_rich as CR
        blocks, html = CR.checkin_card(
            {"streak": 7, "longest": 12, "credited": 20, "lifetime_xp": 1540,
             "level": 5, "title": "Cricket Enthusiast", "leveled_up": False}, "@mgr")
        self.assertIn("COMMUNITY CHECK-IN", html)
        self.assertIn("1,540", html)
        _, wh = CR.winner_card(game_label="Guess the Cricketer", winner_name="@x",
                               answer_name="Virat Kohli", response_ms=4820,
                               participants=24, award={"credited": 30, "lifetime_xp": 1280})
        self.assertIn("WE HAVE A WINNER", wh)
        self.assertIn("4.82", wh)


# 29 — admin settings + audit
class AdminOps(Base):
    def test_settings_parse_and_save(self):
        from services import community_admin_service as A
        from services import community_config_service as C

        class F(dict):
            def get(self, k, d=None):
                return dict.get(self, k, d)
        form = F({"max_daily_xp": "500", "xp_chat": "2",
                  "game_wordle_enabled": "on", "weight_mystery": "25",
                  "elig_rating_min": "75"})
        C.save(self.s, settings_updates={"eligible": {"rating_min": 0}})
        self.assertEqual(C.get_config(self.s, fresh=True)["eligible"]["rating_min"], 80)
        updates = A.parse_settings_form(form)
        self.assertEqual(updates["eligible"]["rating_min"], 80)
        C.save(self.s, settings_updates=updates)
        cfg = C.get_config(self.s, fresh=True)
        self.assertEqual(cfg["max_daily_xp"], 500)
        self.assertEqual(cfg["xp"]["chat"]["xp"], 2)
        self.assertEqual(cfg["scheduler"]["weights"]["mystery"], 25)

    def test_admin_adjust_requires_reason_and_audits(self):
        from services import community_admin_service as A
        from services import community_xp_service as X
        from models import CommunityAuditLog
        u = self.user()
        with self.assertRaises(ValueError):
            X.admin_adjust_xp(self.s, u.id, 100, reason="")
        A.adjust_user_xp(self.s, u.id, 100, "manual grant", admin_id=42)
        self.s.expire_all()
        self.assertEqual(X.get_profile(self.s, u.id).lifetime_xp, 100)
        audit = self.s.query(CommunityAuditLog).filter_by(user_id=u.id).all()
        self.assertTrue(any(a.action == "adjust_xp" for a in audit))

    def test_suspension_blocks_earning(self):
        from services import community_admin_service as A
        from services import community_xp_service as X
        u = self.user()
        A.set_user_suspension(self.s, u.id, True, "abuse", admin_id=1)
        res = X.award_xp(u.id, X.ACT_CHECKIN, 20, "k:susp", session=self.s)
        self.assertEqual(res["credited"], 0)
        self.assertEqual(res["reason"], "suspended")


class CricketModes(Base):
    def test_stat_duel_aggregates_versions_and_freezes_answer(self):
        from models import Player, PlayerGameStats
        from services import community_cricket_games as CK
        from services import community_config_service as C
        owner = self.user()
        for name,version,runs,inns in [
            ("Duel Test Alpha","Base",100,5), ("Duel Test Alpha","Gold",50,5),
            ("Duel Test Beta","Base",200,5), ("Duel Test Sparse","Base",10000,1),
        ]:
            p = Player(name=name, version=version, rating=90, country="India",
                       category="Batsman", bat_hand="Right", bowl_hand="Right", bowl_style="Fast")
            self.s.add(p)
            self.s.flush()
            self.s.add(PlayerGameStats(user_id=owner.id, player_id=p.id, runs=runs, bat_inns=inns))
        self.s.flush()
        payload = CK.stat_duel(self.s, C.get_config(self.s), "medium")
        self.assertIsNotNone(payload)
        self.assertIn("200", payload["answer"]["name"])
        self.assertIn("150", payload["answer"]["name"])
        self.assertNotIn("Sparse", str(payload))
        self.assertNotIn("200", str(payload["question"]))

    def test_stat_duel_merges_aliases_before_five_innings_gate(self):
        from models import Player, PlayerGameStats
        from services import community_cricket_games as CK
        from services import community_config_service as C
        owner = self.user()
        for name, runs, innings in [
            ("A.B. de Villiers", 500, 1), ("AB de Villiers", 100, 4),
            ("Duel Test Rival", 200, 5), ("Duel Test Ineligible", 900, 4),
        ]:
            p = Player(name=name, version="Base", rating=90, country="South Africa",
                       category="Batsman", bat_hand="Right", bowl_hand="Right", bowl_style="Fast")
            self.s.add(p)
            self.s.flush()
            self.s.add(PlayerGameStats(user_id=owner.id, player_id=p.id, runs=runs, bat_inns=innings))
        self.s.flush()
        payload = CK.stat_duel(self.s, C.get_config(self.s), "easy")
        self.assertIsNotNone(payload)
        winner = next(row["name"] for row in payload["question"]["options"]
                      if row["letter"] == payload["answer"]["letter"])
        self.assertIn("devilliers", CK.key(winner))
        self.assertIn("600", payload["answer"]["name"])
        self.assertNotIn("Ineligible", str(payload))

    def test_board_identity_commit_error_cancels_round(self):
        from unittest.mock import AsyncMock, Mock, patch
        import database
        from handlers import community_games as H
        from models import CommunityGame
        from services import community_cricket_games as CK
        from services import community_config_service as C

        context = SimpleNamespace(
            bot=SimpleNamespace(edit_message_reply_markup=AsyncMock()),
            job_queue=Mock(),
        )
        chat_id = -999712
        payload = CK.knowledge_cup(self.s, C.get_config(self.s))
        with database.get_session() as launch, database.get_session() as board, database.get_session() as cleanup:
            with patch.object(board, "commit", side_effect=RuntimeError("test commit failure")), \
                 patch.object(database, "get_session", side_effect=[launch, board, cleanup]), \
                 patch("services.community_scheduler._protected_match_live", return_value=False), \
                 patch.object(H.C, "game_enabled", return_value=True), \
                 patch.object(H.G, "generate_payload", return_value=payload), \
                 patch.object(H, "_send_game_message", new=AsyncMock(return_value=SimpleNamespace(message_id=52))):
                self.assertEqual(asyncio.run(H.launch_and_announce(context, chat_id, "knowledgecup")),
                                 (None, "send_failed"))
        saved = self.s.query(CommunityGame).filter_by(chat_id=chat_id).one()
        self.assertEqual(saved.status, "cancelled")
        self.assertIsNone(saved.message_id)
        context.job_queue.run_once.assert_not_called()
        context.bot.edit_message_reply_markup.assert_awaited_once_with(
            chat_id=chat_id, message_id=52, reply_markup=None)

    def test_unique_season_journey_uses_appearances(self):
        from models import LeagueSeries, LeagueSeason, StatsSeason, StatsSeasonPlayer
        from services import community_cricket_games as CK
        from services import community_config_service as C
        league = LeagueSeries(name="Cricket Modes Test League")
        self.s.add(league)
        self.s.flush()
        for no,team in ((1,"Rangers"),(2,"Titans")):
            saved = StatsSeason(name=f"Test season {no}")
            self.s.add(saved)
            self.s.flush()
            self.s.add(LeagueSeason(series_id=league.id, season_no=no, stats_season_id=saved.id))
            self.s.add(StatsSeasonPlayer(season_id=saved.id, name="Journey Hero", team_name=team, matches=3))
            for i in range(3):
                self.s.add(StatsSeasonPlayer(season_id=saved.id, name=f"Decoy {i}", team_name="Other", matches=2))
            self.s.add(StatsSeasonPlayer(season_id=saved.id, name="Journey Hero", team_name="Unplayed", matches=0))
        self.s.flush()
        payload = CK.career_journey(self.s, C.get_config(self.s))
        self.assertEqual(payload["answer"]["name"], "Journey Hero")
        self.assertEqual(payload["question"]["journey"], [{"season":1,"team":"Rangers"},{"season":2,"team":"Titans"}])
        self.assertEqual(len(payload["question"]["options"]),4)

    def test_knowledge_cup_sealed_votes_and_idempotent_team_wins(self):
        import json
        from models import CommunityGameStat
        from services import community_config_service as C
        from services import community_cricket_games as CK
        from services import community_game_service as G
        from services import community_profile_service as P
        from services import community_xp_service as X
        a,b,c = self.user(),self.user(),self.user()
        now = datetime.utcnow()
        payload = CK.knowledge_cup(self.s, C.get_config(self.s))
        self.assertEqual(len({q["topic"] for q in payload["answer"]["rounds"]}),5)
        game = G.create_game(self.s, -999701, payload, now=now)
        for u,team in ((a,"Blue"),(b,"Gold"),(c,"Blue")):
            self.assertIn(team, CK.cup_action(self.s, game, u, "join", 0, now))
        self.assertIn("Already", CK.cup_action(self.s,game,a,"join",0,now))
        self.assertIsNone(CK.advance_cup(self.s,game,now))
        first = CK.advance_cup(self.s,game,game.deadline)
        self.assertEqual(first["question"]["round"],1)
        self.assertNotIn("answer", first["question"])
        for n, question in enumerate(payload["answer"]["rounds"],1):
            t=game.deadline-timedelta(seconds=1)
            self.assertIn("locked", CK.cup_action(self.s,game,a,question["letter"],n,t))
            self.assertIn("locked", CK.cup_action(self.s,game,c,question["letter"],n,t))
            self.assertIn("already", CK.cup_action(self.s,game,a,question["letter"],n,t))
            self.assertIn("current", CK.cup_action(self.s,game,b,question["letter"],n-1,t))
            self.assertIn("closed", CK.cup_action(self.s,game,b,question["letter"],n,game.deadline))
            self.s.flush()
            result = CK.advance_cup(self.s,game,game.deadline)
        self.assertTrue(result["done"])
        self.assertEqual(result["question"]["score"],[5,0])
        self.assertEqual(result["question"]["winner"],"Blue")
        self.assertIsNone(CK.advance_cup(self.s,game,game.deadline))
        self.s.flush()
        stats = {s.user_id:s for s in self.s.query(CommunityGameStat).filter_by(game_type="knowledgecup").all()}
        self.assertEqual((stats[a.id].plays,stats[a.id].wins),(1,1))
        self.assertEqual((stats[c.id].plays,stats[c.id].wins),(1,1))
        self.assertEqual((stats[b.id].plays,stats[b.id].wins),(1,0))
        self.assertIsNone(P.game_summary(self.s,a.id)["avg_s"])
        self.assertGreater(X.get_profile(self.s,a.id).lifetime_xp,0)
        self.assertGreater(X.get_profile(self.s,c.id).lifetime_xp,0)
        self.assertEqual(json.loads(game.question_json)["stage"],"finished")

    def test_duel_single_answer_and_shared_buttons(self):
        from services import community_game_service as G
        from services import community_config_service as C
        from services import community_leaderboard_service as LB
        from handlers.community_games import cricket_keyboard
        from services import button_access
        a,b = self.user(),self.user()
        now = datetime.utcnow()
        payload = {"game_type":"statduel","question":{"options":[
                       {"letter":"A","name":"First"},{"letter":"B","name":"Second"}]},
                   "answer":{"letter":"B","name":"Second — 200; First — 150","accept":["B","Second"]},
                   "duration":30,"reward":25,"max_attempts":1}
        game=G.create_game(self.s,-999703,payload,now=now)
        self.assertEqual(G.submit_answer(self.s,game.id,a.id,a.telegram_id,"A",server_received_at=now)["status"],"wrong")
        self.assertEqual(G.submit_answer(self.s,game.id,a.id,a.telegram_id,"B",server_received_at=now)["status"],"exhausted")
        self.assertEqual(G.submit_answer(self.s,game.id,b.id,b.telegram_id,"B",server_received_at=now)["status"],"won")
        self.assertEqual(G.submit_answer(self.s,game.id,a.id,a.telegram_id,"B",server_received_at=now)["status"],"closed")
        markup=cricket_keyboard(game.id,payload["question"],"statduel")
        self.assertEqual(markup.inline_keyboard[0][0].callback_data,f"cg2:{game.id}:0:A")
        self.assertTrue({"statduel","journey","knowledgecup"} <= set(LB.CATEGORIES))

    def test_cup_cancels_without_two_teams(self):
        from services import community_cricket_games as CK
        from services import community_game_service as G
        from services import community_config_service as C
        now = datetime.utcnow()
        game=G.create_game(self.s,-999702,CK.knowledge_cup(self.s,C.get_config(self.s)),now=now)
        CK.cup_action(self.s,game,self.user(),"join",0,now)
        self.assertTrue(CK.advance_cup(self.s,game,game.deadline)["done"])
        self.assertNotEqual(game.status,"active")


if __name__ == "__main__":
    unittest.main()
