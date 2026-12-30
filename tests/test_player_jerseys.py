"""Players in their team's jersey: the upload, the numbers, the cards, the pages and the channel."""
import io
import json
import shutil
import subprocess
import zipfile
from pathlib import Path
from types import SimpleNamespace as N

import pytest
from PIL import Image, ImageDraw

from test_team_sheet import empty, world  # noqa: F401  (fixtures)
from models import ChallengeTeam, Player, StoredAsset, TournamentChannelPost
from services import captain_broadcast_branding as branding, player_art as A, shirts, team_captain
from services.s7 import brand as B, kit, lineups, link, players as cards
from services.stats_hub import club, media
from test_stats_hub import TOKEN, signed

KTK, BBA = "Kochi Tuskers Kerala", "Bihar Babuaans"
SKIN = (200, 140, 110)


def head(colour=SKIN, size=(310, 300), kind="WEBP", solid=False):
    """A head and a neck with the same measures as the real artwork."""
    art = Image.new("RGBA", size, (*colour, 255) if solid else (0, 0, 0, 0))
    d = ImageDraw.Draw(art)
    d.ellipse((92, 10, 220, 220), fill=(*colour, 255))
    d.rectangle((113, 160, 198, 287), fill=(*colour, 255))
    out = io.BytesIO()
    art.save(out, kind, **(dict(lossless=True) if kind == "WEBP" else {}))
    return out.getvalue()


def packed(files, people=None):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as box:
        for name, data in files.items():
            box.writestr(name, data)
        if people is not None:
            box.writestr("players.json", json.dumps({str(k): dict(name=v) for k, v in people.items()}))
    out.seek(0)
    return out


@pytest.fixture
def kits(world, monkeypatch):  # noqa: F811
    """Two sides of the season; their squads are linked to player cards."""
    db = world.db
    world.tour.special_graphics_enabled, world.tour.special_graphics_type = True, link.VARIANT
    world.tour.channels_json = json.dumps(["@cmu"])
    for team, name in zip(world.teams, (KTK, BBA)):
        team.name = name
    for n, (name, man) in enumerate([*world.men.items(), *((f"B {k}", v) for k, v in world.foes.items())]):
        card = Player(name=name, rating=80, category="Batsman", bat_rating=80, bowl_rating=20, country="India", bat_hand="Right", bowl_hand="Right", bowl_style="Fast")
        db.add(card)
        db.flush()
        man.source_player_id = card.id
    db.commit()
    world.pid = lambda name: world.men[name].source_player_id

    def upload(names=("Bat 1",), **more):
        done = A.save(db, "art.zip", packed({f"WebP/p{world.pid(n)}.webp": head() for n in names}, **more))
        db.commit()
        A.forget()
        return done
    world.upload = upload
    for reset in (A.forget, shirts.forget, link.forget, media.clear):
        reset()
    yield world
    for reset in (A.forget, shirts.forget, link.forget, media.clear):
        reset()


# ── The upload ───────────────────────────────────────────────────────

def test_a_zip_is_kept_once_and_only_in_the_database(kits):
    assert kits.upload(("Bat 1", "Bat 2")) == dict(saved=2, same=0, refused=[])
    assert kits.upload(("Bat 1", "Bat 2")) == dict(saved=0, same=2, refused=[])
    row = kits.db.query(StoredAsset).filter_by(key=f"{A.PREFIX}{kits.pid('Bat 1')}.webp").one()
    assert row.content_type == "image/webp" and row.byte_size == len(row.data)
    from services import asset_store
    assert not Path(asset_store.absolute_path(row.key)).exists()
    asset_store.restore_missing()
    assert not Path(asset_store.absolute_path(row.key)).exists()
    assert "data/player_art/" in Path(__file__).parents[1].joinpath(".gitignore").read_text().split("\n")
    assert A.remove(kits.db, kits.pid("Bat 1")) == 1 and A.remove(kits.db) == 1


def test_a_picture_goes_only_to_the_player_it_shows(kits):
    one, two = kits.pid("Bat 1"), kits.pid("Bat 2")
    # The ids of another database: the name decides, and an unknown person is left out.
    done = A.save(kits.db, "x.zip", packed({f"p{one}.webp": head(), "PNG/Kochi/p999999_New.png": head(kind="PNG"), f"p{two}.webp": head()},
                                           {one: "Bat 3", 999999: "Nobody Here", two: "Bat 2"}))
    kits.db.commit()
    A.forget()
    assert done["saved"] == 2 and done["refused"] == ["Nobody Here: no such player here"]
    assert set(A.index(kits.db).ids) == {kits.pid("Bat 3"), two}


@pytest.mark.parametrize("name,data,said", [
    ("x.zip", b"not a zip", "can't be opened"), ("x.zip", None, "No pictures were found"), ("face.png", b"", "called p and the player's ID")])
def test_a_wrong_file_is_refused_in_words(kits, name, data, said):
    with pytest.raises(ValueError, match=said):
        A.save(kits.db, name, packed({"readme.txt": b"x"}) if data is None else io.BytesIO(data))


def test_bad_pictures_are_named_and_the_good_ones_kept(kits, monkeypatch):
    ids = [kits.pid(f"Bat {n}") for n in range(1, 6)]
    monkeypatch.setattr(A, "MOST_BYTES", 40_000)
    done = A.save(kits.db, "x.zip", packed({f"p{ids[0]}.webp": b"junk", f"p{ids[1]}.png": head(solid=True, kind="PNG"), f"p{ids[2]}.png": Image.new("L", (1, 1)).tobytes() * 50_000,
                                            f"p{ids[3]}.webp": head()}))
    assert done["saved"] == 1 and len(done["refused"]) == 3
    words = "\n".join(done["refused"])
    assert "can't be read" in words and "no transparent background" in words and "larger than" in words
    assert A.save(kits.db, f"p{ids[4]}.png", io.BytesIO(head(kind="PNG")))["saved"] == 1        # one picture alone
    assert A.head(kits.db, ids[4]).getpixel((155, 100)) == (*SKIN, 255)


# ── Jerseys and numbers ──────────────────────────────────────────────

def test_every_side_has_a_jersey_and_the_head_is_as_it_was_drawn():
    art = Image.open(io.BytesIO(head())).convert("RGBA")
    for key in B.franchises():
        who = B.franchise(B.franchises()[key]["name"])
        made, back = kit.wear(who, art, 7), kit.shirt(who, "Someone Very-Long-Lastname-Indeed", 99)
        assert made.size == (640, 612) and back.width == 640
        assert max(abs(a - b) for a, b in zip(made.getpixel((320, 150)), (*SKIN, 255))) <= 1
        # The jersey is over the neck: at the collar's point there is no skin.
        assert made.getpixel((320, round((464 - 26) * kit.GRID)))[:3] != SKIN


def test_numbers_are_all_different_and_stay_the_same(kits):
    side, men = kits.db.get(ChallengeTeam, kits.team.challenge_team_id), list(kits.men.values())
    first = shirts.numbers(side, men)
    assert len(set(first.values())) == len(men) and set(first.values()) <= set(range(1, 100))
    assert shirts.numbers(side, men[::-1]) == first
    # Someone who joins later never changes the others.
    late = N(id=10 ** 6, source_player_id=men[0].source_player_id)
    more = shirts.numbers(side, [late, *men])
    assert {k: v for k, v in more.items() if k != late.id} == first


def test_the_owner_chooses_a_number(kits):
    kits.upload()
    db, side = kits.db, lambda: kits.db.get(ChallengeTeam, kits.team.challenge_team_id)
    team_captain.choose(db, kits.tour, kits.team, kits.men["Bat 1"].id)
    before = shirts.board(db, kits.tour, kits.team)["players"]
    by_chance = next(p for p in before if p["name"] == "Bat 5")["number"]
    pick = lambda name, number, **more: (shirts.choose(db, kits.tour, kits.team, kits.men[name].id, number, **more), db.expire_all())[0]
    assert pick("Bat 1", by_chance, only=kits.owner) == "Bat 1"
    now = {p["name"]: p for p in shirts.board(db, kits.tour, kits.team)["players"]}
    assert (now["Bat 1"]["number"], now["Bat 1"]["chosen"], now["Bat 1"]["face"]) == (by_chance, True, True)
    assert now["Bat 5"]["number"] != by_chance and not now["Bat 5"]["face"] and len({p["number"] for p in now.values()}) == len(now)
    assert branding.designated_captain(db, side()).name == "Bat 1"             # kept beside the captain
    assert shirts.number(db, kits.tour.id, KTK, kits.pid("Bat 1")) == by_chance == shirts.number(db, kits.tour.id, KTK, None, "bat 1")
    for name, number, more, said in (("Bat 2", by_chance, {}, "Bat 1 wears"), ("Bat 2", 0, {}, "from 1 to 99"), ("Bat 2", 100, {}, "from 1 to 99"), ("Bat 2", "x", {}, "from 1 to 99"),
                                     ("Bat 2", 5, dict(only=kits.rival), "don't run this team")):
        with pytest.raises(shirts.Refused, match=said):
            pick(name, number, **more)
    with pytest.raises(shirts.Refused, match="not in your squad"):
        shirts.choose(db, kits.tour, kits.team, kits.foes["Bat 1"].id, 5)


# ── The cards ────────────────────────────────────────────────────────

def test_who_is_shown_how(kits, monkeypatch):
    who, ask = B.franchise(KTK), dict(tournament_id=kits.tour.id)
    see = lambda name, **more: link.portrait(kits.db, name=name, player_id=kits.pid(name), **{**dict(who=who), **ask, **more})
    assert see("Bat 1") is None                                                # nothing uploaded: as it always was
    kits.upload()
    drawn, back = see("Bat 1"), see("Bat 2")
    assert drawn.info["credit"] == "Artwork by CREX" and back is not None and "credit" not in back.info
    assert see("Bat 1", close=True).height < drawn.height
    assert see("Bat 1", who=None) is None and see("Bat 1", who=B.side("Some XI")) is None       # no jersey for them
    from services import player_portrait_service as photos
    monkeypatch.setattr(photos, "get_player_portrait", lambda p, include_global=True: Image.new("RGBA", (40, 50), "red"))
    assert see("Bat 2").size == (40, 50) and see("Bat 1").size == drawn.size   # a photo goes before an empty shirt
    # The summary card gets its picture as bytes, and still names the artist.
    assert link.picture(link.packed(drawn), 900).info["credit"] == "Artwork by CREX"
    assert kit.side_of(kits.db, kits.tour.id, player_id=kits.pid("Bat 1")).key == "KTK" and kit.side_of(kits.db, kits.tour.id, name="nobody") is None


def test_the_artist_is_named_under_the_picture(kits):
    kits.upload()
    plain, card = B.night(900, 300).copy(), B.night(900, 300).copy()
    B.place(card, link.portrait(kits.db, name="Bat 1", player_id=kits.pid("Bat 1"), who=B.franchise(KTK)), (0, 0, 200, 300))
    tall = lambda image: Image.open(io.BytesIO(B.jpeg(image))).height
    assert tall(plain) == 300 and tall(card) == 326
    assert A.set_credit(kits.db, "  ") == "" and not kits.db.commit()
    A.forget()
    assert A.index(kits.db).credit == "" and A.index(kits.db)
    A.set_credit(kits.db, "Drawn  by us")
    kits.db.commit()
    A.forget()
    assert A.index(kits.db).credit == "Drawn by us"


def test_the_playing_xi_shows_everybody(kits):
    sides = lambda: [(t, [m[n] for n in ("Bat 1", "Bat 2", "Bowl 1")], [m["Bat 5"]]) for t, m in zip(kits.teams, (kits.men, kits.foes))]
    bare = lineups.view_of(kits.db, kits.tour, sides(), toss="KTK chose to bat")
    assert all(p["face"] is None for men in bare["xi"] for p in men)
    kits.upload()
    full = lineups.view_of(kits.db, kits.tour, sides(), toss="KTK chose to bat")
    assert all(p["face"] is not None for men in (*full["xi"], *full["impact"]) for p in men)
    assert lineups.draw(full).height > lineups.draw(bare).height
    kits.tour.special_graphics_enabled = False
    kits.db.commit()
    assert all(p["face"] is None for men in lineups.view_of(kits.db, kits.tour, sides(), toss="x")["xi"] for p in men)


def test_captains_squads_and_signings(kits):
    kits.upload()
    assert cards.captains(kits.db, kits.tour) is None
    team_captain.choose(kits.db, kits.tour, kits.team, kits.men["Bat 1"].id)
    kits.db.expire_all()
    made, words = cards.captains(kits.db, kits.tour)
    assert made.startswith(b"\xff\xd8") and "Kochi Tuskers Kerala: Bat 1" in words
    made, words = cards.squad(kits.db, kits.tour, kits.team.id)
    assert made.startswith(b"\xff\xd8") and KTK in words and cards.squad(kits.db, kits.tour, 10 ** 6) is None
    kits.men["Bat 2"].name = "Tom & <Co>"
    made, words = cards.card(kits.db, kits.tour, kits.team, kits.men["Bat 2"], "signing")
    assert "<b>Tom &amp; &lt;Co&gt;</b> joins Kochi" in words


def test_a_new_captain_is_told_to_the_channel_once(kits, monkeypatch):
    asked = []
    monkeypatch.setattr(team_captain.threading, "Thread", lambda target, args, daemon: N(start=lambda: asked.append(args)))
    name = lambda who: (team_captain.choose(kits.db, kits.tour, kits.team, kits.men[who].id), kits.db.expire_all())
    name("Bat 1")
    assert asked == []                                                         # no artwork yet
    kits.upload()
    name("Bat 1")
    assert asked == []                                                         # the same captain is no news
    name("Bat 2")
    assert asked == [(kits.tour.id, kits.team.id, kits.men["Bat 2"].id)]
    import database
    monkeypatch.setattr(database, "get_session", database.SessionLocal)
    assert cards.new_captain(*asked[0]) == 1 and cards.new_captain(*asked[0]) == 1
    kits.db.expire_all()
    post = kits.db.query(TournamentChannelPost).filter_by(tournament_id=kits.tour.id).one()
    assert (post.chat_id, post.status, post.parse_mode) == ("@cmu", "pending", "HTML") and "Bat 2" in post.caption and post.photo
    kits.tour.status = "completed"
    kits.db.commit()
    assert cards.new_captain(kits.tour.id, kits.team.id, kits.men["Bat 3"].id) == 0


# ── Stats HQ and the website ─────────────────────────────────────────

@pytest.fixture
def web(kits):
    from services.stats_hub.web import create_app
    client = create_app(TOKEN).test_client()

    def ask(user, body=None, path=f"/api/me/shirts/{kits.tour.id}/{kits.team.id}"):
        head = {"Authorization": "tma " + signed(user, TOKEN)} if user else {}
        return client.get(path, headers=head) if body is None else client.post(path, headers=head, json=body)
    return ask


def test_the_owner_page(kits, web):
    assert not club.shirts(kits.db, kits.tour.id, kits.team.id) and web(kits.owner).status_code == 404
    kits.upload()
    assert club.shirts(kits.db, kits.tour.id, kits.team.id)
    assert next(t for t in web(kits.owner, path="/api/me").json["teams"] if t["id"] == kits.team.id)["shirts"] is True
    assert web(kits.owner).status_code == 200 and web(kits.rival).status_code == 403 and web(None).status_code == 403
    board = web(kits.owner, dict(player=kits.men["Bat 1"].id, number=77)).json
    assert next(p for p in board["players"] if p["name"] == "Bat 1")["number"] == 77
    refused = web(kits.owner, dict(player=kits.men["Bat 2"].id, number=77))
    assert refused.status_code == 400 and "wears 77" in refused.json["message"]
    face = web(None, path=f"/media/face/{kits.pid('Bat 1')}?t={kits.team.id}")
    alone = web(None, path=f"/media/face/{kits.pid('Bat 1')}")
    assert face.status_code == alone.status_code == 200 and face.data != alone.data
    assert web(None, path=f"/media/face/{kits.pid('Bat 2')}?t={kits.team.id}").status_code == 404
    assert web(None, path="/api/home").json["art_credit"] == "Artwork by CREX"


def test_the_number_screen(kits):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    kits.upload()
    shirts.choose(kits.db, kits.tour, kits.team, kits.men["Bat 1"].id, 77)
    kits.db.expire_all()
    data = json.dumps(dict(board=shirts.board(kits.db, kits.tour, kits.team)))
    done = subprocess.run([node, str(Path(__file__).with_name("statshub_shirts_ui_test.cjs"))], input=data, text=True, capture_output=True, timeout=20)
    assert done.returncode == 0, done.stderr


def test_the_admin_page(kits, monkeypatch):
    import admin
    import database
    monkeypatch.setattr(admin, "get_session", database.SessionLocal)
    admin.app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
    client, page = admin.app.test_client(), f"/tournaments/{kits.tour.id}/players"
    assert client.get(page).status_code == 302                                 # only for the admin
    with client.session_transaction() as login:
        login["admin"] = True
    press = lambda action, **form: client.post(page, data=dict(form, action=action), follow_redirects=True, content_type="multipart/form-data").get_data(as_text=True)
    assert "No artwork yet" in client.get(page).get_data(as_text=True)
    assert "Choose the ZIP" in press("upload")
    said = press("upload", art=(packed({f"p{kits.pid('Bat 1')}.webp": head()}), "art.zip"))
    assert "1 pictures saved." in said and "only a shirt is shown" in said and "Bat 2" in said
    assert "Drawn by us" in press("credit", credit="Drawn by us")
    assert "No team has a captain yet" in press("post_captains")
    assert "goes to the channel" in press("post_squad", team=kits.team.id)
    assert "goes to the channel" in press("post_signing", team=kits.team.id, player=kits.men["Bat 1"].id)
    assert "Choose a player of that team" in press("post_signing", team=kits.team.id, player=kits.foes["Bat 1"].id)
    assert client.get(f"{page}/{kits.team.id}.jpg").mimetype == "image/jpeg" and client.get(f"{page}/0.jpg").status_code == 404
    kits.db.expire_all()
    assert kits.db.query(TournamentChannelPost).filter_by(tournament_id=kits.tour.id, status="pending").count() == 2
    assert "1 pictures removed" in press("remove")
