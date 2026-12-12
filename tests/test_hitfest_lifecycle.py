"""HitFest 2.0 — persistent lifecycle + engine integration tests.

Runs against a throwaway SQLite database using the same single-registry swap
the Community Arena suite uses (re-importing ``models`` would build a second
mapper registry and corrupt cross-suite queries). Covers:

  * real 92+ OVR player selection (filter + split + shortfall report),
  * end-to-end lifecycle progression that frees the global match-protection
    slot at competitive completion and reaches ``completed``,
  * idempotent reward distribution (a second award credits nothing new),
  * the V4 engine path producing legal, normalised deliveries.
"""
import os
import tempfile
import time
import unittest

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

_PATH = None
_ENGINE = None
_SAVED_FACTORY = None
_SAVED_ENGINE = None
CHAT = -1001999000


def setUpModule():
    global _PATH, _ENGINE, _SAVED_FACTORY, _SAVED_ENGINE
    import database
    import models  # noqa: F401  (register tables on the existing registry)
    import models_community  # noqa: F401
    import models_hitfest  # noqa: F401
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tmp:
        _PATH = tmp.name
    _SAVED_FACTORY, _SAVED_ENGINE = database.SessionLocal, database.engine
    try:
        _ENGINE = create_engine(f"sqlite:///{_PATH}",
                                connect_args={"check_same_thread": False})
        database.Base.metadata.create_all(_ENGINE)
        database.SessionLocal = sessionmaker(bind=_ENGINE, autoflush=False,
                                             autocommit=False)
        database.engine = _ENGINE
        database._seed_community_arena()
        _seed_players()
        _seed_users()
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


def _seed_players():
    """A spread of ratings so the 92+ filter has something to include/exclude."""
    from database import get_session
    from models import Player
    s = get_session()
    try:
        rows = []
        # Twelve 92+ batters, eight 92+ bowlers, plus sub-92 and career noise.
        for i in range(12):
            rows.append(Player(name=f"Bat{i}", rating=92 + (i % 6), category="Batsman",
                               country="IN", bat_hand="Right", bowl_hand="Right",
                               bowl_style="Medium Pacer", bat_rating=92 + (i % 6),
                               bowl_rating=20, is_active=True, is_career=False))
        for i in range(8):
            rows.append(Player(name=f"Bowl{i}", rating=92 + (i % 5), category="Bowler",
                               country="AU", bat_hand="Right", bowl_hand="Right",
                               bowl_style="Right-arm Fast", bat_rating=30,
                               bowl_rating=92 + (i % 5), is_active=True, is_career=False))
        # Excluded: sub-92, inactive, career.
        rows.append(Player(name="LowBat", rating=88, category="Batsman", country="IN",
                           bat_hand="Right", bowl_hand="Right", bowl_style="Medium Pacer",
                           bat_rating=88, bowl_rating=20, is_active=True, is_career=False))
        rows.append(Player(name="InactiveStar", rating=99, category="Batsman", country="IN",
                           bat_hand="Right", bowl_hand="Right", bowl_style="Medium Pacer",
                           bat_rating=99, bowl_rating=20, is_active=False, is_career=False))
        rows.append(Player(name="CareerStar", rating=99, category="Bowler", country="IN",
                           bat_hand="Right", bowl_hand="Right", bowl_style="Right-arm Fast",
                           bat_rating=30, bowl_rating=99, is_active=True, is_career=True))
        s.add_all(rows)
        s.commit()
    finally:
        s.close()


USERS = []


def _seed_users():
    from database import get_session
    from models import User
    s = get_session()
    try:
        for tg in (970_100_001, 970_100_002):
            u = User(telegram_id=tg, first_name=f"U{tg}")
            s.add(u)
            s.flush()
            USERS.append(u.id)
        s.commit()
    finally:
        s.close()


class PlayerSelectionTests(unittest.TestCase):
    def test_filter_split_and_shortfall(self):
        from services import hitfest_players as P
        bats, short = P.pick_batters(5, seed=1)
        self.assertEqual(short, 0)
        self.assertEqual(len(bats), 5)
        for c in bats:
            self.assertGreaterEqual(c["rating"], 92)
            self.assertNotIn(c["name"], ("LowBat", "InactiveStar", "CareerStar"))
        bowls, bshort = P.pick_bowlers(4, seed=1)
        self.assertEqual(bshort, 0)
        for c in bowls:
            self.assertGreaterEqual(c["rating"], 92)
        # Deterministic for a given seed.
        self.assertEqual([c["pid"] for c in P.pick_batters(5, seed=1)[0]],
                         [c["pid"] for c in bats])

    def test_shortfall_is_reported_not_raised(self):
        from services import hitfest_players as P
        picks, short = P.pick_batters(999, seed=2)
        self.assertGreater(short, 0)
        self.assertEqual(len(picks), 12)      # all available 92+ batters, no crash


class LifecycleTests(unittest.TestCase):
    def _new_battle(self):
        from services import hitfest_service as S
        from services import hitfest_engine as E
        b = S.load(chat=CHAT)
        if b:                                 # clear any leftover slot
            S.save(b, "cancelled", 0)
        b = S.create(CHAT, owner=USERS[0])
        st = b["state"]
        st["mode"] = "classic"
        st["overs"] = 1
        st["players"] = [E.participant(970_100_001, USERS[0], "Alice"),
                         E.participant(970_100_002, USERS[1], "Bob")]
        S.save(b, "registration", int(time.time()) + 30)
        return S.load(battle_id=b["id"])

    def _drive(self, bid, stop_at=None, manual=True, cap=400):
        """Advance the battle through the lifecycle until ``completed`` (or
        ``stop_at``). Plays live rounds manually so rewards are eligible."""
        from services import hitfest_service as S
        from services import hitfest_engine as E
        for _ in range(cap):
            b = S.load(battle_id=bid)
            st = b["status"]
            if st == stop_at or st == "completed":
                return b
            now = int(time.time())
            if st == "registration":
                S.begin(b, now)
            elif st in ("reg_closed", "allocation", "ready_check", "prediction",
                        "batting_order", "results", "rewarding", "awards"):
                S.next_phase(b, now)
            elif st == "active":
                state = b["state"]
                while not E.over_done(state):
                    E.simulate(state, "Drive", manual=manual)
                S.advance(b, now)
            else:
                self.fail(f"stuck in unexpected status {st!r}")
        self.fail("lifecycle did not complete within cap")

    def test_full_progression_frees_slot_and_completes(self):
        from services import hitfest_service as S
        b = self._new_battle()
        bid = b["id"]
        # Allocation should pick the V4 engine (DB has enough 92+ players).
        mid = self._drive(bid, stop_at="active")
        self.assertEqual(mid["state"].get("engine"), "v4")
        self.assertTrue(all(p.get("superstar") for p in mid["state"]["players"]))
        self.assertTrue(mid["state"].get("frozen"))
        self.assertTrue(mid["state"].get("prediction_closed"))
        # At competitive completion (results) the global slot is freed.
        res = self._drive(bid, stop_at="results")
        self.assertIsNone(S.load(chat=CHAT))              # slot released
        self.assertIsNotNone(S.load(battle_id=bid))       # battle still sweepable
        # The async tail reaches completed with recorded rewards.
        done = self._drive(bid)
        self.assertEqual(done["status"], "completed")
        self.assertIn("rewards", done["state"])
        self.assertTrue(done["state"].get("community_awards_done"))

    def test_invalid_transition_is_rejected(self):
        from services import hitfest_service as S
        b = self._new_battle()
        self.assertFalse(S.transition(b, "completed"))    # registration ↛ completed
        self.assertEqual(S.load(battle_id=b["id"])["status"], "registration")
        S.save(b, "cancelled", 0)

    def test_reward_distribution_is_idempotent(self):
        from services import hitfest_service as S
        from models import CommunityXPLedger
        from database import get_session
        b = self._new_battle()
        bid = b["id"]
        rewarding = self._drive(bid, stop_at="rewarding")
        self.assertEqual(rewarding["status"], "rewarding")
        self.assertTrue(S.award(rewarding))
        first = dict(rewarding["state"]["rewards"])
        self.assertTrue(first)                            # someone was credited
        s = get_session()
        try:
            n1 = s.query(CommunityXPLedger).filter(
                CommunityXPLedger.event_key.like(f"hitfest:{bid}:%")).count()
        finally:
            s.close()
        # A second award on a reloaded battle credits nothing new.
        again = S.load(battle_id=bid)
        self.assertTrue(S.award(again))
        self.assertEqual(again["state"]["rewards"], first)
        s = get_session()
        try:
            n2 = s.query(CommunityXPLedger).filter(
                CommunityXPLedger.event_key.like(f"hitfest:{bid}:%")).count()
        finally:
            s.close()
        self.assertEqual(n1, n2)
        self._drive(bid)                                  # finish cleanly


class V4EngineTests(unittest.TestCase):
    def test_v4_resolver_produces_legal_normalised_deliveries(self):
        from services import hitfest_ball as B
        from services import hitfest_players as P
        bat = P.pick_batters(1, seed=5)[0][0]
        bowl = P.pick_bowlers(1, seed=5)[0][0]
        import random
        random.seed(11)
        legal = runs = wkts = 0
        history = []
        seen_legal = 0
        for _ in range(12):
            oc = B.resolve(bat, bowl, "Flat", shot="Drive", variation="Good Length",
                           length="Good Length", legal=legal, runs=runs, wickets=wkts,
                           history=history, striker_key=0)
            self.assertIn(oc.get("type"), ("run", "wicket", "extra"))
            r = int(oc.get("runs") or 0)
            self.assertGreaterEqual(r, 0)
            is_legal = oc.get("type") != "extra" or (
                (oc.get("extra_type") or "").lower() not in ("wide", "no ball"))
            history.append(dict(legal=is_legal, runs=r, batter=0,
                                variation="Good Length", length="Good Length"))
            runs += r
            if is_legal:
                legal += 1
                seen_legal += 1
            if oc.get("batter_out"):
                wkts += 1
        self.assertGreater(seen_legal, 0)


if __name__ == "__main__":
    unittest.main()
