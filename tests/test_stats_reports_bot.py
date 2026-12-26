"""Stats HQ's report commands: what they answer, and where their buttons lead."""
from types import SimpleNamespace
import unittest

import _stats_hub_world as world
import _stats_platform_world as platform
from handlers import stats_bot as H, stats_commands as SC, stats_reports as SR
from services.stats_hub import book as B, guru as G
from test_stats_commands import GROUP, BotCase


class ReportCommandTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from models import Tournament
        B.clear()
        cls.session = world.make_session()()
        cls.tid, _old = platform.seed(cls.session)
        cls.tour = cls.session.get(Tournament, cls.tid)

    def ask(self, name, text=""):
        tour, rest = H.choose(self.session, text, None)
        card = (SR._build(name) if name in dict(SR.COMMANDS) else H.CARDS[name])(self.session, tour, rest)
        self.assertRegex(H.token_for(card.path), H.TOKEN)
        self.assertEqual(card.path, H.path_for(H.token_for(card.path)))
        card.blocks(), card.html(), card.picture()
        return card

    def words(self, card):
        return str(card.blocks())

    def test_every_command_the_owner_asked_for_exists(self):
        added = []
        H.register(SimpleNamespace(add_handler=added.append))
        names = {c for h in added for c in getattr(h, "commands", ())}
        self.assertLessEqual(set("stats statstour tourevidence statsguru battingstats bowlingstats fieldingstats teamstats playerstats managerstats investment auctionstats draftstats "
                                 "impactstats matchup compare records awards fairplay injurystats clutch dependency".split()), names)
        self.assertLessEqual(len(SC.slash_menu()), 100)

    def test_each_report_command_shows_figures(self):
        for name in SR.REPORTS:
            with self.subTest(name):
                card = self.ask(name)
                self.assertTrue(any(p[0] == "table" and p[3] for p in card.parts), self.words(card))
                self.assertTrue(card.path.startswith(f"/t/{self.tid}/stats/r/"))

    def test_filters_stay_in_the_link(self):
        card = self.ask("battingstats", "ducks knockouts Delhi Dynamos all seasons")
        self.assertRegex(card.path, rf"^/t/{self.tid}/stats/r/ducks/all/knockouts/\d+$")
        self.assertEqual(f"/t/{self.tid}/stats/r/costlydrops", self.ask("stats", "costly drops").path)
        self.assertIn("No report", self.ask("bowlingstats", "zzz").title)

    def test_statsguru_understands_plain_words(self):
        for text, want in (("sixes powerplay", dict(kind="bat", sort="s6", phase="powerplay")), ("bowling economy death overs", dict(kind="bowl", sort="econ", phase="deathovers")),
                           ("runs chasing by team", dict(kind="bat", sort="r", innings="chasing", by="team")), ("all seasons wickets knockouts", dict(kind="bowl", sort="w", stage="knockouts", span="all")),
                           ("MUM PlayerA runs against Delhi Dynamos", dict(kind="bat", player="mumplayera", opponent="delhidynamos", sort="r")), ("catches", dict(kind="field", sort="ct")),
                           ("kind=bat by=bowling minb=12", dict(kind="bat", by="bowling", minb="12"))):
            with self.subTest(text):
                ask, left = SR.question(self.session, self.tour, text)
                self.assertEqual((want, []), (ask, left))
                G.parse(ask)
        self.assertIn("Not understood: flibble", self.ask("statsguru", "runs flibble").note)
        self.assertIn("can't be asked", self.ask("statsguru", "kind=zz").title)

    def test_dependency_in_words(self):
        known = [("r1", "Virat Kohli"), ("r2", "Jasprit Bumrah")]
        for text, want in (("chasing", "chases"), ("bats first", "first"), ("won the toss", "toss"), ("knockouts", "knockout"), ("Kohli under 20", "fails:r1:20"), ("Kohli 50+", "scores:r1:50"),
                           ("Bumrah 3 wickets", "takes:r2:3"), ("without Bumrah", "without:r2"), ("Kohli did not bat", "notbat:r1"), ("captain 50", "captain:50"), ("3 powerplay wickets", "early:3"),
                           ("total 180", "total:180"), ("concedes 150", "concedes:150"), ("purple", None), ("without Smith", None)):
            self.assertEqual(want, SR.condition(text, known), text)
        self.assertIn("With and without", self.words(self.ask("dependency", "Mumbai | bats first")))
        self.assertIn("isn't a condition", self.words(self.ask("dependency", "Mumbai | purple")))

    def test_comparing_teams_managers_and_players(self):
        self.assertIn("/versus/team/", self.ask("compare", "Mumbai Masters v Delhi Dynamos").path)
        self.assertIn("/versus/manager/", self.ask("compare", "chennai_mgr v delhi_mgr").path)
        self.assertIn("/stats/compare/", self.ask("compare", "MUM PlayerA v DEL PlayerA").path)
        self.assertIn("facing", self.words(self.ask("matchup", "MUM PlayerA v KOL PlayerG")))
        self.assertIn("full name", self.words(self.ask("matchup", "PlayerA v PlayerB")))

    def test_game_ids_on_the_match_cards(self):
        self.assertIn("Game #6", self.words(self.ask("results")))
        self.assertNotIn("Game #", self.words(self.ask("fixtures")))  # nothing has been created for it yet


class RealApplicationTests(BotCase):
    """Typed into the real application, with the read-only database session."""

    async def test_every_report_command_answers(self):
        for name, _what in SR.COMMANDS:
            with self.subTest(name):
                sent = await self.say(f"/{name}")
                self.assertTrue(sent)
                self.assertNotIn("couldn't be loaded", self.words(sent))

    async def test_figures_come_with_a_picture(self):
        for text in ("/battingstats", "/statsguru sixes powerplay", "/dependency Mumbai Masters | bats first", "/compare Mumbai Masters v Delhi Dynamos"):
            with self.subTest(text):
                sent = await self.say(text)
                self.assertTrue(self.pictured(sent), self.words(sent)[:300])

    async def test_names_shared_with_the_main_bot_are_left_to_it_in_a_group(self):
        for name in sorted(SR.SHARED):
            self.assertFalse(await self.say(f"/{name}", chat=GROUP), name)
            self.assertTrue(await self.say(f"/{name}@HQBot", chat=GROUP), name)
        self.assertTrue(await self.say("/battingstats", chat=GROUP))


if __name__ == "__main__":
    unittest.main()
