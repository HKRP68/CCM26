"""The Match days page: everything the calendar can do, from the website."""

import io
import os
import sys
from datetime import datetime, timedelta
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _tour_fixture as F  # noqa: E402

F.MODULE_NAMES = F.MODULE_NAMES + ("admin", "services.match_days", "services.match_day_card")


def setUpModule():
    os.environ.setdefault("BOT_TOKEN", "test-token")
    F.setup_module_db()


def tearDownModule():
    F.teardown_module_db()


class PageTests(F.FourTeamCase):
    NAMES = ("Alpha", "Bravo", "Charlie", "Delta", "Echo", "Foxtrot", "Golf", "Hotel")

    def setUp(self):
        super().setUp()
        import admin
        from services import match_days
        self.admin, self.md = admin, match_days
        admin.app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
        self.client = admin.app.test_client()
        with self.client.session_transaction() as login:
            login["admin"] = True
        self.tour.injuries_enabled = True
        self.session.commit()
        self.url = f"/tournaments/{self.tour.id}/match-days"

    def post(self, action, **form):
        r = self.client.post(self.url, data=dict(form, action=action), follow_redirects=True)
        self.assertEqual(r.status_code, 200)
        self.session.expire_all()
        return r.get_data(as_text=True)

    def turn_on(self, hours=2, **form):
        start = (datetime.utcnow() + timedelta(hours=hours, minutes=330)).strftime("%Y-%m-%dT%H:%M")
        return self.post("save", **{**dict(start=start, rounds_per_day=2, carry_days=1, rest_every=0,
                                           playoffs_per_day=1, cards="on", injury_max_matches=4), **form})

    def day(self, no):
        from models import TournamentMatch
        return self.md.fixtures(self.session, self.tour, TournamentMatch.match_day == no)

    def test_the_top_eight_playoffs_are_chosen_and_the_info_file_downloads(self):
        page = f"/tournaments/{self.tour.id}"
        self.assertIn("Top 8 Double Chance", self.client.get(page).get_data(as_text=True))
        self.client.post(page, data=dict(action="save_knockout", knockout_type="top8_double_chance"))
        self.session.expire_all()
        self.assertEqual(self.tour.knockout_type, "top8_double_chance")
        self.assertIn("for the final only", self.client.get(page).get_data(as_text=True))
        r = self.client.get(page + "/info.json")
        self.assertIn("attachment", r.headers["Content-Disposition"])
        self.assertEqual(len(r.get_json()["teams"]), 8)
        self.assertEqual(r.get_json()["tournament"]["teams_in_playoffs"], 8)
        self.assertEqual(self.admin.app.test_client().get(page + "/info.json").status_code, 302)      # only for admins

    def test_rivalry_matches_and_the_team_of_the_day(self):
        from services import rivals
        self.turn_on()
        page = self.client.get(self.url).get_data(as_text=True)
        self.assertIn("before the first match", page)
        self.assertIn("No two teams of this tournament have met", self.post("rivals_find"))
        a, b, c, d = (t if isinstance(t, int) else t.id for t in list(self.teams.values())[:4])
        self.assertIn("1 rivalry, 1 unplayed matches", self.post("rivals_add", a=a, b=b))
        self.assertIn("rivals already", self.post("rivals_add", a=b, b=a))
        self.assertIn("two different", self.post("rivals_add", a=a, b=""))
        self.assertIn("They have never met", self.post("rivals_add", a=c, b=d))
        hot = [f for f in self.md.fixtures(self.session, self.tour) if f.rivalry]
        self.assertEqual({frozenset((f.team1_id, f.team2_id)) for f in hot}, {frozenset((a, b)), frozenset((c, d))})
        self.post("rivals_drop", a=b, b=a)
        self.assertEqual([(p["a"], p["b"]) for p in rivals.saved(self.tour)], [(c, d)])
        self.assertIn("No rivalry matches now", self.post("rivals_off"))
        self.assertFalse([f for f in self.md.fixtures(self.session, self.tour) if f.rivalry])
        self.assertEqual(self.client.get(f"{self.url}/1/best.png").status_code, 404)
        self.assertIn("Too few players", self.post("post", day_no=1, kind="best"))

    def test_the_channel_for_the_pictures(self):
        self.tour.announce_chat_id = None
        self.session.commit()
        self.turn_on()
        self.assertIn("Nothing is set.", self.client.get(self.url).get_data(as_text=True))
        answers = dict(getChat=dict(ok=True, result=dict(id=-1001234567890, title="CMU <News>", type="channel")), sendMessage=dict(ok=False, description="not enough rights"))
        with mock.patch.object(self.admin, "_tg_call", side_effect=lambda method, **_more: answers[method]):
            self.assertIn("not enough rights", self.post("news_place", place="@cmunews"))
            self.assertIsNone(self.tour.news_chat_id)
            answers["sendMessage"] = dict(ok=True)
            page = self.post("news_place", place="@cmunews")
        self.assertIn("go to CMU &lt;News&gt; now", page)
        self.assertIn("They go to <strong>CMU &lt;News&gt;</strong>", page)
        self.assertIn("Send now", page)
        self.assertEqual(-1001234567890, self.tour.news_chat)
        self.assertIn("nowhere to go", self.post("news_place", remove="1"))
        self.assertIsNone(self.tour.news_chat)

    def go_live(self):
        from models import TournamentMatch
        self.session.query(TournamentMatch).filter_by(tournament_id=self.tour.id).first().status = "completed"
        self.session.commit()

    def test_warm_up_matches(self):
        from models import TournamentWarmup as W
        self.turn_on()
        places = lambda: (lambda page: (page.index('id="warmups"'), page.index(">Calendar</h2>"), page.count('id="warmups"')))(self.client.get(self.url).get_data(as_text=True))
        section, calendar, _count = places()
        self.assertLess(section, calendar)          # first on the page, not below a month of days
        self.assertIn("Draw 4 warm-up matches", self.client.get(self.url).get_data(as_text=True))
        self.assertIn(self.url + "#warmups", self.client.get(f"/tournaments/{self.tour.id}").get_data(as_text=True))
        self.assertIn("4 warm-up matches drawn", self.post("warmup_draw"))
        self.assertEqual(self.session.query(W).count(), 4)
        group, self.tour.announce_chat_id = self.tour.announce_chat_id, None
        self.session.commit()
        self.assertIn("Choose the channel or group", self.post("warmup_post"))
        self.tour.announce_chat_id = group
        self.session.commit()
        self.assertIn("within two minutes", self.post("warmup_post"))
        first = self.session.query(W).order_by(W.no).first()
        first.status, first.inn1_runs, first.inn1_wickets, first.result_text = "completed", 150, 6, "They won by 5 runs"
        self.session.commit()
        self.assertIn("They won by 5 runs", self.client.get(self.url).get_data(as_text=True))
        self.assertIn("Remove the warm-up matches first", self.post("warmup_draw"))
        self.assertIn("can be played again", self.post("warmup_again", warmup_id=first.id))
        self.assertIn("are removed", self.post("warmup_clear"))
        self.go_live()
        section, calendar, count = places()
        self.assertGreater(section, calendar)
        self.assertEqual(1, count)
        self.session.expire_all()
        self.assertEqual(self.session.query(W).count(), 0)

    def test_turning_it_on_shows_the_calendar(self):
        self.assertIn("Turn on match days", self.client.get(self.url).get_data(as_text=True))
        page = self.turn_on()
        self.assertIn("The calendar is ready", page)
        self.assertIn("Day 4", page)
        self.assertIn("Rounds 3–4", page)
        self.assertEqual((self.tour.fixture_release_mode, self.tour.injury_max_matches), ("matchday", 4))
        self.assertEqual(len(self.day(1)), 8)

    def test_the_next_day_opens_early_and_the_page_says_so(self):
        page = self.turn_on()
        self.assertTrue(self.tour.match_day_early)
        self.assertIn("Its deadline stays the same", page)
        self.post("open_next")
        for fx in self.day(1):
            self.ts.simulate_fixture(self.session, fx.id, "1")
        self.session.commit()
        self.md.tick(self.session, self.tour, datetime.utcnow())
        self.session.commit()
        page = self.client.get(self.url).get_data(as_text=True)
        self.assertIn(", opened early", page)
        self.assertEqual((page.count("md-day md-over"), page.count("md-day md-today")), (1, 1))
        self.turn_on(early="off")
        self.assertFalse(self.tour.match_day_early)

    def test_a_bad_date_changes_nothing(self):
        self.assertIn("still to come", self.turn_on(hours=-90))
        self.assertIn("valid date", self.turn_on(start="soon"))
        self.assertEqual(self.tour.fixture_release_mode, "rolling")

    def test_every_button(self):
        self.turn_on()
        opens = self.md.days(self.session, self.tour)[1].opens_at
        self.post("postpone", hours=5)
        self.assertEqual(self.md.days(self.session, self.tour)[1].opens_at - opens, timedelta(hours=5))
        fx = self.day(1)[0]
        self.assertIn("moved to Day 3", self.post("move", fixture_id=fx.id, day_no=3))
        self.assertIn("Day 1 is open", self.post("open_next"))
        self.assertTrue(self.lss.fixture_in_open_round(self.session, self.day(1)[0]))
        rows = [f for f in self.md.fixtures(self.session, self.tour) if f.status == "scheduled" and f.opens_at > datetime.utcnow()]
        for f in rows:      # the lower number is at home everywhere, as bad as it gets
            f.home_team_id = min(f.team1_id, f.team2_id)
        self.session.commit()
        page = self.client.get(self.url).get_data(as_text=True)
        self.assertIn("matches in a row. The button", page)
        self.assertIn("takes turns between home and away now", self.post("balance_homes"))
        self.assertIn("already shared as evenly", self.post("balance_homes"))
        self.assertIn("off", self.post("off"))
        self.assertEqual(self.md.days(self.session, self.tour), [])

    def test_the_other_release_form_leaves_the_calendar_alone(self):
        self.turn_on()
        manage = f"/tournaments/{self.tour.id}"
        self.client.post(manage, data=dict(action="save_fixture_release", fixture_release_mode="matchday"))
        self.session.expire_all()
        self.assertEqual(len(self.md.days(self.session, self.tour)), 4)
        self.client.post(manage, data=dict(action="save_fixture_release", fixture_release_mode="batch",
                                           fixture_round_window=2, fixture_batch_hours=48))
        self.session.expire_all()
        self.assertEqual(self.md.days(self.session, self.tour), [])

    def test_a_playoff_waits_for_its_day_here_too(self):
        self.turn_on()
        for no in (1, 2, 3, 4):
            self.post("open_next")
            for fx in self.day(no):
                self.ts.simulate_fixture(self.session, fx.id, "1")
            self.session.commit()
        page = lambda: self.client.get(f"/tournaments/{self.tour.id}/schedule").get_data(as_text=True).count("Simulate this fixture?")
        self.assertTrue(self.day(5))
        self.assertEqual(page(), 0)
        self.post("open_next")
        self.assertEqual(page(), 1)

    def test_the_pictures(self):
        from PIL import Image
        self.turn_on()
        self.post("open_next")
        for fx in self.day(1)[:3]:
            self.ts.simulate_fixture(self.session, fx.id, "1")
        self.session.commit()
        for kind in ("open", "close"):
            r = self.client.get(f"{self.url}/1/{kind}.png")
            self.assertEqual(r.status_code, 200)
            self.assertEqual(Image.open(io.BytesIO(r.data)).size[0], 1080)
        self.assertEqual(self.client.get(f"{self.url}/9/open.png").status_code, 404)
        with mock.patch.object(self.admin, "_tg_send_photo_now", return_value=False):
            self.assertIn("did not take the message", self.post("post", day_no=1, kind="close"))
        self.session.expire_all()
        self.assertIsNone(self.md.days(self.session, self.tour)[0].closed_posted_at)
        with mock.patch.object(self.admin, "_tg_send_photo_now", return_value=True) as send:
            self.assertIn("Day 1 sent.", self.post("post", day_no=1, kind="close"))
        payload, photo = send.call_args.args
        self.assertEqual(payload["chat_id"], -100555)
        self.assertIn("3/8 played", payload["caption"])
        self.assertTrue(photo.startswith(b"\x89PNG"))

    def test_a_season_seven_tournament_gets_its_own_look(self):
        from unittest import mock as m
        from PIL import Image
        from services.s7 import day as season7
        self.turn_on()
        self.post("open_next")
        self.tour.special_graphics_enabled, self.tour.special_graphics_type = True, 4
        for fx in self.day(1)[:3]:
            self.ts.simulate_fixture(self.session, fx.id, "1")
        # Playoff-like gaps, names the fonts lack and an injured player all fit.
        odd = self.day(1)[-1]
        odd.team2_id, odd.slot2_label = None, "Winner of Qualifier 1"
        self.teams["Alpha"].name = "मुंबई Mumbai Very Long Franchise Name United"
        from models import TournamentInjury
        self.session.add(TournamentInjury(
            tournament_id=self.tour.id, tournament_team_id=self.teams["Alpha"].id, roster_id=1, player_name="A Bowler",
            injury_type="Side Strain", severity="strain", matches_out=2, matches_remaining=2))
        self.session.commit()
        for kind in ("open", "close"):
            r = self.client.get(f"{self.url}/1/{kind}.png")
            self.assertEqual((r.status_code, r.mimetype), (200, "image/jpeg"))
            self.assertEqual(Image.open(io.BytesIO(r.data)).size[0], season7.W)
        # A long list says how much it leaves out.
        from services import match_day_card
        rows = self.md.days(self.session, self.tour)
        found = match_day_card.facts(self.session, self.tour, rows[3])
        title, lines = season7.view_of(self.session, self.tour, found)["notes"][0]
        self.assertEqual((title, len(lines), lines[-1][2]),
                         ("STILL TO PLAY FROM EARLIER DAYS", match_day_card.MOST_NOTES + 1, "and 11 more"))
        # If that drawing ever fails, the plain card still goes out.
        with m.patch.object(season7, "draw", side_effect=RuntimeError):
            self.assertEqual(self.client.get(f"{self.url}/1/open.png").mimetype, "image/png")

    def test_the_page_says_who_is_match_ready(self):
        self.tour.team_sheets_enabled = False
        self.session.commit()
        self.assertNotIn('id="match-ready"', self.turn_on())            # then nothing is asked of these teams
        self.tour.team_sheets_enabled, self.tour.pitch_mode = True, "ground"
        self.session.commit()
        html = self.client.get(self.url).get_data(as_text=True)
        self.assertIn("Match Ready: 0 of 8 teams", html)
        self.assertIn("next matches (Day 1).", html)
        self.assertIn("Choose the types of your three pitches", html)
        self.assertIn("Remind ", html)
        # Trouble with this list never takes the page away.
        with mock.patch("services.match_ready.overview", side_effect=RuntimeError):
            self.assertEqual(self.client.get(self.url).status_code, 200)

    def test_the_other_pages_still_open(self):
        self.turn_on()
        for page in ("", "/schedule", "/dashboard"):
            r = self.client.get(f"/tournaments/{self.tour.id}{page}")
            self.assertEqual(r.status_code, 200, page)
            self.assertIn("match-days", r.get_data(as_text=True))


if __name__ == "__main__":
    import unittest
    unittest.main()
