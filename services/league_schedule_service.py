"""League Tournament schedule generation + fixture management.

This service turns a tournament's participating teams (and groups) into a set of
pre-created ``TournamentMatch`` *fixtures* (``status='scheduled'``) using the
round-robin circle method, and provides the editing + gating helpers used by the
admin panel and the bot.

Design notes
------------
* ``round_robin_rounds`` is pure (no DB) so it is unit-testable on its own.
* Fixtures are real ``TournamentMatch`` rows with ``status='scheduled'``; they
  only start counting toward standings once played (``status='completed'`` with
  ``stage in ('league','group')`` — see ``tournament_service.recompute_standings``).
* "A team can't play again once its match is done" is enforced by the bot gating
  on ``remaining_opponent_names`` / ``find_open_fixture``: a pair can only be
  played while an uncompleted scheduled fixture exists for it.
* A fixture also carries its *venue*: which side is at home, and — when the
  tournament's ``pitch_mode`` says so — the one surface it may be played on.
  See ``assign_fixture_venues`` and ``locked_pitch_for_pair``.
* ``services.pitch_report`` is imported at module level on purpose: it is pure
  Python (no database, no models), so it does not cost the pure-import property
  the note below protects.
"""

import json
import logging
import random
from collections import Counter

from services.pitch_report import PITCH_TYPES
from utils.tournament_time import format_ist, parse_ist_deadline

logger = logging.getLogger(__name__)

# Surfaces the fixture generator may draw from. Same list the host's pitch
# picker offers, so a fixture-locked surface is always one players recognise.
FIXTURE_PITCHES = list(PITCH_TYPES)

# ``Tournament.pitch_mode`` values.
PITCH_MODE_HOST = "host"        # host picks during setup (original behaviour)
PITCH_MODE_FIXTURE = "fixture"  # each fixture carries its own surface
PITCH_MODE_HOME = "home"        # ditto, seeded from the home team's home_pitch
PITCH_MODE_ROUND = "round"      # one shared, balanced surface per league round
PITCH_MODE_TOUR_PREF = "tour_preferred"  # a share of matches on the tournament's list
PITCH_MODE_TEAM_PREF = "team_preferred"  # a share of matches on each team's list
PITCH_MODE_GROUND = "ground"    # three pitches a team that wear (services.home_ground)
PITCH_MODES = (PITCH_MODE_HOST, PITCH_MODE_FIXTURE, PITCH_MODE_HOME, PITCH_MODE_ROUND,
               PITCH_MODE_TOUR_PREF, PITCH_MODE_TEAM_PREF, PITCH_MODE_GROUND)
PREFERRED_MODES = (PITCH_MODE_TOUR_PREF, PITCH_MODE_TEAM_PREF)

# Defaults for the preferred-pitch settings (both editable per tournament).
DEFAULT_PREFERRED_PCT = 80
DEFAULT_PREFERRED_LIMIT = 4


def pitch_locked(tour):
    """True when fixtures — not the host — decide the surface for ``tour``."""
    return (getattr(tour, "pitch_mode", PITCH_MODE_HOST) or PITCH_MODE_HOST) \
        in (PITCH_MODE_FIXTURE, PITCH_MODE_HOME, PITCH_MODE_ROUND, PITCH_MODE_GROUND) + PREFERRED_MODES

# NOTE: SQLAlchemy / model imports are intentionally deferred into the DB-facing
# functions below so the pure ``round_robin_rounds`` helper (and its unit tests)
# can be imported without a database stack installed.


# ──────────────────────────────────────────────────────────────────────
# Pure round-robin generation (no DB)
# ──────────────────────────────────────────────────────────────────────

def round_robin_rounds(team_ids, double=False):
    """Return a list of rounds; each round is a list of ``(a, b)`` pairings.

    Uses the standard circle method: the first slot is fixed and the rest rotate,
    so every team plays exactly once per round. An odd team count gets a ``None``
    bye slot (that team sits out the round); it is the fixed one, which lets
    every team change between home and away in every match. ``double=True``
    appends a second leg with home and away reversed.

    The first side of a pairing is at home (``services.home_order``). Over a
    single leg every team hosts as often as any other (within one match when the
    split cannot be even).
    """
    from services import home_order
    teams = [t for t in team_ids]
    if len(teams) < 2:
        return []
    if len(teams) % 2:
        teams = [None] + teams[1:] + teams[:1]  # bye marker; the first team has the first bye
    n = len(teams)
    half = n // 2
    arr = list(teams)
    rounds = []
    for rno in range(n - 1):
        pairs = []
        for i in range(half):
            a, b = arr[i], arr[n - 1 - i]
            if a is None or b is None:
                continue
            # Alternate down the round, and flip the fixed first seat every other round.
            swap = (rno if i == 0 else i) % 2
            pairs.append((b, a) if swap else (a, b))
        rounds.append(pairs)
        # Rotate everything except the fixed first element.
        arr = [arr[0]] + [arr[-1]] + arr[1:-1]
    if double:
        rounds = rounds + [[(b, a) for (a, b) in pairs] for pairs in rounds]
    return home_order.spread(rounds)


# ──────────────────────────────────────────────────────────────────────
# Per-fixture venue: home side + the surface the match must be played on
# ──────────────────────────────────────────────────────────────────────

def _home_pitch_map(session, tournament_id):
    """``{TournamentTeam.id: home_pitch}`` for teams that declared one."""
    from models import TournamentTeam
    rows = (session.query(TournamentTeam)
            .filter_by(tournament_id=int(tournament_id)).all())
    return {r.id: (r.home_pitch or "").strip() for r in rows
            if (r.home_pitch or "").strip() in FIXTURE_PITCHES}


def pick_pitch(mode, home_team_id=None, home_pitches=None, rng=None):
    """The surface for one fixture, given the tournament's ``pitch_mode``.

    In ``home`` mode the home side's declared ``home_pitch`` wins; a team that
    never declared one falls back to a random surface, so a half-configured
    tournament still produces a complete, playable schedule. With home grounds
    the home side's owner chooses later, so it stays open.
    """
    rng = rng or random
    if mode == PITCH_MODE_GROUND and home_team_id:
        return None
    if mode == PITCH_MODE_HOME and home_team_id and home_pitches:
        declared = home_pitches.get(home_team_id)
        if declared:
            return declared
    return rng.choice(FIXTURE_PITCHES)


# ──────────────────────────────────────────────────────────────────────
# Preferred pitches
# ──────────────────────────────────────────────────────────────────────

def preferred_pct(tour):
    """Share (0–100) of matches a preferred-pitch schedule puts on the list."""
    raw = getattr(tour, "preferred_pitch_pct", None)
    try:
        pct = int(raw) if raw is not None else DEFAULT_PREFERRED_PCT
    except (TypeError, ValueError):
        pct = DEFAULT_PREFERRED_PCT
    return max(0, min(100, pct))


def preferred_limit(tour):
    """How many pitches the tournament — and each team — may prefer."""
    raw = getattr(tour, "preferred_pitch_limit", None)
    try:
        limit = int(raw) if raw is not None else DEFAULT_PREFERRED_LIMIT
    except (TypeError, ValueError):
        limit = DEFAULT_PREFERRED_LIMIT
    return max(1, min(len(FIXTURE_PITCHES), limit))


def parse_pitch_list(raw, limit=None):
    """A clean pitch list from a JSON column (or a list): known names only,
    no duplicates, original order, at most ``limit``. Junk reads as ``[]``."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw) if raw.strip() else []
        except ValueError:
            return []
    if not isinstance(raw, (list, tuple)):
        return []
    out = []
    for name in raw:
        name = str(name or "").strip()
        if name in FIXTURE_PITCHES and name not in out:
            out.append(name)
    return out[:limit] if limit else out


def tour_preferred_pitches(tour):
    """The tournament-wide preferred list."""
    return parse_pitch_list(getattr(tour, "preferred_pitches_json", None),
                            preferred_limit(tour))


def team_preferred_pitches(team, limit=None):
    """A team's preferred list, falling back to its legacy ``home_pitch``."""
    pitches = parse_pitch_list(getattr(team, "preferred_pitches_json", None), limit)
    if not pitches:
        home = (getattr(team, "home_pitch", None) or "").strip()
        if home in FIXTURE_PITCHES:
            pitches = [home]
    return pitches


def team_pitch_label(tour, team):
    """``("Home pitch" | "Preferred pitches", "Green, Dusty")`` or ``None``."""
    if tour is not None and tour.pitch_mode == PITCH_MODE_GROUND:
        from services import home_ground
        return "Home pitches", ", ".join(home_ground.types(team))
    pitches = team_preferred_pitches(team, preferred_limit(tour) if tour else None)
    if not pitches:
        return None
    return ("Home pitch" if len(pitches) == 1 else "Preferred pitches",
            ", ".join(pitches))


def pitch_rule_text(tour):
    """One plain-text line describing how fixture pitches are decided, or None."""
    if not pitch_locked(tour):
        return None
    tail = " — see 🗓️ Fixtures"
    mode = tour.pitch_mode
    pct = preferred_pct(tour)
    if mode == PITCH_MODE_ROUND:
        return "one shared pitch per round; locked once play starts" + tail
    if mode == PITCH_MODE_TOUR_PREF:
        pitches = tour_preferred_pitches(tour)
        if pitches:
            return "%d%% of matches on %s%s" % (pct, ", ".join(pitches), tail)
    elif mode == PITCH_MODE_TEAM_PREF:
        return "%d%% of each team's home matches on its preferred pitches%s" % (
            pct, tail)
    elif mode == PITCH_MODE_GROUND:
        return "every team has three home pitches that wear; its owner picks one for each home match"
    return "fixed per fixture" + tail


def _validated_pitch_list(pitches, limit):
    """Validate a requested list; raise ``ValueError`` rather than trim it."""
    out = []
    for name in pitches or ():
        name = str(name or "").strip()
        if not name:
            continue
        if name not in FIXTURE_PITCHES:
            raise ValueError("Unknown pitch %r. Choose from: %s"
                             % (name, ", ".join(FIXTURE_PITCHES)))
        if name not in out:
            out.append(name)
    if len(out) > limit:
        raise ValueError("Pick at most %d preferred pitch%s (you picked %d)."
                         % (limit, "" if limit == 1 else "es", len(out)))
    return out


def set_tour_preferred_pitches(tour, pitches):
    """Store the tournament-wide list. Caller commits (and re-stamps venues)."""
    clean = _validated_pitch_list(pitches, preferred_limit(tour))
    tour.preferred_pitches_json = json.dumps(clean) if clean else None
    return clean


def set_team_preferred_pitches(tour, team, pitches):
    """Store one team's list (capped by the tournament's limit). Caller commits."""
    clean = _validated_pitch_list(pitches, preferred_limit(tour))
    team.preferred_pitches_json = json.dumps(clean) if clean else None
    return clean


def _quota_wants_preferred(total, preferred, pct):
    """True when the next match should go on a preferred pitch.

    Keeps a running quota rather than rolling dice: after ``n`` matches exactly
    ``round(n * pct / 100)`` (half up) are on the list, so "80%" really means
    four matches in five instead of "anywhere from 60 to 100%".
    """
    return ((total + 1) * pct * 2 + 100) // 200 > preferred


def plan_preferred_pitches(slots, pct, *, pitches=None, rng=None):
    """Pick a surface for every unstamped slot. Pure — no database.

    ``slots`` is a list of dicts with ``id``, ``decider`` (whose quota the match
    counts toward; ``None`` = unconstrained), ``pool`` (that decider's preferred
    pitches for this match) and ``pitch`` (the surface already set, or falsy).
    Slots that already carry a pitch are history: they seed the quota counters
    and the rotation, so filling one new fixture keeps the running share on
    target. Returns ``{id: pitch}`` for the slots that had none.

    Inside the pool the least-used pitch (for that decider) is taken, ties at
    random, so the preferred pitches rotate instead of one hogging the season.
    Off-list matches rotate across the remaining surfaces the same way.
    """
    rng = rng or random
    pitches = list(pitches or FIXTURE_PITCHES)
    counts = {}           # decider -> [matches, on-list matches]
    usage = Counter()     # (decider, pitch) -> matches
    for s in slots:
        if s.get("pitch"):
            usage[(s.get("decider"), s["pitch"])] += 1
            if s.get("decider") is not None:
                c = counts.setdefault(s["decider"], [0, 0])
                c[0] += 1
                c[1] += s["pitch"] in (s.get("pool") or ())
    todo = [s for s in slots if not s.get("pitch")]
    rng.shuffle(todo)
    out = {}
    for s in todo:
        decider = s.get("decider")
        pool = [p for p in (s.get("pool") or ()) if p in pitches]
        if decider is None or not pool:
            choices = pitches
        else:
            c = counts.setdefault(decider, [0, 0])
            others = [p for p in pitches if p not in pool]
            on_list = _quota_wants_preferred(c[0], c[1], pct) or not others
            choices = pool if on_list else others
            c[0] += 1
            c[1] += on_list
        low = min(usage[(decider, p)] for p in choices)
        pick = rng.choice([p for p in choices if usage[(decider, p)] == low])
        usage[(decider, pick)] += 1
        out[s["id"]] = pick
    return out


def _preferred_slot(mode, fx, tour_list, team_lists):
    """``(decider, pool)`` for one fixture under a preferred-pitch mode.

    Team mode: a pitch both sides prefer wins; otherwise the home side's list
    decides (the other side's on a neutral venue or when home has none); with
    no team lists at all the tournament list is used, else anything goes.
    """
    if mode == PITCH_MODE_TEAM_PREF:
        home = fx.home_team_id if fx.home_team_id in (fx.team1_id, fx.team2_id) \
            else None
        first = home or fx.team1_id or fx.team2_id
        second = fx.team2_id if first == fx.team1_id else fx.team1_id
        l1 = team_lists.get(first) or []
        l2 = team_lists.get(second) or []
        shared = [p for p in l1 if p in l2]
        if shared:
            return first, shared
        if l1:
            return first, l1
        if l2:
            return second, l2
    if tour_list:
        return "tour", tour_list
    return None, []


def _assign_preferred_pitches(session, tour, fixtures, overwrite):
    """Stamp the preferred-mode surfaces. Returns the number of pitches set."""
    from models import TournamentTeam
    from services import double_chance
    mode = tour.pitch_mode
    limit = preferred_limit(tour)
    tour_list = tour_preferred_pitches(tour)
    team_lists = {}
    if mode == PITCH_MODE_TEAM_PREF:
        for tt in (session.query(TournamentTeam)
                   .filter_by(tournament_id=tour.id).all()):
            team_lists[tt.id] = team_preferred_pitches(tt, limit)
    slots, by_id = [], {}
    for fx in fixtures:
        from services.tournament_match_settings import playoff_settings, on_neutral_list
        if double_chance.waiting(fx) or on_neutral_list(fx) and playoff_settings(tour).get('pitches'):
            continue
        replan = fx.status == "scheduled" and (
            overwrite or not (fx.pitch_type or "").strip())
        decider, pool = _preferred_slot(mode, fx, tour_list, team_lists)
        slots.append({"id": fx.id, "decider": decider, "pool": pool,
                      "pitch": None if replan else (fx.pitch_type or "").strip()})
        by_id[fx.id] = fx
    changed = 0
    for fid, pitch in plan_preferred_pitches(slots, preferred_pct(tour)).items():
        if by_id[fid].pitch_type != pitch:
            by_id[fid].pitch_type = pitch
            changed += 1
    return changed


def assign_fixture_venues(session, tournament_id, *, overwrite=False):
    """Give every unplayed fixture a home side and a surface. Caller commits.

    Only fixtures that are still ``scheduled`` are touched — a live or completed
    match has already been played on whatever surface it was given, and rewriting
    that would rewrite history. ``overwrite`` re-rolls the *pitch* only: a
    home side an admin chose — including a deliberate "neutral venue" — is never
    overwritten, so re-rolling pitches can't silently undo the home/away edits.
    Returns the number of fields changed.
    """
    from models import Tournament, TournamentMatch
    from services import double_chance, home_ground
    tid = int(tournament_id)
    tour = session.get(Tournament, tid)
    if not tour:
        return 0
    mode = (tour.pitch_mode or PITCH_MODE_HOST)
    home_pitches = _home_pitch_map(session, tid) if mode == PITCH_MODE_HOME else {}
    changed = 0
    for fx in (session.query(TournamentMatch)
               .filter_by(tournament_id=tid, status="scheduled")
               .order_by(TournamentMatch.round_no, TournamentMatch.match_no,
                         TournamentMatch.id).all()):
        # The home side defaults to slot 1 — the round-robin generator already
        # alternates the slots between legs, so this gives a balanced home/away
        # split for free. A dangling reference (the team was swapped out) is
        # always repaired; an empty one is only filled on the ordinary pass, so
        # an explicit re-roll of the pitches leaves "neutral venue" alone.
        dangling = (fx.home_team_id is not None
                    and fx.home_team_id not in (fx.team1_id, fx.team2_id))
        if dangling or (fx.tournament_stage_id is None and fx.home_team_id is None and not overwrite):
            ruled, new_home = double_chance.home_side(session, tour, fx)
            if not ruled:
                new_home = fx.team1_id or fx.team2_id
            if new_home != fx.home_team_id:
                home_ground.release(fx)
                fx.home_team_id = new_home
                changed += 1
        from services.tournament_match_settings import playoff_settings, on_neutral_list
        if double_chance.waiting(fx):
            continue        # no pitch before its home team is known
        playoff_pitches = playoff_settings(tour).get('pitches', [])
        if on_neutral_list(fx) and playoff_pitches:
            if overwrite or not fx.pitch_type:
                fx.pitch_type = random.choice(playoff_pitches)
                changed += 1
            continue
        if mode != PITCH_MODE_GROUND and fx.ground_slot is not None:
            home_ground.release(fx)
        if mode == PITCH_MODE_GROUND and not on_neutral_list(fx) and fx.home_team_id:
            # Its owner chooses. A re-roll takes back only what an admin fixed.
            if overwrite and fx.pitch_type and fx.ground_slot is None:
                fx.pitch_type = None
                changed += 1
            continue
        if mode == PITCH_MODE_HOST:
            # The host picks during setup. Leave existing stamps alone on a
            # normal pass, but an explicit overwrite (an admin switching the
            # mode back) clears them, so a stale surface can't resurface if the
            # mode is later flipped again.
            if overwrite and fx.pitch_type:
                fx.pitch_type = None
                changed += 1
            continue
        if mode == PITCH_MODE_ROUND and fx.stage in LEAGUE_STAGES and fx.round_no:
            continue  # all groups in the same round share a surface
        if mode in PREFERRED_MODES:
            continue  # planned together below, so the quota spans the season
        if overwrite or not (fx.pitch_type or "").strip():
            fx.pitch_type = pick_pitch(PITCH_MODE_FIXTURE if mode == PITCH_MODE_GROUND else mode, fx.home_team_id, home_pitches)
            changed += 1
    if mode == PITCH_MODE_ROUND:
        changed += _assign_round_pitches(session, tour, overwrite=overwrite)
    if mode in PREFERRED_MODES:
        # Every fixture takes part: played and live ones are history that seeds
        # the quota; unplayed ones are (re)stamped.
        changed += _assign_preferred_pitches(
            session, tour,
            (session.query(TournamentMatch).filter_by(tournament_id=tid)
             .order_by(TournamentMatch.round_no, TournamentMatch.match_no,
                       TournamentMatch.id).all()),
            overwrite)
    # The ground each fixture is played at (home stadium / tournament list).
    try:
        from services import tournament_stadiums
        changed += tournament_stadiums.assign_venues(session, tid, overwrite=overwrite)
    except Exception:
        logger.exception("Could not assign fixture stadiums for %s", tid)
    if changed:
        session.flush()
    return changed


def _assign_round_pitches(session, tour, *, overwrite=False):
    """Rotate surfaces by round, preserving the surface of any started round."""
    from models import TournamentMatch
    rows = (session.query(TournamentMatch).filter_by(tournament_id=tour.id)
            .filter(_active_round_scope(session, tour.id), _round_fixture_type(),
                    TournamentMatch.round_no > 0)
            .order_by(TournamentMatch.round_no, TournamentMatch.id).all())
    rounds = {}
    for fx in rows:
        rounds.setdefault((fx.tournament_stage_id, fx.round_no), []).append(fx)
    usage = Counter()
    plans = []
    for (_, rnd), fixtures in rounds.items():
        started = [fx for fx in fixtures if fx.status != "scheduled"]
        frozen = {fx.pitch_type for fx in started}
        if started and (len(frozen) != 1 or not frozen.issubset(FIXTURE_PITCHES)):
            raise ValueError(f"Round {rnd} already started without a shared pitch. Keep its existing pitch mode.")
        existing = next((fx.pitch_type for fx in fixtures if fx.pitch_type in FIXTURE_PITCHES), None)
        pitch = (next(iter(frozen)) if started else
                 existing if existing and not overwrite else None)
        if pitch:
            usage[pitch] += 1
        plans.append((fixtures, pitch))
    changed = 0
    for fixtures, pitch in plans:
        if not pitch:
            low = min(usage[p] for p in FIXTURE_PITCHES)
            pitch = random.choice([p for p in FIXTURE_PITCHES if usage[p] == low])
            usage[pitch] += 1
        for fx in fixtures:
            if fx.status == "scheduled" and fx.pitch_type != pitch:
                fx.pitch_type = pitch
                changed += 1
    return changed


def set_round_pitch(session, tournament_id, round_no, pitch):
    """Change every fixture in a round atomically, before any match starts."""
    from models import Tournament, TournamentMatch
    tour = session.get(Tournament, int(tournament_id))
    if not tour or tour.pitch_mode != PITCH_MODE_ROUND:
        raise ValueError("Choose the shared round pitch mode first.")
    if pitch not in FIXTURE_PITCHES:
        raise ValueError("Choose a valid pitch for the round.")
    from services.tournament_studio import active_stage
    active = active_stage(session, tour.id)
    fixtures = (session.query(TournamentMatch).filter_by(tournament_id=tour.id, round_no=int(round_no),
                         tournament_stage_id=active.id if active else None)
                .filter(_round_fixture_type())
                .order_by(TournamentMatch.id).populate_existing().with_for_update().all())
    if not fixtures or int(round_no) <= 0:
        raise ValueError("Round not found in this tournament.")
    if any(fx.status != "scheduled" for fx in fixtures):
        raise ValueError("This round has started — its pitch is locked.")
    for fx in fixtures:
        fx.pitch_type = pitch
    session.flush()
    return len(fixtures)


def set_fixture_pitch(session, fixture_id, pitch):
    """Pin (or clear, with a falsy ``pitch``) one fixture's surface. Caller commits."""
    from models import Tournament, TournamentMatch
    fx = session.get(TournamentMatch, int(fixture_id))
    if not fx:
        return None
    tour = session.get(Tournament, fx.tournament_id)
    if tour and tour.pitch_mode == PITCH_MODE_ROUND and fx.stage in LEAGUE_STAGES and fx.round_no:
        set_round_pitch(session, tour.id, fx.round_no, pitch)
        return fx
    if fx.status != "scheduled":
        raise ValueError("That match has already been played — its pitch is history.")
    name = (pitch or "").strip()
    if name and name not in FIXTURE_PITCHES:
        raise ValueError("Unknown pitch %r. Choose one of: %s"
                         % (pitch, ", ".join(FIXTURE_PITCHES)))
    from services import home_ground
    home_ground.release(fx)     # fixed by an admin: a fresh, neutral pitch
    fx.pitch_type = name or None
    session.flush()
    return fx


def set_fixture_home(session, fixture_id, team_id):
    """Set which side is at home. Must be one of the fixture's two teams. Caller commits."""
    from models import TournamentMatch
    fx = session.get(TournamentMatch, int(fixture_id))
    if not fx:
        return None
    if fx.tournament_stage_id is not None:
        raise ValueError("Home and away allocations are locked by the published stage plan.")
    if fx.status == "completed":
        raise ValueError("That match has already been played.")
    from services import home_ground
    if str(team_id or "") != str(fx.home_team_id or ""):
        if fx.status != "scheduled" and fx.ground_slot is not None:
            raise ValueError("That match is being played on its home team's pitch.")
        home_ground.release(fx)
    if not team_id:
        fx.home_team_id = None
        session.flush()
        return fx
    tid = int(team_id)
    if tid not in (fx.team1_id, fx.team2_id):
        raise ValueError("The home team must be one of the two teams in the fixture.")
    fx.home_team_id = tid
    session.flush()
    return fx


def home_games(session, tournament_id, now=None, *, lock=False):
    """``(tournament, stage, fixtures, fixed)`` of the league whose home sides can be arranged.

    ``stage`` is None without Tournament Studio. ``fixed`` holds the ids of the
    matches that stay as they are: played, being played, on a match day that has
    opened, or with a pitch both captains were already told. ``lock`` holds the
    rows, so that none of them starts meanwhile.
    """
    from datetime import datetime
    from sqlalchemy.orm import defer
    from models import Tournament, TournamentMatch as F
    from services import home_ground, tournament_studio
    now = now or datetime.utcnow()
    tour = session.get(Tournament, int(tournament_id))
    if tour is None:
        return None, None, [], set()
    stage = tournament_studio.active_stage(session, tour.id) if tournament_studio.is_enabled(session, tour.id) else None
    ask = (session.query(F).options(defer(F.scorecard_json))
           .filter(F.tournament_id == tour.id, F.stage.in_(LEAGUE_STAGES),
                   F.tournament_stage_id == stage.id if stage else F.tournament_stage_id.is_(None)))
    if lock:
        ask = ask.order_by(F.id).with_for_update().populate_existing()
    rows = ask.all()
    rows = [fx for fx in rows if fx.team1_id and fx.team2_id and fx.home_team_id in (fx.team1_id, fx.team2_id)]
    if rows and all(fx.match_day for fx in rows):
        rows.sort(key=lambda fx: (fx.match_day, fx.round_no, fx.match_no, fx.id))
    else:
        rows.sort(key=lambda fx: (fx.round_no, fx.match_no, fx.id))
    fixed = {fx.id for fx in rows if home_ground.told(fx, now)
             or (fx.match_day and fx.opens_at and fx.opens_at <= now)}
    return tour, stage, rows, fixed


def _arranged(fixtures, fixed):
    """``{fixture id: home team}`` after every team takes turns between home and away."""
    from services import home_order
    return home_order.arrange([(fx.id, fx.team1_id, fx.team2_id, fx.home_team_id, fx.id in fixed, fx.match_day)
                               for fx in fixtures])


def home_plan(session, tournament_id, now=None):
    """What the website shows about home and away, or None without league fixtures.

    ``teams`` maps each team to its matches as ``(day or round, at home)`` in
    playing order. ``turn`` is how many matches ``balance_homes`` would move,
    and ``chosen`` how many of those have a pitch their owner picked.
    """
    from services import home_order
    _, _, fixtures, fixed = home_games(session, tournament_id, now)
    if not fixtures:
        return None
    home = _arranged(fixtures, fixed)
    teams, after = {}, {}
    for fx in fixtures:
        for team in (fx.team1_id, fx.team2_id):
            teams.setdefault(team, []).append((fx.match_day or fx.round_no, fx.home_team_id == team))
            after.setdefault(team, []).append(home[fx.id] == team)
    turned = [fx for fx in fixtures if home[fx.id] != fx.home_team_id]
    # The longest row of anybody, an away one before a home one of the same length.
    longest, away, worst = max((home_order.longest([at for _, at in games], side), not side, team)
                               for team, games in teams.items() for side in (True, False))
    return dict(teams=teams, by_day=all(fx.match_day for fx in fixtures), turn=len(turned),
                chosen=sum(fx.ground_slot is not None for fx in turned), worst=worst, worst_home=not away, longest=longest,
                after=max(map(home_order.longest, after.values())))


def balance_homes(session, tournament_id, now=None):
    """Let every team take turns between home and away. Caller commits.

    Who meets whom, and when, stays. Two teams that meet twice are at home once
    each. What ``home_games`` calls fixed counts but never changes, and neither
    do neutral matches. Moving a match to the other side's home re-stamps its
    pitch and ground when those follow the home team. Returns how many moved.
    """
    from models import TournamentTeam
    from services import home_ground
    tour, stage, fixtures, fixed = home_games(session, tournament_id, now, lock=True)
    if tour is None:
        return 0
    home = _arranged(fixtures, fixed)
    changed = [fx for fx in fixtures if fx.home_team_id != home[fx.id]]
    if not changed:
        return 0
    one_ground = bool(stage and stage.config.get("venue"))
    grounds = {t.id: t.home_stadium for t in session.query(TournamentTeam).filter_by(tournament_id=tour.id)}
    for fx in changed:
        if (tour.pitch_mode or PITCH_MODE_HOST) in (PITCH_MODE_HOME, PITCH_MODE_TEAM_PREF):
            fx.pitch_type = None
        home_ground.release(fx)
        if fx.venue and not one_ground and fx.venue == grounds.get(fx.home_team_id):
            fx.venue = None
        fx.home_team_id = home[fx.id]
        if fx.team2_id == fx.home_team_id:      # the home team is named first everywhere
            fx.team1_id, fx.team2_id = fx.team2_id, fx.team1_id
    session.flush()
    assign_fixture_venues(session, tour.id)
    if stage:
        from services import tournament_studio
        tournament_studio._event(session, stage, "home sides arranged", changed=len(changed))
    return len(changed)


def requires_fixture(session, tour):
    """Studio competitions always require a published fixture, even before release."""
    from services.tournament_studio import is_enabled

    return bool(tour.schedule_generated or tour.knockout_generated or is_enabled(session, tour.id))


def fixture_for_pair(session, tournament_id, name1, name2):
    """The earliest open fixture between two team *names*, or None.

    Name-based because the bot's team picker works in names; used during setup
    to read the fixture's locked surface and home side before the match is
    actually reserved at the toss.
    """
    tid = int(tournament_id)
    a = _team_id_by_name(session, tid, name1)
    b = _team_id_by_name(session, tid, name2)
    if not a or not b:
        return None
    return find_open_fixture(session, tid, a, b)


def locked_pitch_for_pair(session, tour, name1, name2, draft=None):
    """``(pitch, home_team_name)`` fixed for this pairing, or ``(None, None)``.

    Returns nothing when the tournament lets the host choose, when there is no
    generated schedule, or when the fixture was never given a surface — every one
    of which means "fall back to the host's pitch picker".
    """
    if not tour:
        return None, None
    if not (tour.schedule_generated or tour.knockout_generated):
        return None, None
    fx = fixture_for_pair(session, tour.id, name1, name2)
    if fx is None:
        return None, None
    from services import home_ground
    from services.tournament_match_settings import is_playoff
    if fx.tournament_stage_id is None and not pitch_locked(tour) and not is_playoff(fx):
        return None, None
    # Home grounds: from here both captains know the pitch, so it is settled now.
    ground = home_ground.take(session, tour, fx)
    if home_ground.on(tour):
        session.commit()
    if draft is not None:
        draft["home_ground"] = ground
        draft["told_fixture_id"] = fx.id if ground else None
    pitch = (fx.pitch_type or "").strip() or None
    home = None
    if fx.home_team_id:
        from models import TournamentTeam
        row = session.get(TournamentTeam, int(fx.home_team_id))
        home = (row.name or "").strip() if row else None
    return pitch, home


# ──────────────────────────────────────────────────────────────────────
# Schedule generation (DB)
# ──────────────────────────────────────────────────────────────────────

PREVIEW_FORMATS = ("one_half_rr", "cross_group_rr")


def draw_balanced_groups(session, tournament_id):
    """Persist a snake-seeded two-group draw; clear only an untouched schedule."""
    from models import Tournament, TournamentTeam, TournamentGroup, TournamentMatch
    from services.cross_group_schedule import seeded_groups
    tour = session.get(Tournament, int(tournament_id))
    if not tour or tour.league_format != "cross_group_rr":
        raise ValueError("Select Two-Group 1.5 RR before drawing groups.")
    from services.tournament_studio import guard_legacy_schedule
    guard_legacy_schedule(session, tournament_id)
    teams = (session.query(TournamentTeam).filter_by(tournament_id=tour.id)
             .order_by(TournamentTeam.sort_order, TournamentTeam.id).all())
    split = seeded_groups([t.id for t in teams])  # validate before any mutation
    if (session.query(TournamentMatch).filter(TournamentMatch.tournament_id == tour.id,
                                            TournamentMatch.status != "scheduled").first()):
        raise ValueError("Reset the tournament before redrawing groups — live or completed matches exist.")
    session.query(TournamentMatch).filter_by(tournament_id=tour.id).delete(synchronize_session=False)
    groups = (session.query(TournamentGroup).filter_by(tournament_id=tour.id)
              .order_by(TournamentGroup.sort_order, TournamentGroup.id).all())
    while len(groups) < 2:
        names = {g.name for g in groups}
        name = next(candidate for candidate in ("Group A", "Group B") if candidate not in names)
        group = TournamentGroup(tournament_id=tour.id, name=name,
                                rr_mode="single", sort_order=len(groups))
        session.add(group)
        session.flush()
        groups.append(group)
    by_id = {t.id: t for t in teams}
    for group, ids in zip(groups[:2], split):
        group.rr_mode = "single"
        for tid in ids:
            by_id[tid].group_id = group.id
    session.flush()
    for group in groups[2:]:
        session.delete(group)
    tour.group_points_mode = "combined"
    tour.schedule_generated = False
    tour.knockout_generated = False
    session.flush()
    return groups[:2]


def preview_schedule(session, tournament_id):
    """Plan a preview format from saved settings and participants, without writes."""
    from models import Tournament, TournamentTeam, TournamentGroup
    from services.partial_round_robin import build_schedule
    tour = session.get(Tournament, int(tournament_id))
    if not tour or tour.league_format not in PREVIEW_FORMATS:
        raise ValueError("Select 1.5 Round Robin or Two-Group 1.5 RR to preview the schedule.")
    from services.tournament_studio import guard_legacy_schedule
    guard_legacy_schedule(session, tournament_id)
    teams = (session.query(TournamentTeam).filter_by(tournament_id=tour.id)
             .order_by(TournamentTeam.sort_order, TournamentTeam.id).all())
    if tour.league_format == "cross_group_rr":
        from services.cross_group_schedule import build_schedule as grouped_schedule
        groups = (session.query(TournamentGroup).filter_by(tournament_id=tour.id)
                  .order_by(TournamentGroup.sort_order, TournamentGroup.id).all())
        if len(groups) != 2 or any(t.group_id not in {g.id for g in groups} for t in teams):
            raise ValueError("Assign every team to exactly two equal groups, or draw balanced groups on Manage.")
        members = [[t.id for t in teams if t.group_id == g.id] for g in groups]
        plan = grouped_schedule(*members)
        plan["groups"] = [{"name": g.name, "team_ids": ids} for g, ids in zip(groups, members)]
        return plan
    return build_schedule([t.id for t in teams], tour.league_match_target)


def generate_schedule(session, tournament_id, *, preview_fingerprint=None):
    """(Re)generate the fixture schedule for a tournament. Caller commits.

    Refuses to run if any match has already been completed (that would orphan
    recorded results); reset the tournament first. Live matches also block
    regeneration. Validates the new plan before replacing scheduled fixtures.
    Returns the number of fixtures created.
    """
    from models import Tournament, TournamentTeam, TournamentGroup, TournamentMatch
    tid = int(tournament_id)
    tour = session.query(Tournament).filter_by(id=tid).with_for_update().first()
    if not tour:
        return 0

    # A Pure Knockout has no league stage — the round-robin generator would delete
    # its bracket and replace it with league fixtures, so refuse here.
    if (tour.knockout_type or "") == "pure_knockout":
        raise ValueError(
            "This is a Pure Knockout tournament — use “Generate bracket” instead "
            "of the league schedule generator.")

    completed = (session.query(TournamentMatch)
                 .filter_by(tournament_id=tid)
                 .filter(TournamentMatch.status == "completed").count())
    if completed:
        raise ValueError(
            "Completed matches exist — reset the tournament before regenerating the schedule.")
    if session.query(TournamentMatch).filter_by(tournament_id=tid, status="live").first():
        raise ValueError("A match is live — finish it before regenerating the schedule.")

    from services.tournament_studio import guard_legacy_schedule
    guard_legacy_schedule(session, tournament_id)
    teams = (session.query(TournamentTeam).filter_by(tournament_id=tid)
             .order_by(TournamentTeam.sort_order, TournamentTeam.id).all())
    fmt = tour.league_format or "single_rr"
    # Build and validate everything before removing a previous schedule.
    plan = preview_schedule(session, tid) if fmt in PREVIEW_FORMATS else None
    if plan and preview_fingerprint is not None and preview_fingerprint != plan["fingerprint"]:
        raise ValueError("The schedule changed since its preview. Preview it again before confirming.")
    batches = []
    if fmt == "groups":
        unassigned = [t.name for t in teams if t.group_id is None]
        if unassigned:
            raise ValueError("Assign every team to a group first. Unassigned: %s"
                             % ", ".join(unassigned))
        groups = (session.query(TournamentGroup).filter_by(tournament_id=tid)
                  .order_by(TournamentGroup.sort_order, TournamentGroup.id).all())
        for group in groups:
            ids = [t.id for t in teams if t.group_id == group.id]
            batches.append((round_robin_rounds(ids, double=group.rr_mode == "double"),
                            "group", group.id))
    else:
        rounds = ([r["pairs"] for r in plan["rounds"]] if plan else
                  round_robin_rounds([t.id for t in teams], double=fmt == "double_rr"))
        batches.append((rounds, "league", None))
    if not any(pairs for rounds, _, _ in batches for pairs in rounds):
        raise ValueError("No fixtures were generated — add at least two teams "
                         "(and, for groups, at least two teams per group).")
    (session.query(TournamentMatch).filter_by(tournament_id=tid)
     .delete(synchronize_session=False))
    match_no = 0
    created = 0

    def _emit(pairs_by_round, *, stage, group_id):
        """Write scheduled TournamentMatch rows for a list of rounds."""
        nonlocal match_no, created
        for rno, pairs in enumerate(pairs_by_round, start=1):
            for (a, b) in pairs:
                match_no += 1
                session.add(TournamentMatch(
                    tournament_id=tid, team1_id=a, team2_id=b,
                    # Slot 1 hosts. The circle method already mirrors the slots
                    # in a double round-robin, so each pair gets one home leg
                    # each without any extra bookkeeping.
                    home_team_id=a,
                    status="scheduled", stage=stage, group_id=group_id,
                    league_phase=plan["rounds"][rno - 1]["phase"] if plan else None,
                    round_no=rno, match_no=match_no))
                created += 1

    for rounds, stage, group_id in batches:
        _emit(rounds, stage=stage, group_id=group_id)
    tour.schedule_generated = True
    tour.knockout_generated = False
    session.flush()
    from services import match_days
    match_days.restart(session, tour)
    # Give every new fixture its surface (a no-op while pitch_mode is "host").
    # The rows were just created, so nothing existing is overwritten.
    assign_fixture_venues(session, tid)
    logger.info("Generated %s fixtures for tournament %s (%s)", created, tid, fmt)
    return created


def generate_series(session, tournament_id, matches):
    """Generate an N-match head-to-head series between the two teams. Caller commits.

    Used by the "Custom Series" format (best-of 3/5/7). Requires exactly two
    participating teams; home/away alternates each match. Fixtures are ordinary
    league rows so the points table (and its leader = series winner) works as
    usual. Refuses to run if a completed match already exists.
    """
    from models import Tournament, TournamentTeam, TournamentMatch
    tid = int(tournament_id)
    n = max(1, min(15, int(matches or 1)))

    if (session.query(TournamentMatch).filter_by(tournament_id=tid)
            .filter(TournamentMatch.status == "completed").count()):
        raise ValueError(
            "Completed matches exist — reset the tournament before regenerating.")

    # Validate the team count BEFORE deleting anything, so a bad call can't wipe
    # the existing schedule and then raise (the create handler swallows the error).
    from services.tournament_studio import guard_legacy_schedule
    guard_legacy_schedule(session, tournament_id)
    teams = (session.query(TournamentTeam).filter_by(tournament_id=tid)
             .order_by(TournamentTeam.sort_order, TournamentTeam.id).all())
    if len(teams) != 2:
        raise ValueError("A custom series needs exactly 2 teams.")
    t1, t2 = teams[0].id, teams[1].id

    (session.query(TournamentMatch).filter_by(tournament_id=tid)
     .filter(TournamentMatch.status != "completed")
     .delete(synchronize_session=False))
    for i in range(n):
        a, b = (t1, t2) if i % 2 == 0 else (t2, t1)
        add_fixture(session, tid, a, b, round_no=i + 1)

    tour = session.get(Tournament, tid)
    if tour:
        tour.schedule_generated = True
    session.flush()
    assign_fixture_venues(session, tid)
    logger.info("Generated %s-match series for tournament %s", n, tid)
    return n


# ──────────────────────────────────────────────────────────────────────
# Fixture editing (DB)
# ──────────────────────────────────────────────────────────────────────

def _require_team(session, tid, team_id):
    """Return the team id if it belongs to this tournament, else raise."""
    from models import TournamentTeam
    if not team_id:
        return None
    tt = (session.query(TournamentTeam)
          .filter_by(id=int(team_id), tournament_id=tid).first())
    if not tt:
        raise ValueError("Team %s is not a participant in this tournament." % team_id)
    return tt.id


def add_fixture(session, tournament_id, team1_id, team2_id, group_id=None, round_no=0):
    """Add a single scheduled fixture. Caller commits.

    Validates that both teams (and the group, if given) belong to this tournament
    so a tampered request can't create cross-tournament links.
    """
    from sqlalchemy import func
    from models import Tournament, TournamentMatch, TournamentGroup
    tid = int(tournament_id)
    tour = session.get(Tournament, tid)
    from services.tournament_studio import guard_legacy_schedule
    guard_legacy_schedule(session, tournament_id)
    t1 = _require_team(session, tid, team1_id)
    t2 = _require_team(session, tid, team2_id)
    if not t1 or not t2:
        raise ValueError("A fixture needs two teams.")
    if t1 == t2:
        raise ValueError("A fixture needs two different teams.")
    gid = int(group_id) if group_id else None
    if gid and not session.query(TournamentGroup).filter_by(
            id=gid, tournament_id=tid).first():
        raise ValueError("Group does not belong to this tournament.")
    stage = "group" if (tour and tour.league_format == "groups") else "league"
    max_no = (session.query(func.max(TournamentMatch.match_no))
              .filter_by(tournament_id=tid).scalar()) or 0
    tm = TournamentMatch(
        tournament_id=tid, team1_id=t1, team2_id=t2, home_team_id=t1,
        status="scheduled", stage=stage, group_id=gid,
        round_no=int(round_no or 0), match_no=max_no + 1)
    session.add(tm)
    session.flush()
    # Fill this one fixture's surface without disturbing the rest of the schedule.
    mode = (tour.pitch_mode or PITCH_MODE_HOST) if tour else PITCH_MODE_HOST
    if mode in PREFERRED_MODES or mode == PITCH_MODE_ROUND:
        # Only blank fixtures are filled, so the rest of the schedule stays put
        # while the new match still counts toward the preferred-pitch quota.
        assign_fixture_venues(session, tid)
    elif mode != PITCH_MODE_HOST:
        tm.pitch_type = pick_pitch(mode, t1, _home_pitch_map(session, tid))
        session.flush()
    return tm


def delete_fixture(session, fixture_id, *, force=False):
    """Delete a fixture from the schedule. Caller commits.

    A *scheduled* fixture simply goes. A *live* or *completed* one only goes with
    ``force=True``, because each takes something with it:

    * live — the match playing it carries on, but its result no longer has this
      row to land on (``record_tournament_match`` falls back to another open
      fixture for the pair, or records nothing).
    * completed — its result leaves the points table, NRR and player stats,
      which are rebuilt without it, and any knockout advancement it caused is
      undone.

    Rows pointing at the fixture are cleared by hand rather than trusting the
    database's ON DELETE rules, which SQLite does not enforce by default.
    Returns the tournament id, or None when the fixture doesn't exist.
    """
    from models import TournamentMatch, TournamentInjury, TournamentMatchReminder
    tm = session.get(TournamentMatch, int(fixture_id))
    if not tm:
        return None
    if tm.tournament_stage_id is not None:
        raise ValueError("Studio fixtures are locked to the published stage plan.")
    if tm.status != "scheduled" and not force:
        raise ValueError("This fixture is %s — tick “force” to delete it anyway."
                         % tm.status)
    tid = tm.tournament_id
    was_completed = tm.status == "completed"
    if was_completed:
        if tm.stage == "final":
            from services.news_service import retract_auto_story
            retract_auto_story(session, f"tourney:{tid}")
        try:
            from services import knockout_service
            knockout_service.retract_bracket(session, tm)
        except Exception:
            logger.exception("retract_bracket failed for fixture %s", tm.id)
        from services import injury_service
        injury_service.undo_fixture(session, tm)

    fid = tm.id
    (session.query(TournamentMatch)
     .filter(TournamentMatch.feeds_winner_to_id == fid)
     .update({TournamentMatch.feeds_winner_to_id: None}, synchronize_session=False))
    (session.query(TournamentMatch)
     .filter(TournamentMatch.feeds_loser_to_id == fid)
     .update({TournamentMatch.feeds_loser_to_id: None}, synchronize_session=False))
    (session.query(TournamentInjury)
     .filter(TournamentInjury.tournament_match_id == fid)
     .update({TournamentInjury.tournament_match_id: None}, synchronize_session=False))
    (session.query(TournamentMatchReminder)
     .filter(TournamentMatchReminder.tournament_match_id == fid)
     .delete(synchronize_session=False))
    session.delete(tm)
    session.flush()
    if was_completed:
        from services.tournament_service import recompute_tournament
        recompute_tournament(session, tid)
    return tid


def swap_fixture_team(session, fixture_id, slot, new_team_id):
    """Replace one side of a *scheduled* fixture. ``slot`` is 1 or 2. Caller commits."""
    from models import TournamentMatch
    tm = (session.query(TournamentMatch).filter_by(id=int(fixture_id))
          .populate_existing().with_for_update().first())
    if not tm:
        return None
    if tm.tournament_stage_id is not None:
        raise ValueError("Studio fixtures are locked to the published stage plan.")
    if tm.status != "scheduled":
        raise ValueError("Only scheduled fixtures can be edited "
                         "(this one is %s)." % tm.status)
    new_id = _require_team(session, tm.tournament_id, new_team_id) if new_team_id else None
    old_id = tm.team1_id if int(slot) == 1 else tm.team2_id
    if int(slot) == 1:
        if new_id and tm.team2_id == new_id:
            raise ValueError("A fixture needs two different teams.")
        tm.team1_id = new_id
    else:
        if new_id and tm.team1_id == new_id:
            raise ValueError("A fixture needs two different teams.")
        tm.team2_id = new_id
    # The home side must stay one of the two teams in the fixture: follow the
    # swap when the replaced team was at home, rather than leaving a dangling id.
    if tm.home_team_id == old_id:
        tm.home_team_id = new_id or tm.team1_id or tm.team2_id
    # The slot write also takes SQLite's write lock. Re-read the selection
    # afterwards so a concurrently saved winner cannot survive a team swap via
    # a stale identity-map value (SQLite ignores the row lock above).
    session.flush()
    session.refresh(tm, attribute_names=['planned_winner_team_id'])
    if tm.planned_winner_team_id not in (tm.team1_id, tm.team2_id):
        tm.planned_winner_team_id = None
    session.flush()
    return tm


def list_fixtures(session, tournament_id):
    """All fixtures (scheduled + completed) ordered for display."""
    from models import TournamentMatch
    return (session.query(TournamentMatch)
            .filter_by(tournament_id=int(tournament_id))
            .order_by(TournamentMatch.round_no, TournamentMatch.match_no,
                      TournamentMatch.id).all())


# ──────────────────────────────────────────────────────────────────────
# Round-by-round play
# ──────────────────────────────────────────────────────────────────────
#
# A generated league can release a rolling window, complete batches, manual
# batches, timed batches or all rounds. Old tournaments retain their window.
# Only the league/group stages are round-locked — a knockout bracket already
# locks itself, because a later round's slots read TBD until the earlier round
# is decided. Fixtures with ``round_no`` 0 (added by hand, or rows that predate
# rounds) are never locked.

LEAGUE_STAGES = ("league", "group")
MATCHDAY = "matchday"  # by the calendar in services.match_days
BATCH_RELEASE_MODES = ("batch", "manual", "scheduled", "phased", MATCHDAY)
RELEASE_MODES = ("rolling", *BATCH_RELEASE_MODES, "all")


def release_mode(tour):
    if getattr(tour, "fixtures_all_at_once", False):
        return "all"
    mode = getattr(tour, "fixture_release_mode", None) or "rolling"
    return mode if mode in RELEASE_MODES else "rolling"


def _active_round_scope(session, tid):
    from models import TournamentMatch
    from services.tournament_studio import active_stage

    stage = active_stage(session, int(tid))
    return TournamentMatch.tournament_stage_id == (stage.id if stage else None)


def _round_fixture_type():
    from sqlalchemy import or_
    from models import TournamentMatch
    return or_(TournamentMatch.stage.in_(LEAGUE_STAGES),
               TournamentMatch.tournament_stage_id.is_not(None))


def last_league_round(session, tournament_id):
    from sqlalchemy import func
    from models import TournamentMatch
    return (session.query(func.max(TournamentMatch.round_no))
            .filter(TournamentMatch.tournament_id == int(tournament_id),
                    _active_round_scope(session, tournament_id),
                    _round_fixture_type()).scalar()) or 0


def configure_release(session, tour, mode, size=3, hours=48, now=None):
    """Save release controls without closing any already released round."""
    from datetime import datetime, timedelta
    if mode not in RELEASE_MODES or mode in ("phased", MATCHDAY):
        raise ValueError("Choose a valid fixture release mode.")
    size, hours = int(size), int(hours)
    if not 1 <= size <= 1000:
        raise ValueError("Choose between 1 and 1000 rounds per batch.")
    if not 1 <= hours <= 1440:
        raise ValueError("Choose a release interval between 1 and 1440 hours.")
    previous = release_mode(tour)
    rnd = current_round(session, tour.id) or 1
    old_end = open_round(session, tour.id)
    end = max(rnd + size - 1, old_end or 0)
    if previous == mode and mode in ("batch", "manual", "scheduled"):
        end = old_end if old_end is not None else (tour.fixture_open_through or end)
    from sqlalchemy import func
    from models import TournamentMatch
    live_round = (session.query(func.max(TournamentMatch.round_no))
                  .filter(TournamentMatch.tournament_id == tour.id,
                          _round_fixture_type(),
                          TournamentMatch.status == "live").scalar()) or 0
    end = max(end, live_round)
    if previous == MATCHDAY:
        from services import match_days
        match_days.clear(session, tour)
    tour.fixtures_all_at_once = mode == "all"
    tour.fixture_release_mode = "rolling" if mode == "all" else mode
    tour.fixture_round_window = size
    tour.fixture_open_through = end
    tour.fixture_batch_hours = hours
    if previous == "phased":
        clear_phased_release(tour)
    if mode == "scheduled":
        if tour.status == "active" and (previous != mode or not tour.fixture_next_release_at):
            tour.fixture_next_release_at = (now or datetime.utcnow()) + timedelta(hours=hours)
    else:
        tour.fixture_next_release_at = None
    session.flush()


def clear_phased_release(tour):
    tour.fixture_initial_round_from = None
    tour.fixture_initial_round_to = None
    tour.fixture_initial_deadline_at = None
    tour.round_deadline_at = None
    tour.round_tracked = 0
    tour.round_reminder_stage = 0


def validate_phased_schedule(session, tour, start, end, *, require_rounds=False):
    last = last_league_round(session, tour.id)
    if (require_rounds and not last) or tour.knockout_type == "pure_knockout":
        raise ValueError("Generate numbered league fixtures before using phased release.")
    if last and end > last:
        raise ValueError(f"The league schedule ends at Round {last}.")
    first = current_round(session, tour.id)
    if (first and first < start) or (not last and start != 1):
        raise ValueError("Finish the earlier league rounds before opening this initial range.")
    return first


def configure_phased_release(session, tour, start, end, deadline, size, hours, now=None):
    """Open a fixed initial range, then release completion-based batches."""
    from datetime import datetime
    from services import tournament_watch
    from models import TournamentMatch

    from services.tournament_studio import guard_legacy_schedule
    guard_legacy_schedule(session, tour.id)
    start, end, size, hours = int(start), int(end), int(size), int(hours)
    if not 1 <= start <= end <= 1000:
        raise ValueError("Choose an initial round range between 1 and 1000.")
    if not 1 <= size <= 1000:
        raise ValueError("Choose between 1 and 1000 rounds per follow-up batch.")
    if not 1 <= hours <= tournament_watch.MAX_ROUND_HOURS:
        raise ValueError(f"Choose between 1 and {tournament_watch.MAX_ROUND_HOURS} hours per follow-up batch.")
    now = now or datetime.utcnow()
    fixed_at = parse_ist_deadline(deadline)
    if fixed_at <= now and fixed_at != tour.fixture_initial_deadline_at:
        raise ValueError("Choose an initial deadline in the future.")
    first = validate_phased_schedule(session, tour, start, end, require_rounds=tour.status == "active")
    previous_end = tour.fixture_initial_round_to if release_mode(tour) == "phased" else None
    same_range = (start, end) == (tour.fixture_initial_round_from, previous_end)
    if previous_end and (tour.fixture_open_through > previous_end or (first and first > previous_end)):
        if not same_range or fixed_at != tour.fixture_initial_deadline_at:
            raise ValueError("The initial range and its deadline are fixed once follow-up rounds open.")
    elif first and first > end:
        raise ValueError(f"Include the first unfinished round (Round {first}) in the initial range.")
    if not same_range:
        started_later = session.query(TournamentMatch.id).filter(
            TournamentMatch.tournament_id == tour.id, TournamentMatch.stage.in_(LEAGUE_STAGES),
            TournamentMatch.round_no > end, TournamentMatch.status != "scheduled").first()
        if started_later:
            raise ValueError("Include any later round that has already started in the initial range.")
        if release_mode(tour) == MATCHDAY:
            from services import match_days
            match_days.clear(session, tour)     # its opening times would keep the rounds locked
        clear_phased_release(tour)
        tour.fixture_open_through = end
    elif first and first > end:
        # Capture the open batch using its current settings before future batches change.
        tournament_watch.update_round_clock(session, tour, now)
    elif fixed_at != tour.fixture_initial_deadline_at:
        tour.round_deadline_at = None
        tour.round_reminder_stage = tournament_watch.STAGE_NONE
    tour.fixtures_all_at_once = False
    tour.fixture_release_mode = "phased"
    tour.fixture_initial_round_from = start
    tour.fixture_initial_round_to = end
    tour.fixture_initial_deadline_at = fixed_at
    tour.fixture_round_window = size
    tour.round_hours = hours
    tour.fixture_next_release_at = None
    if tour.status in ("active", "paused") and first is not None and first <= end:
        tour.round_deadline_at = fixed_at
    session.flush()


def open_next_rounds(session, tour, count=None):
    """Extend the explicit boundary; preserve the current automatic batch."""
    mode = release_mode(tour)
    if mode == "all":
        raise ValueError("All rounds are already open.")
    if mode == "phased":
        raise ValueError("Complete the open matches to release the next batch.")
    if mode == MATCHDAY:
        raise ValueError("Match days decide what is open. Use the Match days page.")
    count = tour.fixture_round_window if count is None else int(count)
    if not 1 <= count <= 1000:
        raise ValueError("Choose between 1 and 1000 additional rounds.")
    end = open_round(session, tour.id)
    last = last_league_round(session, tour.id)
    if end is None or end >= last:
        raise ValueError("There are no more locked rounds to open.")
    tour.fixture_open_through = min(last, end + count)
    if mode == "rolling":
        tour.fixture_release_mode = "manual"
    session.flush()
    return tour.fixture_open_through


def release_scheduled_rounds(session, tour, now=None):
    """Release due batches on the watch job; catch up once after a restart."""
    from datetime import datetime, timedelta
    now = now or datetime.utcnow()
    at = tour.fixture_next_release_at
    if release_mode(tour) != "scheduled" or tour.status != "active":
        return False
    interval = timedelta(hours=max(1, tour.fixture_batch_hours or 48))
    last = last_league_round(session, tour.id)
    before = tour.fixture_open_through or tour.fixture_round_window
    if not last or before >= last:
        tour.fixture_next_release_at = None
        return False
    if not at:
        tour.fixture_next_release_at = now + interval
        return False
    if now < at:
        return False
    batches = (now - at) // interval + 1
    tour.fixture_open_through = min(last, before + batches * tour.fixture_round_window)
    tour.fixture_next_release_at = at + batches * interval if tour.fixture_open_through < last else None
    session.flush()
    return tour.fixture_open_through > before


def current_round(session, tournament_id):
    """The lowest league/group ``round_no`` with an unfinished fixture, or None.

    None means the league stage is over (or there never was one), so nothing is
    round-locked.
    """
    from sqlalchemy import func
    from models import TournamentMatch
    return (session.query(func.min(TournamentMatch.round_no))
            .filter(TournamentMatch.tournament_id == int(tournament_id),
                    _active_round_scope(session, tournament_id),
                    _round_fixture_type(),
                    TournamentMatch.status != "completed",
                    TournamentMatch.round_no > 0)
            .scalar())


def all_at_once(session, tournament_id):
    """True when this tournament releases every fixture at once (no round lock)."""
    from models import Tournament
    tour = session.get(Tournament, int(tournament_id))
    return bool(getattr(tour, "fixtures_all_at_once", False))


def open_round(session, tournament_id):
    """The round fixtures are locked behind, or None when nothing is locked.

    Rolling mode advances after each round; batch mode advances only when the
    whole batch is complete. Manual/scheduled modes use an explicit boundary.
    All-at-once mode returns None. This is the value to hand
    :func:`is_round_locked` whenever the question is "may this be played/shown?".
    ``current_round`` still tracks the earliest unfinished round for recaps;
    ``deadline_round`` supplies a stable deadline key across a whole batch.
    """
    from models import Tournament
    tour = session.get(Tournament, int(tournament_id))
    mode = release_mode(tour)
    if mode == "all":
        return None
    rnd = current_round(session, tournament_id)
    if rnd is None:
        return None
    if mode == MATCHDAY:
        from services import match_days
        return match_days.open_round(session, tour)
    window = max(1, int(getattr(tour, "fixture_round_window", 1) or 1))
    if mode in ("manual", "scheduled"):
        end = tour.fixture_open_through or window
    elif mode in ("batch", "phased"):
        end = tour.fixture_open_through or window
        if rnd > end:
            end += ((rnd - end - 1) // window + 1) * window
    else:
        end = max(rnd + window - 1, tour.fixture_open_through or 0)
    return min(end, last_league_round(session, tournament_id))


def deadline_round(session, tour):
    """Stable deadline key: the batch boundary, or the earliest rolling round."""
    first = current_round(session, tour.id)
    if release_mode(tour) in BATCH_RELEASE_MODES:
        end = open_round(session, tour.id)
        return end if first is not None and end is not None and first <= end else None
    return first


def round_progress(session, tournament_id):
    """``{"round", "rounds", "played", "total"}`` for the open round, or None.

    ``played``/``total`` count the open round's fixtures; ``rounds`` is the
    highest league round, so a header can say "Round 2 of 7 · 3/4 played".
    """
    from models import TournamentMatch
    tid = int(tournament_id)
    rnd = current_round(session, tid)
    if rnd is None:
        return None
    base = (session.query(TournamentMatch)
            .filter(TournamentMatch.tournament_id == tid,
                    _active_round_scope(session, tournament_id),
                    _round_fixture_type()))
    rows = base.filter(TournamentMatch.round_no == rnd).all()
    rounds = last_league_round(session, tid) or rnd
    return {"round": int(rnd), "rounds": int(rounds),
            "played": sum(1 for r in rows if r.status == "completed"),
            "total": len(rows)}


def round_summaries(session, tournament_id):
    """Admin progress cards include locked rounds and their shared pitch."""
    from models import TournamentMatch
    end = open_round(session, tournament_id)
    from sqlalchemy.orm import defer
    rows = (session.query(TournamentMatch).options(defer(TournamentMatch.scorecard_json))
            .filter_by(tournament_id=int(tournament_id))
            .filter(_active_round_scope(session, tournament_id),
                    _round_fixture_type())
            .order_by(TournamentMatch.round_no, TournamentMatch.id).all())
    rounds = {}
    for fx in rows:
        rounds.setdefault(fx.round_no or 0, []).append(fx)
    out = {}
    for rnd, fixtures in rounds.items():
        played = sum(fx.status == "completed" for fx in fixtures)
        started = any(fx.status != "scheduled" for fx in fixtures)
        state = ("Completed" if played == len(fixtures) else
                 "In Progress" if started else "Locked" if rnd and end is not None and rnd > end else "Open")
        pitches = {fx.pitch_type for fx in fixtures}
        out[rnd] = {"status": state, "played": played, "total": len(fixtures),
                    "phase": fixtures[0].league_phase,
                    "pitch": next(iter(pitches)) if len(pitches) == 1 else None,
                    "pitch_locked": started}
    return out


def is_round_locked(fx, open_round):
    """True when ``fx`` belongs to a day or league round that hasn't opened yet."""
    from datetime import datetime
    opens = getattr(fx, "opens_at", None)
    if opens is not None and fx.status == "scheduled" and opens > datetime.utcnow():
        return True
    if fx is None or open_round is None or (fx.tournament_stage_id and fx.status == "completed"):
        return False
    if fx.tournament_stage_id is None and (fx.stage or "") not in LEAGUE_STAGES:
        return False
    rno = int(fx.round_no or 0)
    return rno > 0 and rno > int(open_round)


def _calendar(session, tid):
    """True when match days are on and have dates: a match without one waits for it."""
    from models import Tournament, TournamentMatchDay
    return (release_mode(session.get(Tournament, int(tid))) == MATCHDAY
            and session.query(TournamentMatchDay.day_no).filter_by(tournament_id=int(tid)).first() is not None)


def fixture_in_open_round(session, fx):
    """True when ``fx`` may be played (or simulated) right now."""
    if fx.tournament_stage_id is not None:
        from services.tournament_studio import active_stage
        stage = active_stage(session, fx.tournament_id)
        if stage is None or stage.id != fx.tournament_stage_id:
            return False
    if fx.status == "scheduled" and fx.match_day is None and _calendar(session, fx.tournament_id):
        return False
    return not is_round_locked(fx, open_round(session, fx.tournament_id))


def _open_round_filter(session, tid):
    """SQL clause keeping knockout rows, round-0 rows and the open league round.

    With match days on, whatever its day has not opened yet is out as well.
    """
    from datetime import datetime
    from sqlalchemy import and_, or_
    from models import Tournament, TournamentMatch
    rnd = open_round(session, tid)
    undated = TournamentMatch.opens_at.is_(None)
    if _calendar(session, tid):
        undated = and_(undated, TournamentMatch.status != "scheduled")
    by_day = (or_(undated, TournamentMatch.opens_at <= datetime.utcnow())
              if release_mode(session.get(Tournament, int(tid))) == MATCHDAY else None)
    if rnd is None:
        return by_day
    by_round = or_(and_(TournamentMatch.tournament_stage_id.is_(None),
                        TournamentMatch.stage.notin_(LEAGUE_STAGES)),
                   TournamentMatch.round_no <= rnd)
    return by_round if by_day is None else and_(by_day, by_round)


def split_open_round(session, tournament_id, fixtures):
    """``(visible, locked_count, progress)`` for a fixture list about to be shown.

    ``visible`` drops the fixtures of league rounds that haven't opened yet —
    the schedule is released one round at a time — and ``locked_count`` says how
    many were held back. ``progress`` is :func:`round_progress` (or None).

    A tournament that releases every fixture at once shows them all, with no
    round banner: ``(fixtures, 0, None)``.
    """
    if all_at_once(session, tournament_id):
        return list(fixtures), 0, None
    progress = round_progress(session, tournament_id)
    rnd = open_round(session, tournament_id)
    if progress:
        from models import Tournament
        tour = session.get(Tournament, int(tournament_id))
        progress["open_through"] = rnd
        progress["release_mode"] = release_mode(tour)
        progress["awaiting_release"] = progress["round"] > rnd
        if progress["release_mode"] == "phased":
            from services import tournament_watch
            progress["deadline_at"] = tournament_watch.phased_deadline(session, tour, rnd, progress["round"])
        elif progress["release_mode"] == MATCHDAY:
            from services import match_days
            progress["day_banner"] = match_days.banner(session, tour)
    visible = [fx for fx in fixtures if not is_round_locked(fx, rnd)]
    return visible, len(fixtures) - len(visible), progress


def with_locked(session, tournament_id, fixtures):
    """``(open, still locked, progress)``: a list shows both, so everybody can see what comes.
    Only the open ones may be played (:func:`fixture_in_open_round`)."""
    fixtures = list(fixtures)
    visible, _count, progress = split_open_round(session, tournament_id, fixtures)
    there = {id(fx) for fx in visible}
    waiting = [fx for fx in fixtures if id(fx) not in there]
    waiting.sort(key=lambda fx: (getattr(fx, "opens_at", None) is None, getattr(fx, "opens_at", None) or 0, fx.match_no or 0))
    return visible, waiting, progress


def opening_words(fx):
    """What stands behind the 🔒 of a match that isn't open yet."""
    opens = getattr(fx, "opens_at", None)
    return f"opens {format_ist(opens, '%d %b, %H:%M')}" if opens else "opens later"


def round_banner(progress, locked_count, tour=None):
    """One plain-text line describing the open round, or "" when there is none.

    With ``tour``, include the open deadline in IST and the time remaining.
    """
    if not progress and tour and release_mode(tour) == MATCHDAY and tour.status != "completed":
        from sqlalchemy.orm import object_session
        from services import match_days
        return match_days.banner(object_session(tour), tour)  # the playoffs
    if not progress:
        if tour and release_mode(tour) == "all" and tour.round_tracked > 0 and tour.round_deadline_at:
            from services.tournament_watch import deadline_text
            return f"Round {tour.round_tracked} · {deadline_text(tour)}"
        return ""
    if progress.get("day_banner"):
        return progress["day_banner"]
    if progress.get("awaiting_release"):
        text = f"Rounds through {progress['open_through']} complete · waiting for the next batch to open"
        if tour and tour.fixture_next_release_at:
            text += f" · Next release {format_ist(tour.fixture_next_release_at)}"
        return text
    text = (f"Round {progress['round']} of {progress['rounds']} · "
            f"{progress['played']}/{progress['total']} played")
    phased_initial = (tour and progress.get("release_mode") == "phased"
                      and progress["open_through"] == tour.fixture_initial_round_to)
    if phased_initial:
        text += f" · Initial rounds {tour.fixture_initial_round_from}–{tour.fixture_initial_round_to} open"
    elif progress.get("open_through", progress["round"]) > progress["round"]:
        text += f" · Rounds {progress['round']}–{progress['open_through']} open"
    if tour is not None:
        from services.tournament_watch import deadline_text, format_deadline
        if progress.get("release_mode") == "phased":
            left = format_deadline(progress["deadline_at"])
        else:
            left = deadline_text(tour)
        if left:
            text += f" · {left}"
        if tour.fixture_next_release_at:
            text += f" · Next release {format_ist(tour.fixture_next_release_at)}"
    if locked_count:
        rule = {"batch": "when the whole batch finishes", "phased": "when the whole batch finishes",
                "manual": "when the admin opens them",
                "scheduled": "on the release schedule"}.get(progress.get("release_mode"), "as each round finishes")
        text += (f" · 🔒 {locked_count} match{'es' if locked_count != 1 else ''}"
                 f" in later rounds unlock {rule}")
        if tour and progress.get("release_mode") == "phased":
            size = tour.fixture_round_window
            text += f" · {size} round{'s' if size != 1 else ''} per follow-up batch, {tour.round_hours}h each"
    return text


def locked_fixture_for_pair(session, tournament_id, team1_id, team2_id):
    """The earliest open fixture for a pair, ignoring the round lock, or None.

    Used to explain a refusal: "that fixture is in Round 3 — Round 2 is still
    being played."
    """
    return find_open_fixture(session, tournament_id, team1_id, team2_id,
                             include_locked=True)


def round_lock_message(session, tournament_id, team1_id, team2_id):
    """A player-facing reason this pair can't play yet, or None."""
    fx = locked_fixture_for_pair(session, tournament_id, team1_id, team2_id)
    rnd = open_round(session, tournament_id)
    if fx is None or not is_round_locked(fx, rnd):
        return None
    first = current_round(session, tournament_id)
    from models import Tournament
    mode = release_mode(session.get(Tournament, int(tournament_id)))
    if mode == MATCHDAY and fx.opens_at:
        from services import match_days
        return f"That match is on {match_days.label(fx)}. {match_days.opens_words(session, session.get(Tournament, int(tournament_id)), fx)}"
    action = {"batch": "Finish the whole batch to open the next one.",
              "phased": "Finish the whole batch to open the next one.",
              "manual": "Wait for the admin to open the next batch.",
              "scheduled": "Wait for the scheduled release or an admin opening."}.get(
                  mode, f"Finish Round {first} to advance the open rounds.")
    return f"That fixture is in Round {fx.round_no} — rounds through {rnd} are open. {action}"


# ──────────────────────────────────────────────────────────────────────
# Gating helpers (used by the bot)
# ──────────────────────────────────────────────────────────────────────

def find_open_fixture(session, tournament_id, team1_id, team2_id,
                      include_locked=False):
    """The earliest uncompleted scheduled fixture for an (unordered) pair, or None.

    League fixtures in a round that hasn't opened yet are skipped unless
    ``include_locked``.
    """
    from sqlalchemy import or_, and_
    from models import TournamentMatch
    tid = int(tournament_id)
    a, b = int(team1_id), int(team2_id)
    q = (session.query(TournamentMatch)
         .filter_by(tournament_id=tid)
         .filter(TournamentMatch.status != "completed")
         .filter(or_(
             and_(TournamentMatch.team1_id == a, TournamentMatch.team2_id == b),
             and_(TournamentMatch.team1_id == b, TournamentMatch.team2_id == a))))
    if not include_locked:
        clause = _open_round_filter(session, tid)
        if clause is not None:
            q = q.filter(clause)
    fx = q.order_by(TournamentMatch.round_no, TournamentMatch.match_no).first()
    if fx is None and not include_locked:
        # Nothing unplayed — but a fixture settled by /tsim can still be played
        # for real, and the real result then replaces the simulated one.
        fx = replayable_fixture(session, tid, a, b)
    return fx


def _replay_allowed(session, fx, tour=None):
    """True when the simulated result on ``fx`` may still be overwritten.

    Not once something has been built on top of it: a knockout fixture whose
    next round has started, or a league fixture once the playoffs were drawn
    from the standings it helped decide.
    """
    from models import Tournament, TournamentMatch
    if fx is None or fx.status != "completed" or not fx.is_simulated:
        return False
    if fx.tournament_stage_id is not None:
        from services.tournament_studio import active_stage
        active = active_stage(session, fx.tournament_id)
        if active is None or active.id != fx.tournament_stage_id:
            return False
    if (fx.stage or "") in LEAGUE_STAGES:
        tour = tour or session.get(Tournament, fx.tournament_id)
        return not (tour and tour.knockout_generated)
    if fx.stage == "final":
        # Prizes already paid to the simulated champion can't be clawed back.
        tour = tour or session.get(Tournament, fx.tournament_id)
        if tour is not None and tour.awards_given_at:
            return False
    for nid in (fx.feeds_winner_to_id, fx.feeds_loser_to_id):
        nxt = session.get(TournamentMatch, nid) if nid else None
        if nxt is not None and nxt.status != "scheduled":
            return False
    return True


# How long a replay claim holds a simulated fixture. A replay that ends without
# releasing it (a crash, a lost cleanup) must not lock the fixture for good, so
# a claim this old counts as abandoned — the same grace heal_live_fixtures gives
# a "live" fixture whose match died.
REPLAY_CLAIM_MINUTES = 180


def _replay_claim_free():
    """SQL clause: no replay holds the fixture (never claimed, or claim lapsed)."""
    from datetime import datetime, timedelta
    from sqlalchemy import or_
    from models import TournamentMatch
    cutoff = datetime.utcnow() - timedelta(minutes=REPLAY_CLAIM_MINUTES)
    return or_(TournamentMatch.replay_claimed_at.is_(None),
               TournamentMatch.replay_claimed_at < cutoff)


def _replayable_query(session, tid, include_claimed=False):
    """Simulated, completed fixtures of a tournament in the rounds open now.

    One a replay is already being played for is left out unless
    ``include_claimed`` — which only the recording of that replay asks for.
    """
    from models import TournamentMatch
    q = (session.query(TournamentMatch)
         .filter_by(tournament_id=int(tid), status="completed")
         .filter(TournamentMatch.is_simulated.is_(True)))
    if not include_claimed:
        q = q.filter(_replay_claim_free())
    clause = _open_round_filter(session, tid)
    if clause is not None:
        q = q.filter(clause)
    return q.order_by(TournamentMatch.round_no, TournamentMatch.match_no)


def replayable_fixture(session, tournament_id, team1_id, team2_id,
                       include_claimed=False):
    """A fixture for this pair that was settled by /tsim and can still be played.

    The simulated result stays on the table while the replay is played; the
    real result overwrites it when the match is recorded
    (``tournament_service.record_tournament_match``). An abandoned replay
    leaves it exactly as it was. None when there is no such fixture, or when a
    replay of it is already under way (unless ``include_claimed``).
    """
    from sqlalchemy import or_, and_
    from models import TournamentMatch
    a, b = int(team1_id), int(team2_id)
    rows = (_replayable_query(session, tournament_id, include_claimed)
            .filter(or_(
                and_(TournamentMatch.team1_id == a, TournamentMatch.team2_id == b),
                and_(TournamentMatch.team1_id == b, TournamentMatch.team2_id == a)))
            .all())
    return next((fx for fx in rows if _replay_allowed(session, fx)), None)


def _team_id_by_name(session, tid, name):
    """Return the TournamentTeam id with this name in the tournament, or None."""
    from models import TournamentTeam
    tt = (session.query(TournamentTeam).filter_by(tournament_id=tid)
          .filter(TournamentTeam.name == name).first())
    return tt.id if tt else None


def reserve_fixture(session, tournament_id, team1_id, team2_id):
    """Atomically claim the earliest *scheduled* fixture for a pair (scheduled->live).

    Returns the reserved ``TournamentMatch`` or None when there's no open fixture
    or another draft just claimed it. The claim is an ``UPDATE ... WHERE
    status='scheduled'`` so two concurrent drafts can't both reserve the same
    fixture. Caller commits.
    """
    from sqlalchemy import or_, and_
    from models import Tournament, TournamentMatch
    tid = int(tournament_id)
    a, b = int(team1_id), int(team2_id)
    from services import tournament_studio
    if tournament_studio.is_enabled(session, tid):
        tournament_studio._lock(session, tid)
    q = (session.query(TournamentMatch)
         .filter_by(tournament_id=tid, status="scheduled")
         .filter(or_(
             and_(TournamentMatch.team1_id == a, TournamentMatch.team2_id == b),
             and_(TournamentMatch.team1_id == b, TournamentMatch.team2_id == a))))
    clause = _open_round_filter(session, tid)
    if clause is not None:
        q = q.filter(clause)
    fx = q.order_by(TournamentMatch.round_no, TournamentMatch.match_no).first()
    if not fx:
        return _claim_replay(session, tid, a, b)
    from services.tournament_prize_splits import lock_splits
    tour = session.get(Tournament, tid)
    if tour:
        lock_splits(session, tour)
    claimed = (session.query(TournamentMatch)
               .filter(TournamentMatch.id == fx.id,
                       TournamentMatch.status == "scheduled")
               .update({TournamentMatch.status: "live"}, synchronize_session=False))
    if not claimed:
        return None
    session.flush()
    session.refresh(fx)
    return fx


def _claim_replay(session, tid, a, b):
    """Claim a simulated fixture for a replay, atomically; the fixture or None.

    A simulated fixture is replayed in place: it keeps its status (and so its
    result on the table) until the real match is recorded over it. What stops
    two drafts replaying it at once is ``replay_claimed_at``, set by an
    ``UPDATE ... WHERE`` the claim is free — the same compare-and-set
    ``reserve_fixture`` does on ``status`` for an unplayed fixture.
    """
    from datetime import datetime
    from models import Tournament, TournamentMatch
    fx = replayable_fixture(session, tid, a, b)
    if fx is None:
        return None
    from services.tournament_prize_splits import lock_splits
    tour = session.get(Tournament, tid)
    if tour:
        lock_splits(session, tour)
    claimed = (session.query(TournamentMatch)
               .filter(TournamentMatch.id == fx.id,
                       TournamentMatch.status == "completed",
                       TournamentMatch.is_simulated.is_(True),
                       _replay_claim_free())
               .update({TournamentMatch.replay_claimed_at: datetime.utcnow()},
                       synchronize_session=False))
    if not claimed:
        return None
    session.flush()
    session.refresh(fx)
    return fx


def reserve_fixture_by_names(session, tournament_id, name1, name2):
    """Name-based wrapper around ``reserve_fixture`` for the bot draft flow."""
    tid = int(tournament_id)
    a = _team_id_by_name(session, tid, name1)
    b = _team_id_by_name(session, tid, name2)
    if not a or not b:
        return None
    return reserve_fixture(session, tid, a, b)


def bind_fixture_match(session, fixture_id, match_id):
    """Record which live ``Match`` is playing a reserved fixture. Caller commits.

    ``reserve_fixture`` claims the row before the match exists, so the fixture
    sits 'live' with nothing on it pointing at the game being played. Writing the
    match id here closes that gap, and is what lets ``heal_live_fixtures`` tell a
    fixture whose match is still in progress from one whose match ended without
    ever recording a result.

    Only fills a fixture that is actually reserved and unbound, so it can never
    overwrite the match id of a completed result.
    """
    from models import Tournament, TournamentMatch
    if not fixture_id or not match_id:
        return None
    fx = session.get(TournamentMatch, int(fixture_id))
    if fx is None or fx.status != "live" or fx.match_id:
        return None
    from services.tournament_prize_splits import lock_splits
    tour = session.get(Tournament, fx.tournament_id)
    if tour:
        lock_splits(session, tour)
    fx.match_id = int(match_id)
    session.flush()
    return fx


# ``Match`` statuses that mean the game is over. Healing keys off this list
# rather than off "not currently active" on purpose: an unrecognised status is
# left alone, so a flow that parks a match in some state this module has never
# heard of can never have its fixture pulled out from under it.
_MATCH_ENDED = ("completed", "abandoned", "expired", "cancelled", "forfeit")


def heal_live_fixtures(session, tournament_id=None, grace_minutes=180):
    """Revert fixtures stuck on 'live' to 'scheduled'. Returns the healed rows.

    A fixture goes 'live' when two teams launch their match and 'completed' when
    the result is recorded. Any path that ends a match without recording — a
    crash mid-innings, a bot restart, a recording that found no open fixture —
    leaves it on 'live', where every view of the tournament keeps reporting a
    finished match as still in progress.

    A fixture is only healed when the match behind it has demonstrably ended:

    * its bound ``Match`` row is gone, or has reached a terminal status; or
    * it has no bound match at all and has been 'live' longer than
      ``grace_minutes`` (old fixtures reserved before match binding existed, and
      matches that died between reserving and launching).

    A completed fixture is never touched, and neither is one whose match is still
    being played, however long it has been running. Caller commits.
    """
    from datetime import datetime, timedelta
    from models import Match, TournamentMatch

    q = (session.query(TournamentMatch)
         .filter(TournamentMatch.status == "live"))
    if tournament_id is not None:
        q = q.filter(TournamentMatch.tournament_id == int(tournament_id))
    live = q.all()
    if not live:
        return []

    cutoff = datetime.utcnow() - timedelta(minutes=max(0, int(grace_minutes)))
    match_ids = {fx.match_id for fx in live if fx.match_id}
    matches = {}
    if match_ids:
        matches = {m.id: m for m in
                   session.query(Match).filter(Match.id.in_(match_ids)).all()}

    healed = []
    for fx in live:
        if fx.match_id:
            m = matches.get(fx.match_id)
            if m is not None and (m.status or "") not in _MATCH_ENDED:
                continue  # still being played — leave it alone
            reason = "match missing" if m is None else f"match {m.status}"
        else:
            started = fx.created_at or datetime.utcnow()
            if started > cutoff:
                continue  # just reserved; give the match time to start
            reason = f"no match bound for over {grace_minutes} minutes"
        fx.status = "scheduled"
        fx.match_id = None
        fx._heal_reason = reason  # transient, for the caller's report
        healed.append(fx)
        logger.info("Healed stale live fixture %s in tournament %s (%s)",
                    fx.id, fx.tournament_id, reason)
    if healed:
        session.flush()
    return healed


def release_fixture(session, fixture_id, *, match_id=None):
    """Revert a reserved fixture (live -> scheduled) when a match is abandoned.

    Clears the bound match id along with the status: the fixture is open again,
    and the match that reserved it is not the one that will eventually fill it.
    No-ops if the fixture isn't currently ``live`` (e.g. already completed or
    released). A simulated fixture reserved for a replay keeps its result and
    only gives up the replay claim. Caller commits.
    """
    from models import TournamentMatch
    if not fixture_id:
        return
    if match_id is not None:
        from services.tournament_live_reset import was_reset_attempt
        (session.query(TournamentMatch).filter_by(id=int(fixture_id))
         .with_for_update().first())
        if was_reset_attempt(session, fixture_id, match_id):
            return
    (session.query(TournamentMatch)
     .filter(TournamentMatch.id == int(fixture_id),
             TournamentMatch.status == "live")
     .update({TournamentMatch.status: "scheduled", TournamentMatch.match_id: None},
             synchronize_session=False))
    (session.query(TournamentMatch)
     .filter(TournamentMatch.id == int(fixture_id),
             TournamentMatch.status == "completed",
             TournamentMatch.is_simulated.is_(True))
     .update({TournamentMatch.replay_claimed_at: None},
             synchronize_session=False))
    session.flush()


def remaining_opponents(session, tournament_id, tournament_team_id):
    """Set of TournamentTeam ids with an open fixture vs this team this round.

    A fixture settled by /tsim that can still be replayed counts as open.
    """
    from sqlalchemy import or_
    from models import TournamentMatch
    tid = int(tournament_id)
    ttid = int(tournament_team_id)
    q = (session.query(TournamentMatch)
         .filter_by(tournament_id=tid)
         .filter(TournamentMatch.status != "completed")
         .filter(or_(TournamentMatch.team1_id == ttid,
                     TournamentMatch.team2_id == ttid)))
    clause = _open_round_filter(session, tid)
    if clause is not None:
        q = q.filter(clause)
    rows = q.all()
    rows += [m for m in (_replayable_query(session, tid)
                         .filter(or_(TournamentMatch.team1_id == ttid,
                                     TournamentMatch.team2_id == ttid)).all())
             if _replay_allowed(session, m)]
    opp = set()
    for m in rows:
        if m.team1_id == ttid and m.team2_id:
            opp.add(m.team2_id)
        elif m.team2_id == ttid and m.team1_id:
            opp.add(m.team1_id)
    return opp


def remaining_opponent_names(session, tournament_id, team_name):
    """Set of opponent team *names* with an open fixture vs ``team_name``.

    The bot's team picker works with names, so this maps the id-based gate to the
    name space. Returns an empty set if the team has no remaining fixtures.
    """
    from models import TournamentTeam
    tid = int(tournament_id)
    tt = (session.query(TournamentTeam)
          .filter_by(tournament_id=tid)
          .filter(TournamentTeam.name == team_name).first())
    if not tt:
        return set()
    opp_ids = remaining_opponents(session, tid, tt.id)
    if not opp_ids:
        return set()
    rows = (session.query(TournamentTeam)
            .filter(TournamentTeam.id.in_(opp_ids)).all())
    return {(r.name or "").strip() for r in rows if (r.name or "").strip()}
