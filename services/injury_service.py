"""Cricket injuries for a Challenge League Tournament.

Off by default. When a tournament has ``injuries_enabled``, finishing one of its
matches can leave a player carrying a knock that rules them out of their team's
next few tournament matches — they simply cannot be picked in the XI until they
are fit again.

How an injury is decided
------------------------
The victim is drawn from the players who actually did the work in that match,
weighted by workload: a bowler who sent down four overs is far likelier to pull
up sore than a batter who faced two balls, and someone who neither batted nor
bowled is never picked. What they were doing then decides the *kind* of injury —
a side strain is a bowler's injury, a concussion is a batter's — so the news
reads like something that happened in the match just played.

Severity is a three-rung ladder (niggle → strain → serious) weighted heavily
towards the minor end, and the tournament's ``injury_max_matches`` is a hard
ceiling on the layoff. The default ladder tops out at 3 matches.

Rules that hold no matter what the dice say
-------------------------------------------
* A team is never injured below a fieldable XI. If a knock would leave fewer
  than 11 fit players in the squad, it is not applied — the tournament must
  stay playable.
* Nobody is injured twice over. An already-injured player is not in the pool.
* Only Challenge League tournaments generate injuries. A Lets Play tournament's
  "team" is a person playing their own roster, which this does not model.
* Counting down and rolling both happen inside the match-recording transaction,
  which is idempotent on ``match_id`` — so a replayed finalize cannot serve a
  match twice or injure a second player.
* Every settled result serves a match: played, simulated, imported or typed in
  by an admin. Only played ones can hurt somebody.
* Removing a result takes back what it did (``undo_fixture``): injuries from it
  disappear and the matches served in it are owed again.
* A player who left a match hurt is that team's casualty for it. He goes on the
  list; nobody else in the team is rolled for.
"""

import json
import logging
import random
from datetime import datetime, timedelta

from models import Tournament, TournamentTeam, TournamentInjury

logger = logging.getLogger(__name__)

# A squad must always be able to field this many fit players.
XI_SIZE = 11

# Severity ladder: (key, label, matches out, weight). Weighted hard towards the
# minor end — a tournament where every knock is a three-match layoff stops being
# cricket and starts being attrition.
SEVERITIES = (
    ("niggle", "Niggle", 1, 55),
    ("strain", "Strain", 2, 30),
    ("serious", "Serious", 3, 15),
)
_SEVERITY_LABEL = {key: label for key, label, _m, _w in SEVERITIES}

# Game-balance values, not real medical advice. Only automatic workload-mode
# injuries use the accelerated ladder; manual layoffs stay under admin control.
WORKLOAD_SEVERITIES = (
    ("niggle", "Niggle", 1, 90),
    ("strain", "Strain", 1, 9),
    ("serious", "Serious", 2, 1),
)
RECOVERY_HOURS = {"niggle": 1, "strain": 2, "serious": 4}
EARLY = "early"  # in ``served_json``: healed by an admin or by the clock
OWED = "owed"    # a match given back while the player was out with a newer injury


def timed_recovery(tour):
    """True in gentle workload mode, where injuries also heal by the clock."""
    return bool(getattr(tour, "workload_injuries_enabled", False)
                and getattr(tour, "injury_gentle", False))


def _served(row):
    try:
        value = json.loads(getattr(row, "served_json", None) or "[]")
    except (TypeError, ValueError):
        return []
    return value if isinstance(value, list) else []


def _note_served(row, entry):
    row.served_json = json.dumps(_served(row) + [entry])


def recovery_deadline(tour, row):
    """Automatic workload-mode injury can clear on time OR matches served."""
    if (not timed_recovery(tour)
            or not row.match_id or not row.tournament_match_id or row.created_at is None):
        return None
    hours = RECOVERY_HOURS.get(row.severity)
    return row.created_at + timedelta(hours=hours) if hours is not None else None


def recovery_span(tour, row):
    """Text shared by the injury list and match report."""
    n = int(row.matches_remaining or 0)
    span = f"{n} match" + ("" if n == 1 else "es")
    deadline = recovery_deadline(tour, row)
    if deadline is not None:
        from utils.tournament_time import format_ist
        span += f" or {format_ist(deadline, '%d %b, %H:%M')} (earlier)"
    return span


def recover_due(session, tour, now=None):
    """Persist elapsed-time recovery; existing XI queries stay consistent.

    Called by the tournament watch and before a new match is recorded.
    Lock rows to serialize with the ordinary match countdown. No deletion,
    no recovery of manually imposed injuries, no change to global player cards.
    """
    if not enabled_for(tour) or not timed_recovery(tour):
        return []
    now = now or datetime.utcnow()
    rows = (session.query(TournamentInjury)
            .filter(TournamentInjury.tournament_id == int(tour.id),
                    TournamentInjury.matches_remaining > 0,
                    TournamentInjury.match_id.isnot(None),
                    TournamentInjury.tournament_match_id.isnot(None),
                    TournamentInjury.created_at <= now - timedelta(hours=1))
            .order_by(TournamentInjury.id).populate_existing().with_for_update().all())
    recovered = []
    for row in rows:
        at = recovery_deadline(tour, row)
        if at is not None and at <= now:
            row.matches_remaining = 0
            row.recovered_at = now
            _note_served(row, EARLY)
            recovered.append(row)
    if recovered:
        session.flush()
    return recovered

# Injury catalogue, keyed by what the player was doing. Each entry is
# (name, how it happened, hardest severity it can reach).
INJURIES = {
    "bowl": [
        ("Side Strain", "pulled up in his delivery stride", "serious"),
        ("Shoulder Niggle", "after a long spell", "strain"),
        ("Ankle Roll", "landed awkwardly in the crease", "serious"),
        ("Hamstring Tightness", "felt it running in", "strain"),
        ("Back Spasm", "stiffened up after his last over", "serious"),
        ("Split Webbing", "off his own follow-through", "niggle"),
    ],
    "bat": [
        ("Hamstring Tear", "going for a second run", "serious"),
        ("Concussion", "took a bouncer on the helmet", "serious"),
        ("Blow to the Hand", "gloved a rising delivery", "strain"),
        ("Cramp", "late in a long innings", "niggle"),
        ("Groin Strain", "stretching for the crease", "strain"),
        ("Bruised Ribs", "wore one into the body", "strain"),
    ],
    "field": [
        ("Dislocated Finger", "taking a sharp chance in the ring", "strain"),
        ("Shoulder Knock", "diving to cut one off", "strain"),
        ("Corked Thigh", "sliding in the deep", "niggle"),
        ("Twisted Knee", "turning in the outfield", "serious"),
    ],
}

# Severity is capped per injury type, so a Cramp is never a three-match layoff.
_SEVERITY_RANK = {"niggle": 0, "strain": 1, "serious": 2}


# ──────────────────────────────────────────────────────────────────────
# Settings
# ──────────────────────────────────────────────────────────────────────

def settings(tour):
    """``(enabled, chance_pct, max_matches)`` for a tournament.

    Everything is clamped here so a hand-edited row can never produce a
    500%-chance, 40-match injury.
    """
    if tour is None:
        return False, 0, 3
    enabled = bool(getattr(tour, "injuries_enabled", False))
    try:
        chance = int(getattr(tour, "injury_chance", None) or 0)
    except (TypeError, ValueError):
        chance = 0
    try:
        cap = int(getattr(tour, "injury_max_matches", None) or 3)
    except (TypeError, ValueError):
        cap = 3
    return enabled, max(0, min(100, chance)), max(1, min(5, cap))


def enabled_for(tour):
    """True when this tournament's injuries are switched on.

    A Lets Play tournament is excluded: its "team" is a person playing their own
    roster, and there is no squad to rule a player out of.
    """
    if tour is None:
        return False
    from services import tournament_service
    if tournament_service.tournament_kind(tour) != tournament_service.KIND_CHALLENGE:
        return False
    return settings(tour)[0]


# ──────────────────────────────────────────────────────────────────────
# Reading the treatment table
# ──────────────────────────────────────────────────────────────────────

def active_injuries(session, tournament_id, tournament_team_id=None):
    """Injuries still keeping somebody out, newest first."""
    q = (session.query(TournamentInjury)
         .filter(TournamentInjury.tournament_id == int(tournament_id),
                 TournamentInjury.matches_remaining > 0))
    if tournament_team_id is not None:
        q = q.filter(TournamentInjury.tournament_team_id == int(tournament_team_id))
    return q.order_by(TournamentInjury.created_at.desc(),
                      TournamentInjury.id.desc()).all()


def injured_roster_ids(session, tournament_id, tournament_team_id):
    """The ``ChallengePlayer`` ids this team may not pick right now."""
    if not tournament_team_id:
        return set()
    rows = (session.query(TournamentInjury.roster_id)
            .filter(TournamentInjury.tournament_id == int(tournament_id),
                    TournamentInjury.tournament_team_id == int(tournament_team_id),
                    TournamentInjury.matches_remaining > 0).all())
    return {int(r[0]) for r in rows if r[0] is not None}


def unavailable_for_team(session, tour, challenge_team_id):
    """``(injured roster ids, [injury rows])`` for a Challenge League team.

    Takes the ``ChallengeTeam`` id the bot's draft already knows and follows it
    to the participating row. Returns empty when injuries are off, the team is
    not in the tournament, or nobody is hurt — so every caller can use it
    unconditionally.
    """
    if not enabled_for(tour) or not challenge_team_id:
        return set(), []
    tt = (session.query(TournamentTeam)
          .filter_by(tournament_id=int(tour.id),
                     challenge_team_id=int(challenge_team_id)).first())
    if tt is None:
        return set(), []
    rows = active_injuries(session, tour.id, tt.id)
    return {int(r.roster_id) for r in rows if r.roster_id is not None}, rows


def filter_impact_benches(session, state):
    """Repair tournament benches by XI identity, then recheck injuries.

    Older saved matches may have empty benches, or substitutes from a namesake
    in another league. The confirmed XI identifies the actual squad even after
    an innings change. Caller owns the session and match-state persistence.
    """
    if not state.get("tournament_id"):
        return
    tour = session.get(Tournament, int(state["tournament_id"]))
    from services import tournament_service
    if tour is None or tournament_service.tournament_kind(tour) != tournament_service.KIND_CHALLENGE:
        return
    from models import ChallengePlayer
    from services import cipl_match, impact_player
    from services.challenge_squad import team_id_for_players

    mapping = dict(state.get("tournament_team_by_user") or {})
    benches = {}
    # A reserve temporarily filtered during a medical pause can become fit
    # again, or an admin can disable injuries. Keep recovery possible in both
    # cases without rebuilding or re-rolling the injury itself.
    medical = state.get("concussion_pending") or {}
    medical_pool = state.get("concussion_reserve_pool")
    for side in ("bat", "bowl"):
        uid = state.get(f"{side}_team_id")
        # Include inactive replacements too: they must not rejoin the bench.
        xi_ids = {int(p["roster_id"]) for p in state.get(f"{side}_xi") or []}
        team_id = team_id_for_players(session, xi_ids, tour.league_id)
        if team_id is None:
            benches[f"{side}_bench"] = []
            continue
        mapping.pop(uid, None)
        mapping[str(uid)] = team_id
        squad = (session.query(ChallengePlayer)
                 .filter(ChallengePlayer.team_id == team_id)
                 .order_by(ChallengePlayer.sort_order, ChallengePlayer.id).all())
        # Preserve snapshotted engine values for valid substitutes.
        options = (state.get("impact_options") or {}).get(str(uid))
        spare = (state.get("squad_reserves") or {}).get(str(uid)) or []
        saved = {int(p["roster_id"]): p for p in [*spare, *(state.get(f"{side}_bench") or [])]}
        pool = [dict(saved[p.id]) if p.id in saved else cipl_match.cp_to_player_dict(p)
                for p in squad if p.id not in xi_ids]
        if (isinstance(medical_pool, list)
                and str(medical.get("user_id")) == str(uid)):
            squad_ids = {p.id for p in squad}
            pool = [dict(p) for p in medical_pool
                    if int(p["roster_id"]) in squad_ids and int(p["roster_id"]) not in xi_ids]
        hurt_ids, _rows = unavailable_for_team(session, tour, team_id)
        candidate = dict(state, **{f"{side}_bench": pool})
        ready = lambda c: [p for p in impact_player.cipl_bench_for(c, side) if int(p["roster_id"]) not in hurt_ids]
        fit = ready(candidate)
        # A team named ahead of the match has its Impact options; the rest of
        # the squad is kept apart for a concussion.
        if options is not None:
            state.setdefault("squad_reserves", {})[str(uid)] = [
                p for p in ready(dict(candidate, ball_format=None)) if int(p["roster_id"]) not in options]     # also in an ODI
            fit = [p for p in fit if int(p["roster_id"]) in options]
        benches[f"{side}_bench"] = fit
    state.update(benches)
    state["tournament_team_by_user"] = mapping


def severity_label(key):
    return _SEVERITY_LABEL.get(key, (key or "").title() or "Knock")


# ──────────────────────────────────────────────────────────────────────
# Counting down and healing
# ──────────────────────────────────────────────────────────────────────

def serve_match(session, tournament_id, team_ids, *, tour=None, now=None,
                fixture_id=None):
    """Count one match off every active injury of the given teams. Caller commits.

    Called as a completed match is recorded, *before* new injuries are rolled —
    a player hurt in this match must not have it counted as time served.
    Returns the injuries that ran out (i.e. the players now fit again).
    """
    ids = [int(t) for t in (team_ids or []) if t]
    if not ids:
        return []
    rows = (session.query(TournamentInjury)
            .filter(TournamentInjury.tournament_id == int(tournament_id),
                    TournamentInjury.tournament_team_id.in_(ids),
                    TournamentInjury.matches_remaining > 0)
            .order_by(TournamentInjury.id).populate_existing().with_for_update().all())
    if fixture_id is not None:
        # A match owed behind a newer injury is served by the next one, like any other.
        for row in (session.query(TournamentInjury)
                    .filter(TournamentInjury.tournament_id == int(tournament_id), TournamentInjury.tournament_team_id.in_(ids),
                            TournamentInjury.matches_remaining == 0, TournamentInjury.served_json.like(f'%"{OWED}"%'))
                    .order_by(TournamentInjury.id).populate_existing().with_for_update().all()):
            served = _served(row)
            served[served.index(OWED)] = int(fixture_id)
            row.served_json = json.dumps(served)
    recovered = []
    now = now or datetime.utcnow()
    for row in rows:
        deadline = recovery_deadline(tour, row) if tour is not None else None
        healed = deadline is not None and deadline <= now
        row.matches_remaining = 0 if healed else max(0, int(row.matches_remaining or 0) - 1)
        if healed:
            _note_served(row, EARLY)
        elif fixture_id is not None:
            _note_served(row, int(fixture_id))
        if row.matches_remaining == 0:
            row.recovered_at = now
            recovered.append(row)
    session.flush()
    return recovered


def heal(session, injury_id):
    """Declare a player fit immediately. Caller commits."""
    from datetime import datetime
    row = session.get(TournamentInjury, int(injury_id))
    if row is None:
        return None
    if row.matches_remaining:
        _note_served(row, EARLY)
    row.matches_remaining = 0
    row.recovered_at = datetime.utcnow()
    session.flush()
    return row


def serve_fixture(session, tour, tm):
    """Count a result nobody played ball by ball off the layoffs. Caller commits.

    Simulated, imported and typed-in results use this: the team has had its
    match, but there is no real workload to injure anybody from.
    """
    if tm is None or not enabled_for(tour):
        return []
    return serve_match(session, tour.id, (tm.team1_id, tm.team2_id), tour=tour,
                       fixture_id=tm.id)


def undo_fixture(session, tm):
    """Take back what a result did to the treatment room. Caller commits.

    Call before the result is cleared or replaced. Injuries picked up in it are
    deleted, and layoffs it counted towards are owed that match again — unless
    the player was healed early, or has been hurt again since.
    """
    if tm is None or tm.id is None:
        return
    fid = int(tm.id)
    gone = {(team, player) for team, player in session.query(TournamentInjury.tournament_team_id, TournamentInjury.roster_id)
            .filter(TournamentInjury.tournament_match_id == fid)}
    (session.query(TournamentInjury)
     .filter(TournamentInjury.tournament_match_id == fid)
     .delete(synchronize_session="fetch"))
    rows = (session.query(TournamentInjury)
            .filter(TournamentInjury.tournament_id == int(tm.tournament_id),
                    TournamentInjury.served_json.isnot(None))
            .order_by(TournamentInjury.id).populate_existing().with_for_update().all())
    out = {(r.tournament_team_id, r.roster_id)
           for r in active_injuries(session, tm.tournament_id)}
    for row in rows:
        served, who = _served(row), (row.tournament_team_id, row.roster_id)
        back = 1 if fid in served else 0
        if back:
            served.remove(fid)
        if not back and not (who in gone and OWED in served):
            continue
        if EARLY not in served:
            if not row.matches_remaining and who in out:
                served += [OWED] * back     # given back once the newer injury is gone
                back = 0
            else:
                back += served.count(OWED)
                served = [s for s in served if s != OWED]
        else:
            back = 0
        row.served_json = json.dumps(served)
        if not back:
            continue
        out.add(who)
        row.matches_remaining = min(int(row.matches_out or 1), int(row.matches_remaining or 0) + back)
        row.recovered_at = None
    session.flush()


def clear_for_tournament(session, tournament_id, *, only_active=False):
    """Wipe a tournament's injury table. Caller commits. Returns rows removed."""
    q = (session.query(TournamentInjury)
         .filter(TournamentInjury.tournament_id == int(tournament_id)))
    if only_active:
        q = q.filter(TournamentInjury.matches_remaining > 0)
    n = q.delete(synchronize_session=False)
    session.flush()
    return n


# ──────────────────────────────────────────────────────────────────────
# Ruling somebody out
# ──────────────────────────────────────────────────────────────────────

def _squad_size(session, tournament_team_id):
    """How many ``ChallengePlayer`` rows this participating team can pick from."""
    from models import ChallengePlayer
    tt = session.get(TournamentTeam, int(tournament_team_id))
    if tt is None or not tt.challenge_team_id:
        return 0
    return (session.query(ChallengePlayer)
            .filter(ChallengePlayer.team_id == int(tt.challenge_team_id)).count())


def _workload(line):
    """How much of the match this player got through, as a weight.

    Balls bowled count double: bowling is the repetitive, high-load action that
    actually breaks people down, and weighting it makes the injury list read
    like a real one instead of a lottery.
    """
    balls_bowled = int(line.get("bowl_balls") or 0)
    balls_faced = int(line.get("bat_balls") or 0)
    return balls_bowled * 2 + balls_faced


def _activity_for(line, rng):
    """Which catalogue a player's injury comes from: bowl, bat or field.

    Weighted by what they actually did, with a standing chance of a fielding
    injury for anyone who was on the park at all.
    """
    buckets = []
    if int(line.get("bowl_balls") or 0) > 0:
        buckets += ["bowl"] * (2 + int(line["bowl_balls"]) // 6)
    if int(line.get("bat_balls") or 0) > 0:
        buckets += ["bat"] * (2 + int(line["bat_balls"]) // 10)
    buckets += ["field", "field"]
    return rng.choice(buckets)


def _pick_severity(cap_key, max_matches, rng, *, workload_mode=False):
    """``(key, label, matches)`` — a weighted severity, capped two ways.

    ``cap_key`` is the worst this *injury type* can be (Cramp is never serious);
    ``max_matches`` is the tournament's own ceiling.
    """
    ceiling = _SEVERITY_RANK.get(cap_key, 2)
    ladder = WORKLOAD_SEVERITIES if workload_mode else SEVERITIES
    options = [(k, lbl, m, w) for (k, lbl, m, w) in ladder
               if _SEVERITY_RANK[k] <= ceiling]
    if not options:
        options = [ladder[0]]
    key, label, matches, _w = rng.choices(
        options, weights=[o[3] for o in options], k=1)[0]
    matches = max(1, min(int(max_matches), int(matches)))
    # The top rung stretches to the tournament's ceiling: a serious injury is
    # four matches out wherever the cap allows it, up to five.
    if not workload_mode and key == "serious" and max_matches > 3:
        matches = rng.randint(4, int(max_matches))
    return key, label, matches


def _eligible_lines(lines, user_ids, already_out):
    """Players from these users who did something and are not already hurt."""
    out = []
    for line in lines or []:
        if int(line.get("user_id") or 0) not in user_ids:
            continue
        rid = line.get("roster_id")
        if rid is None or int(rid) in already_out:
            continue
        if _workload(line) <= 0:
            continue
        out.append(line)
    return out


def roll_for_team(session, tour, tt, lines, user_id, *, match_id=None,
                  tournament_match_id=None, rng=None, workload_profiles=None, care=0):
    """Maybe injure one of this team's players. Caller commits.

    Returns the new ``TournamentInjury``, or None when the dice said no, nobody
    was eligible, or ruling someone out would leave the squad unable to field an
    XI. Never raises for a missing/ill-formed state — an injury roll must not be
    able to cost somebody their match result.
    """
    rng = rng or random
    enabled, chance, cap = settings(tour)
    if not enabled or chance <= 0 or tt is None:
        return None
    workload_mode = bool(getattr(tour, "workload_injuries_enabled", False))
    if workload_mode:
        from services.tournament_workload import adjusted_chance, FRESH_SHARE, GENTLE_SHARE
        eligible = _eligible_lines(lines, {int(user_id)}, injured_roster_ids(session, tour.id, tt.id))
        chance = adjusted_chance(chance, eligible, workload_profiles or {},
                                 GENTLE_SHARE if timed_recovery(tour) else FRESH_SHARE)
    if care:        # a physio prevents some of them
        from services.club_business import FEWER
        if rng.uniform(0, 100) > chance * (1 - FEWER * care):
            return None
    elif rng.randint(1, 100) > chance:
        return None

    already_out = injured_roster_ids(session, tour.id, tt.id)
    # A squad that is already down to its bare XI cannot lose anybody else.
    squad = _squad_size(session, tt.id)
    if squad - len(already_out) - 1 < XI_SIZE:
        logger.info("Injury skipped for tournament team %s: squad of %s already "
                    "has %s out", tt.id, squad, len(already_out))
        return None

    pool = _eligible_lines(lines, {int(user_id)}, already_out)
    if not pool:
        return None

    if workload_profiles:
        from services.tournament_workload import weighted_load
        weights = [weighted_load(p, workload_profiles) for p in pool]
    else:
        weights = [_workload(p) for p in pool]
    line = rng.choices(pool, weights=weights, k=1)[0]
    activity = _activity_for(line, rng)
    name, how, worst = rng.choice(INJURIES[activity])
    severity, _label, matches = _pick_severity(worst, cap, rng, workload_mode=timed_recovery(tour))
    matches = treated(matches, care)

    injury = TournamentInjury(
        tournament_id=int(tour.id),
        tournament_team_id=int(tt.id),
        roster_id=int(line["roster_id"]),
        player_id=line.get("player_id"),
        player_name=(line.get("name") or "Player")[:150],
        injury_type=name[:80],
        severity=severity,
        how=how[:120] if how else None,
        matches_out=matches,
        matches_remaining=matches,
        match_id=match_id,
        tournament_match_id=tournament_match_id,
    )
    session.add(injury)
    session.flush()
    logger.info("Tournament %s: %s (%s) out for %s match(es) — %s",
                tour.id, injury.player_name, tt.name, matches, name)
    return injury


def treated(matches, care):
    """How long a player is out with a physio of so many stars: a long layoff is a match shorter."""
    from services.club_business import SHORTER
    return matches - 1 if care and care >= SHORTER and matches >= 2 else matches


def _care(session, tour):
    """``{team id: stars}`` of the clubs with a physio. Never in the way of a result."""
    try:
        from services import club_coaches
        with session.begin_nested():
            return club_coaches.care(session, tour.id)
    except Exception:
        logger.exception("The physios of tournament %s could not be read", tour.id)
        return {}


def casualty_for_team(session, tour, tt, incident, lines, *, match_id=None,
                      tournament_match_id=None, rng=None, care=0):
    """Put a player who left the match hurt on the injury list. Caller commits.

    ``incident`` is one record of ``state["concussion_substitutions"]``. Returns
    None when he is already listed or the squad could not field an XI without him.
    """
    rng = rng or random
    try:
        rid = int(incident.get("out_roster_id"))
    except (TypeError, ValueError):
        return None
    already_out = injured_roster_ids(session, tour.id, tt.id)
    if rid in already_out or _squad_size(session, tt.id) - len(already_out) - 1 < XI_SIZE:
        return None
    from models import ChallengePlayer
    card = session.get(ChallengePlayer, rid)
    if card is None or card.team_id != tt.challenge_team_id:
        return None
    batting = incident.get("side") == "bat"
    severity, _label, matches = _pick_severity(
        "strain", settings(tour)[2], rng, workload_mode=timed_recovery(tour))
    matches = treated(matches, care)
    line = next((l for l in lines or [] if str(l.get("roster_id")) == str(rid)), {})
    injury = TournamentInjury(
        tournament_id=int(tour.id), tournament_team_id=int(tt.id), roster_id=rid,
        player_id=line.get("player_id") or card.source_player_id,
        player_name=(incident.get("out_player") or card.name or "Player")[:150],
        injury_type="Concussion" if batting else "Shoulder Injury", severity=severity,
        how="retired hurt while batting" if batting else "went off after bowling",
        matches_out=matches, matches_remaining=matches,
        match_id=match_id, tournament_match_id=tournament_match_id)
    session.add(injury)
    session.flush()
    return injury


def add_manual(session, tournament_id, tournament_team_id, roster_id, *,
               injury_type="Knock", matches=1, severity="niggle",
               player_name=None, player_id=None):
    """Rule a player out by hand (the admin panel). Caller commits.

    Replaces any injury the player is already carrying rather than stacking a
    second one on top, so an admin correcting a layoff gets the layoff they
    typed instead of two overlapping ones.
    """
    tour = session.get(Tournament, int(tournament_id))
    _e, _c, cap = settings(tour)
    matches = max(1, min(cap, int(matches or 1)))
    (session.query(TournamentInjury)
     .filter(TournamentInjury.tournament_id == int(tournament_id),
             TournamentInjury.tournament_team_id == int(tournament_team_id),
             TournamentInjury.roster_id == int(roster_id),
             TournamentInjury.matches_remaining > 0)
     .delete(synchronize_session=False))
    injury = TournamentInjury(
        tournament_id=int(tournament_id),
        tournament_team_id=int(tournament_team_id),
        roster_id=int(roster_id),
        player_id=player_id,
        player_name=(player_name or "Player")[:150],
        injury_type=(injury_type or "Knock")[:80],
        severity=severity if severity in _SEVERITY_LABEL else "niggle",
        matches_out=matches,
        matches_remaining=matches,
    )
    session.add(injury)
    session.flush()
    return injury


# ──────────────────────────────────────────────────────────────────────
# Reporting
# ──────────────────────────────────────────────────────────────────────

def describe(injury, *, team_name=None):
    """One line of injury news, e.g. "Bumrah (MI) — Side Strain, out 2 matches"."""
    who = injury.player_name or "Player"
    where = f" ({team_name})" if team_name else ""
    n = int(injury.matches_remaining or 0)
    span = "1 match" if n == 1 else f"{n} matches"
    return f"{who}{where} — {injury.injury_type}, out {span}"


def process_match(session, tour, tm, lines, *, user_by_team=None, rng=None,
                  incidents=None):
    """Serve one match off the clock, then roll for fresh injuries.

    ``user_by_team`` maps ``TournamentTeam.id`` → the db user id that played it,
    which is how a scorecard line is matched to a side. ``incidents`` are the
    match's medical substitutions. Returns
    ``{"new": [...], "recovered": [...]}`` of ``TournamentInjury`` rows — empty
    lists when injuries are off, so the caller needs no guard of its own.

    Order matters: the count-down runs first, so a player hurt in *this* match
    does not have it counted as a match already served. Both steps live inside
    the match-recording transaction, which is idempotent on ``match_id``.
    """
    blank = {"new": [], "recovered": [], "ongoing": []}
    if not enabled_for(tour) or tm is None:
        return blank
    team_ids = [tid for tid in (getattr(tm, "team1_id", None),
                                getattr(tm, "team2_id", None)) if tid]
    if not team_ids:
        return blank
    try:
        recovered = serve_match(session, tour.id, team_ids, tour=tour,
                                fixture_id=tm.id)
        created, care = [], _care(session, tour)
        for tid in team_ids:
            uid = (user_by_team or {}).get(int(tid))
            if uid is None:
                continue
            tt = session.get(TournamentTeam, int(tid))
            hurt = next((i for i in incidents or []
                         if isinstance(i, dict) and str(i.get("user_id")) == str(uid)), None)
            if hurt is not None and tt is not None:
                injury = casualty_for_team(
                    session, tour, tt, hurt, lines, match_id=getattr(tm, "match_id", None),
                    tournament_match_id=tm.id, rng=rng, care=care.get(int(tid), 0))
                if injury is not None:
                    created.append(injury)
                continue
            profiles = None
            if getattr(tour, "workload_injuries_enabled", False) and tt is not None:
                from services.tournament_workload import previous_profiles
                profiles = previous_profiles(session, tour, tt, tm)
            injury = roll_for_team(
                session, tour, tt, lines, uid,
                match_id=getattr(tm, "match_id", None),
                tournament_match_id=tm.id, rng=rng, workload_profiles=profiles, care=care.get(int(tid), 0))
            if injury is not None:
                created.append(injury)
        # Everyone from these two sides still sitting out after this match, so
        # the chat card can say who is still in the physio's room — not just who
        # walked in and who walked out.
        fresh = {r.id for r in created}
        ongoing = [r for tid in team_ids
                   for r in active_injuries(session, tour.id, tid)
                   if r.id not in fresh]
        return {"new": created, "recovered": recovered, "ongoing": ongoing}
    except Exception:
        # An injury roll must never cost somebody their match result.
        logger.exception("Injury processing failed for tournament %s", tour.id)
        return blank


def render_report(session, tournament_id, report):
    """The injury news for one match as an HTML block, or "" when there is none."""
    new = (report or {}).get("new") or []
    recovered = (report or {}).get("recovered") or []
    ongoing = (report or {}).get("ongoing") or []
    if not new and not recovered:
        return ""
    from html import escape
    names = {tt.id: (tt.name or "Team") for tt in
             session.query(TournamentTeam)
             .filter_by(tournament_id=int(tournament_id)).all()}
    tour = session.get(Tournament, int(tournament_id))
    out = ["🚑 <b>Injury news</b>"]
    for row in new:
        how = f" — {escape(row.how)}" if row.how else ""
        out.append(
            f"❌ <b>{escape(row.player_name or 'Player')}</b> "
            f"({escape(names.get(row.tournament_team_id, 'Team'))}){how}. "
            f"{escape(row.injury_type)} — out for "
            f"{escape(recovery_span(tour, row))}.")
    for row in recovered:
        out.append(
            f"✅ <b>{escape(row.player_name or 'Player')}</b> "
            f"({escape(names.get(row.tournament_team_id, 'Team'))}) has completed "
            f"recovery — fit for the next match.")
    for row in ongoing:
        out.append(
            f"🩹 <b>{escape(row.player_name or 'Player')}</b> "
            f"({escape(names.get(row.tournament_team_id, 'Team'))}) still "
            f"recovering — out {escape(recovery_span(tour, row))}.")
    return "\n".join(out)
