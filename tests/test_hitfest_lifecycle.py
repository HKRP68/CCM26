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
import asyncio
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
    def _new_battle(self, overs=1):
        from services import hitfest_service as S
        from services import hitfest_engine as E
        b = S.load(chat=CHAT)
        if b:                                 # clear any leftover slot
            S.save(b, "cancelled", 0)
        b = S.create(CHAT, owner=USERS[0])
        st = b["state"]
        st["mode"] = "classic"
        st["overs"] = overs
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
        S.message_ids(res, rendered_revision=res["revision"])
        self.assertIn(bid, S.due())
        # The async tail reaches completed with recorded rewards.
        done = self._drive(bid)
        self.assertEqual(done["status"], "completed")
        self.assertIn("rewards", done["state"])
        self.assertTrue(done["state"].get("community_awards_done"))

    def test_ranked_battle_completion_runs_progression_pipeline(self):
        # A completed ranked Classic battle drives the Topic 29–33 completion
        # hook (_post_complete): RP is applied for the manual participants and the
        # fact rows are materialised — proving the pipeline is wired end-to-end.
        from services import hitfest_service as S
        b = self._new_battle(overs=1)
        st = b["state"]
        st["ranked"] = True
        st["format"] = "super_over"
        S.save(b, b["status"], b["deadline"])
        done = self._drive(b["id"])
        self.assertEqual(done["status"], "completed")
        for uid in (USERS[0], USERS[1]):
            prof = S.ranked_profile(uid, CHAT)
            self.assertIsNotNone(prof, f"no RP profile for {uid}")
            self.assertEqual(prof["ranked_battles"], 1)
        # RP is zero-sum within the battle and both are still provisional.
        self.assertTrue(S.ranked_profile(USERS[0], CHAT)["provisional"])

    def test_casual_battle_completion_applies_no_rp(self):
        from services import hitfest_service as S
        b = self._new_battle(overs=1)       # no ranked flag / format → casual
        done = self._drive(b["id"])
        self.assertEqual(done["status"], "completed")
        self.assertIsNone(S.ranked_profile(USERS[0], CHAT))

    def test_completed_progression_survives_failure_and_render(self):
        from services import hitfest_service as S
        from handlers.hitfest import _sweep_one
        from unittest.mock import patch
        b = self._new_battle()
        with patch.object(S, "advance_challenges", side_effect=RuntimeError("offline")):
            done = self._drive(b["id"])
        self.assertTrue(done["progression_pending"])
        S.message_ids(done, rendered_revision=done["revision"])
        self.assertIn(b["id"], S.due())
        self.assertFalse(_sweep_one(b["id"])["progression_pending"])
        self.assertNotIn(b["id"], S.due())

    def test_completed_battle_has_replay_evidence_and_highlights(self):
        # Topic 36: a completed battle carries the self-contained replay evidence
        # (the model stamp + per-delivery confidence), yields a numbered highlights
        # reel, and renders a paginated replay that NEVER re-simulates a ball.
        from unittest import mock
        from services import hitfest_service as S
        from services import hitfest_highlights as HL
        from handlers import hitfest as H
        b = self._new_battle(overs=2)
        done = self._drive(b["id"])
        self.assertEqual(done["status"], "completed")
        st = done["state"]
        # Evidence: the probability model version is stamped once for the battle,
        # and every committed delivery carries its confidence snapshot.
        self.assertTrue(st.get("model"))
        all_deliveries = [d for p in st["players"] for d in p.get("deliveries", [])]
        self.assertTrue(all_deliveries)
        self.assertTrue(all("conf" in d for d in all_deliveries))
        # Highlights are evidence-gated and end on the champion/standings line.
        reel = HL.highlights(st)
        self.assertTrue(reel)
        self.assertTrue(reel[-1].startswith(("Champion crowned", "Honours shared")))
        # The latest-completed helper loads exactly this battle (no history scan).
        latest = S.latest_completed(CHAT)
        self.assertEqual(latest["id"], done["id"])
        # The replay screen renders from stored deliveries with the engine made to
        # explode on any resolve — proving replay is pure re-display.
        rows = HL.replay_balls(st)
        self.assertEqual(len(rows), len(all_deliveries))
        with mock.patch("services.hitfest_ball.resolve",
                        side_effect=AssertionError("replay must not re-simulate")):
            blocks0, fb0, mk0 = H._replay_view(CHAT, 970_100_001, done["id"], 0)
            blocks1, fb1, mk1 = H._replay_view(CHAT, 970_100_001, done["id"], 1)
        self.assertIn("HIGHLIGHTS", fb0)
        self.assertIn("BALL-BY-BALL", fb1)

    def test_replay_view_rejects_a_foreign_or_missing_battle(self):
        from handlers import hitfest as H
        blocks, fb, mk = H._replay_view(CHAT, 970_100_001, 9_999_999, 0)
        self.assertIn("isn't available", fb)

    def test_casual_condition_is_persisted_and_never_rerolled(self):
        # Topic 34: a Casual menu pick is honoured, stamped with cond_v, applied
        # to the pitch, and never re-rolled once committed.
        from services import hitfest_service as S
        b = self._new_battle(overs=1)
        b["state"]["condition"] = "spin_attack"      # host's Casual pick
        S.save(b, b["status"], b["deadline"])
        mid = self._drive(b["id"], stop_at="active")
        st = mid["state"]
        self.assertEqual(st.get("condition"), "spin_attack")
        self.assertEqual(st.get("cond_v"), 1)
        self.assertEqual(st.get("pitch"), "Dusty")   # condition set the surface
        # Re-running next_phase cannot re-pick (guarded by cond_v).
        before = st.get("condition")
        S.next_phase(S.load(battle_id=b["id"]), int(time.time()))
        self.assertEqual(S.load(battle_id=b["id"])["state"].get("condition"), before)
        S.save(mid, "cancelled", 0)

    def test_ranked_condition_is_controlled_and_ranked_safe(self):
        # Topic 34: Ranked ignores any menu pick and draws from the ranked-safe
        # subset (never nightmare_over / full_toss_festival).
        from services import hitfest_service as S
        from services import hitfest_conditions as COND
        b = self._new_battle(overs=1)
        b["state"]["ranked"] = True
        b["state"]["condition"] = "nightmare_over"   # must be ignored for ranked
        S.save(b, b["status"], b["deadline"])
        mid = self._drive(b["id"], stop_at="active")
        self.assertIn(mid["state"].get("condition"), COND.RANKED_SAFE)
        S.save(mid, "cancelled", 0)

    def test_condition_keeps_bowlers_92plus_and_shares_one_schedule(self):
        # Topic 34: a bowler-bias condition never drops below 92+ (tops up from
        # the full pool when the biased type is short), and the prepared schedule
        # is the single shared challenge every manager faces that round.
        from services import hitfest_service as S
        b = self._new_battle(overs=1)
        b["state"]["condition"] = "pace_assault"
        S.save(b, b["status"], b["deadline"])
        mid = self._drive(b["id"], stop_at="active")
        st = mid["state"]
        self.assertTrue(st.get("schedule"))
        self.assertEqual(len(st["schedule"]), st["overs"])   # one entry per round
        for bl in st["bowlers"]:
            self.assertGreaterEqual(bl["rating"], 92)        # 92+ preserved
        S.save(mid, "cancelled", 0)

    def test_power_card_battle_is_quarantined_from_standard_records(self):
        # Topic 35: a power-card (MODIFIED) battle flags its fact rows modified=1
        # and is excluded from the standard leaderboard, career and ranked RP.
        # Built in a DEDICATED chat so the assertions are isolation-proof (no
        # other test's standard rows live there).
        from services import hitfest_service as S
        from services import hitfest_engine as E
        from services import hitfest_powercards as PC
        from database import get_session
        from models_hitfest import HitFestManagerStat
        pchat = CHAT - 7
        b = S.create(pchat, owner=USERS[0])
        st = b["state"]
        st.update(mode="classic", overs=1, power_cards=True, ranked=True,
                  format="super_over")
        st["players"] = [E.participant(970_100_001, USERS[0], "Alice"),
                         E.participant(970_100_002, USERS[1], "Bob")]
        S.save(b, "registration", int(time.time()) + 30)
        bid = b["id"]
        # Drive to active, then arm + use a card so the battle is modified.
        for _ in range(60):
            cur = S.load(battle_id=bid)
            if cur["status"] == "active":
                break
            now = int(time.time())
            S.begin(cur, now) if cur["status"] == "registration" else S.next_phase(cur, now)
        mid = S.load(battle_id=bid)
        self.assertTrue(mid["state"].get("power_cards"))
        PC.activate(E.active(mid["state"]).setdefault("cards", PC.new_state()),
                    "double_impact", round_idx=0)
        S.save(mid, "active", mid["deadline"])
        # Finish the battle.
        for _ in range(60):
            cur = S.load(battle_id=bid)
            if cur["status"] == "completed":
                break
            now = int(time.time())
            if cur["status"] == "active":
                stt = cur["state"]
                while not E.over_done(stt):
                    E.simulate(stt, "Drive", manual=True)
                S.advance(cur, now)
            else:
                S.next_phase(cur, now)
        self.assertEqual(S.load(battle_id=bid)["status"], "completed")
        s = get_session()
        try:
            rows = s.query(HitFestManagerStat).filter_by(battle_id=bid).all()
            self.assertTrue(rows)
            self.assertTrue(all(r.modified == 1 for r in rows))     # quarantined
        finally:
            s.close()
        # … excluded from the standard leaderboard and career, and never rated.
        board = S.leaderboard("credited_runs", chat=pchat)
        self.assertEqual(board[0] if isinstance(board, tuple) else board, [])
        self.assertIsNone(S.career(USERS[0], pchat))
        self.assertIsNone(S.ranked_profile(USERS[0], pchat))

    def test_power_cards_never_enabled_in_ranked(self):
        # Topic 35: even with the admin flag on, a Ranked battle gets no cards.
        from services import hitfest_service as S
        from services import community_config_service as CC
        from database import get_session
        s = get_session()
        try:
            CC.save(s, settings_updates={"hitfest": {"power_cards_enabled": True}})
        finally:
            s.close()
        CC.invalidate()
        try:
            b = self._new_battle(overs=1)
            b["state"]["ranked"] = True
            b["state"]["format"] = "super_over"
            S.save(b, b["status"], b["deadline"])
            mid = self._drive(b["id"], stop_at="active")
            self.assertFalse(mid["state"].get("power_cards"))   # off in ranked
            S.save(mid, "cancelled", 0)
        finally:
            s = get_session()
            try:
                CC.save(s, settings_updates={"hitfest": {"power_cards_enabled": False}})
            finally:
                s.close()
            CC.invalidate()

    def test_allocation_gives_real_distinct_trios_and_opens_innings(self):
        # Topic 9: each manager gets three real 92+ cricketers with distinct
        # identities; Topic 13: the first manager's innings is open at `active`.
        from services import hitfest_service as S
        b = self._new_battle()
        mid = self._drive(b["id"], stop_at="active")
        st = mid["state"]
        self.assertEqual(st.get("engine"), "v4")
        for p in st["players"]:
            self.assertEqual(len(p["trio"]), 3)
            self.assertEqual(len({c["base_id"] for c in p["trio"]}), 3)   # distinct cricketers
            for c in p["trio"]:
                self.assertGreaterEqual(c["rating"], 92)                  # always 92+
            self.assertEqual(p["superstar"], p["trio"][0])
        self.assertIsNotNone(st.get("innings"))
        self.assertTrue(st.get("bowlers") and st["bowlers"][0]["rating"] >= 92)
        S.save(mid, "cancelled", 0)

    def test_allocation_blocks_and_reports_when_pool_insufficient(self):
        # Topic 9 (user-confirmed): never allocate below 92 — report and stop.
        from services import hitfest_service as S
        from services import hitfest_players as P
        b = self._new_battle()
        now = int(time.time())
        S.begin(b, now)                                   # → reg_closed
        b = S.load(battle_id=b["id"]); S.next_phase(b, now)   # → allocation
        b = S.load(battle_id=b["id"])
        orig = P.pick_trios
        P.pick_trios = lambda n, seed: ([], 2)            # force a shortfall
        try:
            S.next_phase(b, now)                          # allocate → blocked → cancelled
        finally:
            P.pick_trios = orig
        after = S.load(battle_id=b["id"])
        self.assertEqual(after["status"], "cancelled")
        self.assertIn("elite pool", (after["state"].get("blocked_reason") or "").lower())
        self.assertIsNone(S.load(chat=CHAT))              # slot freed

    def test_full_battle_records_individual_scorecards_and_bowling_figures(self):
        from services import hitfest_service as S
        from services import hitfest_engine as E
        done = self._drive(self._new_battle()["id"])
        self.assertEqual(done["status"], "completed")
        for p in done["state"]["players"]:
            self.assertTrue(p["rounds"])                  # round-innings recorded
            self.assertTrue(E.batter_totals(p))           # per-batsman scorecard
        self.assertTrue(E.bowling_figures(done["state"]))  # AI bowling figures

    def test_multi_over_scores_aggregate_across_rounds(self):
        from services import hitfest_engine as E
        done = self._drive(self._new_battle(overs=2)["id"])
        self.assertEqual(done["status"], "completed")
        for p in done["state"]["players"]:
            self.assertEqual(len(p["rounds"]), 2)         # every manager bats every round
            self.assertEqual(E.total(p), sum(r["runs"] for r in p["rounds"]))

    def test_timeout_auto_plays_a_single_delivery_in_a_live_battle(self):
        # Topic 14: in a real allocated V4 battle, a missed delivery resolves
        # exactly one ball (marked auto-played), not the whole over.
        from services import hitfest_service as S
        from services import hitfest_engine as E
        mid = self._drive(self._new_battle()["id"], stop_at="active")
        state = mid["state"]
        p = E.active(state)
        self.assertEqual(len(state["over"]), 0)
        E.auto_delivery(state, source="timeout")
        self.assertEqual(len(state["over"]), 1)        # one ball only
        self.assertTrue(state["over"][-1]["auto"])
        self.assertEqual(state["over"][-1]["source"], "timeout")
        self.assertEqual(p["missed"], 1)
        self.assertFalse(E.over_done(state))           # over continues
        S.save(mid, "cancelled", 0)

    def test_auto_only_battle_completes_without_ranked_rewards(self):
        # Topic 14: a battle played entirely to the clock (no manual shots)
        # completes but credits no one — ranked rewards require manual play.
        from services import hitfest_engine as E
        done = self._drive(self._new_battle()["id"], manual=False)
        self.assertEqual(done["status"], "completed")
        self.assertEqual(done["state"]["rewards"], {})
        for p in done["state"]["players"]:
            self.assertTrue(p["balls"])                # balls were faced …
            self.assertEqual(p["manual"], 0)           # … but none played manually
            self.assertFalse(E.manual_ok(p))

    def test_render_live_battle_centre_blocks_and_fallback(self):
        # Topic 15: the live renderer emits native blocks (table + details) and a
        # compact valid HTML fallback carrying the first-screen numbers, for both
        # 1- and 5-round Classic, at active and at completed.
        from handlers import hitfest as H
        from services import rich_message_html as HT
        from services import hitfest_engine as E
        for overs in (1, 5):
            bid = self._new_battle(overs=overs)["id"]
            mid = self._drive(bid, stop_at="active")
            blocks, fallback = H.render(mid)
            self.assertTrue(blocks and isinstance(fallback, str) and fallback)
            htmlout = HT.render(blocks)
            self.assertIn("HITFEST ARENA", fallback)
            self.assertIn(f'#{bid}', fallback)
            self.assertIn("THIS OVER", fallback)
            self.assertIn(E.active(mid["state"])["name"], fallback)
            self.assertIn("<table", htmlout)       # at-the-crease / standings tables
            self.assertIn("<details", htmlout)     # collapsed detail sections
            if overs == 5:
                self.assertIn("Round 1/5", fallback)
                self.assertIn("Previous rounds", fallback)
            else:
                self.assertNotIn("Previous rounds", fallback)   # hidden in 1-over
            done = self._drive(bid)
            dblocks, dfallback = H.render(done)
            self.assertEqual(done["status"], "completed")
            self.assertTrue(dblocks and dfallback)
            self.assertIsNotNone(H.keyboard(done))               # final Rules keyboard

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


class MatchProtectionTests(unittest.TestCase):
    """Topic 8 — global one-game mutual exclusion, both directions + group."""

    def _battle_with(self, *user_ids, status="active"):
        from services import hitfest_service as S
        from services import hitfest_engine as E
        old = S.load(chat=CHAT)
        if old:
            S.save(old, "cancelled", 0)
        b = S.create(CHAT, owner=user_ids[0])
        b["state"]["players"] = [E.participant(900 + uid, uid, f"P{uid}")
                                 for uid in user_ids]
        b["state"]["mode"], b["state"]["overs"] = "classic", 1
        S.save(b, status, int(time.time()) + 120)
        return S.load(battle_id=b["id"])

    def tearDown(self):
        from services import hitfest_service as S
        b = S.load(chat=CHAT)
        if b:
            S.save(b, "cancelled", 0)
        # Clear any CMU match rows the test created.
        from database import get_session
        from models import Match
        s = get_session()
        try:
            s.query(Match).delete()
            s.commit()
        finally:
            s.close()

    def test_reverse_protection_gameplay_sees_hitfest_roster_does_not(self):
        from handlers.match import _active_match_for_user
        from database import get_session
        self._battle_with(USERS[0], USERS[1])
        s = get_session()
        try:
            # Gameplay gate (include_events=True) is blocked …
            busy = _active_match_for_user(s, USERS[0], include_events=True)
            self.assertIsNotNone(busy)
            self.assertIsNotNone(getattr(busy, "hitfest", None))
            # … roster/shop lock (neither flag) stays free.
            self.assertIsNone(_active_match_for_user(s, USERS[0]))
            self.assertIsNone(
                _active_match_for_user(s, USERS[0], include_hitfest=False))
        finally:
            s.close()

    def test_reverse_protection_released_at_results(self):
        from handlers.match import _active_match_for_user
        from services import hitfest_service as S
        from database import get_session
        b = self._battle_with(USERS[0], USERS[1])
        S.save(b, "results", 0)                           # frees the slot
        s = get_session()
        try:
            self.assertIsNone(
                _active_match_for_user(s, USERS[0], include_events=True))
        finally:
            s.close()

    def test_group_protection_reports_hitfest_battle(self):
        from handlers.match import _active_match_in_chat
        from database import get_session
        self._battle_with(USERS[0], USERS[1])
        s = get_session()
        try:
            busy = _active_match_in_chat(s, CHAT)
            self.assertIsNotNone(busy)
            self.assertIsNotNone(getattr(busy, "hitfest", None))
        finally:
            s.close()

    def test_forward_protection_cmu_match_blocks_hitfest_entry(self):
        from handlers.hitfest import cmu_busy
        from database import get_session
        from models import Match
        s = get_session()
        try:
            s.add(Match(user1_id=USERS[0], user2_id=USERS[1],
                        status="playing", chat_id=CHAT))
            s.commit()
        finally:
            s.close()
        self.assertIsNotNone(cmu_busy(USERS[0]))          # in a CMU match ⇒ busy
        from handlers.hitfest import protected
        from services import hitfest_service as S, hitfest_engine as E
        self.assertTrue(protected(CHAT))
        player = E.participant(970_100_001, USERS[0], "Alice")
        self.assertIsNone(S.create(CHAT - 100, player["tg"], player))
        lobby = S.create(CHAT - 101, player["tg"])
        lobby["state"]["players"].append(player)
        self.assertFalse(S.save(lobby, "registration", joining=USERS[0]))
        self.assertEqual(S.load(chat=CHAT - 101)["state"]["players"], [])
        S.save(lobby, "cancelled", 0)
        self.assertIsNone(cmu_busy(None))                 # fail-open on no id

    def test_fail_open_when_hitfest_lookup_errors(self):
        from handlers import match as MH
        from database import get_session
        from services import hitfest_lock
        # A HitFest read problem (here: the row scan blows up) must fail open to
        # None so a CMU gate never raises or wrongly reports busy because of it.
        orig = hitfest_lock._live_battles
        hitfest_lock._live_battles = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
        try:
            s = get_session()
            try:
                self.assertIsNone(
                    hitfest_lock.active_battle_for_user(s, USERS[0]))
                self.assertIsNone(
                    MH._active_match_for_user(s, USERS[0], include_events=True))
            finally:
                s.close()
        finally:
            hitfest_lock._live_battles = orig

    def test_saved_match_revive_blocked_for_hitfest_participant(self):
        from services import hitfest_lock
        from database import get_session
        self._battle_with(USERS[0], USERS[1])
        s = get_session()
        try:
            self.assertIsNotNone(
                hitfest_lock.active_battle_for_user(s, USERS[0]))
        finally:
            s.close()


class RegistrationTests(unittest.TestCase):
    """Topic 7 — lobby registration, dedupe, auto-start, ownership transfer."""

    def tearDown(self):
        from services import hitfest_service as S
        b = S.load(chat=CHAT)
        if b:
            S.save(b, "cancelled", 0)

    def test_create_auto_enrols_host(self):
        from services import hitfest_service as S
        from services import hitfest_engine as E
        old = S.load(chat=CHAT)
        if old:
            S.save(old, "cancelled", 0)
        creator = E.participant(970_100_001, USERS[0], "Alice")
        b = S.create(CHAT, USERS[0], creator)
        st = b["state"]
        self.assertEqual(st["owner"], USERS[0])
        self.assertEqual([p["user"] for p in st["players"]], [USERS[0]])
        self.assertIsNotNone(st["players"][0].get("joined_at"))

    def test_ownership_transfers_when_host_leaves(self):
        # Mirrors the leave branch in handlers.hitfest.callback.
        from services import hitfest_engine as E
        owner = 970_100_001
        state = dict(owner=owner,
                     players=[E.participant(owner, USERS[0], "Alice"),
                              E.participant(970_100_002, USERS[1], "Bob")])
        uid = owner
        state["players"] = [p for p in state["players"] if p["tg"] != uid]
        self.assertTrue(state["players"])
        if uid == state.get("owner"):
            state["owner"] = state["players"][0]["tg"]
        self.assertEqual(state["owner"], 970_100_002)

    def test_last_leaver_cancels_lobby(self):
        from services import hitfest_service as S
        from services import hitfest_engine as E
        old = S.load(chat=CHAT)
        if old:
            S.save(old, "cancelled", 0)
        b = S.create(CHAT, USERS[0], E.participant(970_100_001, USERS[0], "Alice"))
        S.save(b, "registration", int(time.time()) + 60)
        b = S.load(battle_id=b["id"])
        b["state"]["players"] = []
        S.save(b, "cancelled", 0)
        self.assertIsNone(S.load(chat=CHAT))              # slot freed


class PresentationTests(unittest.TestCase):
    """Topics 16–18: one compact representation, auto-pin + cleanup, polls."""

    def tearDown(self):
        from services import hitfest_service as S
        b = S.load(chat=CHAT)
        if b:
            S.save(b, "cancelled", 0)

    def _battle(self, status, extra=None):
        """A real battle row carrying a crafted state at ``status`` (so
        ``publish`` can persist via message_ids and exercise pin/poll sync)."""
        from services import hitfest_service as S
        from services import hitfest_engine as E
        old = S.load(chat=CHAT)
        if old:
            S.save(old, "cancelled", 0)
        b = S.create(CHAT, owner=USERS[0])
        st = b["state"]
        st.update(mode="classic", overs=1, round=0, index=0, over=[], double=False,
                  players=[E.participant(970_100_001, USERS[0], "Alice"),
                           E.participant(970_100_002, USERS[1], "Bob")])
        if extra:
            st.update(extra)
        S.save(b, status, int(time.time()) + 300)
        return S.load(battle_id=b["id"])

    def _run(self, coro):
        import asyncio
        return asyncio.run(coro)

    def _no_rich(self):
        """Force the compact-HTML transport so the FakeBot's send/edit methods are
        the ones exercised (Topic 16's single-representation path)."""
        import config
        prev = getattr(config, "RICH_TEXT_ENABLED", True)
        config.RICH_TEXT_ENABLED = False
        return prev

    def test_pins_canonical_message_once_and_sends_one_representation(self):
        import config
        from handlers import hitfest as H
        from services import hitfest_service as S
        prev = self._no_rich()
        try:
            b = self._battle("registration")
            bot = _FakeBot()
            self._run(H.publish(bot, b))
            # Exactly one message, pinned exactly once (silent), no second card.
            self.assertEqual(len(bot.sent), 1)
            self.assertEqual(bot.edits, 0)
            self.assertEqual(bot.pins, [bot.sent[0]["message_id"]])
            self.assertTrue(bot.pins_silent[0])
            after = S.load(battle_id=b["id"])
            self.assertTrue(after["state"]["pin"]["pinned"])
            # A second publish edits in place and does NOT re-pin.
            self._run(H.publish(bot, after))
            self.assertEqual(len(bot.sent), 1)          # still one message
            self.assertEqual(len(bot.pins), 1)          # pinned once only
        finally:
            config.RICH_TEXT_ENABLED = prev

    def test_pin_failure_never_blocks_and_is_bounded(self):
        import config
        from handlers import hitfest as H
        from services import hitfest_service as S
        prev = self._no_rich()
        try:
            b = self._battle("registration")
            bot = _FakeBot(fail_pin=True)
            self._run(H.publish(bot, b))               # must not raise
            self.assertEqual(len(bot.sent), 1)         # gameplay message still posted
            after = S.load(battle_id=b["id"])
            self.assertFalse(after["state"]["pin"]["pinned"])
        finally:
            config.RICH_TEXT_ENABLED = prev

    def test_prediction_poll_opens_and_closes_before_play(self):
        import config
        from handlers import hitfest as H
        from services import hitfest_service as S
        prev = self._no_rich()
        try:
            b = self._battle("prediction")
            bot = _FakeBot()
            self._run(H.publish(bot, b))
            self.assertEqual(len(bot.polls), 1)                 # one prediction poll
            poll = bot.polls[0]
            self.assertIn("WIN HITFEST", poll["question"])
            self.assertEqual(poll["options"], ["Alice", "Bob"])
            saved = S.load(battle_id=b["id"])["state"]["prediction_poll"]
            self.assertEqual(saved["option_tgs"], [970_100_001, 970_100_002])
            self.assertFalse(saved["closed"])
            # Crowd votes Bob 3, Alice 1 — resolved from aggregate counts at close.
            bot.poll_counts[poll["mid"]] = [1, 3]
            after = S.load(battle_id=b["id"])
            S.save(after, "batting_order", 0)                   # play about to start
            after = S.load(battle_id=after["id"])
            self._run(H.publish(bot, after))
            self.assertEqual(bot.stopped, [poll["mid"]])        # closed before first ball
            res = S.load(battle_id=b["id"])["state"]["prediction_poll"]
            self.assertTrue(res["closed"])
            self.assertEqual(res["result"]["winner_tgs"], [970_100_002])  # Bob
        finally:
            config.RICH_TEXT_ENABLED = prev

    def test_oversized_lobby_skips_the_poll_with_a_reason(self):
        import config
        from handlers import hitfest as H
        from services import hitfest_service as S
        from services import hitfest_engine as E
        prev = self._no_rich()
        try:
            b = self._battle("prediction")
            # 11 managers → outside Telegram's 2..10 option range.
            b["state"]["players"] = [E.participant(1000 + i, 1000 + i, f"M{i}")
                                     for i in range(11)]
            S.save(b, "prediction", int(time.time()) + 300)
            b = S.load(battle_id=b["id"])
            bot = _FakeBot()
            self._run(H.publish(bot, b))
            self.assertEqual(bot.polls, [])                     # no poll sent
            self.assertEqual(S.load(battle_id=b["id"])["state"]["prediction_poll"]["skipped"],
                             "lobby_size")
        finally:
            config.RICH_TEXT_ENABLED = prev

    def test_completed_sends_one_post_battle_poll(self):
        import config
        from handlers import hitfest as H
        from services import hitfest_service as S
        prev = self._no_rich()
        try:
            b = self._battle("completed", dict(rewards={}))
            bot = _FakeBot()
            self._run(H.publish(bot, b))
            self.assertEqual(len(bot.polls), 1)
            self.assertIn("Rematch", bot.polls[0]["question"])
            # Idempotent: a re-publish does not send a second post-battle poll.
            after = S.load(battle_id=b["id"])
            self._run(H.publish(bot, after))
            self.assertEqual(len(bot.polls), 1)
        finally:
            config.RICH_TEXT_ENABLED = prev

    def test_pin_cleanup_unpins_only_the_hitfest_message_after_retain(self):
        import config, json
        from handlers import hitfest as H
        from services import hitfest_service as S
        prev = self._no_rich()
        try:
            b = self._battle("registration")
            bot = _FakeBot()
            self._run(H.publish(bot, b))               # pin it
            mid = bot.sent[0]["message_id"]
            b = S.load(battle_id=b["id"])
            # Completing schedules the cleanup via the deadline column.
            S.save(b, "completed", 0)
            b = S.load(battle_id=b["id"])
            self.assertEqual(b["state"]["pin"]["cleanup_at"], b["deadline"])
            self.assertGreater(b["deadline"], 0)
            # Before the retain window elapses: nothing is unpinned.
            self._run(H._pin_cleanup(bot, b))
            self.assertEqual(bot.unpins, [])
            # Force the window to have elapsed, then clean up.
            b["state"]["pin"]["cleanup_at"] = int(time.time()) - 1
            S.message_ids(b, state_json=json.dumps(b["state"]))
            b = S.load(battle_id=b["id"])
            from unittest.mock import patch
            from telegram.error import TimedOut
            with patch.object(bot, "unpin_chat_message", side_effect=TimedOut()):
                self._run(H._pin_cleanup(bot, b))
            self.assertTrue(S.load(battle_id=b["id"])["state"]["pin"]["pinned"])
            self.assertIn(b["id"], S.due())
            self._run(H._pin_cleanup(bot, b))
            self.assertEqual(bot.unpins, [mid])        # only the HitFest message
            self.assertTrue(S.load(battle_id=b["id"])["state"]["pin"]["cleaned"])
            self.assertEqual(S.load(battle_id=b["id"])["deadline"], 0)   # leaves the sweep set
        finally:
            config.RICH_TEXT_ENABLED = prev


class _FakeBot:
    """Minimal async bot capturing pin / poll / message calls (no network)."""

    def __init__(self, fail_pin=False):
        from telegram.error import BadRequest  # noqa: F401
        self.fail_pin = fail_pin
        self.sent = []
        self.edits = 0
        self.pins = []
        self.pins_silent = []
        self.unpins = []
        self.polls = []
        self.stopped = []
        self.poll_counts = {}
        self._next = 5000

    def _mid(self):
        self._next += 1
        return self._next

    async def send_message(self, chat_id, text, **kwargs):
        from types import SimpleNamespace
        mid = self._mid()
        self.sent.append(dict(message_id=mid, text=text))
        return SimpleNamespace(message_id=mid)

    async def edit_message_text(self, text, chat_id=None, message_id=None, **kwargs):
        from types import SimpleNamespace
        self.edits += 1
        return SimpleNamespace(message_id=message_id)

    async def pin_chat_message(self, chat_id, message_id, disable_notification=False, **kwargs):
        if self.fail_pin:
            from telegram.error import BadRequest
            raise BadRequest("not enough rights to pin")
        self.pins.append(message_id)
        self.pins_silent.append(bool(disable_notification))

    async def unpin_chat_message(self, chat_id, message_id=None, **kwargs):
        self.unpins.append(message_id)

    async def send_poll(self, chat_id, question, options, **kwargs):
        from types import SimpleNamespace
        mid = self._mid()
        pid = f"poll-{mid}"
        self.polls.append(dict(mid=mid, question=question, options=list(options), poll_id=pid))
        return SimpleNamespace(message_id=mid, poll=SimpleNamespace(id=pid))

    async def stop_poll(self, chat_id, message_id, **kwargs):
        from types import SimpleNamespace
        self.stopped.append(message_id)
        counts = self.poll_counts.get(message_id, [])
        return SimpleNamespace(options=[SimpleNamespace(voter_count=c) for c in counts])

    async def get_chat_member(self, chat_id, user_id, **kwargs):
        from types import SimpleNamespace
        return SimpleNamespace(status="member")


class _FakeQuery:
    def __init__(self, data, uid, mid):
        from types import SimpleNamespace
        self.data = data
        self.from_user = SimpleNamespace(id=uid)
        self.message = SimpleNamespace(message_id=mid)
        self.answers = []

    async def answer(self, text=None, show_alert=False):
        self.answers.append((text, show_alert))


class _FakeUpdate:
    def __init__(self, q, chat):
        from types import SimpleNamespace
        self.callback_query = q
        self.effective_chat = SimpleNamespace(id=chat)


class _Ctx:
    def __init__(self, bot):
        self.bot = bot
        self.bot_data = {}


class FinalScreenTests(unittest.TestCase):
    """Topics 22 & 24: career context, FINAL RESULTS card, final-screen actions."""

    def tearDown(self):
        from services import hitfest_service as S
        b = S.load(chat=CHAT)
        if b:
            S.save(b, "cancelled", 0)

    def _completed(self):
        from services import hitfest_service as S
        from services import hitfest_engine as E
        old = S.load(chat=CHAT)
        if old:
            S.save(old, "cancelled", 0)
        b = S.create(CHAT, owner=USERS[0])
        st = b["state"]
        st.update(mode="classic", overs=1,
                  players=[E.participant(970_100_001, USERS[0], "Alice"),
                           E.participant(970_100_002, USERS[1], "Bob")])
        S.save(b, "registration", int(time.time()) + 30)
        bid = S.load(battle_id=b["id"])["id"]
        for _ in range(400):
            b = S.load(battle_id=bid)
            stt = b["status"]
            if stt == "completed":
                return b
            now = int(time.time())
            if stt == "registration":
                S.begin(b, now)
            elif stt in ("reg_closed", "allocation", "ready_check", "prediction",
                         "batting_order", "results", "rewarding", "awards"):
                S.next_phase(b, now)
            elif stt == "active":
                state = b["state"]
                while not E.over_done(state):
                    E.simulate(state, "Slog", manual=True)
                S.advance(b, now)
            else:
                self.fail(f"unexpected {stt}")
        self.fail("did not complete")

    def test_career_context_and_final_card(self):
        from handlers import hitfest as H
        done = self._completed()
        # Topic 22: career context snapshot populated before play.
        career = done["state"].get("career")
        self.assertIsInstance(career, dict)
        self.assertIn("record", career)
        # Topic 24: the FINAL card shows results, awards and credited rewards.
        blocks, fallback = H.render(done)
        self.assertIn("FINAL RESULTS", fallback)
        self.assertIn("MATCH AWARDS", fallback)          # Best Over always applies
        # Credited rewards are shown when present; they may be empty here if the
        # shared users' daily CXP cap was already consumed by earlier battles, so
        # the reward-display assertion lives in a pure test instead.
        # Final keyboard carries the real engagement buttons.
        data = "".join(b.callback_data for row in H.keyboard(done).inline_keyboard for b in row)
        for action in ("records", "replay", "share", "close"):
            self.assertIn(action, data)

    def test_final_screen_helpers(self):
        from handlers import hitfest as H
        done = self._completed()
        self.assertIn("HITFEST", H._records_text(CHAT))
        self.assertIn("REPLAY", H._replay_text(done))
        self.assertIn("FINAL", H._share_text(done))

    def test_records_share_and_close_actions(self):
        import asyncio
        from handlers import hitfest as H
        from services import hitfest_service as S
        done = self._completed()
        bid = done["id"]
        S.message_ids(done, score_message=999)
        done = S.load(battle_id=bid)
        bot = _FakeBot()
        orig_allowed = H.allowed
        H.allowed = lambda chat: True
        try:
            def run(action, uid=USERS[0]):
                q = _FakeQuery(f"hf:{bid}:0:{action}", uid, 999)
                asyncio.run(H.callback(_FakeUpdate(q, CHAT), _Ctx(bot)))
                return q
            # Records → an alert, no message posted.
            q = run("records")
            self.assertTrue(q.answers and q.answers[-1][1])          # show_alert
            self.assertEqual(bot.sent, [])
            # Share → posts exactly one forwardable summary; a second tap doesn't.
            run("share")
            self.assertEqual(len(bot.sent), 1)
            run("share")
            self.assertEqual(len(bot.sent), 1)                       # once only
            self.assertTrue(S.load(battle_id=bid)["state"].get("shared"))
            # Close (owner) → marks closed and keeps the record message.
            run("close")
            self.assertTrue(S.load(battle_id=bid)["state"].get("closed"))
        finally:
            H.allowed = orig_allowed

    def test_final_keyboard_is_the_confirmed_rematch_layout(self):
        # Topic 37: the exact confirmed keyboard, every button functional.
        from handlers import hitfest as H
        done = self._completed()
        kb = H.keyboard(done).inline_keyboard
        labels = [[b.text for b in row] for row in kb]
        self.assertEqual(labels[0], ["🔁 Rematch", "🗳️ Vote Format"])
        self.assertEqual(labels[1], ["📊 Records", "🎬 Replay"])
        self.assertEqual(labels[2], ["📤 Share", "❌ Close"])
        data = "".join(b.callback_data for row in kb for b in row)
        for action in ("rematch", "vote_format", "records", "replay", "share", "close"):
            self.assertIn(action, data)

    def _run_action(self, bot, bid, rev, action, uid=None, mid=999):
        import asyncio
        from handlers import hitfest as H
        if uid is None:
            uid = USERS[0]
        q = _FakeQuery(f"hf:{bid}:{rev}:{action}", uid, mid)
        asyncio.run(H.callback(_FakeUpdate(q, CHAT), _Ctx(bot)))
        return q

    def test_rematch_opens_one_fresh_lobby_without_autojoin(self):
        import config
        from handlers import hitfest as H
        from services import hitfest_service as S
        done = self._completed()
        bid = done["id"]
        S.message_ids(done, score_message=999)
        done = S.load(battle_id=bid)
        bot = _FakeBot()
        prev_allowed, prev_rich = H.allowed, getattr(config, "RICH_TEXT_ENABLED", True)
        H.allowed = lambda chat: True
        config.RICH_TEXT_ENABLED = False
        try:
            q = self._run_action(bot, bid, done["revision"], "rematch")
            live = S.load(chat=CHAT)
            self.assertIsNotNone(live)
            self.assertNotEqual(live["id"], bid)                 # a brand-new battle id
            self.assertEqual(live["status"], "registration")
            self.assertEqual(live["state"]["players"], [])       # nobody auto-joined
            self.assertEqual(live["state"].get("rematch_of"), bid)
            self.assertEqual(S.load(battle_id=bid)["state"].get("rematch_child"), live["id"])
            # A second tap never opens a second lobby.
            self._run_action(bot, bid, done["revision"], "rematch")
            self.assertEqual(live["id"], S.load(chat=CHAT)["id"])
        finally:
            H.allowed, config.RICH_TEXT_ENABLED = prev_allowed, prev_rich
            cur = S.load(chat=CHAT)
            if cur:
                S.save(cur, "cancelled", 0)

    def test_rematch_blocked_while_group_protected(self):
        from handlers import hitfest as H
        from services import hitfest_service as S
        done = self._completed()
        bid = done["id"]
        S.message_ids(done, score_message=999)
        done = S.load(battle_id=bid)
        bot = _FakeBot()
        prev_allowed, prev_prot = H.allowed, H.protected
        H.allowed = lambda chat: True
        H.protected = lambda chat: True
        try:
            q = self._run_action(bot, bid, done["revision"], "rematch")
            self.assertIsNone(S.load(chat=CHAT))                 # no lobby created
            self.assertTrue(q.answers and q.answers[-1][1])      # refused via alert
        finally:
            H.allowed, H.protected = prev_allowed, prev_prot

    def test_vote_format_opens_one_poll_only(self):
        from handlers import hitfest as H
        from services import hitfest_service as S
        done = self._completed()
        bid = done["id"]
        S.message_ids(done, score_message=999)
        done = S.load(battle_id=bid)
        bot = _FakeBot()
        prev_allowed = H.allowed
        H.allowed = lambda chat: True
        try:
            self._run_action(bot, bid, done["revision"], "vote_format")
            self._run_action(bot, bid, done["revision"], "vote_format")
            self.assertEqual(len(bot.polls), 1)                  # one poll only
            fp = S.load(battle_id=bid)["state"].get("format_poll")
            self.assertTrue(fp and fp.get("poll_id"))
        finally:
            H.allowed = prev_allowed

    def test_rematch_seeds_format_from_resolved_vote(self):
        import config
        from handlers import hitfest as H
        from services import hitfest_service as S
        done = self._completed()
        bid = done["id"]
        S.message_ids(done, score_message=999)
        done = S.load(battle_id=bid)
        bot = _FakeBot()
        prev_allowed, prev_rich = H.allowed, getattr(config, "RICH_TEXT_ENABLED", True)
        H.allowed = lambda chat: True
        config.RICH_TEXT_ENABLED = False
        try:
            self._run_action(bot, bid, done["revision"], "vote_format")
            poll = bot.polls[-1]
            # Make the second enabled format (power_bash, 2 overs) the crowd winner.
            bot.poll_counts[poll["mid"]] = [0, 9] + [0] * (len(poll["options"]) - 2)
            self._run_action(bot, bid, done["revision"], "rematch")
            live = S.load(chat=CHAT)
            self.assertEqual(live["state"].get("format"), "power_bash")
            self.assertEqual(live["state"].get("overs"), 2)
            self.assertIn(poll["mid"], bot.stopped)              # the vote was closed
        finally:
            H.allowed, config.RICH_TEXT_ENABLED = prev_allowed, prev_rich
            cur = S.load(chat=CHAT)
            if cur:
                S.save(cur, "cancelled", 0)

    def test_major_gif_is_gated_and_mapped(self):
        import asyncio
        from handlers import hitfest as H
        from services import event_media_service as EM
        calls = []

        async def fake_fire(ctx, chat, key, **k):
            calls.append(key)
        orig_fire, orig_enabled = EM.fire_event_media, H.event_gifs_enabled
        EM.fire_event_media = fake_fire
        try:
            H.event_gifs_enabled = lambda: False
            asyncio.run(H._fire_major_gif(_Ctx(None), CHAT, "six_hat_trick"))
            self.assertEqual(calls, [])                              # disabled → nothing
            H.event_gifs_enabled = lambda: True
            asyncio.run(H._fire_major_gif(_Ctx(None), CHAT, "six_hat_trick"))
            asyncio.run(H._fire_major_gif(_Ctx(None), CHAT, "champion"))
            self.assertEqual(calls, ["six", "match_won"])            # mapped keys
        finally:
            EM.fire_event_media, H.event_gifs_enabled = orig_fire, orig_enabled


class _CapUpdate:
    """A command update whose text + author drive a records/profile/rivalry call."""
    def __init__(self, chat, uid, text, reply_uid=None):
        from types import SimpleNamespace
        reply = None
        if reply_uid is not None:
            reply = SimpleNamespace(from_user=SimpleNamespace(id=reply_uid))
        self.effective_chat = SimpleNamespace(id=chat)
        self.effective_user = SimpleNamespace(id=uid)
        self.effective_message = SimpleNamespace(text=text, reply_to_message=reply,
                                                 reply_text=self._reply)
        self.replies = []

    async def _reply(self, text, **kw):
        self.replies.append(text)


def _run_full_battle(overs=1, manual=True):
    """Create and fully play one battle to ``completed`` (materialising stats).
    Returns the battle id."""
    from services import hitfest_service as S
    from services import hitfest_engine as E
    old = S.load(chat=CHAT)
    if old:
        S.save(old, "cancelled", 0)
    b = S.create(CHAT, owner=USERS[0])
    st = b["state"]
    st["mode"], st["overs"] = "classic", overs
    st["players"] = [E.participant(970_100_001, USERS[0], "Alice"),
                     E.participant(970_100_002, USERS[1], "Bob")]
    S.save(b, "registration", int(time.time()) + 30)
    bid = b["id"]
    for _ in range(400):
        b = S.load(battle_id=bid)
        stt = b["status"]
        if stt == "completed":
            return bid
        now = int(time.time())
        if stt == "registration":
            S.begin(b, now)
        elif stt in ("reg_closed", "allocation", "ready_check", "prediction",
                     "batting_order", "results", "rewarding", "awards"):
            S.next_phase(b, now)
        elif stt == "active":
            state = b["state"]
            while not E.over_done(state):
                E.simulate(state, "Drive", manual=manual)
            S.advance(b, now)
    raise AssertionError("battle did not complete")


class ManagerStatsTests(unittest.TestCase):
    """Topics 25–26: materialisation at completion + indexed queries that never
    load battle JSON."""

    def test_completion_materialises_indexed_rows(self):
        from services import hitfest_service as S
        from models_hitfest import HitFestManagerStat
        from database import get_session
        bid = _run_full_battle(overs=1)
        s = get_session()
        try:
            rows = s.query(HitFestManagerStat).filter_by(battle_id=bid).all()
            self.assertEqual({r.manager_id for r in rows}, {USERS[0], USERS[1]})
            for r in rows:
                self.assertEqual(r.n_players, 2)
                self.assertGreaterEqual(r.credited_runs, r.raw_runs)   # raw ≤ credited
                self.assertGreater(r.completed_at, 0)                  # stamped at completion
        finally:
            s.close()
        # Re-materialising is idempotent (no duplicate rows).
        S.materialise(S.load(battle_id=bid))
        s = get_session()
        try:
            self.assertEqual(s.query(HitFestManagerStat).filter_by(battle_id=bid).count(), 2)
        finally:
            s.close()

    def test_leaderboard_is_indexed_and_never_scans_history(self):
        from services import hitfest_service as S
        _run_full_battle(overs=1)
        _run_full_battle(overs=2)
        # If the leaderboard path ever fell back to history(), this would raise.
        orig = S.history
        S.history = lambda *a, **k: (_ for _ in ()).throw(AssertionError("history() scanned"))
        try:
            rows, _more = S.leaderboard("runs", chat=CHAT, limit=5)
            self.assertTrue(rows)
            self.assertTrue(all(r["value"] > 0 for r in rows))
            self.assertEqual(rows, sorted(rows, key=lambda r: -r["value"]))  # ranked
            # Pagination: page 1 then page 2 (offset) don't overlap.
            p1, more1 = S.leaderboard("sixes", chat=CHAT, limit=1, offset=0)
            self.assertEqual(len(p1), 1)
            # A rate metric with a qualification floor returns only qualifiers.
            sr, _ = S.leaderboard("strike_rate", chat=CHAT, limit=5)
            self.assertIsInstance(sr, list)
        finally:
            S.history = orig

    def test_career_card_and_recent_form(self):
        from services import hitfest_service as S
        _run_full_battle(overs=1)
        card = S.career(USERS[0], CHAT)
        self.assertIsNotNone(card)
        self.assertGreaterEqual(card["played"], 1)
        self.assertEqual(card["wins"] + card["podiums"] >= 0, True)
        self.assertLessEqual(card["win_rate"], 100.0)
        self.assertTrue(card["recent"])                       # recent-form strip
        self.assertIsNone(S.career(10_999_999, CHAT))         # unknown manager → honest None

    def test_backfill_materialises_legacy_completed_battle(self):
        from services import hitfest_service as S
        from models_hitfest import HitFestManagerStat
        from database import get_session
        bid = _run_full_battle(overs=1)
        # Simulate a battle completed BEFORE this feature: drop its stat rows.
        s = get_session()
        try:
            s.query(HitFestManagerStat).filter_by(battle_id=bid).delete()
            s.commit()
            self.assertFalse(S._pending_backfill_ids(CHAT) == [])   # now pending
        finally:
            s.close()
        n = S.backfill(CHAT)
        self.assertGreaterEqual(n, 2)
        self.assertEqual(S._pending_backfill_ids(CHAT), [])         # caught up
        # A second backfill is a cheap no-op (nothing pending → nothing loaded).
        self.assertEqual(S.backfill(CHAT), 0)

    def test_rivalry_preview_snapshots_for_established_rivals(self):
        from services import hitfest_service as S
        from services import hitfest_engine as E
        # Three completed battles between the same two managers establish a rivalry.
        for _ in range(3):
            _run_full_battle(overs=1)
        # A fourth battle, driven to active, snapshots the compact preview.
        old = S.load(chat=CHAT)
        if old:
            S.save(old, "cancelled", 0)
        b = S.create(CHAT, owner=USERS[0])
        st = b["state"]
        st["mode"], st["overs"] = "classic", 1
        st["players"] = [E.participant(970_100_001, USERS[0], "Alice"),
                         E.participant(970_100_002, USERS[1], "Bob")]
        S.save(b, "registration", int(time.time()) + 30)
        bid = b["id"]
        for _ in range(50):
            b = S.load(battle_id=bid)
            if b["status"] == "active":
                break
            now = int(time.time())
            if b["status"] == "registration":
                S.begin(b, now)
            else:
                S.next_phase(b, now)
        preview = S.load(battle_id=bid)["state"].get("rivalry_preview")
        self.assertTrue(preview and "Rivalry" in preview)
        S.save(S.load(battle_id=bid), "cancelled", 0)

    def test_cancelled_battles_are_excluded(self):
        from services import hitfest_service as S
        from models_hitfest import HitFestManagerStat
        from database import get_session
        before = None
        s = get_session()
        try:
            before = s.query(HitFestManagerStat).count()
        finally:
            s.close()
        # A cancelled battle must contribute no competitive rows.
        old = S.load(chat=CHAT)
        if old:
            S.save(old, "cancelled", 0)
        b = S.create(CHAT, owner=USERS[0])
        S.save(b, "cancelled", 0)
        self.assertEqual(S.materialise(S.load(battle_id=b["id"])), 0)
        s = get_session()
        try:
            self.assertEqual(s.query(HitFestManagerStat).count(), before)
        finally:
            s.close()


class RecordsScreenTests(unittest.TestCase):
    """Topics 26–28: the /hitrecords, /hitstats, /hitvs screens and the
    owner-locked hfr: navigation. Rich transport is covered by its own suite, so
    these isolate the handler logic by capturing send_rich_message / edit_rich."""

    def setUp(self):
        import handlers.hitfest as H
        self._orig_allowed = H.allowed
        H.allowed = lambda chat: True              # the official-group gate is tested elsewhere

    def _cap_send(self):
        import handlers.hitfest as H
        captured = {}

        async def fake_send(bot, chat, blocks, fallback, **kw):
            captured["blocks"], captured["fallback"] = blocks, fallback
            captured["markup"] = kw.get("reply_markup")
            from types import SimpleNamespace
            return SimpleNamespace(message_id=1)
        self._orig_send = H.R.send_rich_message
        H.R.send_rich_message = fake_send
        return captured

    def tearDown(self):
        import handlers.hitfest as H
        if hasattr(self, "_orig_send"):
            H.R.send_rich_message = self._orig_send
        if hasattr(self, "_orig_allowed"):
            H.allowed = self._orig_allowed

    def _kb_data(self, markup):
        return [b.callback_data for row in markup.inline_keyboard for b in row]

    def test_hitrecords_is_owner_tagged_and_indexed(self):
        import asyncio
        import handlers.hitfest as H
        from services import hitfest_service as S
        _run_full_battle(overs=1)
        _run_full_battle(overs=2)
        cap = self._cap_send()
        tg = 970_100_001
        upd = _CapUpdate(CHAT, tg, "/hitrecords")
        # Guard: the leaderboard path must not scan history().
        orig = S.history
        S.history = lambda *a, **k: (_ for _ in ()).throw(AssertionError("history scanned"))
        try:
            asyncio.run(H.records(upd, _Ctx(_FakeBot())))
        finally:
            S.history = orig
        self.assertIn("HITFEST RECORDS", cap["fallback"])
        data = self._kb_data(cap["markup"])
        # Every button is owner-tagged so button_access locks it to the requester.
        self.assertTrue(all(d.startswith(f"hfr:u{tg}:") for d in data))
        from services import button_access as BA
        self.assertEqual(BA.owner_from_callback_data(data[0]), tg)

    def test_hfr_callback_rejects_non_owner(self):
        import asyncio
        import handlers.hitfest as H
        edited = {"n": 0}

        async def fake_edit(q, blocks, fallback, **kw):
            edited["n"] += 1
            return True
        orig = H.R.edit_rich
        H.R.edit_rich = fake_edit
        try:
            owner, intruder = 970_100_001, 970_100_002
            data = H._hfr(owner, "r", 0, "a__x", 0)
            q = _FakeQuery(data, intruder, 1)          # a different user taps it
            asyncio.run(H.records_callback(_FakeUpdate(q, CHAT), _Ctx(_FakeBot())))
            self.assertEqual(edited["n"], 0)            # not redrawn for the intruder
            self.assertTrue(q.answers and q.answers[-1][1])   # alerted
            # The real owner navigates fine.
            from types import SimpleNamespace
            q2 = _FakeQuery(data, owner, 1)
            q2.message = SimpleNamespace(message_id=1, chat_id=CHAT, get_bot=lambda: _FakeBot())
            asyncio.run(H.records_callback(_FakeUpdate(q2, CHAT), _Ctx(_FakeBot())))
            self.assertEqual(edited["n"], 1)
        finally:
            H.R.edit_rich = orig

    def test_hitstats_profile_and_sections(self):
        import asyncio
        import handlers.hitfest as H
        _run_full_battle(overs=1)
        cap = self._cap_send()
        upd = _CapUpdate(CHAT, 970_100_001, "/hitstats")
        asyncio.run(H.profile(upd, _Ctx(_FakeBot())))
        self.assertIn("HITFEST CAREER", cap["fallback"])
        self.assertIn("RECENT FORM", cap["fallback"])
        data = self._kb_data(cap["markup"])
        self.assertTrue(any(":p:" in d for d in data))      # section buttons
        # Ranked section reflects the persisted profile when available.
        mid = H._lookup_user(telegram_id=970_100_001)[0]
        _b, fb, _k = H._profile_view(CHAT, 970_100_001, mid, "k")
        self.assertTrue("Unrated" in fb or "Ladder rank" in fb)

    def test_hitstats_unknown_manager_is_honest(self):
        import asyncio
        import handlers.hitfest as H
        self._cap_send()
        upd = _CapUpdate(CHAT, 970_100_001, "/hitstats @nobody_here_xyz")
        asyncio.run(H.profile(upd, _Ctx(_FakeBot())))
        self.assertTrue(any("No HitFest record" in r for r in upd.replies))

    def test_hitvs_distinguishes_outright_wins_from_finishing_above(self):
        import asyncio
        import handlers.hitfest as H
        from services import hitfest_service as S
        _run_full_battle(overs=1)
        _run_full_battle(overs=2)
        a = H._lookup_user(telegram_id=970_100_001)[0]
        b = H._lookup_user(telegram_id=970_100_002)[0]
        h = S.head_to_head(a, b, CHAT)
        self.assertGreaterEqual(h["shared"], 2)
        # The two concepts are tracked separately.
        self.assertIn("a_above", h)
        self.assertIn("a_wins", h)
        cap = self._cap_send()
        upd = _CapUpdate(CHAT, 970_100_001, "/hitvs @U970100002")  # resolved by username? fallback reply
        # Username may not be set on the seeded user; use reply-target form instead.
        upd = _CapUpdate(CHAT, 970_100_001, "/hitvs", reply_uid=970_100_002)
        asyncio.run(H.rivalry(upd, _Ctx(_FakeBot())))
        self.assertIn("HITFEST RIVALRY", cap["fallback"])
        self.assertIn("Outright battle wins", cap["fallback"])
        self.assertIn("Finished above", cap["fallback"])


class AdminQueueTests(unittest.TestCase):
    """Topic 38: the persistent, atomic, idempotent, revision-validated,
    retry-bounded admin-action queue — the bot sweeper is its sole executor."""
    ACHAT = CHAT - 50

    def tearDown(self):
        from database import get_session
        from models_hitfest import HitFestAdminAction, HitFestBattle
        s = get_session()
        try:
            s.query(HitFestAdminAction).delete()
            for row in s.query(HitFestBattle).filter(
                    HitFestBattle.active_slot == self.ACHAT).all():
                row.active_slot = None
            s.commit()
        finally:
            s.close()

    def _battle(self, status="active"):
        from services import hitfest_service as S
        from services import hitfest_engine as E
        b = S.create(self.ACHAT, owner=USERS[0], creator=None)
        b["state"].update(mode="classic", overs=1,
                          players=[E.participant(970_100_001, USERS[0], "Alice"),
                                   E.participant(970_100_002, USERS[1], "Bob")])
        S.save(b, status, int(time.time()) + 30)
        return S.load(battle_id=b["id"])

    def test_enqueue_rejects_unknown_action(self):
        from services import hitfest_admin as ADM
        b = self._battle()
        self.assertIsNone(ADM.enqueue(self.ACHAT, b["id"], "frobnicate"))

    def test_atomic_claim_yields_one_executor(self):
        from services import hitfest_admin as ADM
        b = self._battle()
        aid = ADM.enqueue(self.ACHAT, b["id"], "rebuild")
        first = ADM.claim_next()
        self.assertEqual(first["id"], aid)
        self.assertEqual(first["status"], "claimed")
        self.assertIsNone(ADM.claim_next())          # no second executor gets it

    def test_reclaim_interrupted_action(self):
        from services import hitfest_admin as ADM
        b = self._battle()
        aid = ADM.enqueue(self.ACHAT, b["id"], "rebuild")
        ADM.claim_next(now=100)
        self.assertIsNone(ADM.claim_next(now=101))
        self.assertEqual(ADM.claim_next(now=401)["attempts"], 2)
        ADM.record(aid, "done", attempt=1)
        self.assertEqual(ADM.pending(self.ACHAT)[0]["status"], "claimed")

    def test_bounded_retries_then_failed(self):
        from services import hitfest_admin as ADM
        b = self._battle()
        aid = ADM.enqueue(self.ACHAT, b["id"], "rebuild", max_attempts=2)
        ADM.claim_next()                              # attempt 1
        self.assertEqual(ADM.requeue(aid, "transient"), "queued")
        ADM.claim_next()                              # attempt 2
        self.assertEqual(ADM.requeue(aid, "transient"), "failed")
        # Exhausted actions are never re-claimed.
        self.assertIsNone(ADM.claim_next())

    def test_apply_cancel_is_idempotent_and_frees_slot(self):
        from services import hitfest_service as S
        from services import hitfest_admin as ADM
        b = self._battle("active")
        action = dict(action="cancel", battle_id=b["id"], revision=b["revision"], params={})
        status, result, fx = ADM.apply(action)
        self.assertEqual(status, "done")
        after = S.load(battle_id=b["id"])
        self.assertEqual(after["status"], "cancelled")
        self.assertIsNone(S.load(chat=self.ACHAT))    # slot freed
        # Re-applying the same action is a harmless no-op success.
        status2, _, _ = ADM.apply(dict(action="cancel", battle_id=b["id"],
                                        revision=-1, params={}))
        self.assertEqual(status2, "done")

    def test_apply_cancel_fails_on_stale_revision(self):
        from services import hitfest_service as S
        from services import hitfest_admin as ADM
        b = self._battle("active")
        stale_rev = b["revision"]
        S.save(b)                                     # battle moves on (rev+1)
        status, result, _ = ADM.apply(dict(action="cancel", battle_id=b["id"],
                                           revision=stale_rev, params={}))
        self.assertEqual(status, "failed")
        self.assertIn("stale", result)
        self.assertEqual(S.load(battle_id=b["id"])["status"], "active")   # untouched

    def test_reconcile_lock_refuses_active_battle(self):
        from services import hitfest_service as S
        from services import hitfest_admin as ADM
        b = self._battle("active")
        status, result, _ = ADM.apply(dict(action="reconcile_lock", battle_id=b["id"],
                                           revision=-1, params={}))
        self.assertEqual(status, "failed")
        self.assertIsNotNone(S.load(chat=self.ACHAT))     # active lock NOT released

    def test_reconcile_lock_releases_an_orphaned_terminal_slot(self):
        from database import get_session
        from models_hitfest import HitFestBattle
        from services import hitfest_service as S
        from services import hitfest_admin as ADM
        b = self._battle("active")
        # Simulate an orphan: a terminal battle whose slot was never freed.
        s = get_session()
        try:
            s.query(HitFestBattle).filter_by(id=b["id"]).update(
                dict(status="completed"), synchronize_session=False)
            s.commit()
        finally:
            s.close()
        status, _, _ = ADM.apply(dict(action="reconcile_lock", battle_id=b["id"],
                                      revision=-1, params={}))
        self.assertEqual(status, "done")
        self.assertIsNone(S.load(chat=self.ACHAT))        # orphan slot released

    def test_apply_rebuild_requests_reshow(self):
        from services import hitfest_service as S
        from services import hitfest_admin as ADM
        b = self._battle("active")
        status, _, fx = ADM.apply(dict(action="rebuild", battle_id=b["id"],
                                       revision=-1, params={}))
        self.assertEqual(status, "done")
        self.assertTrue(fx.get("reshow"))
        self.assertEqual(S.load(battle_id=b["id"])["rendered"], -1)

    def test_apply_close_poll_targets_open_poll(self):
        from services import hitfest_service as S
        from services import hitfest_admin as ADM
        b = self._battle("active")
        b["state"]["prediction_poll"] = dict(poll_id="p", msg=4242, closed=False)
        S.message_ids(b, state_json=__import__("json").dumps(b["state"]))
        status, _, fx = ADM.apply(dict(action="close_poll", battle_id=b["id"],
                                       revision=-1, params={}))
        self.assertEqual(status, "done")
        self.assertEqual(fx.get("stop_poll"), 4242)
        from handlers import hitfest as H
        from unittest.mock import patch
        from telegram.error import TimedOut
        bot = _FakeBot()
        bot.poll_counts[4242] = [1, 3]
        b["state"]["prediction_poll"]["option_tgs"] = [12, 34]
        S.message_ids(b, state_json=__import__("json").dumps(b["state"]))
        ADM.enqueue(self.ACHAT, b["id"], "close_poll")
        with patch.object(bot, "stop_poll", side_effect=TimedOut()):
            asyncio.run(H._drain_admin_actions(_Ctx(bot), limit=1))
        self.assertFalse(S.load(battle_id=b["id"])["state"]["prediction_poll"]["closed"])
        asyncio.run(H._drain_admin_actions(_Ctx(bot)))
        pp = S.load(battle_id=b["id"])["state"]["prediction_poll"]
        self.assertTrue(pp["closed"])
        self.assertEqual(pp["result"]["winner_tgs"], [34])

    def test_sweeper_drains_queue_and_records_status(self):
        import asyncio, config
        from handlers import hitfest as H
        from services import hitfest_admin as ADM
        b = self._battle("registration")             # a status whose card renders
        aid = ADM.enqueue(self.ACHAT, b["id"], "rebuild", revision=b["revision"])
        bot = _FakeBot()
        prev = getattr(config, "RICH_TEXT_ENABLED", True)
        config.RICH_TEXT_ENABLED = False
        try:
            asyncio.run(H._drain_admin_actions(_Ctx(bot)))
        finally:
            config.RICH_TEXT_ENABLED = prev
        done = ADM.recent(limit=5)
        row = next(r for r in done if r["id"] == aid)
        self.assertEqual(row["status"], "done")
        self.assertTrue(bot.sent or bot.edits)        # the bot performed the re-render


class AdminRegistrationSmokeTests(unittest.TestCase):
    """Topic 38: the web module registers its routes without a live server."""

    def test_register_wires_all_routes(self):
        from flask import Flask
        import admin_hitfest
        app = Flask(__name__)
        admin_hitfest.register_hitfest_admin(
            app, login_required=(lambda f: f),
            get_session=(lambda: (_ for _ in ()).throw(RuntimeError("unused"))))
        rules = {r.rule for r in app.url_map.iter_rules()}
        for route in ("/hitfest-admin", "/hitfest-admin/config",
                      "/hitfest-admin/action", "/hitfest-admin/evidence/<int:battle_id>"):
            self.assertIn(route, rules)


class _MsgCapture:
    def __init__(self):
        self.replies = []

    async def reply_text(self, text, **kwargs):
        self.replies.append(text)


class _CmdUpdate:
    def __init__(self, chat, uid):
        from types import SimpleNamespace
        self.effective_chat = SimpleNamespace(id=chat)
        self.effective_user = SimpleNamespace(id=uid, username="u", first_name="U")
        self.effective_message = _MsgCapture()


class IsolationTests(unittest.TestCase):
    """Topic 43: HitFest is isolated from the main CMU bot behind the feature flag.

    When the flag is off the command and the sweeper refuse / tear down HitFest in
    the chat, the shared match-protection hooks fail open, and the shared ball
    engine / arcade boundary reference are untouched by this batch."""

    def setUp(self):
        import handlers.hitfest as H
        self._H = H
        self._saved = (H.allowed, H.protected)
        H.protected = lambda chat: False

    def tearDown(self):
        H = self._H
        H.allowed, H.protected = self._saved
        from services import hitfest_service as S
        b = S.load(chat=CHAT)
        if b:
            # Re-enable briefly so the normal cancel path runs cleanly.
            H.allowed = lambda chat: True
            S.save(b, "cancelled", 0)

    def test_command_refused_when_hitfest_disabled(self):
        from services import hitfest_service as S
        self._H.allowed = lambda chat: False
        old = S.load(chat=CHAT)
        if old:
            self._H.allowed = lambda chat: True
            S.save(old, "cancelled", 0)
            self._H.allowed = lambda chat: False
        upd = _CmdUpdate(CHAT, _HOST_TG)
        asyncio.run(self._H.command(upd, _Ctx(_FakeBot())))
        self.assertTrue(upd.effective_message.replies)
        self.assertIn("official group", upd.effective_message.replies[-1])
        self.assertIsNone(S.load(chat=CHAT))              # no lobby spawned

    def test_sweep_cancels_live_battle_in_disabled_chat(self):
        from services import hitfest_service as S
        from services import hitfest_engine as E
        from handlers.hitfest import _sweep_one
        self._H.allowed = lambda chat: True
        old = S.load(chat=CHAT)
        if old:
            S.save(old, "cancelled", 0)
        b = S.create(CHAT, owner=_HOST_TG)
        b["state"]["players"] = [E.participant(_HOST_TG, USERS[0], "A"),
                                 E.participant(_MGR_TG, USERS[1], "B")]
        S.save(b, "active", int(time.time()) + 120)
        bid = b["id"]
        self.assertIsNotNone(S.load(chat=CHAT))           # slot held while enabled
        self._H.allowed = lambda chat: False              # chat disabled mid-battle
        nb = _sweep_one(bid)
        self.assertEqual(nb["status"], "cancelled")       # swept away
        self.assertIsNone(S.load(chat=CHAT))              # global slot freed

    def test_match_protection_hooks_fail_open(self):
        from handlers import match as MH
        from services import hitfest_lock
        from database import get_session
        orig = hitfest_lock._live_battles
        hitfest_lock._live_battles = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
        try:
            s = get_session()
            try:
                # A HitFest read failure never raises into or wrongly busies a CMU
                # gate — it fails open to "not busy".
                self.assertIsNone(hitfest_lock.active_battle_for_user(s, USERS[0]))
                self.assertIsNone(
                    MH._active_match_for_user(s, USERS[0], include_events=True))
            finally:
                s.close()
        finally:
            hitfest_lock._live_battles = orig

    def test_shared_boundary_reference_untouched(self):
        # The CMU Super Over default boundary reference is unchanged; HitFest's
        # higher (~70%) reference is isolated to its own arcade preset.
        from engine import super_over_boundaries as SOB
        from services import hitfest_arcade as AR
        self.assertEqual(SOB.REFERENCE_BOUNDARY, 60.0)
        self.assertEqual(AR.BOUNDARY_REFERENCE, 70.0)
        self.assertEqual(AR.REFERENCE_BOUNDARY_PCT, 70.0)


class _AdminBot(_FakeBot):
    """A FakeBot whose chat member is a group administrator (for the close path)."""
    async def get_chat_member(self, chat_id, user_id, **kwargs):
        from types import SimpleNamespace
        return SimpleNamespace(status="administrator")


# TG ids used by the ownership suite (distinct from the internal User.id in USERS).
_HOST_TG, _MGR_TG, _SPEC_TG = 970_100_001, 970_100_002, 970_100_999


class OwnershipTests(unittest.TestCase):
    """Topic 40: the callback authority model is enforced in handlers.hitfest.callback.

    Verification-only (the working paths are preserved). Covers the authority
    table: host-only config, current-batter-only controls, individual
    batting-order ownership, spectator limits, admin authorization, stale
    revisions, invalid message ids, cross-group taps, duplicate processing,
    disabled chat, and that every rejection is a PRIVATE alert with no public
    message."""

    def setUp(self):
        import handlers.hitfest as H
        self._H = H
        self._saved = (H.allowed, H.protected)
        H.allowed = lambda chat: True
        H.protected = lambda chat: False

    def tearDown(self):
        H = self._H
        H.allowed, H.protected = self._saved
        from services import hitfest_service as S
        b = S.load(chat=CHAT)
        if b:
            S.save(b, "cancelled", 0)

    def _battle(self, target="setup", *, mid=7001, future=True):
        """A battle at ``target`` status (host = _HOST_TG) with its canonical
        message id set to ``mid`` and a future deadline. Returns its id."""
        from services import hitfest_service as S
        from services import hitfest_engine as E
        old = S.load(chat=CHAT)
        if old:
            S.save(old, "cancelled", 0)
        b = S.create(CHAT, owner=_HOST_TG)                 # owner is a TG id
        st = b["state"]
        st["mode"], st["overs"] = "classic", 1
        st["players"] = [E.participant(_HOST_TG, USERS[0], "Alice"),
                         E.participant(_MGR_TG, USERS[1], "Bob")]
        bid = b["id"]
        if target == "setup":
            S.save(b, "setup", int(time.time()) + 120)
        else:
            S.save(b, "registration", int(time.time()) + 120)
            for _ in range(200):
                b = S.load(battle_id=bid)
                if b["status"] == target:
                    break
                now = int(time.time())
                stt = b["status"]
                if stt == "registration":
                    S.begin(b, now)
                elif stt == "active":
                    if target == "active":
                        break
                    state = b["state"]
                    while not E.over_done(state):
                        E.simulate(state, "Drive", manual=True)
                    S.advance(b, now)
                else:
                    S.next_phase(b, now)
            else:
                self.fail(f"did not reach {target}")
        b = S.load(battle_id=bid)
        dl = (int(time.time()) + 120) if future else 0
        S.save(b, b["status"], dl)
        S.message_ids(S.load(battle_id=bid), score_message=mid)
        return bid

    def _tap(self, bid, action, uid, *, rev=None, mid=7001, chat=CHAT, bot=None):
        from services import hitfest_service as S
        import handlers.hitfest as H
        bot = bot or _FakeBot()
        if rev is None:
            rev = S.load(battle_id=bid)["revision"]
        q = _FakeQuery(f"hf:{bid}:{rev}:{action}", uid, mid)
        asyncio.run(H.callback(_FakeUpdate(q, chat), _Ctx(bot)))
        return q, bot

    def _assert_private_reject(self, q, bot, needle=None):
        self.assertTrue(q.answers and q.answers[-1][1])        # show_alert=True
        self.assertEqual(bot.sent, [])                         # no public message
        if needle:
            self.assertIn(needle, q.answers[-1][0] or "")

    # ── Host-only configuration ───────────────────────────────────────────
    def test_host_only_config_rejects_non_host(self):
        bid = self._battle("setup")
        for action in ("fmt_super_over", "ranked", "casual", "cond", "cancel"):
            q, bot = self._tap(bid, action, _MGR_TG)           # a non-host manager
            self._assert_private_reject(q, bot, "creator")

    def test_host_can_configure(self):
        from services import hitfest_service as S
        bid = self._battle("setup")
        q, bot = self._tap(bid, "fmt_super_over", _HOST_TG)
        self.assertEqual(q.answers[-1], ("Updated", False))    # accepted
        self.assertEqual(S.load(battle_id=bid)["status"], "registration")

    # ── Current-batter-only controls ──────────────────────────────────────
    def test_only_active_batter_can_play(self):
        from services import hitfest_service as S
        from services import hitfest_engine as E
        bid = self._battle("active")
        active_tg = E.active(S.load(battle_id=bid)["state"])["tg"]
        other_tg = _MGR_TG if active_tg == _HOST_TG else _HOST_TG
        for intruder in (other_tg, _SPEC_TG):                  # other manager + spectator
            q, bot = self._tap(bid, "shot0", intruder)
            self._assert_private_reject(q, bot, "belong to")
        # The authorised batter is accepted and exactly one delivery is committed.
        before = sum(len(p["deliveries"]) for p in S.load(battle_id=bid)["state"]["players"])
        q, bot = self._tap(bid, "shot0", active_tg)
        after = sum(len(p["deliveries"]) for p in S.load(battle_id=bid)["state"]["players"])
        self.assertEqual(after, before + 1)

    # ── Individual batting-order ownership ────────────────────────────────
    def test_batting_order_is_individual(self):
        from services import hitfest_service as S
        bid = self._battle("ready_check")
        # A non-participant cannot reorder anyone's trio.
        q, bot = self._tap(bid, "order", _SPEC_TG)
        self._assert_private_reject(q, bot, "not batting")
        # A manager reorders only their OWN trio; the other manager is untouched.
        st = S.load(battle_id=bid)["state"]
        other_before = next(p["order"] for p in st["players"] if p["tg"] == _MGR_TG)
        q, bot = self._tap(bid, "order", _HOST_TG)
        self.assertEqual(q.answers[-1], ("Updated", False))
        st2 = S.load(battle_id=bid)["state"]
        host = next(p for p in st2["players"] if p["tg"] == _HOST_TG)
        other_after = next(p["order"] for p in st2["players"] if p["tg"] == _MGR_TG)
        self.assertEqual(host["order"], [1, 2, 0])             # rotated own order
        self.assertEqual(other_after, other_before)           # other untouched

    def test_ready_requires_participation(self):
        bid = self._battle("ready_check")
        q, bot = self._tap(bid, "ready", _SPEC_TG)
        self._assert_private_reject(q, bot, "not in this battle")

    # ── Spectator permissions (public reads allowed) ──────────────────────
    def test_spectator_may_use_public_reads(self):
        bid = self._battle("active")
        for action in ("rules", "records"):
            q, bot = self._tap(bid, action, _SPEC_TG)
            self.assertTrue(q.answers and q.answers[-1][1])    # an alert is shown
            self.assertEqual(bot.sent, [])                     # no public spam

    # ── Admin authorization (close) ───────────────────────────────────────
    def test_close_requires_host_or_admin(self):
        from services import hitfest_service as S
        bid = self._battle("completed", future=False)
        # A plain member who is not the host is refused.
        q, bot = self._tap(bid, "close", _MGR_TG, bot=_FakeBot())
        self._assert_private_reject(q, bot, "host or an admin")
        self.assertFalse(S.load(battle_id=bid)["state"].get("closed"))
        # A group admin (non-host) may close.
        q, bot = self._tap(bid, "close", _SPEC_TG, bot=_AdminBot())
        self.assertTrue(S.load(battle_id=bid)["state"].get("closed"))

    # ── Stale / invalid / cross-group / duplicate ─────────────────────────
    def test_stale_revision_rejected(self):
        from services import hitfest_service as S
        from services import hitfest_engine as E
        bid = self._battle("active")
        active_tg = E.active(S.load(battle_id=bid)["state"])["tg"]
        rev = S.load(battle_id=bid)["revision"]
        q, bot = self._tap(bid, "shot0", active_tg, rev=rev - 1)
        self._assert_private_reject(q, bot, "Old control")

    def test_invalid_message_id_rejected(self):
        bid = self._battle("active")
        q, bot = self._tap(bid, "shot0", _HOST_TG, mid=123456)   # not the canonical msg
        self._assert_private_reject(q, bot, "no longer valid")

    def test_cross_group_callback_rejected(self):
        bid = self._battle("active")
        q, bot = self._tap(bid, "shot0", _HOST_TG, chat=CHAT + 1)
        self._assert_private_reject(q, bot, "no longer valid")

    def test_duplicate_processing_guarded(self):
        from services import hitfest_service as S
        from services import hitfest_engine as E
        bid = self._battle("active")
        active_tg = E.active(S.load(battle_id=bid)["state"])["tg"]
        rev = S.load(battle_id=bid)["revision"]
        q1, _ = self._tap(bid, "shot0", active_tg, rev=rev)      # first tap commits
        count1 = sum(len(p["deliveries"]) for p in S.load(battle_id=bid)["state"]["players"])
        q2, bot2 = self._tap(bid, "shot0", active_tg, rev=rev)   # a duplicate of the SAME rev
        count2 = sum(len(p["deliveries"]) for p in S.load(battle_id=bid)["state"]["players"])
        self.assertEqual(count2, count1)                         # no second delivery
        self._assert_private_reject(q2, bot2)

    def test_disabled_chat_rejected(self):
        bid = self._battle("active")
        self._H.allowed = lambda chat: False
        q, bot = self._tap(bid, "shot0", _HOST_TG)
        self._assert_private_reject(q, bot, "disabled")

    def test_bad_callback_data_rejected(self):
        import handlers.hitfest as H
        q = _FakeQuery("hf:not-a-battle", _HOST_TG, 7001)
        bot = _FakeBot()
        asyncio.run(H.callback(_FakeUpdate(q, CHAT), _Ctx(bot)))
        self._assert_private_reject(q, bot, "Invalid control")

    # ── Personal-statistics navigation (hfr: screens) ─────────────────────
    def test_records_screen_is_owner_locked(self):
        import handlers.hitfest as H
        from services import button_access as BA
        data = BA.tag_owner("hfr:", _HOST_TG) + ":r:0:a__x:0"
        q = _FakeQuery(data, _SPEC_TG, 7001)                     # a different viewer
        bot = _FakeBot()
        asyncio.run(H.records_callback(_FakeUpdate(q, CHAT), _Ctx(bot)))
        self.assertTrue(q.answers and q.answers[-1][1])
        self.assertIn("isn't yours", q.answers[-1][0] or "")


class PersistenceTests(unittest.TestCase):
    """Topic 41: raw per-delivery evidence is uniquely, monotonically keyed, and a
    cosmetic message-id write never bumps the battle revision (no render churn)."""

    def _completed(self, overs=2):
        from services import hitfest_service as S
        from services import hitfest_engine as E
        b = S.load(chat=CHAT)
        if b:
            S.save(b, "cancelled", 0)
        b = S.create(CHAT, owner=USERS[0])
        st = b["state"]
        st["mode"], st["overs"] = "classic", overs
        st["players"] = [E.participant(970_100_001, USERS[0], "Alice"),
                         E.participant(970_100_002, USERS[1], "Bob")]
        S.save(b, "registration", int(time.time()) + 30)
        bid = b["id"]
        for _ in range(400):
            b = S.load(battle_id=bid)
            if b["status"] == "completed":
                return b
            now = int(time.time())
            if b["status"] == "registration":
                S.begin(b, now)
            elif b["status"] == "active":
                state = b["state"]
                while not E.over_done(state):
                    E.simulate(state, "Drive", manual=True)
                S.advance(b, now)
            else:
                S.next_phase(b, now)
        self.fail("battle did not complete")

    def test_delivery_seq_monotonic_and_unique(self):
        b = self._completed(overs=2)
        seqs = [d["seq"] for p in b["state"]["players"] for d in p["deliveries"]]
        self.assertTrue(seqs)
        self.assertEqual(len(seqs), len(set(seqs)))            # globally unique
        for p in b["state"]["players"]:
            ps = [d["seq"] for d in p["deliveries"]]
            self.assertEqual(ps, sorted(ps))                   # per-manager monotonic
        self.assertEqual(b["state"]["delivery_seq"], max(seqs))  # counter == high-water

    def test_cosmetic_message_ids_write_keeps_revision(self):
        from services import hitfest_service as S
        b = S.load(chat=CHAT)
        if b:
            S.save(b, "cancelled", 0)
        b = S.create(CHAT, owner=USERS[0])
        rev = S.load(battle_id=b["id"])["revision"]
        self.assertTrue(S.message_ids(S.load(battle_id=b["id"]), score_message=4242))
        nb = S.load(battle_id=b["id"])
        self.assertEqual(nb["revision"], rev)                  # no revision churn
        self.assertEqual(nb["score"], 4242)
        S.save(nb, "cancelled", 0)


class WebappReservationTests(unittest.TestCase):
    """Topic 41: the Mini-App match-start endpoint (the one CMU start surface
    outside the Telegram command gates) enforces the shared one-game rule —
    refusing a manager who is in a live HitFest battle, and only on a genuine
    first start."""

    def setUp(self):
        from services import hitfest_service as S
        from services import hitfest_engine as E
        b = S.load(chat=CHAT)
        if b:
            S.save(b, "cancelled", 0)
        self._S = S
        b = S.create(CHAT, owner=USERS[0])
        b["state"]["players"] = [E.participant(970_100_001, USERS[0], "Alice"),
                                 E.participant(970_100_002, USERS[1], "Bob")]
        b["state"]["mode"], b["state"]["overs"] = "classic", 1
        S.save(b, "active", int(time.time()) + 120)            # a live HitFest battle

    def tearDown(self):
        b = self._S.load(chat=CHAT)
        if b:
            self._S.save(b, "cancelled", 0)
        from database import get_session
        from models import Match, MatchState
        s = get_session()
        try:
            s.query(MatchState).delete()
            s.query(Match).delete()
            s.commit()
        finally:
            s.close()

    def _mk_match(self, user1, user2, status="setup"):
        from database import get_session
        from models import Match
        s = get_session()
        try:
            m = Match(user1_id=user1, user2_id=user2, status=status, chat_id=CHAT)
            s.add(m)
            s.commit()
            return m.id
        finally:
            s.close()

    def _post_init(self, uid, match_id):
        import admin
        from database import get_session
        from models import User

        def fake_auth(*a, **k):
            db = get_session()
            u = db.get(User, uid)
            return ((db, u, u.telegram_id), None, None)

        orig = admin._webapp_auth
        admin._webapp_auth = fake_auth
        try:
            return admin.app.test_client().post(
                "/api/webapp/match/init", json={"match_id": match_id})
        finally:
            admin._webapp_auth = orig

    def test_init_refuses_hitfest_locked_manager(self):
        mid = self._mk_match(USERS[0], USERS[1])
        resp = self._post_init(USERS[0], mid)             # USERS[0] is HitFest-locked
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.get_json().get("error"), "hitfest_busy")

    def test_init_allows_manager_not_in_hitfest(self):
        # A fresh manager with no HitFest battle is NOT blocked by the guard; the
        # endpoint proceeds and fails later on the incomplete toss (400, not 409).
        from database import get_session
        from models import User
        s = get_session()
        try:
            free = User(telegram_id=970_100_777, first_name="Free")
            s.add(free)
            s.flush()
            free_id = free.id
            s.commit()
        finally:
            s.close()
        mid = self._mk_match(free_id, USERS[1])
        resp = self._post_init(free_id, mid)
        self.assertNotEqual(resp.status_code, 409)
        self.assertNotEqual((resp.get_json() or {}).get("error"), "hitfest_busy")


class RecoveryTests(unittest.TestCase):
    """Topic 42: verified-downtime grace + structural guard + recovery routing.

    Drives a battle to live play, then simulates a bot restart by moving the
    module boot marker ``_BOOT_AT`` relative to the committed shot clock. ``allowed``
    and ``protected`` are patched so ``_sweep_one`` operates on the test chat
    (the real gate reads env/config/official-group, out of scope here)."""

    def setUp(self):
        import handlers.hitfest as H
        self._H = H
        self._saved = (H.allowed, H.protected, H._BOOT_AT)
        H.allowed = lambda chat: True
        H.protected = lambda chat: False

    def tearDown(self):
        H = self._H
        H.allowed, H.protected, H._BOOT_AT = self._saved

    def _active_battle(self, overs=1):
        from services import hitfest_service as S
        from services import hitfest_engine as E
        b = S.load(chat=CHAT)
        if b:
            S.save(b, "cancelled", 0)
        b = S.create(CHAT, owner=USERS[0])
        st = b["state"]
        st["mode"] = "classic"
        st["overs"] = overs
        st["players"] = [E.participant(970_100_001, USERS[0], "Alice"),
                         E.participant(970_100_002, USERS[1], "Bob")]
        S.save(b, "registration", int(time.time()) + 30)
        bid = b["id"]
        for _ in range(200):
            b = S.load(battle_id=bid)
            if b["status"] == "active":
                return bid
            now = int(time.time())
            if b["status"] == "registration":
                S.begin(b, now)
            else:
                S.next_phase(b, now)
        self.fail("battle did not reach active")

    def test_downtime_grace_restores_shot_clock_without_timeout(self):
        from services import hitfest_service as S
        from services import hitfest_engine as E
        from services import hitfest_recovery as RECV
        from handlers.hitfest import _sweep_one
        H = self._H
        bid = self._active_battle()
        b = S.load(battle_id=bid)
        deadline = int(time.time()) - 100           # a shot clock...
        S.save(b, "active", deadline)
        b = S.load(battle_id=bid)
        H._BOOT_AT = deadline + 10                   # ...that lapsed BEFORE boot
        before = E.active(b["state"])["timeouts"]
        nb = _sweep_one(bid)
        self.assertEqual(nb["status"], "active")
        self.assertEqual(nb["deadline"], 0)          # re-stamp a fresh window at publish
        self.assertEqual(nb["state"].get("recovered_for_boot"), H._BOOT_AT)
        self.assertEqual(E.active(nb["state"])["timeouts"], before)   # NO miss charged
        self.assertIn("boot_grace", [e["kind"] for e in RECV.recent(bid)])

    def test_live_play_timeout_auto_plays_exactly_one_ball(self):
        from services import hitfest_service as S
        from services import hitfest_engine as E
        from services import hitfest_recovery as RECV
        from handlers.hitfest import _sweep_one
        H = self._H
        bid = self._active_battle()
        b = S.load(battle_id=bid)
        deadline = int(time.time()) - 5
        S.save(b, "active", deadline)
        b = S.load(battle_id=bid)
        H._BOOT_AT = deadline - 50                   # booted BEFORE the deadline → live play
        nb = _sweep_one(bid)
        self.assertIsNone(nb["state"].get("recovered_for_boot"))       # not graced
        self.assertEqual(E.active(nb["state"])["timeouts"], 1)         # exactly one miss
        self.assertNotIn("boot_grace", [e["kind"] for e in RECV.recent(bid)])

    def test_grace_never_replays_committed_delivery(self):
        from services import hitfest_service as S
        from services import hitfest_engine as E
        from handlers.hitfest import _sweep_one
        H = self._H
        bid = self._active_battle()
        b = S.load(battle_id=bid)
        st = b["state"]
        E.simulate(st, "Drive", manual=True)          # one genuinely committed ball
        active = E.active(st)
        runs_before = E.total(active)
        deliv_before = len(active["deliveries"])
        over_before = len(st["over"])
        deadline = int(time.time()) - 100
        S.save(b, "active", deadline)                 # persists the committed ball
        b = S.load(battle_id=bid)
        H._BOOT_AT = deadline + 10
        nb = _sweep_one(bid)
        active2 = E.active(nb["state"])
        self.assertEqual(E.total(active2), runs_before)            # nothing replayed
        self.assertEqual(len(active2["deliveries"]), deliv_before)
        self.assertEqual(len(nb["state"]["over"]), over_before)
        self.assertEqual(nb["deadline"], 0)

    def test_incomplete_active_state_routed_to_interrupted(self):
        from services import hitfest_service as S
        from services import hitfest_recovery as RECV
        from handlers.hitfest import _sweep_one
        bid = self._active_battle()
        b = S.load(battle_id=bid)
        b["state"]["index"] = 99                       # structurally impossible → guard
        S.save(b, "active", int(time.time()) + 30)
        nb = _sweep_one(bid)
        self.assertEqual(nb["status"], "interrupted")
        self.assertIn("interrupted", [e["kind"] for e in RECV.recent(bid)])
        self.assertEqual(_sweep_one(bid)["status"], "recovery")
        self.assertEqual(_sweep_one(bid)["status"], "cancelled")
        self.assertIsNone(S.load(chat=b["chat"]))

    def test_recovery_resumes_started_battle(self):
        from services import hitfest_service as S
        from services import hitfest_recovery as RECV
        from handlers.hitfest import _sweep_one
        bid = self._active_battle()
        b = S.load(battle_id=bid)
        S.transition(b, "interrupted", 0)
        b = S.load(battle_id=bid)
        S.transition(b, "recovery", 0)
        nb = _sweep_one(bid)
        self.assertEqual(nb["status"], "active")       # started → resumed
        self.assertEqual(nb["deadline"], 0)            # fresh timer at next publish
        self.assertIn("recovered", [e["kind"] for e in RECV.recent(bid)])

    def test_recovery_cancels_unstarted_battle(self):
        from services import hitfest_service as S
        from services import hitfest_engine as E
        from services import hitfest_recovery as RECV
        from handlers.hitfest import _sweep_one
        b = S.load(chat=CHAT)
        if b:
            S.save(b, "cancelled", 0)
        b = S.create(CHAT, owner=USERS[0])
        b["state"]["players"] = [E.participant(970_100_001, USERS[0], "Alice"),
                                 E.participant(970_100_002, USERS[1], "Bob")]
        S.save(b, "recovery", 0)                        # in recovery with no "started"
        bid = b["id"]
        nb = _sweep_one(bid)
        self.assertEqual(nb["status"], "cancelled")    # unstarted → closed safely
        self.assertIn("cancelled_stale", [e["kind"] for e in RECV.recent(bid)])

    def test_recovery_events_recorded_and_queryable(self):
        from services import hitfest_recovery as RECV
        battle = {"id": 918273, "chat": CHAT, "revision": 7}
        self.assertIsNotNone(RECV.record("boot_grace", battle, "first"))
        self.assertIsNotNone(RECV.record("interrupted", battle))
        self.assertIsNone(RECV.record("not_a_kind", battle))       # unknown kind rejected
        rows = RECV.recent(918273)
        self.assertEqual([r["kind"] for r in rows[:2]], ["interrupted", "boot_grace"])
        self.assertEqual(rows[0]["revision"], 7)
        self.assertEqual(rows[0]["chat_id"], CHAT)


class MigrationTests(unittest.TestCase):
    """Topic 44: migration & backward compatibility.

    Legacy (pre-2.0, schema v<2) in-flight battles are safely CANCELLED (never
    reinterpreted under 2.0 rules); legacy COMPLETED records are preserved
    untouched, their trustworthy aggregate totals import while delivery-derived
    advanced stats stay unavailable (never estimated).

    Uses a dedicated chat so the fact-table assertions are isolated from the 2.0
    records other suites leave for the shared users in the module SQLite DB."""

    MIG_CHAT = CHAT - 313

    def setUp(self):
        from services import hitfest_service as S
        from models_hitfest import HitFestManagerStat
        from database import get_session
        b = S.load(chat=self.MIG_CHAT)
        if b:
            S.save(b, "cancelled", 0)
        s = get_session()
        try:
            s.query(HitFestManagerStat).filter_by(chat_id=self.MIG_CHAT).delete()
            s.commit()
        finally:
            s.close()
        self._S = S

    def tearDown(self):
        b = self._S.load(chat=self.MIG_CHAT)
        if b:
            self._S.save(b, "cancelled", 0)

    def _legacy_inflight(self, status="active"):
        """A legacy (v<2) battle still in live play."""
        from services import hitfest_service as S
        from services import hitfest_engine as E
        b = S.create(self.MIG_CHAT, owner=USERS[0])
        st = b["state"]
        st["v"] = 1                                     # LEGACY schema
        st["mode"], st["overs"] = "classic", 1
        st["players"] = [E.participant(970_100_001, USERS[0], "Alice"),
                         E.participant(970_100_002, USERS[1], "Bob")]
        S.save(b, status, int(time.time()) + 120)
        return b["id"]

    def _legacy_completed(self, *, sixes=5, fours=3, runs=80, balls=20):
        """A legacy COMPLETED record: aggregate totals only (no rounds/deliveries)."""
        from services import hitfest_service as S
        from services import hitfest_engine as E
        b = S.create(self.MIG_CHAT, owner=USERS[0])
        st = b["state"]
        st["v"] = 1
        st["mode"], st["overs"] = "classic", 1
        st["completed_at"] = int(time.time())
        a = E.participant(970_100_001, USERS[0], "Alice")
        a.update(runs=runs, balls=balls, sixes=sixes, fours=fours, nines=0)
        opp = E.participant(970_100_002, USERS[1], "Bob")
        opp.update(runs=10, balls=12, sixes=0, fours=1)
        st["players"] = [a, opp]
        S.save(b, "completed", 0)
        return b["id"]

    def test_legacy_inflight_dry_run_lists_without_changing(self):
        from services import hitfest_migration as MIG
        from services import hitfest_service as S
        bid = self._legacy_inflight()
        rep = MIG.cancel_legacy_inflight(self.MIG_CHAT, dry_run=True)
        self.assertIn(bid, rep["candidates"])
        self.assertEqual(rep["cancelled"], [])
        self.assertEqual(S.load(battle_id=bid)["status"], "active")   # untouched

    def test_legacy_inflight_cancelled_with_audit(self):
        from services import hitfest_migration as MIG
        from services import hitfest_service as S
        from services import hitfest_recovery as RECV
        bid = self._legacy_inflight()
        rep = MIG.cancel_legacy_inflight(self.MIG_CHAT, dry_run=False)
        self.assertIn(bid, rep["cancelled"])
        self.assertEqual(S.load(battle_id=bid)["status"], "cancelled")
        self.assertIn("cancelled_stale", [e["kind"] for e in RECV.recent(bid)])

    def test_sweeper_cancels_legacy_inflight(self):
        # The sweeper applies the same migration policy autonomously, ahead of the
        # disabled-chat branch, so no legacy battle is ever driven under 2.0.
        import handlers.hitfest as H
        from services import hitfest_recovery as RECV
        saved = (H.allowed, H.protected)
        H.allowed = lambda chat: True
        H.protected = lambda chat: False
        try:
            bid = self._legacy_inflight()
            nb = H._sweep_one(bid)
            self.assertEqual(nb["status"], "cancelled")
            self.assertIn("cancelled_stale", [e["kind"] for e in RECV.recent(bid)])
        finally:
            H.allowed, H.protected = saved

    def test_completed_legacy_record_is_preserved(self):
        # A 2.0 battle NEVER rewrites a legacy completed record's committed state.
        import json
        from services import hitfest_service as S
        bid = self._legacy_completed()
        before = json.dumps(S.load(battle_id=bid)["state"], sort_keys=True)
        S.backfill(self.MIG_CHAT)                                 # import totals
        S.rematch(S.load(battle_id=bid), USERS[0], deadline=int(time.time()) + 60)
        after = json.dumps(S.load(battle_id=bid)["state"], sort_keys=True)
        self.assertEqual(before, after)                  # byte-identical
        self.assertEqual(S.load(battle_id=bid)["state"]["v"], 1)   # still legacy

    def test_trustworthy_totals_import_advanced_stats_unavailable(self):
        from services import hitfest_service as S
        from services import hitfest_stats as ST
        from models_hitfest import HitFestManagerStat
        from database import get_session
        bid = self._legacy_completed(sixes=5, fours=3, runs=80, balls=20)
        S.backfill(self.MIG_CHAT)
        card = S.career(USERS[0], self.MIG_CHAT)
        self.assertIsNone(card["strike_rate"])
        self.assertIsNone(card["average"])
        s = get_session()
        try:
            row = (s.query(HitFestManagerStat)
                   .filter_by(battle_id=bid, manager_id=USERS[0]).one())
            # Trustworthy aggregates imported:
            self.assertEqual(row.sixes, 5)
            self.assertEqual(row.fours, 3)
            self.assertEqual(row.credited_runs, 80)
            self.assertEqual(row.boundaries, 8)
            # Advanced (delivery/round-derived) stats UNAVAILABLE, not estimated:
            self.assertEqual(row.has_rounds, 0)
            self.assertEqual(row.raw_runs, 0)            # no per-round batting stored
            self.assertEqual(row.v, ST.SCHEMA)
        finally:
            s.close()

    def test_requires_rounds_metric_excludes_legacy_rows(self):
        # "sixes" (a trustworthy aggregate) ranks the legacy manager; "raw_runs"
        # (a ball-evidence metric) excludes it rather than ranking a fabricated 0.
        from services import hitfest_service as S
        self._legacy_completed(sixes=7)
        S.backfill(self.MIG_CHAT)
        sixes, _ = S.leaderboard("sixes", chat=self.MIG_CHAT, limit=10)
        self.assertIn(USERS[0], [r["manager_id"] for r in sixes])
        raw, _ = S.leaderboard("raw_runs", chat=self.MIG_CHAT, limit=10)
        self.assertNotIn(USERS[0], [r["manager_id"] for r in raw])

    def test_classify_distinguishes_record_kinds(self):
        from services import hitfest_migration as MIG
        from services import hitfest_service as S
        self._legacy_completed()
        S.backfill(self.MIG_CHAT)
        rep = MIG.classify(self.MIG_CHAT)
        self.assertGreaterEqual(rep["legacy"], 1)        # a has_rounds=0 record
        self.assertGreaterEqual(rep["classic"], 1)
        self.assertEqual(rep["modified"], 0)             # no power-card records here


if __name__ == "__main__":
    unittest.main()
