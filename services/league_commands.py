"""The Challenge League commands that are live right now, for command lists.

Leagues are added on the Challenge Data page (``/cipl27``, ``/csa20``, …), so
no hard-coded list can name them. The slash menu (``bot.register_bot_menu``)
and ``/commands`` both read them from here. What a command *does* is still
decided by ``handlers.challenge``; this module only says what to advertise.
"""

import logging
import re

logger = logging.getLogger(__name__)

# These answer even when no league row exists for them. /cispl is left out: it
# is a mode of its own and is listed as one.
BUILT_IN = (("cipl", "IPL"), ("cbbl", "BBL"), ("cint", "International"))

# What Telegram accepts as a menu command.
_MENU_NAME = re.compile(r"[a-z0-9_]{1,32}\Z")


def _key(value):
    return re.sub(r"[^a-z0-9]", "", (value or "").lower())


def _command_for(league):
    """The league's own command, or the automatic ``c<short code>``."""
    own = (league.command or "").strip().lower().lstrip("/").split("@", 1)[0]
    if _MENU_NAME.match(own):
        return own
    key = _key(league.short_code or league.name)
    return f"c{key}" if key and len(key) < 32 else None


def live_league_commands():
    """``[(command, league name)]`` for every active league, in admin order.

    Never raises: a command list must still open when the database does not, so
    a failed read falls back to the built-in leagues.
    """
    session = None
    try:
        from database import get_session
        from models import ChallengeLeague
        session = get_session()
        rows = (session.query(ChallengeLeague)
                .order_by(ChallengeLeague.sort_order, ChallengeLeague.id).all())
        found, known = {}, set()
        for league in rows:
            command = _command_for(league)
            # An inactive league counts as known, so a built-in the admin has
            # switched off is not advertised again below.
            known.update({command, f"c{_key(league.short_code or league.name)}"})
            if command and league.is_active and command != "cispl":
                found.setdefault(command, (league.name or command).strip())
        for command, name in BUILT_IN:
            if command not in known:
                found.setdefault(command, name)
        return list(found.items())
    except Exception:
        logger.exception("Could not load league commands; listing the built-ins")
        return list(BUILT_IN)
    finally:
        if session is not None:
            session.close()
