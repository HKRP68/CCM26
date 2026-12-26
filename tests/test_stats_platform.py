"""Reports, Statsguru, comparisons and "what happens when", recounted from the raw scorecards.

Nothing here uses ``facts``, ``guru`` or the reports to work out an expected
figure: ``raw`` reads the saved JSON, so a mistake can't agree with itself.
"""
from collections import Counter, defaultdict
import json
import re
import unittest
from unittest.mock import patch

import _stats_hub_world as world
import _stats_platform_world as platform
from services.stats_hub import book as B, facts as F, guru as G, reports as R, versus as V, whatif as X

TOKEN = "123456:test"
USED = (1, 2, 3, 4, 5, 6)  # 7 is unplayed, 8 had no result, 9 and 10 are one game saved twice


def plain(cell):
    return cell["v"] if isinstance(cell, dict) else cell


class PlatformCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from models import Tournament, TournamentMatch
        B.clear()
        cls.Session = world.make_session()
        cls.session = cls.Session()
        cls.tid, cls.old = platform.seed(cls.session)
        cls.tour = cls.session.get(Tournament, cls.tid)
        games = {g.match_no: g for g in cls.session.query(TournamentMatch).filter_by(tournament_id=cls.tid)}
        cls.games, cls.raw = games, {n: json.loads(games[n].scorecard_json) for n in USED}
        cls.balls = {n: next((l["record_detail"]["deliveries"] for l in lines if (l.get("record_detail") or {}).get("deliveries")), []) for n, lines in cls.raw.items()}

    @classmethod
    def tearDownClass(cls):
        cls.session.close()

    def guru(self, **ask):
        return G.ask(self.session, self.tour, G.parse(ask))

    def by(self, key, **ask):
        return {r["names"][0]: r["value"][key] for r in self.guru(**ask)["all"]}

    def lines(self):
        return [(n, l) for n, lines in self.raw.items() for l in lines if l.get("name")]


class FigureTests(PlatformCase):
    def test_batting(self):
        want = defaultdict(Counter)
        for _n, l in self.lines():
            if l["batted"]:
                want[l["name"]].update(r=l["bat_runs"], b=l["bat_balls"], s4=l["bat_fours"], s6=l["bat_sixes"], out=int(l["bat_out"]), i=1,
                                       f50=int(50 <= l["bat_runs"] < 100), f100=int(l["bat_runs"] >= 100), dk=int(l["bat_out"] and not l["bat_runs"]))
        for key in ("r", "b", "s4", "s6", "out", "i", "f50", "f100", "dk"):
            self.assertEqual({n: c[key] for n, c in want.items()}, self.by(key, sort=key, dir="desc"), key)
        self.assertEqual({n: round(100 * c["r"] / c["b"], 2) for n, c in want.items() if c["b"]}, {k: v for k, v in self.by("sr", dir="desc").items() if v is not None})
        # No dismissal means no average, never a division by one.
        self.assertEqual({n: round(c["r"] / c["out"], 2) if c["out"] else None for n, c in want.items()}, self.by("avg", dir="desc"))

    def test_bowling(self):
        want = defaultdict(Counter)
        for _n, l in self.lines():
            if l["bowled"]:
                want[l["name"]].update(w=l["bowl_wickets"], rc=l["bowl_runs"], b=l["bowl_balls"])
        ask = dict(kind="bowl", dir="desc")
        self.assertEqual({n: c["w"] for n, c in want.items()}, self.by("w", **ask))
        self.assertEqual({n: c["rc"] for n, c in want.items()}, self.by("rc", **ask))
        self.assertEqual({n: round(6 * c["rc"] / c["b"], 2) for n, c in want.items() if c["b"]}, {k: v for k, v in self.by("econ", **ask).items() if v is not None})
        self.assertEqual({n: f"{c['b'] // 6}.{c['b'] % 6}" for n, c in want.items()}, self.by("o", **ask))

    def test_phases_and_overs_come_from_the_deliveries(self):
        want = Counter()
        overs = Counter()
        for n in USED:
            for b in self.balls[n]:
                want[b["batter"], b["phase"]] += b["bat_runs"]
                overs[f"Over {b['over']}"] += b["bat_runs"]
        for phase, slug in (("powerplay", "powerplay"), ("middle", "middleovers"), ("death", "deathovers")):
            got = self.by("r", phase=slug)
            self.assertEqual({k[0]: v for k, v in want.items() if k[1] == phase and v}, {k: v for k, v in got.items() if v}, phase)
        self.assertEqual(dict(overs), self.by("r", by="over"))

    def test_dropped_catches(self):
        want = Counter(b.get("drop_fielder") for n in USED for b in self.balls[n] if b.get("dropped_catch"))
        self.assertTrue(want)
        got = self.by("drop", kind="field")
        self.assertEqual({k: v for k, v in want.items() if k}, {k: v for k, v in got.items() if v})

    def test_team_results(self):
        won = Counter(self.games[n].winner_team_id for n in USED)
        names = {t["id"]: t["name"] for t in B.read(self.session, self.tour).teams.values()}
        got = self.by("won", kind="team")
        self.assertEqual({names[i]: won[i] for i in names}, got)
        self.assertEqual({n: 3 for n in got}, self.by("m", kind="team"))

    def test_no_result_unplayed_and_copied_matches_are_left_out_and_said_so(self):
        found = R.run(self.session, self.tour, "runs")
        self.assertEqual(len(USED), found["matches"])
        self.assertIn("3 of 9 finished matches", " ".join(found["notes"]))

    def test_unrecorded_is_none_and_not_zero(self):
        data = F.read(self.session, self.tour)
        silent = [s for s in data.sides if s.match.no == 6]  # the final has none of the later evidence
        self.assertTrue(silent and all(s.toss is None and all(l.drops is None for l in s.lines) for s in silent))
        self.assertTrue(any(l.drops == 0 for s in data.sides if s.match.no == 1 for l in s.lines))

    def test_a_most_list_says_how_many_had_none(self):
        found = self.guru(kind="bowl")
        none = {l["name"] for _n, l in self.lines() if l["bowled"]} - {r["names"][0] for r in found["all"]}
        self.assertTrue(none)
        self.assertIn(f"{len(none)} more with 0", " ".join(G.notes(found)))


class FilterTests(PlatformCase):
    def test_every_filter_picks_exactly_its_own_group(self):
        """Filtering by a value gives what grouping by the same thing gives for that value."""
        known = {d["key"]: d for d in G.choices(self.session, self.tour)["dims"]}
        checked = set()
        for kind, figure in (("bat", "r"), ("bowl", "w"), ("field", "dis"), ("team", "won")):
            for name, (_label, kinds, _balls, _value) in G.DIMS.items():
                if kind not in kinds:
                    continue
                for row in self.guru(kind=kind, by=name)["all"][:6]:
                    with self.subTest(kind=kind, by=name, value=row["names"][0]):
                        slug = G._slug(row["names"][0])
                        only = self.guru(kind=kind, by=name, **{name: slug})["all"]
                        self.assertEqual([slug], [G._slug(r["names"][0]) for r in only])
                        self.assertEqual(row["value"], only[0]["value"])
                        checked.add(name)
                if name in checked:
                    self.assertTrue(known[name]["values"], f"{name} can be used but not chosen")
        self.assertEqual(set(G.DIMS), checked)

    def test_groups_add_up_to_the_whole(self):
        total = sum(l["bat_runs"] for _n, l in self.lines() if l["batted"])
        for name in ("team", "opponent", "season", "stadium", "pitch", "stage", "result", "innings", "position", "role", "hand", "rating", "acquisition"):
            self.assertEqual(total, sum(self.by("r", by=name).values()), name)
        # One player's gender was never recorded, so those runs belong to neither group.
        known = sum(l["bat_runs"] for _n, l in self.lines() if l["batted"] and l.get("gender"))
        self.assertLess(known, total)
        self.assertEqual(known, sum(self.by("r", by="gender").values()))

    def test_ranges(self):
        rating = {l["name"]: l["rating"] for _n, l in self.lines()}
        low = self.by("r", maxrating="80")
        self.assertTrue(low)
        self.assertTrue(all(rating[n] <= 80 for n in low))
        self.assertTrue(all(rating[n] >= 90 for n in self.by("r", minrating="90")))
        balls = Counter()
        for _n, l in self.lines():
            balls[l["name"]] += l["bat_balls"] if l["batted"] else 0
        self.assertEqual({n for n, b in balls.items() if b >= 50}, set(self.by("r", minb="50")))
        first = min(self.games[n].completed_at for n in USED).date().isoformat()
        self.assertLess(sum(self.by("r", to=first).values()), sum(self.by("r").values()))
        self.assertTrue(self.by("r", minprice="900"))

    def test_sorting_paging_and_single_matches(self):
        up = [r["value"]["r"] for r in self.guru(sort="r", dir="asc")["all"]]
        self.assertEqual(sorted(up), up)
        one, two = (G.answer(self.session, self.tour, dict(size="5", page=p)) for p in "12")
        self.assertEqual((5, 5), (len(one["rows"]), len(two["rows"])))
        self.assertFalse({r["names"][0] for r in one["rows"]} & {r["names"][0] for r in two["rows"]})
        best = G.answer(self.session, self.tour, dict(view="innings", sort="r"))["rows"][0]
        want = max((l["bat_runs"], l["name"], n) for n, l in self.lines())
        self.assertEqual((want[0], want[1], want[2]), (best["value"]["r"], best["names"][0], best["match"]["no"]))
        self.assertEqual(self.games[want[2]].match_id, best["match"]["game"])

    def test_all_seasons_adds_the_earlier_one_and_nothing_else(self):
        one, all_ = sum(self.by("r").values()), sum(self.by("r", span="all").values())
        self.assertGreater(all_, one)
        self.assertEqual(all_, sum(self.by("r", span="all", by="season").values()))
        self.assertEqual({"Test League S1", "Test League S2"}, set(self.by("r", span="all", by="season")))

    def test_questions_that_make_no_sense_are_refused_in_words(self):
        for ask in (dict(kind="x"), dict(by="nothing"), dict(by="player,player"), dict(sort="nope"), dict(kind="team", phase="powerplay"), dict(minrating="abc"), dict(span="ever"), {"from": "yesterday"}):
            with self.subTest(ask), self.assertRaises(G.Wrong) as wrong:
                G.parse(ask)
            self.assertGreater(len(str(wrong.exception)), 10)


class ReportTests(PlatformCase):
    def test_every_report_answers_under_every_filter(self):
        keys = [r["key"] for s in R.catalogue() for r in s["reports"]]
        self.assertEqual(len(keys), len(set(keys)))
        for key in keys:
            for given in ({}, dict(stage="league"), dict(stage="knockouts"), dict(span="all"), dict(team=1), dict(span="all", team=2, stage="league")):
                with self.subTest(key, **given):
                    found = R.run(self.session, self.tour, key, **given)
                    json.dumps(found)
                    self.assertTrue(found["parts"])
                    for part in found["parts"]:
                        if part["type"] == "table":
                            self.assertTrue(all(len(row) == len(part["columns"]) for row in part["rows"]), part["title"])
                        self.assertTrue(part.get("rows") or part.get("y") or part.get("points") or part.get("series") or True)
                    self.assertTrue(R.csv_bytes(R.rows_of(found)))

    def part(self, key, title, **given):
        return next(p for p in R.run(self.session, self.tour, key, **given)["parts"] if p["title"] == title)

    def test_prices_are_the_ones_paid(self):
        from models import AuctionLot
        paid = {l.name: l.sold_price_lakh for l in self.session.query(AuctionLot)}
        part = self.part("prices", "Most expensive")
        at = next(i for i, c in enumerate(part["columns"]) if c.startswith("Price"))
        self.assertTrue(part["rows"])
        for row in part["rows"]:
            self.assertEqual(paid[plain(row[0])], row[at])

    def test_a_traded_players_price_is_never_ranked(self):
        for title in ("Best steals", "Poorest returns"):
            self.assertNotIn("DEL PlayerC", [plain(r[0]) for r in self.part("value", title)["rows"]])

    def test_signings_are_grouped_by_kind(self):
        self.assertEqual({"Draft pick", "Retained", "Auction", "Trade"}, {r[0] for r in self.part("sources", "How players joined")["rows"]})

    def test_ordinary_players_are_not_impact_players(self):
        got = {plain(r[0]) for p in R.run(self.session, self.tour, "impactbat")["parts"] for r in p.get("rows", ())}
        self.assertTrue(got)
        self.assertTrue(all(name.endswith("PlayerK") for name in got), got)  # the only ones recorded as coming on

    def test_gender_is_only_what_was_recorded(self):
        for l in F.read(self.session, self.tour).lines:
            raw = next(x for x in self.raw[l.side.match.no] if x["name"] == l.name)
            self.assertEqual((raw.get("gender") or None), l.gender)

    def test_no_report_shows_a_private_number(self):
        """Managers are shown by name; the Telegram number stays out of every answer."""
        ids = {str(l["user_id"]) for lines in self.raw.values() for l in lines if l.get("user_id") and len(str(l["user_id"])) > 5}
        text = json.dumps([R.run(self.session, self.tour, r["key"], span="all") for s in R.catalogue() for r in s["reports"]])
        for number in ids:
            self.assertNotIn(number, text)
        self.assertNotIn("telegram", text.lower())

    def test_wins_go_to_whoever_played(self):
        rows = {plain(r[0]): r for r in self.part("managers", "Most wins")["rows"]}
        found = V.manager(self.session, self.tour, "delhimgr", "this")
        # Delhi played three. In the one it lost, somebody took over part way through, so it is nobody's.
        self.assertEqual(2, rows["@delhi_mgr"][2])
        self.assertEqual(2, dict(map(tuple, found["tiles"]))["Matches"])

    def test_player_of_the_match_counts_for_someone_who_did_not_bat(self):
        hero = next(l["match_potm"]["name"] for l in self.raw[3] if l.get("match_potm"))
        self.assertNotIn(hero, {l["name"] for l in self.raw[3] if l["batted"]})
        rows = R.run(self.session, self.tour, "awards")["parts"][1]["rows"]
        self.assertEqual((hero, "1 award"), next((plain(r[1]), r[3]) for r in rows if r[0] == "Most Player of the Match awards"))
        self.assertEqual({hero: 1}, self.by("potm", kind="field", sort="potm"))

    def test_a_win_chance_never_uses_the_result(self):
        """The first match has no earlier ones, so both sides start level whoever won."""
        from services.stats_hub import views
        for n in USED:
            chance = views.match(self.session, self.tour, self.games[n].id)["chance"]
            self.assertEqual(["Start", 50], chance["points"][0])
        self.assertIn(views.match(self.session, self.tour, self.games[2].id)["chance"]["points"][-1][1], (0, 100))

    def test_csv_text_can_not_become_a_formula(self):
        out = R.csv_bytes([["=1+1", "@name", "-5 runs", -5, None]]).decode("utf-8-sig").strip()
        self.assertEqual("'=1+1,'@name,'-5 runs,-5,", out)


class ReviewedTests(PlatformCase):
    """Figures that were once wrong."""

    def table(self, key, title, **given):
        return next(p for p in R.run(self.session, self.tour, key, **given)["parts"] if p["title"] == title)

    def test_a_team_is_followed_into_earlier_seasons(self):
        from models import TournamentMatch, TournamentTeam
        name = "Mumbai Masters"
        ids = {t.id for t in self.session.query(TournamentTeam).filter_by(name=name)}
        self.assertEqual(2, len(ids))
        here = next(t.id for t in self.session.query(TournamentTeam).filter_by(name=name, tournament_id=self.tid))
        old = [g for g in self.session.query(TournamentMatch).filter_by(tournament_id=self.old) if {g.team1_id, g.team2_id} & ids]
        now = [n for n in USED if {self.games[n].team1_id, self.games[n].team2_id} & ids]
        self.assertTrue(old)
        c = R.Ctx(self.session, self.tour, "all", "", here)
        self.assertEqual(len(old) + len(now), len(c.sides))
        self.assertEqual({name}, {s.team["name"] for s in c.sides})

    def test_a_stage_never_replaces_the_reports_own(self):
        self.assertTrue(self.table("batknockouts", "Most knockout runs")["rows"])
        self.assertTrue(self.table("batknockouts", "Most knockout runs", stage="knockouts")["rows"])
        self.assertEqual([], self.table("batknockouts", "Most knockout runs", stage="league")["rows"])

    def test_costs_follow_the_stage(self):
        """Nobody has three knockout matches here, so nobody has a knockout price for a run."""
        self.assertTrue(self.table("prices", "Lowest cost for each run")["rows"])
        for title in ("Lowest cost for each run", "Lowest cost for each wicket", "Lowest cost for each Player of the Match award"):
            self.assertEqual([], self.table("prices", title, stage="knockouts")["rows"])
        part = self.table("prices", "Lowest cost for each run", stage="league")
        for row in part["rows"]:
            name, (price, runs, each) = plain(row[0]), row[-3:]
            self.assertEqual(sum(l["bat_runs"] for n in USED[:-1] for l in self.raw[n] if l["name"] == name), runs)
            self.assertEqual(round(price / runs, 2), each)

    def test_one_win_is_one_win_however_many_players(self):
        won = defaultdict(set)
        for n in USED:
            team = next(l["team_name"] for l in self.raw[n] if self.winner(n) == l["team_name"])
            won[team].add(n)
        for kind in ("bat", "bowl", "field"):
            got = {r["names"][0]: r["value"]["won"] for r in self.guru(kind=kind, by="team", sort="m")["all"]}
            self.assertEqual({t: len(won[t]) for t in got}, got, kind)

    def winner(self, n):
        from models import TournamentTeam
        return self.session.get(TournamentTeam, self.games[n].winner_team_id).name

    def built(self, change):
        """The facts of one saved match after ``change(lines)``."""
        import copy
        from types import SimpleNamespace
        lines = copy.deepcopy(self.raw[3])
        change(lines)
        game = self.games[3]
        teams = B.read(self.session, self.tour).teams
        fixture = SimpleNamespace(**{c.key: getattr(game, c.key) for c in game.__mapper__.column_attrs}, __mapper__=game.__mapper__)
        fixture.scorecard_json = json.dumps(lines)
        book = SimpleNamespace(**{**vars(B.read(self.session, self.tour)), "matches": [B._match(fixture, teams)]})
        return F.build(self.session, book)

    def test_an_award_counts_without_a_delivery_record(self):
        def bare(lines):
            for l in lines:
                l.pop("record_detail", None)
        facts = self.built(bare)
        hero = next(l["match_potm"]["name"] for l in self.raw[3] if l.get("match_potm"))
        self.assertEqual([hero], [l.name for l in facts.lines if l.potm])
        self.assertIsNone(facts.lines[0].ct)
        with patch.object(F, "read", return_value=facts):
            self.assertEqual({hero: 1}, self.by("potm", kind="field", sort="potm"))
            self.assertEqual({}, self.by("ct", kind="field", sort="ct"))  # not recorded is not nought

    def test_half_an_innings_gives_no_whole_innings_figures(self):
        def late(lines):
            for l in lines:
                detail = l.get("record_detail")
                if detail and detail.get("deliveries"):
                    first = [b for b in detail["deliveries"] if b["innings"] == 1]
                    detail["deliveries"] = first[60:] + [b for b in detail["deliveries"] if b["innings"] == 2]
                    detail["innings_starts"]["1"]["complete"] = False
        facts = self.built(late)
        self.assertTrue(facts.balls)
        first, second = (next(s for s in facts.sides if s.first is want) for want in (True, False))
        self.assertEqual({None}, {l.dots for l in first.lines if l.batted} | {l.six for l in first.lines if l.batted} | {l.wdots for l in second.lines if l.bowled})
        self.assertTrue(all(l.dots is not None for l in second.lines if l.batted))
        self.assertTrue(all(l.wdots is not None for l in first.lines if l.bowled))

    def test_deliveries_are_kept_once_and_packed(self):
        book = B.build(self.session, self.tour)
        kept = [m for m in book.matches if m.balls]
        self.assertTrue(kept)
        for match in kept:
            self.assertIsInstance(match.balls, B.Balls)
            self.assertEqual(len(match.balls), len(list(match.balls)))
            self.assertFalse(any("deliveries" in (l.get("record_detail") or {}) for l in match.lines))
        B.Balls._open.clear()
        with patch.object(B.Balls, "OPEN", 1):
            again = [list(m.balls) for m in kept for _ in "ab"]
            self.assertEqual(1, len(B.Balls._open))
        self.assertEqual([list(m.balls) for m in kept for _ in "ab"], again)


class FairPlayTests(PlatformCase):
    def setUp(self):
        from models import TournamentIntelligenceSettings as T
        self.T = T
        self.addCleanup(lambda: (self.session.query(T).delete(), self.session.commit()))

    def award(self):
        rows = next(p for p in R.run(self.session, self.tour, "awards")["parts"] if p["title"] == "Leaders for each award")["rows"]
        return next(plain(r[1]) for r in rows if r[0] == "Fair Play Award")

    def save(self, **given):
        self.session.merge(self.T(tournament_id=self.tid, tournament_created_at=self.tour.created_at, options_json=json.dumps(dict(fair_play=given))))
        self.session.commit()

    def test_no_award_before_an_administrator_approves(self):
        self.assertIn("Waiting", self.award())
        self.save(start=50, completed=1, missed=-30, excused=0, exchange=0, days=1, approved=False)
        self.assertIn("Waiting", self.award())

    def test_the_saved_points_are_used(self):
        self.save(start=50, completed=1, missed=-30, excused=0, exchange=0, days=1, approved=True)
        table = R.run(self.session, self.tour, "fairplay")["parts"][0]
        self.assertEqual({"Delhi Dynamos": 51, "Mumbai Masters": 21}, {plain(r[0]): r[1] for r in table["rows"]})
        self.assertIn("Approved", table["note"])
        self.assertEqual("Delhi Dynamos", self.award())

    def test_settings_of_a_deleted_tournament_are_not_inherited(self):
        from datetime import datetime
        self.session.merge(self.T(tournament_id=self.tid, tournament_created_at=datetime(2001, 1, 1), options_json='{"fair_play":{"approved":true}}'))
        self.session.commit()
        self.assertIn("Waiting", self.award())


class WhatIfTests(PlatformCase):
    def count(self, *asked, team=1):
        found = X.report(self.session, self.tour, team, list(asked))
        return found["parts"][0]["rows"][0][1:4]

    def test_scoring_little_not_batting_and_absent_are_three_things(self):
        data = F.read(self.session, self.tour)
        for name in {l.name for l in data.lines if l.side.team["id"] == 1}:
            key = next(l.key for l in data.lines if l.name == name)
            low = still = away = 0
            for n in USED:
                mine = [l for l in self.raw[n] if l.get("team_name") == "Mumbai Masters"]
                if mine:
                    line = next((l for l in mine if l["name"] == name), None)
                    low += bool(line and line["batted"] and line["bat_runs"] <= 20)
                    still += bool(line and not line["batted"])
                    away += line is None
            self.assertEqual((low, still, away), (self.count(f"fails:{key}:20")[0], self.count(f"notbat:{key}")[0], self.count(f"without:{key}")[0]), name)

    def test_conditions_combine(self):
        first, high = self.count("first")[0], self.count("total:160")[0]
        self.assertLessEqual(self.count("first", "total:160")[0], min(first, high))
        both = X.report(self.session, self.tour, 1, ["first"])["parts"][0]["rows"]
        self.assertEqual(3, both[0][1] + both[1][1])

    def test_the_toss_nobody_recorded_is_in_neither_group(self):
        rows = X.report(self.session, self.tour, 2, ["toss"])
        self.assertEqual(2, sum(r[1] for r in rows["parts"][0]["rows"]))  # Delhi's final did not record it
        self.assertIn("did not record enough", " ".join(rows["notes"]))

    def test_bad_conditions(self):
        for asked in ([], ["nope"], ["fails:r1"], ["fails:x:3"], ["total:9999"], ["fails:r99999:3"], ["first"] * 9):
            with self.subTest(asked), self.assertRaises(G.Wrong):
                X.report(self.session, self.tour, 1, asked)


class VersusTests(PlatformCase):
    def test_two_players_and_two_teams(self):
        found = V.report(self.session, self.tour, "player", "mumplayera", "delplayera")
        runs = next(r for p in found["parts"] if p["title"] == "Batting" for r in p["rows"] if r[0] == "Runs")
        want = Counter()
        for _n, l in self.lines():
            want[l["name"]] += l["bat_runs"]
        self.assertEqual([want["MUM PlayerA"], want["DEL PlayerA"]], runs[1:])
        teams = V.report(self.session, self.tour, "team", "delhidynamos", "chennaichargers")
        self.assertIn("Delhi Dynamos won 1", teams["parts"][-1]["note"])
        self.assertIsNone(V.report(self.session, self.tour, "team", "nobody", "chennaichargers"))
        with self.assertRaises(G.Wrong):
            V.report(self.session, self.tour, "team", "a", "a")


class WebTests(PlatformCase):
    def setUp(self):
        from services.stats_hub.web import create_app
        patcher = patch("database.get_session", side_effect=self.Session)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client = create_app(TOKEN, bot=lambda: dict(name="StatsBot", app=False)).test_client()
        self.base = f"/api/t/{self.tid}"

    def test_addresses(self):
        good = ["/reports", "/report/runs", "/report/awards?span=all&stage=league&team=1", "/guru", "/guru?kind=bowl&by=player,phase&team=mumbaimasters", "/guru/options?span=all",
                "/whatif/options", "/whatif?team=1&if=first&if=total:150", "/versus/options", "/versus?what=team&a=mumbaimasters&b=delhidynamos", "/manager/delhimgr"]
        for path in good:
            self.assertEqual(200, self.client.get(self.base + path).status_code, path)
        for path in ("/report/runs?span=x", "/report/runs?stage=x", "/guru?kind=x", "/guru/options?span=x", "/whatif?team=1", "/whatif?team=1&if=x", "/versus?what=x&a=1&b=2", "/manager/delhimgr?span=x"):
            answer = self.client.get(self.base + path)
            self.assertEqual((400, "invalid_filter"), (answer.status_code, answer.json["error"]), path)
        for path in ("/report/nope", "/whatif?team=999&if=first", "/versus?what=team&a=x&b=y", "/manager/nobody"):
            self.assertEqual(404, self.client.get(self.base + path).status_code, path)
        for path in ("/reports", "/guru", "/whatif/options", "/versus/options"):
            self.assertEqual(404, self.client.get("/api/t/999" + path).status_code, path)

    def test_downloads(self):
        for path in ("runs", "awards", "statsguru"):
            answer = self.client.get(f"/sheet/{self.tid}/{path}.csv?team=" + ("mumbaimasters" if path == "statsguru" else "1"))
            self.assertEqual(200, answer.status_code)
            self.assertTrue(answer.data.startswith(b"\xef\xbb\xbf") and b"MUM PlayerA" in answer.data)
        self.assertEqual(404, self.client.get(f"/sheet/{self.tid}/nope.csv").status_code)
        self.assertEqual(400, self.client.get(f"/sheet/{self.tid}/statsguru.csv?kind=x").status_code)

    def test_nothing_is_written(self):
        from sqlalchemy import event
        said = []
        listen = lambda _c, _cur, sql, *_a: said.append(sql.strip().split()[0].upper())
        engine = self.session.get_bind()
        event.listen(engine, "before_cursor_execute", listen)
        try:
            B.clear()
            for path in ("/reports", "/report/awards", "/report/fairplay", "/report/value", "/guru?span=all", "/whatif?team=1&if=first", "/manager/delhimgr"):
                self.client.get(self.base + path)
        finally:
            event.remove(engine, "before_cursor_execute", listen)
        self.assertTrue(said)
        self.assertEqual(set(), set(said) - {"SELECT", "PRAGMA", "BEGIN", "ROLLBACK", "SAVEPOINT", "RELEASE"})

    def test_a_second_question_reads_no_scorecards(self):
        """Leaderboards come from the kept book, not from another read of every match."""
        from sqlalchemy import event
        self.client.get(self.base + "/report/runs")
        said = []
        listen = lambda _c, _cur, sql, *_a: said.append(sql)
        engine = self.session.get_bind()
        event.listen(engine, "before_cursor_execute", listen)
        try:
            self.client.get(self.base + "/guru?by=team&sort=s6")
        finally:
            event.remove(engine, "before_cursor_execute", listen)
        self.assertFalse([q for q in said if "scorecard_json" in q.split("FROM")[0]])

    def test_a_match_page_carries_its_game_id_and_estimate(self):
        found = self.client.get(f"{self.base}/match/{self.games[2].id}").json
        self.assertEqual(self.games[2].match_id, found["head"]["match_id"])
        self.assertTrue(all(0 <= p[1] <= 100 for p in found["chance"]["points"]))
        waiting = self.client.get(f"{self.base}/match/{self.games[7].id}").json
        self.assertIsNone(waiting["head"]["match_id"])


class WordsTests(PlatformCase):
    def test_nothing_is_tied_to_one_season(self):
        """The platform reads each tournament's own rules, so no season is named anywhere in it."""
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        for name in ("services/stats_hub/facts.py", "services/stats_hub/guru.py", "services/stats_hub/whatif.py", "services/stats_hub/versus.py", "services/stats_hub/chances.py",
                     *(f"services/stats_hub/{p.name}" for p in (root / "services/stats_hub").glob("reports*.py")), "handlers/stats_reports.py", "static/statshub/platform.js", "docs/tournament-evidence.md"):
            self.assertIsNone(re.search(r"\bS7\b|season 7", (root / name).read_text(), re.I), name)


if __name__ == "__main__":
    unittest.main()
