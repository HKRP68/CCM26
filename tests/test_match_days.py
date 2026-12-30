"""Match days: a calendar on top of the rounds, never a substitute for a player."""

import os
import sys
from datetime import datetime, timedelta
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _tour_fixture as F  # noqa: E402


def setUpModule():
    F.setup_module_db()


def tearDownModule():
    F.teardown_module_db()


class Base(F.FourTeamCase):
    """Eight teams: seven rounds, four days of two rounds (the last has one)."""
    NAMES = ("Alpha", "Bravo", "Charlie", "Delta", "Echo", "Foxtrot", "Golf", "Hotel")

    def setUp(self):
        super().setUp()
        from services import match_days
        self.md = match_days
        self.now = datetime.utcnow().replace(microsecond=0)
        self.start = self.now + timedelta(hours=2)

    def turn_on(self, **kw):
        self.md.configure(self.session, self.tour, kw.pop("start", self.start), now=kw.pop("now", self.now), **kw)
        self.session.commit()
        return self.md.days(self.session, self.tour)

    def go_to(self, day_no, hours=1):
        """Slide the whole calendar so that this day opened ``hours`` ago."""
        rows = self.md.days(self.session, self.tour)
        by = self.now - timedelta(hours=hours) - next(d for d in rows if d.day_no == day_no).opens_at
        for d in rows:
            d.opens_at += by
            d.closes_at += by
        self.md._restamp(self.session, self.tour, rows, self.now)
        self.session.commit()

    def day(self, no):
        from models import TournamentMatch
        return self.md.fixtures(self.session, self.tour, TournamentMatch.match_day == no)

    def play(self, no):
        for fx in self.day(no):
            if fx.status != "completed":
                self.ts.simulate_fixture(self.session, fx.id, "1")
        self.session.commit()

    def tick(self, hours=0):
        from services import tournament_watch as tw
        with mock.patch.object(tw, "_admin_ids", return_value=[111]):
            posts = tw.tick(self.session, self.tour, now=self.now + timedelta(hours=hours))
        self.session.commit()
        return [p for p in posts if p.kind.startswith("match_day")]


class CalendarTests(Base):
    def test_every_team_has_two_different_opponents_a_day(self):
        rows = self.turn_on()
        self.assertEqual([len(self.day(d.day_no)) for d in rows], [8, 8, 8, 4])
        self.assertEqual(rows[0].opens_at, self.start)
        self.assertEqual(rows[1].opens_at, rows[0].closes_at)
        self.assertEqual(rows[1].opens_at - rows[0].opens_at, timedelta(hours=24))
        for no in (1, 2, 3):
            for team in self.teams.values():
                rivals = [f.team2_id if f.team1_id == team.id else f.team1_id
                          for f in self.day(no) if team.id in (f.team1_id, f.team2_id)]
                self.assertEqual(len(set(rivals)), 2)

    def test_rest_days_come_after_every_few_days_and_never_last(self):
        self.assertEqual([d.kind for d in self.turn_on(rest_every=2)], ["play", "play", "rest", "play", "play"])

    def test_bad_settings_are_refused(self):
        for kw in (dict(rounds_per_day=0), dict(carry_days=99), dict(rest_every="x"),
                   dict(start=self.now - timedelta(days=3))):
            with self.assertRaises(ValueError):
                self.turn_on(**kw)
            self.session.rollback()
        self.assertFalse(self.md.enabled(self.tour))

    def test_changing_a_running_calendar_keeps_the_days_already_open(self):
        self.turn_on()
        self.go_to(2)
        before = [f.id for f in self.day(1) + self.day(2)]
        rows = self.turn_on(rounds_per_day=1, start=self.now + timedelta(hours=30))
        self.assertEqual([f.id for f in self.day(1) + self.day(2)], before)
        self.assertEqual([len(self.day(d.day_no)) for d in rows], [8, 8, 4, 4, 4])
        self.assertEqual(rows[2].opens_at, self.now + timedelta(hours=30))
        self.assertEqual(rows[1].closes_at, rows[2].opens_at)

    def test_a_new_schedule_gets_a_new_calendar(self):
        self.turn_on()
        self.go_to(2)
        self.lss.generate_schedule(self.session, self.tour.id)
        rows = self.md.days(self.session, self.tour)
        self.assertEqual([len(self.day(d.day_no)) for d in rows], [8, 8, 8, 4])
        self.assertGreater(rows[0].opens_at, self.now)

    def test_a_reset_starts_the_calendar_again(self):
        self.turn_on()
        self.go_to(1)
        self.play(1)
        self.ts.reset_tournament(self.session, self.tour.id)
        self.assertGreater(self.md.days(self.session, self.tour)[0].opens_at, self.now)
        self.assertTrue(all(f.opens_at > self.now for f in self.fixtures()))

    def test_another_release_mode_removes_every_date(self):
        self.turn_on()
        self.lss.configure_release(self.session, self.tour, "rolling", 1)
        self.assertEqual(self.md.days(self.session, self.tour), [])
        self.assertFalse(any(f.opens_at or f.match_day for f in self.fixtures()))
        self.assertEqual(self.lss.open_round(self.session, self.tour.id), 1)

    def test_odd_fields_rest_one_team_a_round(self):
        from models import TournamentMatch
        gone = self.teams["Hotel"]
        self.session.query(TournamentMatch).filter_by(tournament_id=self.tour.id).delete()
        self.session.delete(gone)
        self.session.flush()
        self.lss.generate_schedule(self.session, self.tour.id)
        self.turn_on()
        played = [sum(t.id in (f.team1_id, f.team2_id) for f in self.day(1)) for t in self.teams.values()
                  if t is not gone]
        self.assertEqual(sorted(set(played)), [1, 2])
        self.assertEqual(played.count(1), 2)


class LockTests(Base):
    def test_only_the_open_day_can_be_played(self):
        self.turn_on()
        first, later = self.day(1)[0], self.day(2)[0]
        self.assertFalse(self.lss.fixture_in_open_round(self.session, first))
        with self.assertRaisesRegex(ValueError, "Day 1"):
            self.ts.simulate_fixture(self.session, first.id, "1")
        self.go_to(1)
        self.assertTrue(self.lss.fixture_in_open_round(self.session, first))
        self.assertIsNotNone(self.lss.find_open_fixture(self.session, self.tour.id, first.team1_id, first.team2_id))
        self.assertIsNone(self.lss.find_open_fixture(self.session, self.tour.id, later.team1_id, later.team2_id))
        self.assertIn("Day 2", self.lss.round_lock_message(
            self.session, self.tour.id, later.team1_id, later.team2_id))

    def test_finishing_a_day_early_does_not_open_the_next_when_that_is_off(self):
        self.turn_on(early=False)
        self.go_to(1)
        self.play(1)
        self.tick(1)
        self.assertFalse(self.lss.fixture_in_open_round(self.session, self.day(2)[0]))
        self.assertNotIn("earlier", self.lss.round_lock_message(self.session, self.tour.id, self.day(2)[0].team1_id, self.day(2)[0].team2_id) or "")
        self.md.open_next(self.session, self.tour)
        self.assertTrue(self.lss.fixture_in_open_round(self.session, self.day(2)[0]))

    def test_a_missed_match_stays_playable(self):
        self.turn_on()
        missed = self.day(1)[0]
        self.go_to(3)
        self.assertTrue(self.lss.fixture_in_open_round(self.session, missed))

    def test_players_see_the_day(self):
        self.turn_on()
        shown, locked, progress = self.lss.split_open_round(self.session, self.tour.id, self.fixtures())
        self.assertEqual((len(shown), locked), (0, 28))
        self.assertIn("Day 1 opens", self.lss.round_banner(progress, locked, self.tour))
        self.go_to(2)
        shown, locked, progress = self.lss.split_open_round(self.session, self.tour.id, self.fixtures())
        self.assertEqual((len(shown), locked), (16, 12))
        self.assertIn("Day 2 of 4 · Rounds 3–4 · 0/8 played", self.lss.round_banner(progress, locked, self.tour))

    def test_everybody_sees_what_comes_but_cannot_play_it(self):
        from services import cl_tournament_rich as rich, cl_tournament_view as view, tournament_webapp
        from services.stats_hub import views
        self.turn_on()
        alpha, s, tour = self.teams["Alpha"], self.session, self.tour
        first = next(f for f in self.day(1) if alpha.id in (f.team1_id, f.team2_id))
        opens = self.lss.opening_words(first)
        self.assertRegex(opens, r"^opens \d\d \w\w\w, \d\d:\d\d IST$")
        everything, mine = view.render_fixtures(s, tour), view.render_team_schedule(s, tour, alpha)
        self.assertEqual((everything.count("🔒"), mine.count(f"· {opens}")), (29, 2))       # 28 and their title
        self.assertIn("Still to open</b> · 28 matches", everything)
        self.assertIn("(7 to play)", mine)
        self.assertIn(opens, str(rich.fixtures_blocks(s, tour)))
        self.assertIn(opens, str(rich.team_schedule_blocks(s, tour, alpha)))
        self.assertNotIn("Nothing to play this round", str(rich.team_schedule_blocks(s, tour, alpha)))
        data = tournament_webapp.tournament_payload(s, tour)
        self.assertEqual((len(data["fixtures"]), {f["locked"] for f in data["fixtures"]}, data["next_fixture_id"]), (28, {True}, None))
        self.assertEqual(data["fixtures"][0]["opens_at"], self.start.isoformat() + "Z")
        self.assertTrue(views.match(s, tour, first.id)["head"]["locked"])
        from handlers import stats_bot
        self.assertIn(f"🔒 {opens}", str(vars(stats_bot.fixtures_card(s, tour))))
        self.assertFalse(self.lss.fixture_in_open_round(s, first))
        self.assertIsNone(self.lss.reserve_fixture(s, tour.id, first.team1_id, first.team2_id))
        self.go_to(2)
        data = tournament_webapp.tournament_payload(s, tour)
        self.assertEqual(sum(f["locked"] for f in data["fixtures"]), 12)
        self.assertEqual(view.render_team_schedule(s, tour, alpha).count("🔒"), 4)           # 3 and what it means

    def test_the_morning_post_says_who_is_at_home(self):
        from services import match_day_card
        from services.s7 import day as season7
        rows = self.turn_on()
        fx = self.day(1)[0]
        self.assertIn(fx.home_team_id, (fx.team1_id, fx.team2_id))
        text = self.md.opening_post(self.session, self.tour, rows[0], self.now, picture=False).text
        self.assertEqual((text.count("🏠"), text.count("✈️")), (8, 8))
        marks = lambda kind: [side[-1] for side in season7.view_of(self.session, self.tour, match_day_card.facts(self.session, self.tour, rows[0], kind))["matches"][0]["sides"]]
        self.assertEqual(marks("open"), [fx.team1_id == fx.home_team_id, fx.team2_id == fx.home_team_id])
        self.assertEqual(marks("close"), [None, None])                      # the results have scores there
        fx.home_team_id = None
        self.session.commit()
        self.assertEqual(marks("open"), [None, None])
        self.assertTrue(match_day_card.render(self.session, self.tour, rows[0], "open").startswith(b"\x89PNG"))

    def test_moving_a_match_moves_its_lock(self):
        rows = self.turn_on()
        self.go_to(1)
        fx, late = self.day(1)[0], self.day(3)[0]
        self.md.move(self.session, self.tour, fx.id, 2)
        self.assertFalse(self.lss.fixture_in_open_round(self.session, fx))
        self.md.move(self.session, self.tour, late.id, 1)
        self.assertTrue(self.lss.fixture_in_open_round(self.session, late))
        self.assertFalse(self.lss.fixture_in_open_round(self.session, self.day(3)[0]))
        self.go_to(3)
        with self.assertRaises(ValueError):
            self.md.move(self.session, self.tour, late.id, 1)
        self.assertEqual(len(rows), 4)

    def test_more_time_moves_today_and_everything_after(self):
        rows = self.turn_on()
        self.go_to(1)
        opened, closes, second = rows[0].opens_at, rows[0].closes_at, rows[1].opens_at
        self.md.postpone(self.session, self.tour, 24)
        self.assertEqual((rows[0].opens_at, rows[0].closes_at - closes, rows[1].opens_at - second),
                         (opened, timedelta(hours=24), timedelta(hours=24)))
        self.assertEqual(self.day(2)[0].opens_at, rows[1].opens_at)
        self.assertEqual(self.tour.round_deadline_at, rows[0].closes_at)


class PlayoffTests(Base):
    def finish(self, **kw):
        self.turn_on(**kw)
        for no in (1, 2, 3, 4):
            self.go_to(no)
            self.play(no)

    def test_playoffs_get_one_day_each_and_wait_for_it(self):
        self.finish(early=False)
        self.assertTrue(self.tour.knockout_generated)
        self.tick()
        rows = self.md.days(self.session, self.tour)
        self.assertEqual([d.kind for d in rows[4:]], ["playoff"] * 3)
        self.assertEqual([len(self.day(d.day_no)) for d in rows[4:]], [1, 1, 1])
        semi = self.day(5)[0]
        self.assertFalse(self.lss.fixture_in_open_round(self.session, semi))
        self.assertIsNone(self.lss.find_open_fixture(self.session, self.tour.id, semi.team1_id, semi.team2_id))
        self.go_to(5)
        self.assertTrue(self.lss.fixture_in_open_round(self.session, semi))
        self.assertIn("Playoffs", self.lss.round_banner(None, 0, self.tour))

    def test_the_final_never_shares_a_day_with_a_semi(self):
        self.finish(playoffs_per_day=8)
        self.tick()
        rows = self.md.days(self.session, self.tour)
        self.assertEqual([len(self.day(d.day_no)) for d in rows[4:]], [2, 1])
        with self.assertRaises(ValueError):
            self.md.move(self.session, self.tour, self.day(6)[0].id, 5)

    def test_a_playoff_has_its_day_before_the_watch_looks(self):
        from models import TournamentMatch
        self.finish()
        semi = next(f for f in self.md.fixtures(self.session, self.tour) if f.stage not in ("league", "group") and f.team1_id and f.team2_id)
        self.assertIsNotNone(semi.match_day)
        self.assertIsNone(self.lss.reserve_fixture(self.session, self.tour.id, semi.team1_id, semi.team2_id))
        # One without a day waits for it.
        semi.match_day = semi.opens_at = None
        self.session.flush()
        self.assertFalse(self.lss.fixture_in_open_round(self.session, semi))
        self.assertIsNone(self.lss.reserve_fixture(self.session, self.tour.id, semi.team1_id, semi.team2_id))
        self.assertEqual(self.session.get(TournamentMatch, semi.id).status, "scheduled")

    def test_a_bracket_made_again_reuses_its_days(self):
        from services import knockout_service
        self.finish()
        self.tick()
        knockout_service.generate_knockout(self.session, self.tour.id)
        self.tick()
        rows = self.md.days(self.session, self.tour)
        self.assertEqual([d.day_no for d in rows], [1, 2, 3, 4, 5, 6, 7])


class WatchTests(Base):
    def kinds(self, posts):
        return [p.kind for p in posts]

    def test_a_day_opens_reminds_and_closes_once(self):
        self.turn_on()
        self.assertEqual(self.tick(), [])
        self.go_to(1, hours=0)
        opened = self.tick(.1)
        self.assertIn("Day 1 is open", opened[0].text)
        self.assertEqual(self.tick(1), [])
        one = self.day(1)[0]
        self.ts.simulate_fixture(self.session, one.id, "1")
        reminder = self.tick(21)
        self.assertEqual(self.kinds(reminder), ["match_day_reminder"])
        self.assertNotIn(f"M{one.match_no}<", reminder[0].text)
        # A team that still has its second match to play is told so in private.
        self.assertIn(self.owners[one and next(n for n, t in self.teams.items() if t.id == one.team1_id)].telegram_id,
                      {tg for tg, _ in reminder[0].dms})
        self.assertEqual(self.tick(22), [])
        turned = self.tick(24.1)
        self.assertEqual(self.kinds(turned), ["match_day", "match_day"])
        self.assertIn("Day 1 has ended", turned[0].text)
        self.assertIn("7 can still be played", turned[0].text)
        self.assertIn("Day 2 is open", turned[1].text)
        self.assertEqual(self.tick(24.2), [])

    def test_overdue_matches_go_to_the_admins_and_are_never_simulated(self):
        self.turn_on()
        self.go_to(1, hours=0)
        self.tick(1)
        self.tick(25)
        late = [p for p in self.tick(48.5) if p.kind == "match_day_overdue"]
        self.assertEqual(len(late), 1)
        self.assertIn("Day 1: 8 matches overdue", late[0].text)
        self.assertEqual([tg for tg, _ in late[0].dms], [111])
        self.assertTrue(late[0].buttons[0][0][1].startswith("tsim_"))
        self.assertFalse(any(f.status == "completed" for f in self.fixtures()))
        self.assertFalse([p for p in self.tick(49) if p.kind == "match_day_overdue"])

    def test_the_complete_card_comes_when_the_last_match_ends(self):
        self.turn_on(early=False)
        self.go_to(1, hours=0)
        self.tick(1)
        self.play(1)
        posts = self.tick(2)
        self.assertIn("Day 1 complete", posts[0].text)
        self.assertEqual(self.tick(3), [])

    def test_a_long_silence_does_not_bring_a_flood(self):
        self.turn_on()
        self.go_to(1, hours=0)
        posts = [p for p in self.tick(24 * 3 + 13) if p.kind == "match_day"]
        self.assertEqual(len(posts), 1)
        self.assertIn("Day 4 is open", posts[0].text)

    def test_cards_can_be_switched_off(self):
        self.turn_on(cards=False)
        self.go_to(1, hours=0)
        self.assertEqual(self.tick(1), [])
        self.assertEqual(self.kinds(self.tick(21)), ["match_day_reminder"])

    def test_the_deadline_commands_point_to_the_website(self):
        from services import tournament_watch as tw
        self.turn_on()
        for call in (lambda: tw.set_round_hours(self.session, self.tour, 24),
                     lambda: tw.extend_deadline(self.session, self.tour, 24)):
            with self.assertRaisesRegex(ValueError, "Match days"):
                call()


class ChangedCalendarTests(Base):
    def test_three_teams_can_need_two_matches_turned_round(self):
        a, b, c = [self.teams[n].id for n in ("Alpha", "Bravo", "Charlie")]
        fxs = self.md.fixtures(self.session, self.tour)
        for f in fxs[3:]:
            self.session.delete(f)
        for f, (x, y, home) in zip(fxs, ((a, c, a), (a, b, a), (b, c, b))):
            f.team1_id, f.team2_id, f.home_team_id = x, y, home
        fxs[0].status = "completed"
        self.session.commit()
        self.assertEqual(self.lss.balance_homes(self.session, self.tour.id), 2)
        self.assertEqual([f.home_team_id for f in fxs[:3]], [a, b, c])

    def test_a_match_on_a_rest_day_makes_it_a_playing_day(self):
        self.turn_on(rest_every=1)
        self.go_to(1)
        self.tick()
        rest = next(d for d in self.md.days(self.session, self.tour) if d.kind == "rest")
        self.go_to(rest.day_no)
        self.assertIn("No new matches", self.tick()[-1].text)
        fx = self.day(rest.day_no + 1)[0]
        self.md.move(self.session, self.tour, fx.id, rest.day_no, now=self.now)
        self.assertEqual(rest.kind, "play")
        told = [p.text for p in self.tick()]
        self.assertTrue(any(f"Day {rest.day_no} is open" in t and "1 match" in t for t in told), told)

    def test_phased_release_drops_the_calendar(self):
        from utils.tournament_time import IST_OFFSET
        self.turn_on(start=self.now + timedelta(days=1))
        self.lss.configure_phased_release(self.session, self.tour, 1, 2, (self.now + IST_OFFSET + timedelta(days=3)).strftime("%Y-%m-%d %H:%M"), 1, 24, now=self.now)
        self.session.commit()
        self.assertEqual((self.lss.release_mode(self.tour), self.md.days(self.session, self.tour)), ("phased", []))
        first = next(f for f in self.md.fixtures(self.session, self.tour) if f.round_no == 1)
        self.assertTrue(self.lss.fixture_in_open_round(self.session, first))


class EarlyTests(Base):
    """The next day opens when everything so far is played, and no deadline moves."""

    def ends(self):
        return [d.closes_at for d in self.md.days(self.session, self.tour)]

    def opened(self, no, hours=0):
        return self.md.days(self.session, self.tour)[no - 1].opens_at <= self.now + timedelta(hours=hours)

    def start_day_one(self, **kw):
        self.turn_on(**kw)
        self.go_to(1, hours=0)
        self.tick(.1)

    def test_the_next_day_opens_and_every_deadline_stays(self):
        self.start_day_one()
        later = self.day(2)[0]
        self.assertIn("or earlier if every match before that day is played", self.lss.round_lock_message(self.session, self.tour.id, later.team1_id, later.team2_id))
        ends = self.ends()
        for fx in self.day(1)[1:]:
            self.ts.simulate_fixture(self.session, fx.id, "1")
        self.assertEqual(self.tick(5), [])
        self.assertFalse(self.opened(2, 5))       # one match is left
        self.play(1)
        posts = self.tick(6)
        texts = [p.text for p in posts]
        self.assertIn("Day 1 complete", texts[0])
        self.assertIn("Day 2 is open", texts[-1])
        self.assertIn("Its deadline has not changed", texts[-1])
        self.assertIn(self.md.format_ist(ends[1]), texts[-1])
        self.assertEqual(ends, self.ends())
        self.assertEqual({f.opens_at for f in self.day(2)}, {self.now + timedelta(hours=6)})
        self.assertFalse(self.opened(3, 6))
        self.assertEqual(self.tour.round_deadline_at, ends[1])
        self.assertEqual(self.tick(7), [])
        self.assertEqual(self.tick(24.5), [])     # its planned time passes without a second post

    def test_day_after_day_can_be_ahead(self):
        self.start_day_one()
        ends = self.ends()
        for no in (1, 2, 3):
            self.play(no)
            self.tick()
            self.assertTrue(self.opened(no + 1))
        self.play(4)
        posts = self.tick()
        self.assertIn("Day 4 complete", posts[0].text)
        self.assertEqual(ends, self.ends()[:4])
        # The first playoff follows at once too; the next one waits for it.
        self.assertIn("Day 5 is open", posts[-1].text)
        self.assertEqual([ends[-1] + timedelta(days=n) for n in (1, 2, 3)], self.ends()[4:])
        self.assertFalse(self.opened(6))
        self.play(5)
        self.tick()
        self.assertTrue(self.opened(6))
        self.assertFalse(self.opened(7))

    def test_a_match_left_from_an_earlier_day_holds_the_next_back(self):
        self.start_day_one()
        left = self.day(1)[0]
        for fx in self.day(1)[1:]:
            self.ts.simulate_fixture(self.session, fx.id, "1")
        self.go_to(2, hours=0)
        self.play(2)
        self.tick(1)
        self.assertFalse(self.opened(3, 1))
        self.ts.simulate_fixture(self.session, left.id, "1")
        self.tick(2)
        self.assertTrue(self.opened(3, 2))

    def test_a_rest_day_is_kept(self):
        self.start_day_one(rest_every=1)
        self.play(1)
        self.tick(1)
        self.assertFalse(self.opened(2, 1))
        self.go_to(2, hours=0)
        self.tick(1)
        self.assertFalse(self.opened(3, 1))

    def test_a_running_calendar_can_be_planned_again_after_it(self):
        self.start_day_one()
        self.play(1)
        self.tick(1)
        now = self.now + timedelta(hours=2)
        ends = self.ends()
        self.md.configure(self.session, self.tour, ends[1], rounds_per_day=1, now=now)
        rows = self.md.days(self.session, self.tour)
        self.assertEqual((rows[1].closes_at, rows[2].opens_at, len(self.day(2)), len(self.day(3))), (ends[1], ends[1], 8, 4))

    def test_the_early_day_has_its_own_duty_until_its_own_deadline(self):
        from models import TournamentStrictDay as Duty
        from services import tournament_strict_days as daily
        self.tour.strict_daily_enabled = self.tour.is_active = True
        self.start_day_one(carry_days=0)
        ends = self.ends()
        duties = lambda: {r.day_key: r.deadline_at for r in self.session.query(Duty).filter_by(tournament_id=self.tour.id)}
        self.assertEqual(list(duties().values()), [ends[0]])
        self.play(1)
        self.tick()
        self.assertEqual(sorted(duties().values()), ends[:2])
        row = self.session.query(Duty).filter_by(tournament_id=self.tour.id, deadline_at=ends[1]).first()
        self.assertEqual((row.target, row.status), (2, "pending"))
        self.assertEqual(daily.window_for(self.session, self.tour, self.now + timedelta(hours=30))[0], row.day_key)


class StrictTests(Base):
    def setUp(self):
        super().setUp()
        self.tour.strict_daily_enabled = True
        self.tour.is_active = True
        self.session.commit()

    def rows(self):
        from models import TournamentStrictDay
        return self.session.query(TournamentStrictDay).filter_by(tournament_id=self.tour.id).all()

    def test_without_a_carry_over_both_matches_are_owed(self):
        from services import tournament_strict_days as daily, tournament_today
        self.turn_on(carry_days=0)
        self.assertEqual(daily.tick(self.session, self.tour, self.now), [])
        self.assertEqual(self.rows(), [])
        self.go_to(1)
        daily.tick(self.session, self.tour, self.now)
        self.assertEqual({(r.target, r.status) for r in self.rows()}, {(2, "pending")})
        fx = self.day(1)[0]
        fx.status, fx.match_id, fx.is_simulated = "completed", 1, False
        fx.host_user_id = fx.target_user_id = 1
        fx.scorecard_json, fx.completed_at = "[{}]", self.now
        self.session.flush()
        row = next(r for r in self.rows() if r.team_id == fx.team1_id)
        self.assertEqual(daily.decision(self.session, row, self.now).remaining, 1)
        self.assertEqual(daily.decision(self.session, row, row.deadline_at).status, "review")
        team = next(t for t in self.teams.values() if t.id == fx.team1_id)
        data = tournament_today.load(self.session, self.tour, team, None, self.now)
        self.assertEqual((data["done"], data["target"], len(data["fixtures"])), (1, 2, 2))

    def test_a_carried_match_is_owed_on_its_last_day(self):
        from services import tournament_strict_days as daily, tournament_today
        self.turn_on()
        self.go_to(1)
        daily.tick(self.session, self.tour, self.now)
        self.assertEqual({r.status for r in self.rows()}, {"bye"})
        data = tournament_today.load(self.session, self.tour, self.teams["Alpha"], None, self.now)
        self.assertEqual((data["target"], len(data["fixtures"])), (0, 2))
        for r in self.rows():
            self.session.delete(r)
        self.go_to(2)
        daily.tick(self.session, self.tour, self.now)
        self.assertEqual({(r.target, r.status) for r in self.rows()}, {(2, "pending")})

    def test_strict_mode_adds_no_second_set_of_messages(self):
        self.turn_on()
        self.go_to(1, hours=0)
        from services import tournament_watch as tw
        posts = tw.tick(self.session, self.tour, now=self.now + timedelta(hours=1))
        self.assertFalse([p for p in posts if p.kind.startswith("strict")])

    def owe(self, **kw):
        from services import tournament_strict_days as daily
        self.turn_on(**kw)
        self.go_to(1)
        daily.tick(self.session, self.tour, self.now)
        self.session.commit()
        return {r.team_id: r for r in self.rows()}

    def test_a_match_moved_to_a_later_day_is_no_longer_owed_today(self):
        rows = self.owe(carry_days=0)
        fx, end = self.day(1)[0], next(iter(rows.values())).deadline_at
        self.md.move(self.session, self.tour, fx.id, 3, now=self.now)
        for team, row in rows.items():
            mine = team in (fx.team1_id, fx.team2_id)
            self.assertEqual((row.target, str(fx.id) in row.due_json, row.status, row.deadline_at), (1 if mine else 2, False, "pending", end))

    def test_a_longer_day_gives_longer_and_no_calendar_gives_no_duty(self):
        rows = self.owe(carry_days=0)
        later = self.now + timedelta(hours=60)
        self.md.configure(self.session, self.tour, later, carry_days=0, now=self.now)
        self.assertEqual({r.deadline_at for r in rows.values()}, {later})
        self.md.clear(self.session, self.tour)
        self.assertEqual(self.rows(), [])

    def test_the_last_days_carry_over_is_owed_too(self):
        from services import tournament_strict_days as daily
        self.turn_on()
        self.go_to(4)
        for no in (1, 2, 3):
            self.play(no)
        last = self.md.days(self.session, self.tour)[-1]
        daily.tick(self.session, self.tour, self.now)
        self.assertEqual({r.status for r in self.rows()}, {"bye"})
        after = last.closes_at + timedelta(hours=1)
        daily.tick(self.session, self.tour, after)
        owed = [r for r in self.rows() if r.status == "pending"]
        self.assertEqual({(r.target, r.deadline_at) for r in owed}, {(1, last.closes_at + timedelta(hours=24))})
        self.assertEqual(len(owed), 8)
        self.assertEqual(self.md.due_at(self.md.days(self.session, self.tour), self.tour, 4), last.closes_at + timedelta(hours=24))
        daily.tick(self.session, self.tour, after + timedelta(days=1))
        self.assertEqual({r.status for r in owed}, {"review"})
        self.assertEqual(len(self.rows()), 16)      # and no window after that

    def test_the_daily_centre_names_the_matches_to_play(self):
        from handlers import tournament_today as H, tournament_daily_schedule as D
        from services import tournament_today
        self.owe(carry_days=0)
        data = tournament_today.load(self.session, self.tour, self.teams["Alpha"], None, self.now)
        self.assertEqual([f["required"] for f in data["fixtures"]], [True, True])
        text = H._render(data, 1, 1)[1]
        self.assertIn("Play the 2 matches marked “must play”", text)
        self.assertEqual(text.count("· must play"), 2)
        self.assertIn("every match its target counts", D._load([f"#{self.tour.id}"])[1])

    def early_duties(self):
        """Strict mode ran on open rounds today; then the admin made the calendar."""
        from services import tournament_strict_days as daily
        self.now = daily.window(self.now)[1] + timedelta(hours=17)      # 17:00 IST
        daily.tick(self.session, self.tour, self.now)
        self.session.commit()
        self.assertEqual({r.status for r in self.rows()}, {"pending"})
        self.start = daily.window(self.now)[2] + timedelta(days=3)

    def test_nothing_is_owed_before_the_first_day(self):
        from handlers import tournament_daily_schedule as D, tournament_today as H
        from services import tournament_strict_days as daily, tournament_today
        self.early_duties()
        self.turn_on()
        self.assertEqual(self.rows(), [])
        for hours in (0, 7, 8, 30, 78):
            self.assertEqual(daily.tick(self.session, self.tour, self.now + timedelta(hours=hours)), [])
            self.assertEqual(self.rows(), [])
        data = tournament_today.load(self.session, self.tour, self.teams["Alpha"], None, self.now)
        text = H._render(data, 1, 1)[1]
        self.assertIn("Not started yet", text)
        self.assertIn("Day 1 opens", text)
        self.assertIn("nothing counts as missed", text)
        self.assertEqual(text.count("Opens on Day 1"), 2)
        for wrong in ("Daily deadline", "obligation", "Contact an admin"):
            self.assertNotIn(wrong, text)
        with mock.patch.object(D, "datetime", mock.Mock(utcnow=lambda: self.now)):
            text = D._load([f"#{self.tour.id}"])[1]
        self.assertIn("nothing counts as missed", text)
        self.assertNotIn("Daily deadline", text)
        daily.tick(self.session, self.tour, self.start + timedelta(minutes=1))
        self.assertEqual({r.opened_at for r in self.rows()}, {self.start})

    def stale(self, status="pending"):
        """What an older version left behind: today's duties, although every match is locked."""
        import json
        from models import TournamentStrictDay
        from services import tournament_strict_days as daily
        self.early_duties()
        self.turn_on()
        key, start, end = daily.window(self.now)
        self.session.add_all(TournamentStrictDay(tournament_id=self.tour.id, team_id=t.id, day_key=key, due_json=json.dumps([f.id for f in self.day(1) if t.id in (f.team1_id, f.team2_id)]),
                                                 target=1, opened_at=start, deadline_at=end, status=status) for t in self.teams.values())
        self.session.commit()
        return end

    def test_duties_left_behind_are_dropped_before_or_after_midnight(self):
        from services import tournament_strict_days as daily, tournament_today
        for status, hours in (("pending", -1), ("pending", 1), ("review", 1)):
            with self.subTest(status=status, hours=hours):
                end = self.stale(status)
                self.assertEqual(tournament_today.load(self.session, self.tour, self.teams["Alpha"], None, self.now)["target"], 0)
                self.assertEqual(daily.tick(self.session, self.tour, end + timedelta(hours=hours)), [])
                self.assertEqual(self.rows(), [])
                self.md.clear(self.session, self.tour)
                self.now = datetime.utcnow().replace(microsecond=0)

    def test_a_real_miss_and_a_played_match_stay(self):
        from services import tournament_strict_days as daily
        end = self.stale("review")
        fx = self.day(1)[0]
        fx.status, fx.match_id, fx.is_simulated = "completed", 1, False
        fx.host_user_id = fx.target_user_id = 1
        fx.scorecard_json, fx.completed_at = "[{}]", self.now
        played = next(r for r in self.rows() if r.team_id == fx.team1_id)
        played.status = "pending"
        self.session.commit()
        daily.tick(self.session, self.tour, end + timedelta(hours=1))
        self.assertEqual(len(self.rows()), 8)
        self.assertEqual(played.status, "completed")


if __name__ == "__main__":
    import unittest
    unittest.main()
