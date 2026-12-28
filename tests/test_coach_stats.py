"""What coaches have done: who had which match, the department's figures, clubs, seasons, the address and /coachstats."""
import json
import shutil
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from test_club_coaches import clubs, next_season  # noqa: F401  (fixtures)
from test_team_sheet import empty, world  # noqa: F401
from test_team_sheet_hq import Asked
from handlers import stats_coaches as H
from services import club_coaches as C
from services.stats_hub import book as B, coach_stats as X
from test_stats_hub import TOKEN


def named(clubs, name):  # noqa: F811
    B.clear()
    clubs.db.expire_all()
    return next((r for r in X.table(clubs.db, clubs.tour)["coaches"] if r["name"] == name), None)


def one(clubs, name):  # noqa: F811
    B.clear()
    clubs.db.expire_all()
    return X.one(clubs.db, clubs.tour, clubs.coach(name).id)


def test_a_match_counts_for_whoever_was_in_the_staff(clubs):  # noqa: F811
    assert X.table(clubs.db, clubs.tour)["coaches"] == []
    clubs.draft("Stephen Fleming")
    at = datetime.utcnow() + timedelta(minutes=1)
    clubs.play(won=True, at=at)
    clubs.play(won=False, home=False, at=at + timedelta(minutes=1))
    r = named(clubs, "Stephen Fleming")
    assert (r["m"], r["w"], r["l"], r["pct"], r["home_w"], r["home_m"], r["form"]) == (2, 1, 1, 50, 1, 1, ["W", "L"])
    assert r["team"] == clubs.team.id and r["price"] == clubs.coach("Stephen Fleming").price and r["fees"] == clubs.coach("Stephen Fleming").fee
    assert r["a_win"] == r["price"] + r["fees"] and r["did"]["line"] == "Won 1 of 2, 1 in a row at best"
    page = one(clubs, "Stephen Fleming")
    assert [m["res"] for m in page["matches"]] == ["L", "W"] and page["matches"][0]["vs"] and page["spells"][0]["without"] is None
    assert X.one(clubs.db, clubs.tour, 10 ** 6) is None and one(clubs, "Michael Hussey")["spells"] == []


def test_the_club_without_him_and_a_coach_who_went(clubs):  # noqa: F811
    clubs.draft("Stephen Fleming")
    clubs.play(won=True)
    C.let_go(clubs.tour, clubs.team.id, clubs.coach("Stephen Fleming").id)
    clubs.play(won=False)
    page = one(clubs, "Stephen Fleming")
    spell = page["spells"][0]
    assert page["team"] is None and page["m"] == 1 and spell["left"] == "let go" and (spell["without"]["m"], spell["without"]["w"]) == (1, 0)
    # The one who follows has only the matches after.
    C.pick(clubs.tour, clubs.team.id, clubs.coach("Tom Moody").id)
    assert named(clubs, "Tom Moody")["m"] == 0
    clubs.play(won=True, at=datetime.utcnow() + timedelta(minutes=1))
    assert (named(clubs, "Tom Moody")["m"], named(clubs, "Stephen Fleming")["m"]) == (1, 1)


def scored(clubs, game, bowlers):  # noqa: F811
    """Give Alpha's bowlers figures: ``{name: (wickets, runs, balls)}``."""
    lines = [dict(roster_id=clubs.men[n].id, name=n, team_name=clubs.team.name, bowled=True, bowl_wickets=w, bowl_runs=r, bowl_balls=b) for n, (w, r, b) in bowlers.items()]
    lines.append(dict(roster_id=clubs.foes["Bowl 1"].id, name="B Bowl 1", team_name=clubs.teams[1].name, bowled=True, bowl_wickets=9, bowl_runs=1, bowl_balls=24))
    game.scorecard_json = json.dumps(lines)
    clubs.db.commit()


def test_each_kind_is_judged_by_its_own_work(clubs):  # noqa: F811
    names = {c.kind: c.name for c in sorted(clubs.now().coaches.values(), key=lambda c: -c.id) if c.stars == 1}
    clubs.draft(*(names[k] for k in ("head", "bat", "pace", "spin", "field", "mental")))
    spinner = clubs.men["Bowl 3"]
    spinner.details_json = json.dumps(dict(json.loads(spinner.details_json), bowl_style="Leg Spinner"))
    at = datetime.utcnow() + timedelta(minutes=1)
    scored(clubs, clubs.play(won=False, at=at), {"Bowl 1": (2, 30, 24), "Bowl 3": (1, 20, 24)})
    scored(clubs, clubs.play(won=True, at=at + timedelta(minutes=1)), {"Bowl 1": (1, 18, 24), "Bowl 3": (3, 28, 24)})
    did = {k: named(clubs, n)["did"] for k, n in names.items()}
    assert did["pace"]["line"] == "3 wickets by the fast bowlers, 6.00 runs an over"
    assert did["spin"]["line"] == "4 wickets by the spinners, 6.00 runs an over"
    assert did["bat"]["line"] == "150 runs a match, 7.50 an over"
    assert did["mental"]["line"] == "Won 1 of the 1 matches after a defeat" and did["head"]["value"] == 1
    assert did["field"] is None         # no ball-by-ball record, so nobody knows the catches


def test_a_result_taken_back_is_gone_from_the_figures(clubs):  # noqa: F811
    clubs.draft("Stephen Fleming")
    game = clubs.play(won=True)
    assert named(clubs, "Stephen Fleming")["w"] == 1
    game.status, game.winner_team_id, game.completed_at = "scheduled", None, None
    clubs.db.commit()
    assert named(clubs, "Stephen Fleming")["m"] == 0


def test_every_season_of_the_league_together(next_season):  # noqa: F811
    s = next_season
    s.draft("Stephen Fleming")
    s.play(won=True)
    assert X.table(s.db, s.tour)["ever"] is None
    tour, _teams = s.go("Alpha", "Bravo")
    C.open_for(s.db, tour, fresh=True)
    s.db.commit()
    then = next(c for c in s.then().coaches.values() if c.name == "Stephen Fleming")
    B.clear()
    d = X.table(s.db, tour)
    assert d["coaches"] == [] and [(r["name"], r["w"], r["seasons"], r["id"]) for r in d["ever"]] == [("Stephen Fleming", 1, 1, None)]
    assert [(r["tid"], r["w"]) for r in X.one(s.db, tour, then.id)["seasons"]] == [(s.tour.id, 1)]


def test_the_address_the_command_and_the_screens(clubs):  # noqa: F811
    from services.stats_hub.web import create_app
    web = create_app(TOKEN).test_client()
    assert "no coach has a club yet" in Asked(1, text="/coachstats").run(H.coachstats)[0].lower()
    clubs.draft("Stephen Fleming", "Michael Hussey")
    clubs.play(won=True)
    B.clear()
    clubs.db.expire_all()
    who = clubs.coach("Stephen Fleming").id
    table, page = web.get(f"/api/t/{clubs.tour.id}/coachstats").json, web.get(f"/api/t/{clubs.tour.id}/coachstats/{who}").json
    assert {r["name"] for r in table["coaches"]} >= {"Stephen Fleming", "Michael Hussey"} and page["w"] == 1
    assert web.get(f"/api/t/{clubs.tour.id}/coachstats/999999").status_code == 404
    team = web.get(f"/api/t/{clubs.tour.id}/team/{clubs.team.id}").json
    assert [(s["won"], s["lost"]) for s in team["staff"]] == [(1, 0), (1, 0)]
    html = Asked(1, text="/coachstats").run(H.coachstats)[0]
    assert "S. Fleming" in html and "1-0" in html and "Best of each kind" in html
    html = Asked(1, text="/coachstats fleming").run(H.coachstats)[0]
    assert "Head Coach, " + clubs.team.name in html and "Win rate" in html and "100%" in html
    assert "No coach called zzz" in Asked(1, text="/coachstats zzz").run(H.coachstats)[0]
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    ever = [dict(r, seasons=2) for r in table["coaches"]]
    data = json.dumps(dict(table=dict(table, ever=ever), page=page, idle=one(clubs, "Tom Moody"), teams={t.id: dict(id=t.id, name=t.name, short=t.short_name or "") for t in clubs.everyone}))
    done = subprocess.run([node, str(Path(__file__).with_name("statshub_coachstats_ui_test.cjs"))], input=data, text=True, capture_output=True, timeout=20)
    assert done.returncode == 0, done.stderr


def test_a_tournament_without_coaches(world):  # noqa: F811
    assert X.table(world.db, world.tour) is None and X.one(world.db, world.tour, 1) is None
    assert "Clubs have no coaches" in Asked(1, text="/coachstats").run(H.coachstats)[0]
