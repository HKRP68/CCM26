"""Which tournaments wear the Season 7 design, and who a side is in one."""

import io
import logging
import time

from PIL import Image

from services.s7 import brand

logger = logging.getLogger(__name__)
VARIANT = 4
KEEP_SECONDS = 60
_known = {}         # tournament id -> (when to read it again, bool)


def eligible(tour):
    from services.captain_broadcast_branding import eligible as challenge
    return challenge(tour)


def enabled(tour):
    return bool(tour is not None and tour.special_graphics_enabled
                and tour.special_graphics_type == VARIANT and eligible(tour))


def uses(tournament_id, *, read=False):
    """Whether this tournament wears the design.

    Only ``read=True`` asks the database, so call that off the event loop. A
    plain call answers from the last reading.
    """
    try:
        key = int(tournament_id)
    except (TypeError, ValueError):
        return False
    now = time.monotonic()
    held = _known.get(key)
    if read and (held is None or held[0] <= now):
        from database import get_session
        from models import Tournament
        session = get_session()
        try:
            held = _known[key] = (now + KEEP_SECONDS, enabled(session.get(Tournament, key)))
        finally:
            session.close()
        if len(_known) > 200:
            for old in [k for k, v in _known.items() if v[0] <= now]:
                del _known[old]
    return bool(held and held[1])


def forget(tournament_id=None):
    """Read the setting again next time, after an admin changes it."""
    if tournament_id is None:
        _known.clear()
    else:
        _known.pop(int(tournament_id), None)


def picture(data, size=640):
    """A logo or portrait from its stored bytes, or None."""
    if not data:
        return None
    try:
        with Image.open(io.BytesIO(data)) as art:
            art = art.convert("RGBA")
        art.thumbnail((size, size), Image.Resampling.LANCZOS)
        return art
    except Exception:
        logger.warning("an S7 picture could not be read", exc_info=True)
        return None


def side(session, name, *, code=None, colour=None, logo=None, **event):
    """A side as the drawings take it.

    The 15 Season 7 franchises always wear the art supplied for the season.
    Anyone else keeps the logo and colour set on the website.
    """
    found = brand.franchise(name)
    if found:
        return found
    if session is not None:
        from services import card_identity
        colour = colour or card_identity.team_colour(session, team_name=name, **event)
        logo = logo or card_identity.team_logo_png(session, team_name=name, **event)
    return brand.side(name, code=code, colour=colour, logo=picture(logo))


def packed(art):
    """A portrait as PNG bytes that ``picture`` opens again, with the artist's name still in it."""
    from PIL.PngImagePlugin import PngInfo
    said, out = PngInfo(), io.BytesIO()
    if art.info.get("credit"):
        said.add_itxt("credit", art.info["credit"])
    art.save(out, "PNG", pnginfo=said)
    return out.getvalue()


def _trimmed(art):
    credit = art.info.get("credit")
    art = art.convert("RGBA")
    art = art.crop(art.getchannel("A").getbbox() or (0, 0, *art.size))
    art.thumbnail((900, 900), Image.Resampling.LANCZOS)
    if credit:
        art.info["credit"] = credit
    return art


def portrait(session, *, name=None, player_id=None, who=None, tournament_id=None, close=False):
    """A player's cut-out portrait, or None when they have none of their own.

    ``who``: the side they play for. When players' artwork was uploaded, one of
    the season's franchises shows its players in its jersey (``services.s7.kit``).
    ``close``: only head and collar of a drawn player, for small places.

    Several players can share a name, so without an id a photo is only used
    when just one of them has one.
    """
    if session is None or not (name or player_id):
        return None
    try:
        from sqlalchemy import func
        from models import Player
        from services.player_portrait_service import get_player_portrait, has_player_portrait
        from services.s7 import kit
        worn = dict(name=name, player_id=player_id, who=who, tournament_id=tournament_id)
        art = kit.own(session, **worn, close=close)
        if art is not None:
            return _trimmed(art)
        art = kit.picture(session, **worn)
        if art is not None:
            return _trimmed(kit.closer(art) if close else art)
        player = session.get(Player, player_id) if player_id else None
        if player is None and name:
            found = [p for p in session.query(Player).filter(func.lower(func.trim(Player.name)) == str(name).strip().lower()) if has_player_portrait(p)]
            player = found[0] if len(found) == 1 else None
        # The stand-in portrait is left out: the team's logo says more.
        art = get_player_portrait(player, include_global=False) if player is not None else None
        if art is None:
            art = kit.back(session, **worn)
        return None if art is None else _trimmed(art)
    except Exception:
        logger.warning("no S7 portrait for %s", name or player_id, exc_info=True)
        return None


def stars_without_photo(session, tour, each=12):
    """The leading batters and bowlers whose cards show the team's logo for want of a photo."""
    if not enabled(tour):
        return []
    try:
        import os
        from models import Player, TournamentPlayerStats as P
        from services import player_art
        from services.player_portrait_service import has_player_portrait
        drawn, found = player_art.index(session), {}
        for figure, unit in ((P.bat_runs, "runs"), (P.bowl_wickets, "wickets")):
            rows = (session.query(P, Player).join(Player, Player.id == P.player_id)
                    .filter(P.tournament_id == tour.id, figure > 0).order_by(figure.desc(), P.name).limit(each))
            for row, player in rows:
                star = found.setdefault(player.id, dict(id=player.id, name=row.name or player.name, team=row.team_name or "", player=player, why=[]))
                star["why"].append(f"{getattr(row, figure.key)} {unit}")
        out = []
        for star in found.values():
            player = star.pop("player")
            path = (player.image_url or "").strip()
            # A file on disk settles it; only a missing one is looked up properly.
            if drawn.find(player.id, player.name) or path and (os.path.isfile(path) or has_player_portrait(player)):
                continue
            out.append({**star, "why": ", ".join(star["why"])})
        return out
    except Exception:
        logger.warning("could not list the S7 stars without a photo", exc_info=True)
        return []
