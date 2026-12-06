"""Phase 6: Captain Decision Review — the deterministic rule-based scorer, its
persistence, attribution to the human controller who actually made the calls
(handover included), the unavailable path for abstract results, determinism, and
reversal. Plan test category 15."""

import json
import os
import sys
import unittest
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _tour_fixture  # noqa: E402

from services import captain_review as cr  # noqa: E402
from services import tournament_dynamics_config as tdc  # noqa: E402

CFG = tdc.DEFAULTS["decision_review"]


def _bowler(phase, *, rating=80, category="Bowler", actor=1, over=1, innings=1):
    return {"kind": "bowler", "actor_tg": actor, "innings": innings, "over": over,
            "phase": phase, "wickets": 2, "team_name": "Alpha",
            "bowler_rating": rating, "bowler_category": category, "bowler_name": "B"}


def _bat(approach, *, rrr=None, wickets=2, innings=2, actor=1, over=10):
    d = {"kind": "bat_approach", "actor_tg": actor, "innings": innings, "over": over,
         "phase": "death", "wickets": wickets, "team_name": "Alpha",
         "approach": approach}
    if rrr is not None:
        d["rrr"] = rrr
        d["balls_remaining"] = 24
    return d


class _FakeTM:
    def __init__(self):
        self.result_type = "win"
        self.stage = "league"
        self.match_id = 9999


class ScorerTests(unittest.TestCase):
    def test_frontline_death_bowling_scores_high(self):
        log = [_bowler("death", rating=85) for _ in range(3)]
        r = cr.build_review(log, _FakeTM(), CFG)
        self.assertTrue(r["evidence_available"])
        self.assertGreaterEqual(r["score"], CFG["band_good"])
        self.assertTrue(any(b["title"] == "Death-overs bowling" for b in r["best"]))

    def test_parttimers_at_death_flagged_to_improve(self):
        log = [_bowler("death", rating=40, category="Batsman") for _ in range(3)]
        r = cr.build_review(log, _FakeTM(), CFG)
        self.assertLess(r["score"], CFG["band_fair"])
        self.assertTrue(any(i["title"] == "Death-overs bowling" for i in r["improve"]))

    def test_chase_intent_rewards_aggression_when_rate_high(self):
        log = [_bat("aggressive", rrr=12, wickets=2) for _ in range(3)]
        r = cr.build_review(log, _FakeTM(), CFG)
        self.assertTrue(any(b["title"] == "Chase intent" for b in r["best"]))

    def test_chase_intent_penalizes_passivity_when_rate_high(self):
        log = [_bat("defensive", rrr=13, wickets=1) for _ in range(3)]
        r = cr.build_review(log, _FakeTM(), CFG)
        self.assertTrue(any(i["title"] == "Chase intent" for i in r["improve"]))

    def test_wicket_preservation_penalizes_reckless_aggression(self):
        log = [_bat("ultra", wickets=7, innings=1) for _ in range(2)]
        r = cr.build_review(log, _FakeTM(), CFG)
        self.assertTrue(any(i["title"] == "Wicket preservation" for i in r["improve"]))

    def test_deterministic(self):
        log = [_bowler("death", rating=85), _bowler("powerplay", rating=82),
               _bat("aggressive", rrr=11, wickets=2)]
        a = cr.build_review(list(log), _FakeTM(), CFG)
        b = cr.build_review(list(log), _FakeTM(), CFG)
        self.assertEqual(json.dumps(a, sort_keys=True), json.dumps(b, sort_keys=True))

    def test_unavailable_has_no_score(self):
        r = cr.build_review_unavailable("ai_controlled")
        self.assertIsNone(r["score"])
        self.assertFalse(r["evidence_available"])
        self.assertEqual(r["unavailable_reason"], "ai_controlled")

    def test_only_neutral_decisions_is_par_with_evidence(self):
        # Human picks that touch no scored rule → par 50, evidence available.
        log = [_bowler("middle", rating=80)]
        r = cr.build_review(log, _FakeTM(), CFG)
        self.assertEqual(r["score"], 50)
        self.assertTrue(r["evidence_available"])


# ── Persistence / attribution (DB-backed) ───────────────────────────────────

def setUpModule():
    _tour_fixture.setup_module_db()


def tearDownModule():
    _tour_fixture.teardown_module_db()


class _DBCase(_tour_fixture.FourTeamCase):
    def setUp(self):
        super().setUp()
        from models import TournamentDynamicsConfig
        row = self.session.query(TournamentDynamicsConfig).first()
        if row is None:
            self.session.add(TournamentDynamicsConfig(enabled=True))
        else:
            row.enabled = True
        self.tour.dynamics_enabled = True
        self.session.commit()
        tdc.invalidate_cache()
        from services import tournament_dynamics as td
        self.td = td

    def tearDown(self):
        tdc.invalidate_cache()
        super().tearDown()

    def _complete(self, fx, winner="1", match_id=8800):
        from models import TournamentTeam
        t1 = self.session.get(TournamentTeam, fx.team1_id)
        t2 = self.session.get(TournamentTeam, fx.team2_id)
        fx.status = "completed"; fx.stage = "league"; fx.match_id = match_id
        fx.host_user_id = t1.owner_tg_id; fx.target_user_id = t2.owner_tg_id
        fx.winner_team_id = fx.team1_id if winner == "1" else fx.team2_id
        fx.result_type = "win"
        fx.inn1_runs, fx.inn1_wickets, fx.inn1_balls = 170, 6, 120
        fx.inn2_runs, fx.inn2_wickets, fx.inn2_balls = 150, 9, 120
        fx.scorecard_json = json.dumps([])
        fx.completed_at = datetime.utcnow()
        self.session.flush()
        return fx, t1, t2


class PersistenceTests(_DBCase):
    def _state(self, t1, log):
        return {"tournament_id": self.tour.id, "ball_format": "T20",
                "user_names": {str(t1.owner_tg_id): t1.owner_name},
                "decision_log": log}

    def test_persist_attributes_to_dominant_controller(self):
        from models import CaptainDecisionReview, User
        fx = self.fixtures(1)[0]
        fx, t1, t2 = self._complete(fx)
        owner = self.session.query(User).filter_by(telegram_id=t1.owner_tg_id).first()
        other_tg = t2.owner_tg_id
        # t1's side: owner made 3 calls, a stand-in (handover) made 1 → owner is
        # the dominant controller.
        log = [{"kind": "bowler", "actor_tg": t1.owner_tg_id, "innings": 1,
                "over": o, "phase": "death", "wickets": 3, "team_name": t1.name,
                "bowler_rating": 85, "bowler_category": "Bowler"} for o in (17, 18, 19)]
        log.append({"kind": "bowler", "actor_tg": other_tg, "innings": 1, "over": 20,
                    "phase": "death", "wickets": 4, "team_name": t1.name,
                    "bowler_rating": 40, "bowler_category": "Batsman"})
        cr.persist_reviews(self.session, self._state(t1, log), fx)
        self.session.commit()
        row = (self.session.query(CaptainDecisionReview)
               .filter_by(source_match_id=8800, tournament_team_id=t1.id).one())
        self.assertEqual(row.manager_user_id, owner.id)
        self.assertTrue(row.evidence_available)
        self.assertIsNotNone(row.score)
        # The other side fielded no human decisions → AI-controlled review.
        row2 = (self.session.query(CaptainDecisionReview)
                .filter_by(source_match_id=8800, tournament_team_id=t2.id).one())
        self.assertFalse(row2.evidence_available)
        self.assertEqual(row2.unavailable_reason, "ai_controlled")

    def test_reverse_clears_review(self):
        from models import CaptainDecisionReview, TournamentMatch
        fx = self.fixtures(1)[0]
        fx, t1, t2 = self._complete(fx, match_id=8801)
        log = [{"kind": "bat_approach", "actor_tg": t1.owner_tg_id, "innings": 2,
                "over": 18, "phase": "death", "wickets": 2, "team_name": t1.name,
                "approach": "aggressive", "rrr": 12}]
        cr.persist_reviews(self.session, self._state(t1, log), fx)
        self.session.commit()
        self.assertEqual((self.session.query(CaptainDecisionReview)
                          .filter_by(source_match_id=8801).count()), 2)
        tm = self.session.get(TournamentMatch, fx.id)
        self.td.reverse_match_dynamics(self.session, tm)
        self.session.commit()
        self.assertEqual((self.session.query(CaptainDecisionReview)
                          .filter_by(source_match_id=8801).count()), 0)

    def test_idempotent_upsert(self):
        from models import CaptainDecisionReview
        fx = self.fixtures(1)[0]
        fx, t1, t2 = self._complete(fx, match_id=8802)
        log = [{"kind": "bowler", "actor_tg": t1.owner_tg_id, "innings": 1,
                "over": 18, "phase": "death", "wickets": 3, "team_name": t1.name,
                "bowler_rating": 85, "bowler_category": "Bowler"}]
        st = self._state(t1, log)
        cr.persist_reviews(self.session, st, fx)
        cr.persist_reviews(self.session, st, fx)
        self.session.commit()
        self.assertEqual((self.session.query(CaptainDecisionReview)
                          .filter_by(source_match_id=8802).count()), 2)  # one per side

    def test_review_write_failure_does_not_poison_the_transaction(self):
        # A DB error while writing the optional review must roll back ONLY the
        # review (via the per-side savepoint), leaving the surrounding post-match
        # transaction usable so the match result still commits. Simulate a real
        # failed flush (UNIQUE violation) inside the review write.
        from models import CaptainDecisionReview, TournamentTeam
        fx = self.fixtures(1)[0]
        fx, t1, t2 = self._complete(fx, match_id=8803)
        log = [{"kind": "bowler", "actor_tg": t1.owner_tg_id, "innings": 1,
                "over": 18, "phase": "death", "wickets": 3, "team_name": t1.name,
                "bowler_rating": 85, "bowler_category": "Bowler"}]

        def _boom(session, tm, tt, review):
            key = cr._source_key(tm)
            # Two rows with the same UNIQUE (source_match_id, tournament_team_id)
            # → IntegrityError on flush, the kind that poisons a transaction.
            for _ in range(2):
                session.add(CaptainDecisionReview(
                    tournament_id=tm.tournament_id, tournament_team_id=tt.id,
                    source_match_id=key))
            session.flush()

        orig = cr._upsert
        cr._upsert = _boom
        try:
            # Must not raise out — the savepoint + guard swallow the failure.
            cr.persist_reviews(self.session, self._state(t1, log), fx)
        finally:
            cr._upsert = orig

        # The transaction is NOT poisoned: a legitimate write still commits.
        t1.morale = 42
        self.session.commit()
        self.assertEqual(self.session.get(TournamentTeam, t1.id).morale, 42)
        # Nothing was left behind by the failed review write.
        self.assertEqual((self.session.query(CaptainDecisionReview)
                          .filter_by(source_match_id=8803).count()), 0)

    def test_manager_resolve_failure_does_not_poison_the_transaction(self):
        # The manager lookup runs inside the per-side savepoint, so a DB error
        # there (which on PostgreSQL would otherwise abort the outer
        # transaction) must not block the match result from committing.
        from models import TournamentTeam
        fx = self.fixtures(1)[0]
        fx, t1, t2 = self._complete(fx, match_id=8804)
        log = [{"kind": "bowler", "actor_tg": t1.owner_tg_id, "innings": 1,
                "over": 18, "phase": "death", "wickets": 3, "team_name": t1.name,
                "bowler_rating": 85, "bowler_category": "Bowler"}]

        def _boom(session, state, decisions):
            # Trigger a REAL failed flush (UNIQUE violation), the kind that aborts
            # the transaction on PostgreSQL — not a plain exception, which would
            # not. If _resolve_manager ran OUTSIDE the per-side savepoint, this
            # would poison the outer transaction and the commit below would fail;
            # run inside the savepoint it rolls back only this side.
            from models import CaptainDecisionReview
            for _ in range(2):
                session.add(CaptainDecisionReview(
                    tournament_id=fx.tournament_id, tournament_team_id=t1.id,
                    source_match_id=988044))
            session.flush()

        orig = cr._resolve_manager
        cr._resolve_manager = _boom
        try:
            cr.persist_reviews(self.session, self._state(t1, log), fx)
        finally:
            cr._resolve_manager = orig

        t1.morale = 37
        self.session.commit()
        self.assertEqual(self.session.get(TournamentTeam, t1.id).morale, 37)

    def test_pre_write_db_failure_is_contained_by_outer_savepoint(self):
        # A DB failure BEFORE the per-side writes (the enablement check / team
        # lookups) must be contained by the outer savepoint, leaving the
        # match-result transaction committable.
        from models import TournamentTeam, CaptainDecisionReview
        fx = self.fixtures(1)[0]
        fx, t1, t2 = self._complete(fx, match_id=8805)

        def _poison(session, tid):
            # Real failed flush (UNIQUE violation) in the pre-loop region.
            for _ in range(2):
                session.add(CaptainDecisionReview(
                    tournament_id=fx.tournament_id, tournament_team_id=t1.id,
                    source_match_id=977002))
            session.flush()
            return True

        orig = cr._review_enabled
        cr._review_enabled = _poison
        try:
            cr.persist_reviews(self.session, self._state(t1, []), fx)
        finally:
            cr._review_enabled = orig

        t1.morale = 41
        self.session.commit()
        self.assertEqual(self.session.get(TournamentTeam, t1.id).morale, 41)
        self.assertEqual((self.session.query(CaptainDecisionReview)
                          .filter_by(source_match_id=977002).count()), 0)

    def test_resolve_manager_propagates_db_errors(self):
        # The internal swallow was removed: a DB error in the User lookup must
        # propagate so the caller's savepoint can roll back, rather than be
        # hidden (which on PostgreSQL leaves a poisoned transaction).
        class _BoomSession:
            def query(self, *a, **k):
                raise RuntimeError("db down")
        with self.assertRaises(RuntimeError):
            cr._resolve_manager(_BoomSession(), {"user_names": {}},
                                [{"actor_tg": 123}])


if __name__ == "__main__":
    unittest.main()
