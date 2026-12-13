"""HitFest 2.0 — progression & competition tests (Topics 29–33).

Pure tests (no DB) for the ranking mathematics, challenge/achievement
definitions and prediction statistics, plus DB-backed tests for the idempotent
completion-hook processing (ranked RP, achievement unlocks, challenge progress,
prediction resolution, weekly championship finalization).

Uses the same throwaway-SQLite single-registry swap as the lifecycle suite so it
never builds a second mapper registry.
"""
import os
import tempfile
import unittest

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

_PATH = None
_ENGINE = None
_SAVED_FACTORY = None
_SAVED_ENGINE = None
CHAT = -1001999555


def setUpModule():
    global _PATH, _ENGINE, _SAVED_FACTORY, _SAVED_ENGINE
    import database
    import models  # noqa: F401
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


# ── Topic 29: ranking mathematics (pure) ──────────────────────────────────────

class RankingMathTests(unittest.TestCase):
    def test_division_bands(self):
        from services import hitfest_ranking as RK
        cases = {0: "Bronze", 499: "Bronze", 500: "Silver", 999: "Silver",
                 1000: "Gold", 1499: "Gold", 1500: "Diamond", 1999: "Diamond",
                 2000: "Master", 2499: "Master", 2500: "Legend", 2999: "Legend",
                 3000: "Immortal", 9999: "Immortal"}
        for rp, name in cases.items():
            self.assertEqual(RK.division(rp), name, rp)

    def test_shared_finish_is_a_half_and_nets_zero_when_level(self):
        from services import hitfest_ranking as RK
        d = RK.rank_deltas([
            dict(manager_id="A", rank=1, rp=1000, provisional=False),
            dict(manager_id="B", rank=1, rp=1000, provisional=False)])
        self.assertEqual(d, {"A": 0, "B": 0})

    def test_solo_or_duplicate_lobby_earns_no_rp(self):
        from services import hitfest_ranking as RK
        self.assertEqual(RK.rank_deltas([dict(manager_id="A", rank=1, rp=1000)]), {})
        # Two rows for the same manager collapse to one → still a solo lobby.
        self.assertEqual(
            RK.rank_deltas([dict(manager_id="A", rank=1, rp=1000),
                            dict(manager_id="A", rank=2, rp=1000)]), {})

    def test_zero_sum_within_a_battle(self):
        from services import hitfest_ranking as RK
        d = RK.rank_deltas([
            dict(manager_id="A", rank=1, rp=1000, provisional=False),
            dict(manager_id="B", rank=2, rp=1000, provisional=False),
            dict(manager_id="C", rank=3, rp=1000, provisional=False)])
        self.assertEqual(sum(d.values()), 0)
        self.assertGreater(d["A"], d["C"])

    def test_stronger_manager_converges_higher_long_term(self):
        from services import hitfest_ranking as RK
        a = b = 1000
        for _ in range(80):
            d = RK.rank_deltas([
                dict(manager_id="A", rank=1, rp=a, provisional=False),
                dict(manager_id="B", rank=2, rp=b, provisional=False)])
            a = RK.apply_floor(a + d["A"])
            b = RK.apply_floor(b + d["B"])
        self.assertGreater(a, b)
        self.assertGreater(a - b, 300)      # a clear, stable separation emerges

    def test_provisional_moves_faster_than_established(self):
        from services import hitfest_ranking as RK
        prov = RK.rank_deltas([
            dict(manager_id="A", rank=1, rp=1000, provisional=True),
            dict(manager_id="B", rank=2, rp=1000, provisional=True)])["A"]
        est = RK.rank_deltas([
            dict(manager_id="A", rank=1, rp=1000, provisional=False),
            dict(manager_id="B", rank=2, rp=1000, provisional=False)])["A"]
        self.assertGreater(prov, est)

    def test_farming_a_far_weaker_opponent_nets_about_zero(self):
        from services import hitfest_ranking as RK
        d = RK.rank_deltas([
            dict(manager_id="A", rank=1, rp=2300, provisional=False),
            dict(manager_id="B", rank=2, rp=200, provisional=False)])
        self.assertEqual(d["A"], 0)

    def test_familiarity_damps_repeat_gains(self):
        from services import hitfest_ranking as RK
        base = RK.rank_deltas([
            dict(manager_id="A", rank=1, rp=1000, provisional=False, familiarity=1.0),
            dict(manager_id="B", rank=2, rp=1000, provisional=False, familiarity=1.0)])["A"]
        damped = RK.rank_deltas([
            dict(manager_id="A", rank=1, rp=1000, provisional=False, familiarity=0.2),
            dict(manager_id="B", rank=2, rp=1000, provisional=False, familiarity=0.2)])["A"]
        self.assertGreater(base, damped)
        self.assertGreaterEqual(damped, 0)


# ── Topic 29: ranked service (DB, idempotent) ────────────────────────────────

def _player(user, tg, runs, *, name=None, balls=6, manual=6, sixes=0):
    return dict(user=user, tg=tg, name=name or f"M{user}", runs=runs, bonus=0,
                wickets=0, sixes=sixes, balls=balls, manual=manual,
                rounds=[], deliveries=[])


def _battle(bid, players, *, ranked=True, fmt="super_over", mode="classic",
            status="completed", chat=CHAT):
    return dict(id=bid, chat=chat, status=status,
                state=dict(players=players, ranked=ranked, format=fmt, mode=mode,
                           engine="v4"))


class RankedServiceTests(unittest.TestCase):
    def test_apply_ranked_rates_and_is_idempotent(self):
        from services import hitfest_service as S
        b = _battle(9001, [_player(5001, 111, 80), _player(5002, 112, 40)])
        n = S.apply_ranked(b)
        self.assertEqual(n, 2)
        winner = S.ranked_profile(5001, CHAT)
        loser = S.ranked_profile(5002, CHAT)
        self.assertIsNotNone(winner)
        self.assertGreater(winner["rp"], loser["rp"])
        self.assertTrue(winner["provisional"])          # first ranked battle
        self.assertEqual(winner["ranked_battles"], 1)
        # Re-running the same battle credits nothing new (ledger idempotency).
        rp_before = winner["rp"]
        self.assertEqual(S.apply_ranked(b), 0)
        self.assertEqual(S.ranked_profile(5001, CHAT)["rp"], rp_before)
        self.assertEqual(S.ranked_profile(5001, CHAT)["ranked_battles"], 1)

    def test_non_classic_and_casual_and_solo_earn_no_rp(self):
        from services import hitfest_service as S
        # Street Mayhem is excluded from RP.
        self.assertEqual(S.apply_ranked(_battle(
            9010, [_player(5101, 211, 80), _player(5102, 212, 10)],
            fmt="street_mayhem", mode="street")), 0)
        # Casual (ranked flag off) earns no RP.
        self.assertEqual(S.apply_ranked(_battle(
            9011, [_player(5103, 213, 80), _player(5104, 214, 10)], ranked=False)), 0)
        # Fewer than two manual managers (one AFK) → not rated.
        afk = _player(5106, 216, 10, manual=0)          # manual < 50% → not manual_ok
        self.assertEqual(S.apply_ranked(_battle(
            9012, [_player(5105, 215, 80), afk])), 0)
        for mid in (5101, 5103, 5105, 5106):
            self.assertIsNone(S.ranked_profile(mid, CHAT))


# ── Topic 30: achievements (pure + DB) ───────────────────────────────────────

class AchievementRegistryTests(unittest.TestCase):
    def test_firsts_and_milestones(self):
        from services import hitfest_achievements as ACH
        self.assertEqual(ACH.evaluate({}), set())
        self.assertIn("first_battle", ACH.evaluate(dict(played=1)))
        self.assertIn("first_six", ACH.evaluate(dict(sixes=1)))
        self.assertNotIn("power_hitter", ACH.evaluate(dict(sixes=99)))
        self.assertIn("power_hitter", ACH.evaluate(dict(sixes=100)))
        self.assertIn("six_machine", ACH.evaluate(dict(sixes=500)))
        self.assertIn("boundary_emperor", ACH.evaluate(dict(boundaries=1000)))
        self.assertIn("hitfest_goat", ACH.evaluate(dict(wins=100)))
        self.assertIn("ice_cold", ACH.evaluate(dict(final_ball_wins=10)))
        self.assertIn("unstoppable", ACH.evaluate(dict(win_streak=5)))
        self.assertIn("total_destruction", ACH.evaluate(dict(six_sixes_overs=1)))
        self.assertIn("master_predictor",
                      ACH.evaluate(dict(predict_eligible=20, predict_accuracy=70.0)))
        self.assertNotIn("master_predictor",
                         ACH.evaluate(dict(predict_eligible=20, predict_accuracy=69.9)))

    def test_title_round_trips_to_a_key(self):
        from services import hitfest_achievements as ACH
        for key in ACH.ORDER:
            self.assertTrue(ACH.title(key))
            self.assertTrue(ACH.description(key))


def test_final_ball_win_extraction():
    """A final-ball boundary that seals an outright win → final_ball_win=1."""
    from services import hitfest_engine as E
    from services import hitfest_stats as ST
    a = E.participant(1, 10, "A"); a["runs"] = 24; a["sixes"] = 4
    a["rounds"] = [dict(round=0, runs=24, wkts=0, extras=0,
                        bat=[dict(name="P", version="Base", runs=24, balls=6,
                                  fours=0, sixes=4, out=False, how=None)])]
    a["deliveries"] = [dict(legal=True, round=0, outcome=str(r), runs=r, seq=i)
                       for i, r in enumerate([6, 6, 6, 0, 0, 6], 7)]
    b = E.participant(2, 20, "B")
    b["runs"] = 20
    b["deliveries"] = [dict(legal=True, round=0, outcome="1", runs=1, seq=6)]
    battle = dict(id=1, chat=-100, status="completed",
                  state=dict(players=[a, b], v=4, mode="classic",
                             format="super_over", ranked=True, engine="v4",
                             completed_at=1_700_000_000))
    rows = {r["manager_id"]: r for r in ST.extract(battle)}
    assert rows[10]["final_ball_win"] == 1
    assert rows[20]["final_ball_win"] == 0
    b["runs"] = 1  # already ahead
    assert ST.extract(battle)[0]["final_ball_win"] == 0
    b["runs"] = 18  # already ahead on sixes
    assert ST.extract(battle)[0]["final_ball_win"] == 0
    b["sixes"] = 3  # previously tied
    assert ST.extract(battle)[0]["final_ball_win"] == 1
    b["deliveries"][-1]["seq"] = 13  # another manager batted later
    assert ST.extract(battle)[0]["final_ball_win"] == 0


def _insert_stat(**kw):
    from database import get_session
    from models_hitfest import HitFestManagerStat
    s = get_session()
    try:
        row = HitFestManagerStat(**kw)
        s.add(row)
        s.commit()
    finally:
        s.close()


class AchievementServiceTests(unittest.TestCase):
    def test_unlock_firsts_idempotent_and_equip(self):
        from services import hitfest_service as S
        mid, tg = 6001, 611
        _insert_stat(battle_id=70001, manager_id=mid, tg_id=tg, name="Ace",
                     chat_id=CHAT, completed_at=1_700_000_000, sixes=5,
                     outright_win=1, podium=1, over30=1, v=2)
        battle = dict(id=70001, chat=CHAT, status="completed",
                      state=dict(players=[dict(user=mid, tg=tg, name="Ace")]))
        n = S.unlock_achievements(battle)
        self.assertGreaterEqual(n, 4)
        have = S.unlocked_achievements(mid)
        for key in ("first_battle", "first_six", "first_victory", "first_30over"):
            self.assertIn(key, have)
        self.assertNotIn("power_hitter", have)         # only 5 career sixes
        # Idempotent: a re-run unlocks nothing new.
        self.assertEqual(S.unlock_achievements(battle), 0)
        # Equip an unlocked title; a locked one is refused. Cosmetic only.
        from services import hitfest_achievements as ACH
        self.assertTrue(S.equip_title(mid, CHAT, ACH.title("first_six")))
        self.assertEqual(S.get_equipped_title(mid, CHAT), ACH.title("first_six"))
        self.assertIsNone(S.ranked_profile(mid, CHAT))
        self.assertNotIn(mid, [r["manager_id"] for r in S.ranked_leaderboard(CHAT)[0]])
        self.assertFalse(S.equip_title(mid, CHAT, ACH.title("hitfest_goat")))
        self.assertTrue(S.equip_title(mid, CHAT, None))
        self.assertIsNone(S.get_equipped_title(mid, CHAT))

    def test_ice_cold_needs_ten_final_ball_wins(self):
        from services import hitfest_service as S
        mid, tg = 6002, 612
        for i in range(9):
            _insert_stat(battle_id=71000 + i, manager_id=mid, tg_id=tg, name="Cool",
                         chat_id=CHAT, completed_at=1_700_000_000 + i,
                         outright_win=1, final_ball_win=1, v=2)
        battle = dict(id=71000, chat=CHAT, status="completed",
                      state=dict(players=[dict(user=mid, tg=tg, name="Cool")]))
        S.unlock_achievements(battle)
        self.assertNotIn("ice_cold", S.unlocked_achievements(mid))   # only 9
        _insert_stat(battle_id=71099, manager_id=mid, tg_id=tg, name="Cool",
                     chat_id=CHAT, completed_at=1_700_000_099,
                     outright_win=1, final_ball_win=1, v=2)
        S.unlock_achievements(dict(id=71099, chat=CHAT, status="completed",
                                   state=dict(players=[dict(user=mid, tg=tg, name="Cool")])))
        self.assertIn("ice_cold", S.unlocked_achievements(mid))      # 10 now


# ── Topic 31: challenges (pure + DB) ─────────────────────────────────────────

class ChallengeMathTests(unittest.TestCase):
    def test_current_keys_deterministic_and_rotating(self):
        from services import hitfest_challenges as CH
        a = CH.current_keys("daily", "d:2026-12-12")
        self.assertEqual(a, CH.current_keys("daily", "d:2026-12-12"))   # stable
        self.assertEqual(len(a), CH.ACTIVE_DAILY)
        self.assertTrue(set(a) <= set(CH.DAILY_ORDER))
        # A different period generally rotates the set.
        diff = any(CH.current_keys("daily", f"d:2026-12-{d:02d}") != a
                   for d in range(1, 20))
        self.assertTrue(diff)

    def test_measure_reads_committed_metrics(self):
        from services import hitfest_challenges as CH
        m = dict(sixes=15, wins=1, podium=1, over30=1, over36=0, boundaries=4,
                 boundary_streak=5, six_streak=3, no_auto=1, balls=6, fours=0, nines=0)
        self.assertEqual(CH.measure("d_sixes", m), 15)
        self.assertEqual(CH.measure("d_wins", m), 1)
        self.assertEqual(CH.measure("d_streak", m), 1)       # streak>=5
        self.assertEqual(CH.measure("d_no_auto", m), 1)
        self.assertEqual(CH.measure("d_big_over", m), 1)
        self.assertEqual(CH.measure("unknown", m), 0)

    def test_metrics_from_fully_manual_flag(self):
        from services import hitfest_challenges as CH
        fr = dict(sixes=2, fours=1, nines=0, boundaries=3, outright_win=1, podium=1,
                  over30=1, over36=0, best_over=30, longest_boundary_streak=3,
                  longest_six_streak=2, balls_faced=6)
        self.assertEqual(CH.metrics_from(fr, dict(balls=6, manual=6))["no_auto"], 1)
        self.assertEqual(CH.metrics_from(fr, dict(balls=6, manual=3))["no_auto"], 0)
        for source in ("timeout", "auto", "manual"):
            log = [dict(legal=False, source=source)] + [dict(legal=True, source="manual")] * 6
            player = dict(balls=6, manual=6, deliveries=log)
            self.assertEqual(CH.metrics_from(fr, player)["no_auto"], int(source == "manual"))


def _mk_user(tg):
    from database import get_session
    from models import User
    s = get_session()
    try:
        u = User(telegram_id=tg, first_name=f"U{tg}")
        s.add(u)
        s.flush()
        uid = u.id
        s.commit()
        return uid
    finally:
        s.close()


def _rich_winner(user, tg):
    """A participant who satisfies every challenge metric (so whichever set is
    active this period advances): a 36-run six-sixes over played fully manually,
    winning outright."""
    from services import hitfest_engine as E
    p = E.participant(tg, user, f"W{user}")
    p["runs"], p["sixes"], p["balls"], p["manual"], p["best_over"] = 36, 6, 6, 6, 36
    p["rounds"] = [dict(round=0, runs=36, wkts=0, extras=0,
                        bat=[dict(name="P", version="Base", runs=36, balls=6,
                                  fours=0, sixes=6, out=False, how=None)])]
    p["deliveries"] = [dict(legal=True, round=0, outcome="6", runs=6) for _ in range(6)]
    return p


class ChallengeServiceTests(unittest.TestCase):
    def test_advance_is_committed_driven_idempotent_and_rewards(self):
        from services import hitfest_service as S
        from services import hitfest_challenges as CH
        from services import hitfest_stats as ST
        win_id = _mk_user(975_200_001)
        lose_id = _mk_user(975_200_002)
        a = _rich_winner(win_id, 975_200_001)
        b = E_participant_loser(lose_id, 975_200_002)
        battle = dict(id=73001, chat=CHAT, status="completed",
                      state=dict(players=[a, b], v=4, mode="classic",
                                 format="super_over", ranked=True, engine="v4",
                                 completed_at=1_700_000_000))
        adv = S.advance_challenges(battle)
        self.assertGreater(adv, 0)
        board = S.challenge_board(win_id, CHAT)
        fr = [r for r in ST.extract(battle) if r["manager_id"] == win_id][0]
        metrics = CH.metrics_from(fr, a)
        self.assertTrue(any(c["progress"] > 0 for c in board))
        for c in board:
            self.assertEqual(c["progress"], min(c["target"], CH.measure(c["key"], metrics)))
        # A target-1 challenge that completed with an eligible user is claimed.
        completed = [c for c in board if c["progress"] >= c["target"]]
        self.assertTrue(completed)
        self.assertTrue(all(c["claimed"] for c in completed))
        # Idempotent: a re-run of the same battle changes nothing.
        before = [(c["key"], c["progress"], c["claimed"]) for c in board]
        S.advance_challenges(battle)
        after = [(c["key"], c["progress"], c["claimed"])
                 for c in S.challenge_board(win_id, CHAT)]
        self.assertEqual(before, after)


def E_participant_loser(user, tg):
    from services import hitfest_engine as E
    p = E.participant(tg, user, f"L{user}")
    p["runs"], p["balls"], p["manual"] = 4, 6, 6
    p["deliveries"] = [dict(legal=True, round=0, outcome="1", runs=1)]
    return p


# ── Topic 32: weekly championship (pure + DB) ────────────────────────────────

class ChampionshipMathTests(unittest.TestCase):
    def test_longer_format_does_not_dominate(self):
        from services import hitfest_championship as CP
        # A 1-over blitz: 24 off 6 (rate 4.0) winning outright.
        blitz = dict(credited_runs=24, balls_faced=6, outright_win=1,
                     shared_top=0, podium=1)
        # A 3-over grind: 50 off 18 (rate ~2.8), also a win — more TOTAL runs.
        grind = dict(credited_runs=50, balls_faced=18, outright_win=1,
                     shared_top=0, podium=1)
        self.assertGreater(CP.normalized_score(blitz), CP.normalized_score(grind))

    def test_standings_counts_best_n(self):
        from services import hitfest_championship as CP
        rows = []
        # Manager A: 12 performances; only the best 10 should count.
        for i in range(12):
            rows.append(dict(manager_id=1, tg_id=11, name="A", credited_runs=30,
                             balls_faced=6, outright_win=1, shared_top=0, podium=1,
                             sixes=3, best_over=30, completed_at=1000 + i, battle_id=i))
        rows.append(dict(manager_id=2, tg_id=22, name="B", credited_runs=6,
                         balls_faced=6, outright_win=0, shared_top=0, podium=0,
                         sixes=0, best_over=6, completed_at=2000, battle_id=99))
        table = CP.standings(rows, max_counted=10)
        a = next(r for r in table if r["manager_id"] == 1)
        self.assertEqual(a["counted"], 10)             # capped
        self.assertEqual(a["played"], 12)
        self.assertEqual(table[0]["manager_id"], 1)    # A leads

    def test_category_awards_omit_when_no_evidence(self):
        from services import hitfest_championship as CP
        self.assertEqual(CP.category_awards([]), {})
        rows = [dict(name="A", sixes=0, best_over=0, credited_runs=0)]
        self.assertEqual(CP.category_awards(rows), {})  # nothing > 0


class ChampionshipServiceTests(unittest.TestCase):
    PAST = 1_700_000_000       # a long-finished week relative to "now"

    def test_finalize_is_idempotent_and_unlocks_weekly_champion(self):
        from services import hitfest_service as S
        champ = _mk_user(976_300_001)
        runner = _mk_user(976_300_002)
        _insert_stat(battle_id=74001, manager_id=champ, tg_id=976_300_001, name="Champ",
                     chat_id=CHAT, completed_at=self.PAST, ranked=1, manual_ok=1, format="super_over",
                     credited_runs=30, balls_faced=6, outright_win=1, podium=1,
                     sixes=6, best_over=30, v=2)
        _insert_stat(battle_id=74001, manager_id=runner, tg_id=976_300_002, name="Run",
                     chat_id=CHAT, completed_at=self.PAST, ranked=1, manual_ok=1, format="super_over",
                     credited_runs=10, balls_faced=6, outright_win=0, podium=1,
                     rank=2, v=2)
        written = S.finalize_week(CHAT)
        self.assertGreaterEqual(written, 2)
        wk, rows, awards = S.latest_championship(CHAT)
        self.assertIsNotNone(wk)
        self.assertEqual(rows[0]["name"], "Champ")
        self.assertIn("six_machine", awards)           # champion hit 6 sixes
        self.assertIn("weekly_champion", S.unlocked_achievements(champ))
        self.assertNotIn("weekly_champion", S.unlocked_achievements(runner))
        # Idempotent: re-finalizing writes nothing new.
        self.assertEqual(S.finalize_week(CHAT), 0)
        hof = S.hall_of_fame(CHAT)
        self.assertTrue(any(h["name"] == "Champ" for h in hof))

    def test_finalize_ignores_casual_and_current_week(self):
        from services import hitfest_service as S
        import time as _t
        mid = _mk_user(976_300_003)
        # Casual (ranked=0) in a past week → excluded from the championship.
        _insert_stat(battle_id=74100, manager_id=mid, tg_id=976_300_003, name="Cas",
                     chat_id=-2002, completed_at=self.PAST, ranked=0,
                     credited_runs=50, balls_faced=6, outright_win=1, v=2)
        # A ranked row in the CURRENT week → live only, not finalized.
        _insert_stat(battle_id=74101, manager_id=mid, tg_id=976_300_003, name="Cas",
                     chat_id=-2002, completed_at=int(_t.time()), ranked=1, manual_ok=1, format="super_over",
                     credited_runs=40, balls_faced=6, outright_win=1, v=2)
        for bid, fmt, manual, modified in [(74101, "super_over", 1, 0),
                (74102, "street_mayhem", 1, 0), (74103, "super_over", 0, 0),
                (74104, "super_over", 1, 1)]:
            for uid in ([20] if bid == 74101 else [21, 22]):
                _insert_stat(battle_id=bid, manager_id=uid, tg_id=uid, name="Test",
                             chat_id=-2002, completed_at=int(_t.time()), ranked=1,
                             manual_ok=manual, format=fmt, modified=modified, credited_runs=50)
        self.assertEqual(S.finalize_week(-2002), 0)
        wk, rows, _awards = S.latest_championship(-2002)
        self.assertIsNone(wk)
        live, _monday = S.current_week_standings(-2002)
        self.assertEqual({r["manager_id"] for r in live}, {mid, 20})


# ── Topic 33: spectator predictions (pure + DB) ──────────────────────────────

class PredictionStatsMathTests(unittest.TestCase):
    def test_streaks_accuracy_and_unpopular(self):
        from services import hitfest_stats as ST
        rows = [
            dict(predicted_tg=1, correct=1, unpopular=0, created_at=1, battle_id=1),
            dict(predicted_tg=1, correct=0, unpopular=0, created_at=2, battle_id=2),
            dict(predicted_tg=2, correct=1, unpopular=1, created_at=3, battle_id=3),
            dict(predicted_tg=1, correct=1, unpopular=0, created_at=4, battle_id=4),
        ]
        d = ST.prediction_stats(rows)
        self.assertEqual(d["total"], 4)
        self.assertEqual(d["correct"], 3)
        self.assertEqual(d["incorrect"], 1)
        self.assertEqual(d["accuracy"], 75.0)
        self.assertEqual(d["current_streak"], 2)       # last two correct
        self.assertEqual(d["best_streak"], 2)
        self.assertEqual(d["unpopular_correct"], 1)
        self.assertEqual(d["most_supported_tg"], 1)     # picked thrice
        self.assertEqual(d["most_supported_count"], 3)

    def test_empty(self):
        from services import hitfest_stats as ST
        d = ST.prediction_stats([])
        self.assertEqual((d["total"], d["accuracy"], d["current_streak"]), (0, 0.0, 0))


def _live_poll_battle(bid, chat, poll_id, option_tgs):
    from database import get_session
    from models_hitfest import HitFestBattle
    import json as _j
    s = get_session()
    try:
        s.add(HitFestBattle(
            id=bid, chat_id=chat, active_slot=chat, status="prediction", revision=0,
            deadline=0, rendered_revision=-1,
            state_json=_j.dumps(dict(players=[], prediction_poll=dict(
                poll_id=poll_id, option_tgs=option_tgs, closed=False, result=None)))))
        s.commit()
    finally:
        s.close()


def _insert_prediction(**kw):
    from database import get_session
    from models_hitfest import HitFestPrediction
    s = get_session()
    try:
        s.add(HitFestPrediction(**kw))
        s.commit()
    finally:
        s.close()


class PredictionServiceTests(unittest.TestCase):
    def test_record_last_vote_wins_retract_and_scoping(self):
        from services import hitfest_service as S
        from database import get_session
        from models_hitfest import HitFestPrediction
        poll = "poll-abc"
        _live_poll_battle(78001, -3003, poll, option_tgs=[111, 222])
        self.assertTrue(S.record_prediction(poll, 900, [0]))       # votes for 111
        self.assertTrue(S.record_prediction(poll, 900, [1]))       # changes to 222
        s = get_session()
        try:
            row = s.query(HitFestPrediction).filter_by(poll_id=poll, voter_tg=900).one()
            self.assertEqual(row.predicted_tg, 222)                 # last vote wins
            self.assertEqual(row.battle_id, 78001)
        finally:
            s.close()
        self.assertTrue(S.record_prediction(poll, 900, []))        # retraction clears
        s = get_session()
        try:
            self.assertIsNone(s.query(HitFestPrediction)
                              .filter_by(poll_id=poll, voter_tg=900).first())
        finally:
            s.close()
        # A poll that isn't a known/open HitFest prediction poll is ignored.
        self.assertFalse(S.record_prediction("not-a-hitfest-poll", 901, [0]))

    def test_resolve_marks_correct_unpopular_and_is_idempotent(self):
        from services import hitfest_service as S
        from services import hitfest_engine as E
        chat = -3004
        win = E.participant(7001, 55, "Win"); win["runs"] = 50     # tg=7001
        lose = E.participant(7002, 56, "Lose"); lose["runs"] = 10   # tg=7002
        battle = dict(id=78100, chat=chat, status="completed",
                      state=dict(players=[win, lose], v=4, mode="classic",
                                 format="super_over", ranked=True,
                                 # the crowd favourite was the LOSER → winner unpopular
                                 prediction_poll=dict(result=dict(winner_tgs=[7002]))))
        _insert_prediction(poll_id="pz", voter_tg=800, predicted_tg=7001,
                           battle_id=78100, chat_id=chat, created_at=10)   # correct
        _insert_prediction(poll_id="pz", voter_tg=801, predicted_tg=7002,
                           battle_id=78100, chat_id=chat, created_at=11)   # wrong
        n = S.resolve_predictions(battle)
        self.assertEqual(n, 2)
        self.assertEqual(S.resolve_predictions(battle), 0)          # idempotent
        good = S.prediction_stats_for(800, chat)
        self.assertEqual(good["total"], 1)
        self.assertEqual(good["correct"], 1)
        self.assertEqual(good["unpopular_correct"], 1)              # beat the crowd
        bad = S.prediction_stats_for(801, chat)
        self.assertEqual(bad["correct"], 0)


if __name__ == "__main__":
    unittest.main()


def test_spectator_unlock_after_twentieth_prediction():
    from services import hitfest_service as S
    from services import hitfest_engine as E
    voter = 77332211
    mid = _mk_user(voter)
    chat = -443322
    assert S.career(mid, chat) is None
    for i in range(20):
        _insert_prediction(poll_id=f"votes-{i}", voter_tg=voter, predicted_tg=71,
                           battle_id=82201 + i, chat_id=chat, created_at=i,
                           resolved=int(i < 19), correct=int(i < 19))
    player = E.participant(71, 88888, "Player")
    battle = _battle(82220, [player], chat=chat)
    assert S.resolve_predictions(battle) == 1
    S.unlock_achievements(battle)
    assert S.unlocked_achievements(mid) == {"master_predictor"}
