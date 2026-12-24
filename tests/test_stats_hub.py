"""Stats HQ's figures, web addresses and what must never leave the database."""
import gzip
import hashlib
import hmac
import json
import os
import re
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode

os.environ.setdefault("BOT_TOKEN", "1:x")
os.environ.setdefault("DATABASE_URL", "sqlite://")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _stats_hub_world as world

TOKEN = "123456:" + "a" * 35


def signed(user_id, token=TOKEN):
    data = {"auth_date": str(int(time.time())), "user": json.dumps({"id": user_id, "first_name": "A"})}
    key = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    text = "\n".join(f"{k}={data[k]}" for k in sorted(data))
    return urlencode({**data, "hash": hmac.new(key, text.encode(), hashlib.sha256).hexdigest()})


class HubCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from services.stats_hub import book, media, records
        for module in (book, media, records):
            module.clear()
        cls.Session = world.make_session()
        session = cls.Session()
        cls.tid, cls.draft = world.seed(session)
        session.close()

    def setUp(self):
        self.session = self.Session()
        self.addCleanup(self.session.close)
        from models import Tournament
        self.tour = self.session.get(Tournament, self.tid)


class FigureTests(HubCase):
    def test_every_figure_equals_the_bots_own_lists(self):
        from services import tournament_service as TS
        from services.stats_hub import book
        lists = TS.stat_leaders(self.session, self.tid, limit=500)
        mine = {(p["name"], p["team"]): p for p in book.read(self.session, self.tour).players.values()}
        checked = 0
        for name, key, field in (("most_runs", "r", "bat_runs"), ("most_wickets", "w", "bowl_wickets"), ("most_sixes", "s6", "bat_sixes"),
                                 ("most_fours", "s4", "bat_fours"), ("most_fifties", "f50", "fifties"), ("most_hundreds", "f100", "hundreds"),
                                 ("mvp", "mvp", "points")):
            for row in lists[name]:
                checked += 1
                self.assertAlmostEqual(getattr(row, field) or 0, mine[row.name, row.team_name][key], 2, (name, row.name))
        for name, key in (("best_strike_rate", "sr"), ("best_economy", "econ"), ("top_average", "avg")):
            for row, value in lists[name]:
                checked += 1
                self.assertAlmostEqual(value, mine[row.name, row.team_name][key], 1, (name, row.name))
        self.assertGreater(checked, 150)

    def test_leader_order_matches_the_bot(self):
        from handlers.stats_bot import _ranked
        from services import tournament_service as TS
        from services.stats_hub import book
        lists, mine = TS.stat_leaders(self.session, self.tid, limit=5), book.read(self.session, self.tour)
        for name, key in (("most_runs", "r"), ("most_wickets", "w"), ("mvp", "mvp")):
            field = {"r": "bat_runs", "w": "bowl_wickets", "mvp": "points"}[key]
            self.assertEqual([round(getattr(r, field), 1) for r in lists[name]], [round(p[key], 1) for p in _ranked(mine, key)[1][:5]])
        self.assertEqual([r.name for r, _v in lists["best_economy"]][0], _ranked(mine, "econ")[1][0]["name"])

    def test_overs_add_up_to_the_score(self):
        from services.stats_hub import book, views
        seen = 0
        for m in book.read(self.session, self.tour).matches:
            data = views.match(self.session, self.tour, m.id)
            for inn, score in zip((data["progress"] or {}).get("innings", []), (data["head"]["s1"], data["head"]["s2"])):
                seen += 1
                self.assertEqual((score["r"], score["w"]), (inn["overs"][-1]["t"], inn["overs"][-1]["wt"]))
                self.assertEqual(score["r"], sum(o["r"] for o in inn["overs"]))
                self.assertEqual(score["r"], sum(s["r"] for s in inn["stands"]))
        self.assertGreater(seen, 6)

    def test_race_ends_on_the_real_table(self):
        from services.stats_hub import views
        data = views.overview(self.session, self.tour)
        last = {t["id"]: (t["places"][-1]["pos"], t["places"][-1]["pts"], round(t["places"][-1]["nrr"], 3)) for t in data["race"]["teams"]}
        self.assertEqual({r["team_id"]: (r["pos"], r["points"], round(r["nrr"], 3)) for r in data["table"]}, last)

    def test_a_book_outlives_the_session_that_built_it(self):
        from models import Tournament
        from services.stats_hub import book, views
        book.clear()
        first = self.Session()
        views.overview(first, first.get(Tournament, self.tid))
        first.rollback()
        first.close()
        self.assertTrue(views.overview(self.session, self.tour)["race"]["teams"])


class WebTests(HubCase):
    def setUp(self):
        super().setUp()
        from services.stats_hub.web import create_app
        patcher = patch("database.get_session", side_effect=self.Session)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client = create_app(TOKEN, bot=lambda: dict(name="StatsBot", app=False)).test_client()

    def paths(self):
        base = f"/api/t/{self.tid}"
        view = self.client.get(base).json
        key = self.client.get(base + "/players").json["players"][0]["key"]
        two = [t["id"] for t in view["teams"][:2]]
        return ["/api/home", "/api/live", "/api/search?q=player", "/api/records", "/api/records?scope=challenge", "/api/news/1", base, base + "/players",
                f"{base}/player/{key}", f"{base}/team/{two[0]}", f"{base}/rivalry?a={two[0]}&b={two[1]}", base + "/media", base + "/guide",
                *(f"{base}/match/{f['id']}" for f in view["fixtures"])]

    def test_every_screen_answers(self):
        for path in self.paths():
            self.assertEqual(200, self.client.get(path).status_code, path)

    def test_nothing_private_leaves(self):
        text = "\n".join(self.client.get(p).get_data(as_text=True) for p in self.paths())
        for hidden in ("70010", "-100555", world.SECRET, "Hidden Draft Cup", "owner_tg_id", "chat_id", "user_id", "Waiting"):
            self.assertNotIn(hidden, text)
        self.assertIn("Published headline", text)

    def test_drafts_and_unsent_work_are_not_found(self):
        from models import TournamentTeam
        for path in (f"/api/t/{self.draft}", f"/api/t/{self.draft}/players", f"/api/t/{self.draft}/media", f"/media/xi/{self.draft}", "/api/news/2",
                     "/media/post/2", "/api/t/999", f"/api/t/{self.tid}/match/999", f"/api/t/{self.tid}/team/999", f"/api/t/{self.tid}/player/zzz"):
            self.assertEqual(404, self.client.get(path).status_code, path)
        self.assertEqual(200, self.client.get("/media/post/1").status_code)
        self.assertEqual(4, self.session.query(TournamentTeam).count())

    def test_it_only_reads(self):
        for path in ("/", "/api/home", f"/api/t/{self.tid}", "/api/me"):
            for send in (self.client.post, self.client.put, self.client.delete):
                self.assertEqual(405, send(path).status_code, path)

    def test_your_teams_need_telegrams_signature(self):
        ask = lambda raw: self.client.get("/api/me", headers={"Authorization": "tma " + raw}).json["teams"]
        self.assertEqual(["Mumbai Masters"], [t["name"] for t in ask(signed(700100))])
        self.assertEqual([], ask(signed(700100, "999999:" + "b" * 35)))
        self.assertEqual([], ask(signed(700100).replace("700100", "700101")))
        self.assertEqual([], self.client.get("/api/me").json["teams"])
        self.assertIn("no-store", self.client.get("/api/me", headers={"Authorization": "tma " + signed(700100)}).headers["Cache-Control"])

    def test_page_headers_and_files(self):
        page = self.client.get("/")
        self.assertIn("https://web.telegram.org", page.headers["Content-Security-Policy"])
        self.assertNotIn("X-Frame-Options", page.headers)
        self.assertNotIn("{{", page.text)
        files = re.findall(r'(?:src|href)="(/assets/[^"]+)"', page.text)
        self.assertIn("all.js", " ".join(files))
        together = self.client.get("/assets/all.js", headers={"Accept-Encoding": "gzip"})
        self.assertEqual("gzip", together.headers["Content-Encoding"])
        script = gzip.decompress(together.data).decode()
        for path in FrontEndTests.ROOT.glob("*.js"):
            self.assertIn(path.read_text().strip(), script, path.name)
        for path in files + ["/assets/geist-latin.woff2"]:
            self.assertEqual(200, self.client.get(path).status_code, path)
        for path in ("/assets/../web.py", "/assets/..%2f..%2fconfig.py", "/assets/nothing.js"):
            self.assertEqual(404, self.client.get(path).status_code, path)
        self.assertNotRegex(page.text, r"<script(?![^>]*src=)|\son\w+=")

    def test_unchanged_figures_are_not_sent_twice(self):
        path = f"/api/t/{self.tid}/players"
        first = self.client.get(path, headers={"Accept-Encoding": "gzip"})
        self.assertEqual("gzip", first.headers["Content-Encoding"])
        self.assertEqual(304, self.client.get(path, headers={"If-None-Match": first.headers["ETag"]}).status_code)

    def test_a_failure_says_so_without_details(self):
        with patch("services.stats_hub.views.home", side_effect=RuntimeError("secret dsn")):
            answer = self.client.get("/api/home")
        self.assertEqual(500, answer.status_code)
        self.assertNotIn("secret", answer.text)


class PictureTests(HubCase):
    def test_missing_artwork_is_copied_from_the_database(self):
        import tempfile
        from models import StoredAsset
        from services import asset_store
        from services.stats_hub import media
        self.session.add_all([StoredAsset(key="data/card_templates/a.png", data=b"art"), StoredAsset(key="data/news/b.jpg", data=b"news")])
        self.session.commit()
        with tempfile.TemporaryDirectory() as root, patch.object(asset_store, "_session", self.Session), \
                patch.object(asset_store, "absolute_path", lambda key: os.path.join(root, key)), \
                patch.object(asset_store, "_relative_key", lambda path: os.path.relpath(path, root)):
            self.assertEqual(1, media.warm())
            self.assertEqual(0, media.warm())
            self.assertEqual(b"art", Path(root, "data/card_templates/a.png").read_bytes())

    def test_pictures_are_kept_then_drawn_again(self):
        from services.stats_hub import media
        media.clear()
        drawn = []
        build = lambda: drawn.append(1) or (b"x" * 10, "image/webp")
        media._cached("k", build), media._cached("k", build)
        self.assertEqual((1, 10), (len(drawn), media._held))
        with patch.object(media, "KEEP", -1):
            media._cached("k", build)
        self.assertEqual((2, 10), (len(drawn), media._held))


class FrontEndTests(unittest.TestCase):
    ROOT = Path(__file__).resolve().parents[1] / "static" / "statshub"

    def test_no_raw_markup_is_ever_inserted(self):
        for path in self.ROOT.glob("*.js"):
            self.assertNotRegex(path.read_text(), r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\(", path.name)

    def test_every_stat_the_screens_name_exists(self):
        from services.stats_hub import book
        text = (self.ROOT / "stats.js").read_text()
        block = re.search(r"const CARDS = (.*?);\n", text, re.S)[1] + re.search(r"const SETS = (.*?);\n", text, re.S)[1]
        keys = set(re.findall(r'"([a-z0-9_]+)"', block))
        self.assertGreater(len(keys), 30)
        self.assertEqual(set(), keys - set(book.METRICS))


class PageScriptTests(unittest.TestCase):
    def test_no_function_is_defined_twice_in_one_script(self):
        """The later one silently replaces the earlier, and only one page breaks."""
        import re
        from collections import Counter
        from pathlib import Path
        for script in sorted((Path(__file__).resolve().parent.parent / "static" / "statshub").glob("*.js")):
            names = Counter(re.findall(r"^  (?:async )?(?:function|const|let) (\w+)", script.read_text(encoding="utf-8"), re.M))
            self.assertEqual([], [n for n, count in names.items() if count > 1], script.name)
            # However it is indented, and wherever it sits: no name is used for two functions.
            named = Counter(re.findall(r"\bfunction\s*\*?\s+(\w+)", script.read_text(encoding="utf-8")))
            self.assertEqual([], [n for n, count in named.items() if count > 1], script.name)


if __name__ == "__main__":
    unittest.main()
