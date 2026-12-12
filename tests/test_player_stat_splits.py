"""Tournament player filters use the recorded match and delivery evidence."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker


@pytest.fixture
def competition(tmp_path):
    from models import Base, Match, Tournament, TournamentMatch, TournamentTeam, User
    from services import league_season_service as seasons, tournament_service

    engine = create_engine(f"sqlite:///{tmp_path / 'splits.db'}")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine)
    with sessions.begin() as session:
        tour = Tournament(name="T20 Cup", is_active=True, status="active",
                          fixtures_all_at_once=True, schedule_generated=True,
                          command_snapshot="tcup")
        session.add(tour)
        session.flush()
        a = TournamentTeam(tournament_id=tour.id, name="Mumbai Indians", short_name="MI",
                           owner_tg_id=12345, owner_name="A&B <Owner>",
                           co_owner_ids_json="[21000, 12345]")
        b = TournamentTeam(tournament_id=tour.id, name="Rajasthan Royals", owner_tg_id=34567)
        session.add_all([a, b, User(telegram_id=21000, username="co_owner")])
        session.flush()
        ids = tour.id, a.id, b.id
        match = Match(user1_id=101, user2_id=102, pitch_type="Green")
        session.add(match)
        session.flush()

        def add(runs, *, winner, pitch, detail=None, linked_match=None, result="win"):
            line = dict(name="Virat Kohli", team_name=a.name, user_id=101, roster_id=10,
                        batted=True, bat_runs=runs, bat_balls=2, bat_out=bool(detail))
            if detail:
                line.update(record_detail=detail, bowled=True, bowl_wickets=1,
                            bowl_runs=3, bowl_balls=1)
            session.add(TournamentMatch(tournament_id=tour.id, team1_id=a.id, team2_id=b.id,
                                        winner_team_id=winner, pitch_type=pitch, result_type=result,
                                        match_id=linked_match, scorecard_json=json.dumps([line])))

        def delivery(phase, runs, *, wicket=False):
            return dict(innings=1, phase=phase, team=a.name, batter="Virat Kohli", rid="10",
                        opponent=b.name, bat_runs=runs, faced=1, wicket=wicket)
        bowling = dict(innings=2, phase="powerplay", team=b.name, opponent=a.name,
                       bowler="Virat Kohli", bid="10", conceded=3, legal=True, bowler_wicket=True)
        detail = dict(version=1, innings_starts={"1": {"complete": True}, "2": {"complete": True}},
                      deliveries=[delivery("powerplay", 4), delivery("middle", 6, wicket=True),
                                  bowling])
        add(10, winner=b.id, pitch="Flat", detail=detail, linked_match=match.id)
        add(20, winner=b.id, pitch="Green")
        add(30, winner=a.id, pitch="Green")
        add(40, winner=b.id, pitch="Flat")
        add(50, winner=None, pitch="Green", result="tie")
        add(60, winner=None, pitch="Green", result="no_result")
        add(70, winner=b.id, pitch=None)
        session.add(TournamentMatch(tournament_id=tour.id, team1_id=a.id, team2_id=b.id,
                                    status="scheduled", match_no=9))
        tournament_service.recompute_player_stats(session, tour.id)
        series = seasons.create_series(session, "IPL")
        seasons.attach_season(session, series, tournament=tour)
    yield sessions, ids
    engine.dispose()


def _update(chat_type="supergroup", *, bot=None):
    msg = SimpleNamespace(reply_text=AsyncMock(), chat_id=42)
    if bot is not None:
        msg.get_bot = lambda: bot
    return SimpleNamespace(message=msg, effective_message=msg,
                           effective_user=SimpleNamespace(id=10000),
                           effective_chat=SimpleNamespace(type=chat_type))


def test_filter_commands_and_coverage(competition, monkeypatch):
    from handlers import league_seasons, tournament

    sessions, (tour_id, _, _) = competition
    monkeypatch.setattr(tournament, "get_session", sessions)
    monkeypatch.setattr(league_seasons, "get_session", sessions)
    update = _update()
    asyncio.run(tournament.statstour_handler(
        update, SimpleNamespace(args=[f"#{tour_id}", "Virat", "|", "Loss", "|", "Green", "|", "PP"])))
    text = update.message.reply_text.await_args.args[0]
    assert "Losses · Green · Powerplay" in text
    assert "4 runs off 1 ball" in text
    assert "1 wkt · 3 runs off 1 ball" in text
    assert "2 matches had missing filter data" in text

    for query in ("Virat | Loss, Won | Green", "IPL | Virat Kohli | Loss, Won | Green"):
        update = _update()
        asyncio.run(league_seasons.seasons_handler(update, SimpleNamespace(args=query.split())))
        text = update.message.reply_text.await_args.args[0]
        assert "Losses · Green" in text
        assert "Wins · Green" in text
        assert text.count("30 runs off") >= 2
        assert "Season by season" in text


def test_saved_match_splits_and_combined_match_count(competition):
    from models import Tournament
    from services import player_stat_splits as splits, season_archive

    sessions, (tour_id, _, _) = competition
    with sessions.begin() as session:
        archived = season_archive.archive_tournament(session, session.get(Tournament, tour_id))
        filters = splits.parse_filters(["Loss", "Green", "All Phases"])
        report = splits.Report()
        report.add_season(splits.saved_matches(session, archived, phases=True), "virat kohli", filters)
        assert report.total.matches == 1
        assert (report.total.runs, report.total.wickets, report.total.outs) == (10, 1, 1)
        assert report.groups[("loss", "green", "middle")].runs == 6
        assert report.unavailable_matches == 2

        results = splits.Report()
        filters = splits.parse_filters(["Tie, No Result", "Green"])
        results.add_season(splits.saved_matches(session, archived, phases=False), "virat kohli", filters)
        assert results.groups[("tie", "green", None)].runs == 50
        assert results.groups[("no result", "green", None)].runs == 60


def test_tagteam_mentions_only_one_team_and_limits_repeat_calls(competition, monkeypatch):
    from handlers import cl_tournament

    sessions, (tour_id, _, _) = competition
    monkeypatch.setattr(cl_tournament, "get_session", sessions)
    update = _update()
    context = SimpleNamespace(args=[f"#{tour_id}", "MI"], chat_data={})
    asyncio.run(cl_tournament.tagteam_handler(update, context))
    text = update.message.reply_text.await_args.args[0]
    assert text.count("tg://user?id=12345") == 1
    assert "A&amp;B &lt;Owner&gt;" in text
    assert 'tg://user?id=21000">@co_owner</a>' in text
    assert "34567" not in text
    assert "Open fixture #9 vs <b>Rajasthan Royals</b>" in text
    asyncio.run(cl_tournament.tagteam_handler(update, context))
    assert "just tagged" in update.message.reply_text.await_args.args[0]

    private = _update("private")
    asyncio.run(cl_tournament.tagteam_handler(private, context))
    assert "match group" in private.message.reply_text.await_args.args[0]


def test_new_tournament_replies_send_native_rich_blocks(competition, monkeypatch):
    from handlers import cl_tournament, league_seasons, tournament
    from services import rich_message as rich
    from services.rich_message_html import render

    sessions, (tour_id, _, _) = competition
    for handler_module in (tournament, league_seasons, cl_tournament):
        monkeypatch.setattr(handler_module, "get_session", sessions)
    monkeypatch.setattr(rich.config, "RICH_TEXT_ENABLED", True)
    bot = SimpleNamespace(_post=AsyncMock(return_value={
        "message_id": 7, "date": 0, "chat": {"id": 42, "type": "supergroup"},
    }))

    for handler, query in (
        (tournament.statstour_handler, f"#{tour_id} Virat | Loss | Green | PP"),
        (league_seasons.seasons_handler, "IPL | Virat | Loss | Green | PP"),
        (cl_tournament.tagteam_handler, f"#{tour_id} MI"),
    ):
        update = _update(bot=bot)
        asyncio.run(handler(update, SimpleNamespace(args=query.split(), chat_data={})))
        update.message.reply_text.assert_not_awaited()
        endpoint, payload = bot._post.await_args.args
        assert endpoint == "sendRichMessage"
        blocks = payload["rich_message"]["blocks"]
        body = render(blocks)
        if handler is cl_tournament.tagteam_handler:
            assert 'tg://user?id=12345">A&amp;B &lt;Owner&gt;</a>' in body
            assert 'tg://user?id=21000">@co_owner</a>' in body
            assert "34567" not in body
            assert "Open fixture #9 vs <b>Rajasthan Royals</b>" in body
        else:
            assert any(block["type"] == "table" for block in blocks)
            assert "Losses · Green · Powerplay" in body
            assert "4 runs off 1 ball" in body
            assert "2 matches had missing filter data" in body
            if handler is league_seasons.seasons_handler:
                assert "<details><summary><b>Season by season</b></summary>" in body
                assert payload["reply_markup"].inline_keyboard


def test_long_rich_season_report_keeps_all_rows_and_buttons():
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup

    from handlers import player_stat_splits as cards
    from services import player_stat_splits as splits
    from utils.message_chunks import DEFAULT_CHUNK_LIMIT

    filters = splits.parse_filters(["Win"])
    report = splits.Report()
    report.total = splits.Split(matches=40, runs=80, faced=40)
    season_rows = [(f"Season {number} <Cup>", splits.Split(matches=1, runs=2, faced=1))
                   for number in range(1, 41)]
    pages = cards.pages("IPL", "Virat", filters, [("Total season stats", report, season_rows)])
    assert len(pages) > 1
    labels = [
        child["text"][0]["text"]
        for blocks, _ in pages for block in blocks if block["type"] == "details"
        for child in block["blocks"] if child["type"] == "paragraph"
    ]
    assert labels == [label for label, _ in season_rows]
    assert all(len(text) <= DEFAULT_CHUNK_LIMIT for _, text in pages)
    assert "Season 40 &lt;Cup&gt;" in pages[-1][1]

    message = _update().message
    back = InlineKeyboardMarkup([[InlineKeyboardButton("Back", callback_data="ls_o_1_0_10000")]])
    asyncio.run(cards.reply_pages(message, pages, reply_markup=back))
    assert [call.kwargs["reply_markup"] for call in message.reply_text.await_args_list] == (
        [None] * (len(pages) - 1) + [back]
    )


def test_statstour_role_views_and_two_rows():
    from handlers import tournament as handler
    from services.tournament_service import CareerStats

    row = CareerStats("Bumrah")
    row.matches = 5
    row.bowl_wickets = 9
    row.bowl_balls = 120
    row.bat_runs = 12
    assert handler._role_view("Bowler") == "bowl"
    assert handler._role_view("Batsman") == "bat"
    assert handler._role_view("Wicket Keeper") == "bat"
    assert handler._role_view("All-rounder") == "both"
    assert handler._role_view("Role not recorded") == "both"
    assert handler._parse_player_view(["Bat", "Loss", "Green"]) == ("bat", ["Loss", "Green"])
    assert handler._parse_player_view(["BOWLING"]) == ("bowl", [])
    with pytest.raises(ValueError):
        handler._parse_player_view(["Bat", "Bowl"])
    for mode, count in (("bat", 1), ("bowl", 1), ("both", 2)):
        blocks, html = handler._compact_stats(row, mode)
        tables = [block for block in blocks if block["type"] == "table"]
        assert len(tables) == count
        assert all(len(table["cells"]) == 2 for table in tables)
        assert ("Batting" in html) == (mode != "bowl")
        assert ("Bowling" in html) == (mode != "bat")


def test_statstour_role_lookup_and_archived_team_history(competition, monkeypatch):
    from handlers import tournament as handler
    from models import ChallengePlayer, Player, StatsSeasonPlayer, Tournament, TournamentPlayerStats
    from services import season_archive

    sessions, (tour_id, _, _) = competition
    monkeypatch.setattr(handler, "get_session", sessions)
    with sessions.begin() as session:
        player = Player(name="Virat Kohli", rating=90, category="Bowler",
                        country="India", bat_hand="Right", bowl_hand="Right",
                        bowl_style="Fast")
        session.add(player)
        session.flush()
        tour = session.get(Tournament, tour_id)
        row = session.query(TournamentPlayerStats).filter_by(tournament_id=tour_id).one()
        row.player_id = player.id
        # The fixture has no corresponding ChallengePlayer.
        assert session.get(ChallengePlayer, row.roster_id) is None
        assert handler._player_role(session, row) == "Bowler"
        saved = season_archive.archive_tournament(session, tour)
        saved.name = "Season 1"
        past = session.query(StatsSeasonPlayer).filter_by(season_id=saved.id).one()
        past.team_name = "Old Franchise"
        # This is deliberately an archived copy for the history rendering test.
        saved.source_tournament_id = None
        season_archive.set_linked_refs(session, tour, [season_archive.saved_ref(saved.id)])
        player_id = player.id

    for suffix, bat, bowl in (("", False, True), (" | Bat", True, False),
                              (" | Both", True, True)):
        update = _update()
        asyncio.run(handler.statstour_handler(
            update, SimpleNamespace(args=(f"#{tour_id} Virat{suffix}").split())))
        body = "\n".join(call.args[0] for call in update.message.reply_text.await_args_list)
        assert ("🏏 Batting" in body) == bat
        assert ("🎯 Bowling" in body) == bowl
        assert "Season 1 · Old Franchise" in body
        assert "T20 Cup · Mumbai Indians" in body
        assert "Total Season Stats" in body

    with sessions.begin() as session:
        session.get(Player, player_id).category = "All-rounder"
    update = _update()
    asyncio.run(handler.statstour_handler(
        update, SimpleNamespace(args=[f"#{tour_id}", "Virat"])))
    body = "\n".join(call.args[0] for call in update.message.reply_text.await_args_list)
    assert "🏏 Batting" in body and "🎯 Bowling" in body


def test_statstour_override_composes_with_filters(competition, monkeypatch):
    from handlers import tournament

    sessions, (tour_id, _, _) = competition
    monkeypatch.setattr(tournament, "get_session", sessions)
    update = _update()
    asyncio.run(tournament.statstour_handler(
        update, SimpleNamespace(args=f"#{tour_id} Virat | Bowl | Loss | Green | PP".split())))
    body = update.message.reply_text.await_args.args[0]
    assert "1 wkt · 3 runs off 1 ball" in body
    assert "4 runs off 1 ball" not in body
    assert "Losses · Green · Powerplay" in body


def test_statstour_owner_only_controls_and_close(monkeypatch):
    from handlers import tournament as handler

    sent = SimpleNamespace(message_id=7)
    message = SimpleNamespace(chat_id=42)
    update = SimpleNamespace(message=message, effective_user=SimpleNamespace(id=100))
    context = SimpleNamespace(bot_data={}, job_queue=None)
    monkeypatch.setattr(handler.R, "reply_rich", AsyncMock(return_value=sent))
    monkeypatch.setattr(handler.R, "edit_rich", AsyncMock(return_value=True))
    views = {mode: [([], mode), ([], mode + " 2")] for mode in ("bat", "bowl", "both")}
    asyncio.run(handler._send_stats_card(update, context, views, "bowl"))
    token, state = next(iter(context.bot_data["statstour_cards"].items()))
    query = SimpleNamespace(data=f"stour_{token}_bat", from_user=SimpleNamespace(id=200),
                            message=SimpleNamespace(chat_id=42, message_id=7),
                            answer=AsyncMock(), edit_message_reply_markup=AsyncMock())
    callback = SimpleNamespace(callback_query=query)
    asyncio.run(handler.statstour_callback(callback, context))
    assert state["mode"] == "bowl"
    assert query.answer.await_args.kwargs["show_alert"]
    handler.R.edit_rich.assert_not_awaited()

    query.from_user.id = 100
    asyncio.run(handler.statstour_callback(callback, context))
    assert state["mode"] == "bat"
    assert handler.R.edit_rich.await_args.args[2] == "bat\n<i>Page 1/2</i>"
    query.data = f"stour_{token}_next"
    asyncio.run(handler.statstour_callback(callback, context))
    assert state["page"] == 1
    query.data = f"stour_{token}_close"
    asyncio.run(handler.statstour_callback(callback, context))
    query.edit_message_reply_markup.assert_awaited_once_with(reply_markup=None)
    assert token not in context.bot_data["statstour_cards"]
    assert handler.R.edit_rich.await_count == 2


def test_statstour_opponents_use_recorded_matches_and_filters(competition, monkeypatch):
    from handlers import tournament as handler
    from models import Tournament, TournamentPlayerStats
    from services import player_stat_splits as splits, season_archive

    sessions, (tour_id, _, _) = competition
    monkeypatch.setattr(handler, "get_session", sessions)
    with sessions.begin() as session:
        tour = session.get(Tournament, tour_id)
        row = session.query(TournamentPlayerStats).filter_by(tournament_id=tour_id).one()
        opponents, recent, missing, unavailable = splits.career_match_evidence(session, tour, row)
        assert [name for name, _ in opponents] == ["Rajasthan Royals"]
        assert opponents[0][1].matches == 7
        assert opponents[0][1].runs == 280
        assert opponents[0][1].full_matches == 7
        assert not missing and not unavailable
        filters = splits.parse_filters(["Loss", "Green", "PP"])
        opponents, _, _, _ = splits.career_match_evidence(session, tour, row, filters=filters)
        assert opponents[0][1].runs == 4
        assert opponents[0][1].wickets == 1
        saved = season_archive.archive_tournament(session, tour)
        matches = splits.saved_matches(session, saved, phases=True, require_opponents=True)
        assert matches[0]["players"][0]["opponent"] == "Rajasthan Royals"
        # Do not keep a second copy of this still-live season in the competition.
        session.delete(saved)

    update = _update()
    asyncio.run(handler.statstour_handler(
        update, SimpleNamespace(args=f"#{tour_id} Virat | Vs Rajasthan | Bowl | Loss | Green | PP".split())))
    body = "\n".join(call.args[0] for call in update.message.reply_text.await_args_list)
    assert "vs Rajasthan Royals" in body
    assert "Wkts <b>1</b>" in body
    assert "This Season Stats" not in body


def test_statstour_compact_default_groups_history():
    from handlers import tournament as handler
    from services.tournament_service import CareerStats
    from services.player_stat_splits import Split

    row = CareerStats("Bumrah")
    row.team_name = "Bihar"
    row.matches = 4
    row.bowl_wickets = 8
    career = CareerStats("Bumrah")
    career.add(row)
    career.seasons = 2
    career.breakdown = [("Season 5", row), ("Season 6", row)]
    opponents = [("ATK", Split(matches=2, wickets=4))]
    pages = handler._compact_pages(SimpleNamespace(name="CMU"), row, career,
                                   "Bowler", "bowl", (opponents, [], 0, 0))
    blocks, _ = pages[0]
    details = [block for block in blocks if block["type"] == "details"]
    assert sum(bool(block.get("is_open")) for block in details) == 1
    assert len(details) <= 5
    body = "\n".join(text for _, text in pages)
    assert "Season by season" in body
    assert "Season 5 · Bihar" in body
    assert "Against Teams" in body and "vs ATK" in body
    assert "Career Records" in body and "Career Milestones" in body
    # HTML fallback cannot contain nested expandable blockquotes.
    import re
    assert all("<blockquote expandable>" not in part
               for part in re.findall(r"<blockquote expandable>(.*?)</blockquote>", body, re.S))


def test_advanced_statstour_selectors_and_coverage(competition, monkeypatch):
    from datetime import datetime, timedelta
    from handlers import tournament as handler
    from models import LeagueSeason, Tournament, TournamentMatch, TournamentPlayerStats
    from services import player_stat_splits as splits, statstour_advanced as advanced, season_archive

    sessions, (tour_id, a_id, b_id) = competition
    monkeypatch.setattr(handler, "get_session", sessions)
    with sessions.begin() as session:
        tour = session.get(Tournament, tour_id)
        tour.name = "Season 1"
        fixtures = session.query(TournamentMatch).filter_by(
            tournament_id=tour_id, status="completed").order_by(TournamentMatch.id).all()
        for i, fixture in enumerate(fixtures):
            fixture.completed_at = datetime(2026, 1, 1) + timedelta(days=i)
            if i in (0, 1):
                fixture.home_team_id = a_id if i == 0 else b_id
                lines = json.loads(fixture.scorecard_json)
                lines[0]["batting_first"] = i == 0
                lines[0]["was_captain"] = i == 0
                if i == 0:
                    fixture.stage = "final"
                    deliveries = lines[0]["record_detail"]["deliveries"]
                    deliveries[0]["bowler_style"] = "Fast"
                    deliveries[1]["bowler_style"] = "Leg Spinner"
                fixture.scorecard_json = json.dumps(lines)
        session.flush()
        saved = season_archive.archive_tournament(session, tour)
        # A distinct historical season for comparison, not a second copy of the
        # live tournament identity.
        saved.source_tournament_id = None
        saved.name = "Season 2"
        season = session.query(LeagueSeason).filter_by(tournament_id=tour_id).one()
        session.add(LeagueSeason(series_id=season.series_id, season_no=2,
                                 name="Season 2", stats_season_id=saved.id))
        season_archive.set_linked_refs(session, tour, [season_archive.saved_ref(saved.id)])
        session.flush()
        row = session.query(TournamentPlayerStats).filter_by(tournament_id=tour_id).one()

        def run(*tokens):
            query, old = advanced.parse(tokens)
            return advanced.report(session, tour, row, query, splits.parse_filters(old))

        season_one = run("S1")
        assert season_one[0].figures.bat_runs == 280
        comparison = run("S1 vs S2")
        assert [x.label for x in comparison] == ["Season 1", "Season 2"]
        assert [x.figures.bat_runs for x in comparison] == [280, 280]
        assert run("S1", "Home")[0].figures.bat_runs == 10
        assert run("S1", "Away")[0].figures.bat_runs == 20
        assert run("S1", "Defend")[0].figures.bat_runs == 10
        assert run("S1", "Chase")[0].figures.bat_runs == 20
        assert run("S1", "Playoffs")[0].figures.bat_runs == 10
        assert run("S1", "Captain")[0].figures.bat_runs == 10
        assert run("S1", "For MI")[0].figures.bat_runs == 280
        assert run("S1", "Vs Pace")[0].figures.runs == 4
        assert run("S1", "Vs Spin")[0].figures.runs == 6
        assert run("S1", "Vs Pace", "PP")[0].figures.runs == 4
        assert run("S1", "Vs Spin")[0].missing > 0
        form = run("S1", "Form")[0]
        assert form.figures.matches == 5
        assert form.figures.bat_runs == 250
        assert len(form.recent) == 5
        with pytest.raises(ValueError):
            run("S99")

    update = _update()
    asyncio.run(handler.statstour_handler(
        update, SimpleNamespace(args=f"#{tour_id} Virat | S1 | Vs Pace | PP".split())))
    body = "\n".join(call.args[0] for call in update.message.reply_text.await_args_list)
    assert "Vs Pace" in body
    assert "Runs <b>4</b>" in body
    assert "Unavailable evidence" in body
    assert "Bowling" not in body


def test_cross_season_comparison_credits_legacy_name_only_season(competition):
    """A catalogue id in one season must not zero a legacy season in a compare.

    When the live tournament carries a ``player_id`` but an older archived season
    stored the same player name-only (no id — it predates identities), the
    cross-season view must resolve identity per source: id where present, name
    for the legacy rows. Otherwise the single id is applied to every source and
    the name-only season silently reports zero.
    """
    from models import LeagueSeason, Player, StatsSeasonPlayer, Tournament, TournamentPlayerStats
    from services import player_stat_splits as splits, statstour_advanced as advanced, season_archive

    sessions, (tour_id, _, _) = competition
    with sessions.begin() as session:
        tour = session.get(Tournament, tour_id)
        tour.name = "Season 1"
        player = Player(name="Virat Kohli", rating=90, category="All-rounder", country="India",
                        bat_hand="Right", bowl_hand="Right", bowl_style="Fast")
        session.add(player)
        session.flush()
        row = session.query(TournamentPlayerStats).filter_by(tournament_id=tour_id).one()
        row.player_id = player.id
        saved = season_archive.archive_tournament(session, tour)
        saved.source_tournament_id = None
        saved.name = "Season 2"
        # Simulate a season archived before identities existed: the recorded
        # totals and scorecards are name-only, with no catalogue id.
        for legacy in session.query(StatsSeasonPlayer).filter_by(season_id=saved.id):
            legacy.player_id = None
        season = session.query(LeagueSeason).filter_by(tournament_id=tour_id).one()
        session.add(LeagueSeason(series_id=season.series_id, season_no=2,
                                 name="Season 2", stats_season_id=saved.id))
        season_archive.set_linked_refs(session, tour, [season_archive.saved_ref(saved.id)])
        session.flush()
        row = session.query(TournamentPlayerStats).filter_by(tournament_id=tour_id).one()
        assert row.player_id is not None

        def run(*tokens):
            query, old = advanced.parse(tokens)
            return advanced.report(session, tour, row, query, splits.parse_filters(old))

        # Aggregate path: the legacy season is still credited by name.
        comparison = run("S1 vs S2")
        assert [x.label for x in comparison] == ["Season 1", "Season 2"]
        assert [x.figures.bat_runs for x in comparison] == [280, 280]

        # Match-filter path: legacy scorecard entries (no id) are resolved by
        # name rather than rejected as unknown identities, so the archived season
        # reports the same split as its identified twin instead of zero.
        green = run("S1 vs S2", "Green")
        assert [x.label for x in green] == ["Season 1", "Season 2"]
        assert green[1].figures.bat_runs == green[0].figures.bat_runs > 0

        # season_archive's own per-season walk resolves identity the same way.
        rows = season_archive.stat_rows_for(session, tour, row)
        assert {label: stats.bat_runs for label, stats in rows} == {
            "Season 1": 280, "Season 2": 280}


def test_advanced_statstour_conflicting_filters():
    from services import statstour_advanced as advanced
    with pytest.raises(ValueError):
        advanced.parse(["Home", "Away"])
    with pytest.raises(ValueError):
        advanced.parse(["Vs Pace", "Vs Spin"])
    query, old = advanced.parse(["S5 vs S6", "Captain", "For ATK", "Bat", "Win"])
    assert query.seasons == (5, 6)
    assert query.captain and query.team == "ATK"
    assert old == ["Bat", "Win"]


def test_pace_spin_historical_catalogue_recovery(competition):
    from models import Player, Tournament, TournamentMatch, TournamentPlayerStats
    from services import player_stat_splits as splits, statstour_advanced as advanced

    sessions, (tour_id, _, _) = competition
    with sessions.begin() as session:
        fast = Player(name="Recorded Fast", rating=80, category="Bowler", country="India",
                      bat_hand="Right", bowl_hand="Right", bowl_style="Fast")
        spin = Player(name="Recorded Spin", rating=80, category="Bowler", country="India",
                      bat_hand="Right", bowl_hand="Right", bowl_style="Leg Spinner")
        session.add_all([fast, spin])
        session.flush()
        tour = session.get(Tournament, tour_id)
        fixture = session.query(TournamentMatch).filter_by(tournament_id=tour_id).order_by(TournamentMatch.id).first()
        lines = json.loads(fixture.scorecard_json)
        deliveries = lines[0]["record_detail"]["deliveries"]
        deliveries[0].update(bowler=fast.name, bowler_id=fast.id, bid="20")
        deliveries[1].update(bowler=spin.name, bowler_id=spin.id, bid="21")
        fixture.scorecard_json = json.dumps(lines)
        session.flush()
        row = session.query(TournamentPlayerStats).filter_by(tournament_id=tour_id).one()
        pace = advanced.report(session, tour, row, advanced.Query(family="pace"), ((), (), ()))[0]
        spin_stats = advanced.report(session, tour, row, advanced.Query(family="spin"), ((), (), ()))[0]
        assert pace.figures.runs == 4 and pace.figures.faced == 1
        assert spin_stats.figures.runs == 6 and spin_stats.figures.outs == 1
        assert pace.reconstructed == 1
        assert pace.missing > 0
        # A recorded ID must never fall back to a different matching name.
        lookup = splits._catalogue_styles(session)
        assert lookup(fast.id, spin.name) is None
        assert lookup(None, fast.name) == "pace"
        # Snapshot overrides the current catalogue family.
        assert splits._matchup_family(dict(bowler_style="Off Spinner", bowler_id=fast.id,
                                          bowler=fast.name), [], lookup) == ("spin", False)


def test_pace_spin_duel_fallback_requires_exact_totals():
    from services import player_stat_splits as splits, statstour_advanced as advanced
    line = dict(name="Kohli", team_name="A", roster_id=1)
    encounter = dict(batter=dict(name="Kohli", team="A", roster_id=1),
                     bowler=dict(name="Bowler", team="B", roster_id=2),
                     runs=6, balls=2, dismissals=1)
    lines = [{**line, "player_duels": [encounter]}]
    provenance = set()
    lookup = lambda ident, name: "pace" if name == "Bowler" else None
    figures = splits._duel_matchups(line, [6, 2, 1, 0, 0, 0], lines, lookup, provenance)
    assert figures == {"pace:all": [6, 2, 1, 0, 0, 0]}
    assert "duels" in provenance
    assert splits._duel_matchups(line, [7, 2, 1, 0, 0, 0], lines, lookup, set()) is None
    query = advanced.Query(family="pace")
    assert advanced._figures({"matchups": figures}, query, ((), (), ())) == [6, 2, 1, 0, 0, 0]
    assert advanced._figures({"matchups": figures}, query, ((), (), ("powerplay",))) is None
