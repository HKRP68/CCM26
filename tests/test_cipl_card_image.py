"""The league match ground pictures: which matches get them, what they show,
when they are sent and how they fail."""

import asyncio
import copy
import io
import json
import random
from types import SimpleNamespace

import pytest
from PIL import Image
from telegram.error import BadRequest

import handlers.cipl_play as cp
from services import (cipl_card_image as card, cipl_match as cm, config_service, ispl_card_image,
                      ispl_card_sender, rich_message as R)
from tests.test_ispl_card_image import Bot
from tools.cipl_card_samples import eleven

MID, HOST, GUEST = 77, 11, 22


def build(**over):
    random.seed(4)
    args = dict(match_id=MID, overs=20, bat_user_id=1, bowl_user_id=2, bat_user_tg=HOST, bowl_user_tg=GUEST,
                bat_xi=eleven("CSK", 100), bowl_xi=eleven("RR", 200), bat_team_name="Chennai Super Kings",
                bowl_team_name="Rajasthan Royals", chat_id=-100, pitch_type="Dusty", bat_team_code="CSK",
                bowl_team_code="RR", rng_seed=4)
    extra = {k: over.pop(k) for k in list(over) if k not in args and k not in ("ball_format", "ispl")}
    state = cm.build_cipl_state(**{**args, **over})
    state["user_names"] = {str(HOST): "Ana", str(GUEST): "Bo"}
    state["league_key"] = "ipl"
    return {**state, **extra}


def bowl(state, overs=1):
    for _ in range(overs):
        if cm.is_innings_over(state):
            return
        state["current_bowler"] = cm.eligible_bowlers(state)[0]
        state["bowling_approach"] = state["batting_approach"] = "balanced"
        cm.simulate_over(state)


def decoded(url):
    return ispl_card_image.decode(url.rsplit("/", 1)[1][:-4]) if url else None


@pytest.fixture(autouse=True)
def on(monkeypatch):
    monkeypatch.setenv("BOT_TOKEN", "1:test")
    monkeypatch.setattr(config_service, "get_cipl_graphic_card", lambda chat_id, read=True: True)
    monkeypatch.setattr(card, "prepare", lambda state: None)
    monkeypatch.setattr(ispl_card_image, "_refused", {})
    monkeypatch.setattr(card, "_sides", {})
    monkeypatch.setattr(card, "_logos", {})
    ispl_card_sender._file_ids.clear()
    R.reset_support_latch()


# ── Which matches ────────────────────────────────────────────────────────

def test_league_matches_get_it_and_every_other_mode_keeps_its_card():
    assert card.applies(build())
    assert card.applies(build(is_bot_match=True)) and card.applies(build(overs=6))
    for other in (dict(is_letsplay=True), dict(tournament_id=3), dict(official_event=True), dict(mtest={"day": 1}),
                  dict(mode_name="Challenge Draft"), dict(t20_championship=1), dict(threetc_board={}, threetc=True),
                  dict(overs=30), dict(ball_format="The100"), dict(ispl=True, overs=10), dict(league_key=None),
                  dict(standalone_super_over=True), dict(play_mode="app")):
        assert not card.applies(build(**other)), other


def test_the_switch_can_be_kept_to_one_group(monkeypatch):
    monkeypatch.undo()
    rows = {"cipl_graphic_card": True, "cipl_graphic_chats": "-100, -200"}
    fresh = lambda: monkeypatch.setattr(config_service, "_CIPL_CARD_CACHE",
                                        {"on": None, "chats": frozenset(), "loaded_at": float("-inf")})
    monkeypatch.setattr(config_service, "_refresh", lambda **kw: rows)
    fresh()
    assert config_service.get_cipl_graphic_card(-100) and not config_service.get_cipl_graphic_card(-300)
    rows["cipl_graphic_chats"] = None
    fresh()
    assert config_service.get_cipl_graphic_card(-300)
    rows["cipl_graphic_card"] = None        # never saved
    fresh()
    assert not config_service.get_cipl_graphic_card(-100)


def test_a_failed_settings_read_keeps_the_test_group(monkeypatch):
    monkeypatch.undo()
    cache = {"on": True, "chats": frozenset({"-100"}), "loaded_at": float("-inf")}
    monkeypatch.setattr(config_service, "_CIPL_CARD_CACHE", cache)

    def broken(**kw):
        raise RuntimeError("database away")
    monkeypatch.setattr(config_service, "_refresh", broken)
    assert config_service.get_cipl_graphic_card(-100) and not config_service.get_cipl_graphic_card(-300)


# ── What it shows ────────────────────────────────────────────────────────

def test_the_bar_asks_the_side_whose_pick_it_is():
    state = build()
    bowl(state, 3)
    last = str(state["prev_bowler_rid"])
    asking = decoded(card.picture_url(state, card.BOWLER))
    assert asking["turn"] == card.BOWLER and not asking["now"]
    state["current_bowler"] = next(p for p in cm.eligible_bowlers(state) if str(p["roster_id"]) != last)
    chosen = decoded(card.picture_url(state, card.BAT))
    assert chosen["now"] and chosen["bowl"][0]["n"] == state["current_bowler"]["name"]
    assert chosen["s"] == [state["total_runs"], state["total_wickets"]]
    assert decoded(card.picture_url(state))["turn"] is None


def test_the_chase_is_measured_against_the_first_innings():
    state = build()
    bowl(state, 20)
    cm.end_first_innings(state)
    bowl(state, 4)
    view = decoded(card.picture_url(state, card.BOWLER))
    assert view["c"]["then"][0] == sum(state["inn1_over_runs"][:4])
    assert view["c"]["target"] == state["inn1_runs"] + 1 and view["par"] is None


def test_the_innings_card_adds_up():
    state = build()
    bowl(state, 20)
    view = decoded(card.break_url(state))
    assert sum(r["r"] for r in view["rows"]) + view["x"] == view["s"][0] == state["total_runs"]
    assert sum(bool(r["how"]) for r in view["rows"]) == view["s"][1]
    assert view["x"] == state["extras_total"]
    assert all(0 <= r["in"] <= r["to"] for r in view["rows"])


def test_a_chase_past_an_all_out_innings_is_measured_against_its_total():
    state = build()
    bowl(state, 20)
    cm.end_first_innings(state)
    # All out 3 balls into the third over.
    state.update(inn1_runs=21, inn1_wickets=10, inn1_overs="2.3", inn1_balls=15, inn1_over_runs=[8, 9, 4],
                 target=400)
    seen = []
    for _ in range(4):
        bowl(state)
        seen.append(decoded(card.picture_url(state, card.BOWLER))["c"]["then"])
    assert [runs for runs, _ in seen] == [8, 17, 21, 21] and seen[2][1] == 10


def test_a_batter_never_needed_did_not_bat():
    state = build()
    bowl(state, 20)
    # As the engine leaves a wicket off the last ball: nobody walks in.
    order, bats = state["batting_order"], state["bat_stats"]
    went_in = state["next_batsman_idx"]
    assert went_in < len(order)
    gone = order[state["striker_idx"]]
    bats[str(gone["roster_id"])]["out"] = True
    state["total_wickets"] += 1
    state["fow"].append((state["total_runs"], state["total_wickets"], gone["name"], "20.0"))
    view = decoded(card.break_url(state))
    assert len(view["rows"]) == went_in and len(view["dnb"]) == len(order) - went_in
    # One who came in and faced nothing still batted.
    bats[str(order[went_in - 1]["roster_id"])].update(balls=0, runs=0, out=False)
    assert len(decoded(card.break_url(state))["rows"]) == went_in


@pytest.mark.parametrize("raw, shown", [("[1↔️]", "WD"), ("[5↔️]", "5WD"), ("[7 🅽🅱 ]", "7NB"), ("4", "4"),
                                        ("[1↔️]+W", "WD+W"), ("W", "W"), ("LB", "LB")])
def test_balls_are_written_without_emoji(raw, shown):
    assert card._mark(raw) == shown


@pytest.mark.parametrize("pitch", list(card.SURFACES))
def test_every_card_of_a_match_draws(pitch):
    state = build(pitch_type=pitch, overs=6)
    for _ in range(2):
        while not cm.is_innings_over(state):
            url = card.picture_url(state, card.BOWLER)
            assert Image.open(io.BytesIO(ispl_card_image.jpeg_for(url.rsplit("/", 1)[1][:-4]))).width == card.WIDTH
            bowl(state)
        if state["innings"] == 1:
            assert Image.open(io.BytesIO(card.jpeg(decoded(card.break_url(state))))).width == card.WIDTH
            cm.end_first_innings(state)


def test_hard_names_long_overs_and_a_last_batter_draw():
    state = build()
    bowl(state, 2)
    state["batting_order"][state["striker_idx"]]["name"] = "Venkatanarasimharajuvaripeta Subramaniam"
    state["batting_order"][state["non_striker_idx"]]["name"] = "रोहित"
    state["bat_team_name"], state["bat_team_code"] = "🔥", ""
    state["last_over_timeline"] = ["[5↔️]", "[7 🅽🅱 ]", "[1↔️]+W", "W", "LB"] * 3
    assert card.jpeg(decoded(card.picture_url(state, card.PLAN)))
    state["last_man"] = True
    view = decoded(card.picture_url(state, card.BAT))
    assert len(view["bat"]) == 1 and card.jpeg(view)


def test_two_sides_in_one_colour_are_told_apart():
    a, b = card.paints(["#0b57b7", "#1048a0"])
    assert sum(abs(x - y) for x, y in zip(a, b)) > 130


# ── Colours and logos from the database ──────────────────────────────────

def test_a_teams_own_colour_and_logo_are_used(monkeypatch):
    import database
    from services import card_identity
    monkeypatch.undo()
    monkeypatch.setenv("BOT_TOKEN", "1:test")
    monkeypatch.setattr(config_service, "get_cipl_graphic_card", lambda chat_id, read=True: True)
    monkeypatch.setattr(card, "_sides", {})
    monkeypatch.setattr(card, "_logos", {})
    reads, closed = [], []
    monkeypatch.setattr(database, "get_session", lambda: SimpleNamespace(close=lambda: closed.append(1)))
    monkeypatch.setattr(card_identity, "_challenge_team", lambda s, name, league, challenge_team_id=None: (
        reads.append(challenge_team_id), SimpleNamespace(id=challenge_team_id, primary_color="#123456" if
                                                         challenge_team_id == 5 else None, logo_url="x.png"))[1])
    art = io.BytesIO()
    Image.new("RGB", (900, 900), "lime").save(art, "PNG")
    monkeypatch.setattr(card_identity, "event_logo_png", lambda s, **kw: art.getvalue())
    state = build(challenge_team_by_user={"1": 5, "2": 6}, bowl_team_emoji="🟢")
    card.prepare(state)
    card.prepare(state)
    assert sorted(reads) == [5, 6]          # read once, then kept
    view = decoded(card.picture_url(state, card.BOWLER))
    assert view["colours"] == ["#123456", ispl_card_image.TEAM_COLOURS["🟢"]] and view["lg"] == [5, 6]
    drawn = Image.open(io.BytesIO(card.jpeg(view))).convert("RGB")
    assert drawn.getpixel((98, 94))[1] > 220 and drawn.getpixel((98, 94))[0] < 60
    assert closed


# ── Sending ──────────────────────────────────────────────────────────────

@pytest.fixture
def live(monkeypatch):
    for name in ("_arm_timer", "_cancel_timer"):
        monkeypatch.setattr(cp, name, lambda *a, **k: None)
    monkeypatch.setattr(cp, "_miniapp_row", lambda s: None)
    monkeypatch.setattr(cp, "BOT_THINK_DELAY", 0)

    async def saved(*a, **k):
        return None
    monkeypatch.setattr(cp, "_ss", saved)
    bot = Bot()
    return SimpleNamespace(bot=bot, ctx=SimpleNamespace(bot=bot, job_queue=None, bot_data={}))


def test_each_pick_leads_with_the_picture_and_keeps_mention_and_buttons(live):
    state = build()
    bowl(state, 2)
    asyncio.run(cp._prompt_bowler(live.ctx, MID, state))
    state["current_bowler"] = cm.eligible_bowlers(state)[1]
    asyncio.run(cp._prompt_bowl_approach(live.ctx, MID, state))
    asyncio.run(cp._prompt_bat_approach(live.ctx, MID, state))
    assert len(live.bot.uploads) == 3
    for (_, blocks, payload), button, who in zip(live.bot.calls, ("cipl_bowler_", "cipl_bowlapp_", "cipl_batapp_"),
                                                 (GUEST, GUEST, HOST)):
        assert [b["type"] for b in blocks[:2]] == ["photo", "details"]
        assert f"tg://user?id={who}" in json.dumps(blocks) and button in str(payload["reply_markup"])


def test_a_refused_picture_becomes_the_text_card(live):
    state = build()
    bowl(state, 2)
    live.bot.refuse = BadRequest("Wrong file identifier/HTTP URL specified")
    asyncio.run(cp._prompt_bowler(live.ctx, MID, state))
    delivered = [c for c in live.bot.calls if not c[1]]
    assert len(delivered) == 1 and cm.format_score(state) in str(delivered[0][2])


@pytest.mark.parametrize("why", ["off", "mode", "broken"])
def test_the_text_card_when_there_is_no_picture(live, monkeypatch, why):
    state = build(is_letsplay=why == "mode")
    bowl(state, 1)
    if why == "off":
        monkeypatch.setattr(config_service, "get_cipl_graphic_card", lambda chat_id, read=True: False)
    if why == "broken":
        monkeypatch.setattr(card, "live_view", lambda *a, **k: 1 / 0)
    blocks = cp._approach_card_blocks(state, turn="bowler")
    assert blocks and not any(b["type"] == "photo" for b in blocks)


def test_slow_team_colours_do_not_hold_up_the_match(live, monkeypatch):
    def broken(state):
        raise RuntimeError("database away")
    monkeypatch.setattr(card, "prepare", broken)
    state = build()
    asyncio.run(cp._prompt_bowler(live.ctx, MID, state, first=False))
    assert len(live.bot.uploads) == 1


@pytest.mark.parametrize("known, pictures", [(None, 0), (True, 1)])
def test_a_stuck_database_never_holds_the_event_loop(live, monkeypatch, known, pictures):
    """The settings read hangs: it is waited for off the loop, once, then the
    switch stays as it was last known."""
    import threading
    monkeypatch.undo()
    monkeypatch.setenv("BOT_TOKEN", "1:test")
    for name in ("_arm_timer", "_cancel_timer", "_miniapp_row"):
        monkeypatch.setattr(cp, name, lambda *a, **k: None)
    monkeypatch.setattr(cp, "_ss", lambda *a, **k: asyncio.sleep(0))
    monkeypatch.setattr(config_service, "_CIPL_CARD_CACHE",
                        {"on": known, "chats": frozenset(), "loaded_at": float("-inf")})
    release, readers = threading.Event(), []

    def stuck(**kw):
        readers.append(threading.current_thread())
        release.wait(20)
        raise RuntimeError("database away")
    monkeypatch.setattr(config_service, "_refresh", stuck)
    wait_for = asyncio.wait_for
    monkeypatch.setattr(cp.asyncio, "wait_for", lambda job, timeout: wait_for(job, min(timeout, 0.2)))

    async def play():
        try:
            await cp._prompt_bowler(live.ctx, MID, build(), first=False)
        finally:
            release.set()
    asyncio.run(play())
    assert readers and threading.main_thread() not in readers
    assert len(live.bot.uploads) == pictures and live.bot.calls


def test_the_bot_captains_card_and_the_batting_pick_share_a_picture(live, monkeypatch):
    from services import bot_captain
    state = build(is_bot_match=True, bot_user_id=2, unranked=True)
    bowl(state, 1)
    monkeypatch.setattr(bot_captain, "pick_bowler", lambda s: cm.eligible_bowlers(s)[1])
    monkeypatch.setattr(bot_captain, "pick_bowling_approach", lambda s: "balanced")
    monkeypatch.setattr(bot_captain, "pick_impact_swap", lambda *a: None)
    monkeypatch.setattr(cp, "_get_next_action", lambda *a: asyncio.sleep(0, None))
    asyncio.run(cp._bot_take_the_ball(live.ctx, MID, state))
    assert len(live.bot.uploads) == 1 and live.bot.ways == ["upload", "held"]


def test_the_break_leads_with_the_innings_card(live, monkeypatch):
    state = build()
    bowl(state, 20)
    before = copy.deepcopy(state)

    async def nothing(*a, **k):
        return None
    for name in ("_delete_prev_over", "_prompt_bowler"):
        monkeypatch.setattr(cp, name, nothing)
    asyncio.run(cp._innings_break(live.ctx, MID, state))
    endpoint, blocks, _ = live.bot.calls[-1]
    assert endpoint == "sendRichMessage" and blocks[0]["type"] == "photo"
    assert f"need {before['total_runs'] + 1} to win" in json.dumps(blocks)
    assert "First-innings scorecard" in json.dumps(blocks)


# ── The website setting ──────────────────────────────────────────────────

@pytest.fixture
def site(monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool
    import admin
    from database import Base
    from models import BotChat
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    monkeypatch.setattr(admin, "get_session", factory)
    for key, value in (("TESTING", True), ("WTF_CSRF_ENABLED", False), ("SECRET_KEY", "cipl-card-test")):
        monkeypatch.setitem(admin.app.config, key, value)
    client = admin.app.test_client()
    with client.session_transaction() as held:
        held["admin"] = True
    with factory() as session:
        session.add_all([BotChat(chat_id=-1001, title="Test Den", username="testden"),
                         BotChat(chat_id=-1002, title="Twins"), BotChat(chat_id=-1003, title="Twins")])
        session.commit()

    def saved():
        from models import GameConfig
        with factory() as session:
            row = session.query(GameConfig).first()
            return (row.cipl_graphic_card, row.cipl_graphic_chats) if row else (None, None)
    form = {"scorecard_color_inn1": "#c41e3a", "scorecard_color_inn2": "#00c9a7"}
    yield SimpleNamespace(client=client, saved=saved, form=form,
                          post=lambda **kw: client.post("/settings/scorecard", data={**form, **kw}))
    engine.dispose()


def test_the_page_saves_the_switch_and_the_test_group(site):
    page = site.client.get("/settings/scorecard").get_data(as_text=True)
    assert 'name="cipl_graphic_card" >' in page          # off until ticked
    site.post(cipl_graphic_card="on", cipl_graphic_chats="test den\r\n@TestDen\r\n-55\r\n")
    assert site.saved() == (True, "-1001,-55")
    page = site.client.get("/settings/scorecard").get_data(as_text=True)
    assert 'name="cipl_graphic_card" checked>' in page and "<strong>Test Den</strong>" in page and "-55" in page
    site.post(cipl_graphic_card="on", cipl_graphic_chats="")
    assert site.saved() == (True, "")                    # emptied: every group


@pytest.mark.parametrize("typed", ["No Such Group", "Twins"])
def test_an_unclear_group_is_refused_rather_than_reaching_everyone(site, typed):
    site.post(cipl_graphic_card="on", cipl_graphic_chats="-1001")
    answer = site.post(cipl_graphic_card="on", cipl_graphic_chats=typed)
    assert site.saved() == (True, "-1001") and "chat ID" in answer.get_data(as_text=True)


# ── Every /c[league] command ─────────────────────────────────────────────

@pytest.mark.parametrize("command, code, name", [
    ("cipl", "IPL", "Indian Premier League"), ("cpsl", "PSL", "Pakistan Super League"),
    ("cbbl", "BBL", "Big Bash League"), ("cxyz", "XYZ", "An admin's own league")])
@pytest.mark.parametrize("overs", [20, 5])
def test_every_league_command_gets_the_picture(live, monkeypatch, command, code, name, overs):
    """From the typed command to the opening card, through the real match start."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from database import Base
    from handlers import challenge
    from models import ChallengeLeague
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as session:
        session.add(ChallengeLeague(mode_id=1, name=name, short_code=code, command=f"/{command}", is_active=True))
        session.commit()
        key, shown = challenge.is_challenge_league_command(command, session)
    engine.dispose()
    assert key == code.lower()

    async def nothing(*a, **k):
        return None
    monkeypatch.setattr(cp, "_cleanup_setup_and_announce", nothing)
    from services import tournament_director_delivery
    monkeypatch.setattr(tournament_director_delivery, "schedule_preview", lambda *a: None)
    user = lambda n, tg: SimpleNamespace(id=n, telegram_id=tg, username=None, first_name=f"P{n}", team_name=None)
    asyncio.run(cp.begin_cipl_match(
        live.ctx, -100, SimpleNamespace(id=MID, overs=overs, stadium="Ground"), user(1, HOST), user(2, GUEST),
        eleven("CSK", 100), eleven("RR", 200), "Side A", "Side B", "Dusty", bat_team_code="AAA",
        bowl_team_code="BBB", draft={"league_key": key, "league_name": shown, "conditions": {"day_night": "Night"},
                                     "host": {"tg_id": HOST}, "target": {"tg_id": GUEST},
                                     "host_user_id": 1, "target_user_id": 2}))
    _, blocks, payload = live.bot.calls[-1]
    assert blocks[0]["type"] == "photo" and "cipl_bowler_" in str(payload["reply_markup"])
