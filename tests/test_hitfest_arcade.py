"""HitFest 2.0 Arcade V4 calibration (Topic 11).

Measures the conditional boundary rate of the Arcade preset BOTH ways the spec
asks for — per sampled delivery and per legal ball — and checks the engine
produces a valid, normalised distribution with no forced outcomes. The 70%
combined-boundary figure is a *conditional design target* (a suitable attacking
shot, favourable conditions, ≈equal effective ratings), not a guaranteed rate,
so the hard assertion is a robust "explosive arcade" floor and the exact
measured rates are printed for the record.

Pure: drives ``services.hitfest_ball.resolve`` directly with real-shaped card
dicts; no database rows are required (engine config lookups fail open to
defaults).
"""
import random
import unittest

from services import hitfest_ball as B
from services import hitfest_arcade as A


def _card(pid, name, rating, style="Medium Pacer"):
    return dict(pid=pid, base_id=pid, name=name, version="Base", gender="M",
                rating=rating, bat_rating=rating, bowl_rating=rating,
                bowl_style=style, bat_hand="Right", bowl_hand="Right",
                category="Batsman", country="IN",
                attrs=dict(power=85, technique=85, timing=85, composure=85,
                           pace=0, accuracy=0, swing=0, variation=0))


def _sample(shot, bat_ovr, bowl_ovr, style, variation, length, n=1500, free_hit=False):
    bat, bowl = _card(1, "Bat", bat_ovr), _card(2, "Bowl", bowl_ovr, style)
    delv = legal = bdry = bdry_legal = wkts = 0
    dismissals = []
    buckets = {}
    for _ in range(n):
        oc = B.resolve(bat, bowl, "Flat", shot=shot, variation=variation,
                       length=length, legal=0, runs=0, wickets=0, balls_faced=0,
                       batter_runs=0, free_hit=free_hit, delivery_repeat=1,
                       history=[], striker_key=0)
        delv += 1
        t = oc.get("type")
        r = int(oc.get("runs") or 0)
        is_legal = not (t == "extra" and (oc.get("extra_type") or "").lower()
                        in ("wide", "no ball"))
        if is_legal:
            legal += 1
        if r in (4, 6):
            bdry += 1
            if is_legal:
                bdry_legal += 1
        if t == "wicket" or oc.get("batter_out"):
            wkts += 1
            dismissals.append(oc.get("wicket_type") or oc.get("how") or "")
        key = "W" if (t == "wicket" or oc.get("batter_out")) else (
            "extra" if t == "extra" else str(r))
        buckets[key] = buckets.get(key, 0) + 1
    return dict(per_delivery=100.0 * bdry / delv,
                per_legal=100.0 * bdry_legal / max(1, legal),
                wkt_pct=100.0 * wkts / delv, dismissals=dismissals,
                legal=legal, delv=delv, buckets=buckets)


class ArcadeCalibration(unittest.TestCase):
    def setUp(self):
        random.seed(20260420)

    def test_conditional_boundary_rate_is_explosive_both_denominators(self):
        # A suitable attacking shot in favourable conditions, ≈equal ratings.
        m = _sample("Loft", 96, 96, "Medium Pacer", "Seam Up", "Full Length")
        print(f"\n[arcade] suitable attacking shot — "
              f"per_delivery={m['per_delivery']:.1f}%  "
              f"per_legal_ball={m['per_legal']:.1f}%  (target ~70%)  "
              f"wicket={m['wkt_pct']:.1f}%")
        # Conditional target is ~70%; assert a robust explosive-arcade floor so
        # the test is not flaky, and that the two denominators are close (few
        # extras among legal-heavy samples).
        self.assertGreaterEqual(m["per_legal"], 55.0)
        self.assertGreaterEqual(m["per_delivery"], 50.0)
        self.assertLess(abs(m["per_legal"] - m["per_delivery"]), 8.0)

    def test_wrong_or_defensive_shot_carries_risk(self):
        good = _sample("Sweep", 96, 96, "Leg Spinner", "Leg Break", None)
        bad = _sample("Defend", 96, 96, "Leg Spinner", "Leg Break", None)
        # A defensive shot scores far fewer boundaries than the suitable attack —
        # wrong shots carry meaningful risk (no boundary entitlement).
        self.assertLess(bad["per_legal"], good["per_legal"] - 15.0)

    def test_rating_influence_is_minimal_92_vs_99(self):
        # Same suitable shot; only the ratings differ (92 bat vs 99 bowl, and the
        # reverse). The boundary rate barely moves — a 92 can beat a 99.
        under = _sample("Sweep", 92, 99, "Leg Spinner", "Leg Break", None)
        over = _sample("Sweep", 99, 92, "Leg Spinner", "Leg Break", None)
        print(f"\n[arcade] 92-bat vs 99-bowl per_legal={under['per_legal']:.1f}%  "
              f"99-bat vs 92-bowl per_legal={over['per_legal']:.1f}%")
        self.assertLess(abs(under["per_legal"] - over["per_legal"]), 12.0)
        self.assertGreaterEqual(under["per_legal"], 50.0)   # 92 still explosive

    def test_distribution_is_valid_with_no_forced_outcome(self):
        # Empirical outcome distribution for an attacking shot: every bucket is a
        # valid share, they sum to 1, and no single outcome dominates — there is
        # no forced six / scripted result. The arcade run target itself is also a
        # valid non-negative distribution.
        m = _sample("Loft", 96, 96, "Medium Pacer", "Seam Up", "Full Length")
        total = sum(m["buckets"].values())
        probs = {k: v / total for k, v in m["buckets"].items()}
        self.assertAlmostEqual(sum(probs.values()), 1.0, delta=1e-9)
        self.assertTrue(all(0.0 <= p <= 1.0 for p in probs.values()))
        self.assertLess(probs.get("6", 0.0), 0.95)       # no guaranteed six
        self.assertGreater(probs.get("6", 0.0), 0.0)     # sixes do happen
        # Multiple distinct outcomes occur (dot/1/4/6/W at least a few of each).
        self.assertGreaterEqual(len([k for k, v in m["buckets"].items() if v > 0]), 4)
        self.assertTrue(all(w >= 0 for w in A.RUN_TARGET.values()))

    def test_free_hit_allows_only_run_out(self):
        m = _sample("Slog", 96, 96, "Medium Pacer", "Seam Up", "Full Length",
                    free_hit=True)
        for how in m["dismissals"]:
            self.assertIn(str(how).replace(" ", "").replace("-", "").lower(),
                          ("runout", ""))           # never bowled/caught/LBW on a free hit

    def test_calibration_harness_runs(self):
        # Topic 45: the standalone calibration harness (tools/hitfest_calibration)
        # must keep running — a tiny smoke over its measurement functions so it
        # can't silently bitrot. The full large-sim report is produced by running
        # `python -m tools.hitfest_calibration` (see docs/HITFEST_CALIBRATION.md),
        # not here (too slow for the suite).
        from tools import hitfest_calibration as CAL
        d = CAL.sample_deliveries("Loft", 96, 96, "Medium Pacer", "Seam Up",
                                  "Full Length", "Flat", n=50)
        self.assertEqual(d["n"], 50)
        self.assertGreater(d["avg_runs"], 0.0)
        self.assertAlmostEqual(sum(d["buckets"].values()), 50)
        r, bl, w, perfect, collapse = CAL.sim_over(
            "Loft", 96, 96, "Medium Pacer", "Seam Up", "Full Length", "Flat")
        self.assertLessEqual(bl, 6)
        self.assertLessEqual(w, 2)
        self.assertEqual(perfect, bl == 6 and w == 0)


if __name__ == "__main__":
    unittest.main()
