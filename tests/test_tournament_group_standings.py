"""Challenge League standings across the bot and MiniApp."""

import asyncio
import re
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from telegram.error import BadRequest


@pytest.fixture
def db():
    from models import Tournament

    engine = create_engine("sqlite://")
    Tournament.metadata.create_all(engine)
    try:
        with Session(engine) as session:
            yield session
    finally:
        engine.dispose()


def tournament(db, name="Champions Cup", command="/champs", **settings):
    from models import ChallengeLeague, ChallengeMode, Tournament

    mode = ChallengeMode(name=name)
    db.add(mode)
    db.flush()
    league = ChallengeLeague(mode_id=mode.id, name=name, tournament_command=command)
    db.add(league)
    db.flush()
    settings.setdefault("league_format", "groups")
    settings.setdefault("group_points_mode", "separate")
    tour = Tournament(name=name, league_id=league.id, status="active",
                      is_active=True, **settings)
    db.add(tour)
    db.flush()
    return tour


def group(db, tour, name, order, prefix, points):
    from models import TournamentGroup, TournamentTeam

    pool = TournamentGroup(tournament_id=tour.id, name=name, sort_order=order)
    db.add(pool)
    db.flush()
    teams = [TournamentTeam(tournament_id=tour.id, group_id=pool.id,
                            name=f"{prefix} {i}", points=pts)
             for i, pts in enumerate(points, 1)]
    db.add_all(teams)
    db.flush()
    return pool, teams


def fixture(db, tour, pool, match_no, a, b, **result):
    from models import TournamentMatch

    db.add(TournamentMatch(tournament_id=tour.id, group_id=pool.id,
                           stage="group", match_no=match_no,
                           team1_id=a.id, team2_id=b.id, **result))


def rich_tables(blocks):
    return [block for block in blocks if block["type"] == "table"]


def html_ranks(text):
    return [int(rank) for rank in re.findall(r"<code>\s*(\d+)[ QE] ", text)]


def test_two_groups_of_seven_keep_ranks_qualification_and_adjustments(db):
    from services import cl_tournament_rich as rich, cl_tournament_view as view
    from services import tournament_webapp
    from services.rich_message_html import render

    tour = tournament(db, schedule_generated=True, knockout_type="groups_top2_sf")
    coast, coastal = group(db, tour, "Coastal <East>", 20, "Coastal", [3, 3, 2, 1, 0, 0, 0])
    hills, hill = group(db, tour, "Hills & Valleys", 10, "Hills", [12, 5, 4, 1, 0, 0, -2])
    hill[0].played, hill[0].won = 6, 6
    hill[0].runs_for, hill[0].balls_for = 150, 120
    hill[0].runs_against, hill[0].balls_against = 125, 120
    hill[6].points_adjust, hill[6].points_adjust_note = -2, "Late XI & eligibility"
    fixture(db, tour, hills, 1, hill[1], hill[2], status="scheduled")
    fixture(db, tour, coast, 2, coastal[1], coastal[2], status="scheduled")
    fixture(db, tour, hills, 3, hill[0], hill[6], status="completed",
            winner_team_id=hill[0].id)

    html = view.render_table(db, tour)
    blocks = rich.table_blocks(db, tour)
    boards = rich_tables(blocks)
    assert [board["caption"]["text"] for board in boards] == [hills.name, coast.name]
    for board in boards:
        assert [cell["text"]["text"] for cell in board["cells"][0]] == [
            "#", "TEAM", "P", "W", "L", "T", "PTS", "NRR"]
        assert [row[0]["text"] for row in board["cells"][1:]] == list("1234567")
    assert boards[0]["cells"][1][1]["text"] == "Hills 1  (Q)"
    assert [cell["text"] for cell in boards[0]["cells"][1][2:6]] == ["6", "6", "0", "0"]
    assert boards[0]["cells"][1][7]["text"] == "+1.250"
    assert boards[0]["cells"][-1][1]["text"] == "Hills 7*  (E)"
    assert html_ranks(html) == list(range(1, 8)) * 2
    assert " 1Q Hills 1" in html and " 7E Hills 7*" in html
    assert html.count("Race for the top 2") == 2
    for body in (html, render(blocks)):
        hill_section, coastal_section = body.split("Coastal &lt;East&gt;")
        assert "Hills &amp; Valleys" in hill_section
        assert "Hills 3:" in hill_section and "Late XI &amp; eligibility" in hill_section
        assert "Coastal 3:" in coastal_section
        assert "Hills 3:" not in coastal_section and "Coastal 3:" not in hill_section

    assert html_ranks(view.render_overview(db, tour)) == list(range(1, 8)) * 2
    assert rich_tables(rich.overview_blocks(db, tour))[1:] == boards
    payload = tournament_webapp.tournament_payload(db, tour)
    assert [table["name"] for table in payload["group_tables"]] == [hills.name, coast.name]
    assert [[row["pos"] for row in table["rows"]] for table in payload["group_tables"]] == [
        list(range(1, 8)), list(range(1, 8))]
    assert payload["group_tables"][0]["rows"][0]["qual"] == "Q"


def test_many_groups_without_results_and_empty_groups(db):
    from services import cl_tournament_rich as rich, cl_tournament_view as view

    tour = tournament(db, schedule_generated=True, knockout_type="groups_top2_sf")
    east, east_teams = group(db, tour, "East", 1, "East", [0] * 10)
    group(db, tour, "North", 0, "North", [0] * 3)
    group(db, tour, "South", 0, "South", [0] * 3)
    group(db, tour, "Reserve", 2, "Reserve", [])
    fixture(db, tour, east, 1, *east_teams[:2], status="scheduled")

    blocks = rich.table_blocks(db, tour)
    boards = rich_tables(blocks)
    assert [board["caption"]["text"] for board in boards] == ["North", "South", "East"]
    assert [block["text"] for block in blocks if block["type"] == "heading"][-1] == "Reserve"
    assert boards[-1]["cells"][-1][0]["text"] == "10"
    assert boards[-1]["cells"][-1][2]["text"] == "0"
    assert boards[-1]["cells"][-1][-1]["text"] == "+0.000"
    html = view.render_table(db, tour)
    assert html_ranks(html) == [1, 2, 3] * 2 + list(range(1, 11))
    assert "0/1 league matches played" in html
    assert "East 10: needs other results" in html
    assert "<b>Reserve</b>\n<i>No teams in this group yet.</i>" in html


@pytest.mark.parametrize(("league_format", "mode"), [
    ("groups", "combined"),
    ("single_rr", "separate"),
])
def test_single_table_modes_keep_overall_positions(db, league_format, mode):
    from services import cl_tournament_rich as rich, cl_tournament_view as view
    from services import tournament_webapp

    tour = tournament(db, league_format=league_format, group_points_mode=mode)
    group(db, tour, "North", 0, "North", [8, 6])
    _, south = group(db, tour, "South", 1, "South", [4, 2])

    assert html_ranks(view.render_table(db, tour)) == [1, 2, 3, 4]
    board, = rich_tables(rich.table_blocks(db, tour))
    assert "caption" not in board
    assert [row[1]["text"] for row in board["cells"][1:]] == [
        "North 1", "North 2", "South 1", "South 2"]
    assert "Top of the table" in view.render_overview(db, tour)
    assert "Position: <b>#3</b> of 4" in view.render_team_stats(db, tour, south[0])
    payload = tournament_webapp.tournament_payload(db, tour)
    assert payload["group_tables"] == []
    assert [row["pos"] for row in payload["table"]] == [1, 2, 3, 4]


def command_update(text, bot=None):
    message = SimpleNamespace(text=text, chat_id=-10042, reply_text=AsyncMock())
    if bot is not None:
        message.get_bot = lambda: bot
    return SimpleNamespace(effective_message=message, message=message,
                           effective_user=SimpleNamespace(id=42))


def test_telegram_commands_and_table_button_scope_the_standings(db, monkeypatch):
    from handlers import challenge, cl_tournament as handler
    from services import rich_message
    from services.rich_message_html import render

    tour = tournament(db)
    group(db, tour, "North", 0, "North", [8, 6])
    _, south = group(db, tour, "South", 1, "South", [4, 2])
    south[0].points_adjust, south[0].points_adjust_note = -1, "Late lineup"
    db.commit()
    monkeypatch.setattr(handler, "get_session", lambda: Session(db.get_bind()))
    monkeypatch.setattr(challenge, "get_session", lambda: Session(db.get_bind()))
    monkeypatch.setattr(rich_message.config, "RICH_TEXT_ENABLED", True)
    bot = SimpleNamespace(_post=AsyncMock(return_value={
        "message_id": 1, "date": 0, "chat": {"id": -10042, "type": "group"},
    }))
    native = command_update("/cttable", bot)
    asyncio.run(handler.cttable_handler(native, SimpleNamespace()))
    native.effective_message.reply_text.assert_not_awaited()
    endpoint, payload = bot._post.await_args.args
    assert endpoint == "sendRichMessage"
    assert len(rich_tables(payload["rich_message"]["blocks"])) == 2

    old_bot = SimpleNamespace(_post=AsyncMock(side_effect=BadRequest("Method not found")))
    for command, entry in (("/ctpoints", handler.cttable_handler),
                           ("/ctour", handler.ctour_handler)):
        update = command_update(command, old_bot)
        asyncio.run(entry(update, SimpleNamespace()))
        msg = update.effective_message.reply_text.await_args
        assert msg.kwargs["parse_mode"] == "HTML"
        assert html_ranks(msg.args[0]) == [1, 2, 1, 2]

    for entry in (handler.clsd_handler, handler.teamtourstats_handler):
        update = command_update("/team South 1", bot)
        asyncio.run(entry(update, SimpleNamespace(args=["South", "1"])))
        body = render(bot._post.await_args.args[1]["rich_message"]["blocks"])
        assert "<b>#1</b> of 2 in South" in body
        if entry is handler.teamtourstats_handler:
            assert "Late lineup" in body
        update = command_update("/team South 1")
        asyncio.run(entry(update, SimpleNamespace(args=["South", "1"])))
        assert "<b>#1</b> of 2 in South" in update.effective_message.reply_text.await_args.args[0]

    other = tournament(db, name="Other Cup", command="/other", group_points_mode="combined")
    group(db, other, "Other Pool", 0, "Other", [4, 2, 0])
    db.commit()
    generic = command_update("/cttable")
    asyncio.run(handler.cttable_handler(generic, SimpleNamespace()))
    listing = generic.effective_message.reply_text.await_args.args[0]
    assert "/champstable" in listing and "/othertable" in listing

    for command, ranks in (("/champstable", [1, 2, 1, 2]), ("/othertable", [1, 2, 3])):
        update = command_update(command)
        asyncio.run(challenge.challenge_league_handler(update, SimpleNamespace()))
        assert html_ranks(update.effective_message.reply_text.await_args.args[0]) == ranks

    query = SimpleNamespace(data=f"ctv_table_{tour.id}", from_user=SimpleNamespace(id=42),
                            answer=AsyncMock(), edit_message_text=AsyncMock())
    asyncio.run(handler.ct_view_callback(SimpleNamespace(callback_query=query),
                                        SimpleNamespace()))
    assert html_ranks(query.edit_message_text.await_args.args[0]) == [1, 2, 1, 2]
    assert query.edit_message_text.await_args.kwargs["parse_mode"] == "HTML"
    query.message = SimpleNamespace(chat_id=-10042, message_id=1)
    query.get_bot = lambda: bot
    query.edit_message_text.reset_mock()
    asyncio.run(handler.ct_view_callback(SimpleNamespace(callback_query=query),
                                        SimpleNamespace()))
    query.edit_message_text.assert_not_awaited()
    endpoint, payload = bot._post.await_args.args
    assert endpoint == "editMessageText"
    assert len(rich_tables(payload["rich_message"]["blocks"])) == 2


def test_large_tables_keep_all_rows_in_chunked_html_fallback(db, monkeypatch):
    from handlers import cl_tournament as handler
    from services import rich_message

    tour = tournament(db)
    for order in range(5):
        group(db, tour, f"Group {order}", order, f"G{order} Team", [0] * 24)
    db.commit()
    update = command_update("/cttable")
    monkeypatch.setattr(handler, "get_session", lambda: Session(db.get_bind()))
    asyncio.run(handler.cttable_handler(update, SimpleNamespace()))
    parts = [call.args[0] for call in update.effective_message.reply_text.await_args_list]
    assert len(parts) > 1
    assert all(len(part) <= rich_message.CHUNK_LIMIT for part in parts)
    assert html_ranks("\n".join(parts)) == list(range(1, 25)) * 5
