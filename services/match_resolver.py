"""The universal match resolver — which match is a command talking about?

CCM26 keeps an in-progress match in one of three places, and until this module
every command could only see the first:

  ``match``        ``models.Match`` + ``services/match_state_store`` (the JSON
                   ``match_state`` row, the per-ctx ``ms_<id>`` copy and
                   ``get_match_lock``). Ordinary /cipl, /ciplbot, /letsplay.
  ``event``        ``models_events.StudioGame.state`` — a legacy Live Event
                   campaign, Cricket Moments, Boss Battles.
  ``competition``  ``models_events.StudioFixture.state`` — a Live Event
                   tournament, Solo *and* Multiplayer.

The three carry the *same* inner state dict: ``event_studio_cricket.build_state``
delegates to ``cipl_match.build_cipl_state``, so a Live Event checkpoint has
``state["mode"] == "cipl_approach"`` and satisfies ``cipl_play.is_cipl_state``.
What differs is where the state lives and what guards a write to it — a ``rev``
plus an asyncio lock for ``match``, a ``version`` integer plus
``studio.lock`` SELECT-FOR-UPDATE for the two Live Event containers.

``MatchRef`` names a match across all three and says which of those two
concurrency models applies. It does NOT unify them.

Two rules this module lives by:

* **It never writes.** Every mutation stays where it already is —
  ``event_studio_play.submit_pick`` / ``use_impact`` / ``change_batting`` /
  ``set_play_state`` / ``abandon``, the single ``event_studio_competition.action``
  entry point, or ``match_state_store``. Those own the locks and the version
  compare-and-swap, so routing through them is what keeps a Live Event fixture
  from growing a duplicate checkpoint or a duplicate result.
* **A Live Event state never enters the ``ms_*`` world.** ``ctx.bot_data["ms_<id>"]``
  and ``match_state_store`` are keyed on ``Match.id``; a ``StudioFixture.id``
  would collide with an unrelated ordinary match. ``MatchRef.state`` is a
  read-only snapshot for rendering and for guard decisions, nothing more.

Everything here is blocking. Call it from ``asyncio.to_thread`` (or use the
``a``-prefixed wrappers) in the bot, and directly from the Flask Mini App
thread, which runs in the same process.
"""

import asyncio
import logging
import re
from dataclasses import dataclass, replace

from sqlalchemy import and_, or_, select

from database import get_session
from models import User
from models_events import (
    StudioCompetition, StudioEnrollment, StudioFixture, StudioGame, StudioParticipant,
)

logger = logging.getLogger(__name__)

NS_MATCH = "match"
NS_EVENT = "event"
NS_COMPETITION = "competition"

# ``event-12`` / ``competition-7`` are not an invention of this module: they are
# already what cipl_play._display_match_id prints, what state["event_match_key"]
# stores, what match_broadcast._cricket_webapp_url turns into a Mini App URL and
# what static/cricket/app.js routes on. Keeping the same spelling is what lets a
# token move between the chat, the outbox and the Arena untranslated.
_TOKEN_PREFIX = {NS_EVENT: NS_EVENT, NS_COMPETITION: NS_COMPETITION}
_TOKEN_RE = re.compile(r"(event|competition)-(\d{1,10})\Z", re.IGNORECASE)

# The two Live Event containers, in the order a bare command prefers them.
_EVENT_NAMESPACES = (NS_COMPETITION, NS_EVENT)

#: ``StudioFixture.status`` / ``StudioGame.status`` for a match being played.
LIVE_STATUS = "in_progress"


def token_for(namespace, match_id):
    """``(NS_COMPETITION, 7)`` -> ``"competition-7"``; ``(NS_MATCH, 7)`` -> ``"7"``."""
    prefix = _TOKEN_PREFIX.get(namespace)
    return f"{prefix}-{match_id}" if prefix else str(match_id)


@dataclass(frozen=True)
class MatchRef:
    """Which match, where its state lives, and who may act on it."""

    namespace: str
    id: int
    token: str
    #: ``Studio*.version`` — the optimistic-concurrency token. ``None`` for
    #: ``NS_MATCH``, which uses ``match_state_store``'s rev and match lock.
    version: int | None = None
    #: ``StudioEvent.id``. The campaign panel's callback parts need it.
    event_id: int | None = None
    #: The hosting group, else the captain's direct chat, else ``None``.
    chat_id: int | None = None
    #: Telegram ids allowed to act. Empty for ``NS_MATCH``, whose captain check
    #: stays where it is (``state["bat_user_tg"]`` / ``bowl_user_tg``).
    actor_tgs: tuple[int, ...] = ()
    play_mode: str = "chat"
    paused: bool = False
    next_action: str | None = None
    pvp: bool = False
    #: Read-only snapshot. ``None`` when loaded with ``with_state=False``, and
    #: always ``None`` for ``NS_MATCH`` — there the caller keeps using
    #: ``cipl_play._gs``, because the in-memory copy can be newer than the row
    #: and only the bot's event loop owns it.
    state: dict | None = None

    @property
    def official(self):
        """True for a Live Event match, in either container."""
        return self.namespace in _EVENT_NAMESPACES

    # Read as "is this a Live Event match?" at call sites that do not care which
    # of the two containers holds it.
    is_live_event = official

    def may_act(self, telegram_id):
        return telegram_id is not None and telegram_id in self.actor_tgs


# ════════════════════════════════════════════════════════════════════
# Parsing
# ════════════════════════════════════════════════════════════════════

def parse_token(text):
    """``(namespace, id)`` for anything a player can type, else ``None``.

    ``123`` / ``#123`` / ``M123`` -> ``(NS_MATCH, 123)`` (the rule
    ``cipl_play._parse_match_id`` has always used), and ``event-12`` /
    ``competition-7`` -> their own namespace. Pure: no database, no session.
    """
    raw = str(text or "").strip()
    if not raw:
        return None
    hit = _TOKEN_RE.match(raw.lstrip("#"))
    if hit:
        return hit[1].lower(), int(hit[2])
    digits = raw.lstrip("#").lstrip("Mm").lstrip("#")
    return (NS_MATCH, int(digits)) if digits.isdigit() else None


# ════════════════════════════════════════════════════════════════════
# Session plumbing
# ════════════════════════════════════════════════════════════════════

class _Borrowed:
    """Reuse a caller's open session; never commit it, never close it.

    ``handlers/match._active_match_for_user`` and
    ``tournament_only_guard._continuation_action`` already hold a session inside
    a live transaction. Opening a second one there would read a different
    snapshot and, on PostgreSQL, can sit on a second pooled connection while the
    first is still held.
    """

    def __init__(self, db):
        self._db = db

    def __enter__(self):
        return self._db

    def __exit__(self, *_):
        return False


def _session(db):
    return _Borrowed(db) if db is not None else get_session()


def _user_id(db, telegram_id):
    if telegram_id is None:
        return None
    return db.scalar(select(User.id).where(User.telegram_id == telegram_id))


# ════════════════════════════════════════════════════════════════════
# Probes — the cheap part
# ════════════════════════════════════════════════════════════════════
#
# These select columns, never the ORM entity: ``state`` and ``seed`` are large
# JSON/text columns (event_studio_competition._rows already defers both) and the
# busy guard runs a probe on every /cipl, /letsplay and /vsbot launch. It has to
# stay an index hit on ix_studio_fixtures_due. The state is loaded separately,
# and only when a caller asks for it.

def _fixture_rows(db, user_id):
    """Live Live-Event tournament fixtures this user is a captain in, newest first."""
    query = (select(StudioFixture.id, StudioFixture.version, StudioCompetition.chat_id,
                    StudioCompetition.event_id)
             .join(StudioCompetition, StudioCompetition.id == StudioFixture.competition_id)
             .join(StudioParticipant, and_(
                 StudioParticipant.competition_id == StudioFixture.competition_id,
                 StudioParticipant.user_id == user_id,
                 or_(StudioParticipant.team_key == StudioFixture.home,
                     StudioParticipant.team_key == StudioFixture.away)))
             .where(StudioFixture.status == LIVE_STATUS)
             .order_by(StudioFixture.id.desc()))
    return db.execute(query).all()


def _game_rows(db, user_id):
    """Live legacy-campaign games this user owns, newest first."""
    query = (select(StudioGame.id, StudioGame.version, StudioEnrollment.event_id)
             .join(StudioEnrollment, StudioGame.enrollment_id == StudioEnrollment.id)
             .where(StudioEnrollment.user_id == user_id,
                    StudioGame.status == LIVE_STATUS,
                    or_(StudioGame.home == StudioEnrollment.team_key,
                        StudioGame.away == StudioEnrollment.team_key))
             .order_by(StudioGame.id.desc()))
    return db.execute(query).all()


def _ranked_event_refs(db, user_id, chat_id):
    """Every live Live-Event match for ``user_id``, best candidate first.

    A fixture hosted in *this* group wins, because that is the match the chat is
    watching. Then a fixture whose room has no hosting group (so it is played in
    direct chats), then any other fixture, then the legacy campaign container.
    """
    refs = []
    group = chat_id if isinstance(chat_id, int) and chat_id < 0 else None
    for fixture_id, version, room_chat, event_id in _fixture_rows(db, user_id):
        if group is not None and room_chat == group:
            rank = 0
        elif room_chat is None:
            rank = 1
        else:
            rank = 2
        refs.append((rank, -fixture_id, MatchRef(
            namespace=NS_COMPETITION, id=fixture_id,
            token=token_for(NS_COMPETITION, fixture_id),
            version=version, event_id=event_id, chat_id=room_chat)))
    for game_id, version, event_id in _game_rows(db, user_id):
        refs.append((3, -game_id, MatchRef(
            namespace=NS_EVENT, id=game_id, token=token_for(NS_EVENT, game_id),
            version=version, event_id=event_id)))
    refs.sort(key=lambda row: row[:2])
    return [ref for _, _, ref in refs]


# ════════════════════════════════════════════════════════════════════
# Hydration — state, actors, surface
# ════════════════════════════════════════════════════════════════════

def _fixture_actor_tgs(db, fixture_id):
    query = (select(User.telegram_id)
             .join(StudioParticipant, StudioParticipant.user_id == User.id)
             .join(StudioFixture, and_(
                 StudioFixture.competition_id == StudioParticipant.competition_id,
                 or_(StudioParticipant.team_key == StudioFixture.home,
                     StudioParticipant.team_key == StudioFixture.away)))
             .where(StudioFixture.id == fixture_id,
                    StudioParticipant.user_id.is_not(None)))
    return tuple(tg for tg in db.scalars(query) if tg is not None)


def _from_state(ref, state, actor_tgs):
    state = state or None
    return replace(
        ref, state=state, actor_tgs=actor_tgs,
        play_mode="app" if (state or {}).get("play_mode") == "app" else "chat",
        paused=bool((state or {}).get("event_paused")),
        next_action=(state or {}).get("event_next_action"),
        pvp=bool((state or {}).get("event_pvp")),
    )


def _hydrate(db, ref, user_id, telegram_id):
    """Fill in ``state``, ``actor_tgs`` and the surface flags, or return ``None``.

    A campaign checkpoint is read through ``event_studio_play._checkpoint``, never
    raw: saves written before ``event_next_action`` existed are back-filled there
    by ``cricket.prepare_pick``, on the documented invariant that every such save
    sat at an over boundary. That back-fill is what lets a match started before
    this change resolve with no migration.
    """
    if ref.namespace == NS_COMPETITION:
        row = db.get(StudioFixture, ref.id)
        if row is None or not row.state:
            return None
        return _from_state(replace(ref, version=row.version), row.state,
                           _fixture_actor_tgs(db, ref.id))

    from services import event_studio_play as play

    row = db.get(StudioGame, ref.id)
    if row is None or not row.state:
        return None
    entry = db.get(StudioEnrollment, row.enrollment_id)
    if entry is None:
        return None
    user = db.get(User, user_id) if user_id else None
    state = play._checkpoint(row, entry, user)
    tgs = (telegram_id,) if telegram_id is not None else ()
    if not tgs and user is not None and user.telegram_id is not None:
        tgs = (user.telegram_id,)
    return _from_state(replace(ref, version=row.version), state, tgs)


# ════════════════════════════════════════════════════════════════════
# The public lookups
# ════════════════════════════════════════════════════════════════════

def active_event_match_for_user_id(db, user_id, *, chat_id=None, with_state=False):
    """The caller's live Live-Event match, by internal ``User.id``.

    This is the form the busy guard and the tournament-only guard use: they hold
    a ``User.id`` and an open session already, and they only need to know
    *whether* a match exists, so it defaults to skipping the state load.
    """
    if not user_id:
        return None
    try:
        for ref in _ranked_event_refs(db, user_id, chat_id):
            if not with_state:
                return ref
            hydrated = _hydrate(db, ref, user_id, None)
            if hydrated is not None:
                return hydrated
    except Exception:
        # Failing open is deliberate, the same policy services/roster_lock
        # documents: a database hiccup must not turn "no live match" into a
        # crash, and must not block a player from starting one.
        logger.exception("match resolver: event lookup failed for user %s", user_id)
    return None


def event_fallback(telegram_id, *, chat_id=None, with_state=True, db=None):
    """Auto-detect the Live Event match a bare command is about, or ``None``.

    This is the whole point of the module: a player types ``/rcl`` with no
    argument and gets their official fixture back, instead of being told to find
    and type ``competition-7``.
    """
    try:
        with _session(db) as session:
            user_id = _user_id(session, telegram_id)
            if not user_id:
                return None
            for ref in _ranked_event_refs(session, user_id, chat_id):
                if not with_state:
                    return ref
                hydrated = _hydrate(session, ref, user_id, telegram_id)
                if hydrated is not None:
                    return hydrated
    except Exception:
        # Fails open, as above: a command that cannot reach the database must
        # still answer, and it answers with its own "no live match" message.
        logger.exception("match resolver: event lookup failed for %s", telegram_id)
    return None


def resolve_token(telegram_id, text, *, chat_id=None, with_state=True, db=None):
    """A ``MatchRef`` for a token the player typed, or ``None`` if it is not one.

    Ownership is proven by the services that already own that question —
    ``event_studio_play.owned_game`` and ``event_studio_competition._fixture`` +
    ``_fixture_player`` — so the message a stranger gets is the same one the
    buttons give them, and a token can never stand in for permission. Those
    raise ``ValueError`` with player-facing text; that is left to propagate.

    ``NS_MATCH`` comes back as a bare ref with no state: ordinary matches keep
    reading through ``cipl_play._gs``.
    """
    parsed = parse_token(text)
    if parsed is None:
        return None
    namespace, match_id = parsed
    if namespace == NS_MATCH:
        return MatchRef(namespace=NS_MATCH, id=match_id,
                        token=token_for(NS_MATCH, match_id), chat_id=chat_id)

    with _session(db) as session:
        from services import event_studio_competition as competitions

        user = session.scalar(select(User).where(User.telegram_id == telegram_id))
        # The same account check the Events services make, so a banned or
        # pre-debut account gets one message wherever it asks.
        competitions._entrant(user)
        if namespace == NS_COMPETITION:
            row, room, _event, _config = competitions._fixture(session, match_id)
            competitions._fixture_player(session, room, row, user)
            ref = MatchRef(namespace=NS_COMPETITION, id=match_id,
                           token=token_for(NS_COMPETITION, match_id),
                           version=row.version, event_id=room.event_id,
                           chat_id=room.chat_id)
        else:
            from services import event_studio_play as play

            owned = play.owned_game(session, user, match_id)
            if owned is None:
                raise ValueError("Match is unavailable.")
            game, entry = owned
            ref = MatchRef(namespace=NS_EVENT, id=match_id,
                           token=token_for(NS_EVENT, match_id),
                           version=game.version, event_id=entry.event_id)
        if not with_state:
            return ref
        return _hydrate(session, ref, user.id, telegram_id) or ref


# ════════════════════════════════════════════════════════════════════
# Async wrappers, so no handler has to remember the to_thread
# ════════════════════════════════════════════════════════════════════

async def aevent_fallback(telegram_id, *, chat_id=None, with_state=True):
    return await asyncio.to_thread(
        event_fallback, telegram_id, chat_id=chat_id, with_state=with_state)


async def aresolve_token(telegram_id, text, *, chat_id=None, with_state=True):
    return await asyncio.to_thread(
        resolve_token, telegram_id, text, chat_id=chat_id, with_state=with_state)
