"""An owner's own picture for a player: the file, the choice, the admin's answer, and where it shows."""
import asyncio
import io
import re
from types import SimpleNamespace as N
from unittest.mock import AsyncMock, patch

import pytest
from PIL import Image, ImageDraw

from test_player_jerseys import KTK, head, kits, web  # noqa: F401  (fixtures)
from test_team_sheet import empty, world  # noqa: F401  (fixtures)
from handlers import own_pictures as desk, stats_pictures as H
from models import ChallengeTeam, TeamPlayerPicture as Row, TournamentTeam
from services import own_pictures as P, player_art as A
from services.s7 import brand as B, kit, link

RED = (210, 40, 40)


def png(colour=RED, size=(700, 800), shoulders=False, back=(0, 0, 0, 0), kind="PNG"):
    art = Image.new("RGBA" if kind == "PNG" else "RGB", size, back if kind == "PNG" else "white")
    d = ImageDraw.Draw(art)
    d.ellipse((200, 60, 500, 440), fill=colour)
    d.rectangle((270, 380, 430, 560), fill=colour)
    if shoulders:
        d.rectangle((60, 560, 640, 799), fill=(0, 200, 0))
    out = io.BytesIO()
    art.save(out, kind)
    return out.getvalue()


@pytest.fixture
def own(kits):  # noqa: F811
    db = kits.db
    kits.start = lambda name="Bat 1", data=None, kind="drawing", by=None: P.start(db, kits.tour, kits.team, kits.men[name].id, data or png(), by=by or kits.owner, name="Ann <b>", kind=kind)

    def approved(name="Bat 1", **more):
        one = kits.start(name, **more)
        P.send(one, by=kits.owner)
        assert P.decide(one, True, by="admin")
        db.expire_all()
        return one
    kits.approved = approved
    kits.see = lambda name="Bat 1", team=KTK, **more: link.portrait(db, name=name, player_id=kits.pid(name), who=B.franchise(team), tournament_id=kits.tour.id, **more)
    kits.status = lambda one: (db.expire_all(), getattr(db.get(Row, one), "status", None))[1]
    return kits


# ── The file ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("data,said", [
    (b"junk", "can't be opened"), (png(kind="JPEG"), "not a PNG"), (png(back=(255, 255, 255, 255)), "no clear background"),
    (png(size=(150, 150)), "at least 200"), (b"x" * (P.MOST_BYTES + 1), "too large")])
def test_a_wrong_file_is_refused_in_words(data, said):
    with pytest.raises(P.Refused, match=said):
        P.read(data)


def test_a_huge_picture_is_refused_before_it_is_unpacked(monkeypatch):
    big = io.BytesIO()
    Image.new("1", (5000, 5000)).save(big, "PNG")
    monkeypatch.setattr(Image.Image, "convert", lambda *_: pytest.fail("unpacked"))
    with pytest.raises(P.Refused, match="too large"):
        P.read(big.getvalue())


def test_a_drawing_gets_the_jersey_and_a_photo_never_does():
    who, near = B.franchise(KTK), lambda a, b: max(abs(x - y) for x, y in zip(a[:3], b)) < 30
    for shoulders in (False, True):
        data = P.read(png(shoulders=shoulders))
        made = P.dressed(data, "drawing", who, 7)
        assert made.size == (640, 612) and near(made.getpixel((320, 200)), RED)
        # The jersey is over the neck, and nothing is left of the old shirt.
        assert not near(made.getpixel((320, 480)), RED) and not any(near(p, (0, 200, 0)) for _n, p in made.convert("RGB").getcolors(10 ** 6))
        photo = P.dressed(data, "photo", who, 7)
        with Image.open(io.BytesIO(data)) as sent:
            assert photo.tobytes() == sent.convert("RGBA").tobytes()
    assert P.dressed(data, "photo", who, 7, close=True).size[0] == P.dressed(data, "photo", who, 7, close=True).size[1]


def test_the_measures_of_a_head():
    art = Image.open(io.BytesIO(P.read(png(shoulders=True)))).convert("RGBA")
    neck, middle, chin = kit.measure_any(art)
    k = art.width / 580
    assert abs(neck / k - 160) < 12 and abs(middle / k - 290) < 8 and 380 < chin / k < 505


# ── From the owner to the cards ──────────────────────────────────────

def test_nothing_changes_until_an_admin_says_yes(own):
    own.upload()
    before = own.see().tobytes()
    one = own.start()
    assert own.status(one) == "draft" and own.see().tobytes() == before
    assert P.send(one, by=own.owner) == "Bat 1" == P.send(one, by=own.owner)      # pressing twice is once
    assert own.status(one) == "waiting" and own.see().tobytes() == before
    row = P.decide(one, True, by="admin")
    assert row.player_name == "Bat 1" and P.decide(one, False, by="other") is None
    assert own.status(one) == "live"
    now = own.see()
    assert now.tobytes() != before and "credit" not in now.info                    # not the artist's work
    assert own.see(close=True).height < now.height and own.see("Bat 2") is not None
    # A newer one takes its place, and the old bytes are not kept.
    two = own.approved(data=png((40, 40, 210)))
    assert own.status(one) == "ended" and own.db.get(Row, one).data is None and own.status(two) == "live"
    assert P.take_off(own.db, own.tour, own.team, own.men["Bat 1"].id, by=own.owner) == "Bat 1"
    assert own.see().tobytes() == before
    with pytest.raises(P.Refused, match="no picture of your own"):
        P.take_off(own.db, own.tour, own.team, own.men["Bat 1"].id, by=own.owner)


def test_it_belongs_to_the_team(own):
    own.approved(kind="photo")
    assert own.see() is not None and own.see(team="Bihar Babuaans") is None
    assert link.portrait(own.db, name="Bat 1", player_id=own.pid("Bat 1")) is None    # no side known: no own picture


def test_who_may_send_what(own):
    db, bat = own.db, own.men["Bat 1"].id
    for change, said in ((lambda: own.start(by=own.rival), "don't run this team"),
                         (lambda: P.start(db, own.tour, own.team, own.foes["Bat 1"].id, png(), by=own.owner), "not in your squad"),
                         (lambda: own.start(kind="x"), "Drawing or Photo"), (lambda: P.take_off(db, own.tour, own.team, bat, by=own.rival), "don't run this team")):
        with pytest.raises(P.Refused, match=said):
            change()
    one = P.start(db, own.tour, own.team, bat, png(), by=own.owner)
    with pytest.raises(P.Refused, match="Drawing or Photo first"):
        P.send(one, by=own.owner)
    for change in (lambda: P.turn(one, "photo", by=own.rival), lambda: P.send(one, by=own.rival)):
        with pytest.raises(P.Refused, match="isn't here any more"):
            change()
    assert not P.cancel(one, by=own.rival) and P.cancel(one, by=own.owner) and own.status(one) is None
    own.tour.special_graphics_enabled = False
    db.commit()
    with pytest.raises(P.Refused, match="Season 7 graphics"):
        own.start()


def test_one_draft_one_waiting_and_a_daily_limit(own, monkeypatch):
    one, two = own.start(), own.start("Bat 2")
    assert own.status(one) is None and own.status(two) == "draft"
    P.send(two, by=own.owner)
    three = own.start("Bat 2")
    P.send(three, by=own.owner)
    assert own.status(two) == "ended" and own.status(three) == "waiting" and P.decide(two, True, by="x") is None
    monkeypatch.setattr(P, "A_DAY", 2)
    four = own.start("Bat 3")
    with pytest.raises(P.Refused, match="today"):
        P.send(four, by=own.owner)


def test_an_owner_who_lost_the_team_cannot_send(own):
    one = own.start()
    own.db.get(TournamentTeam, own.team.id).owner_tg_id = own.rival
    own.db.get(TournamentTeam, own.team.id).owner_user_id = None
    own.db.commit()
    with pytest.raises(P.Refused, match="any more"):
        P.send(one, by=own.owner)


def test_without_the_table_everything_else_works(own, monkeypatch):
    monkeypatch.setattr(P, "_ready", lambda _session: False)
    own.upload()
    A.forget()
    assert own.see() is not None and P.listed(own.db, "waiting") == [] and P.states(own.db, 1, []) == {}
    with pytest.raises(P.Refused, match="main bot was updated"):
        own.start()


# ── Stats HQ: the command ────────────────────────────────────────────

def say(own, text, *, document=None, photo=None, reply=None, person=None, chat="private", caption=False):
    said = AsyncMock()
    message = N(text=None if caption else text, caption=text if caption else None, document=document, photo=photo or (), reply_to_message=reply, reply_text=said)
    bot = N(get_file=AsyncMock(return_value=N(download_as_bytearray=AsyncMock(return_value=bytearray(png())))))
    update = N(effective_message=message, effective_chat=N(type=chat, id=5), effective_user=N(id=person or own.owner, full_name="Ann"))
    how = AsyncMock()
    with patch.object(H.S, "_send", how), patch.object(H.S, "patiently", lambda _u: H.S.nullcontext()):
        asyncio.run(H.playerphoto(update, N(chat_data={}, bot=bot)))
    if how.await_count:
        card = how.await_args.args[2]
        assert card.path == f"/t/{own.tour.id}/shirts/{own.team.id}" or not A.index(own.db)
        return card.html(), []
    return said.await_args.args[0], [b.callback_data for row in getattr(said.await_args.kwargs.get("reply_markup"), "inline_keyboard", ()) for b in row]


def press(own, data, person=None, photo=False):
    query = N(data=data, from_user=N(id=person or own.owner, full_name="Ann"), answer=AsyncMock(), edit_message_reply_markup=AsyncMock(), edit_message_caption=AsyncMock(),
              edit_message_media=AsyncMock(), message=N(photo=("x",) if photo else (), reply_photo=AsyncMock()))
    asyncio.run(H.pressed(N(callback_query=query), N()))
    return query


def test_the_command_from_file_to_admin(own):
    own.upload()
    file = N(file_id="f", file_size=5000)
    sent = N(document=file, photo=())
    for text, more, words in (("/playerphoto", {}, "Your own picture"), ("/playerphoto Bat 1", {}, "Your own picture"), ("/playerphoto Bat 1", dict(reply=N(document=None, photo=("x",))), "as a <b>File</b>"),
                              ("/playerphoto Bat", dict(reply=sent), "Which one"), ("/playerphoto Zed", dict(reply=sent), "Nobody in your squad"), ("/playerphoto Bat 1", dict(reply=sent, person=999), "don't run a team"),
                              ("/playerphoto Bat 1", dict(reply=sent, chat="group"), "private chat"), ("/playerphoto Bat 1", dict(reply=N(document=N(file_id="f", file_size=10 ** 8), photo=())), "too large"),
                              ("/playerphoto Bat 1 remove", {}, "no picture of your own")):
        assert words in say(own, text, **more)[0], text
    assert own.db.query(Row).count() == 0
    said, keys = say(own, "/playerphoto bat 1", document=file, caption=True)      # the command under the file itself
    assert "what is this picture" in said and [k[:5] for k in keys] == ["pp:d:", "pp:p:", "pp:x:"]
    said, keys = say(own, "/playerphoto bat 1", reply=sent)
    one = int(keys[0].split(":")[2])
    assert "isn't here" in press(own, f"pp:d:{one}", person=own.rival).answer.await_args.args[0]
    query = press(own, f"pp:d:{one}")
    shown = query.message.reply_photo.await_args
    assert shown.args[0].read(3) == b"\xff\xd8\xff" and "sent as a drawing" in shown.kwargs["caption"]
    assert "sent as a photo" in press(own, f"pp:p:{one}", photo=True).edit_message_media.await_args.args[0].caption
    assert "with the admin" in press(own, f"pp:u:{one}", photo=True).edit_message_caption.await_args.args[0]
    assert own.status(one) == "waiting" and own.db.get(Row, one).kind == "photo"
    assert all(re.match(H.PRESSED, k) for k in keys)


def test_the_admins_decide_and_the_owner_is_told(own, monkeypatch):
    monkeypatch.setattr(desk, "configured_reviewer_ids", lambda: {41, 42})
    monkeypatch.setattr(desk, "is_reviewer", lambda person: person in (41, 42))
    desk._later.clear()
    bot = N(send_photo=AsyncMock(), send_message=AsyncMock())
    one, two = own.start(), None
    P.send(one, by=own.owner)
    bot.send_photo.side_effect = RuntimeError("blocked")
    asyncio.run(desk.review_job(N(bot=bot)))
    assert own.db.get(Row, one).asked_at is None
    asyncio.run(desk.review_job(N(bot=bot)))
    assert bot.send_photo.await_count == 2                                         # nobody reached: later again, not at once
    desk._later.clear()
    bot.send_photo.side_effect = None
    asyncio.run(desk.review_job(N(bot=bot)))
    asyncio.run(desk.review_job(N(bot=bot)))
    assert bot.send_photo.await_count == 4
    card = bot.send_photo.await_args
    keys = [b.callback_data for row in card.kwargs["reply_markup"].inline_keyboard for b in row]
    assert "Ann &lt;b&gt;" in card.kwargs["caption"] and keys == [f"ownpic:ok:{one}", f"ownpic:no:{one}", f"ownpic:as:{one}"]

    def tap(data, person=41):
        query = N(data=data, from_user=N(id=person, full_name="Boss"), answer=AsyncMock(), edit_message_reply_markup=AsyncMock(), edit_message_caption=AsyncMock())
        asyncio.run(desk.pressed(N(callback_query=query), N()))
        return query
    assert "for bot admins" in tap(f"ownpic:ok:{one}", person=7).answer.await_args.args[0] and own.status(one) == "waiting"
    why = [b.callback_data for row in tap(f"ownpic:no:{one}").edit_message_reply_markup.await_args.args[0].inline_keyboard for b in row]
    assert all(re.match(desk.PATTERN, k) for k in (*keys, *why)) and len(why) == len(P.REASONS) + 1
    # A real photo sent as a drawing: shown without a jersey.
    assert "Approved" in tap(f"ownpic:as:{one}").edit_message_caption.await_args.args[0]
    assert own.status(one) == "live" and own.db.get(Row, one).kind == "photo"
    assert "already" in tap(f"ownpic:ok:{one}", person=42).answer.await_args.args[0]
    two = own.start("Bat 2")
    P.send(two, by=own.owner)
    tap(f"ownpic:r:{two}:who")
    assert own.status(two) == "refused" and own.db.get(Row, two).data is None
    for _ in range(2):
        asyncio.run(H.tell(N(bot=bot)))
    told = [c.args for c in bot.send_message.await_args_list]
    assert [who for who, _w in told] == [own.owner] * 2 and "approved" in told[0][1] and "show this player" in told[1][1]


def test_the_buttons_reach_the_admin():
    from services.button_access import SHARED_CALLBACK_PREFIXES
    assert "ownpic:1".startswith(SHARED_CALLBACK_PREFIXES)
    app = N(handlers=[], add_handler=lambda h: app.handlers.append(h))
    H.register(app)
    assert len(app.handlers) == 3


# ── The Mini App and the website ─────────────────────────────────────

def test_the_page_in_stats_hq(own, web):  # noqa: F811
    from test_stats_hub import TOKEN, signed
    from services.stats_hub.web import create_app
    own.upload()
    client, bat = create_app(TOKEN).test_client(), own.men["Bat 1"].id
    where = f"/api/me/picture/{own.tour.id}/{own.team.id}"
    put = lambda user, data, path=f"{where}/{bat}/drawing": client.post(path, data=data, headers={"Authorization": "tma " + signed(user, TOKEN)} if user else {})
    assert put(None, png()).status_code == 403 and put(own.rival, png()).status_code == 403
    assert put(own.owner, b"").status_code == 400 and "can't be opened" in put(own.owner, b"junk").json["message"]
    assert put(own.owner, png(), f"{where}/{bat}/other").status_code == 400
    done = put(own.owner, png())
    assert done.status_code == 200 and done.json["card"].startswith("data:image/jpeg;base64,/9j/") and done.headers["Cache-Control"] == "private, no-store"
    state = lambda answer: next(p["own"] for p in answer.json["players"] if p["id"] == bat)
    assert state(web(own.owner)) is None
    assert web(own.rival, dict(do="send", id=done.json["id"]), where).status_code == 403
    assert state(web(own.owner, dict(do="send", id=done.json["id"]), where)) == "waiting"
    assert web(own.owner, dict(do="x"), where).status_code == 400 and web(own.owner, dict(do="send", id="1"), where).status_code == 400
    face = lambda: web(None, path=f"/media/face/{own.pid('Bat 1')}?t={own.team.id}").data
    before = face()
    P.decide(done.json["id"], True, by="x")
    assert face() != before and state(web(own.owner)) == "live"
    assert state(web(own.owner, dict(do="remove", player=bat), where)) is None and face() == before


def test_the_website(own, monkeypatch):
    import admin
    import database
    monkeypatch.setattr(admin, "get_session", database.SessionLocal)
    admin.app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
    client, page = admin.app.test_client(), f"/tournaments/{own.tour.id}/players"
    one, two, draft = own.start(), None, None
    P.send(one, by=own.owner)
    two = own.start("Bat 2")
    P.send(two, by=own.owner)
    draft = own.start("Bat 3")
    assert client.get(f"{page}/own/{one}.jpg").status_code == 302                  # only for the admin
    with client.session_transaction() as login:
        login["admin"] = True
    text = lambda answer: answer.get_data(as_text=True)
    press = lambda action, **form: text(client.post(page, data=dict(form, action=action), follow_redirects=True))
    first = text(client.get(page))
    assert "2 waiting for you" in first and "Ann &lt;b&gt;" in first and "Bat 3" not in first.split('id="own"')[1].split("</section>")[0]
    assert client.get(f"{page}/own/{one}.jpg").mimetype == "image/jpeg"
    assert client.get(f"{page}/own/{draft}.jpg").status_code == 404 and client.get(f"/tournaments/9999/players/own/{one}.jpg").status_code == 404
    assert "the picture is approved" in press("own_photo", picture=one)
    own.db.expire_all()
    assert own.db.get(Row, one).kind == "photo"
    assert "Choose why" in press("own_no", picture=two) and "the picture is rejected" in press("own_no", picture=two, reason="cut")
    assert "decided already" in press("own_yes", picture=two)
    assert "On the cards now" in text(client.get(page)) and "taken off" in press("own_end", picture=one) and own.status(one) == "ended"
