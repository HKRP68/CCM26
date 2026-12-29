"""Records of an innings, a partnership and a match, and what two players are compared on."""
import json
from pathlib import Path
import subprocess
import unittest
from types import SimpleNamespace

from test_stats_archive import ArchiveCase
import models
from handlers import stats_bot as H
from services.stats_hub import feats, versus, views


def line(name, team, r=None, b=0, s4=0, s6=0, out=True, w=None, rc=0, bb=0):
    return dict(name=name, team_name=team, batted=r is not None, bat_runs=r or 0, bat_balls=b, bat_fours=s4, bat_sixes=s6, bat_out=out,
                bowled=w is not None, bowl_wickets=w or 0, bowl_runs=rc, bowl_balls=bb)


def stand(names, team, r, b, wicket, closed=True, marks=None, complete=True):
    return dict(names=names, team=team, runs=r, balls=b, wicket=wicket, closed=closed, milestones=marks or {}, complete=complete)


class FeatTests(unittest.TestCase):
    def setUp(self):
        self.games = [
            feats.game(1, "Reds", "Blues", 150, 90, "Reds", "Reds won by 60 runs", [line("Ann", "Reds", 60, 30, 4, 5), line("Bob", "Blues", 20, 10, 1, 2, w=0, rc=55, bb=24), line("Cat", "Reds", w=3, rc=8, bb=24)],
                       [stand(["Ann", "Cat"], "Reds", 80, 40, 1, marks={"50": 22}), stand(["Ann", "Dee"], "Reds", 30, 20, 2, closed=False)], 5, 10),
            feats.game(2, "Blues", "Reds", 120, 121, "Reds", "Reds won by 7 wickets", [line("Ann", "Reds", 40, 40, 8, 0, out=False)], [stand(["Ann", "Cat"], "Reds", 61, 50, 1, marks={"50": 41})], 9, 3),
            feats.game(3, "Reds", "Blues", 100, 98, "Reds", "", [], [stand(["Ann", "Cat"], "Reds", 9, 5, 1), stand(["Bob", "Eve"], "Blues", 70, 30, 2, marks={"50": 20}, complete=False)], 10, 8),
            feats.game(4, "Reds", "Blues", 100, 100, "Blues", "Blues won the Super Over", [], [])]
        self.of = {b["key"]: b for b in feats.boards(self.games)}
        self.top = lambda key: [(r["rank"], r["name"], r["v"]) for r in self.of[key]["rows"]]

    def test_one_innings_and_one_spell(self):
        self.assertEqual([(1, "Ann", "200.0"), (2, "Ann", "100.0")], self.top("srinn"))     # Bob faced too few
        self.assertEqual("60 off 30", self.of["srinn"]["rows"][0]["note"])
        self.assertEqual([(1, "Ann", "8"), (2, "Ann", "4"), (3, "Bob", "1")], self.top("foursinn"))
        self.assertEqual([(1, "Cat", "2.00"), (2, "Bob", "13.75")], self.top("spell"))
        self.assertEqual((1, "Bob", "55"), self.top("costly")[0])

    def test_partnerships(self):
        self.assertEqual([(1, "Ann & Cat", "80"), (2, "Ann & Dee", "30")], self.top("bywicket"))
        self.assertEqual("2nd wicket, 30* off 20", self.of["bywicket"]["rows"][1]["note"])
        self.assertEqual([(1, "Ann & Cat", "150")], self.top("pairruns"))       # three times together; the unfinished record doesn't count
        self.assertEqual([(1, "Ann & Cat", "2")], self.top("pair50"))
        self.assertEqual([(1, "Ann & Cat", "22"), (2, "Ann & Cat", "41")], self.top("p50"))
        self.assertNotIn("p100", self.of)

    def test_teams(self):
        self.assertEqual([(1, "Blues", "90"), (2, "Reds", "100")], self.top("low"))
        self.assertEqual([(1, "Reds", "100"), (2, "Reds", "150")], self.top("defended"))
        self.assertEqual([(1, "Reds", "60"), (2, "Reds", "2")], self.top("bigruns"))
        self.assertEqual((1, "Reds", "2"), self.top("closeruns")[0])
        self.assertEqual([(1, "Reds", "7")], self.top("bigwkts"))
        self.assertEqual((1, "Blues v Reds", "241"), self.top("aggregate")[0])
        self.assertEqual([(1, "Reds", "5"), (2, "Blues", "2")], self.top("teamsixes"))
        self.assertEqual({"low", "bigruns"} & {b["key"] for b in feats.boards(self.games, skip=("low", "bigruns"))}, set())
        self.assertEqual([], feats.boards([]))

    def test_who_is_compared_on_what(self):
        for role, kind in (("Bowler", "bowl"), ("Batsman", "bat"), ("Wicket Keeper", "bat"), ("Wicketkeeper Batter", "bat"), ("All-rounder", "both"), ("Batting All-rounder", "both"), ("Bowling Allrounder", "both")):
            self.assertEqual(kind, feats.craft(role), role)
        self.assertEqual(["bowl", "bat", "both", "both"], [feats.craft(None, *x) for x in ((90, 2800), (900, 12), (500, 700), (0, 0))])
        self.assertEqual(["bowl", "bat", "both", "both", "both"], [feats.compared(*x) for x in (("bowl", "bowl"), ("bat", "bat"), ("both", "both"), ("bat", "bowl"), ("bowl", "both"))])


class PageTests(ArchiveCase):
    def by_role(self, word):
        return [p.name for p in self.session.query(models.Player).filter(models.Player.category == word).order_by(models.Player.id)]

    def test_a_league_compares_like_with_like(self):
        bowlers, batters, both = (self.by_role(w) for w in ("Bowler", "Batsman", "All-rounder"))
        names = set(self.read("versus", kind="players").json["names"])
        bowlers, batters, both = ([n for n in group if n in names] for group in (bowlers, batters, both))
        told = []
        for a, b, on in ((bowlers[0], bowlers[1], "bowl"), (batters[0], batters[1], "bat"), (both[0], both[1], "both"), (bowlers[0], batters[0], "both")):
            data = self.read("versus", kind="players", a=a, b=b).json
            self.assertEqual(on, data["on"], (a, b))
            told.append(data)
        page = subprocess.run(["node", str(Path(__file__).with_name("statshub_versus_ui_test.cjs"))], input=json.dumps(told), capture_output=True, text=True, timeout=60)
        self.assertIn("versus pages: ok 4", page.stdout, page.stderr)
        self.assertTrue({"w3", "w5", "bf", "bavg", "bsr", "wdp"} <= set(data["a"]))
        # Two cards of one name are no clear role by themselves: they agree, so it is known all the same.
        self.session.add(models.Player(name=bowlers[0], rating=70, category="Bowler", country="India", bat_hand="Right", bowl_hand="Right", bowl_style="Fast", bat_rating=1, bowl_rating=1, version="Icon"))
        self.session.commit()
        self.assertEqual("bowl", self.read("versus", kind="players", a=bowlers[0], b=bowlers[1]).json["on"])

    def test_a_tournament_compares_like_with_like(self):
        tour = self.session.get(models.Tournament, self.tour_id)
        rows = views.players(self.session, tour)["players"]
        self.assertEqual({"bat", "bowl", "both"}, {p["craft"] for p in rows})
        of = lambda kind: [p for p in rows if p["craft"] == kind]
        from services.stats_hub import guru as G
        for kind, titles in (("bowl", {"Bowling"}), ("bat", {"Batting"}), ("both", {"Batting", "Bowling", "Fielding"})):
            a, b = of(kind)[:2]
            told = versus.report(self.session, tour, "player", G._slug(a["name"]), G._slug(b["name"]))
            self.assertTrue({p["title"] for p in told["parts"] if p.get("better")} <= titles, told["parts"][0]["title"])
            card = str(vars(H.compare_card(self.session, tour, f"{a['name']} v {b['name']}")))
            self.assertEqual((kind != "bowl", kind != "bat"), ("Strike rate" in card, "Economy" in card))

    def test_the_record_book_has_them_and_the_front_page_the_best(self):
        book = self.read("records").json
        groups = dict((g, [k for k, _label in items]) for g, items in book["boards"])
        self.assertIn("Partnerships", groups)
        self.assertTrue({"partnership", "bywicket"} <= set(groups["Partnerships"]) and {"total", "aggregate"} <= set(groups["Teams"]))
        for group in groups.values():
            for key in group:
                data = self.read("records", key=key).json
                self.assertTrue(data["rows"] and data["key"] == key, key)
        first = {r["key"]: r for r in self.read("records", key="first").json["first"]}
        self.assertEqual(self.read("records", key="partnership").json["rows"][0]["v"], first["partnership"]["v"])
        self.assertTrue(first["partnership"]["m"] and first["partnership"]["level"] >= 1 and "Secret" not in json.dumps(first))
        self.assertEqual([], self.read("records", "1", key="first").json["first"])     # typed in by hand: nothing to show

    def test_a_tournaments_records_and_story(self):
        tour = self.session.get(models.Tournament, self.tour_id)
        data = self.client.get(f"/api/t/{self.tour_id}/players").json
        boards = {b["key"]: b for b in data["innings"]}
        self.assertEqual(["Batting", "Bowling", "Partnerships", "Teams"], list(dict.fromkeys(b["group"] for b in data["innings"])))
        self.assertEqual(len(boards), len(data["innings"]))
        self.assertEqual(str(boards["stands"]["rows"][0]["v"]), max((r["v"] for r in boards["bywicket"]["rows"]), key=int))
        self.assertEqual(list(range(1, len(boards["bywicket"]["rows"]) + 1)), [r["rank"] for r in boards["bywicket"]["rows"]])
        self.assertTrue(all(r["match"] for b in boards.values() if b["key"] not in ("pairruns", "pair50") for r in b["rows"]))
        story = next(s for s in self.client.get(f"/api/t/{self.tour_id}").json["stories"] if s["kind"] == "stand")
        self.assertIn(str(boards["stands"]["rows"][0]["v"]), story["value"])
        for asked in (H.leaders_card(self.session, tour, "partnership"), H.alltime_card(self.session, tour, "partnerships")):
            self.assertIn(" & ", str(vars(asked)))


if __name__ == "__main__":
    unittest.main()
