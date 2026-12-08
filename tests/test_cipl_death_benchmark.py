"""Regression checks for the offline CIPL calibration (no production edits)."""
import hashlib
from pathlib import Path
import random
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from engine import death_rotation
from engine import ball_outcome
from engine.format_config import FORMAT_REGISTRY
from tools.cipl_death_benchmark import candidate_outcome, delivery_counts, seeded

ROOT = Path(__file__).resolve().parents[1]


class SampleCaptured(Exception):
    pass


class CaptureSampler:
    def choices(self, population, weights=None, **kwargs):
        self.probabilities = dict(zip(population, weights))
        raise SampleCaptured


class RotationSamplingTests(unittest.TestCase):
    def sample(self, share, over, fmt, balls, free_hit=False):
        rng = CaptureSampler()
        bat = dict(name="Bat", batting_rating=75, bowling_rating=20,
                   fielding_rating=70, batting_hand="Right", bowling_hand="Right",
                   bowling_type="Fast")
        bowl = dict(bat, name="Bowl", batting_rating=30, bowling_rating=80)
        with seeded(5123), self.assertRaises(SampleCaptured):
            candidate_outcome(ball_outcome.calculate_outcome, share)(
                batter=bat, bowler=bowl, pitch="Even", streak={"boundaries": 0},
                over_number=over, batter_runs=20, balls_faced=18,
                format_config=FORMAT_REGISTRY[fmt], match_context={"innings_balls": balls},
                free_hit=free_hit, rng=rng)
        self.assertAlmostEqual(sum(rng.probabilities.values()), 1)
        return rng.probabilities

    def test_final_sampling_fixed_state(self):
        for over in range(15, 20):
            for free_hit in (False, True):
                stock = self.sample(.40, over, "T20", 120, free_hit)
                for trial in (.25, .30, .35):
                    actual = self.sample(trial, over, "T20", 120, free_hit)
                    for key in ("Four","Six","Three","Wicket","Extras"):
                        self.assertAlmostEqual(stock[key], actual[key], places=12)
                    delta = actual["Dot"] - stock["Dot"]
                    self.assertAlmostEqual(actual["Single"] - stock["Single"], -.8*delta)
                    self.assertAlmostEqual(actual["Double"] - stock["Double"], -.2*delta)
                    self.assertAlmostEqual(actual["Dot"], stock["Dot"]*(1-trial)/.6)

    def test_early_and_shortened_sampling_unchanged(self):
        for over, balls in ((0,120), (14,120), (15,114), (16,108)):
            self.assertEqual(self.sample(.25,over,"T20",balls),
                             self.sample(.40,over,"T20",balls))

    def test_trial_scope_and_restoration(self):
        stock = death_rotation.DOT_SHARE
        def fake(**kwargs):
            return death_rotation.DOT_SHARE
        call = candidate_outcome(fake, .25)
        for fmt, balls, over, expected in (
                ("T20",120,15,.25), ("T20",120,19,.25),
                ("T20",120,14,stock), ("T20",120,20,stock),
                ("T20",114,15,stock), ("The100",100,15,stock),
                ("ListA",300,15,stock), ("ODI",300,15,stock),
                ("Test",120,15,stock), ("SuperOver",6,0,stock)):
            self.assertEqual(call(format_config=SimpleNamespace(name=fmt),
                                  match_context={"innings_balls":balls},
                                  over_number=over),expected)
            self.assertEqual(death_rotation.DOT_SHARE,stock)

    def test_telemetry_legal_ball_and_finish_denominators(self):
        def row(runs=0, legal=True, wicket=False, bat=0):
            return dict(innings=2, team_runs=runs, legal=legal,
                        wicket=wicket, bat_runs=bat)
        events = [row(1, bat=1)]*114 + [row(1, False), row(wicket=True)] + [row()]*5
        counts, legal, runs, wickets, finish = delivery_counts(events, 121)
        self.assertEqual((legal[2],runs[2],wickets[2]),(120,115,1))
        self.assertEqual(counts[2,20]["deliveries"],7)
        self.assertEqual(counts[2,20]["legal"],6)
        self.assertEqual(counts[2,20]["scoreless_legal"],6)
        self.assertEqual(counts[2,20]["ordinary_dot"],5)
        for key in ("reached_over20","reached_ball120","enter20_need_le18",
                    "one_left_win_or_tie_le6"):
            self.assertTrue(finish[key])


# These Git blob IDs pin the actual existing drama and controller source/config
# to the audited main snapshot. A future intentional drama change must be a
# separate reviewed task rather than silently riding on rotation calibration.
DRAMA_BLOBS = {
    "config/drama_presets.json":"92c63dc7b73b9c43d70eedd7a1559bf135168f95",
    "config/realism.json":"4377522b04e27c42c7e85a70a1fd44436cec9527",
    "engine/chase_model.py":"7041e7998241bc133a3be60b9378032b048c264d",
    "engine/drama/__init__.py":"80a216a72c95613e446adb08731bcfbd8c1abc32",
    "engine/drama/clutch.py":"6788e687a0b619d21cf990d9436f017271a85e0a",
    "engine/drama/config.py":"7afe94a7459de6e6d3d35c9fc155bb162fec8157",
    "engine/drama/context.py":"42a84405f6697714429fb2f262c19af632f42b14",
    "engine/drama/engine.py":"bc14abe59a9fbe34c0e62664581139a719baa83e",
    "engine/drama/events.py":"f186114b66aedbe7143e736aad4fedf4710baa48",
    "engine/drama/modifiers.py":"d281ca18f91c9ea50e43191732dd942d86ba772c",
    "engine/drama/momentum.py":"8eeaa1eacd4792a12ff28d654fe648c618f22bcf",
    "engine/drama/tension.py":"c643d4be2abdeda0e90652bdf800a87a71de72c7",
    "engine/game_state_engine.py":"32a8453877a308bae9f9d0074e1d3b3fd640b75f",
    "engine/momentum.py":"063845386ae94c89a4ba8858576a54f63f7b68e5",
    "engine/pressure_engine.py":"9b7ee77c67c25cafab2a26ac71f780b211263f9e",
    "engine/scenario_engine.py":"d5d550629276022984753e36fa0e6ce407365cdb",
    "services/drama_runtime.py":"e484d5153e81752f30081a9a15c63f1ce1cb40d5",
    "services/match_drama.py":"c36db836dc86a77e0e125d928737234f06859f78",
}


class DramaIdentityTests(unittest.TestCase):
    def test_audited_drama_sources_and_configuration_unchanged(self):
        for file, expected in DRAMA_BLOBS.items():
            body = (ROOT / file).read_bytes()
            blob = b"blob " + str(len(body)).encode() + b"\0" + body
            self.assertEqual(hashlib.sha1(blob).hexdigest(), expected, file)
