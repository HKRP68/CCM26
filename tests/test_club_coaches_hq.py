"""The coach draft outside the rules: Stats HQ's address, /coaches and its buttons, the posts, the owner's messages, the pictures."""
import asyncio
from datetime import datetime, timedelta
import json
import re
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace, SimpleNamespace as N
from unittest.mock import AsyncMock, patch

import pytest

from test_club_coaches import clubs, fight, next_season  # noqa: F401  (fixtures)
from test_team_sheet import empty, world  # noqa: F401
from test_team_sheet_hq import Asked
from handlers import stats_bot as S, stats_coaches as H
from models import Tournament, TournamentClubDeal as Deal, TournamentCoachDraft as Draft, TournamentTeam
from services import club_coaches as C
from services.stats_hub import club, coach_desk as D, owner_news
from test_stats_hub import TOKEN, signed


@pytest.fixture
def web(clubs):  # noqa: F811
    from services.stats_hub.web import create_app
    client, where = create_app(TOKEN).test_client(), f"/api/me/coaches/{clubs.tour.id}/{clubs.team.id}"

    def ask(user, body=None):
        head = {"Authorization": "tma " + signed(user, TOKEN)}
        reply = client.get(where, headers=head) if body is None else client.post(where, headers=head, json=body)
        clubs.db.expire_all()
        return reply
    ask.client, ask.where = client, where
    return ask


def until_mine(clubs):  # noqa: F811
    """Everyone before Alpha passes."""
    while C.on_turn(w := clubs.now()) != clubs.team.id:
        C.skip(clubs.tour, C.on_turn(w))


def test_an_owner_in_the_app(clubs, web):  # noqa: F811
    first = web(clubs.owner)
    assert first.status_code == 200 and first.headers["Cache-Control"] == "private, no-store"
    assert first.json["status"] == "setup" and first.json["mine"]["purse"] == 14 * C.CRORE and len(first.json["coaches"]) == 110
    fleming, hussey = (clubs.coach(n).id for n in ("Stephen Fleming", "Michael Hussey"))
    assert web(clubs.owner, dict(do="list", coaches=[hussey, fleming])).json["mine"]["wishes"] == [hussey, fleming]
    clubs.start()
    until_mine(clubs)
    turn = web(clubs.owner).json["turn"]
    assert turn["team"] == clubs.team.id and 0 < web(clubs.owner).json["left"] <= C.SECONDS
    assert web(clubs.owner, dict(do="sign", coach=fleming, turn=turn["n"] - 1)).status_code == 400     # an old screen
    done = web(clubs.owner, dict(do="sign", coach=fleming, turn=turn["n"]))
    assert done.status_code == 200 and [s["name"] for s in done.json["mine"]["staff"]] == ["Stephen Fleming"]
    C.finish(clubs.tour)
    assert web(clubs.owner, dict(do="ticket", price=150)).json["mine"]["ticket"] == 150
    assert web(clubs.owner, dict(do="sign", coach=hussey)).status_code == 200
    assert web(clubs.owner, dict(do="release", coach=hussey)).json["mine"]["book"][0]["what"] == "go"
    def state():
        me = web.client.get("/api/me", headers={"Authorization": "tma " + signed(clubs.owner)}).json
        return [t["coaches"]["state"] for t in me["teams"] if t["id"] == clubs.team.id]
    assert state() == ["sponsor"]
    offers = web(clubs.owner).json["mine"]["offers"]
    assert [o["key"] for o in offers] == ["safe", "win", "stage"]
    for wrong in (dict(do="sponsor"), dict(do="sponsor", sponsor="x"), dict(do="sponsor", sponsor=[1])):
        assert web(clubs.owner, wrong).status_code == 400
    mine = web(clubs.owner, dict(do="sponsor", sponsor="win")).json["mine"]
    assert mine["sponsor"]["name"] == offers[1]["name"] and mine["offers"] == [] and state() == ["ok"]
    assert web(clubs.owner, dict(do="sponsor", sponsor="safe")).status_code == 400        # one for the season
    assert web(clubs.rival, dict(do="sponsor", sponsor="safe")).status_code == 403


def test_strangers_and_nonsense(clubs, web):  # noqa: F811
    clubs.start()
    for reply in (web(clubs.rival), web(clubs.rival, dict(do="pass")), web.client.get(web.where), web.client.post(web.where, json=dict(do="pass"))):
        assert reply.status_code == 403 and "mine" not in reply.json
    for body in ({}, dict(do="x"), dict(do="sign"), dict(do="sign", coach="x"), dict(do="sign", coach=[1]), dict(do="sign", coach=10 ** 9), dict(do="list"), dict(do="list", coaches=["a"]), dict(do="list", coaches=[10 ** 9]),
                 dict(do="pass", turn="x"), dict(do="pay", coach=None), dict(do="release", coach=1), dict(do="ticket", price=[1]), dict(do="ticket", price=7), [1]):
        reply = web(clubs.owner, body)
        assert reply.status_code == 400 and reply.json["message"], (body, reply.status_code)


def test_everyone_sees_the_draft_but_no_secret_list(clubs, web):  # noqa: F811
    C.wish(clubs.tour, clubs.team.id, [clubs.coach("Tom Moody").id])
    clubs.start()
    shown = web.client.get(f"/api/t/{clubs.tour.id}/coaches")
    assert shown.status_code == 200 and "wish" not in shown.text and shown.json["turn"]["team"] == clubs.everyone[-1].id
    before = shown.json["left"]
    clubs.db.query(Draft).update(dict(ends_at=datetime.utcnow() + timedelta(seconds=9)))
    clubs.db.commit()
    assert web.client.get(f"/api/t/{clubs.tour.id}/coaches").json["left"] <= 9 < before         # never an answer from before
    assert web.client.get("/api/t/99999/coaches").status_code == 404
    team = web.client.get(f"/api/t/{clubs.tour.id}/team/{clubs.team.id}").json
    assert team["staff"] == []


# ── In the chat ──────────────────────────────────────────────────────

def press(clubs, rows, words, by=None):  # noqa: F811
    data = next(b.callback_data for row in rows for b in row if b.callback_data and words in b.text)
    asked = Asked(by or clubs.owner, data=data)
    asked.query.message.reply_markup = SimpleNamespace(inline_keyboard=[])
    asked.query.edit_message_reply_markup = AsyncMock()
    asyncio.run(H.pressed(asked.update, asked.context))
    clubs.db.expire_all()
    drawn = asked.query.edit_message_reply_markup.await_args
    return asked.query.answer.await_args.args[0], drawn and drawn.args[0].inline_keyboard


def test_picking_with_the_buttons(clubs):  # noqa: F811
    clubs.start()
    until_mine(clubs)
    rows = H.turn_rows(clubs.now())
    assert all(re.match(H.PRESS, b.callback_data) and len(b.callback_data) <= 64 for row in rows for b in row)
    said, drawn = press(clubs, rows, "Fleming", by=clubs.rival)
    assert "Alpha's turn" in said and drawn is None
    said, sure = press(clubs, rows, "Fleming")
    assert "lift for the whole team" in said and not clubs.club().staff                 # one tap spends nothing
    _, again = press(clubs, sure, "Back")
    assert "Fleming" in str(again)
    said, drawn = press(clubs, sure, "Sign Stephen Fleming")
    assert "signed" in said and not drawn and clubs.club().staff[0].name == "Stephen Fleming"
    assert "over" in press(clubs, sure, "Sign Stephen Fleming")[0]                       # the second owner's tap
    until_mine(clubs)
    rows = H.turn_rows(clubs.now())
    assert [b.text for row in rows for b in row][:2] == ["Batting Coach (18)", "Pace Coach (18)"]
    _, batting = press(clubs, rows, "Batting Coach")
    assert "Hussey" in str(batting) and "Steyn" not in str(batting)
    _, sure = press(clubs, rows, "Pass")
    turn = clubs.now().draft.turn
    assert "passed" in press(clubs, sure, "sure?")[0] and clubs.now().draft.turn == turn + 1


def test_the_command(clubs):  # noqa: F811
    html, _ = Asked(clubs.owner, text="/coaches").run(H.coaches)
    assert "Alpha" in html and "14 Cr" in html and "coach draft is coming" in html
    clubs.draft("Stephen Fleming")
    html, _ = Asked(clubs.owner, text="/coaches").run(H.coaches)
    assert "Stephen Fleming" in html and "21 lakh" in html
    html, _ = Asked(clubs.owner, chat="supergroup", text="/coaches").run(H.coaches)
    assert "Bravo" in html
    html, _ = Asked(clubs.owner, text="/start coaches").run(S.start)
    assert "Stephen Fleming" in html
    clubs.db.query(Deal).update(dict(fee=C.CRORE, price=1331 * C.LAKH))
    clubs.db.commit()
    clubs.play()                # 97 lakh is not enough
    clubs.play(home=False)      # with this TV money it is
    html, keys = Asked(clubs.owner, text="/coaches").run(H.coaches)
    assert "😡" in html and "Pay Stephen Fleming" in str(keys)
    assert "Paid" in press(clubs, keys.inline_keyboard, "Pay Stephen Fleming")[0] and not clubs.club().staff[0].owed


# ── What is posted ───────────────────────────────────────────────────

class Bot:
    def __init__(self):
        self.sent, self.username = [], "HQBot"

    async def send_message(self, chat, words, **more):
        self.sent.append((chat, words, None, more.get("reply_markup")))

    async def send_photo(self, chat, photo, caption="", **more):
        self.sent.append((chat, caption, photo.read(), more.get("reply_markup")))


@pytest.fixture
def desk(clubs):  # noqa: F811
    clubs.tour.announce_chat_id = "-1005"
    clubs.db.commit()
    bot, desk = Bot(), D.CoachDesk(("group",))
    context = SimpleNamespace(bot=bot, application=SimpleNamespace(bot_data=dict(stats_site="https://hq.example")))

    def look():
        bot.sent.clear()
        asyncio.run(desk.look(context))
        clubs.db.expire_all()
        return [s for s in bot.sent if s[0] == -1005], [s for s in bot.sent if s[0] != -1005]
    def stats():
        """Stats HQ's part, looked at in the same way."""
        after = D.ClubDesk(("group",))

        def seen():
            bot.sent.clear()
            asyncio.run(after.look(context))
            clubs.db.expire_all()
            return [s for s in bot.sent if s[0] == -1005], [s for s in bot.sent if s[0] != -1005]
        seen.desk = after
        return seen
    desk.now, desk.bot, desk.context, desk.stats = look, bot, context, stats
    return desk


def test_the_draft_is_told_step_by_step(clubs, desk):  # noqa: F811
    assert desk.now() == ([], [])
    clubs.start()
    first = clubs.now().order[0]
    (post,), _ = desk.now()
    assert "The coach draft is on" in post[1] and "Delta</b>, it's your turn" in post[1] and post[2][:3] == b"\xff\xd8\xff" and "Fleming" in str(post[3])
    assert desk.now() == ([], [])                                                      # nothing new, nothing said
    C.pick(clubs.tour, first, clubs.coach("Stephen Fleming").id)
    (post,), _ = desk.now()
    assert "<b>Delta</b> sign <b>Stephen Fleming</b> ⭐⭐⭐, Head Coach, for 4 Cr" in post[1] and "Charlie</b>, it's your turn" in post[1] and post[2]
    told = len(desk.bot.sent)
    asyncio.run(D.CoachDesk(("group",)).look(desk.context))                            # a second copy, or a restart
    assert len(desk.bot.sent) == told
    C.skip(clubs.tour, C.on_turn(clubs.now()))
    C.pause(clubs.tour)
    (post,), _ = desk.now()
    assert "Charlie pass." in post[1] and "paused" in post[1] and "your turn" not in post[1] and post[2] is None
    C.resume(clubs.tour)
    assert "goes on" in desk.now()[0][0][1]
    C.undo(clubs.tour)
    assert "taken back" in desk.now()[0][0][1]
    C.finish(clubs.tour)
    (post,), _ = desk.now()
    assert "draft is over" in post[1] and post[2]
    C.pick(clubs.tour, clubs.team.id, clubs.coach("Tom Moody").id)
    assert desk.now() == ([], [])                                                      # what comes after the draft is told by Stats HQ
    stats = desk.stats()
    (post,), _ = stats()
    assert "Alpha</b> sign <b>Tom Moody" in post[1] and "https://t.me/HQBot" in str(post[3]) and stats() == ([], [])


def test_the_owner_is_called(clubs, desk):  # noqa: F811
    clubs.start()
    until_mine(clubs)
    _, private = desk.now()
    assert {p[0] for p in private} >= {clubs.owner} and "it's your turn" in private[0][1] and "Fleming" in str(private[0][3])
    assert desk.now()[1] == []
    owner_news.choose(clubs.owner, "off")                                               # of Stats HQ's news about the team, not of this
    C.skip(clubs.tour, clubs.team.id)
    until_mine(clubs)
    assert clubs.owner in {p[0] for p in desk.now()[1]}
    owner_news.switch_tournament(clubs.tour.id, False)                                  # the website: nothing to the owners of this tournament
    C.skip(clubs.tour, clubs.team.id)
    until_mine(clubs)
    assert desk.now()[1] == []


def test_the_clock_runs_without_anyone(clubs, desk):  # noqa: F811
    clubs.start()
    for n in range(24):
        clubs.db.query(Draft).update(dict(ends_at=datetime.utcnow() - timedelta(seconds=1)))
        clubs.db.commit()
        desk.now()
    assert clubs.now().draft.status == "done" and not clubs.now().hired
    assert "draft is over" in desk.bot.sent[0][1]


def test_a_post_that_fails_is_tried_again(clubs, desk):  # noqa: F811
    clubs.start()
    good, desk.bot.send_photo = desk.bot.send_photo, AsyncMock(side_effect=RuntimeError("no"))
    assert desk.now()[0] == []
    desk.bot.send_photo = good
    desk.wait.clear()
    assert len(desk.now()[0]) == 1


def test_a_post_someone_else_is_sending_is_looked_at_again(clubs, desk):  # noqa: F811
    from services.stats_hub import after_match as A
    import database
    clubs.start()
    until_mine(clubs)
    w = clubs.now()
    note = A._claim(database.engine, clubs.tour.id, D._mark(w), "-1005", D.KIND)       # another copy, which then dies
    assert note and desk.now()[0] == [] and clubs.tour.id not in desk.done
    A._finish(database.engine, note, error="gone")
    desk.wait.clear()
    assert len(desk.now()[0]) == 1 and desk.done[clubs.tour.id][1] == clubs.now().draft.rev
    C.skip(clubs.tour, clubs.team.id)
    until_mine(clubs)
    w = clubs.now()
    note = A._claim(database.engine, clubs.tour.id, f"hq:coachturn:{D._born(w)}:{w.draft.turn}:{w.draft.ends_at:%y%m%d%H%M%S}", str(clubs.owner), D.PRIVATE)
    desk.now()
    assert clubs.tour.id not in desk.done or desk.done[clubs.tour.id] != w.draft.rev
    A._finish(database.engine, note, error="gone")
    desk.wait.clear()
    assert clubs.owner in {p[0] for p in desk.now()[1]}


def test_a_replaced_pick_is_told_even_at_the_same_turn(clubs, desk):  # noqa: F811
    clubs.start()
    first = clubs.now().order[0]
    C.pick(clubs.tour, first, clubs.coach("Stephen Fleming").id)
    desk.now()
    C.undo(clubs.tour)
    C.resume(clubs.tour)
    C.pick(clubs.tour, first, clubs.coach("Tom Moody").id)
    (post,), _ = desk.now()
    assert "taken back" in post[1] and "Tom Moody" in post[1] and "Fleming" not in post[1]
    assert desk.now() == ([], [])


def test_a_new_draft_after_switching_off_is_told_from_the_start(clubs, desk):  # noqa: F811
    clubs.start()
    for _ in range(3):
        C.skip(clubs.tour, C.on_turn(clubs.now()))
    desk.now()
    C.from_website(clubs.db, clubs.tour, dict(do="off"))
    C.open_for(clubs.db, clubs.tour)
    clubs.db.commit()
    clubs.start()                                           # at once, so with the numbers the old one had
    (post,), _ = desk.now()
    assert "coach draft is on" in post[1] and "taken back" not in post[1]


def test_the_owner_is_told_again_in_a_new_draft_with_the_same_deadline(clubs, desk):  # noqa: F811
    ends = datetime.utcnow() + timedelta(seconds=80)
    for again in (False, True):
        if again:
            C.from_website(clubs.db, clubs.tour, dict(do="off"))
            C.open_for(clubs.db, clubs.tour)
            for n, team in enumerate(clubs.everyone):
                team.club_purse = (4 - n) * C.CRORE         # so the order is the same too
            clubs.db.commit()
        clubs.start()
        until_mine(clubs)
        clubs.db.query(Draft).update(dict(ends_at=ends))
        clubs.db.commit()
        assert len(desk.now()[1]) == 1


def test_both_angry_coaches_can_be_paid_in_a_row(clubs):  # noqa: F811
    clubs.start()
    C.pick(clubs.tour, clubs.now().order[0], clubs.coach("Tom Moody").id)
    until_mine(clubs)
    C.finish(clubs.tour)                                    # ended while Alpha was on the clock
    assert C.on_turn(clubs.now()) == clubs.team.id
    for name in ("Stephen Fleming", "Michael Hussey"):
        C.pick(clubs.tour, clubs.team.id, clubs.coach(name).id)
    clubs.db.query(Deal).filter_by(tournament_team_id=clubs.team.id).update(dict(fee=29 * C.LAKH, price=7 * C.CRORE))
    clubs.db.commit()
    clubs.play()                                            # 28 lakh: neither fee can be paid
    clubs.play(home=False)
    clubs.play(home=False)                                  # three wins in a row: now both can
    _, keys = Asked(clubs.owner, text="/coaches").run(H.coaches)
    said, left = press(clubs, keys.inline_keyboard, "Pay Stephen Fleming")
    assert "Paid" in said and ["Michael Hussey" in b.text for row in left for b in row] == [True]
    assert press(clubs, left, "Pay Michael Hussey")[1] in ([], ()) and not any(s.owed for s in clubs.club().staff)


def test_a_removed_club_does_not_stop_the_posts(clubs, desk):  # noqa: F811
    from models import TournamentMatch, TournamentTeam
    clubs.start()
    first, second = clubs.now().order[:2]
    clubs.db.query(TournamentMatch).filter((TournamentMatch.team1_id == first) | (TournamentMatch.team2_id == first)).delete()
    clubs.db.query(TournamentTeam).filter_by(id=first).delete()
    clubs.db.commit()
    assert "Alpha" in Asked(clubs.owner, text="/coaches").run(H.coaches)[0]
    (post,), _ = desk.now()
    assert "it's your turn" in post[1] and C.on_turn(clubs.now()) == second


def test_a_finished_season_can_be_read_but_not_changed(clubs, web):  # noqa: F811
    clubs.draft("Stephen Fleming")
    clubs.play()
    clubs.tour.status = "completed"
    clubs.db.commit()
    seen = web(clubs.owner)
    assert seen.status_code == 200 and seen.json["state"]["state"] == "over" and seen.json["mine"]["over"] and seen.json["mine"]["book"]
    assert seen.json["mine"]["offers"] == [] and seen.json["mine"]["can"] == []
    before = clubs.db.query(Deal).count()
    assert web(clubs.owner, dict(do="ticket", price=50)).status_code == 404 and web(clubs.rival).status_code == 403
    me = web.client.get("/api/me", headers={"Authorization": "tma " + signed(clubs.owner)}).json
    assert [t["coaches"]["state"] for t in me["teams"] if t["id"] == clubs.team.id] == ["over"]
    for act in (lambda: C.set_ticket(clubs.tour, clubs.team.id, 50, only=clubs.owner), lambda: C.sign_sponsor(clubs.tour, clubs.team.id, "safe", only=clubs.owner)):
        with pytest.raises(C.Refused, match="over"):
            act()
    assert clubs.db.query(Deal).count() == before
    html, keys = Asked(clubs.owner, text="/coaches").run(H.coaches)
    assert "season is over" in html and "co:" not in str(keys)


def test_without_a_group_only_the_owners_hear(clubs):  # noqa: F811
    assert D.CoachDesk().chats == ()


def test_the_owner_reads_the_money_after_a_match(clubs):  # noqa: F811
    clubs.draft("Stephen Fleming")
    game = clubs.play()
    words = owner_news.after(clubs.db, clubs.tour, clubs.team, [game])
    assert "25,000 fans at 100 a ticket: +25 lakh" in words and "coaches -21 lakh" in words and "purse 10.07 Cr" in words


def test_the_season_ends_with_a_report_and_the_richest_clubs(clubs, desk, web):  # noqa: F811
    from services.stats_hub import after_match, book, season_report as R
    where = f"/media/report/{clubs.tour.id}"
    assert web.client.get(f"{where}/{clubs.team.id}.jpg").status_code == 404 == web.client.get(f"{where}/0.jpg").status_code     # nothing played
    clubs.draft("Stephen Fleming")
    C.sign_sponsor(clubs.tour, clubs.team.id, "stage", only=clubs.owner)
    game = clubs.play()
    stats = desk.stats()
    stats()
    assert not any("season report" in s[1] for s in desk.bot.sent)
    game.stage, game.winner_team_id = "final", clubs.team.id
    game.completed_at = datetime.utcnow() - timedelta(minutes=5)
    clubs.db.query(Draft).update(dict(created_at=datetime.utcnow() - timedelta(hours=1)))
    clubs.db.query(Deal).update(dict(at=datetime.utcnow() - timedelta(minutes=30)))
    clubs.db.commit()
    assert set(clubs.club().done) == {"crowd", "playoffs", "title"}      # a home final fills the ground
    book._BOOKS.clear()         # it is read again a few seconds after a result
    picture, words = R.report(clubs.db, clubs.tour, clubs.team.id)
    assert picture[:3] == b"\xff\xd8\xff" and "1 won, 0 lost" in words and "1st of 4" in words
    assert "1. Alpha" in R.values(clubs.db, clubs.tour)[1]
    for team in (0, clubs.team.id):
        assert web.client.get(f"{where}/{team}.jpg").data[:3] == b"\xff\xd8\xff"
    assert web.client.get(f"{where}/99999.jpg").status_code == 404
    assert any(p.key.startswith("hq:values:") for p in after_match.due(clubs.db, clubs.tour))
    stats.desk.reported = None
    reports = [s for s in stats()[1] if "season report" in s[1]]
    assert [s[0] for s in reports].count(clubs.owner) == 1 and reports[0][2][:3] == b"\xff\xd8\xff"
    stats.desk.reported = None
    assert not [s for s in stats()[1] if "season report" in s[1]]                       # once


def test_a_new_season_with_coaches_who_stayed(next_season, desk):  # noqa: F811
    s = next_season
    s.draft("Stephen Fleming")
    desk.now()
    tour, (alpha, bravo) = s.go("Alpha", "Bravo")
    C.open_for(s.db, tour)
    tour.announce_chat_id = "-1005"
    s.db.commit()
    card, rows = H.coaches_card(s.db, tour, alpha)
    assert "Stephen Fleming" in str(vars(card)) and rows == []
    assert [x["kept"] for x in C.desk(s.db, tour, alpha)["mine"]["staff"]] == [True]
    C.start(tour)
    posts = [p for p in desk.now()[0] if "stay with their club" in p[1]]
    assert len(posts) == 1 and "The coach draft is on" in posts[0][1] and posts[0][2][:3] == b"\xff\xd8\xff"
    C.finish(tour)
    (over,), _ = desk.now()
    assert "draft is over" in over[1] and over[2]


def test_a_counter_in_the_group(fight, desk):  # noqa: F811
    s, tour = fight, fight.tour
    desk.now()
    C.pick(tour, s.picker, s.fleming.id)
    (post,), private = desk.now()
    assert "Delta</b> want <b>Stephen Fleming" in post[1] and "/counter 4.25" in post[1] and "Counter: 4.25 Cr" in str(post[3]) and private == []
    assert desk.now() == ([], [])
    C.counter(tour, s.team.id, 5 * C.CRORE)
    (post,), private = desk.now()
    assert "Alpha</b> offer <b>5 Cr</b>" in post[1] and "Delta can answer too" in post[1] and "your turn" not in post[1]
    assert private and all("Alpha</b> offer" in p[1] for p in private) and s.owner not in {p[0] for p in private}      # the club that was beaten
    s.late()
    (post,), _ = desk.now()
    assert "Alpha</b> take <b>Stephen Fleming</b> ⭐⭐⭐ from Delta for 5 Cr" in post[1] and "Delta</b>, it's your turn" in post[1] and "/sign" in post[1] and post[2]
    C.pick(tour, s.picker, s.coach("Tom Moody").id)
    desk.now()
    C.undo(tour)
    assert "called off" in desk.now()[0][0][1]


def test_every_offer_that_is_beaten_is_told(fight):  # noqa: F811
    s, tour, keys = fight, fight.tour, set()
    C.pick(tour, s.picker, s.fleming.id)
    for n, team in enumerate((s.others[0], s.picker, s.others[0])):
        C.counter(tour, team, (5 + n) * C.CRORE)
        s.db.query(Draft).update(dict(ends_at=datetime(2030, 1, 1)))                      # all within one second
        s.db.commit()
        keys.add(D.CoachDesk.ask(s.now())[0])
    assert len(keys) == 3 and all(len(k) <= 80 for k in keys)


def test_the_buttons_of_a_counter(fight):  # noqa: F811
    s, tour = fight, fight.tour
    buyer = s.db.get(TournamentTeam, s.picker).owner_tg_id
    _, sure = press(s, H.turn_rows(s.now()), "Fleming", by=buyer)
    said, _ = press(s, sure, "for 5 Cr", by=buyer)
    assert "20 seconds to offer more" in said and s.now().bid.p == 5 * C.CRORE
    rows = H.turn_rows(s.now())
    assert "highest" in press(s, rows, "5.25 Cr", by=buyer)[0]
    said, drawn = press(s, rows, "5.75 Cr")
    assert said == "You offer 5.75 Cr for Stephen Fleming." and not drawn and s.now().bid.t == s.team.id
    assert "at least 6 Cr" in press(s, rows, "5.25 Cr", by=buyer)[0]
    assert "Only the owner" in press(s, rows, "6.25 Cr", by=987654321)[0]
    s.late()
    assert "over" in press(s, rows, "6.25 Cr", by=buyer)[0]


def test_countering_by_button_command_and_app(fight, web):  # noqa: F811
    s, tour = fight, fight.tour
    C.pick(tour, s.picker, s.fleming.id)
    bid = s.now().bid
    assert re.fullmatch(H.PRESS, f"co:c425:{tour.id}:{bid.n}") and re.fullmatch(H.PRESS, f"co:y7-550:{tour.id}:0") and not re.fullmatch(H.PRESS, f"co:p7-5:{tour.id}:0")
    assert [b.callback_data for row in H.turn_rows(s.now()) for b in row][0] == f"co:c425:{tour.id}:{bid.n}"
    said, held = [], {}

    def command(run, who, *words):
        update = SimpleNamespace(effective_message=SimpleNamespace(reply_text=AsyncMock(side_effect=lambda text: said.append(text))), effective_user=SimpleNamespace(id=who))
        asyncio.run(run(update, SimpleNamespace(args=list(words), chat_data=held)))
        s.db.expire_all()
        return said[-1]
    held["tournament"] = 10 ** 6                                                         # a chat that looks at another one, with no draft
    assert command(H.counter, s.owner, "5") == "Alpha offer 5 Cr for Stephen Fleming."
    here = N(id=tour.id, status="active")
    other = N(id=tour.id + 1, status="active")
    with patch("services.stats_hub.club.mine", return_value=[(other, "b"), (here, "a")]), patch.object(H, "_now", side_effect=lambda t: N(draft=N(status="live"), of=t.id)):
        assert [row[0].id for row in H._drafting(None, 1)] == [other.id, here.id] and [row[0].id for row in H._drafting(None, 1, here.id)] == [here.id]
    away = Tournament(name="Other Cup", status="active", kind="challenge")
    s.db.add(away)
    s.db.commit()
    held["tournament"], now = away.id, H._now
    with patch.object(H, "_now", side_effect=lambda t: N(draft=N(status="live")) if t.id == away.id else now(t)):      # its draft is on, and they have no club there
        for told in (command(H.counter, s.rival, "9"), command(H.sign, s.rival, "Moody", "5")):
            assert told == "This chat is on Other Cup, and you have no club there. Send me the command in our private chat instead."
    assert s.now().bid.p == 5 * C.CRORE
    assert "at least 5.25 Cr" in command(H.counter, s.rival, "5") and "/counter 5.25" in command(H.counter, s.rival, "lots")
    assert "no pick to counter" in command(H.counter, 987654321, "6")
    mine = web(s.owner).json
    assert mine["bid"]["team"] == s.team.id and "highest" in mine["mine"]["counter"]["no"] and mine["bid"]["least"] == 525 * C.LAKH
    C.counter(tour, s.picker, 6 * C.CRORE)
    assert web(s.owner).json["mine"]["counter"] == dict(no=None, left=1, out=False)
    assert web(s.owner, dict(do="counter", price=6 * C.CRORE, n=bid.n)).status_code == 400
    done = web(s.owner, dict(do="counter", price=7 * C.CRORE, n=bid.n))
    assert done.status_code == 200 and done.json["bid"]["price"] == 7 * C.CRORE
    s.late()
    assert "isn't your turn" in command(H.sign, s.owner, "Moody", "5")
    C.skip(tour, s.picker)
    until_mine(s)
    assert s.now().clubs[s.team.id].staff and "already" not in said[-1]
    pick = next(c for c in C.options(s.now(), s.team.id) if c.stars == 3)
    assert "on the table" not in command(H.sign, s.owner, "Nobody") and "No free coach" in said[-1]
    assert "seconds to offer more" in command(H.sign, s.owner, *pick.name.split(), "5", "cr") and s.now().bid.p == 5 * C.CRORE


def test_not_for_us_and_sold(fight, web):  # noqa: F811
    s, tour = fight, fight.tour
    C.times(tour, counter=3600)

    def tap(who, data, *under):
        assert re.fullmatch(H.PRESS, data)
        query = SimpleNamespace(data=data, from_user=SimpleNamespace(id=who), answer=AsyncMock(), edit_message_reply_markup=AsyncMock(),
                                message=SimpleNamespace(reply_markup=SimpleNamespace(inline_keyboard=[[SimpleNamespace(callback_data=d)] for d in under])))
        asyncio.run(H.pressed(SimpleNamespace(callback_query=query), None))
        s.db.expire_all()
        new = query.edit_message_reply_markup.await_args
        return query.answer.await_args.args[0], new and new.args[0]
    C.pick(tour, s.picker, s.fleming.id)
    keys = {b.text: b.callback_data for row in H.turn_rows(s.now()) for b in row}
    out, sold = keys["🙅 Not for us"], keys["🔨 Sold now (admin)"]
    said, buttons = tap(s.owner, out)
    assert said == "OK. 2 other clubs can still offer more." and buttons is None        # the others still need the buttons
    assert web(s.owner).json["mine"]["counter"]["out"] is True and web(s.owner).json["bid"]["waiting"] == 2
    assert web(s.owner, dict(do="decline", n=0)).status_code == 400 and web(s.owner, dict(do="decline", n=s.now().bid.n)).status_code == 200
    assert "Only the owner" in tap(987654321, out)[0]
    with patch("services.franchise_draft.is_draft_admin", return_value=False):
        assert "Only Draft Admins" in tap(s.owner, sold)[0] and s.now().bid
    with patch("services.franchise_draft.is_draft_admin", return_value=True):
        said, buttons = tap(5, sold, "co:c425:1:1", f"cd:c:{tour.id}:show")
        assert "Stephen Fleming is sold to Delta for 4 Cr." == said and s.now().hired[s.fleming.id] == s.picker
        assert [r[0].callback_data for r in buttons.inline_keyboard] == [f"cd:c:{tour.id}:show"]      # the admin's page keeps its own buttons
        assert "no coach on the table" in tap(5, sold)[0]
    assert "over" in tap(s.owner, out)[0]
    C.pick(tour, C.on_turn(s.now()), C.options(s.now(), C.on_turn(s.now()))[0].id)
    n = s.now().bid.n
    left = C.waiting(s.now())
    for i in left[:-1]:
        C.decline(tour, i)
    with patch("services.stats_hub.club.run_by", return_value=[SimpleNamespace(id=left[-1])]), patch.object(C, "_team"):
        said, buttons = tap(1, f"co:o:{tour.id}:{n}")
    assert "so he is sold" in said and buttons is not None and s.now().bid is None


def test_the_app_draws_it(clubs, web):  # noqa: F811
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    clubs.draft("Stephen Fleming")
    clubs.play()
    data = json.dumps(dict(mine=web(clubs.owner).json, teams={t.id: dict(name=t.name) for t in clubs.everyone}, staff=C.staff(clubs.db, clubs.tour, clubs.team)))
    done = subprocess.run([node, str(Path(__file__).with_name("statshub_coaches_ui_test.cjs"))], input=data, text=True, capture_output=True, timeout=20)
    assert done.returncode == 0, done.stderr
