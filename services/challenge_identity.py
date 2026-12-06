"""Centralized, strict Challenge League team-identity resolver.

The single source of truth for "which ``ChallengeTeam`` is this?" across every
system that touches Challenge Data: /cipl play, /cmulti, the bot XI builder,
scorecards, statistics, caches, saved XIs and the admin tools.

Cross-league isolation rule
---------------------------
A team is identified by its immutable ``ChallengeTeam.id``, never by its name or
short name. Team names and short names are only unique *within* a league
(``ix_challenge_team_league_name`` is ``(league_id, name)``), so the *same* name
— "Super Kings", "Strikers" — routinely exists in several leagues with entirely
different rosters, branding and overseas rules.

Every name lookup here therefore happens inside one concretely-resolved league.
When the league cannot be established, resolution returns ``None`` rather than
scanning every league for a matching name. That global, unscoped name lookup is
exactly the bug this module exists to prevent: it would hand back whichever
same-named team happened to be entered last and silently share one league's
squad, logo or stats with another.

Legacy references (a draft saved before team ids were persisted) are resolved
only through an exact, unambiguous, league-scoped name lookup — never globally.
If that cannot single out one team, the caller is expected to require the team
to be reselected.
"""

import logging
import re

logger = logging.getLogger(__name__)

# A ``#<digits>`` id token inside a canonical reference segment.
_ID_TOKEN = re.compile(r"#(\d+)")


def resolve_league(session, *, league_id=None, league_key=None):
    """Return the ``ChallengeLeague`` for ``league_id`` (authoritative) or
    ``league_key`` (short code / command / name), or ``None``.

    A concrete ``league_id`` is tried first and, when it names a real league,
    wins outright — a league pinned by id resolves even if it was deactivated
    mid-tournament, and a pinned id is never second-guessed by an ambiguous key.
    The key path defers to ``handlers.challenge._get_challenge_league_record``,
    which owns the short-code / command / duplicate-league logic.
    """
    if session is None:
        return None
    from models import ChallengeLeague
    if league_id is not None:
        try:
            league = session.get(ChallengeLeague, int(league_id))
            if league is not None:
                return league
        except Exception:
            logger.exception("challenge_identity: league id %r lookup failed", league_id)
    if not league_key:
        return None
    try:
        from handlers.challenge import _get_challenge_league_record
        return _get_challenge_league_record(session, league_key)
    except Exception:
        logger.exception("challenge_identity: league key %r lookup failed", league_key)
        return None


def team_in_league(session, team_id, league_id):
    """``True`` iff ``team_id`` names a ``ChallengeTeam`` in ``league_id``.

    Used to validate that a selected/pinned team still belongs to the league it
    was chosen from (requirement: never trust a team id across leagues). With no
    ``league_id`` to check against, any existing team id passes.
    """
    if not team_id:
        return False
    from models import ChallengeTeam
    try:
        team = session.get(ChallengeTeam, int(team_id))
    except Exception:
        logger.exception("challenge_identity: team id %r lookup failed", team_id)
        return False
    if team is None:
        return False
    if league_id is None:
        return True
    try:
        return int(team.league_id) == int(league_id)
    except (TypeError, ValueError):
        return False


def _league_scoped_team_by_name(session, team_name, league_id):
    """The one ``ChallengeTeam`` in ``league_id`` named ``team_name``, or ``None``.

    Exact match first (names are unique per league), then a single
    case/space-insensitive match as a tolerant fallback. Ambiguity (which the
    per-league unique index should make impossible) resolves to ``None`` rather
    than guessing.
    """
    from sqlalchemy import func
    from models import ChallengeTeam
    name = " ".join(str(team_name or "").split()).strip()
    if not name or league_id is None:
        return None
    base = session.query(ChallengeTeam).filter(ChallengeTeam.league_id == int(league_id))
    exact = base.filter(ChallengeTeam.name == name).first()
    if exact is not None:
        return exact
    loose = (base.filter(func.lower(func.trim(ChallengeTeam.name)) == name.lower())
             .order_by(ChallengeTeam.id).all())
    return loose[0] if len(loose) == 1 else None


def resolve_team(session, *, team_id=None, team_name=None, league_id=None,
                 league_key=None, allow_name_fallback=True):
    """Return the ``ChallengeTeam`` for this reference, strictly, or ``None``.

    Resolution order:

    1. ``team_id`` — the authoritative identity. When a league is also known
       (``league_id`` or a resolvable ``league_key``), the team *must* belong to
       it or ``None`` is returned: a team id is never honoured against the wrong
       league.
    2. league-scoped name — only when ``allow_name_fallback`` and a concrete
       league resolves. The ``(league_id, name)`` unique index makes this exact.

    A cross-league / unscoped name lookup is never performed. If no league can be
    established and no valid ``team_id`` is given, the result is ``None`` and the
    caller should treat the team as unresolved (empty roster / require
    reselection), never fall back to another league's same-named team.
    """
    if session is None:
        return None
    from models import ChallengeTeam

    resolved_league_id = league_id
    if resolved_league_id is None and league_key:
        league = resolve_league(session, league_key=league_key)
        resolved_league_id = league.id if league is not None else None

    if team_id:
        try:
            team = session.get(ChallengeTeam, int(team_id))
        except Exception:
            logger.exception("challenge_identity: team id %r lookup failed", team_id)
            team = None
        if team is None:
            return None
        # A league was expected: honour the id only if it belongs to that league.
        if resolved_league_id is not None and int(team.league_id) != int(resolved_league_id):
            logger.warning(
                "challenge_identity: team %s is in league %s, not expected league %s",
                team_id, team.league_id, resolved_league_id)
            return None
        # A league_key was given but could not be resolved to any league: we have
        # no league to validate against, but the id itself is authoritative, so
        # trust it rather than discarding a known-good team.
        return team

    if not allow_name_fallback:
        return None
    if resolved_league_id is None:
        # No league → a name is not a global identity. Refuse rather than guess.
        return None
    return _league_scoped_team_by_name(session, team_name, resolved_league_id)


def resolve_team_id(session, **kwargs):
    """``resolve_team`` returning just the id (or ``None``)."""
    team = resolve_team(session, **kwargs)
    return team.id if team is not None else None


# ──────────────────────────────────────────────────────────────────────
# Canonical reference: a human-readable address whose *ids* are the truth.
#
# Format ``<LEAGUE>#<league_id>/<TEAM>#<team_id>`` — e.g. ``IPL#7/SRH#42``.
# The ``<LEAGUE>``/``<TEAM>`` words are a label for people to read; only the
# ``#<id>`` parts are used to resolve. A renamed team keeps the same id, and two
# leagues that share the word "IPL" are still told apart by ``#7`` vs ``#9``.
# ──────────────────────────────────────────────────────────────────────

def _label(value):
    """A compact, parser-safe label: letters/digits kept, runs of anything else
    collapsed to ``_``, upper-cased. ``Sunrisers Hyderabad`` -> ``SUNRISERS_HYDERABAD``.
    Never contains ``#`` or ``/`` so it cannot break ``parse_ref``."""
    cleaned = re.sub(r"[^0-9A-Za-z]+", "_", str(value or "")).strip("_")
    return cleaned.upper()


def canonical_ref(team, league=None):
    """The canonical reference string for a ``ChallengeTeam``.

    ``IPL#7/SRH#42`` when the league is known, else ``SRH#42``. The short name
    (or full name) is only a readable label; ``#<team_id>`` is the identity.
    """
    if team is None:
        return ""
    team_id = getattr(team, "id", None)
    if not team_id:
        return ""
    league = league or getattr(team, "league", None)
    team_label = _label(getattr(team, "short_name", None) or getattr(team, "name", None))
    team_part = f"{team_label}#{team_id}" if team_label else f"#{team_id}"
    league_id = getattr(league, "id", None) or getattr(team, "league_id", None)
    if not league_id:
        return team_part
    league_label = _label(getattr(league, "short_code", None) or getattr(league, "name", None))
    league_part = f"{league_label}#{league_id}" if league_label else f"#{league_id}"
    return f"{league_part}/{team_part}"


def parse_ref(text):
    """Parse a canonical reference into ``{"league_id", "team_id"}`` ints, or
    ``None`` when no team id can be read.

    Only the ``#<digits>`` tokens (or a pure-integer segment) are read — the
    name/short-name words are ignored, so a renamed team still resolves.
    Accepted forms::

        IPL#7/SRH#42   -> {"league_id": 7,    "team_id": 42}
        SRH#42         -> {"league_id": None,  "team_id": 42}
        #42            -> {"league_id": None,  "team_id": 42}
        7/42           -> {"league_id": 7,    "team_id": 42}
        42             -> {"league_id": None,  "team_id": 42}
    """
    s = str(text or "").strip()
    if not s:
        return None

    def one_id(segment):
        if segment is None:
            return None
        segment = segment.strip()
        match = _ID_TOKEN.search(segment)
        if match:
            return int(match.group(1))
        return int(segment) if segment.isdigit() else None

    if "/" in s:
        left, right = s.split("/", 1)
    else:
        left, right = None, s
    league_id = one_id(left)
    team_id = one_id(right)
    if team_id is None:
        return None
    return {"league_id": league_id, "team_id": team_id}


def looks_like_ref(text):
    """True when ``text`` carries an explicit id token (``#`` or a ``/``).

    Lets callers keep plain-name behaviour for ordinary input and only switch to
    reference resolution for something that is clearly an address.
    """
    s = str(text or "")
    return "#" in s or "/" in s


def resolve_ref(session, text, expected_league_id=None):
    """Resolve a canonical reference to a ``ChallengeTeam`` (strictly), or ``None``.

    ``expected_league_id`` (when given) is the league the team must belong to —
    it wins over the league named in the reference, and a team in any other
    league is rejected. Otherwise the reference's own league id is used for the
    membership check.
    """
    parsed = parse_ref(text)
    if not parsed:
        return None
    league_id = expected_league_id if expected_league_id is not None else parsed.get("league_id")
    return resolve_team(session, team_id=parsed["team_id"], league_id=league_id)
