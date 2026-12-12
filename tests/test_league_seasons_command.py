"""Telegram: an owner's /arelease and the public /seasons.

  • a non-admin owner releases his own kept player by name or by button, and
    nobody else's; the button asks before it releases;
  • /seasons shows the competition, a season, the all-time boards and a
    player season by season, and its buttons answer only the person who asked.

Reuses ``tests/test_league_seasons.py``'s Season-1-played fixture.
"""

import asyncio
import json
import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_league_seasons import (  # noqa: E402,F401 — module fixtures
    ALICE, BOB, NOW, LeagueCase, setUpModule, tearDownModule)


class HandlerCase(LeagueCase):

    def setUp(self):
        super().setUp()
        self.replies, self.markups, self.answers, self.edits = [], [], [], []

    def update(self, user_id, *, chat_id=None, chat_type="private", data=None):
        async def reply_text(text, **kwargs):
            self.replies.append(text)
            self.markups.append(kwargs.get("reply_markup"))
            return SimpleNamespace(message_id=5)

        async def answer(text=None, **kwargs):
            self.answers.append(text)

        async def edit_message_text(text, **kwargs):
            self.edits.append(text)
            self.markups.append(kwargs.get("reply_markup"))

        message = SimpleNamespace(reply_text=reply_text, message_id=7,
                                  chat_id=chat_id or user_id)
        user = SimpleNamespace(id=user_id, username="u", first_name="U")
        return SimpleNamespace(
            effective_chat=SimpleNamespace(id=chat_id or user_id, type=chat_type),
            effective_user=user, effective_message=message,
            callback_query=SimpleNamespace(data=data, answer=answer,
                                           message=message, from_user=user,
                                           edit_message_text=edit_message_text))

    def call(self, handler, user_id, args=(), **kw):
        previous = os.environ.get("BOT_ADMIN_IDS")
        os.environ["BOT_ADMIN_IDS"] = "999999"
        try:
            asyncio.run(handler(self.update(user_id, **kw),
                                SimpleNamespace(args=list(args),
                                                bot=SimpleNamespace())))
        finally:
            if previous is None:
                os.environ.pop("BOT_ADMIN_IDS", None)
            else:
                os.environ["BOT_ADMIN_IDS"] = previous

    def buttons(self):
        markup = self.markups[-1]
        return [b for row in (markup.inline_keyboard if markup else ()) for b in row]


class OwnerReleaseTests(HandlerCase):

    def setUp(self):
        super().setUp()
        _season, self.next_auction, _ = self.LS.start_mini_auction(
            self.session, self.series, purse_lakh=1100, now=NOW)
        # Earlier tests left Alice owning teams in other live auctions; a DM
        # would rightly ask which one. Only this one is still running here.
        from models import AuctionSeason
        for other in self.session.query(AuctionSeason).filter(
                AuctionSeason.id != self.next_auction.id,
                AuctionSeason.status.in_(self.A.STATUS_ACTIVE)).all():
            other.status = self.A.STATUS_CANCELLED
        self.session.commit()
        self.mumbai = next(f for f in self.A.franchises(self.session, self.next_auction.id)
                           if f.name == "Mumbai")

    def test_an_owner_releases_by_name_in_a_dm(self):
        from handlers import auction as H
        lot = self.A.retained(self.session, self.mumbai.id)[0]
        self.call(H.aunretain_handler, ALICE, lot.name.split()[0:2])
        self.assertIn("released", self.replies[-1])
        self.session.expire_all()
        self.assertEqual(self.A.LOT_QUEUED, self.session.get(type(lot), lot.id).status)

    def test_another_owner_cannot_name_your_player(self):
        from handlers import auction as H
        lot = self.A.retained(self.session, self.mumbai.id)[0]
        self.call(H.aunretain_handler, BOB, lot.name.split())
        self.assertIn("not one of your kept players", self.replies[-1])

    def test_bare_lists_buttons_and_a_tap_asks_first(self):
        from handlers import auction as H
        self.call(H.aunretain_handler, ALICE)
        buttons = self.buttons()
        self.assertTrue(buttons)
        first = buttons[0].callback_data
        self.assertTrue(first.startswith("au_rel_p_"))
        lot_id = int(first.rsplit("_", 1)[1])
        self.call(H.release_callback, BOB, data=first)
        self.assertIn("Only Mumbai", self.answers[-1])
        self.call(H.release_callback, ALICE, data=first)
        self.assertIn("Release", self.edits[-1])
        self.session.expire_all()
        from models import AuctionLot
        self.assertEqual(self.A.LOT_SOLD, self.session.get(AuctionLot, lot_id).status)
        self.call(H.release_callback, ALICE, data=f"au_rel_y_{lot_id}")
        self.session.expire_all()
        self.assertEqual(self.A.LOT_QUEUED, self.session.get(AuctionLot, lot_id).status)

    def test_a_stranger_is_told_no(self):
        from handlers import auction as H
        self.call(H.aunretain_handler, 424242)
        self.assertIn("franchise", self.replies[-1])


class SeasonsCommandTests(HandlerCase):

    def setUp(self):
        super().setUp()
        # One competition shown, so /seasons opens it rather than a picker.
        for series in self.LS.series_list(self.session):
            series.is_active = series.id == self.series.id
        self.session.commit()

    def test_records_download_and_close_button_are_owned_by_opener(self):
        from handlers import league_seasons as H
        self.call(H.seasons_handler, ALICE)
        close = next(b.callback_data for b in self.buttons() if b.text == '✖ Close')
        removed = AsyncMock()
        update = self.update(ALICE, data=close)
        deleted = AsyncMock()
        update.callback_query.message.delete = deleted
        update.callback_query.edit_message_reply_markup = removed
        asyncio.run(H.seasons_callback(update, SimpleNamespace()))
        removed.assert_awaited_once_with(reply_markup=None)
        deleted.assert_not_awaited()
        update = self.update(BOB, data=close)
        update.callback_query.edit_message_reply_markup = removed
        asyncio.run(H.seasons_callback(update, SimpleNamespace()))
        self.assertEqual(removed.await_count, 1)
        update = self.update(ALICE)
        document = AsyncMock()
        update.effective_message.reply_document = document
        asyncio.run(H.seasons_handler(update, SimpleNamespace(args=['record'])))
        document.assert_awaited_once()
        self.assertTrue(document.call_args.kwargs['filename'].endswith('.md'))
        self.assertIn(b'records', document.call_args.kwargs['document'].getvalue())

    def test_several_competitions_get_a_picker(self):
        from handlers import league_seasons as H
        other = self.LS.create_series(self.session, f"Other {self.tag}")
        self.session.commit()
        self.call(H.seasons_handler, ALICE)
        self.assertIn("Which competition", self.replies[-1])
        other.is_active = False
        self.session.commit()

    def test_overview_season_alltime_and_player(self):
        from handlers import league_seasons as H
        self.call(H.seasons_handler, ALICE)
        self.assertIn("every season", self.replies[-1])
        self.assertIn("Mumbai", self.replies[-1])
        data = {b.text: b.callback_data for b in self.buttons()}
        self.assertIn("S1", data)

        self.call(H.seasons_callback, ALICE, data=data["S1"])
        self.assertIn("Top batters", self.edits[-1])
        self.call(H.seasons_callback, ALICE, data=data["📊 All-time"])
        self.assertIn("all-time", self.edits[-1])
        wkts = next(b.callback_data for b in self.buttons() if "Wickets" in b.text)
        self.call(H.seasons_callback, ALICE, data=wkts)
        self.assertIn("Wickets", self.edits[-1])

        self.call(H.seasons_handler, ALICE, args=[self.series.name, "|",
                                                  self.players[3].name])
        self.assertIn("Season by season", self.replies[-1])

    def test_player_card_recovers_legacy_counters_from_live_and_archived_scorecards(self):
        from handlers import league_seasons as H
        from models import (Match, MatchScorecardImage, StatsSeason, StatsSeasonPlayer,
                            TournamentMatch, TournamentPlayerStats)
        from services import season_archive
        from services.tournament_service import DETAILED_STAT_FIELDS

        row = self.session.query(TournamentPlayerStats).filter_by(
            tournament_id=self.tour.id, player_id=self.players[0].id).one()
        row.matches = row.bat_innings = row.bowl_innings = 2
        row.bat_runs, row.bat_balls, row.bat_outs, row.highest_score = 160, 80, 0, 100
        row.bowl_wickets, row.bowl_balls = 8, 12
        for field in DETAILED_STAT_FIELDS:
            setattr(row, field, None)

        delivery = dict(innings=1, phase="middle", bid="91", legal=True,
                        wicket=True, bowler_wicket=True, bowler=row.name,
                        bat_runs=0, faced=1, conceded=0, team_runs=0)
        telemetry = dict(version=1, innings_starts={"1": {"complete": True}},
                         deliveries=[dict(delivery, wicket_number=i) for i in range(1, 4)])
        line = dict(user_id=row.user_id, player_id=row.player_id, name=row.name,
                    team_name=row.team_name, batted=True, bat_balls=40, bowled=True)
        self.session.add(TournamentMatch(tournament_id=self.tour.id, status="completed",
            scorecard_json=json.dumps([dict(line, roster_id=91, bat_runs=60, bowl_balls=3,
                bowl_wickets=3, record_detail=telemetry,
                match_potm={"name": row.name, "team": row.team_name})])))
        match = Match(user1_id=row.user_id, user2_id=row.user_id, status="completed")
        self.session.add(match)
        self.session.flush()
        self.session.add_all([
            TournamentMatch(tournament_id=self.tour.id, match_id=match.id, status="completed",
                scorecard_json=json.dumps([dict(line, roster_id=91, bat_runs=100, bowl_balls=9,
                    bowl_wickets=5, hattricks=0)])),
            MatchScorecardImage(match_id=match.id, card_type="summary", innings=0,
                payload_json=json.dumps(dict(potm_name=row.name, potm_player_id=row.player_id,
                                             potm_team=f"{row.team_name} (Bot)"))),
        ])
        # Older aggregates kept the stable roster id, even when counters were NULL.
        row.roster_id = 91
        self.session.commit()
        args = [self.series.name, "|", row.name, "|", "Both"]

        def assert_player_card():
            response = H._prepare_seasons(" ".join(args), ALICE)
            for label, count in (("50s", 1), ("100s", 1), ("3-Fers", 1),
                                 ("5-Fers", 1), ("Hattricks", 1), ("POTM", 2)):
                expected = f"{label}: {count}" if label=="POTM" else f"{label} <b>{count}</b>"
                self.assertIn(expected, response["text"])
            self.assertNotIn("not recorded", response["text"])
            self.assertIn("Hattricks", str(response["blocks"]))

        assert_player_card()
        self.session.refresh(row)
        self.assertIsNone(row.hattricks)
        saved = season_archive.delete_tournament(self.session, self.tour, keep_stats=True)
        archived = next(p for p in saved.players if p.player_id == row.player_id)
        # Reproduce an archive made before the counter columns were added.
        for field in DETAILED_STAT_FIELDS:
            setattr(archived, field, None)
        self.session.commit()
        assert_player_card()

        older = StatsSeason(name="Older season")
        older.players.append(StatsSeasonPlayer(
            name=archived.name, player_id=archived.player_id, matches=1,
            **dict.fromkeys(DETAILED_STAT_FIELDS)))
        self.session.add(older)
        self.session.flush()
        self.LS.attach_season(self.session, self.series, saved=older)
        self.session.commit()
        response = H._prepare_seasons(" ".join(args), ALICE)
        self.assertIn("50s <b>1+</b>", response["text"])
        self.assertIn("POTM: 2+", response["text"])
        self.assertIn("Ducks <b>—</b>", response["text"])
        self.assertIn("+ = at least this many", response["text"])

    def test_direct_history_views_and_season_pagination(self):
        from handlers import league_seasons as H
        from services import league_season_service as LS
        from types import SimpleNamespace
        self.call(H.seasons_handler, ALICE, args=["S1"])
        self.assertIn("Top batters",self.replies[-1])
        for command, label in [("Hall of Fame","Hall of Fame"),("Awards","Season awards"),
                               ("Best XI","Official Best XI"),("Owners","Ownership register"),
                               ("Captains","Player captains"),("Franchises","Franchise Legacy")]:
            self.call(H.seasons_handler, ALICE,args=command.split())
            self.assertIn(label,self.replies[-1])
        rows=[{"season":SimpleNamespace(season_no=i,id=i)} for i in range(20,0,-1)]
        markup=H._overview_keyboard(self.series,rows,ALICE,page=2)
        buttons=[b for row in markup.inline_keyboard for b in row]
        self.assertIn("S1",[b.text for b in buttons])
        self.assertNotIn("S20",[b.text for b in buttons])
        self.assertTrue(all(len(b.callback_data.encode())<=64 for b in buttons))

    def test_history_franchise_and_compare_use_competition_scope(self):
        from handlers import league_seasons as H
        self.call(H.seasons_handler,ALICE,args=["Mumbai","|","Legacy"])
        self.assertIn("Franchise Legacy",self.replies[-1])
        self.assertIn("Mumbai",self.replies[-1])
        self.call(H.seasons_handler,ALICE,args=["S1","vs","S999"])
        self.assertIn("Choose two",self.replies[-1])

    def test_buttons_answer_only_the_opener(self):
        from handlers import league_seasons as H
        self.call(H.seasons_handler, ALICE)
        data = self.buttons()[0].callback_data
        self.call(H.seasons_callback, BOB, data=data)
        self.assertIn("Only the person", self.answers[-1])

    def test_a_player_by_name_alone(self):
        from handlers import league_seasons as H
        self.call(H.seasons_handler, ALICE, args=self.players[0].name.split())
        self.assertIn(self.players[0].name, self.replies[-1])

    def test_command_and_buttons_leave_the_event_loop_responsive(self):
        import threading
        from handlers import league_seasons as H
        original = H.LS.overview
        loop_thread = threading.get_ident()
        for callback in (False, True):
            with self.subTest(callback=callback):
                entered, release = threading.Event(), threading.Event()
                worker_threads = []

                def slow_overview(*args, **kwargs):
                    worker_threads.append(threading.get_ident())
                    entered.set()
                    if not release.wait(3):
                        raise RuntimeError('Event loop did not release the statistics worker')
                    return original(*args, **kwargs)

                async def run():
                    data = f'ls_o_{self.series.id}_0_{ALICE}' if callback else None
                    update = self.update(ALICE, data=data)
                    handler = H.seasons_callback if callback else H.seasons_handler
                    task = asyncio.create_task(handler(update, SimpleNamespace(args=[])))
                    try:
                        self.assertTrue(await asyncio.to_thread(entered.wait, 5))
                        self.assertFalse(task.done())
                        self.assertNotEqual(loop_thread, worker_threads[0])
                        if callback:
                            self.assertIn(None, self.answers)  # button acknowledged before slow work
                    finally:
                        release.set()
                        await task

                with patch.object(H.LS, 'overview', side_effect=slow_overview):
                    asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
