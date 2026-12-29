"""Warm-up matches: real matches between a tournament's teams that count for nothing."""
import asyncio
import json
import os
import random
import sys
from types import SimpleNamespace as N
from unittest.mock import AsyncMock, MagicMock

os.environ.setdefault("BOT_TOKEN", "1:x")
os.environ.setdefault("DATABASE_URL", "sqlite://")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pytest

import database
import models_cmu_emoji, models_events, models_rewind, models_universe  # noqa: E401,F401  (their tables)
from handlers import challenge, cipl_play, warmups as H
from models import (Match, PlayerGameStats, TournamentDynamicsConfig, TournamentInjury, TournamentMatch, TournamentPlayerStats, TournamentTeam, TournamentWarmup as W, User)
from services import warmups as U
from services.stats_hub import shared_commands
from services.tournament_dynamics_config import invalidate_cache
from test_team_sheet import empty, world  # noqa: F401


# ── The draw ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("count, matches, twice", [(2, 1, 0), (8, 4, 0), (14, 7, 0), (15, 8, 1), (3, 2, 1)])
def test_everybody_plays_and_one_plays_twice_when_the_number_is_odd(count, matches, twice):
    for seed in range(20):
        drawn = U.pairs(range(1, count + 1), random.Random(seed))
        played = [t for pair in drawn for t in pair]
        assert len(drawn) == matches and set(played) == set(range(1, count + 1)) and len(played) - len(set(played)) == twice
        assert all(a != b for a, b in drawn) and len({frozenset(p) for p in drawn}) == matches
        both = [t for t in set(played) if played.count(t) == 2]
        assert all(sorted(pair.index(t) for pair in drawn if t in pair) == [0, 1] for t in both)        # once at home, once away


def test_one_team_can_not_warm_up():
    with pytest.raises(U.Refused):
        U.pairs([1])


# ── One match, from the draw to the result ───────────────────────────

GROUP = -100777


@pytest.fixture
def ground(world, monkeypatch):
    """Alpha is at home against Bravo, and every module reads the test's database."""
    from handlers import match, named_teams
    from services import home_ground, xi_memory_service
    for module in (challenge, cipl_play, H, match, named_teams, xi_memory_service):
        if hasattr(module, "get_session"):
            monkeypatch.setattr(module, "get_session", database.get_session)
    world.tour.pitch_mode, world.tour.announce_chat_id, world.tour.dynamics_enabled = home_ground.MODE, GROUP, True
    for team, owner in zip(world.teams, (world.owner, world.rival)):
        team.owner_tg_id = owner
    world.db.add(W(tournament_id=world.tour.id, no=1, team1_id=world.teams[0].id, team2_id=world.teams[1].id, home_team_id=world.teams[0].id, status="scheduled"))
    world.db.add(TournamentDynamicsConfig(enabled=True))
    world.db.commit()
    invalidate_cache()
    world.w = world.db.query(W).one()
    world.ctx = N(bot_data={}, job_queue=None, bot=MagicMock())
    count = iter(range(1, 10 ** 6))

    def sent(*args, **kwargs):
        return N(message_id=next(count), chat_id=GROUP, photo=[N(file_id="x")], reply_text=AsyncMock(side_effect=sent), delete=AsyncMock(), edit_text=AsyncMock())
    for name in ("send_message", "send_photo", "delete_message", "edit_message_text", "pin_chat_message", "unpin_chat_message", "edit_message_reply_markup", "send_document"):
        setattr(world.ctx.bot, name, AsyncMock(side_effect=sent))

    def press(who, data):
        message = N(chat_id=GROUP, message_id=1, reply_text=AsyncMock(side_effect=sent))
        query = N(data=data, from_user=N(id=who, first_name="Someone", username=None, last_name=None), answer=AsyncMock(), message=message, edit_message_reply_markup=AsyncMock())
        world.query = query
        return N(callback_query=query)
    world.press = press
    world.said = lambda: str(world.query.answer.await_args)

    async def quiet(*args, **kwargs):
        return None
    monkeypatch.setattr(shared_commands, "running", lambda: dict(name="stats_hq"))
    monkeypatch.setattr(challenge, "_arm_selection_timer", quiet)
    monkeypatch.setattr(cipl_play, "_prompt_bowler", quiet)
    monkeypatch.setattr(cipl_play, "_schedule_cipl_recovery", lambda *a, **k: None)
    return world


async def begin(ground):
    """Both owners press, the toss is decided and the match is made. The state of the match."""
    await H.warmup_callback(ground.press(ground.rival, f"wu:ask:{ground.w.id}"), ground.ctx)
    await H.warmup_callback(ground.press(ground.owner, f"wu:go:{ground.w.id}:{ground.rival}"), ground.ctx)
    draft = next((v for k, v in ground.ctx.bot_data.items() if isinstance(v, dict) and v.get("warmup")), None)
    assert draft, ground.query.message.reply_text.await_args
    draft["toss_winner_side"] = "host"
    await challenge._after_toss_decided(ground.ctx, draft, draft["draft_id"], ground.query.message, "bat")
    answer = AsyncMock()
    await cipl_play._launch_after_toss(ground.ctx, N(answer=answer, message=ground.query.message, from_user=N(id=ground.owner)), draft, draft["draft_id"], "bat", "host")
    ground.db.expire_all()
    assert ground.w.match_id, answer.await_args
    ground.draft = draft
    return await cipl_play._gs(ground.ctx, ground.w.match_id)


def finish(state, first=(150, 6), second=(140, 8)):
    """The scores of a match that is over; the side that batted first is the home team."""
    state.update(innings=2, inn1_bat_team_id=state["bat_team_id"], inn1_bowl_team_id=state["bowl_team_id"], inn1_bat_team_name=state["bat_team_name"],
                 inn1_bowl_team_name=state["bowl_team_name"], inn1_runs=first[0], inn1_wickets=first[1], inn1_balls=120, inn1_bat_xi=state["bat_xi"], inn1_bowl_xi=state["bowl_xi"],
                 inn1_bat_stats=state["bat_stats"], inn1_bowl_stats=state["bowl_stats"])
    state.update(bat_team_id=state["inn1_bowl_team_id"], bowl_team_id=state["inn1_bat_team_id"], bat_team_name=state["inn1_bowl_team_name"], bowl_team_name=state["inn1_bat_team_name"],
                 bat_xi=state["inn1_bowl_xi"], bowl_xi=state["inn1_bat_xi"], bat_stats={}, bowl_stats={}, total_runs=second[0], total_wickets=second[1], target=first[0] + 1,
                 current_over=20, current_ball=6)
    return state


def test_it_is_played_with_everything_of_the_tournament_and_belongs_to_none(ground):
    ground.save()
    state = asyncio.run(begin(ground))
    match, tag = ground.db.get(Match, ground.w.match_id), state["warmup"]
    assert ground.w.status == "live" and ground.draft["host_tg_id"] == ground.owner        # the home team's owner is the host, whoever asked
    assert [p["name"] for p in state["bat_xi"]] == [n for n in ground.named()["xi"]] and state["impact_options"]
    assert state["home_ground"]["team"] == "Alpha" and match.pitch_type == state["home_ground"]["type"] == tag["pitch"]
    assert state["dynamics"] and state["broadcast_event"]["broadcast_tournament_id"] == ground.tour.id and U.look(state) == ground.tour.id
    assert match.tournament_id is None and not state["tournament_id"] and not state["reserved_fixture_id"] and state["stats_disabled"] and state["unranked"]
    assert not state["mid_match_injury_chance"] and json.dumps(state["warmup"])
    from services.tournament_only_service import is_tournament_match
    assert is_tournament_match(ground.db, match)        # an owner who may only play tournament matches can play it


def test_the_result_is_kept_on_the_warm_up_and_nowhere_else(ground):
    before = {t.id: (t.played, t.points, t.morale, t.unity) for t in ground.db.query(TournamentTeam)}
    owner = ground.db.query(User).filter_by(telegram_id=ground.owner).one()
    owner.total_coins = 5000
    ground.db.commit()
    fixtures = [(f.id, f.status, f.ground_slot, f.ground_wear) for f in ground.db.query(TournamentMatch).order_by(TournamentMatch.id)]

    async def play():
        state = finish(await begin(ground))
        await cipl_play._complete_match(ground.ctx, state["match_id"], state)
    asyncio.run(play())
    ground.db.expire_all()
    w = ground.w
    assert (w.status, w.inn1_runs, w.inn1_wickets, w.inn1_balls, w.inn2_runs, w.inn2_wickets, w.inn2_balls) == ("completed", 150, 6, 120, 140, 8, 120)
    assert w.winner_team_id == ground.teams[0].id and w.result_text == "Alpha won by 10 runs" and ground.db.get(Match, w.match_id).status == "completed"
    assert {t.id: (t.played, t.points, t.morale, t.unity) for t in ground.db.query(TournamentTeam)} == before
    assert [(f.id, f.status, f.ground_slot, f.ground_wear) for f in ground.db.query(TournamentMatch).order_by(TournamentMatch.id)] == fixtures
    assert not any(ground.db.query(m).count() for m in (TournamentPlayerStats, TournamentInjury, PlayerGameStats))
    assert ground.db.get(User, owner.id).total_coins == 5000 and not (ground.db.get(User, owner.id).matches_won or ground.db.get(User, owner.id).win_streak)
    assert "Warm-up match 1 is done" in str(ground.ctx.bot.mock_calls)


def played(state):
    """A little of everything on both sides, so every end card has something to show."""
    for side, bowl in (("inn1_bat", "inn1_bowl"), ("bat", "bowl")):
        state[f"{side}_stats"] = {str(p["roster_id"]): dict(runs=60 - 9 * i, balls=30 - 3 * i, fours=5 - i, sixes=2, out=i > 1, batted=True) for i, p in enumerate(state[f"{side}_xi"][:5])}
        state[f"{bowl}_stats"] = {str(p["roster_id"]): dict(runs=30 + i, balls=24, wickets=i % 3, dots=8) for i, p in enumerate(state[f"{bowl}_xi"][-5:])}
    state.update(inn1_bat_team=state["inn1_bat_team_name"], inn1_bowl_team=state["inn1_bowl_team_name"], inn1_overs="20.0", inn1_over_runs=[8] * 20, inn1_over_wkts=[0] * 20, over_runs=[7] * 20, over_wkts=[0] * 20)
    return state


@pytest.mark.parametrize("frozen", (True, False))
def test_its_end_cards_wear_the_design_of_the_tournament(ground, monkeypatch, frozen):
    from services import match_summary_card as plain, scorecard_delivery as sd
    from services.s7 import award, link, scorecard, summary
    if frozen:
        ground.tour.special_graphics_enabled, ground.tour.special_graphics_type = True, link.VARIANT
        ground.db.commit()
    link.forget()
    seen = {}
    for name, module, draw in (("summary", summary, "draw"), ("award", award, "draw"), ("batting", scorecard, "draw_batting"), ("bowling", scorecard, "draw_bowling")):
        monkeypatch.setattr(module, draw, lambda view, name=name, real=getattr(module, draw): seen.setdefault(name, []).append(view) or real(view))
    monkeypatch.setattr(sd, "_potm_card_enabled", lambda: True)
    ground.ctx.bot.send_media_group = AsyncMock(return_value=[])

    async def play():
        state = played(finish(await begin(ground)))
        assert state["warmup"]["no"] == 1 and not state["tournament_id"]
        await cipl_play._complete_match(ground.ctx, state["match_id"], state)
        return state["match_id"]
    mid = asyncio.run(play())
    link.forget()
    if not frozen:
        assert not seen
        return
    assert {k: len(v) for k, v in seen.items()} == {"summary": 1, "award": 1, "batting": 2, "bowling": 2}
    assert seen["summary"][0]["number"] == "WARM-UP 1" and "Warm-up 1" in seen["award"][0]["where"]
    assert ground.tour.name.upper() in seen["summary"][0]["where"]
    assert [(v["who"].name.upper(), v["other"].name.upper()) for v in seen["batting"]] == [("ALPHA", "BRAVO"), ("BRAVO", "ALPHA")]
    assert len(ground.ctx.bot.send_media_group.await_args.kwargs["media"]) == 4
    # /lastscorecard draws them again from what was kept, and still nothing says it was a tournament match.
    kept = sd.load_cards(mid)
    assert len(kept) == 5 and not any(c["payload"].get("tournament_id") for c in kept)
    seen.clear()
    assert all(sd.render_card(c["card_type"], c["payload"]) for c in kept) and len(seen) == 3


def test_its_super_over_card_wears_the_design_too(ground, monkeypatch):
    from handlers import super_over
    from services.s7 import link, summary
    ground.tour.special_graphics_enabled, ground.tour.special_graphics_type = True, link.VARIANT
    ground.db.commit()
    link.forget()
    seen = []
    monkeypatch.setattr(summary, "draw", lambda view, real=summary.draw: seen.append(view) or real(view))
    state = asyncio.run(begin(ground))
    side = lambda name, runs: dict(team=name, team_uid=1, runs=runs, wickets=0, overs="1.0", batters=[], bowlers=[])
    assert super_over._build_super_over_card(dict(mid=state["match_id"], so_innings=[side("Alpha", 12), side("Bravo", 9)], teams={1: dict(name="Alpha")}, _winner_uid=1, main_state=state))
    link.forget()
    assert seen[0]["number"] == "WARM-UP 1" and seen[0]["title"] == "SUPER OVER"


def test_the_channel_hears_how_it_ended(ground, monkeypatch):
    from services import tournament_channels as C
    state = finish(asyncio.run(begin(ground)))
    ground.tour.news_chat_id = -1009
    U.record(ground.db, state, winner_user_id=state["bat_team_id"])
    ground.db.commit()
    monkeypatch.setattr(cipl_play, "_cipl_potm_select", lambda *a: None)
    bot = AsyncMock()
    asyncio.run(C.publish_match(N(bot=bot), state, dict(tie=False, winner="Bravo", margin=4, margin_type="wickets"), photo=C.fallback_card("SUMMARY")))
    sent = bot.send_photo.await_args.kwargs
    assert sent["chat_id"] == -1009 and "WARM-UP 1" in sent["caption"] and "BRAVO WON BY 4 WICKETS" in sent["caption"].upper()


def test_a_tie_and_a_super_over(ground):
    state = asyncio.run(begin(ground))
    state = finish(state, (150, 6), (150, 7))
    w = U.record(ground.db, state, winner_user_id=state["bat_team_id"], super_over=True)
    assert w.winner_team_id == ground.teams[1].id and w.result_text == "Bravo won in a Super Over"
    assert U.record(ground.db, state) is None           # only once
    U.again(ground.db, ground.tour, w.id)
    ground.db.commit()
    assert w.status == "scheduled" and w.inn1_runs is None and w.home_team_id == ground.teams[0].id
    w.status, w.match_id = "live", state["match_id"]
    assert U.record(ground.db, state).result_text == "Match tied"


def test_who_is_away_can_bat_first(ground):
    state = finish(asyncio.run(begin(ground)))
    state["warmup"]["by_user"] = dict(zip(state["warmup"]["by_user"], reversed(state["warmup"]["by_user"].values())))
    w = U.record(ground.db, state, winner_user_id=state["bowl_team_id"])
    assert (w.team1_id, w.team2_id, w.winner_team_id) == (ground.teams[1].id, ground.teams[0].id, ground.teams[1].id)
    U.again(ground.db, ground.tour, w.id)
    assert (w.team1_id, w.home_team_id) == (ground.teams[0].id, ground.teams[0].id)


def test_only_the_two_owners_and_not_one_of_them_alone(ground):
    db, w = ground.db, ground.w
    for who, data, words in ((5, f"wu:ask:{w.id}", "Only the owners"), (ground.owner, f"wu:go:{w.id}:{ground.owner}", "other team's owner"), (5, f"wu:go:{w.id}:{ground.owner}", "Only the other team's"),
                             (ground.owner, "wu:ask:999", "has been played")):
        asyncio.run(H.warmup_callback(ground.press(who, data), ground.ctx))
        assert words in ground.said(), data
    assert not ground.ctx.bot_data and w.status == "scheduled"
    ground.teams[0].co_owner_ids_json = json.dumps([ground.rival])         # runs both: still needs somebody else
    db.commit()
    asyncio.run(H.warmup_callback(ground.press(ground.rival, f"wu:go:{w.id}:{ground.rival}"), ground.ctx))
    assert not ground.ctx.bot_data


def test_a_match_that_ends_without_a_result_can_be_played_again(ground):
    state = asyncio.run(begin(ground))
    assert not U.heal(ground.db)
    asyncio.run(H.warmup_callback(ground.press(ground.owner, f"wu:ask:{ground.w.id}"), ground.ctx))
    assert "is on now" in ground.said()
    match = ground.db.get(Match, state["match_id"])
    match.status = "paused"
    assert not U.heal(ground.db)                        # it is only waiting
    match.status = "abandoned"
    assert U.heal(ground.db) == 1 and ground.w.status == "scheduled" and ground.w.match_id is None
    with pytest.raises(U.Refused):
        U.bind(ground.db, {"id": 999}, match)


def test_an_idle_owner_pays_no_fine(ground, monkeypatch):
    from services import saved_match_service as saved
    monkeypatch.setattr(saved, "idle_turn_matches", lambda *a: True)
    for person in ground.db.query(User):
        person.total_coins, person.total_gems = 90000, 90

    async def leave():
        state = await begin(ground)
        await cipl_play._forfeit_live_match(ground.ctx, state["match_id"], state, "x")
    ground.db.commit()
    asyncio.run(leave())
    ground.db.expire_all()
    assert {(p.total_coins, p.total_gems) for p in ground.db.query(User)} == {(90000, 90)}
    assert "no fine" in str(ground.ctx.bot.send_message.await_args_list) and U.heal(ground.db) == 1


# ── Admin, posts and Stats HQ ────────────────────────────────────────

def test_drawn_again_until_one_is_played(ground):
    U.draw(ground.db, ground.tour, random.Random(1))
    assert len(U.rows(ground.db, ground.tour.id)) == 2
    U.rows(ground.db, ground.tour.id)[0].status = "completed"
    with pytest.raises(U.Refused, match="Remove"):
        U.draw(ground.db, ground.tour)
    assert U.clear(ground.db, ground.tour) == 2 and U.draw(ground.db, ground.tour)


def test_the_group_and_every_owner_are_told_once(ground):
    from services import tournament_watch as watch
    assert not U.posts(ground.db, ground.tour)
    U.ask_to_post(ground.db, ground.tour)
    ground.tour.status = "active"
    ground.db.commit()
    post, = [p for p in watch.tick(ground.db, ground.tour) if p.kind == "warmups"]
    assert post.chat_id == GROUP and "reply to the other owner" in post.text and dict(post.dms).keys() == {ground.owner, ground.rival}
    assert "at home 🏠" in dict(post.dms)[ground.owner] and "away ✈️" in dict(post.dms)[ground.rival]
    assert not U.posts(ground.db, ground.tour)


def test_the_picture_has_every_match(ground):
    ground.tour.special_graphics_enabled, ground.tour.special_graphics_type = True, "cmu_season_7"
    ground.db.commit()
    from services.s7 import link
    drawn = U.picture(ground.db, ground.tour)
    assert drawn[:2] == b"\xff\xd8" if link.enabled(ground.tour) else drawn is None


def test_stats_hq_shows_them_until_the_tournament_begins(ground):
    shown, = U.listing(ground.db, ground.tour)
    assert (shown["stage"], shown["team1"]["name"], shown["home_team_id"], shown["status"]) == ("warmup", "Alpha", ground.teams[0].id, "scheduled")
    assert "Alpha 🏠 vs Bravo ✈️" in U.words(ground.db, ground.tour)
    ground.db.query(TournamentMatch).first().status = "live"
    assert U.listing(ground.db, ground.tour) == []


# ── The tournament's command with the word warmup ────────────────────

@pytest.fixture
def typed(ground, monkeypatch):
    """Send a command in the group as a reply to somebody, through the handler that takes every league command."""
    from models import ChallengeLeague
    ground.db.get(ChallengeLeague, ground.tour.league_id).tournament_command = "s7play"
    ground.db.commit()
    monkeypatch.setattr(cipl_play, "get_session", database.get_session)
    person = lambda tg: tg and N(id=tg, first_name="Someone", username=None, last_name=None, is_bot=False)

    def send(who, text, to=None, chat="supergroup", handler=None):
        message = N(text=text, chat_id=GROUP, message_id=5, entities=[], reply_to_message=to and N(from_user=person(to)), reply_text=AsyncMock())
        update = N(message=message, effective_message=message, effective_user=person(who), effective_chat=N(id=GROUP if chat != "private" else who, type=chat), callback_query=None)
        ground.ctx.args = None if handler is None else text.split()[1:]
        ground.ctx.application = None
        asyncio.run((handler or challenge.challenge_league_handler)(update, ground.ctx))
        ground.db.expire_all()
        ground.answer = message.reply_text
        return next((v for v in ground.ctx.bot_data.values() if isinstance(v, dict) and v.get("warmup")), None)
    ground.send = send
    return ground


@pytest.mark.parametrize("words", ["warmup", "WARM-UP", "warmups"])
def test_the_tournament_command_with_the_word_starts_it(typed, words):
    draft = typed.send(typed.rival, f"/s7play {words}", typed.owner)
    assert draft and draft["host_tg_id"] == typed.owner and draft["target_tg_id"] == typed.rival        # the home team is the host, whoever sent it
    assert draft["warmup"]["no"] == 1 and draft["host_team"] == "Alpha" and "cl_denymatch_" in str(typed.ctx.bot.mock_calls)


def test_warmup_as_a_reply_starts_it_too(typed):
    assert typed.send(typed.owner, "/warmup", typed.rival, handler=H.warmup_handler)["warmup"]["no"] == 1


def test_why_the_command_did_not_start_it(typed):
    third = typed.case.owners["Charlie"].telegram_id
    for who, to, words in ((typed.owner, None, "Reply to the other team's owner with /s7play warmup"), (typed.owner, typed.owner, "yourself"), (typed.owner, 99999, "/debut")):
        assert typed.send(who, "/s7play warmup", to) is None and words in typed.answer.await_args.args[0], words
    typed.db.query(TournamentTeam).filter_by(tournament_id=typed.tour.id, name="Charlie").one().owner_tg_id = third
    typed.tour.enforce_team_owner = True
    typed.db.commit()
    assert typed.send(typed.owner, "/s7play warmup", third) is None
    said = typed.answer.await_args.args[0]
    assert "no warm-up match left" in said and "Alpha 🏠 vs Bravo" in said
    U.clear(typed.db, typed.tour)
    typed.db.commit()
    assert typed.send(typed.owner, "/s7play warmup", typed.rival) is None and "No warm-up matches yet" in typed.answer.await_args.args[0]


def test_two_matches_for_the_same_two_people(typed):
    """One of them co-owns another team. The sender chooses."""
    charlie = typed.db.query(TournamentTeam).filter_by(tournament_id=typed.tour.id, name="Charlie").one()
    charlie.owner_tg_id = typed.rival
    typed.db.add(W(tournament_id=typed.tour.id, no=2, team1_id=charlie.id, team2_id=typed.teams[0].id, home_team_id=charlie.id, status="scheduled"))
    typed.db.commit()
    assert typed.send(typed.owner, "/s7play warmup", typed.rival) is None
    one, two = (row[0].callback_data for row in typed.answer.await_args.kwargs["reply_markup"].inline_keyboard)
    asyncio.run(H.warmup_callback(typed.press(typed.rival, two), typed.ctx))
    assert "chooses" in typed.said() and not typed.ctx.bot_data
    asyncio.run(H.warmup_callback(typed.press(typed.owner, two), typed.ctx))
    draft = next(v for v in typed.ctx.bot_data.values() if isinstance(v, dict) and v.get("warmup"))
    assert draft["host_team"] == "Charlie" and draft["host_tg_id"] == typed.rival


def test_two_owners_are_not_offered_the_matches_of_others(typed):
    """Their own is played, and the tournament has no owner lock: another match is still not theirs to play."""
    charlie = typed.db.query(TournamentTeam).filter_by(tournament_id=typed.tour.id, name="Charlie").one()
    charlie.owner_tg_id, typed.tour.enforce_team_owner = typed.case.owners["Charlie"].telegram_id, False
    typed.db.query(W).filter_by(tournament_id=typed.tour.id).update({W.status: "completed"})
    typed.db.add(W(tournament_id=typed.tour.id, no=2, team1_id=charlie.id, team2_id=typed.teams[0].id, home_team_id=charlie.id, status="scheduled"))
    typed.db.commit()
    assert typed.send(typed.owner, "/s7play warmup", typed.rival) is None
    assert "no warm-up match left" in typed.answer.await_args.args[0]


def test_the_other_owner_may_press_the_buttons(ground):
    """The guard that keeps people off each other's buttons lets these through: both owners press them."""
    from services import button_access as access
    from telegram.ext import ApplicationHandlerStop
    for data in ("wu:ask:1", "wu:go:1:5", "wu:pick:1:5:6"):
        access.register_button_owner(GROUP, 1, ground.owner)
        update = ground.press(ground.rival, data)
        update.callback_query.message.chat = N(id=GROUP)
        try:
            asyncio.run(access.button_access_guard(update, ground.ctx))
        except ApplicationHandlerStop:
            pytest.fail(f"{data} is blocked")


def test_the_command(ground):
    def send(kind="supergroup"):
        message = N(reply_text=AsyncMock())
        asyncio.run(H.warmup_handler(N(effective_message=message, effective_chat=N(type=kind, id=GROUP)), ground.ctx))
        return message.reply_text.await_args
    assert send().kwargs["reply_markup"].inline_keyboard[0][0].callback_data == f"wu:ask:{ground.w.id}"
    assert send("private").kwargs["reply_markup"] is None
    U.clear(ground.db, ground.tour)
    ground.db.commit()
    assert "No warm-up matches yet" in send().args[0]
