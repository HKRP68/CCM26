"""Captain Broadcast uses archived cricket data and the checked-in S6 assets."""

import io
import json
import re
import shutil
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
from PIL import Image, ImageDraw
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from werkzeug.datastructures import FileStorage, MultiDict

from services import asset_store
from services import captain_broadcast_branding as branding
from services import captain_broadcast_card as card
from services import scorecard_delivery as delivery
from services.tournament_summary_card import generate_captain_broadcast_png, preview_payload


def image_upload(fmt="PNG", size=(600, 800), colour="#70DB87"):
    image = Image.new("RGBA", size)
    draw = ImageDraw.Draw(image)
    draw.ellipse((size[0] * .35, size[1] * .13, size[0] * .65, size[1] * .49), fill=colour)
    draw.rectangle((size[0] * .18, size[1] * .42, size[0] * .82, size[1] * .87), fill=colour)
    blob = io.BytesIO()
    image.save(blob, format=fmt)
    blob.seek(0)
    return FileStorage(blob, filename=f"portrait.{fmt.lower()}")


@pytest.fixture()
def event(tmp_path, monkeypatch):
    from database import Base
    from models import (ChallengeLeague, ChallengeMode, ChallengePlayer, ChallengeTeam,
                        Match, Tournament, TournamentMatch, TournamentTeam, User)
    import database
    from services import card_identity

    engine = create_engine(f"sqlite:///{tmp_path / 'broadcast.db'}")
    Base.metadata.create_all(engine)
    make_session = sessionmaker(bind=engine)
    monkeypatch.setattr(database, "get_session", make_session)
    monkeypatch.setattr(card_identity, "open_session", make_session)
    monkeypatch.setattr(asset_store, "PROJECT_ROOT", str(tmp_path))
    with make_session() as db:
        mode = ChallengeMode(name="Broadcast")
        db.add(mode)
        db.flush()
        league = ChallengeLeague(mode_id=mode.id, name="CMU Champions League")
        db.add(league)
        db.flush()
        teams = [ChallengeTeam(league_id=league.id, name=name, short_name=code,
                               primary_color="#650f30", secondary_color=secondary)
                 for name, code, secondary in (("Vindhya Imperials", "VIM", "#fdc420"),
                                                ("Prayagraj Archers", "PRA", "#73dcff"))]
        tournament = Tournament(league_id=league.id, name=league.name, kind="challenge",
                                special_graphics_enabled=True, special_graphics_type=3, season_number=6)
        db.add_all([tournament, *teams])
        db.flush()
        players = [ChallengePlayer(team_id=team.id, name=f"Captain {team.short_name}") for team in teams]
        players.append(ChallengePlayer(team_id=teams[0].id, name="Second captain"))
        entries = [TournamentTeam(tournament_id=tournament.id, challenge_team_id=team.id, name=team.name)
                   for team in teams]
        users = [User(telegram_id=101), User(telegram_id=102)]
        db.add_all([*players, *entries, *users])
        db.flush()
        match = Match(user1_id=users[0].id, user2_id=users[1].id,
                      tournament_id=tournament.id, tournament_season_number=6)
        db.add(match)
        db.flush()
        fixture = TournamentMatch(tournament_id=tournament.id, match_id=match.id,
                                  team1_id=entries[0].id, team2_id=entries[1].id,
                                  match_no=37, stage="final", venue="CMU Arena", season_number=6)
        db.add(fixture)
        db.commit()
        yield db, tournament, teams, players, match, fixture
    engine.dispose()


def payload_for(event):
    _, tournament, teams, _, match, _ = event
    values = preview_payload(teams, season_number=match.tournament_season_number)
    return dict(values, tournament_id=tournament.id, match_no=match.id,
                inn1_challenge_team_id=teams[0].id, inn2_challenge_team_id=teams[1].id)


def bind(source):
    return json.loads(re.search(r'id="broadcast-data">(.*?)</script>', source, re.S)[1])


def save(db, team, action, attrs, files=None):
    form = MultiDict({"action": action, **attrs})
    branding.save_branding(db, team, form, files or {})
    db.commit()


@pytest.mark.parametrize("fmt", ["PNG", "WEBP"])
def test_validated_upload_is_trimmed_and_restored_from_durable_storage(event, fmt):
    from models import StoredAsset

    db, tournament, teams, players, *_ = event
    team, player = teams[0], players[0]
    save(db, team, "save_broadcast_headers", {"artwork_preset": "VIM"},
         {"home": image_upload(fmt)})
    save(db, team, "save_broadcast_portrait",
         {"portrait_player_id": player.id, "zoom": "155", "pan": "-80", "lift": "80"},
         {"portrait": image_upload(fmt)})
    data = branding.read_branding(team)
    saved = data["portraits"][str(player.id)]
    assert (saved["zoom"], saved["pan"], saved["lift"]) == (150, -60, 80)
    assert 375 <= saved["width"] < 400
    assert 590 <= saved["height"] < 610
    assert 180 <= saved["anchor"] <= 205
    assert db.query(StoredAsset).count() == 2

    local = Path(asset_store.absolute_path(saved["key"]))
    assert not local.exists()
    blob = branding.read_asset(db, saved["key"])
    assert local.read_bytes() == blob
    with Image.open(io.BytesIO(blob)) as output:
        assert output.size == (saved["width"], saved["height"])
        assert output.format == "WEBP"
    local.unlink()
    assert branding.read_asset(db, saved["key"]) == blob

    values = payload_for(event)
    values["inn1_captain"] = card.captain_identity(player)
    shot = card.snapshot(db, tournament, values)
    view = card.view_data(db, values, shot)
    assert view["sides"][0]["captain"]["photo"]
    assert view["sides"][0]["custom"]["home"]
    assert view["sides"][0]["alternate"]
    assert view["sides"][1]["logo"] is None
    assert view["sides"][1]["captain"]["photo"] is None

    save(db, team, "save_broadcast_headers", {"remove_home": "on"})
    assert not branding.read_branding(team).get("home")
    assert card.view_data(db, values, shot)["sides"][0]["home"] == view["sides"][0]["home"]


def test_rejects_bad_image_and_cross_franchise_assignment(event, monkeypatch):
    db, _, teams, players, *_ = event
    with pytest.raises(ValueError, match="32"):
        branding.process_upload(image_upload(size=(15, 42)))
    with pytest.raises(ValueError, match="4096"):
        branding.process_upload(image_upload(size=(4097, 42)))
    with pytest.raises(ValueError, match="read"):
        branding.process_upload(FileStorage(io.BytesIO(b"not an image"), filename="fake.png"))
    with pytest.raises(ValueError, match="single-frame"):
        branding.process_upload(image_upload("GIF"))
    with pytest.raises(ValueError, match="on this franchise"):
        save(db, teams[0], "save_broadcast_portrait", {"portrait_player_id": players[1].id},
             {"portrait": image_upload()})
    monkeypatch.setattr(branding, "MAX_UPLOAD", 1024)
    with pytest.raises(ValueError, match="up to 5 MB"):
        branding.process_upload(image_upload())


def test_capture_captain_changes_by_stable_roster_identity(event):
    db, tour, teams, players, *_ = event
    first, opponent, replacement = players
    team = teams[0]
    xi = [{"roster_id": p.id, "name": p.name} for p in (first, replacement)]
    save(db, team, "save_broadcast_captain", {"broadcast_captain_id": first.id})
    save(db, team, "save_broadcast_portrait", {"portrait_player_id": first.id}, {"portrait": image_upload()})
    before = card.playing_captains(tour.id, [(team.id, xi), (teams[1].id, [])])
    assert before["inn1_captain"]["player_id"] == first.id
    assert before["inn2_captain"] is None
    values = {**payload_for(event), **before}
    old_snapshot = card.snapshot(db, tour, values)

    save(db, team, "save_broadcast_captain", {"broadcast_captain_id": replacement.id})
    team.name = "Renamed franchise"
    db.commit()
    after = card.playing_captains(tour.id, [(team.id, xi)])
    assert after["inn1_captain"]["player_id"] == replacement.id
    assert card.snapshot(db, tour, {**values, **after})["sides"][0]["portrait"] is None
    assert card.snapshot(db, tour, {
        **values, "inn1_captain": card.captain_identity(opponent),
    })["sides"][0]["captain"] == {}
    assert card.snapshot(db, tour, {
        **values, "inn1_captain": {**before["inn1_captain"], "player_revision": "new assignment"},
    })["sides"][0]["portrait"] is None
    marked = [{**xi[0], "is_captain": True}, xi[1]]
    assert card.playing_captains(tour.id, [(team.id, marked)])["inn1_captain"]["player_id"] == first.id
    assert card.playing_captains(tour.id, [(team.id, xi[:1])])["inn1_captain"] is None
    assert card.view_data(db, values, old_snapshot)["sides"][0]["captain"]["photo"]

    # A recycled roster ID must not inherit the previous assignment's photo.
    first.created_at += timedelta(seconds=1)
    db.commit()
    with pytest.raises(ValueError, match="Upload a portrait"):
        save(db, team, "save_broadcast_portrait", {"portrait_player_id": first.id, "zoom": "130"})


@pytest.mark.parametrize("bot", [False, True])
def test_cipl_tournament_summary_dispatch_for_humans_and_ai(event, bot):
    from handlers.cipl_play import _build_cipl_summary_image

    _, tour, teams, _, match, fixture = event
    state = {
        "innings": 2, "current_over": 19, "current_ball": 4,
        "overs": 20, "match_id": match.id, "reserved_fixture_id": fixture.id,
        "bat_team_id": 2, "bowl_team_id": 1, "bat_team_name": teams[1].name,
        "bowl_team_name": teams[0].name, "inn1_bat_team": teams[0].name,
        "total_runs": 175, "total_wickets": 6, "inn1_runs": 174,
        "inn1_wickets": 8, "inn1_overs": "20.0",
    }
    if bot:
        state.update(is_bot_match=True, bot_user_id=2,
                     broadcast_event={"broadcast_tournament_id": tour.id,
                                      "broadcast_team_ids": [team.id for team in teams],
                                      "fixture_id": fixture.id})
    else:
        state.update(tournament_id=tour.id,
                     tournament_team_by_user={1: teams[0].id, 2: teams[1].id})
    result = {"tie": False, "winner": teams[1].name, "margin_type": "wickets", "margin": 4}
    with patch("services.tournament_summary_card.generate_captain_broadcast_png", return_value=b"S6") as png:
        assert _build_cipl_summary_image(state, result) == b"S6"
    view = bind(png.call_args.args[0])
    assert view["match"] == 37
    assert view["stage"] == "Final"
    assert view["venue"] == "CMU Arena"
    assert view["innings"][1]["runs"] == "175"
    assert view["sides"][1]["name"].endswith("(Bot)") is bot
    assert state["_summary_payload"]["broadcast_snapshot"]["season"] == 6

    state.pop("broadcast_event", None)
    state.pop("tournament_id", None)
    with patch("services.tournament_summary_card.generate_captain_broadcast_png") as png:
        with patch("services.match_summary_card.generate_match_summary", return_value=b"standard"):
            assert _build_cipl_summary_image(state, result) == b"standard"
        png.assert_not_called()


def test_fallback_is_the_supported_renderer_when_chromium_fails(event, caplog):
    with patch("services.tournament_summary_card.generate_captain_broadcast_png", side_effect=RuntimeError("crashed")):
        with patch("services.match_summary_card.generate_match_summary", return_value=b"fallback") as fallback:
            assert delivery.render_card(delivery.CARD_SUMMARY, payload_for(event)) == b"fallback"
    assert fallback.called
    assert "Captain Broadcast render failed" in caplog.text


def test_season_result_and_branding_archive_cache(event):
    from models import MatchScorecardImage

    db, tour, teams, _, match, _ = event
    values = payload_for(event)
    values.update(winner_name="Match Tied", win_margin_text="Match Tied")
    with patch("services.tournament_summary_card.generate_captain_broadcast_png", return_value=b"S6") as png:
        delivery.render_card(delivery.CARD_SUMMARY, values, capture_broadcast=True)
    view = bind(png.call_args.args[0])
    assert view["isS6"]
    assert view["art"]["finalMark"].startswith("data:image/png")
    assert view["winner"] is None and view["margin"] == "Match Tied"
    high, low = [s["primary"] for s in view["sides"]]
    assert high == low and view["modes"] != ["home", "home"]

    row = MatchScorecardImage(match_id=match.id, innings=0, card_type="summary",
                              payload_json=json.dumps(values), file_id="cached", delivered=True)
    db.add(row)
    db.commit()
    delivery.invalidate_challenge_broadcast_cache(db, tour.league_id)
    db.commit()
    db.refresh(row)
    assert row.file_id == "cached"
    # Explicit design selection invalidates cached pixels, with the original
    # season and colours still available to the decoder.
    delivery.invalidate_tournament_summary_cache(db, tour.id)
    tour.season_number = 7
    teams[0].primary_color = "#343434"
    db.commit()
    db.refresh(row)
    assert row.file_id is None and row.delivered
    replay = delivery.load_cards(match.id, db)[0]["payload"]
    with patch("services.tournament_summary_card.generate_captain_broadcast_png", return_value=b"old") as png:
        assert delivery.render_card(delivery.CARD_SUMMARY, replay) == b"old"
    assert bind(png.call_args.args[0])["season"] == 6
    assert bind(png.call_args.args[0])["sides"][0]["primary"] == high

    del values["broadcast_snapshot"]
    values.update(winner_name=teams[0].name, win_margin_text="won the Super Over", season_number=7)
    shot = card.snapshot(db, tour, values)
    view = card.view_data(db, values, shot)
    assert not view["isS6"] and view["season"] == 7
    assert "mark" not in view["art"]
    assert view["winner"] == teams[0].name
    assert view["margin"] == "won the Super Over"

    # Pre-tournament-linked archive payloads can recover their event and team
    # ids from a completed fixture without rewriting their stored statistics.
    for key in ["tournament_id", "inn1_challenge_team_id", "inn2_challenge_team_id", "season_number"]:
        del values[key]
    old = json.dumps(values)
    row.payload_json = old
    row.file_id = "legacy-cache"
    db.commit()
    delivery.invalidate_challenge_broadcast_cache(db, tour.league_id)
    db.commit()
    replay = delivery.load_cards(match.id, db)[0]["payload"]
    assert replay["tournament_id"] == tour.id
    assert replay["broadcast_match_id"] == match.id
    assert replay["season_number"] == 6
    assert db.get(MatchScorecardImage, row.id).payload_json == old
    assert card.snapshot(db, tour, replay)["sides"][0]["team_id"] == teams[0].id


@pytest.mark.skipif(shutil.which("chromium") is None, reason="Requires Chromium")
def test_png_dimensions_four_player_tables_dual_badges_and_escaped_values(event):
    from playwright.sync_api import sync_playwright

    db, tour, teams, players, *_ = event
    save(db, teams[0], "save_broadcast_portrait",
         {"portrait_player_id": players[0].id, "zoom": "150", "pan": "-60", "lift": "-100"},
         {"portrait": image_upload()})
    values = payload_for(event)
    hostile = "</script><script>window.injected=true</script>"
    long_name = "Atlético Kolkata Thunderbolts Metropolitan Cricket Club"
    values.update(inn1_team=long_name, potm_name=hostile, potm_team=long_name,
                  potm_roster_id=players[0].id, potm_stats="102* (41) | 5/20 (4.0)",
                  inn1_captain=card.captain_identity(players[0]))
    rows = values["top_per_team"]
    rows["inn1"]["batters"][0].update(name=hostile, roster_id=players[0].id, impact=True,
                                     runs=102, balls=41, out=False)
    rows["inn2"]["bowlers"][0].update(name=hostile, roster_id=players[0].id, impact=True,
                                      wickets=5, runs=20)
    rows["inn1"]["batters"].append({"name": "Fifth batter", "runs": 1})
    source = card.build_html(card.view_data(db, values, card.snapshot(db, tour, values)))
    assert hostile not in source
    with Image.open(io.BytesIO(generate_captain_broadcast_png(source))) as image:
        assert image.size == (1536, 864)
    with sync_playwright() as playwright:
        chrome = playwright.chromium.launch(executable_path=shutil.which("chromium"), args=["--no-sandbox"])
        try:
            page = chrome.new_page(viewport={"width": 1536, "height": 864}, offline=True)
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.set_content(source)
            svg = page.locator("#broadcast svg")
            assert "CLAIM THE CROWN." in svg.text_content()
            assert long_name.upper() in svg.text_content()
            assert "FIFTH BATTER" not in svg.text_content()
            assert svg.get_by_text("IMPACT", exact=True).count() == 3
            assert svg.get_by_text("POTM", exact=True).count() == 2
            assert svg.get_by_text("102* (41)", exact=True).count() == 1
            assert svg.get_by_text("5W", exact=True).count() == 1
            assert svg.get_by_text("100", exact=True).count() == 1
            assert page.evaluate("window.injected") is None
            assert not errors

            for start in (203, 463):
                for y in range(start, start + 160, 40):
                    assert svg.locator(f'rect[y="{y}"][width="518"]').count() == 2
            badges = svg.get_by_text("IMPACT", exact=True).all()
            assert all(badge.bounding_box()["width"] <= 72 for badge in badges)
            face = svg.locator('g[clip-path="url(#capA)"] image').last
            assert float(face.get_attribute("y")) >= 135
            assert float(face.get_attribute("height")) > 500
            assert face.get_attribute("preserveAspectRatio") == "xMidYMid meet"
        finally:
            chrome.close()


def test_v4_season_artwork_register_and_both_colourways():
    from services.captain_broadcast_artwork import MOTIFS, render_artwork

    presets = branding.presets()
    assert len(presets) == 15
    assert "QTF" not in presets
    assert presets["HYL"]["name"] == "HYDERABAD LIONS"
    assert presets["HYL"]["primary"] == "#142B49"
    assert presets["HYL"]["secondary"] == "#D4B36A"
    assert presets["HYD"]["name"] == "HASTINAPUR YODHA"
    assert set(presets) == set(MOTIFS)
    assets = set()
    for code, p in presets.items():
        for mode in branding.HEADER_MODES:
            blob = render_artwork(code, mode, p["primary"], p["secondary"],
                                  p["accent"], p["highlight"])
            assert blob not in assets
            assets.add(blob)
            with Image.open(io.BytesIO(blob)) as img:
                assert img.format == "WEBP" and img.size == (1200, 480)


def test_v4_hyderabad_legacy_alias_custom_colours_and_replay(event):
    from types import SimpleNamespace

    db, _, teams, *_ = event
    team = SimpleNamespace(id=teams[0].id, name="Hyderabad Lion's", short_name="QTF",
                           primary_color="#C6D957", secondary_color="#27350C",
                           logo_url=None, broadcast_branding_json='{"preset":"QTF"}')
    side = card._side_snapshot(team, None, None, 1, 6)
    assert (side["preset"], side["code"], side["artwork_revision"]) == ("HYL", "HYL", 4)
    assert (side["primary"], side["secondary"]) == ("#142B49", "#D4B36A")
    view = card._side_view(db, side, team.name, None)
    assert view["home"] != view["alternate"]
    assert view["home"].startswith("data:image/webp")
    old = dict(side, preset="QTF", code="QTF", primary="#C6D957", secondary="#27350C")
    old.pop("artwork_revision")
    assert card._side_view(db, old, "Qualified Team", None)["home"] == branding.bundled("qtf-home.webp")

    team.broadcast_branding_json = "{}"
    assert branding.resolve_preset(team, None, {}) == "HYL"
    assert branding.resolve_preset(team, None, {"preset": ""}) is None
    team.primary_color = "#123456"
    assert card._side_snapshot(team, None, None, 1, 6)["primary"] == "#123456"
    assert card._side_snapshot(team, None, None, 1, 7)["preset"] is None




def test_branding_preview_header_tracks_live_colours_and_preset(event):
    """The team branding preview must recolour the Season 6 header to the live
    colours and chosen preset — never a stale colourway or a static bundled file.
    Regression for the preview showing the wrong colour on a team/colour change."""
    db, _, teams, _, *_ = event
    team = teams[0]
    preset = branding.resolve_preset(team, None, {})  # "VIM" by franchise name
    assert preset == "VIM"

    view = card.preview_view(db, [team, None], [None, None], tournament=team.name,
                             season=branding.SEASON, headers=["home", "home"], poses={1: {}})
    side = view["sides"][0]
    snapshot_home = side["home"]
    assert snapshot_home == branding.season_artwork(preset, "home", side["primary"], side["secondary"])

    # The user edits the franchise colours; the handler overrides the side colours.
    side["primary"], side["secondary"] = "#112233", "#AABBCC"
    uri, custom = card.preview_header(side, "home", preset, remove=False)
    assert custom is False
    # Artwork now follows the NEW colours, no longer the stale snapshot colourway,
    # and is the dynamic season artwork rather than the static bundled webp.
    assert uri == branding.season_artwork("VIM", "home", "#112233", "#AABBCC")
    assert uri != snapshot_home
    assert uri != branding.bundled("vim-home.webp")

    # "Team colours only" (no preset) clears the header artwork.
    assert card.preview_header(side, "home", None, remove=False) == (None, False)

    # A saved custom upload is preserved as-is unless it is being removed.
    side["custom"]["home"] = True
    side["home"] = "data:image/webp;base64,QUJD"
    assert card.preview_header(side, "home", preset, remove=False) == (side["home"], True)
    kept = card.preview_header(side, "home", preset, remove=True)[0]
    assert kept == branding.season_artwork("VIM", "home", side["primary"], side["secondary"])

