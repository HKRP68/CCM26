"""CMU Season 7: which tournaments wear the design, what each card says, and
that a card that can't be drawn leaves the usual message in its place."""

import asyncio
import io
from types import SimpleNamespace

import pytest
from PIL import Image
from telegram.error import TimedOut

from services import event_media_service as ems, ispl_card_image, match_summary_card
from services.s7 import board, brand, link, milestone, moments, preview, season, summary, table
from services.stats_hub import boards, graphics
from tests._stats_hub_world import make_session, seed
from tests.test_cipl_card_image import bowl, build, decoded
from tests.test_event_media_caption import _Ctx, _row

KTK, AKT = "Kochi Tuskers Kerala", "Atlético Kolkata Thunderbolts"


def size(data, kind="JPEG"):
    with Image.open(io.BytesIO(data)) as image:
        image.load()
        assert image.format == kind
        return image.size


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setenv("BOT_TOKEN", "1:test")
    monkeypatch.setattr(ispl_card_image, "_refused", {})
    monkeypatch.setattr(board, "_sides", {})
    monkeypatch.setattr(board, "_logos", {})
    link.forget()
    yield
    link.forget()


@pytest.fixture()
def world(monkeypatch):
    """The seeded league, wearing the Season 7 design."""
    import database
    from models import Tournament
    factory = make_session()
    monkeypatch.setattr(database, "get_session", factory)
    db = factory()
    tour = db.get(Tournament, seed(db)[0])
    tour.special_graphics_enabled, tour.special_graphics_type = True, link.VARIANT
    db.commit()
    yield SimpleNamespace(db=db, tour=tour, factory=factory)
    db.close()


# ── The 15 franchises ────────────────────────────────────────────────────

def test_all_fifteen_franchises_have_a_logo_and_two_colours():
    sides = [brand.franchise(entry["name"]) for entry in brand.franchises().values()]
    assert len(sides) == 15 and len({s.name for s in sides}) == 15
    for who in sides:
        assert who.logo.mode == "RGBA" and who.logo.getchannel("A").getextrema() == (0, 255), who.name


@pytest.mark.parametrize("name", ["Atletico Kolkata Thunderbolts", "ATLÉTICO KOLKATA THUNDERBOLTS ", AKT])
def test_a_franchise_is_known_however_its_name_is_typed(name):
    assert brand.franchise(name).code == "AKT"


def test_other_teams_are_not_taken_for_a_franchise():
    assert not any(map(brand.franchise, ("Kolkata", "Titans", "Lions", "", None)))
    assert brand.side("Some Other XI", code="SOX").code == "SOX"


# ── Who wears it ─────────────────────────────────────────────────────────

def test_only_a_challenge_league_tournament_with_the_choice_saved(world):
    assert link.enabled(world.tour) and not link.enabled(None)
    assert not link.uses(world.tour.id)             # never asks the database on the event loop
    assert link.uses(world.tour.id, read=True) and link.uses(world.tour.id)
    for field, value in (("special_graphics_enabled", False), ("special_graphics_type", 3), ("kind", "letsplay")):
        held = getattr(world.tour, field)
        setattr(world.tour, field, value)
        assert not link.enabled(world.tour), field
        setattr(world.tour, field, held)


# ── Match summary ────────────────────────────────────────────────────────

def summary_png():
    from tests.test_match_summary_card_light import _payload
    return match_summary_card.generate_match_summary(**_payload(
        inn1_team=KTK, special_graphics=True, special_graphics_type=link.VARIANT, tournament_name="CMU Season 7"))


def test_the_tournament_summary_is_the_season_seven_card(monkeypatch):
    seen = []
    real = summary.generate
    monkeypatch.setattr(summary, "generate", lambda data: seen.append(data) or real(data))
    assert size(summary_png())[0] == board.W and len(seen) == 1
    view = summary.from_payload(None, seen[0])
    assert [side["who"].name for side in view["innings"]] == [KTK, "Mumbai Marathas"]
    assert view["innings"][0]["batters"][0]["name"] == "Shimron Hetmyer"
    assert view["result"] == "MUMBAI MARATHAS WON BY 6 WICKETS" and view["star"]["name"] == "Ben Stokes"


def test_the_summary_has_the_runs_of_every_over(on):
    from handlers.cipl_play import cipl_summary_payload
    state, result = finished()
    data = cipl_summary_payload(state, result)
    view = summary.from_payload(None, data)
    for inn in view["innings"]:
        assert sum(inn["or"]) == inn["runs"] and sum(inn["ow"]) == inn["wickets"] and len(inn["or"]) <= view["length"] == 20
    assert view["won"].name == result["winner"]
    # Older matches, The Hundred and Super Overs have no overs kept.
    for extra in (dict(over_by_over=None), dict(over_by_over=None, is_hundred=True, overs_total=100), dict(overs_total=1, over_by_over={"inn1": [[14], [1]], "inn2": [[], []]})):
        assert summary.draw(summary.from_payload(None, {**data, **extra})).width == board.W


def test_a_summary_that_fails_becomes_the_broadcast_card(monkeypatch):
    def broken(data):
        raise RuntimeError("no art")
    monkeypatch.setattr(summary, "generate", broken)
    assert size(summary_png(), "PNG")[0] > 0


# ── Milestones in a match ────────────────────────────────────────────────

FIELDS = {
    "fifty": dict(player="Sanju Samson", runs=52, balls=29, fours=5, sixes=3),
    "century": dict(player="Sanju Samson", runs=101, balls=48, fours=9, sixes=7),
    "three_fer": dict(player="Trent Boult", wickets=3, runs_conceded=19, bowling_overs="4.0", economy="4.75"),
    "five_fer": dict(player="Trent Boult", wickets=5, runs_conceded=19, bowling_overs="4.0", economy="4.75"),
    "hattrick": dict(player="Trent Boult", wickets=3, runs_conceded=19, bowling_overs="4.0", economy="4.75"),
    "partnership_50": dict(partnership=54, batter1="A One", batter1_runs=31, batter1_balls=18, batter2="B Two", batter2_runs=20, batter2_balls=12),
}
FIELDS["partnership_100"] = FIELDS["partnership_50"]


@pytest.mark.parametrize("event", list(milestone.MOMENTS))
def test_every_milestone_draws_with_and_without_details(event):
    fields = dict(FIELDS.get(event, {}), team=KTK, opponent=AKT, score="142/3", overs="15.2", run_rate="9.26", venue="Eden Gardens")
    for given in (fields, dict(team="Some Other XI", player="प्लेयर")):
        view = milestone.moment(event, given, link.side(None, given["team"]), None)
        assert milestone.draw(view).size == (1280, 720)


def fire(monkeypatch, ctx, picture, rows=(), **kw):
    import database
    query = SimpleNamespace(filter=lambda *a: query, all=lambda: list(rows))
    monkeypatch.setattr(database, "get_session", lambda: SimpleNamespace(query=lambda *a: query, close=lambda: None))
    return asyncio.run(ems.fire_event_media(ctx, 42, "fifty", fields=dict(FIELDS["fifty"], team=KTK), cooldown=False, picture=picture, **kw))


def test_the_card_goes_out_once_instead_of_the_clip(monkeypatch):
    ctx = _Ctx()
    assert fire(monkeypatch, ctx, lambda: b"card", [_row(caption="Well played {player}")])
    assert [name for name, _ in ctx.bot.calls] == ["send_photo"]
    sent = ctx.bot.calls[0][1]
    assert sent["photo"].getvalue() == b"card" and "Sanju Samson" in sent["caption"]


@pytest.mark.parametrize("picture", [None, lambda: None, lambda: 1 / 0])
def test_without_a_card_the_clip_goes_out_as_before(monkeypatch, picture):
    ctx = _Ctx()
    fire(monkeypatch, ctx, picture, [_row(caption="Fifty")])
    assert [name for name, _ in ctx.bot.calls] == ["send_animation"]


def test_a_timed_out_card_is_not_followed_by_a_second_message(monkeypatch):
    ctx = _Ctx()

    async def slow(**kwargs):
        ctx.bot.calls.append(("send_photo", kwargs))
        raise TimedOut()
    ctx.bot.send_photo = slow
    assert fire(monkeypatch, ctx, lambda: b"card", [_row(caption="Fifty")])
    assert len(ctx.bot.calls) == 1


def test_a_card_that_arrived_is_never_followed_by_the_clip(monkeypatch):
    from telegram.error import NetworkError, RetryAfter
    from services import rich_media
    trouble = NetworkError("httpx.ReadError")

    async def rich(*args, strict_transport=False, **kw):
        assert strict_transport
        raise trouble
    monkeypatch.setattr(rich_media, "send", rich)
    monkeypatch.setattr(ems, "milestone_blocks", lambda *a: [{"type": "paragraph"}])
    ctx = _Ctx()
    assert fire(monkeypatch, ctx, lambda: b"card", [_row(caption="Fifty")]) and not ctx.bot.calls
    trouble = RetryAfter(1)                         # refused, so the plain photo goes
    assert fire(monkeypatch, ctx, lambda: b"card", [_row(caption="Fifty")])
    assert [name for name, _ in ctx.bot.calls] == ["send_photo"]
    # The photo went, only its long words didn't.
    ctx = _Ctx()
    monkeypatch.setattr(ems, "milestone_blocks", lambda *a: None)

    async def lost(*args, **kw):
        raise RuntimeError
    monkeypatch.setattr(ems, "send_html", lost)
    assert fire(monkeypatch, ctx, lambda: b"card", [_row(caption="F" * 1100)])
    assert [name for name, _ in ctx.bot.calls] == ["send_photo"]


def test_a_shared_name_never_borrows_a_photo(world, monkeypatch):
    from models import Player
    from PIL import Image
    from services import player_portrait_service as photos
    rows = world.db.query(Player).limit(3).all()
    for row in rows[:2]:
        row.name = "Same Name"
    world.db.commit()
    have = {rows[1].id}
    monkeypatch.setattr(photos, "get_player_portrait", lambda p, include_global=True: Image.new("RGBA", (40, 40), "red") if p.id in have else None)
    assert link.portrait(world.db, name="same name") is not None        # one of the two has one
    assert link.portrait(world.db, player_id=rows[0].id, name="Same Name") is None
    have.add(rows[0].id)
    assert link.portrait(world.db, name="Same Name") is None            # whose is it?
    assert link.portrait(world.db, player_id=rows[0].id) is not None


def test_milestones_say_which_player_it_was():
    from services import cipl_match as cm, milestones
    state = match(**dict(match_id=482, chat_id=-5))
    for p in state["bat_xi"] + state["batting_order"]:
        p["player_id"] = 1000 + p["roster_id"]
    before, first = milestones.snapshot(state), state["batting_order"][0]
    state["bat_stats"][str(first["roster_id"])]["runs"] = 51
    (event, fields), = [e for e in milestones.detect(state, before) if e[0] == "fifty"]
    assert fields["player_id"] == 1000 + first["roster_id"]


def test_a_card_is_drawn_only_for_a_season_seven_tournament(world):
    fields = dict(FIELDS["fifty"], team="Mumbai Masters")
    assert moments.drawer(None, "fifty", fields) is None
    assert moments.drawer(world.tour.id, "match_won", fields) is None
    assert size(moments.drawer(world.tour.id, "fifty", fields)()) == (1280, 720)
    world.tour.special_graphics_type = 2
    world.db.commit()
    link.forget(world.tour.id)
    assert moments.drawer(world.tour.id, "fifty", fields)() is None


# ── The Match Approach board ─────────────────────────────────────────────

def match(**over):
    return build(**{**dict(tournament_id=9, bat_team_name=KTK, bowl_team_name=AKT, bat_team_code="KTK", bowl_team_code="AKT"), **over})


@pytest.fixture()
def on(monkeypatch):
    monkeypatch.setitem(link._known, 9, (float("inf"), True))


def test_the_board_is_for_twenty_over_tournament_matches_in_the_chat():
    assert board.applies(match()) and board.applies(match(overs=6))
    for other in (dict(tournament_id=None), dict(is_letsplay=True), dict(official_event=True), dict(mtest={"day": 1}),
                  dict(mode_name="Challenge Draft"), dict(threetc=True), dict(overs=30), dict(ball_format="The100"),
                  dict(ispl=True, overs=10), dict(standalone_super_over=True), dict(play_mode="app")):
        assert not board.applies(match(**other)), other


def test_no_board_until_the_tournament_is_known_to_wear_the_design():
    assert board.picture_url(match()) is None and board.break_url(match()) is None


def test_every_board_of_a_match_survives_its_link_and_draws(on):
    from services import cipl_match as cm
    state = match(bat_team_name="A" * 60, bowl_team_name="Ž" * 60)
    for innings in (1, 2):
        for over in range(20):
            url = board.picture_url(state, board.BOWLER)
            view = decoded(url)
            assert view and view["m"] == "s7" and view["s"] == [state["total_runs"], state["total_wickets"]]
            if over in (0, 6, 19):
                assert size(ispl_card_image.jpeg_for(url.rsplit("/", 1)[1][:-4]))[0] == board.W
            bowl(state)
            if cm.is_innings_over(state):
                break
        if innings == 1:
            token = board.break_url(state).rsplit("/", 1)[1][:-4]
            assert sum(r["r"] for r in ispl_card_image.decode(token)["rows"]) <= state["total_runs"]
            assert size(ispl_card_image.jpeg_for(token))[0] == board.W
            cm.end_first_innings(state)


def written(monkeypatch, view, draw=board.draw_live):
    """Every word the board writes, in order."""
    said = []
    real = brand.fit
    monkeypatch.setattr(brand, "fit", lambda text, *a, **k: said.append(str(text)) or real(text, *a, **k))
    draw(view, brand.franchise(AKT), brand.franchise(KTK))
    return said


def test_a_batter_and_a_bowler_have_their_whole_line(monkeypatch):
    view = preview.board_view()
    said = written(monkeypatch, view)
    at = said.index("SHREYAS IYER")
    assert said[at:at + 7] == ["SHREYAS IYER", "88", "39", "28", "2", "3", "139.3"]     # overall, runs, balls, 6s, 4s, strike rate
    at = said.index("TRENT BOULT")
    assert said[at:at + 9] == ["TRENT BOULT", "Left-arm Fast", "89", "2", "0", "17", "2", "7", "8.5"]


def test_overs_are_what_has_been_bowled_and_the_pick_names_the_next(monkeypatch):
    said = written(monkeypatch, preview.board_view())
    assert "14.0/20" in said and "15/20" not in said and "LAST OVER" not in said
    assert "OVER 14" in said and any(str(words).endswith("PICK YOUR BATTING APPROACH FOR OVER 15") for words in said)


def test_bowling_attributes_come_from_the_player(on):
    state = match()
    bowl(state, 2)
    state["current_bowler"] = next(p for p in state["bowl_xi"] if p["roster_id"] == state["bowl_xi"][-1]["roster_id"])
    state["current_bowler"].update(bowl_hand="Left", bowl_style="Medium Pacer")
    state["bowl_stats"].setdefault(str(state["current_bowler"]["roster_id"]), {})["maidens"] = 2
    shown = decoded(board.picture_url(state, board.BAT))["bowl"][0]
    assert shown["st"] == "Left-arm Medium Pacer" and shown["m"] == 2
    state["current_bowler"].update(bowl_hand="", bowl_style="")
    assert decoded(board.picture_url(state, board.BAT))["bowl"][0]["st"] == ""


@pytest.mark.parametrize("changed", [
    {"n": 1, "o": 1, "ov": "0.0", "s": [0, 0], "c": None, "p": None, "par": None, "w": None, "bowl": [], "l": [], "or": [], "ow": [], "gor": None},
    {"n": 20, "o": 20, "ov": "19.0", "s": [312, 9], "or": [36] * 19, "ow": [3] * 19, "turn": None, "tag": "Final over"},
    {"l": ["1", "WD", "4", "NB", "6", "2WD", "1", "W", "0", "NB+W", "LB", "6"], "pitch": "A pitch nobody has heard of"},
])
def test_unusual_matches_fit_on_the_card(changed):
    view = {**preview.board_view(), **changed}
    for people in (view["bat"], view["bat"][:1]):
        image = board.draw_live({**view, "bat": people}, brand.side("Some Other XI", code="SOX"), brand.franchise(KTK))
        assert image.width == board.W and image.height < 1400
        assert image.getpixel((image.width // 2, image.height - 3)) != (0, 0, 0)      # the ground reaches the foot


def test_an_old_drawing_is_refused_so_the_text_card_is_used(on):
    view = decoded(board.picture_url(match()))
    assert board.jpeg({**view, "v": board.VERSION + 1}) is None


def test_the_chat_match_asks_for_this_board(on):
    import handlers.cipl_play as cp
    assert decoded(cp._cipl_picture_url(match(), board.BAT))["m"] == "s7"
    assert cp._cipl_board(build()).__name__ == "services.cipl_card_image"


# ── Tournament milestones ────────────────────────────────────────────────

def test_a_mark_counts_once_when_it_is_passed():
    assert season.crossed(249, 250, (250, 500)) == 250 and season.crossed(250, 260, (250, 500)) is None
    assert season.crossed(240, 510, (250, 500)) == 500
    assert [season.ordinal(n) for n in (1, 2, 3, 4, 11, 12, 21, 112)] == ["1ST", "2ND", "3RD", "4TH", "11TH", "12TH", "21ST", "112TH"]


def history(world):
    from models import TournamentMatch, TournamentPlayerStats
    matches = [m.match_id for m in world.db.query(TournamentMatch).filter_by(tournament_id=world.tour.id, status="completed").order_by(TournamentMatch.completed_at)]
    totals = {p.player_name if hasattr(p, "player_name") else p.name: p for p in world.db.query(TournamentPlayerStats).filter_by(tournament_id=world.tour.id)}
    return matches, totals


def test_season_marks_agree_with_the_leaderboard(world, monkeypatch):
    monkeypatch.setitem(season.FIGURES, "bat_runs", ("RUNS", (50, 100, 150, 200), "MOST RUNS"))
    monkeypatch.setattr(season, "MOST", 99)
    matches, totals = history(world)
    passed = {}
    for number in matches:
        for item in season.reached(world.db, number)[1]:
            if item.unit == "RUNS" and item.player_id:
                passed.setdefault(item.name, []).append(item.number)
    assert passed
    for name, player in totals.items():
        most = max((m for m in (50, 100, 150, 200) if m <= player.bat_runs), default=None)
        assert max(passed.get(name, []), default=None) == most, name
        assert len(set(passed.get(name, []))) == len(passed.get(name, []))


def test_nothing_is_announced_for_another_design_or_an_unknown_match(world):
    matches, _ = history(world)
    assert season.reached(world.db, 987654)[1] == []
    world.tour.special_graphics_type = 3
    world.db.commit()
    assert season.reached(world.db, matches[-1])[1] == []


def test_season_cards_reach_the_chat(world, monkeypatch):
    monkeypatch.setitem(season.FIGURES, "bat_runs", ("RUNS", (50, 100), "MOST RUNS"))
    monkeypatch.setattr(season, "SEASON_SIXES", 5)
    from services import scorecard_delivery
    sent = []

    async def send(bot, chat_id, build_photo, caption=None, **kw):
        sent.append((chat_id, size(build_photo().getvalue()), caption))
    monkeypatch.setattr(scorecard_delivery, "send_photo_with_retry", send)
    asyncio.run(season.announce(None, -5, history(world)[0][-1]))
    assert 1 <= len(sent) <= season.MOST
    assert all(chat == -5 and dims == (1280, 720) and world.tour.name in words for chat, dims, words in sent)


# ── Stats HQ ─────────────────────────────────────────────────────────────

def test_the_stats_bot_paints_this_tournament_in_the_design(world):
    assert graphics._look_for(world.db, world.tour) == ("s7", None)
    world.tour.special_graphics_type = 3
    assert graphics._look_for(world.db, world.tour)[0] == "captain"


def standings(count):
    head = ["#", "Team", "P", "W", "L", "PTS", "NRR"]
    names = [e["name"] for e in brand.franchises().values()] + ["Sixteenth XI", "Seventeenth XI"]
    rows = [[str(n + 1), names[n], "14", "7", "7", "14", "+0.100"] for n in range(count)]
    cell = lambda text, header=False: {"text": text, "is_header": header}
    return [{"type": "heading", "text": "🏆 CMU Season 7", "size": 2}, {"type": "paragraph", "text": "Points table"},
            {"type": "table", "cells": [[cell(c, True) for c in head], *[[cell(c) for c in row] for row in rows]]}]


def test_all_fifteen_teams_are_in_the_points_table():
    short, whole = boards.read(standings(15)), boards.read(standings(15), table_rows=16)
    assert len(short.sections[0].rows) == boards.MAX_ROWS < 15
    assert len(whole.sections[0].rows) == 15 and not whole.sections[0].more
    entries = {boards.clean(e["name"]): (n, e["name"], k, "#ffffff") for n, (k, e) in enumerate(brand.franchises().items())}
    cast = SimpleNamespace(key="s7", tour="CMU Season 7", faces={}, logos={}, team=lambda *t: next((entries[x] for x in t if x in entries), None))
    assert size(table.paint(None, whole, cast))[0] == 1280


def test_a_tournament_board_is_headed_by_what_it_shows():
    cast = SimpleNamespace(tour="CMU Season 7")
    of = lambda title, sub: table._titles(SimpleNamespace(title=title, subtitle=sub), cast)
    assert of("CMU Season 7", "Most runs · Top 10") == ("Most runs", ["CMU Season 7", "Top 10"])
    assert of("Virat Kohli", "CMU Season 7") == ("Virat Kohli", ["CMU Season 7"])
    assert of("CMU Season 7", "") == ("CMU Season 7", [])


# ── The admin page ───────────────────────────────────────────────────────

def test_the_admin_can_choose_and_preview_it(world, monkeypatch):
    import admin
    monkeypatch.setattr(admin, "get_session", world.factory)
    monkeypatch.setitem(admin.app.config, "TESTING", True)
    monkeypatch.setitem(admin.app.config, "WTF_CSRF_ENABLED", False)
    client = admin.app.test_client()
    with client.session_transaction() as held:
        held["admin"] = True
    tour_id = world.tour.id
    world.tour.special_graphics_enabled = False
    world.db.commit()
    where = f"/tournaments/{tour_id}"
    assert "The New Era" in client.get(where).get_data(as_text=True)
    assert client.post(where, data=dict(action="save_graphics", special_graphics_enabled="4")).status_code == 302
    world.db.expire_all()
    assert link.enabled(world.tour)
    picture = client.get(f"{where}/summary-preview.png?variant=4")
    assert picture.status_code == 200 and size(picture.data)[0] == board.W
    monkeypatch.setattr(link, "stars_without_photo", lambda *a, **k: [dict(id=41, name="Star Batter", team=KTK, why="612 runs")])
    page = client.get(where).get_data(as_text=True)
    assert "/players/41/edit" in page and "Star Batter" in page
    page = client.get(f"{where}/summary-preview.html?variant=4")
    assert page.status_code == 200 and page.data.count(b"data:image/") == 20
    world.tour.kind = "letsplay"
    world.db.commit()
    assert client.get(f"{where}/summary-preview.png?variant=4").status_code == 404


# ── The award and the scorecards ─────────────────────────────────────────

def finished(**over):
    from services import cipl_match as cm
    state = match(**{**dict(match_id=482, chat_id=-5), **over})
    bowl(state, 20)
    cm.end_first_innings(state)
    while not cm.is_innings_over(state):
        bowl(state)
    return state, cm.compute_result(state)


def best_of(state, result):
    from handlers.cipl_play import _cipl_potm_select
    return _cipl_potm_select(state, result.get("winner"))


def test_the_scorecards_carry_the_whole_innings(on):
    from services.s7 import scorecard
    state, _ = finished()
    made = scorecard.cards(state)
    assert [(c["innings"], c["card_type"]) for c in made] == [(1, "batting"), (1, "bowling"), (2, "batting"), (2, "bowling")]
    totals = {1: (state["inn1_runs"], state["inn1_wickets"]), 2: (state["total_runs"], state["total_wickets"])}
    for card in made:
        data, (runs, wickets) = card["payload"], totals[card["innings"]]
        if card["card_type"] == "batting":
            assert (data["total_runs"], data["total_wickets"]) == (runs, wickets)
            assert sum(p["runs"] for p in data["batsmen_rows"]) + data["extras_dict"]["total"] == runs
            assert sum(p["status"] == "out" for p in data["batsmen_rows"]) == wickets == len(data["fall_of_wickets"])
            assert [w for w, *_ in data["fall_of_wickets"]] == list(range(1, wickets + 1))
            assert len(data["batsmen_rows"]) == 11
        else:
            assert (data["opp_score"], data["opp_wickets"]) == (runs, wickets) and sum(data["over_runs"]) == runs
        view = scorecard.view_of(None, card["card_type"], data)
        image = (scorecard.draw_batting if card["card_type"] == "batting" else scorecard.draw_bowling)(view)
        assert image.width == board.W and image.height < 2500


@pytest.mark.parametrize("card_type", ["batting", "bowling"])
def test_the_fullest_scorecard_fits_the_ground(card_type):
    from services.s7 import scorecard
    bats = [dict(name="A" * 40, rating=99, runs=300, balls=120, fours=30, sixes=30, status="out", dismissal="c " + "B" * 60) for _ in range(11)]
    bowls = [dict(name="A" * 40, rating=99, style="Left-arm Wrist Spin", overs="4", maidens=1, dots=20, runs_conceded=70, wickets=1, economy=17.5) for _ in range(11)]
    view = scorecard.view_of(None, card_type, dict(
        team_name="X", opponent_name="Y", total_runs=399, total_wickets=10, opp_score=399, opp_wickets=10, overs_str="19.5", opp_overs="19.5",
        batsmen_rows=bats, bowlers_rows=bowls, fall_of_wickets=[[i, 30 * i, "19.5"] for i in range(1, 11)], over_runs=[20] * 20, over_wickets=[0] * 20, overs_total=20))
    image = (scorecard.draw_batting if card_type == "batting" else scorecard.draw_bowling)(view)
    assert image.height < 2500


def test_a_stored_scorecard_is_redrawn_in_the_season_look_only_for_this_tournament(world):
    from services import scorecard_delivery as sd
    from services.s7 import scorecard
    state, _ = finished(tournament_id=world.tour.id)
    card = scorecard.cards(state)[0]
    assert size(sd.render_card("batting", card["payload"]))[0] == board.W
    world.tour.special_graphics_type = 3
    world.db.commit()
    link.forget()
    assert size(sd.render_card("batting", card["payload"]), "PNG")[0] == 1600


def test_the_award_shows_what_the_player_did(on, monkeypatch):
    from services.s7 import award
    state, result = finished()
    best = best_of(state, result)
    view = award.view_of(None, state, result, best)
    assert view["name"] == best["name"] and view["who"].name == best["team"]
    if view["bat"]:
        assert (view["bat"]["r"], view["bat"]["b"]) == (best["bat"]["runs"], best["bat"]["balls"])
    assert result["winner"].upper() in view["result"] or result["tie"]
    assert award.draw(view).width == board.W
    both = {**best, "bat": dict(runs=12, balls=9, out=True), "bowl": dict(balls=24, runs=19, wickets=4, dots=13)}
    assert award.view_of(None, state, result, both)["lead"] == ("4/19", "IN 4 OVERS")
    assert award.view_of(None, state, dict(tie=False, winner=KTK, margin_text="won on boundary count"), both)["result"].endswith("WON ON BOUNDARY COUNT")


def test_after_a_match_the_award_and_an_album_reach_the_chat(world, monkeypatch):
    from services import scorecard_delivery as sd
    from services.s7 import award
    state, result = finished(tournament_id=world.tour.id)
    said, albums = [], []

    async def send(bot, chat_id, photo, caption=None, **kw):
        said.append((chat_id, size(photo().getvalue()), caption))
        return object()

    class Bot:
        async def send_media_group(self, chat_id, media):
            albums.append((chat_id, [m.caption for m in media]))
            return [SimpleNamespace(photo=[SimpleNamespace(file_id=f"f{i}")]) for i, _ in enumerate(media)]
    monkeypatch.setattr(sd, "send_photo_with_retry", send)
    monkeypatch.setattr(sd, "_potm_card_enabled", lambda: True)
    run = lambda: asyncio.run(award.after_match(Bot(), -5, state, result, best_of(state, result)))
    assert run() and len(said) == 1 and best_of(state, result)["name"] in said[0][2]
    assert albums[0][0] == -5 and len(albums[0][1]) == 4 and KTK in albums[0][1][0]
    # Kept for /lastscorecard, with the pictures Telegram already has.
    kept = sd.load_cards(482)
    assert [c["file_id"] for c in kept] == ["f0", "f1", "f2", "f3"]
    world.tour.special_graphics_type = 3
    world.db.commit()
    link.forget()
    assert not run() and len(said) == len(albums) == 1


# ── Match day ────────────────────────────────────────────────────────────

def pair(world, first=0, second=1):
    from models import TournamentTeam
    teams = world.db.query(TournamentTeam).filter_by(tournament_id=world.tour.id).order_by(TournamentTeam.sort_order).all()
    return teams[first], teams[second]


def test_the_match_day_card_agrees_with_the_table_and_the_results(world):
    from models import TournamentMatch
    from services import tournament_service
    from services.cl_tournament_view import team_form
    from services.s7 import matchday
    a, b = pair(world)
    view = matchday.view_of(world.db, world.tour, a.name.upper(), b.name, pitch="Flat", stadium="Eden Gardens")
    order = [t.id for t in tournament_service.points_table(world.db, world.tour.id)]
    for team, row, form in zip((a, b), view["rows"], view["form"]):
        assert row["place"] == season.ordinal(order.index(team.id) + 1) and f"{team.points} points" in row["line"]
        assert form == team_form(world.db, world.tour.id, team.id)[::-1]
    met = world.db.query(TournamentMatch).filter_by(tournament_id=world.tour.id, team1_id=a.id, team2_id=b.id, status="completed").all()
    assert sum(view["met"]) == len(met) == 1 and view["met"][0] == sum(m.winner_team_id == a.id for m in met)
    assert view["title"] == ("MATCH DAY", "ROUND 4") and not view["final"] and view["right"][0] == "MATCH 7"
    assert "Flat pitch" in view["foot"] and matchday.draw(view).width == board.W
    assert matchday.view_of(world.db, world.tour, a.name, "Nobody") is None


def test_the_final_has_its_own_card(world):
    from models import TournamentMatch
    from services.s7 import matchday
    a, b = pair(world, 2, 3)
    world.db.add(TournamentMatch(tournament_id=world.tour.id, team1_id=a.id, team2_id=b.id, status="scheduled", stage="final", round_no=2, match_no=10))
    world.db.commit()
    view = matchday.view_of(world.db, world.tour, a.name, b.name)
    assert view["final"] and "FINAL" in matchday.caption(view) and matchday.draw(view).width == board.W


def test_the_match_day_card_never_holds_up_the_toss(world, monkeypatch):
    from services import scorecard_delivery as sd
    from services.s7 import matchday
    a, b = pair(world)
    draft = dict(is_tournament=True, tournament_id=world.tour.id, host_team=a.name, target_team=b.name, chat_id=-5, pitch_type="Flat")
    sent = []

    async def send(bot, chat_id, photo, caption=None, **kw):
        await asyncio.sleep(slow)
        sent.append(size(photo().getvalue()))
        return SimpleNamespace(message_id=77)
    monkeypatch.setattr(sd, "send_photo_with_retry", send)
    slow = 0
    asyncio.run(matchday.before_toss(SimpleNamespace(bot=None), draft))
    assert len(sent) == 1 and draft["matchday_msg_id"] == 77
    monkeypatch.setattr(matchday, "PATIENCE", .05)
    slow = .3

    async def late():
        await matchday.before_toss(SimpleNamespace(bot=None), draft)
        assert len(sent) == 1               # the toss goes on
        await asyncio.gather(*matchday._running)
    asyncio.run(late())
    assert len(sent) == 2
    # Called off while the card was on its way: it goes too. Before that: it never comes.
    gone = []

    async def delete(chat_id, message_id):
        gone.append(message_id)

    async def off(at):
        bot = SimpleNamespace(delete_message=delete, send_message=None)
        call = dict(draft)
        await matchday.before_toss(SimpleNamespace(bot=bot), call)
        await asyncio.sleep(at)
        call["called_off"] = True
        await asyncio.gather(*matchday._running)
    asyncio.run(off(.1))
    assert gone == [77] and len(sent) == 3
    sent.pop()
    world.tour.special_graphics_type = 3
    world.db.commit()
    link.forget()
    asyncio.run(matchday.before_toss(SimpleNamespace(bot=None), draft))
    assert len(sent) == 2


# ── Playoffs ─────────────────────────────────────────────────────────────

@pytest.fixture()
def knockout(world):
    """The seeded league with its last match simulated and the semi-finals drawn."""
    from models import TournamentMatch
    from services import knockout_service, tournament_service as TS
    play = lambda stage: [TS.simulate_fixture(world.db, fx.id, "1") for fx in world.db.query(TournamentMatch).filter_by(
        tournament_id=world.tour.id, stage=stage, status="scheduled").order_by(TournamentMatch.id).all()]
    play("league")
    if not world.tour.knockout_generated:
        knockout_service.generate_knockout(world.db, world.tour.id)
    world.db.commit()
    world.play = play
    return world


def test_the_bracket_fills_in(knockout):
    from services import bracket_image
    from services.s7 import playoffs
    view = playoffs.view_of(knockout.db, knockout.tour)
    assert [len(column) for column in view["rounds"]] == [2, 1] and view["champion"] is None
    assert all(who is None for who, *_ in view["rounds"][1][0]["sides"]) and not any(lit for *_, lit, _ in view["lines"])
    assert sorted(slot for _, _, slot, _, _ in view["lines"]) == [0, 1]
    assert size(bracket_image.render(knockout.db, knockout.tour))[0] == board.W
    knockout.play("semifinal")
    view = playoffs.view_of(knockout.db, knockout.tour)
    winners = [who.name for match in view["rounds"][0] for who, _, _, won in match["sides"] if won]
    assert sorted(winners) == sorted(who.name for who, *_ in view["rounds"][1][0]["sides"]) and all(lit for *_, lit, _ in view["lines"])
    assert playoffs.champions(knockout.db, knockout.tour) is None
    knockout.play("final")
    view = playoffs.view_of(knockout.db, knockout.tour)
    assert view["champion"].name in winners and size(bracket_image.render(knockout.db, knockout.tour))[0] == board.W


def test_a_simulated_match_keeps_its_overs():
    import json
    from types import SimpleNamespace as N
    from services import tournament_simulation_cards as sims
    ball = lambda innings, runs, wicket=False, legal=True: dict(innings=innings, team_runs=runs, wicket=wicket, legal=legal, rid=1, batter="A", bowler="B")
    deliveries = [ball(1, 1)] * 5 + [ball(1, 1, legal=False), ball(1, 4)] + [ball(1, 1, legal=False), ball(1, 0, True)] + [ball(2, 6)] * 2
    lines = [dict(name=f"{side}{i}", roster_id=i, batting_first=side == "A", record_detail=dict(simulated=True, deliveries=deliveries)) for side in "AB" for i in range(11)]
    lines[0].update(bat_runs=11, bat_balls=7, bat_out=True, bowl_runs=12, bowl_balls=2)
    lines[11].update(bat_runs=12, bat_balls=2, bowl_runs=11, bowl_balls=7, bowl_wickets=1)
    fixture = N(id=1, match_no=1, scorecard_json=json.dumps(lines), result_text="", pitch_type=None, venue=None, season_number=7,
                inn1_runs=11, inn1_wickets=1, inn1_balls=7, inn2_runs=12, inn2_wickets=0, inn2_balls=2)
    first, second = (N(id=i, name=name, challenge_team_id=None) for i, name in ((1, KTK), (2, "Bihar Babuaans")))
    made = sims.build(N(id=1, name="CMU Season 7", overs=2), fixture, first, second)
    assert made["summary"]["over_by_over"] == {"inn1": [[10, 1], [0, 1]], "inn2": [[12], [0]]}


def test_other_brackets_keep_the_plain_picture(knockout, monkeypatch):
    from services import bracket_image
    from services.s7 import playoffs
    monkeypatch.setattr(playoffs, "MOST_IN_ROUND", 1)
    size(bracket_image.render(knockout.db, knockout.tour), "PNG")
    monkeypatch.undo()
    knockout.tour.special_graphics_type = 3
    size(bracket_image.render(knockout.db, knockout.tour), "PNG")


def test_the_champions_card_tells_their_season(knockout, monkeypatch):
    from models import TournamentMatch, TournamentPlayerStats
    from services import scorecard_delivery as sd, tournament_service, tournament_watch as watch
    from services.s7 import playoffs
    knockout.play("semifinal")
    knockout.tour.announce_chat_id = -77
    watch.tick(knockout.db, knockout.tour)              # the first look is silent
    knockout.play("final")
    team = tournament_service.tournament_champion(knockout.db, knockout.tour.id)
    view = playoffs.champions_view(knockout.db, knockout.tour)
    assert view["who"].name == team.name and view["tiles"][0][1].endswith("played")
    most = max(p.bat_runs for p in knockout.db.query(TournamentPlayerStats).filter_by(tournament_id=knockout.tour.id, team_name=team.name))
    assert ("MOST RUNS", f"{most} RUNS") in [(title, value) for title, _, value in view["tiles"]]
    posts = {p.kind: p for p in watch.tick(knockout.db, knockout.tour)}
    assert team.name in posts["champions"].text and size(posts["champions"].photo)[0] == board.W and posts["bracket"].photo
    # A final played in the chat posts its card there instead.
    final = knockout.db.query(TournamentMatch).filter_by(tournament_id=knockout.tour.id, stage="final").one()
    final.match_id, final.is_simulated = knockout.db.query(TournamentMatch).filter(TournamentMatch.match_id.isnot(None)).first().match_id, False
    knockout.db.query(TournamentMatch).filter(TournamentMatch.id != final.id, TournamentMatch.match_id == final.match_id).update({"match_id": None})
    knockout.db.commit()
    assert watch._champions_post(knockout.db, knockout.tour) == []
    sent = []

    async def send(bot, chat_id, photo, caption=None, **kw):
        sent.append((chat_id, caption))
    monkeypatch.setattr(sd, "send_photo_with_retry", send)
    asyncio.run(playoffs.announce(None, -5, final.match_id))
    assert sent and sent[0][0] == -5 and team.name in sent[0][1]


# ── Portraits still to upload ────────────────────────────────────────────

def test_everyone_who_went_in_is_on_the_batting_card():
    from services import cipl_match as cm
    from services.s7 import scorecard
    state = match(**dict(match_id=482, chat_id=-5))
    gone, partner = state["batting_order"][0], state["batting_order"][1]
    row = state["bat_stats"][str(gone["roster_id"])]
    row.update(out=True, dismissal="run out", balls=0, runs=0)          # out without a ball, then an Impact Player took the place
    state["bat_stats"][str(partner["roster_id"])].update(balls=0, runs=0)
    state["next_batsman_idx"] = 3
    names = [p["name"] for p in state["batting_order"]]
    for p in state["bat_xi"]:
        if p["roster_id"] == gone["roster_id"]:
            p["active"] = False
    cm.end_first_innings(state)
    state["bat_stats"][str(state["batting_order"][0]["roster_id"])].update(balls=6, runs=30)
    cards = [c["payload"]["batsmen_rows"] for c in scorecard.cards(state) if c["card_type"] == "batting"]
    first, second = ({r["name"]: r["status"] for r in rows} for rows in cards)
    assert list(first)[:3] == names[:3] and [first[n] for n in names[:4]] == ["out", "not_out", "not_out", "dnb"]
    # The other opener stood at the far end of a chase won in one over.
    assert list(second.values())[:3] == ["not_out", "not_out", "dnb"]


def test_a_new_design_redraws_the_innings_cards_too(world):
    from models import MatchScorecardImage as Card
    from services import scorecard_delivery as sd
    held = [Card(match_id=history(world)[0][-1], chat_id=-5, card_type=kind, innings=1, file_id="old", payload_json="{}", sort_order=n) for n, kind in enumerate(sd.CARD_TYPES)]
    world.db.query(Card).delete()
    world.db.add_all(held)
    world.db.commit()
    left = lambda: {k for k, in world.db.query(Card.card_type).filter(Card.file_id.isnot(None))}
    sd.invalidate_tournament_summary_cache(world.db, world.tour.id)
    assert left() == {"batting", "bowling"}
    sd.invalidate_tournament_summary_cache(world.db, world.tour.id, innings=True)
    assert left() == set()


def test_the_admin_sees_which_stars_have_no_photo(world, on_disk_portrait):
    from models import Player, TournamentPlayerStats
    rows = world.db.query(TournamentPlayerStats).filter_by(tournament_id=world.tour.id).order_by(TournamentPlayerStats.bat_runs.desc()).limit(2).all()
    for row in rows:
        player = world.db.get(Player, row.player_id) if row.player_id else None
        if player is None:
            player = Player(name=row.name, rating=80, category="Batsman", country="India", bat_hand="Right", bowl_hand="Right", bowl_style="Medium Pacer", bat_rating=80, bowl_rating=20)
            world.db.add(player)
            world.db.flush()
            row.player_id = player.id
        player.image_url = None
    world.db.commit()
    names = [star["name"] for star in link.stars_without_photo(world.db, world.tour)]
    assert {row.name for row in rows} <= set(names)
    world.db.get(Player, rows[0].player_id).image_url = on_disk_portrait
    world.db.commit()
    left = link.stars_without_photo(world.db, world.tour)
    assert rows[0].name not in [star["name"] for star in left] and rows[1].player_id in [star["id"] for star in left]
    assert next(star for star in left if star["id"] == rows[1].player_id)["why"].startswith(f"{rows[1].bat_runs} runs")
    world.tour.special_graphics_type = 3
    assert link.stars_without_photo(world.db, world.tour) == []


@pytest.fixture()
def on_disk_portrait(tmp_path):
    path = tmp_path / "star.png"
    Image.new("RGBA", (40, 60), (200, 30, 30, 255)).save(path)
    return str(path)
