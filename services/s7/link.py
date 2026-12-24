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


def portrait(session, *, name=None, player_id=None):
    """A player's cut-out portrait, or None when they have none of their own."""
    if session is None or not (name or player_id):
        return None
    try:
        from sqlalchemy import func
        from models import Player
        from services.player_portrait_service import get_player_portrait
        player = session.get(Player, player_id) if player_id else None
        if player is None and name:
            player = session.query(Player).filter(func.lower(func.trim(Player.name)) == str(name).strip().lower()).first()
        # The stand-in portrait is left out: the team's logo says more.
        art = get_player_portrait(player, include_global=False) if player is not None else None
        if art is None:
            return None
        art = art.convert("RGBA")
        art = art.crop(art.getchannel("A").getbbox() or (0, 0, *art.size))
        art.thumbnail((900, 900), Image.Resampling.LANCZOS)
        return art
    except Exception:
        logger.warning("no S7 portrait for %s", name or player_id, exc_info=True)
        return None
