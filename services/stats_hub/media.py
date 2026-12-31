"""Pictures for the stats bot: crests, portraits, cards and match graphics.

Nothing is fetched from Telegram here. A picture is drawn from artwork already
on disk or in the database, two at a time at most, and kept in a small cache.
``Busy`` tells the web layer to ask the browser to try again shortly.
"""
from collections import OrderedDict
import io
import json
import logging
from pathlib import Path
import threading
import time

from services.stats_hub import book as B

logger = logging.getLogger(__name__)

_LOCK = threading.Lock()
_CACHE = OrderedDict()
_SLOTS = threading.BoundedSemaphore(2)
MAX_BYTES = 24 * 1024 * 1024
KEEP = 1800  # seconds: a new badge or photo shows within half an hour
_held = 0


class Busy(Exception):
    """Both drawing slots are taken."""


def _size(entry):
    return len(entry[0][0]) if entry and entry[0] else 0


def _keep(key, value):
    global _held
    size = len(value[0]) if value else 0
    with _LOCK:
        old = _CACHE.pop(key, None)
        _held -= _size(old)
        _CACHE[key] = (value, time.monotonic())
        _held += size
        while _CACHE and (_held > MAX_BYTES or len(_CACHE) > 1500):
            _, dropped = _CACHE.popitem(last=False)
            _held -= _size(dropped)
    return value


def _cached(key, build):
    with _LOCK:
        held = _CACHE.get(key)
        if held and time.monotonic() - held[1] < KEEP:
            _CACHE.move_to_end(key)
            return held[0]
    if not _SLOTS.acquire(timeout=6):
        raise Busy
    try:
        from services.tg_storage_service import local_assets_only
        with local_assets_only():
            value = build()
    except Exception:
        # A picture is optional; the page shows initials instead.
        logger.warning("could not prepare picture %s", key, exc_info=True)
        return None
    finally:
        _SLOTS.release()
    return _keep(key, value)


def clear():
    global _held
    with _LOCK:
        _CACHE.clear()
        _held = 0


def warm():
    """Copy uploaded artwork this container lacks from the database to its disk.

    The main bot does the same when it starts. One file at a time, so a small
    host never holds them all; news pictures are read from the database anyway.
    """
    from services import asset_store
    from services.tg_storage_service import local_assets_only
    with local_assets_only():
        keys = [key for key in asset_store.list_keys() if not key.startswith(("data/news", "data/player_art/"))]
        return sum(not Path(asset_store.absolute_path(key)).is_file() and asset_store.ensure(asset_store.absolute_path(key)) for key in keys)


def _webp(image, size):
    image = image.convert("RGBA")
    image.thumbnail(size)
    out = io.BytesIO()
    image.save(out, format="WEBP", quality=86, method=4)
    return out.getvalue(), "image/webp"


def _open(data):
    from PIL import Image
    return Image.open(io.BytesIO(data))


def sniff(data):
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    return "image/png"


# ── Single pictures ──────────────────────────────────────────────────

def team_logo(session, team_id):
    from models import TournamentTeam
    team = session.get(TournamentTeam, team_id)
    if team is None or B.visible(session, team.tournament_id) is None:
        return None

    def build():
        from services.card_identity import team_logo_png
        art = team_logo_png(session, tournament_team_id=team.id, tournament_id=team.tournament_id, team_name=team.name)
        if not art:
            from services.s7 import brand
            art = brand.logo_bytes(team.name)
        return _webp(_open(art), (256, 256)) if art else None
    return _cached(("team", team.id, team.logo_url), build)


def face(session, player_id, team_id=None):
    """A square-ish portrait, or ``None`` when the player has no photo.

    A drawn head (``services.player_art``) comes first, in the jersey of the
    tournament team ``team_id`` when that is one of the season's franchises.
    """
    from models import Player, TournamentTeam
    from services import player_art, shirts
    from services.s7 import brand, kit, link
    player = session.get(Player, player_id)
    if player is None:
        return None
    art = player_art.index(session)
    drawn = art.find(player.id, player.name)
    if drawn or player.id in art.own_ids:
        team = session.get(TournamentTeam, team_id) if team_id else None
        tour = B.visible(session, team.tournament_id) if team is not None else None
        who = brand.franchise(team.name) if tour is not None and link.enabled(tour) else None
        number = shirts.number(session, tour.id, team.name, player.id, player.name) if who else None
        mine = art.own_of(tour.id, who.name, player.id, player.name) if who else None
        if mine:
            def chosen():
                made = kit.own(session, name=player.name, player_id=player.id, who=who, tournament_id=tour.id, close=True)
                return made and _webp(made, (240, 240))
            return _cached(("own", mine.id, mine.kind, who.key, number), chosen)
    if drawn:

        def dressed():
            head = player_art.head(session, drawn)
            if head is None:
                return None
            made = kit.wear(who, head, number) if who else kit.head_only(head)
            return _webp(made.crop(kit.CLOSE), (240, 240))
        return _cached(("drawn", drawn, art.ids[drawn], who.key if who else None, number), dressed)

    def build():
        from services.player_portrait_service import get_player_portrait
        portrait = get_player_portrait(player, include_global=False)
        if portrait is None:
            return None
        box = portrait.getchannel("A").getbbox()
        if box:
            portrait = portrait.crop(box)
        # Heads sit at the top of a portrait: keep a square from there.
        side = min(portrait.size)
        left = (portrait.width - side) // 2
        return _webp(portrait.crop((left, 0, left + side, side)), (240, 240))
    return _cached(("face", player.id, player.image_url), build)


def player_card(session, player_id):
    from models import Player
    player = session.get(Player, player_id)
    if player is None:
        return None

    def build():
        from services.card_generator import generate_card
        art = generate_card(player)
        return _webp(_open(art), (900, 900)) if art else None
    return _cached(("card", player.id, player.rating, player.image_url), build)


def news_image(session, article_id):
    from models import NewsArticle
    from services.news_service import image_bytes
    article = session.query(NewsArticle).filter_by(id=article_id, status="published").first()
    if article is None:
        return None
    data, kind = image_bytes(session, article)
    return (data, kind) if data else None


# ── Match graphics ───────────────────────────────────────────────────

CARD_LABEL = {"summary": "Match summary", "batting": "Batting", "bowling": "Bowling"}


def _public_match(session, match_id):
    from models import Match
    match = session.get(Match, match_id) if match_id else None
    if match is None or not match.tournament_id or B.visible(session, match.tournament_id) is None:
        return None
    return match


def match_cards(session, match_id):
    """The scorecard pictures a match has, without drawing any."""
    from models import MatchScorecardImage as I
    if _public_match(session, match_id) is None:
        return []
    rows = (session.query(I.id, I.card_type, I.innings).filter(I.match_id == match_id)
            .order_by(I.card_type != "summary", I.sort_order, I.id))
    return [dict(id=r.id, kind=r.card_type, url=f"/media/scorecard/{r.id}",
                 label=CARD_LABEL.get(r.card_type, "Scorecard") + (f" · innings {r.innings}" if r.innings else ""))
            for r in rows]


def scorecard(session, card_id):
    from models import MatchScorecardImage
    row = session.get(MatchScorecardImage, card_id)
    if row is None or _public_match(session, row.match_id) is None:
        return None

    def build():
        from services import scorecard_delivery as SD
        payload = json.loads(row.payload_json or "{}")
        if row.card_type == SD.CARD_SUMMARY:
            SD._restore_summary_season(session, row.match_id, payload)
        art = SD.render_card(row.card_type, payload)
        return _webp(_open(art), (1400, 1800)) if art else None
    return _cached(("scorecard", row.id, row.updated_at), build)


def post(session, post_id):
    """A graphic the tournament has already published to its channel."""
    from models import TournamentChannelPost
    row = session.get(TournamentChannelPost, post_id)
    if row is None or row.status != "sent" or not row.photo or B.visible(session, row.tournament_id) is None:
        return None
    return row.photo, sniff(row.photo)


def team_photo(session, tournament_id):
    """The Team of the Tournament drawn as cards, once eleven are known."""
    tour = B.visible(session, tournament_id)
    if tour is None:
        return None
    mark = B.signature(session, tour)

    def build():
        from services import team_of_tournament as TT
        art = TT.render_image(tour, TT.pick_xi(session, tour.id))
        return _webp(_open(art), (1400, 1800)) if art else None
    return _cached(("xi", tour.id, hash(mark)), build)


# ── The Media tab ────────────────────────────────────────────────────

#: The graphics anyone can save from the Mini App, and the bot card behind each.
BOARDS = {"poster": ("Season poster", "poster", ""), "table": ("Points table", "table", ""), "form": ("Players in form", "form", ""),
          "runs": ("Most runs", "leaders", "runs"), "wickets": ("Most wickets", "leaders", "wickets"), "mvp": ("MVP points", "leaders", "mvp"),
          "sixes": ("Most sixes", "leaders", "sixes"), "results": ("Latest results", "results", ""), "fixtures": ("Still to play", "fixtures", ""),
          "phases": ("Phase by phase", "phases", ""), "alltime": ("All-time records", "alltime", "")}


def board(session, tournament_id, name):
    """A drawn table or list, the same picture the bot sends."""
    tour = B.visible(session, tournament_id)
    if tour is None or name not in BOARDS:
        return None
    from handlers.stats_bot import CARDS
    from services.stats_hub import graphics
    _label, card, words = BOARDS[name]
    blocks = CARDS[card](session, tour, words).picture()
    if not blocks:
        return None
    # ``graphics`` draws one at a time by itself, and its crests need the slots.
    drawn = graphics.picture(session, blocks, tour.id)
    return (drawn, "image/jpeg") if drawn else None


def gallery(session, tour):
    from models import MatchScorecardImage as I, TournamentChannelPost as C, TournamentTeam
    from services import team_of_tournament as TT
    from services.stats_hub import dbcache, views
    book = B.read(session, tour)
    dbcache.keep(session, *session.query(TournamentTeam).filter_by(tournament_id=tour.id))
    played = [m for m in reversed(book.matches) if m.match_id]
    cards = {}
    if played:
        for row in (session.query(I.id, I.match_id, I.card_type, I.innings)
                    .filter(I.match_id.in_([m.match_id for m in played])).order_by(I.sort_order, I.id)):
            held = cards.setdefault(row.match_id, dict(cover=None, count=0))
            held["count"] += 1
            if held["cover"] is None or row.card_type == "summary":
                held["cover"] = f"/media/scorecard/{row.id}"
    posts, seen = [], set()
    for row in (session.query(C.id, C.event_key, C.kind, C.caption, C.sent_at)
                .filter(C.tournament_id == tour.id, C.status == "sent").order_by(C.sent_at.desc(), C.id.desc()).limit(120)):
        if row.event_key in seen:
            continue
        seen.add(row.event_key)
        posts.append(dict(id=row.id, url=f"/media/post/{row.id}", kind=row.kind, caption=plain(row.caption),
                          date=row.sent_at.isoformat() if row.sent_at else None))
    from services.player_art import with_face
    xi, faced = [], with_face(session)
    for pick in TT.pick_xi(session, tour.id):
        key = B.player_key(vars(pick.row))
        known = book.players.get(key, {})
        xi.append(dict(key=key, name=pick.row.name, team=pick.row.team_name, tid=known.get("tid"), role=pick.role,
                       captain=pick.captain, pts=pick.row.points, r=pick.row.bat_runs, w=pick.row.bowl_wickets,
                       pid=getattr(pick.player, "id", None), face=pick.player is not None and faced(pick.player.id, pick.player.name, pick.player.image_url)))
    stars = sorted((p for p in book.players.values() if p.get("pid")), key=lambda p: -p["mvp"])[:12]
    ready = [k for k in BOARDS if (k != "fixtures" or tour.status != "completed") and (k != "phases" or any(m.balls for m in book.matches))]
    return dict(
        boards=[dict(key=k, label=BOARDS[k][0], url=f"/media/board/{tour.id}/{k}.jpg") for k in ready] if book.matches else [],
        news=views.news(session, 20),
        matches=[dict(views._result(m), **cards[m.match_id]) for m in played if m.match_id in cards][:60],
        posts=posts[:60], xi=xi, honours=views.honours(session, tour),
        cards=[dict(key=p["key"], name=p["name"], team=p["team"], url=f"/media/card/{p['pid']}") for p in stars],
        logos=[views._side(t) for t in book.teams.values()])


def plain(text):
    import html
    import re
    return html.unescape(re.sub(r"<[^>]+>", "", str(text or ""))).strip()[:400]
