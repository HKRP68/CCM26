import unittest
from tools.cipl_death_decision import METRICS, choose


def report(seed, deltas):
    n = 1000
    base = dict(finishes={k:dict(count=200,denominator=n) for k in METRICS},
                death={"scoreless_legal_pct_legal":30},
                by_innings={str(i):{"scoreless_legal_pct_legal":30} for i in (1,2)})
    trial = dict(finishes={k:dict(count=200+int(d*10),denominator=n)
                           for k,d in zip(METRICS,deltas)},
                 death={"scoreless_legal_pct_legal":29},
                 by_innings={str(i):{"scoreless_legal_pct_legal":29} for i in (1,2)},
                 paired_vs_40={k:dict(paired_n=n,delta_pp=d,approx_95ci_pp=[d-1,d+1])
                               for k,d in zip(METRICS,deltas)})
    return dict(matches_per_arm=n,seed_start=seed,seed_end=seed+n-1,
                arms={"0.4":base,"0.35":trial},env={},chase_model_control=True,
                chase_model_balls=30,singles_share=.8,pitches=["Even"],
                lineup_gaps=[0],tactics=["balanced"])


class DecisionTests(unittest.TestCase):
    def test_all_four_and_holdout_required(self):
        selection = report(1,[3,3,3,3])
        self.assertTrue(choose(selection)["retain_stock"])
        self.assertEqual(choose(selection,report(2001,[3,3,3,3]))["confirmed"],"0.35")

    def test_regression_in_one_metric_rejected(self):
        self.assertIsNone(choose(report(1,[3,3,3,-1]))["proposed"])
        self.assertTrue(choose(report(1,[3,3,3,3]),report(2001,[3,3,3,0]))["retain_stock"])

    def test_overlapping_seeds_rejected(self):
        with self.assertRaises(ValueError):
            choose(report(1,[3,3,3,3]),report(500,[3,3,3,3]))
