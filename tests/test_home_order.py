"""Home, away, home, away: nobody waits eight matches for the first home match."""

import os
import sys
import unittest
from collections import Counter, defaultdict
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import _tour_fixture as F  # noqa: E402

from services import home_order  # noqa: E402


def blocks(teams):
    """The double round robin an odd league got until now: up to n-1 home matches in a row."""
    seats, seat = list(teams) + [None], {t: i for i, t in enumerate(teams)}
    n, rounds = len(seats), []
    for _ in range(n - 1):
        pairs = [(seats[i], seats[n - 1 - i]) for i in range(n // 2)]
        rounds.append([(a, b) if (seat[b] - seat[a]) % (n - 1) % 2 else (b, a) for a, b in pairs if None not in (a, b)])
        seats = [seats[0], seats[-1]] + seats[1:-1]
    return rounds + [[(b, a) for a, b in pairs] for pairs in rounds]


def rows(rounds):
    out = defaultdict(list)
    for pairs in rounds:
        for home, away in pairs:
            out[home].append(True)
            out[away].append(False)
    return out


class OrderTests(unittest.TestCase):
    def check(self, rounds, most, first=3):
        for team, sides in rows(rounds).items():
            self.assertLessEqual(home_order.longest(sides), most, team)
            self.assertLessEqual(sides.index(True) + 1, first, team)
            self.assertLessEqual(abs(2 * sum(sides) - len(sides)), 1, team)

    def test_new_leagues_of_every_size(self):
        from services.league_schedule_service import round_robin_rounds
        for n in range(3, 21):
            single, double = round_robin_rounds(list(range(n))), round_robin_rounds(list(range(n)), double=True)
            self.check(single, 1 if n % 2 else 2)
            self.check(double, 3 if n == 4 else 2)
            self.assertEqual(Counter(p for pairs in double for p in pairs),
                             Counter((a, b) for a in range(n) for b in range(n) if a != b))
            self.assertEqual(double, round_robin_rounds(list(range(n)), double=True))

    def test_the_old_fifteen_team_schedule(self):
        old = blocks(range(15))
        self.assertEqual(max(home_order.longest(s) for s in rows(old).values()), 14)
        new = home_order.spread(old)
        self.check(new, 2)
        self.assertEqual([[set(p) for p in pairs] for pairs in new], [[set(p) for p in pairs] for pairs in old])
        self.assertEqual(len({p for pairs in new for p in pairs}), 210)

    def test_a_day_has_one_of_each_nearly_always(self):
        games = [((r, a, b), a, b, a, False, r // 2) for r, pairs in enumerate(blocks(range(15))) for a, b in pairs]
        home, days = home_order.arrange(games), defaultdict(list)
        for key, a, b, _, _, day in games:
            for t in (a, b):
                days[t, day].append(home[key] == t)
        alike = Counter(t for (t, _), sides in days.items() if len(sides) == 2 and sides[0] == sides[1])
        self.assertLessEqual(max(alike.values()), 1)

    def test_what_is_fixed_stays_and_the_rest_goes_around_it(self):
        games = [((r, a, b), a, b, a, r < 6, None) for r, pairs in enumerate(blocks(range(15))) for a, b in pairs]
        home = home_order.arrange(games)
        self.assertTrue(all(home[g[0]] == g[3] for g in games if g[4]))
        legs = defaultdict(set)
        for key, a, b, *_ in games:
            legs[frozenset((a, b))].add(home[key])
        self.assertTrue(all(len(hosts) == 2 for hosts in legs.values()))
        after = defaultdict(list)
        for key, a, b, *_ in games:
            if key[0] >= 6:
                after[a].append(home[key] == a)
                after[b].append(home[key] == b)
        self.assertLess(max(map(home_order.longest, after.values())), 9)

    def test_any_league_has_as_many_home_as_away_matches(self):
        import random
        dice = random.Random(4)
        for _ in range(60):
            n, rounds = dice.randint(3, 30), []
            for _ in range(dice.randint(2, 20)):
                ids = list(range(n))
                dice.shuffle(ids)
                rounds.append([(ids[i], ids[i + 1]) for i in range(0, n - 1, 2)])
            self.assertTrue(all(abs(2 * sum(sides) - len(sides)) < 2 for sides in rows(home_order.spread(rounds)).values()))

    def test_nothing_and_one_match(self):
        self.assertEqual(home_order.arrange([]), {})
        self.assertEqual(home_order.spread([[(1, 2)]]), [[(1, 2)]])


def setUpModule():
    F.setup_module_db()


def tearDownModule():
    F.teardown_module_db()


class LeagueTests(F.FourTeamCase):
    NAMES = tuple(f"Club {i:02}" for i in range(15))

    def setUp(self):
        super().setUp()
        from models import TournamentMatch, TournamentTeam
        from services import league_schedule_service as lss
        self.lss, self.M = lss, TournamentMatch
        self.ids = [t.id for t in self.session.query(TournamentTeam).filter_by(tournament_id=self.tour.id).order_by(TournamentTeam.id)]
        self.session.query(self.M).filter_by(tournament_id=self.tour.id).delete()
        self.now, no = datetime.utcnow(), 0
        for r, pairs in enumerate(blocks(self.ids), 1):
            for a, b in pairs:
                no += 1
                self.session.add(self.M(tournament_id=self.tour.id, team1_id=a, team2_id=b, home_team_id=a, status="scheduled",
                                        stage="league", round_no=r, match_no=no, match_day=(r + 1) // 2,
                                        opens_at=self.now + timedelta(days=(r + 1) // 2)))
        self.session.commit()

    def rows(self):
        return self.session.query(self.M).filter_by(tournament_id=self.tour.id).order_by(self.M.match_no).all()

    def test_one_press_puts_a_made_schedule_right(self):
        was = [(f.id, f.match_day, f.round_no, {f.team1_id, f.team2_id}) for f in self.rows()]
        plan = self.lss.home_plan(self.session, self.tour.id)
        self.assertEqual((plan["longest"], plan["after"], plan["by_day"], plan["chosen"]), (14, 2, True, 0))
        self.assertEqual(self.lss.balance_homes(self.session, self.tour.id), plan["turn"])
        self.session.commit()
        self.assertEqual([(f.id, f.match_day, f.round_no, {f.team1_id, f.team2_id}) for f in self.rows()], was)
        self.assertTrue(all(f.home_team_id == f.team1_id for f in self.rows()))
        plan = self.lss.home_plan(self.session, self.tour.id)
        self.assertEqual(plan["longest"], 2)
        for games in plan["teams"].values():
            self.assertEqual(sum(at for _, at in games), 14)
            self.assertLessEqual([at for _, at in games].index(True), 2)

    def test_played_open_and_told_matches_stay(self):
        from services import home_ground
        self.tour.pitch_mode = "ground"
        games = self.rows()
        games[0].status = "completed"
        for f in games:
            if f.match_day == 1:
                f.opens_at = self.now - timedelta(hours=1)
        told, chosen = games[20], games[21:]
        told.ground_slot, told.pitch_type, told.pitch_shown_at = 1, "Green", self.now
        for f in chosen:
            f.ground_slot, f.pitch_type = 2, "Dry"
        self.session.commit()
        keep = {f.id: f.home_team_id for f in games if f.match_day == 1 or f is told}
        was = {f.id: f.home_team_id for f in games}
        self.assertTrue(home_ground.told(told, self.now))
        plan = self.lss.home_plan(self.session, self.tour.id)
        self.assertGreater(plan["chosen"], 0)
        self.assertGreater(self.lss.balance_homes(self.session, self.tour.id), 50)
        self.session.commit()
        for f in self.rows():
            if f.id in keep:
                self.assertEqual(f.home_team_id, keep[f.id])
            elif f in chosen:
                self.assertEqual((f.ground_slot, f.pitch_type), (2, "Dry") if f.home_team_id == was[f.id] else (None, None))
        self.assertEqual((told.ground_slot, told.pitch_type), (1, "Green"))

    def test_the_ground_follows_the_home_team(self):
        from models import TournamentTeam
        for i, t in enumerate(self.session.query(TournamentTeam).filter_by(tournament_id=self.tour.id)):
            t.home_stadium = ("Eden Gardens", "Wankhede Stadium", "Melbourne Cricket Ground")[i % 3]
        self.session.flush()
        self.lss.assign_fixture_venues(self.session, self.tour.id)
        self.session.commit()
        self.lss.balance_homes(self.session, self.tour.id)
        self.session.commit()
        homes = {t.id: t.home_stadium for t in self.session.query(TournamentTeam).filter_by(tournament_id=self.tour.id)}
        self.assertTrue(all(f.venue == homes[f.home_team_id] for f in self.rows()))

    def test_a_published_studio_league_and_neutral_matches(self):
        from models import TournamentStage, TournamentStageTransition
        stage = TournamentStage(tournament_id=self.tour.id, position=1, name="League", state="active", config=dict(format="double"))
        self.session.add(stage)
        self.session.flush()
        games = self.rows()
        for f in games:
            f.tournament_stage_id = stage.id
        games[40].home_team_id = None
        self.session.commit()
        changed = self.lss.balance_homes(self.session, self.tour.id)
        self.session.commit()
        self.assertGreater(changed, 50)
        self.assertIsNone(games[40].home_team_id)
        self.assertEqual(self.lss.home_plan(self.session, self.tour.id)["longest"], 2)
        self.assertEqual(self.session.query(TournamentStageTransition).filter_by(stage_id=stage.id, action="home sides arranged").count(), 1)

    def test_a_new_schedule_needs_no_button(self):
        self.tour.league_format = "double_rr"
        self.session.commit()
        self.lss.generate_schedule(self.session, self.tour.id)
        self.session.commit()
        plan = self.lss.home_plan(self.session, self.tour.id)
        self.assertEqual((plan["longest"], plan["turn"]), (2, 0))


if __name__ == "__main__":
    unittest.main()
