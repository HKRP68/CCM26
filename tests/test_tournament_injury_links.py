"""Injuries follow every result, and removing a result takes them back."""
from collections import Counter
from datetime import datetime, timedelta
from itertools import combinations
import json
import unittest
from unittest.mock import patch

import test_tournament_injuries as base

setUpModule, tearDownModule = base.setUpModule, base.tearDownModule


class LinkCase(base.InjuryCase):
    CHANCE = 0

    def fixtures(self):
        from models import TournamentMatch
        return (self.session.query(TournamentMatch).filter_by(tournament_id=self.tour.id)
                .order_by(TournamentMatch.match_no).all())

    def settle(self, fx, **kw):
        kw = {"inn1_runs": 150, "inn1_wickets": 5, "inn1_overs": "20",
              "inn2_runs": 140, "inn2_wickets": 6, "inn2_overs": "20", **kw}
        out = self.ts.record_manual_result(self.session, fx.id, **kw)
        self.session.commit()
        return out

    def rule_out(self, matches=2, who=0):
        row = self.inj.add_manual(self.session, self.tour.id, self.tteams[0].id,
                                  self.squad(0)[who].id, matches=matches)
        self.session.commit()
        return row

    def left(self, row):
        self.session.refresh(row)
        return row.matches_remaining


class EveryResultCounts(LinkCase):
    def test_typed_in_and_simulated_results_serve_a_match_each(self):
        row = self.rule_out(2)
        first, second = self.fixtures()[:2]
        self.settle(first)
        self.assertEqual(self.left(row), 1)
        tm = self.settle(second, simulated=True)
        self.assertEqual(self.left(row), 0)
        self.assertEqual([r.id for r in tm._injury_report["recovered"]], [row.id])

    def test_nothing_changes_with_injuries_off(self):
        row = self.rule_out(2)
        self.tour.injuries_enabled = False
        self.settle(self.fixtures()[0])
        self.assertEqual(self.left(row), 2)


class RemovingAResult(LinkCase):
    def test_the_match_served_is_owed_again(self):
        row = self.rule_out(1)
        fx = self.fixtures()[0]
        self.settle(fx)
        self.assertEqual(self.left(row), 0)
        self.ts.delete_tournament_match(self.session, fx.id)
        self.session.commit()
        self.assertEqual(self.left(row), 1)
        self.assertIsNone(row.recovered_at)
        self.settle(fx)
        self.assertEqual(self.left(row), 0)

    def test_injuries_picked_up_in_it_disappear(self):
        fx = self.fixtures()[0]
        self.settle(fx)
        row = self.rule_out(2)
        row.tournament_match_id = fx.id
        self.session.commit()
        self.ts.delete_tournament_match(self.session, fx.id)
        self.session.commit()
        self.assertEqual(self.inj.active_injuries(self.session, self.tour.id), [])

    def test_a_player_the_admin_declared_fit_stays_fit(self):
        row = self.rule_out(2)
        fx = self.fixtures()[0]
        self.settle(fx)
        self.inj.heal(self.session, row.id)
        self.ts.delete_tournament_match(self.session, fx.id)
        self.session.commit()
        self.assertEqual(self.left(row), 0)

    def test_nobody_ends_up_injured_twice(self):
        row = self.rule_out(1)
        fx = self.fixtures()[0]
        self.settle(fx)
        again = self.rule_out(2)
        self.ts.delete_tournament_match(self.session, fx.id)
        self.session.commit()
        self.assertEqual((self.left(row), self.left(again)), (0, 2))

    def test_two_results_can_be_removed_in_any_order(self):
        for older_first in (True, False):
            row, (first, second) = self.rule_out(1), self.fixtures()[:2]
            self.settle(first)
            self.settle(second)
            newer = self.rule_out(2)
            newer.tournament_match_id = second.id
            self.session.commit()
            for fx in (first, second) if older_first else (second, first):
                self.ts.delete_tournament_match(self.session, fx.id)
                self.session.commit()
            self.assertEqual(self.left(row), 1, older_first)
            self.session.delete(row)
            self.session.commit()

    def test_a_match_owed_behind_a_newer_injury_is_served_by_the_replay(self):
        row, (first, second) = self.rule_out(1), self.fixtures()[:2]
        self.settle(first)
        self.settle(second)
        newer = self.rule_out(2)
        newer.tournament_match_id = second.id
        self.session.commit()
        self.ts.delete_tournament_match(self.session, first.id)
        self.settle(first)
        self.ts.delete_tournament_match(self.session, second.id)
        self.session.commit()
        self.assertEqual(self.left(row), 0)

    def test_deleting_the_fixture_does_the_same(self):
        row = self.rule_out(2)
        fx = self.fixtures()[0]
        self.settle(fx)
        self.lss.delete_fixture(self.session, fx.id, force=True)
        self.session.commit()
        self.assertEqual(self.left(row), 2)

    def test_replacing_a_simulation_serves_one_match_not_two(self):
        row = self.rule_out(2)
        fx = self.fixtures()[0]
        self.settle(fx, simulated=True)
        self.ts._retract_simulated(self.session, fx)
        self.inj.serve_fixture(self.session, self.tour, fx)
        self.assertEqual(row.matches_remaining, 1)


class LeavingAMatchHurt(LinkCase):
    def play(self, incidents):
        fx = self.fixtures()[0]
        lines = [{"user_id": self.users[0].id, "roster_id": p.id, "bat_balls": 10, "name": p.name}
                 for p in self.squad(0)[:11]]
        self.tour.injury_chance = 100
        with patch.object(self.inj, "roll_for_team", wraps=self.inj.roll_for_team) as roll:
            out = self.inj.process_match(self.session, self.tour, fx, lines,
                                         user_by_team={self.tteams[0].id: self.users[0].id},
                                         incidents=incidents)
        return out["new"], roll

    def test_he_is_on_the_list_and_is_the_only_casualty(self):
        victim = self.squad(0)[3]
        new, roll = self.play([{"user_id": self.users[0].id, "out_roster_id": victim.id,
                                "out_player": victim.name, "side": "bat"}])
        roll.assert_not_called()
        self.assertEqual([(r.roster_id, r.injury_type) for r in new], [(victim.id, "Concussion")])
        self.assertIn(victim.id, self.inj.injured_roster_ids(
            self.session, self.tour.id, self.tteams[0].id))

    def test_another_teams_player_is_never_listed(self):
        new, _ = self.play([{"user_id": self.users[0].id, "out_roster_id": self.squad(1)[0].id,
                             "side": "bowl"}])
        self.assertEqual(new, [])


class WorkloadMode(LinkCase):
    def setUp(self):
        super().setUp()
        self.tour.workload_injuries_enabled = True
        self.row = self.rule_out(1)
        self.row.match_id, self.row.tournament_match_id = 1, self.fixtures()[0].id
        self.row.created_at = datetime.utcnow() - timedelta(hours=5)
        self.session.flush()

    def test_hours_alone_do_not_heal_by_default(self):
        self.assertIsNone(self.inj.recovery_deadline(self.tour, self.row))
        self.assertEqual(self.inj.recover_due(self.session, self.tour), [])

    def test_gentle_mode_still_heals_by_the_clock(self):
        self.tour.injury_gentle = True
        self.assertEqual(self.inj.recover_due(self.session, self.tour), [self.row])
        self.assertEqual(json.loads(self.row.served_json), ["early"])

    def test_a_full_spell_makes_the_next_match_riskier_hours_later(self):
        from services.tournament_workload import FRESH_SHARE, adjusted_chance, profile
        now = datetime.utcnow()
        spell = {"roster_id": 1, "bowl_balls": 24}
        tired = profile([(now - timedelta(hours=6), spell)], now)
        fresh = adjusted_chance(12, [spell], {}, FRESH_SHARE)
        self.assertEqual(fresh, 9)
        self.assertGreater(adjusted_chance(12, [spell], {1: tired}, FRESH_SHARE), fresh)


class FairHomes(LinkCase):
    def test_every_team_hosts_as_often_as_the_others(self):
        for n in range(2, 21):
            rounds = self.lss.round_robin_rounds(list(range(1, n + 1)))
            pairs = [p for r in rounds for p in r]
            hosts = Counter(a for a, _ in pairs)
            counts = [hosts[t] for t in range(1, n + 1)]
            self.assertLessEqual(max(counts) - min(counts), 1 - n % 2, n)
            self.assertEqual({frozenset(p) for p in pairs},
                             {frozenset(p) for p in combinations(range(1, n + 1), 2)})

    def test_an_old_schedule_can_be_evened_out_without_touching_results(self):
        fxs = self.fixtures()
        for fx in fxs:
            fx.home_team_id = self.tteams[0].id
        self.session.commit()
        self.settle(fxs[0])
        self.assertEqual(self.lss.balance_homes(self.session, self.tour.id), 1)
        self.assertEqual([fx.home_team_id for fx in fxs], [self.tteams[0].id, self.tteams[1].id])


if __name__ == "__main__":
    unittest.main()
