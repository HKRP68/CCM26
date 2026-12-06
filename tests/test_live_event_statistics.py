"""Live Event statistics, archives and isolation at their public entry points."""

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import timedelta
from threading import Barrier
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select

from handlers import event_competitions as telegram
from models import User, UserRoster
from models_events import StudioContribution, StudioFixture, StudioFixtureResult, StudioGame, StudioResult, StudioTeamPerformance
from services import cipl_picks as picks, event_studio as studio, event_studio_competition as play
from services import event_studio_cricket as cricket, event_studio_play as legacy, event_studio_stats as stats
from tests.test_event_competitions import _users
from tests.test_event_studio import CLOCK, NOW, _join, _publish, _seed, sessions  # noqa: F401


def test_ai_fixture_settles_once_and_is_visible_only_in_its_tournament(sessions, monkeypatch):
    monkeypatch.setattr(telegram, "get_session", sessions)
    with sessions() as db:
        config = _seed(db, 3)
        config.update(objective_scope="tournament", mode=["tournament_team"], objectives=[])
        config["competition"].update(honour_board=True)
        event = _publish(db, studio.generate(studio.normalize(config), "all"))
        first = studio.revision(db, event, published=True).config["fixtures"][0]
        human_team = next(team["key"] for team in config["teams"] if team["key"] not in (first["home"], first["away"]))
        owner, outsider = _users(db)
        room = play.create(db, owner, event.id, "solo", human_team, NOW)
        another = play.create(db, outsider, event.id, "solo", human_team, NOW)
        fixture = db.scalar(select(StudioFixture).filter_by(competition_id=room.id, fixture_key=first["key"]))
        event_id, owner_id, room_id, fixture_id = event.id, owner.id, room.id, fixture.id
        owner_tg, outsider_id, outsider_tg, second_id = owner.telegram_id, outsider.id, outsider.telegram_id, another.id
        opens = fixture.opens_at
        db.commit()

    barrier = Barrier(2)

    def settle(_):
        # Race the same bounded transactions used by the worker. Synchronizing
        # after each pair of commits lets both workers observe the final result.
        for _ in range(80):
            barrier.wait(timeout=15)
            with sessions() as db:
                play.run_fixture(db, fixture_id, opens, budget=1)
                db.commit()
            barrier.wait(timeout=15)
            with sessions() as db:
                if db.get(StudioFixtureResult, fixture_id):
                    return
        pytest.fail("The AI fixture did not reach an official result")

    with ThreadPoolExecutor(2) as pool:
        workers = [pool.submit(settle, index) for index in range(2)]
        try:
            for worker in as_completed(workers):
                worker.result()
        finally:
            barrier.abort()

    with sessions() as db:
        result = db.get(StudioFixtureResult, fixture_id)
        assert result.kind == "completed"
        assert set(result.detail["scorecard"]["controllers"].values()) == {"ai"}
        assert db.scalar(select(func.count()).select_from(StudioTeamPerformance).filter_by(fixture_id=fixture_id)) == 2
        assert db.scalar(select(func.count()).select_from(StudioContribution).filter_by(fixture_id=fixture_id)) == 0
        room, event, config = play._room(db, room_id)
        for fixture, outcome in play._rows(db, room):
            if outcome is None:
                play._finish(db, fixture, room, event, config, "forfeited", opens + timedelta(hours=1),
                             winner=fixture.away, reason="deadline")
        db.flush()
        owner, outsider = db.get(User, owner_id), db.get(User, outsider_id)
        view = stats.scope(db, owner, event_id)
        ai = stats.stats_view(db, view, controller="ai", stage="league")
        assert ai["scorecards"] == 1
        assert ai["leaderboard"]["columns"] == ["Rank", "Player", "Team", "RUNS", "BALLS", "SR", "M"]
        assert ai["leaderboard"]["rows"]
        assert not stats.stats_view(db, view, controller="human")["leaderboard"]["rows"]
        assert not stats.stats_view(db, view, stage="playoff")["leaderboard"]["rows"]
        assert not stats.stats_view(db, view, team=human_team)["leaderboard"]["rows"]
        assert stats.joined_events(db, owner)[0][0] == event_id
        slug = ai["leaderboard"]["rows"][0]["player"]
        profile = stats.stats_view(db, view, player=slug)
        assert profile["matches"] == 1
        assert profile["history"][0]["id"] == fixture_id
        card = stats.fixture_card(db, view, fixture_id)
        assert card["potm_name"] and card["result_text"]
        assert all({"Batting", "Bowling", "Fall of Wickets", "Partnerships", "Over History"}
                   <= {section["title"] for section in innings["sections"]} for innings in card["innings"])
        assert all(innings["extras"] is not None for innings in card["innings"])
        awards = play.dashboard(db, owner, event_id, opens)["honour_board"]["awards"]
        assert awards["runs"][0]["player"] == slug
        assert awards["player_of_tournament"][0]["team_key"] != human_team
        assert awards["potm"][0]["name"] == card["potm_name"]
        assert play.membership(db, event, outsider.id).competition_id == second_id
        assert not stats.stats_view(db, stats.scope(db, outsider, event_id))["leaderboard"]["rows"]
        with pytest.raises(ValueError, match="unavailable"):
            stats.fixture_card(db, stats.scope(db, outsider, event_id), fixture_id)
        db.commit()

    _, keys, blocks = telegram._dispatch(owner_tg, owner_tg, True,
        ["panel", str(owner_tg), str(event_id), "fxdone", "0"], {})
    control = next(key for row in keys for key in row if key.text.startswith("View Scorecard"))
    assert len(control.callback_data.encode()) <= 64
    with pytest.raises(ValueError, match="own"):
        telegram._dispatch(outsider_tg, outsider_tg, True, control.callback_data.split(":")[1:], {})
    text, _, blocks = telegram._dispatch(owner_tg, owner_tg, True, control.callback_data.split(":")[1:], {})
    assert "Player of the Match" in text and any(block["type"] == "table" for block in blocks)
    text, profile_buttons, blocks = telegram._dispatch(owner_tg, owner_tg, True,
        ["player", str(event_id), profile["name"]], {})
    assert "<blockquote expandable>" in text
    assert sum(block["type"] == "details" for block in blocks) == 8
    assert max(len(key.callback_data.encode()) for row in profile_buttons for key in row) <= 64

    history_control = next(key for row in profile_buttons for key in row if key.text.startswith("View Scorecard"))
    _, scorecard_buttons, _ = telegram._dispatch(
        owner_tg, owner_tg, True, history_control.callback_data.split(":")[1:], {})
    back = next(key for row in scorecard_buttons for key in row if key.text == "Back to player")
    _, _, player_blocks = telegram._dispatch(owner_tg, owner_tg, True, back.callback_data.split(":")[1:], {})
    assert sum(block["type"] == "details" for block in player_blocks) == 8

    _, board_keys, board_blocks = telegram._dispatch(owner_tg, owner_tg, True,
        ["es", str(owner_tg), str(event_id), "mats", "0", "02", "b", "0"], {})
    assert len(next(block["cells"] for block in board_blocks if block["type"] == "table")) == 11
    more = next(key for row in board_keys for key in row if key.text == "Ranks 11–25")
    _, _, board_blocks = telegram._dispatch(owner_tg, owner_tg, True, more.callback_data.split(":")[1:], {})
    assert len(next(block["cells"] for block in board_blocks if block["type"] == "table")) == 13

    from flask import Flask, request
    from services import event_studio_admin

    def authenticate():
        user_id = request.headers.get("Test-User", type=int)
        if user_id is None:
            return None, None, ("Unauthorized", 401)
        db = sessions()
        user = db.get(User, user_id)
        return (db, user, user.telegram_id), user.telegram_id, None

    app = Flask(__name__)
    event_studio_admin.install(app, lambda view: view, lambda view: view, authenticate)
    client = app.test_client()
    base = f"/api/webapp/events-hub/statistics/{event_id}"
    assert client.post(base, json={}).status_code == 401
    headers = {"Test-User": str(owner_id)}
    board = client.post(base, json={"controller": "ai"}, headers=headers)
    assert board.get_json()["statistics"]["leaderboard"] == ai["leaderboard"]
    assert client.post(base, json={"player": slug}, headers=headers).get_json()["statistics"]["name"] == profile["name"]
    path = f"{base}/scorecard/{fixture_id}"
    assert client.post(path, json={}, headers=headers).get_json()["scorecard"]["potm_name"] == card["potm_name"]
    assert client.post(path, json={}, headers={"Test-User": str(outsider_id)}).status_code == 400

    with sessions() as db:
        result = db.get(StudioFixtureResult, fixture_id)
        expected = result.detail["scorecard"]
        result.detail = {key: value for key, value in result.detail.items() if key != "scorecard"}
        db.flush()
        view = stats.scope(db, db.get(User, owner_id), event_id)
        recovered = next(stats.scoped_matches(db, view))[3]
        assert recovered == expected
        fixture = db.get(StudioFixture, fixture_id)
        fixture.state = None
        db.flush()
        partial = stats.fixture_card(db, view, fixture_id)
        assert partial["partial"]
        assert partial["innings"][0]["batting"]
        assert partial.get("potm_name") is None
        assert stats.stats_view(db, view, player=slug)["sections"][2]["rows"][0] == ("Catches", "—")


def test_own_roster_records_the_rival_xi_and_both_controller_types(sessions):
    with sessions() as db:
        config = _seed(db)
        owner, _ = _users(db)
        db.add_all(UserRoster(user_id=owner.id, player_id=pid) for pid in config["teams"][0]["players"])
        db.flush()
        event = _publish(db, config)
        entry = _join(db, event, owner, mode="own_roster")
        game = db.scalar(select(StudioGame).filter_by(enrollment_id=entry.id))
        game = legacy.start_fixture(db, owner, game.id, [p["roster_id"] for p in entry.roster], CLOCK, source="app")
        for _ in range(340):
            if game.status != "in_progress":
                break
            state = game.state
            kind = next((kind for kind, action in picks.PICK_ACTION.items() if action == state["event_next_action"]), "continue")
            value = 0
            if kind == picks.PICK_BOWLER:
                value = cricket.match.eligible_bowlers(state)[0]["roster_id"]
            elif kind == picks.PICK_NEW_BATSMAN:
                value = cricket.match.available_batsmen(state)[0]["roster_id"]
            game = legacy.submit_pick(db, owner, game.id, game.version, kind, value, source="app", clock=CLOCK)
        archive = db.get(StudioResult, game.id).detail["scorecard"]
        assert archive["controllers"] == {game.home: "human", game.away: "ai"}
        assert {p["team_id"] for p in archive["players"]} == {game.home, game.away}
        view = stats.scope(db, owner, event.id)
        assert stats.joined_events(db, owner)[0][0] == event.id
        assert stats.stats_view(db, view, controller="ai")["leaderboard"]["rows"]
        assert stats.fixture_card(db, view, game.id)["potm_name"] == archive["potm_name"]


def test_official_aggregation_uses_per_innings_figures_and_cricket_rates():
    def match(index, *, runs, balls, out, stage, conceded, legal):
        fixture = SimpleNamespace(id=index, home="a", away="b")
        result = SimpleNamespace(winner="a")
        line = dict(player_id=1, version="Gold", team_id="a", name="A", team_name="Alpha",
                    batted=True, bat_runs=runs, bat_balls=balls, bat_out=out, bat_fours=5, bat_sixes=2,
                    bowled=True, bowl_balls=legal, bowl_runs=conceded, bowl_wickets=3, bowl_dots=10,
                    catches=1, keeper_catches=0, stumpings=0, runouts=0,
                    balls_to_50=20 if runs >= 50 else None, hattricks=int(index == 1), maidens=1)
        card = {"players": [line], "potm": stats.player_slug(line), "controllers": {"a": "ai"}}
        return fixture, result, {"stage": stage, "round": index}, card

    matches = [match(1, runs=50, balls=30, out=True, stage="league", conceded=50, legal=54),
               match(2, runs=100, balls=60, out=False, stage="playoff", conceded=60, legal=56)]
    (row,), _, innings = stats.aggregate(matches)
    assert row["fifties"] == row["hundreds"] == 1
    assert row["potm"] == row["maidens"] == row["matches"] == 2
    assert row["bowl_balls"] == 110
    assert row["hattricks"] == 1
    details = {section["title"]: dict(section["rows"]) for section in stats.profile_sections(row)}
    assert list(details["Batting"]) == ["Inns", "Runs", "50s", "100s", "4s/6s", "Avg", "SR", "Ducks", "HS"]
    assert list(details["Bowling"]) == ["Inns", "Wkts", "3-Fers", "5-Fers", "Hattricks", "Avg", "Econ", "SR", "BBF", "Overs"]
    assert details["Batting"]["Avg"] == "150.00"
    assert details["Batting"]["HS"] == "100*"
    assert details["Bowling"]["Overs"] == "18.2"
    assert details["Bowling"]["Econ"] == "6.00"
    assert [row["bat_runs"] for row in stats.ranked("hs", [row], innings)] == [100, 50]
    assert stats.aggregate(matches, stage="playoff", controller="ai")[0][0]["bat_runs"] == 100
    assert not stats.aggregate(matches, controller="human")[0]
    matches[1][3]["players"][0].pop("hattricks")
    assert stats.aggregate(matches)[0][0]["hattricks"] is None


@pytest.mark.parametrize("width", [390, 1280])
def test_miniapp_statistics_navigation_in_chromium(width, tmp_path):
    from pathlib import Path
    from shutil import which

    playwright = pytest.importorskip("playwright.sync_api")
    chromium = which("chromium")
    if not chromium:
        pytest.skip("Chromium unavailable")
    project = Path(__file__).resolve().parents[1]
    with playwright.sync_playwright() as engine, engine.chromium.launch(
        executable_path=chromium, headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"]
    ) as browser:
        page = browser.new_page(viewport={"width": width, "height": 850})
        page.set_default_timeout(10000)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.set_content("""
            <section id="screen-events" class="events-hub">
              <h1 id="events-hub-title"></h1><div id="events-hub-status" role="status"></div>
              <main id="events-hub-content"></main>
            </section>
            <style>
              body {background:#11131b;color:#f4f6f9;font-family:system-ui;margin:14px}
              :root {--primary:#efcb82;--on-primary:#151723}
              .hub-button {font:inherit;border:1px solid #435169;border-radius:7px;background:#181821;
                           color:inherit;padding:.45rem .7rem}
            </style>
        """)
        page.add_style_tag(path=project / "static/css/events_hub.css")
        page.add_script_tag(content="""
          const event = {id:1,name:'City Cup',format:'T20',timezone:'UTC',fixture_count:1,difficulty:'hard',
            enroll_until:'2026-12-01T08:00:00Z',close:'2026-12-02T08:00:00Z',
            joined:true, teams:[{key:'north',name:'North',squad:[]}], team:'north', room:{kind:'solo',status:'running'},
            fixtures:[{id:13,round:1,home:'South',away:'West',stage:'league',status:'completed',
              personal:false,result:{kind:'completed',winner:'West'}}], standings:[],form:[],
            my_standing:{points:0,nrr:0},remaining:0,stars:{earned:0,unclaimed:0,claimed:0,objectives:[]},
            rewards:[],milestones:[],leaderboard:[],maximum:0};
          const teams = ['South', 'West'].map(name => ({key:name.toLowerCase(),name}));
          const groups = [
            {name:'Batting',categories:[{key:'runs',label:'Most Runs'}]},
            {name:'Bowling',categories:[{key:'wkts',label:'Most Wickets'}]},
            {name:'Fielding',categories:[{key:'cat',label:'Most Catches'}]},
            {name:'Performance',categories:[{key:'mvp',label:'MVP Rankings'}]}
          ];
          const card = {home:'South',away:'West',result_text:'West won by 3 wickets',potm_name:'Aria Patel',
            innings:[{bat_team:'South',runs:120,wickets:5,extras:6,overs:'20.0',sections:[
              {title:'Batting',columns:['Batter','R','B'],rows:[['Aria Patel','50*',30]]},
              {title:'Over History',columns:['Over','Runs','Wickets'],rows:[[1,8,0]]}
            ]}]};
          const profiles = {history_columns:['Round','Opponent','Result','Batting','Bowling','Impact','POTM'],
            history:[{id:13,cells:[1,'West','L','50* (30)','—','74.5','Yes']}],
            name:'Aria Patel',team:'South',version:'Gold',matches:1,
            sections:[{title:'Batting',rows:[['Inns',1],['Runs',50],['HS','50*']]}]};
          async function api(path, body) {
            const response = data => ({ok:true,data:{ok:true,server_time:new Date().toISOString(),...data}});
            if (path.endsWith('/scorecard/13')) return response({scorecard:card});
            if (!path.endsWith('/statistics/1')) return response({competition:event});
            window.lastStatsFilter = body;
            if (body.player) return response({statistics:profiles});
            const id = body.category || 'runs';
            const entries = Array.from({length:25}, (_,i) => ({player:'p'+i,version:'Gold',
              cells:[i+1,i === 0 ? 'Aria Patel' : 'Player ' + (i+1),i%2 ? 'West' : 'South',id === 'runs' ? 90-i : 12 - Math.floor(i/3),60,150,'1']}));
            const leaderboard = {key:id,label:groups.flatMap(group=>group.categories).find(cat=>cat.key===id).label,
                columns:['Rank','Player','Team',id === 'runs' ? 'RUNS' : 'WICKETS','Balls','SR','M'],rows:entries};
            return response({statistics:{teams,groups,leaderboard,players:body.search ?
              [{key:'p0',name:'Aria Patel',team:'South',version:'Gold'}] : [],partial:0}});
          }
        """)
        page.add_script_tag(path=project / "static/js/events_hub.js")
        page.evaluate("EventHub.open(1)")
        page.get_by_text("Tournament Statistics", exact=True).click()
        board = page.get_by_role("table", name="Most Runs")
        board.wait_for()
        assert board.locator("tbody tr").count() == 10
        page.get_by_role("button", name="Ranks 11–25").click()
        assert board.locator("tbody tr").count() == 15
        page.get_by_role("button", name="RUNS", exact=True).click()
        assert board.locator("th[aria-sort=descending]").count() == 1
        page.get_by_label("Management").select_option("ai")
        page.wait_for_function("window.lastStatsFilter.controller === 'ai'")
        page.get_by_label("Team", exact=True).select_option("south")
        page.wait_for_function("window.lastStatsFilter.team === 'south'")
        page.get_by_label("Stage", exact=True).select_option("league")
        page.wait_for_function("window.lastStatsFilter.stage === 'league'")
        page.get_by_role("button", name="Bowling", exact=True).click()
        page.get_by_role("table", name="Most Wickets").wait_for()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.locator("details").filter(has=page.get_by_text("Tournament Statistics", exact=True)).first.screenshot(
            path=str(tmp_path / f"events-board-{width}.png"))
        page.get_by_label("Player name").fill("Aria")
        page.get_by_role("button", name="Search", exact=True).click()
        page.locator(".ev-stat-players button").click()
        page.get_by_role("heading", name="Aria Patel").wait_for()
        page.get_by_text("Match-by-Match Performance").click()
        page.locator(".ev-stat-section").get_by_role("button", name="View Scorecard").click()
        page.get_by_role("button", name="Back to player").wait_for()
        page.get_by_text("West won by 3 wickets", exact=True).wait_for()
        page.get_by_role("button", name="Back to player").click()
        page.get_by_role("button", name="Back to leaderboards").click()
        page.get_by_text("Fixtures", exact=True).click()
        page.get_by_role("button", name="View Scorecard").first.click()
        page.get_by_text("West won by 3 wickets", exact=True).wait_for()
        page.get_by_text("Over History", exact=True).click()
        assert page.get_by_role("columnheader", name="Over", exact=True).is_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not errors
