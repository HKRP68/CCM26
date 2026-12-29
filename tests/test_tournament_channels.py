"""Multi-channel photo captions, Super Over albums, retries and ceremony mirrors."""
import asyncio
import io
import json
import os
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _tour_fixture as F


def setUpModule(): F.setup_module_db()
def tearDownModule(): F.teardown_module_db()


class ChannelTests(F.FourTeamCase):
    def setUp(self):
        super().setUp()
        from services import tournament_channels as C
        self.C = C
        self.image = C.fallback_card('MATCH SUMMARY')

    def finish(self):
        self.finish_league()
        for fx in self.fixtures(stage='semifinal'):
            self.ts.simulate_fixture(self.session, fx.id, '1')
        final = self.fixtures(stage='final')[0]
        self.ts.simulate_fixture(self.session, final.id, '1')
        self.session.commit()
        return final

    def bot(self):
        return SimpleNamespace(send_photo=AsyncMock(return_value=SimpleNamespace(message_id=1, photo=[])),
            send_media_group=AsyncMock(return_value=[SimpleNamespace(message_id=2), SimpleNamespace(message_id=3)]), send_message=AsyncMock())

    def test_channels_validate_and_deduplicate(self):
        self.assertEqual(self.C.set_channels(self.tour, '@MyChannel\n-10012345, @mychannel'), ['@mychannel', '-10012345'])
        for invalid in ('12345', '@bad', 'https://evil.example', '@channel;private'):
            with self.assertRaises(ValueError): self.C.set_channels(self.tour, invalid)

    def test_two_destinations_get_one_photo_caption_and_no_duplicate(self):
        from models import TournamentChannelPost as Post
        self.C.set_channels(self.tour, '@channel_one\n@channel_two')
        rows = self.C.queue(self.session, self.tour, 'match:100', 'match', '🏏 Result summary', self.image)
        ids = [r.id for r in rows]; self.session.commit()
        bot = self.bot(); context = SimpleNamespace(bot=bot)
        asyncio.run(self.C.dispatch(context, ids=ids)); asyncio.run(self.C.dispatch(context, ids=ids))
        self.assertEqual(bot.send_photo.await_count, 2)
        self.assertEqual({c.kwargs['chat_id'] for c in bot.send_photo.call_args_list}, {'@channel_one', '@channel_two'})
        self.assertTrue(all(c.kwargs['caption'] == '🏏 Result summary' for c in bot.send_photo.call_args_list))
        bot.send_message.assert_not_awaited()
        self.session.expire_all()
        self.assertEqual(self.session.query(Post).filter_by(tournament_id=self.tour.id, status='sent').count(), 2)

    def test_failure_in_one_channel_retries_without_reposting_successful_channel(self):
        from models import TournamentChannelPost as Post
        self.C.set_channels(self.tour, '@channel_one @channel_two')
        ids = [r.id for r in self.C.queue(self.session, self.tour, 'match:retry', 'match', 'Result', self.image)]
        self.session.commit()
        async def send(**kwargs):
            if kwargs['chat_id'] == '@channel_two': raise RuntimeError('missing permission')
            return SimpleNamespace(message_id=1)
        bot = self.bot(); bot.send_photo.side_effect = send
        asyncio.run(self.C.dispatch(SimpleNamespace(bot=bot), ids=ids))
        self.session.expire_all()
        pending = self.session.query(Post).filter_by(tournament_id=self.tour.id, status='pending').one()
        self.assertIn('missing permission', pending.last_error)
        pending.next_attempt_at = None; self.session.commit()
        bot.send_photo = AsyncMock(return_value=SimpleNamespace(message_id=4))
        asyncio.run(self.C.dispatch(SimpleNamespace(bot=bot), ids=ids))
        self.assertEqual(bot.send_photo.await_count, 1)
        self.assertEqual(bot.send_photo.call_args.kwargs['chat_id'], '@channel_two')

    def test_super_over_is_one_media_group_with_summary_as_image_caption(self):
        final = self.finish()
        final.match_id = 90001; final.inn1_runs = final.inn2_runs = 172
        final.inn1_wickets, final.inn2_wickets = 6, 1
        final.inn1_balls = final.inn2_balls = 120
        self.C.set_channels(self.tour, '@channel_one @channel_two'); self.session.commit()
        state = dict(tournament_id=self.tour.id, match_id=90001, inn1_bat_team='Delhi Demons', bat_team_name='Atlético de Kolkata')
        result = dict(tie=False, winner='Atlético de Kolkata', margin=2, margin_type='wickets')
        so = dict(so_innings=[dict(team='Delhi Demons', runs=0, wickets=2, overs='0.2'),
                             dict(team='Atlético de Kolkata', runs=1, wickets=0, overs='0.1')])
        star = dict(name='Sanju Samson', bat=dict(runs=82, balls=55, out=False), bowl={})
        bot = self.bot()
        with patch('handlers.cipl_play._build_cipl_summary_image', return_value=self.image), \
                patch('handlers.cipl_play._cipl_potm_select', return_value=star), \
                patch('handlers.super_over._build_super_over_card', return_value=self.image):
            asyncio.run(self.C.publish_match(SimpleNamespace(bot=bot), state, result, super_over=so))
            asyncio.run(self.C.publish_match(SimpleNamespace(bot=bot), state, result, super_over=so))
        self.assertEqual(bot.send_media_group.await_count, 2)
        media = bot.send_media_group.call_args.kwargs['media']
        self.assertEqual(len(media), 2)
        caption = media[0].caption
        for link in ('@cricmasterultra', '@cmugames'):
            self.assertIn(link, caption)
        for text in ('FINAL MATCH', 'MATCH TIED', '172/6', '172/1', '0/2 (0.2', '1/0 (0.1', 'Sanju Samson', '149.1', 'CHAMPIONS', '2 WICKETS'):
            self.assertIn(text, caption)
        self.assertLessEqual(len(caption.encode('utf-16-le'))//2, 1024)
        self.assertIsNone(media[1].caption)
        bot.send_photo.assert_not_awaited(); bot.send_message.assert_not_awaited()

    def played(self, chat_id):
        final = self.finish()
        final.match_id = 90011; final.is_simulated = False
        self.session.commit()
        bot = self.bot()
        state = dict(tournament_id=self.tour.id, match_id=90011, chat_id=chat_id, inn1_bat_team='Delhi', bat_team_name='Kolkata')
        with patch('handlers.cipl_play._build_cipl_summary_image', return_value=self.image), patch('handlers.cipl_play._cipl_potm_select', return_value=None):
            for _ in range(2):
                asyncio.run(self.C.publish_match(SimpleNamespace(bot=bot), state, dict(tie=False, winner='Delhi', margin=2, margin_type='runs')))
        return [c.kwargs['chat_id'] for c in bot.send_photo.call_args_list], bot

    def test_the_news_channel_gets_every_result_once(self):
        self.tour.news_chat_id = -100777
        places, bot = self.played(-10042)
        self.assertEqual(places, [-100777])
        self.assertIn('DELHI WON BY 2 RUNS', bot.send_photo.call_args.kwargs['caption'].upper())

    def test_a_match_played_in_the_news_chat_is_not_posted_there_again(self):
        self.tour.news_chat_id = -100777
        self.C.set_channels(self.tour, '@channel_one')
        self.assertEqual(self.played(-100777)[0], ['@channel_one'])

    def test_a_channel_known_by_name_and_by_id_is_one_channel(self):
        from services import news_place
        news_place.use(self.session, self.tour, dict(id=-100778, title='CMU', type='channel', username='Channel_One'))
        self.C.set_channels(self.tour, '@channel_one')
        self.session.commit()
        self.assertEqual(self.C.result_channels(self.tour), ['@channel_one'])
        self.C.set_channels(self.tour, '')
        self.assertEqual(self.C.result_channels(self.tour), ['-100778'])

    def test_a_result_settled_by_an_admin_goes_there_too(self):
        self.tour.news_chat_id = -100779
        fx = self.fixtures(1)[0]
        with patch('services.scorecard_delivery.render_card', return_value=self.image):
            self.ts.record_manual_result(self.session, fx.id, inn1_runs=170, inn1_wickets=5, inn1_overs='20', inn2_runs=150, inn2_wickets=9, inn2_overs='20')
        self.session.commit()
        from models import TournamentChannelPost as Post
        self.assertEqual([r.chat_id for r in self.session.query(Post).filter_by(tournament_id=self.tour.id, kind='match')], ['-100779'])

    def test_unfinished_match_never_publishes(self):
        fx = self.fixtures(1)[0]; fx.match_id = 90002
        self.C.set_channels(self.tour, '@channel_one'); self.session.commit()
        bot = self.bot()
        asyncio.run(self.C.publish_match(SimpleNamespace(bot=bot), {'tournament_id':self.tour.id,'match_id':90002}, {'tie':True}))
        bot.send_photo.assert_not_awaited(); bot.send_media_group.assert_not_awaited()

    def test_result_caption_links_to_the_actual_match_with_original_chat(self):
        final = self.finish()
        final.match_id = 90003
        state = dict(match_id=90003, chat_id=-10042, inn1_bat_team='Delhi', bat_team_name='Kolkata')
        result = dict(winner='Delhi', margin=2, margin_type='runs')
        with patch.dict(os.environ, {'BOT_USERNAME': 'MatchBot', 'MINIAPP_NAME': 'play'}), \
                patch('handlers.cipl_play._cipl_potm_select', return_value=None):
            for so in (None, {'so_innings': [dict(team='Delhi', runs=12, wickets=0, overs='1')]}):
                text = self.C.match_caption(self.tour, final, state, result, super_over=so)
                self.assertIn('Tap to view full match:', text)
                self.assertIn('https://t.me/MatchBot/play?startapp=cricket_90003_-10042', text)

    def test_numeric_channel_id_is_sent_as_a_telegram_chat_id(self):
        self.C.set_channels(self.tour, '-1001234567890')
        ids = [r.id for r in self.C.queue(self.session, self.tour, 'id-result', 'match', 'Result', self.image)]
        self.session.commit()
        bot = self.bot()
        asyncio.run(self.C.dispatch(SimpleNamespace(bot=bot), ids=ids))
        self.assertEqual(bot.send_photo.call_args.kwargs['chat_id'], -1001234567890)
        bot.send_message.assert_not_awaited()

    def test_ceremony_mirrors_exactly_eleven_awards_once_to_each_channel(self):
        from services import tournament_awards as A, tournament_ceremony as C
        from models import TournamentChannelPost as Post
        self.finish()
        self.C.set_channels(self.tour, '@channel_one @channel_two'); self.session.commit()
        bot = self.bot()
        with patch.object(C, 'award_photo', return_value=self.image), patch.object(C.asyncio, 'sleep', new=AsyncMock()):
            asyncio.run(C.present(SimpleNamespace(bot=bot), self.tour.id, -10055))
        self.assertEqual(bot.send_photo.await_count, 33)
        for destination in (-10055, '@channel_one', '@channel_two'):
            captions = [c.kwargs['caption'] for c in bot.send_photo.call_args_list if c.kwargs['chat_id'] == destination]
            self.assertEqual(len(captions), 11)
            for award, caption in zip(A.CEREMONY_AWARDS, captions): self.assertIn(A.AWARD_LABEL[award], caption)
            self.assertFalse(any('<b>🏆 Champion</b>' in c or '<b>🥈 Runner-up</b>' in c for c in captions))
        self.session.expire_all()
        self.assertEqual(self.session.query(Post).filter_by(tournament_id=self.tour.id, status='sent').count(), 22)
        with self.assertRaises(ValueError): asyncio.run(C.present(SimpleNamespace(bot=bot), self.tour.id, -10055))
        self.assertEqual(bot.send_photo.await_count, 33)

    def test_manual_result_is_queued_inside_its_transaction(self):
        from models import TournamentChannelPost as Post
        self.C.set_channels(self.tour, '@channel_one'); self.session.commit()
        fixture = self.fixtures(1)[0]
        with patch('services.scorecard_delivery.render_card', return_value=self.image):
            self.ts.simulate_fixture(self.session, fixture.id, '1')
        self.assertEqual(self.session.query(Post).filter_by(tournament_id=self.tour.id).count(), 1)
        self.session.rollback()
        self.assertEqual(self.session.query(Post).filter_by(tournament_id=self.tour.id).count(), 0)

    def test_simulation_queues_without_rendering_and_renders_after_commit(self):
        from models import TournamentChannelPost as Post
        self.C.set_channels(self.tour, '@channel_one'); self.session.commit()
        fx = self.fixtures(1)[0]
        with patch('services.scorecard_delivery.render_card', return_value=self.image) as render:
            self.ts.simulate_fixture(self.session, fx.id, '1', margin_type='runs', margin_value=35)
            render.assert_not_called()
            row = self.session.query(Post).filter_by(tournament_id=self.tour.id).one()
            self.assertIn('SIMULATED RESULT', row.caption)
            self.assertIn('35 RUNS', row.caption)
            self.assertTrue(row.photo)
            post_id = row.id
            self.session.commit()
            bot = self.bot()
            asyncio.run(self.C.dispatch(SimpleNamespace(bot=bot), ids=[post_id]))
            render.assert_called_once()
            bot.send_photo.assert_awaited_once()
        self.session.expire_all()
        self.assertEqual('sent', self.session.get(Post, post_id).status)

    def _full_fixture(self, margin_type="runs", margin_value=35):
        import random
        from models import ChallengePlayer
        fx = self.fixtures(1)[0]
        for team in self.teams.values():
            if team.id not in (fx.team1_id, fx.team2_id):
                continue
            for i, role in enumerate(["WK"] + ["Batsman"]*5 + ["Bowler"]*5):
                self.session.add(ChallengePlayer(team_id=team.challenge_team_id,
                    name=f"{team.name} {i}", sort_order=i,
                    details_json=json.dumps(dict(category=role, rating=85,
                        bat_rating=80, bowl_rating=80))))
        self.session.commit()
        self.ts.simulate_fixture(self.session, fx.id, "2", rng=random.Random(44),
            margin_type=margin_type, margin_value=margin_value, full_scorecard=True)
        return fx

    def test_full_simulation_delivers_album_and_report_to_group_and_channel(self):
        from models import TournamentChannelPost as Post, TournamentPlayerStats
        from services import tournament_webapp
        self.C.set_channels(self.tour, '@channel_one -100555')
        self.session.commit()
        with patch('services.scorecard_delivery.render_card', return_value=self.image) as render:
            fx = self._full_fixture()
            self.assertEqual(fx.inn1_runs - fx.inn2_runs, 35)
            render.assert_not_called()
            package = self.C._simulation_package(self.session, self.tour, fx)
            self.assertEqual(4, len(package['cards']))
            self.assertEqual(11, len(package['cards'][0]['payload']['batsmen_rows']))
            self.assertTrue(package['summary']['potm_name'])
            self.assertTrue(package['summary']['top_per_team']['inn1']['batters'])
            self.assertIn("BALL BY BALL", package['report'])
            self.assertIn("SIMULATED MATCH", package['report'])
            data = tournament_webapp.fixture_scorecard(self.session, self.tour, fx.id)
            self.assertFalse(data['summary_only'])
            self.assertTrue(data['simulated'])
            self.assertEqual(2, len(data['innings']))
            self.assertEqual(22, self.session.query(TournamentPlayerStats).filter_by(
                tournament_id=self.tour.id).count())
            posts = self.session.query(Post).filter_by(tournament_id=self.tour.id).all()
            self.assertEqual(4, len(posts))
            self.assertEqual({'@channel_one', '-100555'}, {p.chat_id for p in posts})
            ids = [p.id for p in posts]
            self.session.commit()
            bot = self.bot()
            bot.send_document = AsyncMock(return_value=SimpleNamespace(message_id=7))
            context = SimpleNamespace(bot=bot)
            asyncio.run(self.C.dispatch(context, ids=ids))
            asyncio.run(self.C.dispatch(context, ids=ids))
            self.assertEqual(2, bot.send_media_group.await_count)
            self.assertEqual(2, bot.send_document.await_count)
            self.assertEqual(10, render.call_count)
            for call in bot.send_media_group.call_args_list:
                self.assertEqual(5, len(call.kwargs['media']))
                self.assertIn('PLAYER OF THE MATCH', call.kwargs['media'][0].caption)
            for call in bot.send_document.call_args_list:
                self.assertIn('BALL BY BALL', call.kwargs['document'].getvalue().decode())
            bot.send_photo.assert_not_awaited()
        self.session.expire_all()
        self.assertEqual(4, self.session.query(Post).filter_by(tournament_id=self.tour.id,
            status='sent').count())

    def test_full_simulated_report_retry_does_not_repeat_album(self):
        from models import TournamentChannelPost as Post
        # The registered tournament group alone is enough for delivery.
        fx = self._full_fixture("wickets", 7)
        self.assertEqual(3, fx.inn2_wickets)
        ids = [p.id for p in self.session.query(Post).filter_by(tournament_id=self.tour.id).all()]
        self.assertEqual(2, len(ids))
        self.session.commit()
        bot = self.bot()
        bot.send_document = AsyncMock(side_effect=RuntimeError("temporary upload failure"))
        context = SimpleNamespace(bot=bot)
        with patch('services.scorecard_delivery.render_card', return_value=self.image):
            asyncio.run(self.C.dispatch(context, ids=ids))
            self.session.expire_all()
            report = self.session.query(Post).filter_by(tournament_id=self.tour.id,
                kind='sim_report').one()
            self.assertEqual('pending', report.status)
            report.next_attempt_at = None
            self.session.commit()
            bot.send_document = AsyncMock(return_value=SimpleNamespace(message_id=8))
            asyncio.run(self.C.dispatch(context, ids=ids))
        self.assertEqual(1, bot.send_media_group.await_count)
        self.assertEqual(1, bot.send_document.await_count)

    def test_removed_simulation_is_not_published_by_deferred_worker(self):
        from models import TournamentChannelPost as Post
        self.C.set_channels(self.tour, '@channel_one'); self.session.commit()
        fx = self.fixtures(1)[0]
        self.ts.simulate_fixture(self.session, fx.id, '1', margin_type='runs', margin_value=35)
        post_id = self.session.query(Post).filter_by(tournament_id=self.tour.id).one().id
        self.session.commit()
        self.ts.delete_tournament_match(self.session, fx.id)
        self.session.commit()
        bot = self.bot()
        with patch('services.scorecard_delivery.render_card') as render:
            asyncio.run(self.C.dispatch(SimpleNamespace(bot=bot), ids=[post_id]))
            render.assert_not_called()
        bot.send_photo.assert_not_awaited()
        self.session.expire_all()
        self.assertEqual('cancelled', self.session.get(Post, post_id).status)

    def test_simulation_removed_during_render_is_cancelled(self):
        from database import get_session
        from models import TournamentChannelPost as Post
        self.C.set_channels(self.tour, '@channel_one'); self.session.commit()
        fid = self.fixtures(1)[0].id
        self.ts.simulate_fixture(self.session, fid, '1', margin_type='runs', margin_value=35)
        post_id = self.session.query(Post).filter_by(tournament_id=self.tour.id).one().id
        self.session.commit()

        def render_then_remove(*args):
            session = get_session()
            try:
                self.ts.delete_tournament_match(session, fid)
                session.commit()
            finally:
                session.close()
            return self.image

        bot = self.bot()
        with patch('services.scorecard_delivery.render_card', side_effect=render_then_remove) as render:
            asyncio.run(self.C.dispatch(SimpleNamespace(bot=bot), ids=[post_id]))
            render.assert_called_once()
        bot.send_photo.assert_not_awaited()
        bot.send_media_group.assert_not_awaited()
        self.session.expire_all()
        row = self.session.get(Post, post_id)
        self.assertEqual('cancelled', row.status)
        self.assertEqual(b'', row.photo)

    def test_replaced_simulation_during_render_does_not_send_old_result(self):
        from database import get_session
        from models import TournamentChannelPost as Post
        self.C.set_channels(self.tour, '@channel_one'); self.session.commit()
        fid, tid = self.fixtures(1)[0].id, self.tour.id
        self.ts.simulate_fixture(self.session, fid, '1', margin_type='runs', margin_value=35)
        post_id = self.session.query(Post).filter_by(tournament_id=tid).one().id
        self.session.commit()

        def render_then_replace(*args):
            session = get_session()
            try:
                self.ts.delete_tournament_match(session, fid)
                self.ts.simulate_fixture(session, fid, '2', margin_type='runs', margin_value=20)
                session.commit()
            finally:
                session.close()
            return self.image

        bot = self.bot()
        with patch('services.scorecard_delivery.render_card', side_effect=render_then_replace):
            asyncio.run(self.C.dispatch(SimpleNamespace(bot=bot), ids=[post_id]))
        bot.send_photo.assert_not_awaited()
        self.session.expire_all()
        self.assertEqual('cancelled', self.session.get(Post, post_id).status)
        new_post = self.session.query(Post).filter_by(tournament_id=tid, status='pending').one()
        self.assertNotEqual(post_id, new_post.id)
        self.assertIn('20 RUNS', new_post.caption)
        new_id = new_post.id
        self.session.commit()
        with patch('services.scorecard_delivery.render_card', return_value=self.image):
            asyncio.run(self.C.dispatch(SimpleNamespace(bot=bot), ids=[new_id]))
        bot.send_photo.assert_awaited_once()
        self.session.expire_all()
        self.assertEqual('sent', self.session.get(Post, new_id).status)

    def test_pending_removed_award_is_cancelled_instead_of_posted(self):
        from models import TournamentHonour, TournamentChannelPost as Post
        self.finish()
        self.C.set_channels(self.tour, '-1001234567890')
        old = TournamentHonour(tournament_id=self.tour.id, tournament_name=self.tour.name, award='best_catch')
        self.session.add(old); self.session.flush()
        row = self.C.queue(self.session, self.tour, f'award:{old.id}', 'ceremony', 'Old manual award', self.image)[0]
        ident = row.id
        self.session.commit()
        bot = self.bot()
        asyncio.run(self.C.dispatch(SimpleNamespace(bot=bot), ids=[ident]))
        self.session.expire_all()
        self.assertEqual(self.session.get(Post, ident).status, 'cancelled')
        bot.send_photo.assert_not_awaited(); bot.send_message.assert_not_awaited()

    def test_overs_and_long_caption_do_not_become_separate_text_messages(self):
        from PIL import Image
        self.C.set_channels(self.tour, '@channel_one')
        link = 'https://t.me/MatchBot/play?startapp=cricket_90003_-10042'
        full = 'Super Over histories\n' + ('Very long match summary line.\n' * 100) + '\n\n📲 Tap to view full match:\n' + link
        full += '\n\n' + self.C.OFFICIAL_LINKS
        row = self.C.queue(self.session, self.tour, 'long', 'match', full, self.image)[0]
        self.session.commit()
        self.assertLessEqual(len(row.caption.encode('utf-16-le'))//2, 1024)
        self.assertIn('Tap to view full match:', row.caption)
        self.assertIn(link, row.caption)
        self.assertIn('@cricmasterultra', row.caption)
        self.assertIn('@cmugames', row.caption)
        self.assertGreater(Image.open(io.BytesIO(row.photo)).height, Image.open(io.BytesIO(self.image)).height)
        bot = self.bot(); asyncio.run(self.C.dispatch(SimpleNamespace(bot=bot), ids=[row.id]))
        bot.send_photo.assert_awaited_once(); bot.send_message.assert_not_awaited()

    def test_two_super_overs_include_both_rounds_and_the_deciding_scores(self):
        final = self.finish()
        state = dict(inn1_bat_team='Delhi', bat_team_name='Kolkata')
        innings = [dict(team=team, runs=runs, wickets=wickets, overs=overs)
                   for team,runs,wickets,overs in [('Delhi',10,1,'1.0'),('Kolkata',10,2,'1.0'),
                                                   ('Kolkata',12,1,'1.0'),('Delhi',13,0,'0.5')]]
        so = dict(so_innings=innings, so_number=2, _winner_uid=1, _margin_text='won by 2 wickets')
        with patch('handlers.super_over._build_super_over_card', return_value=self.image) as render:
            photo = self.C.super_over_image(so)
        self.assertEqual(render.call_count, 2)
        self.assertEqual(render.call_args_list[0].args[0]['so_innings'], innings[:2])
        self.assertEqual(render.call_args_list[0].args[0]['_margin_text'], 'Super Over tied')
        self.assertEqual(render.call_args_list[1].args[0]['so_innings'], innings[2:])
        self.assertEqual(render.call_args_list[1].args[0]['_winner_uid'], 1)
        from PIL import Image
        self.assertEqual(Image.open(io.BytesIO(photo)).height, 2*Image.open(io.BytesIO(self.image)).height)
        with patch('handlers.cipl_play._cipl_potm_select', return_value=None):
            text = self.C.match_caption(self.tour, final, state, dict(winner='Delhi',margin=2,margin_type='wickets'), super_over=so)
        self.assertIn('SUPER OVER 2 RESULT', text)
        self.assertIn('13/0 (0.5', text)

    def test_channel_command_requires_admin_and_saves_multiple_destinations(self):
        from handlers import tournament_admin as H
        from database import get_session
        update = SimpleNamespace()
        context = SimpleNamespace(args=[f'#{self.tour.id}', 'add', '@first_channel', '-1001234567890'])
        with patch.object(H, '_require_admin', new=AsyncMock(return_value=True)), patch.object(H, 'get_session', get_session), patch.object(H, '_reply', new=AsyncMock()):
            asyncio.run(H.tchannels_handler(update, context))
        self.session.expire_all()
        self.assertEqual(self.C.channels(self.tour), ['@first_channel', '-1001234567890'])
        with patch.object(H, '_require_admin', new=AsyncMock(return_value=False)), patch.object(H, 'get_session') as access:
            asyncio.run(H.tchannels_handler(update, context))
            access.assert_not_called()

    def test_deciding_super_over_card_uses_the_last_round(self):
        from handlers.super_over import _build_super_over_card
        innings = [dict(team=team, runs=runs, wickets=0, overs='1.0', batters=[], bowlers=[])
                   for team, runs in [('Delhi', 10), ('Kolkata', 10), ('Kolkata', 12), ('Delhi', 13)]]
        so = dict(so_innings=innings, teams={1: {'name': 'Delhi'}}, _winner_uid=1, so_number=2)
        with patch('services.match_summary_card.generate_match_summary', return_value=self.image) as render, \
                patch('services.config_service.get_config', return_value={}), \
                patch('services.card_identity.open_session'), \
                patch('services.card_identity.summary_visuals', return_value={}):
            self.assertEqual(_build_super_over_card(so), self.image)
        self.assertEqual(render.call_args.kwargs['inn1_runs'], 12)
        self.assertEqual(render.call_args.kwargs['inn2_runs'], 13)
        self.assertEqual(render.call_args.kwargs['header_right'], 'OVER 2')
