"""Rivalry matches and players to watch from earlier seasons, their crowd and fans, their post, and the Team of the Day."""
from datetime import datetime, timedelta
import io
import json
from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace

from PIL import Image
import pytest

from _stats_hub_world import make_session, seed
from models import ChallengePlayer, ChallengeTeam, Tournament, TournamentMatch as F, TournamentTeam, User
from services import club_business as Biz, club_coaches as C, match_days as M, match_ready, rivals as R, team_of_day as D
from services.stats_hub.book import norm

DAY1 = datetime(2027, 1, 1) - timedelta(minutes=330)


@pytest.fixture
def league():
    """A finished season with ball-by-ball scorecards, and the next one of the same league about to begin.

    Owner 0 (Mumbai last season) runs Delhi now and owner 1 has Mumbai: a user's record goes with the user."""
    db = make_session()()
    seed(db)
    old = db.query(Tournament).filter_by(name="Test League S2").one()
    new = Tournament(name="Test League S3", kind="challenge", status="active", is_active=True, league_id=old.league_id, league_name=old.league_name, overs=20, news_chat_id=-100, knockout_type="top4_sf")
    db.add(new); db.flush()
    teams = []
    for n, t in enumerate(db.query(TournamentTeam).filter_by(tournament_id=old.id).order_by(TournamentTeam.id)):
        side = db.query(ChallengeTeam).filter_by(name=t.name).first()
        teams.append(TournamentTeam(tournament_id=new.id, name=t.name, short_name=t.short_name, sort_order=n, owner_name=f"Boss{n}", owner_tg_id=700100 + (1 - n if n < 2 else n), challenge_team_id=side.id))
    db.add_all(teams); db.flush()
    no = 0
    for rnd, pairs in enumerate((((0, 1), (2, 3)), ((0, 2), (1, 3)), ((0, 3), (1, 2)), ((1, 0), (3, 2)), ((2, 0), (3, 1)), ((3, 0), (2, 1))), 1):
        for a, b in pairs:
            no += 1
            db.add(F(tournament_id=new.id, team1_id=teams[a].id, team2_id=teams[b].id, home_team_id=teams[a].id, status="scheduled", stage="league", round_no=rnd, match_no=no, venue="Eden Gardens"))
    db.commit()
    R._KEPT.items.clear()
    w = SimpleNamespace(db=db, old=old, tour=new, teams=teams, past=lambda: R.Past(db, new))
    w.games = lambda: db.query(F).filter_by(tournament_id=new.id).order_by(F.match_no).all()
    yield w
    db.close()


# ── From every season ────────────────────────────────────────────────

def test_the_past_is_every_season_and_a_simulated_result_is_not_in_it(league):
    a, b = league.teams[:2]
    met = league.past().between(a.name, b.name)
    assert met and all(g["tour"] == league.old.id for g in met)
    simulated = {f.id for f in league.db.query(F).filter_by(tournament_id=league.old.id, is_simulated=True)}
    assert not simulated & {g["id"] for g in league.past().games}
    kept = R.record(league.past(), a, b)
    assert kept["met"] == len(met) == kept["won"][a.id] + kept["won"][b.id] + kept["level"]
    assert R.lead(kept, a, b).endswith(f"{max(kept['won'].values())}-{min(kept['won'].values())}")


def test_a_batter_against_a_user_follows_the_user_to_a_new_team(league):
    db, past, (mumbai, delhi, *_) = league.db, league.past(), league.teams
    who = R.users(db, delhi)            # runs Delhi now, had Mumbai last season
    assert who == {db.query(User).filter_by(telegram_id=700100).one().id}
    runs = past.players(users=who)
    counted = {}
    for g in past.games:
        for side, name, batted, r, *_ in g["men"]:
            if norm("Mumbai Masters") in (g["a"], g["b"]) and side != norm("Mumbai Masters") and batted:
                counted[name] = counted.get(name, 0) + r
    assert counted and {n: p["r"] for n, p in runs.items() if p["inns"]} == counted
    assert not any(n.startswith("mum ") for n in runs)


def test_whom_to_watch(league):
    db, (mumbai, delhi, chennai, _kolkata) = league.db, league.teams
    rows = R.watch(db, league.tour, league.past(), chennai, delhi)
    assert [r["kind"] for r in rows] == ["bat", "bat", "bowl"] and rows[0]["against"] == "user"
    assert all(r["name"].startswith("CHE") for r in rows)
    best = max((p for n, p in league.past().players(users=R.users(db, delhi)).items() if n.startswith("che")), key=lambda p: p["r"])
    assert rows[0]["line"].startswith(f"{best['r']} run")
    assert R.against(rows[0], delhi) == "v Boss1" and R.against(dict(rows[0], against="team"), delhi) == "v Delhi Dynamos"
    # Without a known owner it is against the team, and a player who left the squad is not named.
    delhi.owner_tg_id = delhi.user_tg_id = None
    gone = db.query(ChallengePlayer).filter_by(team_id=chennai.challenge_team_id, name=rows[0]["name"]).one()
    gone.team_id = mumbai.challenge_team_id
    db.commit()
    after = R.watch(db, league.tour, league.past(), chennai, delhi)
    assert rows[0]["name"] not in [r["name"] for r in after] and after[0]["against"] != "user"


def test_an_injured_player_is_not_one_to_watch(league, monkeypatch):
    from services import injury_service as I
    chennai, delhi = league.teams[2], league.teams[1]
    first = R.watch(league.db, league.tour, league.past(), chennai, delhi)[0]["name"]
    monkeypatch.setattr(I, "enabled_for", lambda tour: True)
    monkeypatch.setattr(I, "active_injuries", lambda db, tid: [SimpleNamespace(player_name=first, tournament_team_id=chennai.id)])
    assert first not in [r["name"] for r in R.watch(league.db, league.tour, league.past(), chennai, delhi)]


def test_key_battles_add_up_ball_by_ball_duels(league):
    a, b = league.teams[2:]
    who = lambda *names: tuple(norm(n) for n in names)
    past = SimpleNamespace(games=[dict(duels=[(*who("CHE PlayerA", "KOL PlayerK"), 20, 11, 1), (*who("CHE PlayerA", "Somebody"), 90, 40, 0)]),
                                  dict(duels=[(*who("CHE PlayerA", "KOL PlayerK"), 14, 9, 1), (*who("KOL PlayerA", "CHE PlayerK"), 9, 5, 0)])])
    found = R.battles(league.db, league.tour, past, a, b)
    assert [(d["bat"], d["bowl"], d["line"]) for d in found] == [("CHE PlayerA", "KOL PlayerK", "34 runs off 20 balls, out 2 times")]


# ── The pairs ────────────────────────────────────────────────────────

def test_every_team_gets_a_rival_once_before_the_first_result(league):
    db, tour = league.db, league.tour
    assert R.saved(tour) is None and R.tend(db, tour) == 2
    pairs = R.saved(tour)
    assert sorted(i for p in pairs for i in (p["a"], p["b"])) == sorted(t.id for t in league.teams) and all("match" in p["why"] for p in pairs)
    hot = [f for f in league.games() if f.rivalry]
    assert len(hot) == 4 and {frozenset((f.team1_id, f.team2_id)) for f in hot} == {frozenset((p["a"], p["b"])) for p in pairs}
    # A match added later is one too; a played one keeps what it was.
    hot[0].status = "completed"
    extra = F(tournament_id=tour.id, team1_id=pairs[0]["b"], team2_id=pairs[0]["a"], status="scheduled", stage="final", round_no=1)
    db.add(extra); db.commit()
    R.tend(db, tour)
    assert extra.rivalry
    R.choose(db, tour, [])
    assert hot[0].rivalry and not extra.rivalry and R.saved(tour) == []
    R.tend(db, tour)
    assert R.saved(tour) == [] and not extra.rivalry        # switched off stays off


def test_no_rivals_without_a_past_nor_in_a_running_tournament(league):
    db, tour = league.db, league.tour
    league.games()[0].status = "completed"
    db.commit()
    assert R.tend(db, tour) == 0 and tour.rivals_json is None
    league.games()[0].status = "scheduled"
    for n, t in enumerate(league.teams):
        t.name = f"New Club {n}"
    db.commit()
    assert R.tend(db, tour) == 0 and R.saved(tour) == [] and not any(f.rivalry for f in league.games())


def test_an_odd_number_of_teams_leaves_nobody_out(league):
    gone = league.teams.pop()
    for f in league.games():
        if gone.id in (f.team1_id, f.team2_id):
            league.db.delete(f)
    league.db.flush(); league.db.delete(gone); league.db.commit()
    pairs = R.suggest(league.db, league.tour)
    assert len(pairs) == 2 and {i for p in pairs for i in (p["a"], p["b"])} == {t.id for t in league.teams}


def test_wrong_pairs_are_refused(league):
    a, b, c, d = (t.id for t in league.teams)
    for pairs, words in (([dict(a=a, b=a)], "two different"), ([dict(a=a, b=999)], "two different"), ([dict(a=a, b=b), dict(a=b, b=a)], "rivals already"), ([dict(a=a, b=b), dict(a=a, b=c), dict(a=a, b=d)], "more than 2")):
        with pytest.raises(ValueError, match=words):
            R.choose(league.db, league.tour, pairs)


# ── Crowd and fans ───────────────────────────────────────────────────

def test_a_rival_fills_the_ground_and_brings_the_winner_more_fans():
    assert C.crowd(0, 100, rivalry=True) - C.crowd(0, 100) == round(C.SEATS * .12)
    assert C.crowd(5, 50, True, rivalry=True) == C.SEATS        # never more than the seats
    assert Biz.guess(40_000, 1, True) - Biz.guess(40_000, 1) == 3_000 and Biz.guess(40_000, -1, True) == Biz.guess(40_000, -1)
    from services.tournament_dynamics import _fan_points
    from services.tournament_dynamics_config import DEFAULTS
    points = lambda rt, **f: _fan_points(rt, dict(stage="league", **f), 0, 0, DEFAULTS["fans"])
    assert points("win", rivalry=True) - points("win") == DEFAULTS["fans"]["rivalry_pts"] > 0
    assert points("loss", rivalry=True) == points("loss") and points("forfeit_win", rivalry=True) == points("forfeit_win")


# ── What people see ──────────────────────────────────────────────────

def test_the_day_opens_with_a_post_for_its_rivalry(league):
    db, tour = league.db, league.tour
    M.configure(db, tour, DAY1, rounds_per_day=1, now=DAY1 - timedelta(days=2))
    assert not [p for p in M.tick(db, tour, DAY1 - timedelta(hours=5)) if p.kind == "rivalry"] and R.saved(tour)
    posts = M.tick(db, tour, DAY1 + timedelta(minutes=1))
    found = [p for p in posts if p.kind == "rivalry"]
    today = [f for f in league.games() if f.match_day == 1 and f.rivalry]
    assert len(found) == len(today)
    day = next(f.match_day for f in league.games() if f.rivalry)
    row = next(d for d in M.days(db, tour) if d.day_no == day)
    for p in R.posts(db, tour, row):
        assert "RIVALRY MATCH" in p.text and "Watch out" in p.text and len(p.text) <= 1024 and p.chat_id == -100
        if p.photo:
            assert Image.open(io.BytesIO(p.photo)).width == 1280
    assert not [p for p in M.tick(db, tour, DAY1 + timedelta(minutes=5)) if p.kind == "rivalry"]
    assert any("🔥" in M._versus(f, {t.id: t for t in league.teams}) for f in league.games())


def test_the_checklist_warns_an_owner_of_who_did_well_against_them(league):
    from services.stats_hub import ready_news
    db, tour = league.db, league.tour
    R.tend(db, tour)
    f = next(f for f in league.games() if f.rivalry)
    foe = next(t for t in league.teams if t.id == f.team2_id)
    seen = match_ready.scouting(db, tour, f, foe.id, league.past())
    assert seen["rival"] and seen["against"] and all("against you" in x for x in seen["against"])
    lines = ready_news.opponent_lines(dict(scout=seen, pitch=None))
    assert lines[0].startswith("🔥 Rivalry match.") and any(x.startswith("Watch out for ") for x in lines)
    assert match_ready.scouting(db, tour, f, foe.id)["against"] == []


def test_the_pages(league):
    from services.stats_hub import web
    from services import tournament_webapp
    db, tour = league.db, league.tour
    R.tend(db, tour)
    board = R.board(db, tour)
    assert len(board["rivals"]) == 2 and all(len(r["left"]) == 2 for r in board["rivals"])
    a, b = league.teams[:2]
    one = R.view(db, tour, a, b)
    assert one["games"][0]["t"] == league.old.id and one["watch"][a.id] and json.dumps([board, one], default=str)
    assert sum(f["rivalry"] for f in tournament_webapp.tournament_payload(db, tour)["fixtures"]) == 4
    assert "rivals" in web.SCRIPTS
    node = shutil.which("node")
    if node:
        teams = {t.id: dict(id=t.id, name=t.name, short=t.short_name, colour="#123456") for t in league.teams}
        done = subprocess.run([node, str(Path(__file__).with_name("statshub_rivals_ui_test.cjs"))], input=json.dumps(dict(board=board, one=one, teams=teams), default=str), text=True, capture_output=True, timeout=20)
        assert done.returncode == 0, done.stderr or done.stdout


# ── Team of the Day ──────────────────────────────────────────────────

@pytest.fixture
def played(league):
    """Last season's first two matches, all four teams, as one match day."""
    db, tour = league.db, league.old
    tour.news_chat_id = -100
    games = db.query(F).filter_by(tournament_id=tour.id).order_by(F.match_no).all()
    for f in games:
        f.match_day = 1 if f.match_no <= 2 else 2 if f.status == "completed" else 3
    db.commit()
    return SimpleNamespace(db=db, tour=tour, day=SimpleNamespace(day_no=1), games=games)


def test_the_best_eleven_of_the_day(played):
    from services import tournament_recap
    xi = D.pick(played.db, played.tour, played.day)
    roles = [c.role for c in xi]
    assert len(xi) == 11 and len({c.row.name for c in xi}) == 11 and roles.count("bowl") >= 4
    ids = {f.id for f in played.games if f.match_day == 1}
    assert next(c for c in xi if c.captain).row.name == tournament_recap.best_player(played.db, played.tour, ids)[0]
    [post] = D.posts(played.db, played.tour, played.day)
    assert post.kind == "team_of_day" and "Team of the Day 1" in post.text and post.text.count("(C)") == 1 and len(post.text) <= 1024
    assert Image.open(io.BytesIO(post.photo)).width > 600


def test_no_team_of_a_day_nobody_played(played):
    assert D.posts(played.db, played.tour, SimpleNamespace(day_no=3)) == [] == D.posts(played.db, played.tour, SimpleNamespace(day_no=9))
    played.tour.news_chat_id = None
    assert D.posts(played.db, played.tour, played.day) == []


def test_it_follows_the_results_of_the_day_once(league, monkeypatch):
    db, tour = league.db, league.tour
    M.configure(db, tour, DAY1, rounds_per_day=1, now=DAY1 - timedelta(days=2))
    M.tick(db, tour, DAY1 + timedelta(minutes=1))
    monkeypatch.setattr(D, "posts", lambda s, t, day: [SimpleNamespace(kind="team_of_day", day=day.day_no)])
    for f in league.games():
        if f.match_day == 1:
            f.status, f.completed_at = "completed", DAY1 + timedelta(hours=2)
    db.commit()
    later = DAY1 + timedelta(days=1, minutes=1)
    kinds = [p.kind for p in M.tick(db, tour, later)]
    assert kinds.count("team_of_day") == 1 and "team_of_day" not in [p.kind for p in M.tick(db, tour, later + timedelta(minutes=5))]
    # A failing eleven never holds the results back.
    monkeypatch.setattr(D, "posts", lambda *a: 1 / 0)
    assert M._extra(db, tour, "x", lambda: D.posts()) == []
