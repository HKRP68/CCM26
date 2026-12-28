"""The coach draft and the pitch draft in the Draft-auction bot: who sees what, who may do what, the clock."""
import asyncio
from datetime import datetime, timedelta
import re
from types import SimpleNamespace as N
from unittest.mock import AsyncMock, patch

import pytest

from test_club_coaches import clubs  # noqa: F401  (fixtures)
from test_pitch_draft import grounds  # noqa: F401
from test_team_sheet import empty, world  # noqa: F401
from handlers import franchise_club_drafts as H, stats_coaches
from models import Tournament, TournamentChannelPost as Post, TournamentCoachDraft as Draft, TournamentPitchDraft
from services import button_access, club_coaches as C, draft_bot, pitch_draft as P
from services.stats_hub import coach_desk as D, owner_news, pitch_desk, shared_commands

ADMIN, GROUP = 777001, -1005


@pytest.fixture
def cup(grounds):  # noqa: F811
    grounds.tour.announce_chat_id = str(GROUP)
    grounds.db.commit()
    with patch("services.franchise_draft.is_draft_admin", side_effect=lambda _session, who: int(who) == ADMIN):
        yield grounds


def send(run, person, chat=None, *words):
    reply = AsyncMock()
    asyncio.run(run(N(effective_message=N(reply_text=reply), effective_user=N(id=person), effective_chat=N(id=chat or person)), N(args=list(words), chat_data={})))
    return reply.await_args.args[0], _keys(reply.await_args.kwargs.get("reply_markup"))


def tap(cup, person, data, chat=None):
    """``(what the tap says, the new words or None, the new buttons)``."""
    assert re.fullmatch(H.PRESS, data) and len(data.encode()) <= 64
    query = N(data=data, from_user=N(id=person), answer=AsyncMock(), edit_message_text=AsyncMock(), message=N(chat=N(id=chat or person)))
    asyncio.run(H.pressed(N(callback_query=query), N()))
    cup.db.expire_all()
    new = query.edit_message_text.await_args
    return query.answer.await_args.args[0], new and new.args[0], _keys(new.kwargs["reply_markup"]) if new else {}


def _keys(markup):
    return {b.text: b.callback_data or b.url for row in markup.inline_keyboard for b in row} if markup else {}


def test_an_admin_runs_the_coach_draft_from_the_private_chat(cup):
    words, keys = send(H.coachdraft, ADMIN)
    assert "hasn't started yet" in words and "Time for a pick: <b>" in words
    said, words, choice = tap(cup, ADMIN, keys["⏱ Time for a pick"])
    assert said is None and "How long for each pick?" in words and "2 hours" in choice
    said, words, keys = tap(cup, ADMIN, choice["2 hours"])
    assert said == "Time for a pick: 2 hours." and "<b>2 hours</b>" in words and cup.now().draft.seconds == 7200
    _, _, choice = tap(cup, ADMIN, keys["⏱ Time to counter"])
    said, words, keys = tap(cup, ADMIN, choice["30 minutes"])
    assert said == "Time to counter: 30 minutes." and cup.now().draft.counter_seconds == 1800
    _, words, sure = tap(cup, ADMIN, keys["▶️ Start the coach draft"])
    assert "if everyone uses all their time" in words and cup.now().draft.status == "setup"
    said, words, keys = tap(cup, ADMIN, sure["✅ Start now"])
    assert "has started" in said and "it's your turn" in words and cup.now().draft.status == "live"
    assert re.search(r"1 hour 59 minutes|1 hour 60 minutes|2 hours", words) and "IST" in words
    said, words, keys = tap(cup, ADMIN, keys["⏸ Pause"])
    assert "paused" in words and "pick next" in words and cup.now().draft.status == "paused"
    _, _, keys = tap(cup, ADMIN, keys["▶️ Go on"])
    tap(cup, ADMIN, f"cd:c:{cup.tour.id}:offer-0")
    up = C.on_turn(cup.now())
    C.pick(cup.tour, up, cup.coach("Tom Moody").id)
    _, _, sure = tap(cup, ADMIN, keys["↩️ Take back last pick"])
    assert cup.now().clubs[up].staff
    said, _, _ = tap(cup, ADMIN, sure["✅ Take back the last pick"])
    assert "taken back" in said and not cup.now().clubs[up].staff
    _, _, sure = tap(cup, ADMIN, keys["🏁 End the draft"])
    said, words, keys = tap(cup, ADMIN, sure["✅ End the draft now"])
    assert "It is over" in words and cup.now().draft.status == "done" and not [k for k in keys if "Pause" in k or "Start" in k]


def test_the_page_says_who_can_still_counter(cup):
    C.times(cup.tour, counter=3600)
    cup.start()
    C.pick(cup.tour, C.on_turn(cup.now()), C.options(cup.now(), C.on_turn(cup.now()))[0].id)
    words, keys = send(H.coachdraft, ADMIN)
    assert "when these clubs say <b>Not for us</b>: " in words and "Alpha" in words.split("Not for us")[1] and "🔨 Sold now (admin)" in keys
    C.decline(cup.tour, cup.team.id)
    assert "Alpha" not in send(H.coachdraft, ADMIN)[0].split("Not for us")[1]


def test_sold(cup):
    C.times(cup.tour, counter=3600)
    assert "No coach is on the table" in send(H.sold, ADMIN)[0]
    cup.start()
    assert "No coach is on the table" in send(H.sold, ADMIN, GROUP)[0]              # still being picked
    for chat in (GROUP, None):
        up = C.on_turn(cup.now())
        coach = C.options(cup.now(), up)[0]
        C.pick(cup.tour, up, coach.id)
        assert "Only Draft Admins" in send(H.sold, cup.owner, GROUP)[0] and "No coach is on the table" in send(H.sold, ADMIN, -999)[0] and cup.now().bid
        words = send(H.sold, ADMIN, chat)[0]
        assert words == f"🔨 {coach.name} is sold to {cup.now().clubs[up].team.name} for {C.money(coach.price)}."
        cup.db.expire_all()
        assert cup.now().hired[coach.id] == up and cup.now().bid is None and C.on_turn(cup.now()) != up
    up = C.on_turn(cup.now())
    C.pick(cup.tour, up, C.options(cup.now(), up)[0].id)
    with patch.object(H, "_choices", return_value=[cup.tour, cup.tour]):
        assert "More than one coach" in send(H.sold, ADMIN)[0]
    with patch.object(C, "sell", side_effect=C.Refused("Too late.")):
        assert send(H.sold, ADMIN)[0] == "Too late."
    with patch.object(C, "sell", side_effect=RuntimeError):
        assert send(H.sold, ADMIN)[0] == H.SORRY


def test_an_admin_runs_the_pitch_draft(cup):
    words, keys = send(H.pitchdraft, ADMIN)
    assert list(keys) == ["▶️ Start the pitch draft", "🔄 Refresh"]
    _, _, choice = tap(cup, ADMIN, keys["▶️ Start the pitch draft"])
    said, words, keys = tap(cup, ADMIN, choice["1 hour"])
    assert "has started" in said and "pick a pitch" in words and cup.pitch().draft.seconds == 3600
    _, _, choice = tap(cup, ADMIN, keys["⏱ Time for a pick"])
    tap(cup, ADMIN, choice["15 minutes"])
    assert cup.pitch().draft.seconds == 900 and "⏱ Time to counter" not in keys
    _, _, sure = tap(cup, ADMIN, keys["🏁 End the draft"])
    tap(cup, ADMIN, sure["✅ End the draft now"])
    assert cup.pitch().draft.status == "done" and len(cup.three()) == 3


def test_owners_pick_and_do_nothing_else(cup):
    cup.start()
    w = cup.now()
    while C.on_turn(cup.now()) != cup.team.id:
        words, keys = send(H.coachdraft, cup.owner)
        assert not [d for d in keys.values() if d.startswith("co:")]            # not their turn
        C.skip(cup.tour, C.on_turn(cup.now()))
    words, keys = send(H.coachdraft, cup.owner)
    assert "👤 <b>Alpha</b>" in words and [d for d in keys.values() if d.startswith("co:")]
    assert set(k for k, d in keys.items() if d.startswith("cd:")) == {"🔄 Refresh"}
    for act in ("pause", "go", "start", "time-3600", "offer-0", "undook", "endok"):
        said, words, _ = tap(cup, cup.owner, f"cd:c:{cup.tour.id}:{act}")
        assert said == "Only Draft Admins can do that." and words is None
    assert cup.now().draft.status == "live" and cup.now().draft.seconds == w.draft.seconds
    assert "No coach draft here" in send(H.coachdraft, 987654321)[0]
    words, keys = send(H.coachdraft, 987654321, GROUP)                          # in the group everyone sees it, with the buttons to pick
    assert "it's your turn" in words and [d for d in keys.values() if d.startswith("co:")]
    words, keys = send(H.coachdraft, ADMIN, GROUP)
    assert "⏸ Pause" not in keys                                                 # never for a whole group


def test_what_is_refused_is_said(cup):
    cup.start()
    said, words, _ = tap(cup, ADMIN, f"cd:p:{cup.tour.id}:go-3600")
    assert "coach draft first" in said and words is None
    assert "started" in tap(cup, ADMIN, f"cd:c:{cup.tour.id}:go")[0]
    assert tap(cup, ADMIN, f"cd:c:{cup.tour.id}:time-5")[1] is None and tap(cup, ADMIN, f"cd:c:{cup.tour.id}:time-99999")[1] is None
    assert "too old" in tap(cup, ADMIN, f"cd:p:{cup.tour.id}:offer-60")[0] and "too old" in tap(cup, ADMIN, f"cd:c:{cup.tour.id}:nothing")[0]
    assert "isn't available" in tap(cup, ADMIN, "cd:c:99999999:show")[0]
    with patch.object(H, "page", side_effect=RuntimeError):
        assert tap(cup, ADMIN, f"cd:c:{cup.tour.id}:show")[0] == H.SORRY


def test_nothing_starts_before_the_tournament_does(cup):
    cup.tour.status = "draft"
    cup.db.commit()
    with pytest.raises(C.Refused, match="Activate the tournament first"):
        C.start(cup.tour)
    with pytest.raises(C.Refused, match="Activate the tournament first"):
        P.start(cup.tour)


def test_more_than_one_tournament(cup):
    other = Tournament(name="Other Cup", status="active", kind="challenge", pitch_mode="ground")
    cup.db.add(other)
    cup.db.flush()
    C.open_for(cup.db, other)
    cup.db.commit()
    words, keys = send(H.coachdraft, ADMIN)
    assert "which tournament?" in words and keys["Other Cup"] == f"cd:c:{other.id}:show"
    assert "Other Cup" in tap(cup, ADMIN, keys["Other Cup"])[1]
    assert "which tournament?" in tap(cup, ADMIN, H.home_rows()[0][0].callback_data)[1]
    assert cup.tour.name in send(H.coachdraft, ADMIN, GROUP)[0]                 # the group's own one
    cup.start()
    assert cup.tour.name in send(H.coachdraft, ADMIN)[0]                        # the one that is on


def test_sign_and_counter_are_about_the_group_they_are_sent_in(cup):
    seen = []

    async def run(_update, context):
        seen.append((context.chat_data["tournament"], context.args))
    where = lambda chat: N(effective_message=N(), effective_user=N(id=1), effective_chat=N(id=chat))
    for chat in (GROUP, -999, 1):
        asyncio.run(H._in_this_group(run)(where(chat), N(args=["5"], chat_data={})))
    assert seen == [(cup.tour.id, ["5"]), (None, ["5"]), (None, ["5"])]


def test_everyone_may_press_a_draft_button_in_the_group():
    assert {"co:", "pd:", "cd:"} <= set(button_access.SHARED_CALLBACK_PREFIXES)


def test_where_a_draft_is_told(cup):
    from models import AuctionSeason
    assert draft_bot.group_of(cup.db, cup.tour) == str(GROUP)
    cup.tour.announce_chat_id = None
    cup.db.commit()
    assert draft_bot.group_of(cup.db, cup.tour) is None
    season = AuctionSeason(chat_id=-1009, name="S")
    cup.db.add(season)
    cup.db.flush()
    with patch.object(C, "auction_of", return_value=season.id):
        assert draft_bot.group_of(cup.db, cup.tour) == "-1009"


def test_the_bot_says_that_it_is_there(cup, monkeypatch):
    from models import StatsHubNote
    cup.db.query(StatsHubNote).filter_by(key=draft_bot.KEY).delete()
    cup.db.commit()
    monkeypatch.setenv("FRANCHISE_AUCTION_BOT_USERNAME", "@FromSettings")
    assert not draft_bot.running() and draft_bot.link("coachdraft") == "https://t.me/FromSettings?start=coachdraft"
    asyncio.run(H._beat(N(bot=N(username="DraftBot"))))
    assert draft_bot.running() and draft_bot.link("pitchdraft") == "https://t.me/DraftBot?start=pitchdraft"
    cup.db.query(StatsHubNote).filter_by(key=draft_bot.KEY).update(dict(at=datetime.utcnow() - timedelta(minutes=9)))
    cup.db.commit()
    assert not draft_bot.running() and draft_bot.name() == "DraftBot"
    assert draft_bot.website(cup.db, cup.tour)["group"] == str(GROUP)


def test_stats_hq_sends_people_there(cup):
    cup.start()
    draft_bot.beat("DraftBot")
    (button,), = stats_coaches._to_the_draft(cup.now())
    assert button.url == "https://t.me/DraftBot?start=coachdraft"
    for text, page in (("/sign Moody 5", "coachdraft"), ("/pitchdraft", "pitchdraft")):
        reply = AsyncMock()
        asyncio.run(stats_coaches.moved(N(effective_message=N(text=text, reply_text=reply)), N()))
        assert f"/{page}" in reply.await_args.args[0] and _keys(reply.await_args.kwargs["reply_markup"]) == {"Open the draft": f"https://t.me/DraftBot?start={page}"}
    with patch.object(draft_bot, "link", return_value=None):
        assert stats_coaches._to_the_draft(cup.now()) == stats_coaches.turn_rows(cup.now())
    C.finish(cup.tour)
    assert stats_coaches._to_the_draft(cup.now()) == []


# ── The clock ────────────────────────────────────────────────────────

@pytest.fixture
def desk(cup):
    sent = []

    async def message(chat, text, **more):
        sent.append((chat, text, more.get("reply_markup")))

    async def photo(chat, _picture, caption=None, **more):
        sent.append((chat, caption, more.get("reply_markup")))
    context = N(bot=N(username="DraftBot", send_message=message, send_photo=photo), application=N(bot_data={}))

    def look(one):
        sent.clear()
        asyncio.run(one.look(context))
        cup.db.expire_all()
        return list(sent)
    owner_news.switch_tournament(cup.tour.id, True)
    return look


@pytest.mark.parametrize("what", ["coach", "pitch"])
def test_a_long_pick_and_the_word_before_it_ends(cup, desk, what):
    shared_commands.beat("r", 1, "HQBot", False)
    if what == "coach":
        C.times(cup.tour, seconds=3600)
        cup.start()
        one, table, rules, look = D.CoachDesk(("group",)), Draft, C, cup.now
    else:
        cup.begin(seconds=3600)
        one, table, rules, look = pitch_desk.PitchDesk(("group",)), TournamentPitchDraft, P, cup.pitch
    owners = lambda: [s for s in desk(one) if s[0] != GROUP]
    while rules.on_turn(look()) != cup.team.id:
        (C.skip if what == "coach" else lambda t, up: P.pick(t, up, P.options(look(), up)[0]))(cup.tour, rules.on_turn(look()))
    told = desk(one)
    group = next(s for s in told if s[0] == GROUP)
    assert "IST" in group[1] and f"https://t.me/HQBot?start=t{cup.tour.id}-" in str(group[2])
    assert cup.owner in {s[0] for s in told} and owners() == []
    cup.db.query(table).update(dict(ends_at=datetime.utcnow() + timedelta(minutes=9, seconds=30)))
    cup.db.commit()
    one.hurried.clear()
    said = owners()
    assert [s[0] for s in said] == [cup.owner] and "left</b>" in said[0][1] and owners() == []
    key = cup.db.query(Post.event_key).filter(Post.event_key.like(f"hq:{what}last:%")).first()[0]
    assert len(key) <= 80
    cup.db.query(table).update(dict(ends_at=datetime.utcnow() - timedelta(seconds=1)))
    cup.db.commit()
    turn = look().draft.turn
    desk(one)
    assert look().draft.turn == turn + 1                                  # and then the time is up


def test_a_short_pick_has_no_second_word(cup, desk):
    C.times(cup.tour, seconds=90)
    cup.start()
    one = D.CoachDesk(("group",))
    desk(one)
    with patch.object(one, "_hurry", AsyncMock()) as hurry:
        desk(one)
    hurry.assert_not_awaited()


def test_times_in_words_and_from_the_website():
    assert [C.span(s) for s in (45, 60, 90, 3600, 5400, 7200)] == ["45 seconds", "60 seconds", "90 seconds", "1 hour", "1 hour 30 min", "2 hours"]
    assert [C.in_units(s) for s in (90, 120, 7200)] == [(90, 1), (2, 60), (2, 3600)]
    assert C.read_time({"seconds": "1.5", "seconds_unit": "3600"}, "seconds") == 5400 and C.read_time({"seconds": "90"}, "seconds") == 90
    for bad in ("x", "nan", "-1", "inf"):
        assert C.read_time({"seconds": bad, "seconds_unit": "60"}, "seconds") is None
    assert C.last_call(90) == 0 and C.last_call(3600) == 600 and C.last_call(86400) == 1800
