"""Tournament service — shared by both competition families.

Central logic shared by the admin panel and the bot:
  • lifecycle / single-active-tournament rule,
  • recording a completed tournament match (standings + per-player stats),
  • leaderboard / points-table queries for the dashboard.

``Tournament.kind`` picks the family: ``challenge`` for a Challenge League
tournament (teams are ``ChallengeTeam`` squads, played with /cipl and friends)
and ``letsplay`` for a Lets Play tournament (teams *are* Telegram users, played
with /lptour — see ``services.lp_tournament_service``). Everything in this module
except the lookup helpers is family-agnostic: it works off ``TournamentTeam.id``.

Lets Play allows one ``is_active`` tournament at a time. Challenge League allows
one active tournament **per league**, so several leagues' tournaments run in
parallel — each started with its own league's tournament command (``/tipl``) and
viewed with commands derived from it (``/tipltable``, ``/tiplstats`` … — see
``VIEW_SUFFIXES``). Activating a tournament only deactivates others of the same
kind (and, for Challenge League, the same league).
Completed / inactive tournaments retain all their rows untouched.
"""

from contextlib import contextmanager
from contextvars import ContextVar
import json
import logging
from datetime import datetime
from types import SimpleNamespace

from config import LEGACY_TOURNAMENT_SEASON
from models import (
    Tournament, TournamentGroup, TournamentTeam, TournamentMatch,
    TournamentPlayerStats, ChallengeLeague, ChallengeTeam,
)

logger = logging.getLogger(__name__)

# Statuses in which the tournament command may actually start a match.
PLAYABLE_STATUS = "active"
TERMINAL_STATUSES = ("completed", "cancelled")

# Competition families (``Tournament.kind``). Lets Play allows one active
# tournament; Challenge League allows one per league. Both families run side by
# side. Rows written before the column existed are NULL and read
# as ``KIND_CHALLENGE``.
KIND_CHALLENGE = "challenge"
KIND_LETSPLAY = "letsplay"


def kind_filter(kind):
    """A SQLAlchemy predicate selecting tournaments of ``kind``.

    Public because the admin site filters its own tournament lists by kind, and
    the legacy-NULL rule below belongs in exactly one place.

    ``KIND_CHALLENGE`` also matches legacy rows whose ``kind`` is NULL — every
    tournament that existed before Lets Play tournaments was a Challenge League
    one, and they must keep behaving that way without a backfill.
    """
    from sqlalchemy import or_
    if kind == KIND_CHALLENGE:
        return or_(Tournament.kind == KIND_CHALLENGE, Tournament.kind.is_(None))
    return Tournament.kind == kind


def tournament_kind(tour):
    """The effective kind of a tournament row (NULL reads as "challenge")."""
    return (getattr(tour, "kind", None) or KIND_CHALLENGE)


# ──────────────────────────────────────────────────────────────────────
# Lifecycle
# ──────────────────────────────────────────────────────────────────────

def _league_filter(league_id):
    """Predicate for tournaments of ``league_id`` (``None`` → league-less rows)."""
    if league_id is None:
        return Tournament.league_id.is_(None)
    return Tournament.league_id == int(league_id)


_VIEW = ContextVar("tournament_view", default=None)


@contextmanager
def viewing(tournament_id=None, kind=KIND_CHALLENGE):
    """Point the read-only cards at one tournament, running or finished.

    Only the stats bot uses this. Inside the block ``get_active_tournament(s)``
    of ``kind`` answers with ``tournament_id`` (none given: the running ones, as
    usual) and ``followable`` accepts finished tournaments. Outside it nothing
    changes.
    """
    token = _VIEW.set((tournament_id, kind))
    try:
        yield
    finally:
        _VIEW.reset(token)


def followable(tour):
    """Whether a stats card may show ``tour``: a running one, or any inside ``viewing``."""
    return bool(tour.is_active) or (_VIEW.get() is not None and tour.status in ("active", "paused", "completed"))


def _active_query(session, kind):
    return (session.query(Tournament)
            .filter(Tournament.is_active == True)  # noqa: E712
            .filter(kind_filter(kind))
            .order_by(Tournament.activated_at.desc(), Tournament.id.desc()))


def get_active_tournament(session, kind=KIND_CHALLENGE, league_id=None):
    """Return the currently-active tournament of ``kind``, or None.

    ``kind`` defaults to ``KIND_CHALLENGE`` so every existing caller (the
    Challenge League tournament command, the bot's stats commands) keeps seeing
    exactly the tournament it did before Lets Play tournaments existed.

    Several Challenge League tournaments may be active at once (one per league):
    pass ``league_id`` for that league's one; without it the most recently
    activated is returned. Use ``get_active_tournaments`` to see them all.
    """
    view = _VIEW.get()
    if view and view[0]:
        return session.get(Tournament, view[0]) if view[1] == kind else None
    q = _active_query(session, kind)
    if league_id is not None:
        q = q.filter(_league_filter(league_id))
    return q.first()


def get_active_tournaments(session, kind=KIND_CHALLENGE):
    """Every active tournament of ``kind``, most recently activated first."""
    view = _VIEW.get()
    if view and view[0]:
        tour = session.get(Tournament, view[0]) if view[1] == kind else None
        return [tour] if tour else []
    return _active_query(session, kind).all()


def activate_tournament(session, tournament_id):
    """Make ``tournament_id`` the active tournament of its kind (and league).

    Only tournaments of the *same* kind are deactivated, so activating a Lets
    Play tournament never takes a Challenge League one off the air (or vice
    versa). For Challenge League the rule is one active tournament per league,
    so tournaments of other leagues keep running in parallel.
    """
    tour = session.get(Tournament, int(tournament_id))
    if not tour:
        return None
    if tour.status in ("draft", "scheduled") and tour.fixture_release_mode == "phased":
        from services.league_schedule_service import validate_phased_schedule
        validate_phased_schedule(session, tour, tour.fixture_initial_round_from,
                                 tour.fixture_initial_round_to, require_rounds=True)
    from services.tournament_prize_splits import lock_splits
    lock_splits(session, tour)
    kind = tournament_kind(tour)
    q = session.query(Tournament).filter(
        Tournament.id != tour.id, Tournament.is_active == True,  # noqa: E712
        kind_filter(kind))
    if kind == KIND_CHALLENGE:
        q = q.filter(_league_filter(tour.league_id))
    q.update({Tournament.is_active: False}, synchronize_session=False)
    tour.is_active = True
    if tour.status in ("draft", "scheduled"):
        tour.status = "active"
    tour.activated_at = datetime.utcnow()
    return tour


# ──────────────────────────────────────────────────────────────────────
# Per-tournament commands
# ──────────────────────────────────────────────────────────────────────

# Read-only commands every running Challenge League tournament gets. An admin
# may name each one per league on the Challenge Data page
# (``ChallengeLeague.tournament_view_commands_json``); any left blank use the
# league's tournament command plus the suffix (``/tipl`` → ``/tipltable``),
# which keeps them unique without any setup.
VIEW_SUFFIXES = (
    ("info", "info", "Overview"),
    ("table", "table", "Points table"),
    ("fixtures", "fixtures", "Fixtures"),
    ("teams", "teams", "Teams & owners"),
    ("injuries", "injuries", "Injuries"),
    ("stats", "stats", "Top-10 leaderboards"),
    ("mvp", "mvp", "MVP table"),
    ("player", "player", "A player's stats (add a name)"),
)
VIEW_NAMES = tuple(v for v, _s, _l in VIEW_SUFFIXES)


def normalize_command(raw):
    """``"/TIPL@Bot"`` → ``"tipl"``; empty string when there is nothing."""
    return (raw or "").strip().lower().lstrip("/").split("@", 1)[0].strip()


def custom_view_commands(league):
    """The admin-set view commands of a league as ``{view: "ipltable"}`` (bare,
    no slash). A missing or broken JSON value reads as "none set"."""
    raw = getattr(league, "tournament_view_commands_json", None)
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    out = {}
    for view in VIEW_NAMES:
        cmd = normalize_command(data.get(view) if isinstance(data.get(view), str) else "")
        if cmd:
            out[view] = cmd
    return out


def default_view_commands(base):
    """``{view: "tipltable"}`` built from a bare tournament command."""
    base = normalize_command(base)
    if not base:
        return {}
    return {view: f"{base}{suffix}" for view, suffix, _l in VIEW_SUFFIXES}


def league_view_commands(league, base=None):
    """``[(view, "/cmd", label, is_custom), …]`` for a league.

    A custom name wins; otherwise the automatic name from the league's
    tournament command (or ``base``) is used. A view with neither is left out.
    """
    if base is None:
        base = getattr(league, "tournament_command", None) if league is not None else None
    defaults = default_view_commands(base)
    custom = custom_view_commands(league) if league is not None else {}
    out = []
    for view, _suffix, label in VIEW_SUFFIXES:
        if view in custom:
            out.append((view, f"/{custom[view]}", label, True))
        elif view in defaults:
            out.append((view, f"/{defaults[view]}", label, False))
    return out


def start_command(session, tour):
    """The bare start command (no slash) for a Challenge League tournament."""
    if getattr(tour, "league_id", None):
        lg = session.get(ChallengeLeague, tour.league_id)
        cmd = normalize_command(lg.tournament_command if lg else None)
        if cmd:
            return cmd
    return normalize_command(getattr(tour, "command_snapshot", None))


def view_commands(session, tour):
    """``[(view, "/tipltable", label), …]`` for a tournament — the league's
    custom names where set, the automatic ones otherwise."""
    league = session.get(ChallengeLeague, tour.league_id) if getattr(tour, "league_id", None) else None
    base = start_command(session, tour)
    return [(view, cmd, label)
            for view, cmd, label, _custom in league_view_commands(league, base=base)]


def running_commands_text(session, tours=None):
    """A short HTML list of each running Challenge League tournament and its
    commands — the answer a generic command gives when 2+ are running."""
    from html import escape
    if tours is None:
        tours = get_active_tournaments(session)
    if not tours:
        return "❌ No Challenge League Tournament is currently active."
    out = ["🏆 <b>Running tournaments</b> — each has its own commands:"]
    for t in tours:
        base = start_command(session, t)
        out.append("")
        out.append(f"<b>{escape(t.name or '')}</b>"
                   + (f" · {escape(t.league_name)}" if getattr(t, "league_name", None) else ""))
        if base:
            out.append(f"   ▶️ Play: /{base}")
        cmds = view_commands(session, t)
        if not base and not cmds:
            out.append("   (no tournament command set for its league)")
            continue
        if cmds:
            out.append("   " + " · ".join(
                escape(cmd) + (" &lt;name&gt;" if view == "player" else "")
                for view, cmd, _label in cmds))
    return "\n".join(out)


def deactivate_tournament(session, tournament_id):
    tour = session.get(Tournament, int(tournament_id))
    if tour:
        tour.is_active = False
    return tour


def set_status(session, tournament_id, status):
    """Update lifecycle status (start/pause/resume/complete/cancel)."""
    tour = session.get(Tournament, int(tournament_id))
    if not tour:
        return None
    if status == "completed":
        from services.tournament_studio import stages
        if any(stage.state not in {"completed", "archived"} for stage in stages(session, tour.id)):
            raise ValueError("Complete every Tournament Studio stage first.")
    if status == "active":
        if tour.status in ("draft", "scheduled") and tour.fixture_release_mode == "phased":
            from services.league_schedule_service import validate_phased_schedule
            validate_phased_schedule(session, tour, tour.fixture_initial_round_from,
                                     tour.fixture_initial_round_to, require_rounds=True)
        from services.tournament_prize_splits import lock_splits
        lock_splits(session, tour)
    tour.status = status
    if status in TERMINAL_STATUSES:
        # Keep ``is_active`` so the tournament command still reports the precise
        # "already completed / cancelled" message (spec §4). The admin clears the
        # active slot by activating another tournament or pressing Deactivate.
        tour.completed_at = datetime.utcnow()
    elif status == "active":
        tour.activated_at = tour.activated_at or datetime.utcnow()
    if status in TERMINAL_STATUSES:
        from services.tournament_only_service import refresh_restrictions
        refresh_restrictions(session)
    if status == "completed":
        _finalize_awards(session, tour)
    return tour


def reset_tournament(session, tournament_id):
    """Clear all results, player stats, standings and injuries — keep config/teams.

    If a schedule was generated (fixtures have ``match_no > 0``), those fixtures
    are reverted to ``scheduled`` with their results cleared so the schedule is
    preserved. Any fallback-recorded rows (un-scheduled, ``match_no == 0``) are
    deleted outright.
    """
    tid = int(tournament_id)
    from services.tournament_studio import guard_legacy_schedule
    guard_legacy_schedule(session, tid)
    # Knockout fixtures are reseeded from final standings, so drop them entirely
    # and let the admin regenerate the bracket after replaying the league stage.
    (session.query(TournamentMatch)
     .filter_by(tournament_id=tid)
     .filter(TournamentMatch.stage.notin_(("league", "group")))
     .delete(synchronize_session=False))
    # Delete only the fallback-recorded league rows; revert real schedule fixtures.
    (session.query(TournamentMatch)
     .filter_by(tournament_id=tid)
     .filter(TournamentMatch.match_no == 0)
     .delete(synchronize_session=False))
    for fx in (session.query(TournamentMatch)
               .filter_by(tournament_id=tid)
               .filter(TournamentMatch.match_no > 0)
               .filter(TournamentMatch.stage.in_(("league", "group"))).all()):
        fx.status = "scheduled"
        fx.match_id = None
        fx.winner_team_id = None
        fx.result_text = None
        fx.inn1_runs = fx.inn1_wickets = fx.inn1_balls = None
        fx.inn2_runs = fx.inn2_wickets = fx.inn2_balls = None
        fx.host_user_id = fx.target_user_id = None
        fx.scorecard_json = None
        fx.completed_at = None
    from services import home_ground
    home_ground.forget(session, tid)
    session.query(TournamentPlayerStats).filter_by(tournament_id=tid).delete(synchronize_session=False)
    # Injuries were caused by the results being wiped here, so they go with them
    # — otherwise a replayed tournament starts with a treatment room full of
    # players hurt in matches that no longer exist.
    try:
        from services import injury_service
        injury_service.clear_for_tournament(session, tid)
    except Exception:
        logger.exception("Clearing injuries failed for tournament %s", tid)
    from models import TournamentStrictDay
    session.query(TournamentStrictDay).filter_by(tournament_id=tid).delete(synchronize_session=False)
    for tt in session.query(TournamentTeam).filter_by(tournament_id=tid).all():
        tt.played = tt.won = tt.lost = tt.tied = tt.no_result = tt.points = 0
        tt.runs_for = tt.balls_for = tt.runs_against = tt.balls_against = 0
    tour = session.get(Tournament, tid)
    if tour:
        from models import TournamentPrizePayout
        has_entitlements = (tour.awards_given_at is not None or
                            session.query(TournamentPrizePayout.id)
                            .filter_by(tournament_id=tid).first() is not None)
        if not has_entitlements:
            for tt in session.query(TournamentTeam).filter_by(tournament_id=tid).all():
                tt.prize_split_snapshot_json = None
                tt.prize_split_locked_at = None
                tt.prize_split_reopened_at = None
            tour.activated_at = None
        tour.knockout_generated = False
        tour.completed_at = None
        if tour.fixture_release_mode == "phased":
            tour.fixture_initial_round_from = 1
            tour.fixture_open_through = tour.fixture_initial_round_to
            tour.round_deadline_at = None
            tour.round_tracked = tour.round_reminder_stage = tour.recap_round = 0
        if tour.status not in ("cancelled",):
            tour.status = "draft" if not tour.is_active else "active"
        from services import match_days
        match_days.restart(session, tour)
    return tour


# ──────────────────────────────────────────────────────────────────────
# Participating-team helpers
# ──────────────────────────────────────────────────────────────────────

def tournament_team_for_challenge_team(session, tournament_id, challenge_team_id):
    if not challenge_team_id:
        return None
    return (session.query(TournamentTeam)
            .filter_by(tournament_id=int(tournament_id),
                       challenge_team_id=int(challenge_team_id))
            .first())


def participating_team_names(session, tournament_id):
    """Return the set of participating ChallengeTeam names for a tournament."""
    rows = session.query(TournamentTeam).filter_by(tournament_id=int(tournament_id)).all()
    return {(r.name or "").strip() for r in rows if (r.name or "").strip()}


def tournament_team_for_user_tg(session, tournament_id, user_tg_id):
    """The Lets Play participating row for a Telegram id, or None."""
    if not user_tg_id:
        return None
    return (session.query(TournamentTeam)
            .filter_by(tournament_id=int(tournament_id),
                       user_tg_id=int(user_tg_id))
            .first())


def participating_user_tg_ids(session, tournament_id):
    """Return the set of Telegram ids taking part in a Lets Play tournament."""
    rows = (session.query(TournamentTeam)
            .filter_by(tournament_id=int(tournament_id))
            .filter(TournamentTeam.user_tg_id.isnot(None)).all())
    return {int(r.user_tg_id) for r in rows}


# ──────────────────────────────────────────────────────────────────────
# Team ownership  —  "this franchise belongs to these people"
# ──────────────────────────────────────────────────────────────────────
#
# A team has one *owner* and any number of *co-owners*. They are equals for
# every check made here — a co-owner may pick the team, play its fixtures and
# see it in their own fixture list — and the owner is distinguished only by
# being the name shown on the team. This mirrors ``DraftTeam``, whose co-owner
# list these are inherited from when the league came from a Tournament Draft.

def owner_enforced(tour):
    """True when this tournament restricts each team to the people who run it."""
    return bool(getattr(tour, "enforce_team_owner", False))


def co_owner_ids(team):
    """A team's co-owner Telegram ids as a list of ints.

    A hand-edited JSON column degrades to "no co-owners" rather than taking a
    live team picker down — the same call ``draft_service.co_owner_ids`` makes.
    """
    raw = getattr(team, "co_owner_ids_json", None)
    if not raw:
        return []
    try:
        value = json.loads(raw)
    except Exception:
        logger.warning("Unreadable co_owner_ids_json on tournament team %s",
                       getattr(team, "id", "?"))
        return []
    if not isinstance(value, list):
        return []
    out = []
    for item in value:
        try:
            num = int(item)
        except (TypeError, ValueError):
            continue
        if num > 0 and num not in out:
            out.append(num)
    return out


def team_member_ids(team):
    """Every Telegram id that may play this team: the owner and its co-owners."""
    ids = []
    if getattr(team, "owner_tg_id", None):
        ids.append(int(team.owner_tg_id))
    for num in co_owner_ids(team):
        if num not in ids:
            ids.append(num)
    return ids


def is_team_member(team, user_tg_id):
    """True when this Telegram user owns or co-owns the team."""
    if team is None or user_tg_id is None:
        return False
    return int(user_tg_id) in team_member_ids(team)


def team_is_claimed(team):
    """True when anybody at all runs this team."""
    return bool(team_member_ids(team))


def team_owners(session, tournament_id):
    """``{team name: [Telegram ids]}`` for every claimed team in a tournament.

    Owner first, then co-owners. Teams nobody runs are left out entirely, so
    ``name in owners`` doubles as "is this team claimed".
    """
    rows = (session.query(TournamentTeam)
            .filter_by(tournament_id=int(tournament_id)).all())
    out = {}
    for r in rows:
        name = (r.name or "").strip()
        members = team_member_ids(r)
        if name and members:
            out[name] = members
    return out


def owned_team_names(session, tournament_id, user_tg_id):
    """The set of team names this Telegram user owns *or co-owns*."""
    if not user_tg_id:
        return set()
    rows = (session.query(TournamentTeam)
            .filter_by(tournament_id=int(tournament_id)).all())
    return {(r.name or "").strip() for r in rows
            if (r.name or "").strip() and is_team_member(r, user_tg_id)}


def may_use_team(session, tour, team_name, user_tg_id):
    """(allowed, message) — may ``user_tg_id`` pick ``team_name`` in ``tour``?

    Unenforced tournaments, and teams nobody has claimed, are always allowed:
    turning ownership on must never lock players out of the teams an admin
    simply hasn't assigned yet.
    """
    if not tour or not owner_enforced(tour):
        return True, None
    name = (team_name or "").strip()
    if not name:
        return True, None
    row = (session.query(TournamentTeam)
           .filter_by(tournament_id=int(tour.id))
           .filter(TournamentTeam.name == name).first())
    if row is None or not team_is_claimed(row):
        return True, None
    if is_team_member(row, user_tg_id):
        return True, None
    who = (row.owner_name or "").strip()
    return False, (f"{name} belongs to {who or 'another owner'}. "
                   "You can only play with a team you own or co-own.")


def set_team_owner(session, tournament_team_id, owner_tg_id, owner_name=None):
    """Assign (or clear, with ``owner_tg_id`` None) a team's owner. Caller commits.

    Clearing the owner leaves the co-owners in place — they are the people who
    still run the team, and dropping them silently would hand a claimed team
    back to the whole chat.
    """
    row = session.get(TournamentTeam, int(tournament_team_id))
    if row is None:
        return None
    if owner_tg_id in (None, "", 0):
        row.owner_tg_id = None
        row.owner_name = None
    else:
        new_id = int(owner_tg_id)
        row.owner_tg_id = new_id
        row.owner_name = (owner_name or "").strip()[:120] or row.owner_name
        # Promoting a co-owner must not leave them listed twice.
        remaining = [i for i in co_owner_ids(row) if i != new_id]
        row.co_owner_ids_json = _dump_ids(remaining)
    session.flush()
    return row


def _dump_ids(ids):
    """Serialise a co-owner list, storing NULL rather than an empty array."""
    return json.dumps([int(i) for i in ids], separators=(",", ":")) if ids else None


def set_co_owners(session, tournament_team_id, tg_ids):
    """Replace a team's co-owner list wholesale. Caller commits.

    Ignores blanks, duplicates, non-numbers and the owner's own id, so the
    website can post a raw comma-separated box straight through. Returns the
    cleaned list.
    """
    row = session.get(TournamentTeam, int(tournament_team_id))
    if row is None:
        return None
    owner = int(row.owner_tg_id or 0)
    cleaned = []
    for raw in (tg_ids or []):
        try:
            value = int(str(raw).strip())
        except (TypeError, ValueError):
            continue
        if value > 0 and value != owner and value not in cleaned:
            cleaned.append(value)
    row.co_owner_ids_json = _dump_ids(cleaned)
    session.flush()
    return cleaned


def add_co_owner(session, tournament_team_id, tg_id):
    """Let one more Telegram id play this team. Caller commits.

    Returns the new co-owner list, or None when the team is missing. Raises
    ``ValueError`` for an id that is already the owner or already a co-owner.
    """
    row = session.get(TournamentTeam, int(tournament_team_id))
    if row is None:
        return None
    try:
        value = int(str(tg_id).strip())
    except (TypeError, ValueError):
        raise ValueError("A co-owner is a positive Telegram user id.")
    if value <= 0:
        raise ValueError("A co-owner is a positive Telegram user id.")
    if value == int(row.owner_tg_id or 0):
        raise ValueError("That id is already the team's owner.")
    ids = co_owner_ids(row)
    if value in ids:
        raise ValueError("That id is already a co-owner of this team.")
    ids.append(value)
    row.co_owner_ids_json = _dump_ids(ids)
    session.flush()
    return ids


def remove_co_owner(session, tournament_team_id, tg_id):
    """Drop one co-owner. Caller commits. Returns the remaining list."""
    row = session.get(TournamentTeam, int(tournament_team_id))
    if row is None:
        return None
    try:
        value = int(str(tg_id).strip())
    except (TypeError, ValueError):
        return co_owner_ids(row)
    ids = [i for i in co_owner_ids(row) if i != value]
    row.co_owner_ids_json = _dump_ids(ids)
    session.flush()
    return ids


def draft_owner_for_team(session, league_id, team_name):
    """``(owner_tg_id, owner_name, co_owner_ids)`` read from the draft that made it.

    A Challenge League published from a Tournament Draft carries the franchise
    owners — and their co-owners — in ``DraftTeam``; the league's own
    ``ChallengeTeam`` rows do not. When a team is added to a tournament we follow
    the league back to its draft and inherit them, so a draft tournament needs no
    re-typing of ids. Returns ``(None, None, [])`` when the league did not come
    from a draft.
    """
    name = (team_name or "").strip()
    if not league_id or not name:
        return None, None, []
    try:
        from models import PlayerDraft, DraftTeam
        draft = (session.query(PlayerDraft)
                 .filter(PlayerDraft.league_id == int(league_id))
                 .order_by(PlayerDraft.id.desc()).first())
        if draft is None:
            # No draft made this league — a Franchise Auction may have. The
            # people who bought the players are their real owners, so the
            # tournament inherits them exactly as it would from a draft.
            return auction_owner_for_team(session, league_id, name)
        dt = (session.query(DraftTeam)
              .filter(DraftTeam.draft_id == draft.id,
                      DraftTeam.name == name).first())
        if dt is None:
            return None, None, []
        # ``co_owner_ids`` reads the same column shape on either model.
        extras = [i for i in co_owner_ids(dt) if i != int(dt.owner_tg_id or 0)]
        if not dt.owner_tg_id and not extras:
            return None, None, []
        owner = int(dt.owner_tg_id) if dt.owner_tg_id else None
        return owner, (dt.owner_name or None), extras
    except Exception:
        logger.exception("draft_owner_for_team failed for league %s", league_id)
        return None, None, []


def auction_owner_for_team(session, league_id, team_name):
    """``(owner_tg_id, owner_name, co_owner_ids)`` from the auction that made it.

    ``publish_to_league`` names each ``ChallengeTeam`` after its
    ``AuctionFranchise``, so the franchise — and the owner and co-owners who
    bid for it — is found by the league and the name. ``(None, None, [])``
    when the league did not come from an auction.
    """
    name = (team_name or "").strip()
    if not league_id or not name:
        return None, None, []
    try:
        from models import AuctionFranchise, AuctionSeason
        season = (session.query(AuctionSeason)
                  .filter(AuctionSeason.league_id == int(league_id))
                  .order_by(AuctionSeason.id.desc()).first())
        if season is None:
            return None, None, []
        franchise = (session.query(AuctionFranchise)
                     .filter(AuctionFranchise.season_id == season.id,
                             AuctionFranchise.name == name).first())
        if franchise is None:
            return None, None, []
        owner = int(franchise.owner_tg_id) if franchise.owner_tg_id else None
        extras = [i for i in co_owner_ids(franchise) if i != (owner or 0)]
        if not owner and not extras:
            return None, None, []
        return owner, (franchise.owner_name or None), extras
    except Exception:
        logger.exception("auction_owner_for_team failed for league %s", league_id)
        return None, None, []


# The one name every caller uses: a league's owners, from whichever of the
# Tournament Draft or the Franchise Auction produced it.
league_owner_for_team = draft_owner_for_team


def sync_owners_from_draft(session, tournament_id):
    """Fill in missing team owners + co-owners from the league's draft.

    Caller commits. Returns the number of teams that gained somebody. A team
    that already has an owner or a co-owner is left alone entirely — an admin's
    manual assignment outranks the draft.
    """
    tour = session.get(Tournament, int(tournament_id))
    if not tour or not tour.league_id:
        return 0
    changed = 0
    for tt in (session.query(TournamentTeam)
               .filter_by(tournament_id=int(tournament_id)).all()):
        if team_is_claimed(tt):
            continue
        tg_id, owner_name, extras = draft_owner_for_team(
            session, tour.league_id, tt.name)
        if not tg_id and not extras:
            continue
        tt.owner_tg_id = tg_id
        tt.owner_name = (owner_name or "").strip()[:120] or None
        tt.co_owner_ids_json = _dump_ids(extras)
        changed += 1
    if changed:
        session.flush()
    return changed


# ──────────────────────────────────────────────────────────────────────
# Overseas-in-XI limits
# ──────────────────────────────────────────────────────────────────────

def rating_rules(tour):
    """The tournament's "at least N players rated ≤X in every XI" rules.

    ``[]`` when none are set. The rules are the tournament's own — there is no
    league-level fallback, unlike the overseas limits below.
    """
    from services import rating_rules as RR
    return RR.parse(getattr(tour, "rating_rules_json", None)) if tour else []


def set_rating_rules(session, tour, rules):
    """Save a tournament's rating rules (clamped to an XI of 11)."""
    from services import rating_rules as RR
    clean = RR.normalize(rules, cap_players=11)
    tour.rating_rules_json = RR.dump(clean)
    session.flush()
    return clean


def rating_rule_line(tour):
    """``"Min 3 players rated ≤83"`` — empty when there is no rating rule."""
    from services import rating_rules as RR
    return " · ".join(RR.describe(rule) for rule in rating_rules(tour))


def tournament_overseas_rule(session, tour, league=None):
    """Load the selected league and resolve the tournament's effective rule."""
    from services.xi_rules import resolve_overseas_rule

    league_id = getattr(tour, "league_id", None)
    if league_id and (league is None or league.id != league_id):
        league = session.get(ChallengeLeague, int(league_id))
    return resolve_overseas_rule(league, tour)


def overseas_limits(session, tour, league=None):
    """The effective limits for callers that only need the numeric bounds."""
    return tournament_overseas_rule(session, tour, league).limits


def _find_open_fixture(session, tournament_id, team1_id, team2_id):
    """Earliest uncompleted scheduled fixture for an (unordered) pair, or None.

    Kept local to avoid an import cycle with ``league_schedule_service``; mirrors
    that module's ``find_open_fixture``.
    """
    from sqlalchemy import or_, and_
    tid, a, b = int(tournament_id), int(team1_id), int(team2_id)
    fx = (session.query(TournamentMatch)
          .filter_by(tournament_id=tid)
          .filter(TournamentMatch.status != "completed")
          .filter(or_(
              and_(TournamentMatch.team1_id == a, TournamentMatch.team2_id == b),
              and_(TournamentMatch.team1_id == b, TournamentMatch.team2_id == a)))
          .order_by(TournamentMatch.round_no, TournamentMatch.match_no).first())
    if fx is None:
        # A /tsim result the pair has just played for real.
        from services import league_schedule_service
        # The replay holds the claim on it, so a claimed one is the one wanted.
        fx = league_schedule_service.replayable_fixture(session, tid, a, b,
                                                        include_claimed=True)
    return fx


# ──────────────────────────────────────────────────────────────────────
# Recording a completed match
# ──────────────────────────────────────────────────────────────────────

def _reserved_fixture(session, tournament_id, fixture_id, team1_id, team2_id):
    """The fixture a match reserved at launch, when it is still fillable.

    Returns None — so the caller falls back to a search by team pair — unless the
    row exists, belongs to this tournament, is not already completed, and is for
    this exact pair of teams. Those checks matter: ``reserved_fixture_id`` rides
    in match state that can outlive an admin editing the schedule underneath it.
    """
    if not fixture_id:
        return None
    tm = session.get(TournamentMatch, int(fixture_id))
    if tm is None or tm.tournament_id != int(tournament_id):
        return None
    if tm.status == "completed":
        # Only a simulated result may be played over, and only while nothing
        # downstream has been built on it.
        from services import league_schedule_service
        if not league_schedule_service._replay_allowed(session, tm):
            return None
    if {tm.team1_id, tm.team2_id} != {int(team1_id), int(team2_id)}:
        return None
    return tm


def _legal_balls(stats_map):
    """Sum legal balls faced/bowled from a roster-keyed stats map."""
    total = 0
    for st in (stats_map or {}).values():
        total += int(st.get("balls", 0) or 0)
    return total


def _overs_to_balls(overs):
    """Convert a cricket overs value to a count of legal balls bowled.

    Accepts an int/float/str in the usual notation where the fractional part is
    balls-in-the-current-over, not a true decimal: ``19.3`` = 19 overs 3 balls =
    ``19*6 + 3 = 117`` balls. A missing/blank value is 0; the balls digit is
    clamped to 0–5 so a typo like ``19.9`` can't inflate the over.
    """
    if overs is None:
        return 0
    s = str(overs).strip()
    if not s:
        return 0
    try:
        if "." in s:
            whole, frac = s.split(".", 1)
            o = int(whole or 0)
            b = int((frac or "0")[:1])  # first decimal digit = balls this over
        else:
            o = int(s)
            b = 0
    except (TypeError, ValueError):
        return 0
    o = max(0, o)
    b = max(0, min(5, b))
    return o * 6 + b


def _collect_player_lines(state, *, event=False):
    """Aggregate per (user_id, player identity) batting+bowling for this match.

    Mirrors the aggregation in handlers/match.py: each XI list belongs to one
    user; a player bats in one innings and bowls in the other, so figures are
    combined per user. Returns a list of dicts.
    """
    name_by_user = {}
    bat_uid = state.get("bat_team_id")
    bowl_uid = state.get("bowl_team_id")
    if bat_uid is not None:
        name_by_user[bat_uid if event else int(bat_uid)] = state.get("bat_team_name")
    if bowl_uid is not None:
        name_by_user[bowl_uid if event else int(bowl_uid)] = state.get("bowl_team_name")

    from services.record_telemetry import card_facts
    positions = state.get("record_batting_positions") or {}
    appearances = {}
    if event:
        from services.record_telemetry import batting_appearances
        appearances = batting_appearances(state)
    current_innings = int(state.get("innings") or 2)
    feeds = [
        (state.get("inn1_bat_xi"), state.get("inn1_bat_stats"), state.get("inn1_bat_team_id"), "bat", 1),
        (state.get("inn1_bowl_xi"), state.get("inn1_bowl_stats"), state.get("inn1_bowl_team_id"), "bowl", 1),
        (state.get("bat_xi"), state.get("bat_stats"), state.get("bat_team_id"), "bat", current_innings),
        (state.get("bowl_xi"), state.get("bowl_stats"), state.get("bowl_team_id"), "bowl", current_innings),
    ]

    agg = {}  # key -> entry
    for xi, stats, uid, kind, innings in feeds:
        if not xi or uid is None:
            continue
        uid = uid if event else int(uid)
        stats = stats or {}
        for p in xi:
            rid = p.get("roster_id")
            pid = p.get("player_id")
            key = (uid, pid if pid is not None else ("r", rid))
            entry = agg.setdefault(key, {
                "user_id": uid, "player_id": pid, "roster_id": rid,
                "name": p.get("name", "Player"),
                "team_name": name_by_user.get(uid),
                "bowling_style": p.get("bowl_style"),
                "bat_runs": 0, "bat_balls": 0, "bat_fours": 0, "bat_sixes": 0,
                "bat_out": False, "batted": False,
                "bowl_wickets": 0, "bowl_runs": 0, "bowl_balls": 0, "bowl_dots": 0,
                "hattricks": 0, "bowled": False,
            })
            st = stats.get(str(rid), {}) or {}
            if not event:
                entry.update({k: v for k, v in card_facts(p).items() if v is not None})
                if p.get("impact_replacement"):
                    entry["impact_player"] = True
            if event:
                entry.update(team_id=uid, version=p.get("version"), role=p.get("category"))
            if kind == "bat":
                position = positions.get(str(innings), {}).get(str(rid))
                if not event and position is not None:
                    entry["batting_position"] = position
                entry["bat_runs"] += int(st.get("runs", 0) or 0)
                entry["bat_balls"] += int(st.get("balls", 0) or 0)
                entry["bat_fours"] += int(st.get("fours", 0) or 0)
                entry["bat_sixes"] += int(st.get("sixes", 0) or 0)
                from services.batting_milestones import THRESHOLDS, saved
                for threshold in THRESHOLDS:
                    balls = saved(st, threshold)
                    if balls is not None:
                        entry[f"balls_to_{threshold}"] = balls
                entry["bat_out"] = entry["bat_out"] or bool(st.get("out"))
                if (st.get("balls") or st.get("out") or position is not None or st.get("batted") or st.get("runs") or event and (
                        st.get("batted") or st.get("runs") or str(rid) in appearances.get(innings, {}))):
                    entry["batted"] = True
            else:
                entry["bowl_wickets"] += int(st.get("wickets", 0) or 0)
                entry["bowl_runs"] += int(st.get("runs", 0) or 0)
                entry["bowl_balls"] += int(st.get("balls", 0) or 0)
                entry["bowl_dots"] += int(st.get("dots", 0) or 0)
                entry["hattricks"] += int(bool(st.get("hattrick")))
                if st.get("balls") or event and (st.get("runs") or st.get("wickets")):
                    entry["bowled"] = True
                    if event:
                        entry.update(bowl_dots=st.get("dots"), maidens=st.get("maidens"),
                                     hattricks=int(bool(st.get("hattrick"))) if "hattrick" in st else None)
    lines = list(agg.values())
    if event:
        return lines
    if lines and state.get("pitch_type"):
        lines[0]["played_pitch"] = state["pitch_type"]
    first_team = state.get("inn1_bat_team_id")
    if first_team is not None:
        for line in lines:
            line["batting_first"] = str(line["user_id"]) == str(first_team)
    # Only the frozen match-init captain is evidence, never today's roster.
    snapshots = {side.get("captain_roster_id") for side in
                 (state.get("dynamics") or {}).get("sides", [])
                 if side.get("captain_roster_id") is not None}
    for line in lines:
        if line.get("roster_id") in snapshots:
            line["was_captain"] = True
    from services.record_telemetry import detail
    telemetry = detail(state)
    if lines:
        from services.competition_sources import CHALLENGE, enabled, flag
        if enabled(CHALLENGE) and flag("ANALYTICS"):
            from services.competition_analytics import extract
            lines[0]["universe_telemetry"] = extract(state)
    if lines and telemetry is not None:
        # Keep the player-row array compatible with existing aggregation. Match
        # context is embedded once on a real row, never as a fabricated player.
        lines[0]["record_detail"] = telemetry
    if lines:
        from services.tournament_stats_evidence import match_context
        lines[0]["match_evidence"] = match_context(state)
    if lines and state.get('tournament_duels'):
        lines[0]['player_duels'] = state['tournament_duels']
    if lines and state.get('concussion_substitutions'):
        lines[0]['concussion_substitutions'] = state['concussion_substitutions']
    return lines


def _better_figure(new_w, new_r, cur_w, cur_r):
    """True if (new_w/new_r) is a better bowling figure than (cur_w/cur_r)."""
    if cur_r < 0:
        return True
    if new_w != cur_w:
        return new_w > cur_w
    return new_r < cur_r


def player_identity(line):
    """Stable per-player key for tournament-wide aggregation.

    Aggregation is by **player on a team**, never by the controlling user — in a
    free-form tournament a team can be played by different users across its
    matches, and the same player's figures must accumulate into a single
    leaderboard row. Prefers the team-specific ``roster_id`` (ChallengePlayer id)
    so the same master player appearing on two different participating teams is
    kept separate; falls back to the master ``player_id`` then a normalized name.
    """
    rid = line.get("roster_id")
    if rid is not None:
        return ("r", rid)
    pid = line.get("player_id")
    if pid is not None:
        return ("p", pid)
    return ("n", (line.get("name") or "").strip().lower())


# Kept as the in-module spelling the older call sites use.
_player_identity = player_identity


def _apply_line(acc, line, hattricks):
    """Fold one per-match player line into an in-memory accumulator dict."""
    # Latest non-empty display snapshots win.
    if line.get("name"):
        acc["name"] = line["name"]
    if line.get("team_name"):
        acc["team_name"] = line["team_name"]
    if acc.get("user_id") is None and line.get("user_id") is not None:
        acc["user_id"] = line["user_id"]
    if acc.get("player_id") is None and line.get("player_id") is not None:
        acc["player_id"] = line["player_id"]
    if acc.get("roster_id") is None and line.get("roster_id") is not None:
        acc["roster_id"] = line["roster_id"]

    batted = bool(line.get("batted"))
    bowled = bool(line.get("bowled"))
    if batted or bowled:
        acc["matches"] += 1
    if batted:
        acc["bat_innings"] += 1
        acc["bat_runs"] += int(line.get("bat_runs", 0) or 0)
        acc["bat_balls"] += int(line.get("bat_balls", 0) or 0)
        acc["bat_fours"] += int(line.get("bat_fours", 0) or 0)
        acc["bat_sixes"] += int(line.get("bat_sixes", 0) or 0)
        if line.get("bat_out"):
            acc["bat_outs"] += 1
        runs = int(line.get("bat_runs", 0) or 0)
        acc["fifties"] += int(50 <= runs < 100)
        acc["hundreds"] += int(runs >= 100)
        acc["ducks"] += int(runs == 0 and bool(line.get("bat_out")))
        if (runs > acc["highest_score"]
                or (runs == acc["highest_score"] and not line.get("bat_out"))):
            acc["highest_score"] = runs
            acc["highest_score_not_out"] = not bool(line.get("bat_out"))
    if bowled:
        acc["bowl_innings"] += 1
        wk = int(line.get("bowl_wickets", 0) or 0)
        rc = int(line.get("bowl_runs", 0) or 0)
        acc["bowl_wickets"] += wk
        acc["bowl_runs"] += rc
        acc["bowl_balls"] += int(line.get("bowl_balls", 0) or 0)
        acc["three_fers"] += int(3 <= wk < 5)
        acc["five_fers"] += int(wk >= 5)
        if hattricks is None or acc["hattricks"] is None:
            acc["hattricks"] = None
        else:
            acc["hattricks"] += hattricks
        if _better_figure(wk, rc, acc["best_bowl_wickets"], acc["best_bowl_runs"]):
            acc["best_bowl_wickets"] = wk
            acc["best_bowl_runs"] = rc


def recompute_player_stats(session, tournament_id, *, appended_match=None):
    """Rebuild ``TournamentPlayerStats`` from the stored match scorecards.

    Authoritative + idempotent: deletes the tournament's player rows and rebuilds
    one row **per player** by folding every ``TournamentMatch.scorecard_json`` line.
    Because the session is ``autoflush=False``, aggregation is done in-memory and
    rows are bulk-created at the end (so we never re-query un-flushed inserts).
    Caller commits.
    """
    tid = int(tournament_id)
    # Serialize concurrent rebuilds for this tournament by taking a row lock on the
    # Tournament (no-op on SQLite, ``SELECT ... FOR UPDATE`` on Postgres). Without
    # it, two matches finishing concurrently could each delete + rebuild from a
    # snapshot missing the other's just-inserted match, leaving split/duplicate
    # aggregate rows. The lock makes the second rebuild wait and see the first's
    # committed match, so the final rebuild is computed from the full set.
    session.query(Tournament).filter_by(id=tid).with_for_update().first()
    # Only ordinary append completions can use the indexed fast path.
    # Replacements, imports, removals and first deployment retain full rebuild.
    if appended_match is not None:
        from services.tournament_player_incremental import append_player_stats
        if append_player_stats(session, tid, appended_match):
            return
    # "fetch" evicts the deleted rows from the session identity map so the rows we
    # re-create below (which may reuse the same primary keys) don't collide with
    # stale instances when recompute runs twice within one session.
    session.query(TournamentPlayerStats).filter_by(
        tournament_id=tid).delete(synchronize_session="fetch")

    matches = (session.query(TournamentMatch)
               .filter_by(tournament_id=tid)
               .order_by(TournamentMatch.id).all())

    aggregates = _aggregate_player_stats(_scorecard_player_lines(matches))
    from services.player_stats_service import existing_player_ids
    valid_ids = existing_player_ids(session, [a.get("player_id") for a in aggregates.values()])
    from models import Player
    names = dict(session.query(Player.id, Player.name).filter(Player.id.in_(valid_ids)).all()) if valid_ids else {}
    for acc in aggregates.values():
        if acc.get("player_id") is not None and int(acc["player_id"]) not in valid_ids:
            # Keep immutable scorecard identity; only the nullable FK is detached.
            acc = dict(acc, player_id=None)
        elif acc.get("player_id") is not None:
            acc = dict(acc, name=names[int(acc["player_id"])])
        if acc.get("user_id") is None:
            continue  # a player row requires a user_id (NOT NULL)
        session.add(TournamentPlayerStats(tournament_id=tid, **acc))
    from services.tournament_player_incremental import rebuild_index
    rebuild_index(session, tid, matches)


DETAILED_STAT_FIELDS = ("fifties", "hundreds", "ducks", "three_fers", "five_fers",
                       "hattricks", "potm", "highest_score_not_out")


def _scorecard_player_lines(matches):
    for m in matches:
        if not m.scorecard_json:
            continue
        try:
            lines = json.loads(m.scorecard_json)
        except Exception:
            logger.exception("Bad scorecard_json on tournament_match %s", m.id)
            continue
        if not isinstance(lines, list):
            continue
        yield m.match_id, [line for line in lines if isinstance(line, dict)]


def _recorded_potm(lines):
    return next((line["match_potm"] for line in lines
                 if isinstance(line.get("match_potm"), dict)
                 and line["match_potm"].get("name")), None)


def _hattricks_from_deliveries(lines):
    from services.match_engine import note_bowler_ball

    detail = next((line.get("record_detail") for line in lines
                   if isinstance(line.get("record_detail"), dict)), {})
    if detail.get("version") != 1:
        return {}
    starts = detail.get("innings_starts") or {}
    spells = {}
    for delivery in detail.get("deliveries") or ():
        if not isinstance(delivery, dict) or not delivery.get("legal"):
            continue
        innings = str(delivery.get("innings"))
        roster_id = delivery.get("bid")
        if roster_id is None or not (starts.get(innings) or {}).get("complete"):
            continue
        spell = spells.setdefault((innings, str(roster_id)), {"balls": 0, "wickets": 0})
        spell["balls"] += 1
        bowler_wicket = bool(delivery.get("bowler_wicket"))
        spell["wickets"] += int(bowler_wicket)
        note_bowler_ball(spell, bowler_wicket=bowler_wicket)
    by_roster = {}
    for (_, roster_id), spell in spells.items():
        by_roster.setdefault(roster_id, []).append(spell)
    return by_roster


def _line_hattricks(line, spells):
    if line.get("hattricks") is not None:
        return int(line["hattricks"])
    if line.get("bowl_wickets") is None:
        return None
    wickets = int(line["bowl_wickets"])
    if wickets < 3:
        return 0
    bowled = spells.get(str(line.get("roster_id")), ())
    if (sum(s["balls"] for s in bowled) == int(line.get("bowl_balls") or 0)
            and sum(s["wickets"] for s in bowled) == wickets):
        return sum(bool(s.get("hattrick")) for s in bowled)
    return None


def _stat_name(name):
    return " ".join((name or "").casefold().split())


def _aggregate_player_stats(scorecards, summary_awards=None):
    """Fold stored scorecards, including the actual recorded POTM winner."""
    aggregates = {}
    summary_awards = summary_awards or {}
    for match_id, lines in scorecards:
        winner = _recorded_potm(lines) or summary_awards.get(match_id)
        spells = (_hattricks_from_deliveries(lines)
                  if any(l.get("bowled") and l.get("hattricks") is None for l in lines)
                  else {})
        award_keys = set()
        if winner:
            award_keys = {
                player_identity(line) for line in lines
                if _stat_name(line.get("name")) == _stat_name(winner["name"])
                and (not winner.get("team") or
                     _stat_name(line.get("team_name")) == _stat_name(winner["team"]))
                and (winner.get("player_id") is None or
                     line.get("player_id") == winner["player_id"])
            }
        for line in lines:
            key = _player_identity(line)
            acc = aggregates.get(key)
            if acc is None:
                acc = {
                    "user_id": None, "player_id": None, "roster_id": None,
                    "name": None, "team_name": None,
                    "matches": 0, "bat_innings": 0, "bat_runs": 0, "bat_balls": 0,
                    "bat_fours": 0, "bat_sixes": 0, "bat_outs": 0, "highest_score": 0,
                    "bowl_innings": 0, "bowl_wickets": 0, "bowl_runs": 0,
                    "bowl_balls": 0, "best_bowl_wickets": 0, "best_bowl_runs": -1,
                    "fifties": 0, "hundreds": 0, "ducks": 0,
                    "three_fers": 0, "five_fers": 0, "hattricks": 0, "potm": 0,
                    "highest_score_not_out": False,
                }
                aggregates[key] = acc
            _apply_line(acc, line, _line_hattricks(line, spells) if line.get("bowled") else 0)
            if len(award_keys) != 1:
                acc["potm"] = None
            elif acc["potm"] is not None:
                acc["potm"] += int(key in award_keys)
    return aggregates


def detailed_player_stats(session, tournament_id, rows):
    """Recover missing counters on older rows from their tournament scorecards."""
    matches = (session.query(TournamentMatch).filter_by(tournament_id=tournament_id)
               .order_by(TournamentMatch.id))
    return recover_detailed_player_stats(session, rows, _scorecard_player_lines(matches))


def _summary_awards(session, scorecards):
    from models import MatchScorecardImage

    match_ids = {match_id for match_id, lines in scorecards
                 if match_id is not None and lines and not _recorded_potm(lines)}
    if not match_ids:
        return {}
    summaries = (session.query(MatchScorecardImage.match_id, MatchScorecardImage.payload_json)
                 .filter(MatchScorecardImage.match_id.in_(match_ids),
                         MatchScorecardImage.card_type == "summary",
                         MatchScorecardImage.innings == 0))
    awards = {}
    for match_id, raw in summaries:
        try:
            payload = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if isinstance(payload, dict) and payload.get("potm_name"):
            team = payload.get("potm_team") or ""
            awards[match_id] = {"name": payload["potm_name"], "team": team.removesuffix(" (Bot)"),
                                "player_id": payload.get("potm_player_id")}
    return awards


def _archive_player_key(values):
    return (values.get("player_id"), _stat_name(values.get("name")),
            _stat_name(values.get("team_name")))


def recover_detailed_player_stats(session, rows, scorecards, *, archived=False):
    """Fill missing counters when scorecards cover the stored player's figures."""
    rows = list(rows)
    if not any(any(getattr(row, f, None) is None for f in DETAILED_STAT_FIELDS)
               for row in rows):
        return rows
    scorecards = list(scorecards)
    awards = _summary_awards(session, scorecards) if any(r.potm is None for r in rows) else {}
    aggregates = _aggregate_player_stats(scorecards, awards)
    identity = player_identity
    if archived:
        # Saved rows no longer have a roster id. Only use unambiguous matches.
        identity = _archive_player_key
        by_player = {}
        for acc in aggregates.values():
            key = identity(acc)
            by_player[key] = None if key in by_player else acc
        aggregates = by_player
    coverage = ("matches", "bat_innings", "bat_runs", "bat_balls", "bat_outs",
                "bowl_innings", "bowl_wickets", "bowl_balls")
    out = []
    for row in rows:
        values = {col.name: getattr(row, col.name) for col in row.__table__.columns}
        acc = aggregates.get(identity(values))
        if acc and all(values[f] == acc[f] for f in coverage):
            for field in DETAILED_STAT_FIELDS:
                if values[field] is None:
                    values[field] = acc[field]
            out.append(SimpleNamespace(**values))
        else:
            out.append(row)
    return out


def recompute_standings(session, tournament_id):
    """Rebuild ``TournamentTeam`` standings from all recorded ``TournamentMatch`` rows.

    Standings (played/won/lost/tied, points, NRR data) are a pure function of the
    recorded matches, so deleting a match and calling this reverses its effect.
    Takes the same per-tournament row lock as the player-stats rebuild. Caller commits.
    """
    tid = int(tournament_id)
    session.query(Tournament).filter_by(id=tid).with_for_update().first()
    tour = session.get(Tournament, tid)
    from services import tournament_studio
    if tournament_studio.is_enabled(session, tid):
        return  # Stage standings are derived independently from stage fixtures.
    teams = {tt.id: tt for tt in
             session.query(TournamentTeam).filter_by(tournament_id=tid).all()}
    for tt in teams.values():
        tt.played = tt.won = tt.lost = tt.tied = tt.no_result = tt.points = 0
        tt.runs_for = tt.balls_for = tt.runs_against = tt.balls_against = 0
    if not tour:
        return
    from services import standings
    matches = completed_league_matches(session, tid)
    calculated = standings.tally(
        [(tt.id, tt.name, tt.points_adjust) for tt in teams.values()], matches,
        tour.points_win or 0, tour.points_tie or 0, tour.points_loss or 0,
        tour.points_no_result or 0, quota=int(tour.overs or 0) * 6)
    for tt in teams.values():
        for field in ("played", "won", "lost", "tied", "no_result", "points", *standings.NRR_FIELDS):
            setattr(tt, field, getattr(calculated[tt.id], field))


def recompute_tournament(session, tournament_id, *, appended_match=None,
                         defer_publications=False):
    """Rebuild standings and update only affected player identities for appends."""
    recompute_standings(session, tournament_id)
    recompute_player_stats(session, tournament_id, appended_match=appended_match)
    session.flush()
    if not defer_publications:
        from services.league_record_publications import reconcile
        reconcile(session, tournament_id, appended_match=appended_match)
    from services.live_records import invalidate_after_commit
    invalidate_after_commit(session)


# ──────────────────────────────────────────────────────────────────────
# Manual points adjustments
# ──────────────────────────────────────────────────────────────────────
#
# Real competitions dock points (slow over rate, a code-of-conduct breach, a
# forfeit) and occasionally award them (a walkover, a washed-out fixture nobody
# will replay). ``TournamentTeam.points`` cannot carry that: it is rebuilt from
# the recorded matches every time one is recorded or removed, so anything typed
# straight into it disappears at the next result. The adjustment therefore lives
# in its own column and ``recompute_standings`` adds it back on every rebuild.

# Wide enough for any sane penalty, narrow enough that a typo ("-200") is caught
# rather than silently rewriting the table.
MAX_POINTS_ADJUST = 100


def adjust_points(session, tournament_team_id, delta=None, *, set_to=None,
                  note=None):
    """Change one team's manual points adjustment. Caller commits.

    Pass ``delta`` to move the adjustment by that many points (``+2`` twice ends
    at ``+4``), or ``set_to`` to replace it outright (``0`` clears it). ``note``
    records why, and is what the table shows next to the team; passing None on a
    ``delta`` keeps whatever note is already there.

    Returns the ``TournamentTeam``. Raises ``ValueError`` with a message written
    for whoever asked when the team is unknown or the total is out of range.
    """
    tt = session.get(TournamentTeam, int(tournament_team_id))
    if tt is None:
        raise ValueError("That team is not in this tournament.")
    if (delta is None) == (set_to is None):
        raise ValueError("Give either a change (+2 / -2) or a value to set.")

    from services import tournament_studio as studio
    if studio.is_enabled(session, tt.tournament_id):
        from models import TournamentStageMembership

        studio._lock(session, tt.tournament_id)
        stage = studio.active_stage(session, tt.tournament_id)
        member = session.get(TournamentStageMembership, (stage.id, tt.id)) if stage else None
        if not member or stage.config["format"] not in studio.LEAGUE_FORMATS:
            raise ValueError("Points adjustments require an active standings stage participant.")
        value = int(set_to) if set_to is not None else member.adjustment + int(delta)
        studio.set_adjustment(session, tt.tournament_id, stage.id, tt.id, value,
                              reason=note or member.adjustment_note or
                              ("Adjustment cleared" if not value else "Manual points adjustment"))
        return next(row for row in points_table(session, tt.tournament_id) if row.id == tt.id)

    current = int(tt.points_adjust or 0)
    try:
        new_value = int(set_to) if set_to is not None else current + int(delta)
    except (TypeError, ValueError):
        raise ValueError("Points must be a whole number, like -2 or +4.")
    if abs(new_value) > MAX_POINTS_ADJUST:
        raise ValueError(
            f"An adjustment of {new_value:+d} is outside the allowed "
            f"±{MAX_POINTS_ADJUST} range.")

    tt.points_adjust = new_value
    if note is not None:
        note = " ".join(str(note).split())[:200]
        tt.points_adjust_note = note or None
    if new_value == 0:
        # No adjustment, no reason to keep a reason for one.
        tt.points_adjust_note = None
    session.flush()
    recompute_standings(session, tt.tournament_id)
    logger.info("Points adjustment for tournament team %s: %s → %+d (%s)",
                tt.id, current, new_value, tt.points_adjust_note or "no reason given")
    return tt


def clear_points_adjust(session, tournament_team_id):
    """Drop a team's manual adjustment entirely. Caller commits."""
    return adjust_points(session, tournament_team_id, set_to=0)


def table_name_cell(team, width=14):
    """A team's name for the fixed-width points table, starred when adjusted.

    The star is what keeps the footnote honest: a side sitting on 8 points with
    a −2 against them should not look identical to one that simply won four.
    """
    name = (team.name or "—")
    if int(getattr(team, "points_adjust", 0) or 0):
        return (name[:width - 1] + "*").ljust(width)
    return name[:width].ljust(width)


def points_adjust_footnote(rows):
    """Lines explaining every adjustment among ``rows``, or an empty list.

    Rendered under the table, because a points column nobody can account for is
    worse than no points column: it reads as a bug.
    """
    marked = [tt for tt in rows if int(getattr(tt, "points_adjust", 0) or 0)]
    if not marked:
        return []
    from html import escape as _escape
    lines = ["", "<i>* points adjusted by an admin:</i>"]
    for tt in marked:
        reason = tt.points_adjust_note or "no reason recorded"
        lines.append(f"<i>   {_escape(tt.name or '—')} "
                     f"{int(tt.points_adjust):+d} — {_escape(reason)}</i>")
    return lines


def adjusted_teams(session, tournament_id):
    """Every team in the tournament currently carrying an adjustment."""
    from services import tournament_studio as studio
    if studio.is_enabled(session, tournament_id):
        return sorted((row for row in points_table(session, tournament_id) if row.points_adjust),
                      key=lambda row: row.name)
    return (session.query(TournamentTeam)
            .filter(TournamentTeam.tournament_id == int(tournament_id),
                    TournamentTeam.points_adjust != 0)
            .order_by(TournamentTeam.name).all())


def _retract_simulated(session, tm):
    """Undo the knock-on effects of a simulated result about to be replaced:
    the knockout advancement it caused and, for a final, its champion story."""
    if tm.stage == "final":
        from services.news_service import retract_auto_story
        retract_auto_story(session, f"tourney:{tm.tournament_id}")
    try:
        from services import knockout_service
        knockout_service.retract_bracket(session, tm)
    except Exception:
        logger.exception("retract_bracket failed for replayed fixture %s", tm.id)
    # Take back the simulated result's dynamics contribution before the real one
    # is written over it (keyed on the fixture's CURRENT, still-simulated state).
    try:
        from services import tournament_dynamics
        tournament_dynamics.reverse_match_dynamics(session, tm)
    except Exception:
        logger.exception("Dynamics reverse failed for replayed fixture %s", tm.id)
    from services import injury_service
    injury_service.undo_fixture(session, tm)
    logger.info("Replacing simulated result on fixture %s with a played match",
                tm.id)


def delete_tournament_match(session, tournament_match_id):
    """Delete one recorded match and rebuild standings + player stats without it.

    Returns the tournament id (so the caller can log/redirect) or None. Caller commits.
    """
    tm = session.get(TournamentMatch, int(tournament_match_id))
    if not tm:
        return None
    tid = tm.tournament_id
    # The tournament first, then injuries and tables: the order every result takes.
    session.flush()     # what the caller changed must survive the fresh read
    session.query(Tournament).filter_by(id=tid).with_for_update().first()
    tm = session.query(TournamentMatch).filter_by(id=tm.id).populate_existing().one_or_none()
    if tm is None:      # removed by someone else a moment ago
        return None
    if tm.tournament_stage_id is not None:
        from services.tournament_studio import prepare_result_reset
        prepare_result_reset(session, tm)
    # A removed final takes its champion story with it — otherwise that story's
    # dedupe key would block the one for the corrected result.
    if tm.stage == "final" and tm.status == "completed":
        from services.news_service import retract_auto_story
        retract_auto_story(session, f"tourney:{tid}")
    # Undo any knockout advancement this result caused, so the next round doesn't
    # keep showing the now-removed team as qualified.
    try:
        from services import knockout_service
        knockout_service.retract_bracket(session, tm)
    except Exception:
        logger.exception("retract_bracket failed for tournament %s", tid)
    # Reverse this fixture's Tournament Dynamics contribution. Must run BEFORE the
    # revert below clears match_id, because the fact rows are keyed off it.
    try:
        from services import tournament_dynamics
        tournament_dynamics.reverse_match_dynamics(session, tm)
    except Exception:
        logger.exception("Dynamics reverse failed for tournament %s", tid)
    from services import injury_service
    injury_service.undo_fixture(session, tm)
    if tm.match_no and tm.match_no > 0:
        # A real scheduled/knockout fixture — revert it to a pending fixture so the
        # pair can replay it, rather than dropping it from the schedule entirely.
        # A simulated result may have swapped the two slots so the side batting
        # first showed in slot 1; undo that so the schedule's original order (and
        # the Record result form) returns to how it was before the simulation.
        if tm.sim_teams_swapped:
            tm.team1_id, tm.team2_id = tm.team2_id, tm.team1_id
            tm.sim_teams_swapped = False
        tm.status = "scheduled"
        tm.is_simulated = False
        tm.replay_claimed_at = None
        tm.match_id = None
        tm.season_number = None
        tm.winner_team_id = None
        tm.result_text = None
        tm.inn1_runs = tm.inn1_wickets = tm.inn1_balls = None
        tm.inn2_runs = tm.inn2_wickets = tm.inn2_balls = None
        tm.host_user_id = tm.target_user_id = None
        tm.scorecard_json = None
        tm.completed_at = None
        from services import home_ground
        home_ground.reopen(session, tm)
    else:
        # Fallback-recorded row (unscheduled tournament) — hard delete.
        session.delete(tm)
    session.flush()
    # Without this match a club has other money, so later fees may (not) have been paid.
    try:
        from services import tournament_dynamics
        with session.begin_nested():
            tournament_dynamics.refresh_morale(session, tid)
    except Exception:
        logger.exception("Morale could not be folded again for tournament %s", tid)
    recompute_tournament(session, tid)
    return tid


def record_manual_result(session, fixture_id, *,
                          inn1_runs, inn1_wickets, inn1_overs,
                          inn2_runs, inn2_wickets, inn2_overs,
                          winner_slot=None, simulated=False, simulation_lines=None,
                          simulation_first_slot=None, simulation_result_text=None):
    """Manually record a scheduled fixture's result (no per-ball simulation).

    Lets an admin mark a scheduled fixture completed by typing the two innings
    scorelines, so the points table (and NRR, and any knockout advancement)
    updates exactly as it would for a bot-played match. ``team1`` is treated as
    batting first (innings 1) and ``team2`` second — the same orientation
    ``recompute_standings`` uses. The winner is derived from the runs unless
    ``winner_slot`` ('1' | '2' | 'tie' | 'no_result') overrides it, including a
    super-over decider with level scores. No per-player scorecard is captured, so batting/bowling
    leaderboards are unaffected. Caller commits.
    """
    tm = session.get(TournamentMatch, int(fixture_id))
    if not tm:
        raise ValueError("Fixture not found.")
    if tm.tournament_stage_id is not None:
        from services.tournament_studio import _lock, active_stage
        _lock(session, tm.tournament_id)
        session.refresh(tm)
        active = active_stage(session, tm.tournament_id)
        if active is None or active.id != tm.tournament_stage_id:
            raise ValueError("This fixture does not belong to the active stage.")
    else:
        # Non-Studio fixture: take the tournament lock and refresh the fixture
        # before checking its status, so a manual submit and a full simulation
        # (which also locks the tournament) can't both pass the "scheduled" gate
        # and double-record — the second write would otherwise leave orphaned
        # simulated player aggregates behind the later result.
        session.query(Tournament).filter_by(id=tm.tournament_id).with_for_update().first()
        session.refresh(tm)
    if tm.status == "completed":
        raise ValueError("This fixture is already completed — remove its result "
                         "first to re-enter it.")
    if tm.status != "scheduled":
        # A "live" fixture is mid-play via the bot and may already hold a
        # per-ball scorecard; only untouched scheduled fixtures may be recorded
        # by hand so a direct/racing submit can't clobber an in-progress match.
        raise ValueError(f"Fixture is '{tm.status}' — only scheduled fixtures can "
                         "have a manual result recorded.")
    if not tm.team1_id or not tm.team2_id:
        raise ValueError("Both teams must be set before recording a result.")

    swapped = bool(simulated and simulation_first_slot == "2")
    if swapped:
        tm.team1_id, tm.team2_id = tm.team2_id, tm.team1_id
    tm.sim_teams_swapped = swapped
    i1r = max(0, int(inn1_runs or 0))
    i2r = max(0, int(inn2_runs or 0))
    i1w = max(0, min(10, int(inn1_wickets or 0)))
    i2w = max(0, min(10, int(inn2_wickets or 0)))
    i1b = _overs_to_balls(inn1_overs)
    i2b = _overs_to_balls(inn2_overs)

    # Reject an innings longer than the tournament's configured over limit — that
    # would silently corrupt the net run-rate that recompute_standings derives
    # from these ball counts (e.g. "50" typed into a 20-over tournament).
    tour = session.get(Tournament, tm.tournament_id)
    max_overs = tour.overs if tour else None
    if max_overs:
        max_balls = int(max_overs) * 6
        if i1b > max_balls or i2b > max_balls:
            raise ValueError(
                f"Overs can't exceed this tournament's {max_overs}-over format.")
    from services import home_ground
    home_ground.settle(session, tour, tm, i1b)

    ws = (str(winner_slot).strip().lower() if winner_slot not in (None, "") else "")
    if ws == "1":
        win_id = tm.team1_id
    elif ws == "2":
        win_id = tm.team2_id
    elif ws in ("tie", "no_result"):
        win_id = None
    elif i1r > i2r:
        win_id = tm.team1_id
    elif i2r > i1r:
        win_id = tm.team2_id
    else:
        win_id = None  # level scores with no explicit winner → tie

    teams = {tt.id: tt for tt in session.query(TournamentTeam)
             .filter_by(tournament_id=tm.tournament_id).all()}

    def _name(team_id):
        tt = teams.get(team_id)
        return (tt.name if tt else None) or "Team"

    result_text = ("No Result" if ws == "no_result" else
                   "Match Tied" if win_id is None else f"{_name(win_id)} won")

    from services.tournament_prize_splits import lock_splits
    lock_splits(session, tour)
    tm.status = "completed"
    tm.season_number = tour.season_number if tour else LEGACY_TOURNAMENT_SEASON
    tm.is_simulated = bool(simulated)  # simulate_fixture passes True
    tm.winner_team_id = win_id
    tm.result_type = "no_result" if ws == "no_result" else "tie" if win_id is None else "win"
    tm.result_text = (simulation_result_text if simulated and simulation_result_text else result_text)[:300]
    tm.inn1_runs, tm.inn1_wickets, tm.inn1_balls = i1r, i1w, i1b
    tm.inn2_runs, tm.inn2_wickets, tm.inn2_balls = i2r, i2w, i2b
    tm.scorecard_json = (json.dumps(simulation_lines, default=str)
                         if simulated and simulation_lines else None)
    tm.completed_at = datetime.utcnow()

    session.flush()
    if simulated and simulation_lines:
        recompute_tournament(session, tm.tournament_id, appended_match=tm,
                             defer_publications=True)
    else:
        recompute_standings(session, tm.tournament_id)

    from services.qualification_history import capture
    capture(session, tour, tm)

    from services import injury_service
    tm._injury_report = {"new": [], "recovered": injury_service.serve_fixture(session, tour, tm)}

    # Manual knockout results still need the bracket advanced (recompute_standings
    # ignores non-league stages, so the winner would otherwise never move on).
    try:
        from services import knockout_service
        knockout_service.advance_bracket(session, tm)
    except Exception:
        logger.exception("Knockout advancement failed for tournament %s", tm.tournament_id)

    if tm.stage == "final" and win_id:
        _champion_news(session, tour, tm)
        _finalize_awards(session, tour)

    tm._playoffs_created = maybe_auto_knockout(session, tm.tournament_id)

    # Simulated fixtures contribute to tournament stats, but are explicitly
    # excluded from verified played-match record evidence. Rebuilding every
    # historical record announcement here can exhaust an HTTP worker on a
    # mature season. A new simulation cannot change those prior snapshots.
    if not simulated:
        from services.league_record_publications import reconcile
        reconcile(session, tm.tournament_id, appended_match=tm)
    from services.tournament_channels import queue_fixture_result
    queue_fixture_result(session, tm)

    # Tournament Dynamics — morale/unity/momentum/reputation/fans from an
    # abstract (no ball-by-ball) result. Captain performance evidence is
    # unavailable here, so CPI stays neutral and the Decision Review is marked
    # unavailable. Never fails the result (mirrors the injury block).
    try:
        from services import tournament_dynamics
        tournament_dynamics.record_match_dynamics_abstract(
            session, tm, simulated=bool(simulated))
    except Exception:
        logger.exception("Tournament dynamics (manual) failed for tournament %s",
                         tm.tournament_id)
    try:
        from services import captain_review
        captain_review.persist_reviews_unavailable(session, tm, "no_ball_by_ball")
    except Exception:
        logger.exception("Captain review (manual) failed for tournament %s",
                         tm.tournament_id)

    logger.info("Manually recorded tournament fixture %s (winner_team=%s)", tm.id, win_id)
    from services.tournament_only_service import refresh_restrictions
    refresh_restrictions(session)
    return tm


# ──────────────────────────────────────────────────────────────────────
# Playoffs that seed themselves, and simulated fixtures
# ──────────────────────────────────────────────────────────────────────

def maybe_auto_knockout(session, tournament_id):
    """Seed the playoff bracket once the league stage is finished.

    Runs after every recorded result. Does nothing unless the tournament has a
    ``knockout_type`` (other than a Pure Knockout, whose bracket *is* the
    tournament), a generated league schedule, no bracket yet, and every league
    or group fixture completed. Returns the number of knockout matches created
    (0 when nothing happened). Never raises: a bracket that can't be built (too
    few teams, say) is logged, and the result that triggered it still stands.
    Caller commits.
    """
    try:
        tour = session.get(Tournament, int(tournament_id))
        if tour is None:
            return 0
        from services import tournament_studio
        if tournament_studio.is_enabled(session, tour.id):
            with session.begin_nested():
                tournament_studio.advance(session, tour.id)
            return 0
        ktype = (tour.knockout_type or "").strip()
        if not ktype or ktype == "pure_knockout":
            return 0
        if not tour.schedule_generated or tour.knockout_generated:
            return 0
        if not league_stage_complete(session, tour.id):
            return 0
        from services import knockout_service
        with session.begin_nested():
            created = knockout_service.generate_knockout(session, tour.id)
        logger.info("League stage of tournament %s complete — auto-seeded %s "
                    "playoff matches", tour.id, created)
        return created
    except ValueError as exc:
        logger.warning("Could not auto-seed playoffs for tournament %s: %s",
                       tournament_id, exc)
    except Exception:
        logger.exception("Auto playoff seeding failed for tournament %s",
                         tournament_id)
    return 0


def schedule_news(session, tm):
    """HTML lines announcing what a just-recorded result unlocked, or "".

    "🏆 Playoffs are set" when it seeded the bracket, otherwise "🔓 Round N
    complete — Round N+1 is open" when it was the last match of its round.
    """
    if tm is None:
        return ""
    try:
        tour = session.get(Tournament, int(tm.tournament_id))
        fixtures_cmd = ("/lptfixtures" if tournament_kind(tour) == KIND_LETSPLAY
                        else "/ctfixtures")
        if tm.tournament_stage_id is not None:
            from models import TournamentStage
            from services import tournament_studio as studio
            stage = session.get(TournamentStage, tm.tournament_stage_id)
            active = studio.active_stage(session, tm.tournament_id)
            if active and active.id != stage.id:
                from html import escape
                return f"🏁 <b>{escape(active.name)} is open.</b> See {fixtures_cmd}."
            if stage.state == "completed":
                from html import escape
                return f"🏁 <b>{escape(stage.name)} is complete.</b>"
        if getattr(tm, "_playoffs_created", 0):
            return ("🏆 <b>League stage complete — the Playoffs are set!</b>\n"
                    f"See {fixtures_cmd} for the bracket.")
        if (tm.stage or "") not in ("league", "group") or not tm.round_no:
            return ""
        from services import league_schedule_service
        rnd = league_schedule_service.current_round(session, tm.tournament_id)
        mode = league_schedule_service.release_mode(tour)
        if mode == league_schedule_service.MATCHDAY:
            # The day's own card says what was finished and what comes next.
            return "🏁 <b>League stage complete.</b>" if rnd is None else ""
        if mode in league_schedule_service.BATCH_RELEASE_MODES:
            same_round_left = session.query(TournamentMatch).filter(
                TournamentMatch.tournament_id == tm.tournament_id,
                TournamentMatch.stage.in_(league_schedule_service.LEAGUE_STAGES),
                TournamentMatch.round_no == tm.round_no,
                TournamentMatch.status != "completed").count()
            if same_round_left:
                return ""
            if rnd is None:
                return "🏁 <b>League stage complete.</b>"
            end = league_schedule_service.open_round(session, tour.id)
            if rnd > end:
                return f"✅ <b>Batch complete — waiting for the next release.</b> See {fixtures_cmd}."
            if mode == "phased" and end > tour.fixture_open_through:
                return ""  # The tournament watch announces the batch and its deadline.
            if mode == "batch":
                size = max(1, tour.fixture_round_window)
                base = tour.fixture_open_through or size
                before = base + max(0, (int(tm.round_no) - base + size - 1) // size) * size
                if rnd > before:
                    return (f"🔓 <b>Batch complete — Rounds {before + 1}–{end} are now open.</b> "
                            f"See {fixtures_cmd}.")
            return f"✅ <b>Round {tm.round_no} complete.</b> Other released rounds remain open. See {fixtures_cmd}."
        # With every fixture released at once there is no round to "open".
        if (rnd is not None and rnd > int(tm.round_no)
                and not getattr(tour, "fixtures_all_at_once", False)):
            same_round_left = (session.query(TournamentMatch)
                               .filter(TournamentMatch.tournament_id == tm.tournament_id,
                                       TournamentMatch.stage.in_(("league", "group")),
                                       TournamentMatch.round_no == tm.round_no,
                                       TournamentMatch.status != "completed")
                               .count())
            if not same_round_left:
                opened = league_schedule_service.open_round(session, tm.tournament_id)
                from sqlalchemy import func
                last = (session.query(func.max(TournamentMatch.round_no))
                        .filter(TournamentMatch.tournament_id == tm.tournament_id,
                                TournamentMatch.stage.in_(("league", "group"))).scalar())
                opened = min(opened, last or opened)
                return (f"🔓 <b>Round {tm.round_no} complete — Round {opened} is "
                        f"now open.</b> See {fixtures_cmd}.")
        if rnd is None and league_stage_complete(session, tm.tournament_id):
            return "🏁 <b>League stage complete.</b>"
    except Exception:
        logger.exception("schedule_news failed for fixture %s",
                         getattr(tm, "id", None))
    return ""


SIM_OUTCOMES = ("1", "2", "random")


def simulated_scoreline(overs, chaser_wins, rng=None, *, run_factor=1.0):
    """A believable ``((r1, w1, b1), (r2, w2, b2))`` for a simulated fixture.

    Innings 1 bats its full quota; the chase either gets there with wickets and
    balls in hand (``chaser_wins``) or falls short. Scores scale with the overs
    so a 5-over or 50-over tournament gets sensible totals.
    """
    import random as _random
    rng = rng or _random
    overs = max(1, int(overs or 20))
    max_balls = overs * 6
    per_over = rng.uniform(6.5, 9.5) if overs <= 20 else rng.uniform(5.0, 6.5)
    r1 = max(overs * 3, int(round(overs * per_over * run_factor)))
    w1 = rng.randint(3, 9)
    b1 = max_balls
    if chaser_wins:
        r2 = r1 + rng.randint(1, 6)
        w2 = rng.randint(1, 8)
        spare = rng.randint(1, max(1, min(max_balls // 4, 24)))
        b2 = max(1, max_balls - spare)
    else:
        r2 = max(0, r1 - rng.randint(1, max(2, min(40, r1 // 4))))
        w2 = rng.randint(4, 10)
        b2 = max_balls if w2 < 10 else rng.randint(max(1, max_balls * 3 // 4), max_balls)
    return (r1, w1, b1), (r2, w2, b2)


def simulate_fixture(session, fixture_id, outcome="random", rng=None, *,
                     margin_type=None, margin_value=None, full_scorecard=False):
    """Settle an open fixture with an optional exact margin and simulated XI stats.

    Existing /tsim callers keep their score-only behavior. Full-scorecard mode
    is explicitly selected in the admin UI and never silently falls back.
    """
    import random as _random
    from services import league_schedule_service, tournament_studio
    from services import tournament_controlled_sim as controlled
    rng = rng or _random
    tm = session.get(TournamentMatch, int(fixture_id))
    if tm is None:
        raise ValueError("Fixture not found.")
    # Same lock order as fixture reservation and Studio result recording.
    session.query(Tournament).filter_by(id=tm.tournament_id).with_for_update().first()
    if tm.tournament_stage_id is not None:
        tournament_studio._lock(session, tm.tournament_id)
    session.refresh(tm, with_for_update=True)
    if tm.status == "completed":
        raise ValueError("That fixture is already completed.")
    if tm.status != "scheduled":
        raise ValueError(f"That fixture is '{tm.status}' — only a fixture that "
                         "hasn't started can be simulated.")
    if not tm.team1_id or not tm.team2_id:
        raise ValueError("Both teams must be known before it can be simulated.")
    rnd = league_schedule_service.open_round(session, tm.tournament_id)
    if league_schedule_service.is_round_locked(tm, rnd):
        if tm.opens_at:
            from services import match_days
            raise ValueError(f"That match is on Day {tm.match_day}. {match_days.opens_words(session, session.get(Tournament, tm.tournament_id), tm)}")
        raise ValueError(f"That fixture is in Round {tm.round_no} — Round {rnd} "
                         "has to be finished first.")
    choice = str(outcome or "random").strip().lower()
    if choice not in SIM_OUTCOMES:
        raise ValueError("Outcome must be 1, 2 or random.")
    if getattr(tm, "planned_super_overs", 0):
        raise ValueError("This fixture requires a planned Super Over. Play it through the match engine; exact-margin simulation cannot reproduce that rule.")
    planned = getattr(tm, "planned_winner_team_id", None)
    if planned:
        if planned not in (tm.team1_id, tm.team2_id):
            raise ValueError("The configured winner is no longer a fixture participant.")
        required = "1" if planned == tm.team1_id else "2"
        if choice not in ("random", required):
            raise ValueError("Selected winner conflicts with the fixture's configured winner.")
        choice = required
    if choice == "random":
        choice = rng.choice(("1", "2"))
    kind, number = controlled.margin_request(margin_type, margin_value)
    tour = session.get(Tournament, tm.tournament_id)
    league = (session.get(ChallengeLeague, tour.league_id)
              if tour and tour.league_id else None)
    # Both score-only and full simulation use six-ball overs. Reject Hundred
    # before generating any totals rather than storing incorrect NRR/evidence.
    if league and (league.match_format or "").strip().casefold() == "the100":
        raise ValueError("The Hundred requires 100-ball simulation, which is not supported yet.")
    quota = tour.overs if tour else None
    pitch, venue, conditions = (None, None, None)
    factor = 1.0
    from services import home_ground
    if full_scorecard:
        pitch, venue, conditions = controlled.fixture_conditions(session, tour, tm, rng)
        from engine import pitch_registry
        # The conditional model keeps the requested margin, while the
        # canonical surface influences the ordinary first-innings total.
        factor = 0.80 + 0.065 * pitch_registry.effectiveness(pitch)[2]
        factor *= home_ground.weight(conditions.get("home_ground"))
    else:
        factor = home_ground.weight(home_ground.take(session, tour, tm))
    first_slot = "1"
    if kind == "auto" and not full_scorecard:
        # Legacy automatic score-only: a missing/zero quota still defaults to 20.
        overs = quota or 20
        totals1, totals2 = simulated_scoreline(overs, chaser_wins=(choice == "2"), rng=rng, run_factor=factor)
        kind = "wickets" if choice == "2" else "runs"
        number = 10 - totals2[1] if kind == "wickets" else totals1[0] - totals2[0]
    else:
        # Controlled path: default only a *missing* quota, so an explicit zero
        # reaches score_plan and is rejected instead of silently becoming 20.
        overs = quota if quota is not None else 20
        first_slot, totals1, totals2, kind, number = controlled.score_plan(
            overs, choice, kind, number, rng, run_factor=factor)
    teams = {slot: session.get(TournamentTeam, team_id)
             for slot, team_id in (("1", tm.team1_id), ("2", tm.team2_id))}
    first, second = teams[first_slot], teams["2" if first_slot == "1" else "1"]
    winner = teams[choice]
    if not all((first, second, winner)):
        raise ValueError("Fixture teams no longer exist.")
    result_text = f"{winner.name} won by {number} {kind[:-1] if number == 1 else kind} (simulated)"
    lines = None
    if full_scorecard:
        if tour is None:
            raise ValueError("Tournament not found.")
        uid1, xi1 = controlled.load_xi(session, tour, first)
        uid2, xi2 = controlled.load_xi(session, tour, second, bowling_first=True)
        lines = controlled.scorecard(first.name, second.name, xi1, xi2, uid1, uid2,
                                     totals1, totals2, overs, pitch, winner.name, rng,
                                     conditions=conditions)
        tm.pitch_type, tm.venue = pitch, venue
    r1, w1, b1 = totals1
    r2, w2, b2 = totals2

    def _ov(balls):
        return f"{balls // 6}.{balls % 6}"

    record_manual_result(
        session, tm.id, inn1_runs=r1, inn1_wickets=w1, inn1_overs=_ov(b1),
        inn2_runs=r2, inn2_wickets=w2, inn2_overs=_ov(b2),
        winner_slot="1" if kind == "runs" else "2", simulated=True,
        simulation_lines=lines, simulation_first_slot=first_slot,
        simulation_result_text=result_text)
    tm.replay_claimed_at = None
    session.flush()
    logger.info("Simulated tournament fixture %s → %s (%s)", tm.id, winner.name, result_text)
    return tm


def record_tournament_match(session, state, winner_user_id=None, result_text=None, *,
                            defer_publications=False):
    """Record a completed tournament match: standings + per-player stats.

    Idempotent on ``match_id``. ``winner_user_id`` overrides result derivation
    (used by the Super Over decider); otherwise the winner is derived from the
    innings totals. Call inside an open session; the caller commits.
    """
    tid = state.get("tournament_id")
    if not tid:
        return None
    try:
        tid = int(tid)
    except (TypeError, ValueError):
        return None

    match_id = state.get("match_id")
    from services.tournament_live_reset import was_reset_attempt
    if was_reset_attempt(session, state.get("reserved_fixture_id"), match_id):
        logger.info("Ignoring reset tournament attempt %s", match_id)
        return None
    # Idempotency is on a *completed* row: a fixture is bound to its match id the
    # moment the match launches (``bind_fixture_match``), so "a row already
    # carries this match id" on its own only means "this match is under way" —
    # the very fixture we are about to fill in.
    if match_id and (session.query(TournamentMatch)
                     .filter_by(match_id=match_id, status="completed").first()):
        return None  # already recorded

    tour = session.get(Tournament, tid)
    if not tour:
        return None
    from services.tournament_prize_splits import lock_splits
    lock_splits(session, tour)
    # The first group a tournament match is played in becomes where the
    # tournament's news is posted (recaps, deadlines, ceremony) — /tsetchat
    # overrides it.
    try:
        chat = int(state.get("chat_id") or 0)
        if chat < 0 and not getattr(tour, "announce_chat_id", None):
            tour.announce_chat_id = chat
    except (TypeError, ValueError):
        pass

    team_by_user = {int(k): v for k, v in (state.get("tournament_team_by_user") or {}).items() if v}
    # Lets Play matches carry the participating row directly ({db user id →
    # TournamentTeam.id}) because a Lets Play team *is* a user — there is no
    # ChallengeTeam to look it up through. When present it wins outright.
    tteam_by_user = {int(k): int(v) for k, v
                     in (state.get("tournament_tteam_by_user") or {}).items() if v}

    inn1_bat_uid = state.get("inn1_bat_team_id")
    inn2_bat_uid = state.get("bat_team_id")
    inn1_bowl_uid = state.get("inn1_bowl_team_id")
    inn1_runs = int(state.get("inn1_runs") or 0)
    inn1_wkts = int(state.get("inn1_wickets") or 0)
    inn2_runs = int(state.get("total_runs") or 0)
    inn2_wkts = int(state.get("total_wickets") or 0)
    # Balls faced include faced no-balls. Innings overs/NRR count only legal
    # deliveries, so use bowlers' counts when the source state has them.
    inn1_balls = (int(state["inn1_balls"]) if state.get("inn1_balls") is not None
                  else _legal_balls(state.get("inn1_bowl_stats")
                                    if state.get("inn1_bowl_stats") is not None
                                    else state.get("inn1_bat_stats")))
    # The approach engine's legal-ball counter is authoritative, including extras.
    if (state.get("mode") == "cipl_approach" and
            state.get("current_over") is not None and state.get("current_ball") is not None):
        from services import cipl_match
        inn2_balls = cipl_match.balls_bowled(state)
    else:
        inn2_balls = _legal_balls(state.get("bowl_stats")
                                  if state.get("bowl_stats") is not None
                                  else state.get("bat_stats"))

    # Winner
    if winner_user_id is not None:
        win_uid = int(winner_user_id)
    elif inn1_runs == inn2_runs:
        win_uid = None  # tie
    else:
        win_uid = int(inn1_bat_uid) if inn1_runs > inn2_runs else int(inn2_bat_uid)

    def tteam(uid):
        if uid is None:
            return None
        if tteam_by_user:
            row_id = tteam_by_user.get(int(uid))
            if not row_id:
                return None
            tt = session.get(TournamentTeam, row_id)
            # Guard against a state that outlived its tournament (or points at
            # another one): a foreign row must never be credited here.
            return tt if tt and tt.tournament_id == tid else None
        return tournament_team_for_challenge_team(session, tid, team_by_user.get(int(uid)))

    t_inn1 = tteam(inn1_bat_uid)       # team that batted first
    t_inn2 = tteam(inn2_bat_uid)       # team that batted second
    win_team = tteam(win_uid) if win_uid is not None else None

    # Standings + per-player stats are rebuilt from the recorded matches below.
    lines = _collect_player_lines(state)
    if lines:
        # Use the saved toss, not the batting order (it cannot identify who won
        # the toss). Team and manager IDs remain those who actually played.
        from models import Match
        original = session.get(Match, match_id) if match_id else None
        context = lines[0]["match_evidence"]
        if original:
            context.update(toss_winner_user_id=original.toss_winner_id,
                           toss_decision=original.toss_decision)
        context["team_by_user"] = {str(uid): team.id for uid, team in
                                   ((inn1_bat_uid, t_inn1), (inn2_bat_uid, t_inn2)) if team}
        for line in lines:
            team_id = context["team_by_user"].get(str(line.get("user_id")))
            if team_id is not None:
                line["team_id"] = team_id
        try:
            from handlers.cipl_play import _cipl_potm_select
            selected = _cipl_potm_select(state, win_team.name if win_team else None)
            if selected:
                lines[0]['match_potm'] = {'name': selected['name'], 'team': selected['team'], 'roster_id': selected.get('rid')}
        except Exception:
            logger.exception('Could not snapshot tournament POTM')

    # ── Match row ──
    if not result_text:
        if win_uid is None:
            result_text = "Match Tied"
        else:
            wname = (win_team.name if win_team else None) or "Winner"
            result_text = f"{wname} won"

    # If a schedule or knockout bracket was generated, fill the pre-created
    # fixture for this pair in place instead of inserting a duplicate row. When a
    # fixture is required but none is open (e.g. the pair already played it, or a
    # stale draft launched after the fixture was consumed) we must NOT fall back
    # to inserting a fresh league row — that would double-count standings and
    # leave the bracket unadvanced. Only truly unscheduled tournaments insert.
    tm = None
    from services import tournament_studio
    studio = tournament_studio.is_enabled(session, tid)
    if studio:
        tournament_studio._lock(session, tid)
    fixture_required = bool(studio or tour.schedule_generated or tour.knockout_generated)
    if fixture_required and t_inn1 and t_inn2:
        # The fixture this match actually reserved at launch wins over a search
        # by team pair. In a double round-robin a pair has two fixtures, and the
        # pair search returns the earliest open one — which after a replay or an
        # out-of-order night is not necessarily the leg being played, so the
        # result would land on the wrong row (wrong round, wrong home side,
        # wrong pitch).
        tm = _reserved_fixture(session, tid, state.get("reserved_fixture_id"),
                               t_inn1.id, t_inn2.id)
        if tm is None and (not studio or not state.get("reserved_fixture_id")):
            tm = _find_open_fixture(session, tid, t_inn1.id, t_inn2.id)
        # A stale completion must never take a fixture currently owned by
        # another match (including a different leg in a double round robin).
        if tm is not None and tm.match_id is not None and tm.match_id != match_id:
            if not (tm.status == "completed" and tm.is_simulated):
                tm = None
        if studio and tm is not None:
            active = tournament_studio.active_stage(session, tid)
            if (active is None or active.id != tm.tournament_stage_id
                    or (tm.match_id is not None and tm.match_id != match_id)):
                tm = None
    if fixture_required and tm is None:
        logger.warning(
            "No open tournament fixture for tournament %s (%s vs %s); not recording.",
            tid, getattr(t_inn1, "id", None), getattr(t_inn2, "id", None))
        return None

    replacing_simulation = bool(tm is not None and tm.status == "completed" and tm.is_simulated)
    if tm is not None:
        if tm.status == "completed" and tm.is_simulated:
            # A replay of a /tsim fixture: take back what the simulated result
            # set in motion before the real one is written over it.
            _retract_simulated(session, tm)
        tm.is_simulated = False
        # The real match sets the batting order below, so drop any slot swap a
        # simulated result left on the fixture.
        tm.sim_teams_swapped = False
        tm.replay_claimed_at = None
        tm.match_id = match_id
        tm.team1_id = t_inn1.id if t_inn1 else None
        tm.team2_id = t_inn2.id if t_inn2 else None
        tm.winner_team_id = win_team.id if win_team else None
        tm.result_type = "win" if win_team else "tie"
        tm.status = "completed"
        tm.result_text = result_text[:300] if result_text else None
        tm.inn1_runs, tm.inn1_wickets, tm.inn1_balls = inn1_runs, inn1_wkts, inn1_balls
        tm.inn2_runs, tm.inn2_wickets, tm.inn2_balls = inn2_runs, inn2_wkts, inn2_balls
        tm.host_user_id, tm.target_user_id = inn1_bat_uid, inn2_bat_uid
        tm.scorecard_json = json.dumps(lines, default=str)
        tm.completed_at = datetime.utcnow()
    else:
        tm = TournamentMatch(
            tournament_id=tid,
            match_id=match_id,
            team1_id=t_inn1.id if t_inn1 else None,
            team2_id=t_inn2.id if t_inn2 else None,
            winner_team_id=win_team.id if win_team else None,
            result_type="win" if win_team else "tie",
            status="completed",
            stage="league",
            result_text=result_text[:300] if result_text else None,
            inn1_runs=inn1_runs, inn1_wickets=inn1_wkts, inn1_balls=inn1_balls,
            inn2_runs=inn2_runs, inn2_wickets=inn2_wkts, inn2_balls=inn2_balls,
            host_user_id=inn1_bat_uid, target_user_id=inn2_bat_uid,
            scorecard_json=json.dumps(lines, default=str),
            completed_at=datetime.utcnow(),
        )
        session.add(tm)

    tm.season_number = state.get("tournament_season_number") or LEGACY_TOURNAMENT_SEASON

    # Rebuild standings + per-player aggregates from all recorded matches (incl.
    # this one). Flush so the new match row is visible to the rebuild queries.
    session.flush()
    # A fresh completion cannot change record snapshots from earlier matches.
    # Replays replace evidence and still need the full correction pass.
    recompute_tournament(session, tid, appended_match=None if replacing_simulation else tm,
                         defer_publications=defer_publications and not replacing_simulation)
    from services.competition_sources import capture_challenge
    capture_challenge(session, tour, tm, state)

    from services.qualification_history import capture
    capture(session, tour, tm)

    # ── Injuries ──
    # Count one match off everyone already sidelined, then roll for new knocks.
    # A no-op unless the tournament has them switched on. The report rides back
    # on the returned row (a transient attribute, not a column) so the chat card
    # can print the injury news without a second trip to the database.
    try:
        from services import injury_service
        with session.begin_nested():
            tm._injury_report = injury_service.process_match(
                session, tour, tm, lines,
                user_by_team={t.id: uid for t, uid in
                              ((t_inn1, inn1_bat_uid), (t_inn2, inn2_bat_uid)) if t},
                incidents=state.get("concussion_substitutions"))
    except Exception:
        logger.exception("Injury processing failed for tournament %s", tid)
        tm._injury_report = {"new": [], "recovered": []}

    # ── Tournament Dynamics (morale / unity / CPI / momentum / reputation / fans) ──
    # Ball-by-ball result: record the richer per-side facts (captain performance
    # from the scorecard, XI continuity) and re-fold the caches. A no-op unless
    # the system is enabled for this tournament; wrapped so a dynamics failure can
    # never cost the match its recorded result. The abstract (manual/sim) path is
    # recorded separately in record_manual_result.
    try:
        from services import tournament_dynamics
        with session.begin_nested():
            tournament_dynamics.record_match_dynamics(session, state, tm, simulated=False)
    except Exception:
        logger.exception("Tournament dynamics recording failed for tournament %s", tid)
    # Captain Decision Review — score each side's human manager from the live
    # decision log. Pure analytics; it never touches the result. Keyed like the
    # dynamics facts, so reverse_match_dynamics clears it on a replay.
    try:
        from services import captain_review
        with session.begin_nested():
            captain_review.persist_reviews(session, state, tm)
    except Exception:
        logger.exception("Captain decision review failed for tournament %s", tid)

    # If this was a knockout match, advance the winner/loser into the next round.
    try:
        from services import knockout_service
        knockout_service.advance_bracket(session, tm)
    except Exception:
        logger.exception("Knockout advancement failed for tournament %s", tid)

    # A decided final is CMU News. auto_story never raises and runs in a
    # savepoint, so a news failure cannot cost the match its result.
    if tm.stage == "final" and tm.winner_team_id:
        _champion_news(session, tour, tm)
        _finalize_awards(session, tour)

    # The last league result seeds the playoffs on its own.
    tm._playoffs_created = maybe_auto_knockout(session, tid)

    logger.info("Recorded tournament match for tournament %s (match_id=%s)", tid, match_id)
    from services.tournament_only_service import refresh_restrictions
    refresh_restrictions(session)
    return tm


# ──────────────────────────────────────────────────────────────────────
# Dashboard queries
# ──────────────────────────────────────────────────────────────────────

def points_table(session, tournament_id, group_id=None, *, stage=None):
    """Teams ordered by points, then net run-rate.

    Pass ``group_id`` to restrict to one group's teams (used to render separate
    per-group tables); ``None`` returns every participating team (combined table).
    """
    from services import tournament_studio
    if stage is None:
        stage = tournament_studio.current_table_stage(session, int(tournament_id))
    if stage is not None:
        from types import SimpleNamespace
        teams = {team.id: team for team in session.query(TournamentTeam).filter_by(
            tournament_id=int(tournament_id))}
        rows = []
        for standing in tournament_studio.stage_table(session, stage):
            team = teams[standing["id"]]
            if group_id is not None and standing["group_no"] != int(group_id):
                continue
            row = {column.name: getattr(team, column.name) for column in TournamentTeam.__table__.columns}
            row.update(standing, points_adjust=standing["adjustment"])
            rows.append(SimpleNamespace(**row))
        return rows
    q = session.query(TournamentTeam).filter_by(tournament_id=int(tournament_id))
    if group_id is not None:
        q = q.filter(TournamentTeam.group_id == int(group_id))
    rows = q.all()
    from services import standings
    tour = session.get(Tournament, int(tournament_id))
    tiebreak = (getattr(tour, "tiebreak", None) or "nrr") if tour else "nrr"
    matches = []
    if tiebreak in ("h2h", "nrr_wins_h2h"):
        matches = completed_league_matches(session, tournament_id)
    # Tie-break after points: wins then net run-rate, or head-to-head then net
    # run-rate (``Tournament.tiebreak``). NRR is compared unrounded so near-equal
    # teams aren't mis-seeded; ``_nrr`` is the rounded display value.
    return standings.order(
        rows, tiebreak, matches,
        points_win=(tour.points_win if tour else 2) or 0,
        points_tie=(tour.points_tie if tour else 1) or 0,
        points_no_result=(tour.points_no_result if tour else 1) or 0)


def uses_separate_group_tables(tour):
    return (getattr(tour, "league_format", None) == "groups"
            and getattr(tour, "group_points_mode", None) == "separate")


def standings_tables(session, tour):
    """Return (group, rows) pairs in display order, with group=None for a single table."""
    if uses_separate_group_tables(tour):
        groups = (session.query(TournamentGroup).filter_by(tournament_id=tour.id)
                  .order_by(TournamentGroup.sort_order, TournamentGroup.id).all())
        return [(group, points_table(session, tour.id, group_id=group.id))
                for group in groups]
    return [(None, points_table(session, tour.id))]


def completed_league_matches(session, tournament_id, exclude_round=None):
    """Completed league/group fixtures — what the points table is built from."""
    q = (session.query(TournamentMatch)
         .filter_by(tournament_id=int(tournament_id))
         .filter(TournamentMatch.status == "completed")
         .filter(TournamentMatch.stage.in_(("league", "group"))))
    if exclude_round is not None:
        q = q.filter(TournamentMatch.round_no != int(exclude_round))
    return q.all()


def league_progress(session, tournament_id):
    """Return ``(played, total)`` for the league/group-stage fixtures."""
    tid = int(tournament_id)
    base = (session.query(TournamentMatch)
            .filter_by(tournament_id=tid)
            .filter(TournamentMatch.stage.in_(("league", "group"))))
    total = base.count()
    played = base.filter(TournamentMatch.status == "completed").count()
    return played, total


def league_stage_complete(session, tournament_id):
    """True once the league/group stage has fixtures and none remain unplayed.

    Used to tell the admin when a knockout bracket can be seeded from final
    standings rather than partial ones.
    """
    played, total = league_progress(session, tournament_id)
    return total > 0 and played >= total


def _finalize_awards(session, tour):
    """Honours and prizes for a decided final — once, and never fatal."""
    try:
        from services import tournament_awards
        with session.begin_nested():
            tournament_awards.finalize(session, tour)
    except Exception:
        logger.exception("Tournament awards failed for %s",
                         getattr(tour, "id", None))


def _champion_news(session, tour, final):
    """Write the "<team> win <tournament>" CMU News story. Never raises."""
    try:
        if final.tournament_stage_id is not None and tournament_champion(session, final.tournament_id) is None:
            return
        from services.news_service import auto_story
        champ = session.get(TournamentTeam, final.winner_team_id)
        if champ is None:
            return
        loser_id = final.team2_id if final.team1_id == champ.id else final.team1_id
        runner_up = session.get(TournamentTeam, loser_id) if loser_id else None
        t_name = getattr(tour, "name", None) or "the tournament"
        body = [f"{champ.name} are the champions of {t_name}!"]
        if runner_up is not None:
            body.append(f"They beat {runner_up.name} in the final.")
        if final.result_text:
            body.append(final.result_text)
        body.append("Congratulations to the whole squad — see you in the next one.")
        auto_story(session, "tournament_champion", f"tourney:{final.tournament_id}",
                   f"🏆 {champ.name} win {t_name}!", "\n\n".join(body),
                   kicker="Champions")
    except Exception:
        logger.exception("champion news failed for tournament %s", final.tournament_id)


def tournament_champion(session, tournament_id):
    """The ``TournamentTeam`` that won a completed final, or None."""
    tid = int(tournament_id)
    fin = (session.query(TournamentMatch)
           .filter_by(tournament_id=tid, stage="final", status="completed")
           .filter(TournamentMatch.winner_team_id.isnot(None))
           .order_by(TournamentMatch.match_no.desc(), TournamentMatch.id.desc())
           .first())
    if not fin:
        return None
    if fin.tournament_stage_id is not None and session.query(TournamentMatch.id).filter(
        TournamentMatch.tournament_stage_id == fin.tournament_stage_id,
        TournamentMatch.status != "completed"
    ).first():
        return None
    return session.get(TournamentTeam, fin.winner_team_id)


def _stat_rows(session, tournament_id):
    return session.query(TournamentPlayerStats).filter_by(
        tournament_id=int(tournament_id)).all()


def match_scorecards(session, tournament_id, *, stage_id=None, short=False):
    """Yield ``(TournamentMatch, [line, ...])`` for every match with a scorecard.

    The match row comes with the lines because some boards need the *context* a
    bare line doesn't carry — who won, which side each player was on — and
    re-reading the match per line would be a query per player. A scorecard that
    won't parse, or that isn't a list of dicts, is skipped rather than allowed to
    take a whole leaderboard down with it. ``short`` leaves the ball-by-ball rows
    out, which is many times faster (see ``services.scorecard_lines``).
    """
    from sqlalchemy.orm import defer
    from services import scorecard_lines
    tid = int(tournament_id)
    query = (session.query(TournamentMatch)
               .filter_by(tournament_id=tid)
               .order_by(TournamentMatch.id))
    if stage_id is not None:
        query = query.filter_by(tournament_stage_id=stage_id, status="completed")
    matches = query.options(defer(TournamentMatch.scorecard_json)).all()
    for m, raw in zip(matches, scorecard_lines.texts(session, matches)):
        if not raw:
            continue
        try:
            if short:
                card = scorecard_lines.card(raw)
                lines = card and card["lines"]
            else:
                lines = json.loads(raw)
        except Exception:
            logger.exception("Bad scorecard_json on tournament_match %s", m.id)
            continue
        if not isinstance(lines, list):
            logger.warning("scorecard_json on tournament_match %s is not a list", m.id)
            continue
        # Defensive: a stored scorecard could contain non-dict entries; drop them
        # so a single malformed line can't crash the leaderboard build.
        yield m, [line for line in lines if isinstance(line, dict)]


def _innings_lines(session, tournament_id, *, stage_id=None):
    """Yield every per-match player scorecard line for the tournament.

    Unlike the aggregated ``TournamentPlayerStats`` rows (one per player), these
    are *per innings*, so a single batsman's separate knocks (e.g. 120, 118 and
    110 across three matches) each surface as their own entry. Used to build the
    per-innings Highest Score and Best Bowling Figures boards, which should rank
    individual performances rather than collapse each player to a single best.
    """
    for _match, lines in match_scorecards(session, tournament_id, stage_id=stage_id, short=True):
        yield from lines


def _innings_highest_scores(session, tournament_id, limit, *, stage_id=None):
    """Top individual batting innings, one entry per knock (not per player)."""
    entries = []
    for line in _innings_lines(session, tournament_id, stage_id=stage_id):
        if not line.get("batted"):
            continue
        runs = int(line.get("bat_runs", 0) or 0)
        entries.append(SimpleNamespace(
            name=line.get("name"),
            team_name=line.get("team_name"),
            highest_score=runs,
            bat_balls=int(line.get("bat_balls", 0) or 0),
            not_out=not bool(line.get("bat_out")),
        ))
    # Highest runs first; on a tie an unbeaten knock ranks ahead, then fewer balls.
    entries.sort(key=lambda e: (e.highest_score, e.not_out, -e.bat_balls), reverse=True)
    return entries[:limit]


def _innings_best_figures(session, tournament_id, limit, *, stage_id=None):
    """Top individual bowling spells, one entry per spell (not per player)."""
    entries = []
    for line in _innings_lines(session, tournament_id, stage_id=stage_id):
        if not line.get("bowled"):
            continue
        entries.append(SimpleNamespace(
            name=line.get("name"),
            team_name=line.get("team_name"),
            best_bowl_wickets=int(line.get("bowl_wickets", 0) or 0),
            best_bowl_runs=int(line.get("bowl_runs", 0) or 0),
        ))
    # Most wickets first; on a tie fewer runs conceded is the better figure.
    entries.sort(key=lambda e: (e.best_bowl_wickets, -e.best_bowl_runs), reverse=True)
    return entries[:limit]


def _milestone_rows(lines):
    """Aggregate fifties (50–99) and hundreds (100+) per player from innings lines.

    ``lines`` is any iterable of per-innings scorecard dicts (as yielded by
    ``_innings_lines``). A knock of 100+ counts only as a hundred, never also as a
    fifty — matching the scorecard convention that a century isn't double-counted
    as a half-century. Returns a dict keyed by the stable player identity so the
    same player's milestones accumulate across matches. Pure (no DB) for testing.
    """
    agg = {}
    for line in lines:
        if not isinstance(line, dict) or not line.get("batted"):
            continue
        runs = int(line.get("bat_runs", 0) or 0)
        key = _player_identity(line)
        entry = agg.get(key)
        if entry is None:
            entry = {"name": line.get("name"), "team_name": line.get("team_name"),
                     "fifties": 0, "hundreds": 0}
            agg[key] = entry
        # Latest non-empty display snapshots win (mirrors ``_apply_line``).
        if line.get("name"):
            entry["name"] = line["name"]
        if line.get("team_name"):
            entry["team_name"] = line["team_name"]
        if runs >= 100:
            entry["hundreds"] += 1
        elif runs >= 50:
            entry["fifties"] += 1
    return agg


class CareerStats:
    """A player's tournament stats summed over several tournaments.

    Carries the same attribute names as ``TournamentPlayerStats`` so every
    formatter that reads a tournament row (strike rate, economy, average, the
    stat tables) reads this one unchanged. ``seasons`` is how many distinct
    tournaments went into it.
    """
    _SUMMED = ("matches", "bat_innings", "bat_runs", "bat_balls", "bat_fours",
               "bat_sixes", "bat_outs", "bowl_innings", "bowl_wickets",
               "bowl_runs", "bowl_balls", "fifties", "hundreds", "ducks",
               "three_fers", "five_fers", "hattricks", "potm")

    def __init__(self, name=None):
        self.name = name
        self.team_name = None
        for field in self._SUMMED:
            setattr(self, field, 0)
        self.highest_score = 0
        self.highest_score_not_out = False
        self.best_bowl_wickets = 0
        self.best_bowl_runs = -1
        self.seasons = 0
        self.breakdown = []
        self.recorded_counts = {}

    def add(self, row):
        # Keep confirmed awards even when another linked season has gaps.
        # Nested CareerStats can themselves carry a lower bound.
        potm = getattr(row, "potm", None)
        known = (potm if potm is not None
                 else getattr(row, "recorded_counts", {}).get("potm", 0))
        known = int(known or 0)
        previous = (self.potm if self.potm is not None
                    else self.recorded_counts.get("potm", 0))
        if self.potm is None or potm is None:
            if previous + known:
                self.recorded_counts["potm"] = previous + known
        for field in self._SUMMED:
            value = getattr(row, field, None)
            current = getattr(self, field)
            setattr(self, field, None if value is None or current is None
                    else current + int(value))
        score = int(row.highest_score or 0)
        not_out = getattr(row, "highest_score_not_out", None)
        if score > self.highest_score:
            self.highest_score, self.highest_score_not_out = score, not_out
        elif score == self.highest_score:
            self.highest_score_not_out = (True if not_out or self.highest_score_not_out
                                         else None if not_out is None or self.highest_score_not_out is None
                                         else False)
        w = int(row.best_bowl_wickets or 0)
        r = int(row.best_bowl_runs if row.best_bowl_runs is not None else -1)
        if r >= 0 and _better_figure(w, r, self.best_bowl_wickets,
                                     self.best_bowl_runs):
            self.best_bowl_wickets, self.best_bowl_runs = w, r


def career_player_stats(session, tour, row):
    """``row``'s player summed across this season and its linked seasons.

    Which seasons count is ``services.season_archive``'s call: the ones linked
    on the tournament (live tournaments and saved, deleted ones alike), or by
    default every season in the same league. The player is matched by master
    ``player_id`` when the row has one, since a roster id is per team and per
    season; otherwise by name, case-insensitive.

    Returns a ``CareerStats`` whose ``breakdown`` is ``[(season label,
    CareerStats)]``, oldest season first.
    """
    from services import season_archive
    breakdown = season_archive.stat_rows_for(session, tour, row)
    total = CareerStats(row.name)
    for _label, season in breakdown:
        total.add(season)
    total.seasons = len(breakdown)
    total.breakdown = breakdown
    return total


def batting_average(row):
    """Batting average (runs per dismissal), or ``None`` when never dismissed.

    By cricket convention an average is undefined until the batsman has been out
    at least once, so callers should treat ``None`` as "not yet qualified".
    """
    outs = row.bat_outs or 0
    if outs <= 0:
        return None
    return (row.bat_runs or 0) / outs


def _most_runs(row):
    return (row.bat_runs or 0, row.bat_sixes or 0)


def _most_wickets(row):
    return (row.bowl_wickets or 0, -(row.bowl_runs or 0))


def cap_holders(session, tournament_id):
    """``(top run scorer, top wicket taker)`` as in ``stat_leaders``, from one small question."""
    rows = _stat_rows(session, tournament_id)
    return max(rows, key=_most_runs, default=None), max(rows, key=_most_wickets, default=None)


def stat_leaders(session, tournament_id, limit=10, *, stage_id=None):
    """Return a dict of leaderboard lists for the dashboard."""
    from services import tournament_mvp  # imported here: it imports this module
    if stage_id is None:
        rows = _stat_rows(session, tournament_id)
    else:
        matches = session.query(TournamentMatch).filter_by(
            tournament_id=int(tournament_id), tournament_stage_id=stage_id, status="completed"
        ).order_by(TournamentMatch.id).all()
        scorecards = list(_scorecard_player_lines(matches))
        aggregates = _aggregate_player_stats(scorecards, _summary_awards(session, scorecards))
        rows = [SimpleNamespace(**row) for row in aggregates.values()]
    tour = session.get(Tournament, int(tournament_id))
    min_sr = (tour.min_balls_for_sr if tour else 20) or 0
    min_econ = (tour.min_balls_for_econ if tour else 12) or 0

    def top(key, n=limit, reverse=True, filt=None):
        pool = [r for r in rows if (filt is None or filt(r))]
        pool.sort(key=key, reverse=reverse)
        return pool[:n]

    def sr(r):
        return (r.bat_runs / r.bat_balls * 100.0) if r.bat_balls else 0.0

    def econ(r):
        overs = (r.bowl_balls or 0) / 6.0
        return (r.bowl_runs / overs) if overs else 0.0

    # Fifties (50–99) and hundreds (100+) are counted per innings, so a batsman's
    # three separate fifties across matches all tally into one leaderboard row.
    milestones = [SimpleNamespace(**e) for e in
                  _milestone_rows(_innings_lines(session, tournament_id, stage_id=stage_id)).values()]
    most_fifties = sorted((r for r in milestones if r.fifties),
                          key=lambda r: (r.fifties, r.hundreds), reverse=True)[:limit]
    most_hundreds = sorted((r for r in milestones if r.hundreds),
                           key=lambda r: (r.hundreds, r.fifties), reverse=True)[:limit]

    return {
        "most_runs": top(_most_runs),
        "most_wickets": top(_most_wickets),
        "most_sixes": top(lambda r: (r.bat_sixes or 0)),
        "most_fours": top(lambda r: (r.bat_fours or 0)),
        "most_fifties": most_fifties,
        "most_hundreds": most_hundreds,
        # Per-innings boards: rank individual knocks/spells so a batsman's 120,
        # 118 and 110 all appear, not just his single best.
        "highest_score": _innings_highest_scores(session, tournament_id, limit, stage_id=stage_id),
        "best_figure": _innings_best_figures(session, tournament_id, limit, stage_id=stage_id),
        "best_strike_rate": [(r, round(sr(r), 2)) for r in top(
            sr, filt=lambda r: (r.bat_balls or 0) >= min_sr)],
        "best_economy": [(r, round(econ(r), 2)) for r in top(
            econ, reverse=False, filt=lambda r: (r.bowl_balls or 0) >= min_econ)],
        "top_average": [(r, round(batting_average(r), 2)) for r in top(
            lambda r: batting_average(r) or 0.0,
            filt=lambda r: batting_average(r) is not None)],
        # The one board that ranks a whole tournament rather than one column:
        # batting, bowling, results and Player of the Match awards in a single
        # impact-point total. See ``services.tournament_mvp``.
        "mvp": tournament_mvp.mvp_table(session, tournament_id, limit=limit, stage_id=stage_id),
    }
