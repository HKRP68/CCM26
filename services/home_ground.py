"""Home grounds: three pitches for every team, and the matches wear them out.

Used by tournaments whose Pitch setting is "Home grounds" (``pitch_mode``
``ground``). An owner chooses the type of each pitch before the first home match,
then which one each home match is played on. Every match wears the pitch it is on;
the others recover a little. After each match the groundstaff can do one job.

Nothing keeps a pitch's condition: it is worked out from the matches and jobs, so
taking a result back also takes its wear back. What a match was played on is
frozen on its fixture. Both captains are told pitch and condition before the
toss, and from then on the choice can't change. Playoffs are on a neutral, fresh
pitch, unless their format gives the higher seed a home match. ``effects`` is all a worn pitch does to a ball, the same for both sides.

Stats HQ can't write through a session, so owners' changes go through the engine.
Whoever writes locks the match first and the team second: then what the captains
are told and what an owner does at that moment can't cross, or wait for each other.
"""
from collections import namedtuple
from datetime import datetime, timedelta
import json
import random

from sqlalchemy import select

from services.double_chance import HOME_STAGES
from services.team_sheet import Refused, _still_theirs

MODE = "ground"
PITCHES = 3
LEVELS = ((0, "Fresh"), (25, "Used"), (50, "Worn"), (75, "Crumbling"))
#: The same in the words of the pitch report.
AGE = {"Fresh": "Fresh", "Used": "Used", "Worn": "Very Used", "Crumbling": "Very Used"}
MATCH = 32              # wear of a twenty-over match
BY_TYPE = {"Dusty": 1.2, "Dry": 1.15, "Dead": .85, "Flat": .85}
RECOVERS = 4            # what a pitch gets back while the team plays elsewhere
JOBS = {
    "roll": ("Roll", 10, "Takes 10 off the wear."),
    "water": ("Water", 5, "Takes 5 off the wear. The next match on it starts damp, which helps the fast bowlers."),
    "rest": ("Rest", 20, "Takes 20 off the wear. Nobody plays on it in your next home match."),
}
SHOWN = timedelta(hours=3)      # how long a pitch both captains were told stays chosen
AHEAD = 4               # home matches an owner can choose for
#: The stages a team plays on its own pitches: the league, and playoffs the higher seed hosts.
LEAGUE = ("league", "group", *HOME_STAGES)

#: Rows are held against changes, not against other rows that only refer to them.
HOLD = dict(key_share=True)

#: One pitch now. ``wear`` 0 to 100, ``shut``: resting, not for the next home match.
Pitch = namedtuple("Pitch", "slot type wear damp shut uses")


def on(tour):
    return bool(tour is not None and tour.pitch_mode == MODE)


def level(wear):
    return [name for least, name in LEVELS if (wear or 0) >= least][-1]


# ── The three types ──────────────────────────────────────────────────

def every_type():
    """All an owner can choose from: what a host is offered too. "Dead" isn't."""
    from engine.pitch_registry import SELECTABLE
    return SELECTABLE


def _listed(text):
    from engine.pitch_registry import PITCHES as ALL
    try:
        return [p for p in dict.fromkeys(json.loads(text or "[]")) if p in ALL]
    except (TypeError, ValueError):
        return []


def types(team):
    """What the owner chose. Until then: the team's home and preferred pitches, filled up."""
    own = _listed(team.ground_pitches_json)
    if len(own) == PITCHES:
        return own
    fill = ("Green", "Dry", "Flat", "Hard", "Even", "Bouncy")
    start = (team.id or 0) % len(fill)
    wanted = [k for k in (*_listed(json.dumps([team.home_pitch])), *_listed(team.preferred_pitches_json), *fill[start:], *fill[:start]) if k in every_type()]
    return list(dict.fromkeys(wanted))[:PITCHES]


# ── Wear ─────────────────────────────────────────────────────────────

def wears(kind, overs=20):
    """What one match takes out of a pitch of this type."""
    overs = overs or 20
    return round(MATCH * BY_TYPE.get(kind, 1) * (.6 if overs <= 10 else 1 if overs <= 25 else 1.5))


def fold(kinds, games, jobs, overs=20, laid=(), were=()):
    """The three pitches after ``games``: for each match of the team the pitch it was
    on, or None when it was elsewhere. ``jobs``: ``{matches played before it: (slot, job)}``.
    ``laid``: ``[(matches played before it, slot)]`` of pitches that were replaced, fresh from then on.
    ``were``: the type each match was played on, where that is known: it may have been another one."""
    wear, damp, shut, uses = [0] * PITCHES, [False] * PITCHES, [False] * PITCHES, [0] * PITCHES

    def work(after):
        slot, job = jobs.get(after, (None, None))
        if job in JOBS and slot in range(PITCHES):
            wear[slot] = max(0, wear[slot] - JOBS[job][1])
            damp[slot] = damp[slot] or job == "water"
            shut[slot] = shut[slot] or job == "rest"
    for n, slot in enumerate(games, 1):
        for i in range(PITCHES):
            wear[i] = min(100, wear[i] + wears(were[n - 1] if len(were) >= n and were[n - 1] else kinds[i], overs)) if i == slot else max(0, wear[i] - RECOVERS)
        if slot is not None:
            damp[slot], shut = False, [False] * PITCHES
            uses[slot] += 1
        for i in [i for after, i in laid if after == n]:
            wear[i], damp[i], shut[i], uses[i] = 0, False, False, 0
        work(n)
    return [Pitch(i, kinds[i], wear[i], damp[i], shut[i], uses[i]) for i in range(PITCHES)]


def _played(db, team):
    """The team's completed matches in the order they were played."""
    from models import TournamentMatch
    f = TournamentMatch.__table__
    rows = db.execute(select(f.c.id, f.c.home_team_id, f.c.ground_slot, f.c.pitch_type, f.c.stage, f.c.inn1_balls, f.c.completed_at, f.c.created_at).where(
        f.c.tournament_id == team.tournament_id, f.c.status == "completed", (f.c.team1_id == team.id) | (f.c.team2_id == team.id))).all()
    return sorted(rows, key=lambda r: (r.completed_at or r.created_at or datetime.min, r.id))


def _slots(team, played):
    """A match without a ball bowled wears nothing."""
    return [r.ground_slot if r.home_team_id == team.id and r.inn1_balls and (r.stage or "league") in LEAGUE else None for r in played]


def _jobs(session, team, played):
    """``{matches played before it: (slot, job)}``. A job belongs to the match it followed, whatever happens to the others."""
    from models import TournamentGroundJob as J
    place = {r.id: n for n, r in enumerate(played, 1)}
    return {place[j.after_match_id]: (j.slot, j.job) for j in session.query(J).filter_by(tournament_team_id=team.id) if j.after_match_id in place}


def _laid(session, team, played):
    """``[(matches played before it, slot, when)]`` of the new pitches this club paid for."""
    from models import TournamentClubDeal as D
    rows = session.query(D.note, D.at).filter_by(tournament_team_id=team.id, what="pitch").order_by(D.id).all()
    return [(sum(1 for r in played if (r.completed_at or r.created_at or at) <= at), int(note.split(":")[0]) - 1, at) for note, at in rows]


def _state(session, tour, team, played, upto=None):
    """The three pitches after ``upto`` of these matches, without the last job when that came later."""
    from models import TournamentGroundJob as J
    laid, jobs = _laid(session, team, played), _jobs(session, team, played)
    if laid:        # a job on the old pitch does nothing to the new one
        when = {j.after_match_id: j.done_at for j in session.query(J).filter_by(tournament_team_id=team.id)}
        jobs = {n: (slot, job) for n, (slot, job) in jobs.items() if not any(after == n and i == slot and when[played[n - 1].id] < at for after, i, at in laid)}
    if upto is not None:
        jobs = {n: v for n, v in jobs.items() if n < upto[1]}
    return fold(types(team), _slots(team, played)[:upto[0] if upto else None], jobs, tour.overs, [row[:2] for row in laid if upto is None or row[0] < upto[1]], [r.pitch_type for r in played])


def pitches(session, tour, team):
    return _state(session, tour, team, _played(session, team))


def freshest(state):
    """What a match is on when the owner chose nothing."""
    return min((p for p in state if not p.shut), key=lambda p: (p.wear, p.slot), default=state[0])


# ── The pitch of a match ─────────────────────────────────────────────

def hosted(tour, fixture):
    """Is this match on a pitch of the home team? Not a neutral playoff or match, or one an admin has fixed."""
    return bool(on(tour) and fixture.home_team_id and (fixture.stage or "league") in LEAGUE and (fixture.ground_slot is not None or not fixture.pitch_type))


def told(fixture, now=None):
    """Both captains know the pitch, or the match is on or over."""
    return fixture.status != "scheduled" or bool(fixture.pitch_shown_at and fixture.pitch_shown_at > (now or datetime.utcnow()) - SHOWN)


def closed(session, tour, fixture):
    """Why this home match can't be played now, or None: the teams are still picking the pitches it would wear."""
    if hosted(tour, fixture) and drafted(session, tour) in ("live", "paused"):
        return "The teams are picking their home pitches. This match can start when the pitch draft is over."
    return None


def _lock(db, team_id, only=None):
    """Hold the team until this transaction ends. ``only``: and it must still be theirs."""
    from models import TournamentTeam
    t = TournamentTeam.__table__
    db.execute(t.select().where(t.c.id == int(team_id)).with_for_update(**HOLD)).first()
    _still_theirs(db, team_id, only)


def _as_dict(team, pitch):
    return dict(team=team.name, slot=pitch.slot, type=pitch.type, wear=pitch.wear, damp=pitch.damp, level=level(pitch.wear))


def take(session, tour, fixture, now=None):
    """Settle the pitch of a match that is about to be played, and keep it.

    ``{team, slot, type, wear, damp, level}``, or None when it isn't on a home
    pitch: then ``fixture.pitch_type`` still says what it is on, a neutral one is
    drawn here. The caller commits.
    """
    from models import TournamentMatch as F, TournamentTeam
    if not on(tour):
        return None
    now = now or datetime.utcnow()
    session.flush()
    for _try in range(3):
        session.refresh(fixture, with_for_update=HOLD)
        if not hosted(tour, fixture):
            if not fixture.pitch_type:
                from services.league_schedule_service import FIXTURE_PITCHES
                fixture.pitch_type = random.choice(FIXTURE_PITCHES)
                session.flush()
            return None
        if no := closed(session, tour, fixture):        # with the match held: a draft that starts now sees it
            raise Refused(no)
        _lock(session, fixture.home_team_id)
        team = session.get(TournamentTeam, fixture.home_team_id, populate_existing=True)
        if fixture.status == "completed" and fixture.ground_slot is not None:       # played again after a simulation
            return _as_dict(team, Pitch(fixture.ground_slot, fixture.pitch_type, fixture.ground_wear or 0, bool(fixture.ground_damp), False, 0))
        if fixture.ground_wear is not None and fixture.ground_slot is not None and told(fixture, now):      # what the captains were told is what they play on
            fixture.pitch_shown_at = now
            session.flush()
            return _as_dict(team, Pitch(fixture.ground_slot, fixture.pitch_type, fixture.ground_wear, bool(fixture.ground_damp), False, 0))
        state, was = pitches(session, tour, team), fixture.ground_slot
        pitch = state[was] if was is not None and (not state[was].shut or told(fixture, now)) else freshest(state)
        new = {F.ground_slot: pitch.slot, F.pitch_type: pitch.type, F.ground_wear: pitch.wear, F.ground_damp: pitch.damp, F.pitch_shown_at: now}
        # The owner may be choosing at this very moment: only what was read is settled.
        done = session.query(F).filter(F.id == fixture.id, F.status != "completed", F.ground_slot == was if was is not None else F.ground_slot.is_(None)).update(new, synchronize_session=False)
        session.refresh(fixture)
        if done:
            return _as_dict(team, pitch)
    raise Refused("The pitch of this match is being changed. Try again.")


def release(fixture):
    """The home side changed, or the tournament's rule: whatever was chosen no longer stands."""
    if fixture.ground_slot is not None:
        fixture.pitch_type = None
    fixture.ground_slot = fixture.ground_wear = fixture.ground_damp = fixture.pitch_shown_at = None


def settle(session, tour, fixture, balls):
    """A result is being written down without a match played here. If a ball was bowled, its pitch wears as in any other."""
    if balls and hosted(tour, fixture):
        take(session, tour, fixture)


def reopen(session, fixture):
    """Its result was taken back, and with it the jobs done after it. The choice stays, and can be changed again."""
    from models import TournamentGroundJob as J
    session.query(J).filter(J.after_match_id == fixture.id).delete(synchronize_session=False)
    fixture.ground_wear = fixture.ground_damp = fixture.pitch_shown_at = None


def forget(session, tournament_id):
    """The tournament starts again: new pitches and no jobs done. The chosen types stay."""
    from models import TournamentGroundJob as J, TournamentMatch as F, TournamentTeam as T
    teams = [i for i, in session.query(T.id).filter_by(tournament_id=int(tournament_id))]
    if teams:
        session.query(J).filter(J.tournament_team_id.in_(teams)).delete(synchronize_session=False)
    for fixture in session.query(F).filter(F.tournament_id == int(tournament_id), F.ground_slot.isnot(None)):
        release(fixture)


# ── What it does in the match ────────────────────────────────────────

def effects(ground, *, spin, innings=1):
    """``{outcome: factor}`` for one ball, or None on a fresh, dry pitch.

    Both sides play the same pitch. It is a little worse in the second innings,
    because the first one was played on it too.
    """
    if not ground:
        return None
    worn = min(100, max(0, ground.get("wear") or 0)) / 100
    grip = max(0, worn - .1) * (1.15 if innings == 2 else 1)
    out = {}
    if grip:
        out = {"Wicket": 1 + (.20 if spin else .04) * grip, "Six": 1 - (.16 if spin else .09) * grip, "Four": 1 - (.13 if spin else .08) * grip, "Dot": 1 + (.05 if spin else .03) * grip}
    if ground.get("damp"):
        for key, factor in dict(Wicket=.97 if spin else 1.07, Four=1 if spin else .97).items():
            out[key] = out.get(key, 1) * factor
    return out or None


def weight(ground):
    """How much of the usual total it gives. For matches worked out without playing each ball."""
    return 1 - .09 * max(0, ((ground or {}).get("wear") or 0) / 100 - .1)


def helps(kind, wear, damp=False):
    """Who likes this pitch now, in a few words."""
    from engine.pitch_registry import profile
    who = profile(kind).favours
    said = {"Pace": "fast bowlers", "Spin": "spinners", "Batting": "batters"}.get(who, "batters and bowlers alike")
    if damp:
        said = "fast bowlers" if who != "Spin" else "spinners, and fast bowlers while it is damp"
    elif wear >= 50 and who != "Spin":
        said = {"batters and bowlers alike": "spinners a little", "batters": "batters, and spinners now"}.get(said, f"{said}, and spinners now")
    return said


def condition(session, tour, fixture):
    """``worn``, ``watered`` or ``""`` for the pitch chosen for a match that is still to be played."""
    from models import TournamentTeam
    if not on(tour) or fixture.ground_slot is None or fixture.status == "completed" or not hosted(tour, fixture):
        return ""
    if told(fixture) and fixture.ground_wear is not None:
        wear, damp = fixture.ground_wear, fixture.ground_damp
    else:
        pitch = pitches(session, tour, session.get(TournamentTeam, fixture.home_team_id))[fixture.ground_slot]
        wear, damp = pitch.wear, pitch.damp
    return ", ".join(filter(None, (level(wear).lower() if wear >= LEVELS[1][0] else "", "watered" if damp else "")))


def words(ground):
    """``Delhi's pitch 2: Dry, worn (62%)``"""
    said = f"{ground['team']}'s pitch {ground['slot'] + 1}: {ground['type']}, {ground['level'].lower()}"
    return said + (f" ({ground['wear']}%)" if ground["wear"] else "") + (", damp" if ground["damp"] else "")


def meaning(ground):
    """One sentence for both captains."""
    lines = {"Fresh": "It plays like a new pitch.", "Used": "Spinners get a little more help.", "Worn": "Spinners get more help and boundaries are harder. It gets worse for the chase.",
             "Crumbling": "Spinners get a lot of help, runs are hard to get and the chase is harder."}
    return lines[ground["level"]] + (" It was watered, so fast bowlers get help today." if ground["damp"] else "")


# ── What an owner does ───────────────────────────────────────────────

def _next(session, tour, team):
    """Home matches still to play, the next one first."""
    from models import TournamentMatch as F
    from sqlalchemy.orm import defer
    return (session.query(F).options(defer(F.scorecard_json)).filter(F.tournament_id == tour.id, F.home_team_id == team.id, F.status == "scheduled", F.stage.in_(LEAGUE))
            .order_by(F.round_no, F.match_no, F.id).all())


def _open(tour, team):
    if not on(tour) or team is None or team.tournament_id != tour.id:
        raise Refused("This tournament doesn't use home grounds.")
    if tour.status == "completed":
        raise Refused("This tournament is over.")


def _slot(value):
    if isinstance(value, bool) or str(value) not in [str(n) for n in range(PITCHES)]:
        raise Refused("Choose pitch 1, 2 or 3.")
    return int(value)


def _games(db, team, hold=False):
    """``(id, status, ground_slot, pitch_shown_at)`` of this team's home matches. ``hold``: lock them."""
    from models import TournamentMatch
    f = TournamentMatch.__table__
    ask = select(f.c.id, f.c.status, f.c.ground_slot, f.c.pitch_shown_at).where(f.c.tournament_id == team.tournament_id, f.c.home_team_id == team.id).order_by(f.c.id)
    return db.execute(ask.with_for_update(**HOLD) if hold else ask).all()


def _began(db, team, hold=False):
    """The types can't change once a home match was played, is on, or is announced."""
    return any([told(g) for g in _games(db, team, hold) if g.ground_slot is not None])


def put(db, tour_id, team_id, kinds):
    """These are the team's pitches now, also for the matches it has chosen one for."""
    from models import TournamentMatch, TournamentTeam
    t, f = TournamentTeam.__table__, TournamentMatch.__table__
    for slot, kind in enumerate(kinds):         # the matches first, then the team, as ``choose`` does
        db.execute(f.update().where(f.c.home_team_id == team_id, f.c.tournament_id == tour_id, f.c.status == "scheduled", f.c.ground_slot == slot,
                                    f.c.pitch_shown_at.is_(None) | (f.c.pitch_shown_at <= datetime.utcnow() - SHOWN)).values(pitch_type=kind))
    db.execute(t.update().where(t.c.id == team_id).values(ground_pitches_json=json.dumps(kinds)))


def drafted(session, tour):
    """Are the types of this tournament picked in a draft? Its status, or None."""
    from models import TournamentPitchDraft as P
    return session.query(P.status).filter_by(tournament_id=tour.id).scalar()


def set_types(session, tour, team, kinds, *, only=None, force=False):
    """The types of a team's three pitches. ``force``: an admin, at any time but during a pitch draft."""
    import database
    from models import Tournament, TournamentPitchDraft
    _open(tour, team)
    ALL, T, P = (*every_type(), *(types(team) if force else ())), Tournament.__table__, TournamentPitchDraft.__table__
    kinds = [str(k) for k in kinds] if isinstance(kinds, (list, tuple)) else []
    if len(kinds) != PITCHES or any(k not in ALL for k in kinds):
        raise Refused("Choose a type for each of the three pitches.")
    if len(set(kinds)) != PITCHES:
        raise Refused("Choose three different types.")
    with database.engine.begin() as db:
        db.execute(select(T.c.id).where(T.c.id == tour.id).with_for_update()).first()           # a draft starts and ends behind this lock
        draft = db.execute(select(P.c.status).where(P.c.tournament_id == tour.id)).scalar()
        if draft and not (force and draft == "done"):
            raise Refused("The teams of this tournament pick their pitches in the pitch draft.")
        if _began(db, team, hold=True) and not force:
            raise Refused("Your pitches can't change any more: a home match has been played on them.")
        _lock(db, team.id, only)
        if not force and _began(db, team):
            raise Refused("Your pitches can't change any more: both captains have been told about one of them.")
        put(db, tour.id, team.id, kinds)


def choose(session, tour, team, fixture_id, slot, *, only=None):
    """Play a home match on this pitch. ``slot`` None: the freshest one after all."""
    import database
    from models import TournamentMatch
    _open(tour, team)
    games = _next(session, tour, team)
    game = next((g for g in games if str(g.id) == str(fixture_id)), None)
    if game is None:
        raise Refused("That isn't a home match you still have to play.")
    if not hosted(tour, game):
        raise Refused("The tournament's admin has set the pitch of this match.")
    state = pitches(session, tour, team)
    if slot is not None:
        slot = _slot(slot)
        if state[slot].shut and game.id == games[0].id:
            raise Refused(f"Pitch {slot + 1} is resting. Choose another one for this match.")
    f, now = TournamentMatch.__table__, datetime.utcnow()
    with database.engine.begin() as db:
        db.execute(select(f.c.id).where(f.c.id == game.id).with_for_update(**HOLD)).first()
        _lock(db, team.id, only)
        done = db.execute(f.update().where(f.c.id == game.id, f.c.status == "scheduled", f.c.home_team_id == team.id, f.c.pitch_shown_at.is_(None) | (f.c.pitch_shown_at <= now - SHOWN))
                          .values(ground_slot=slot, pitch_type=state[slot].type if slot is not None else None, ground_wear=None, ground_damp=None, pitch_shown_at=None)).rowcount
    if not done:
        raise Refused("Both captains have been told the pitch of this match, so it can't change now.")


def work(session, tour, team, slot, job, *, by=None, only=None, after=None):
    """One groundstaff job. There is one after each match of the team. ``after``: the match
    the owner was looking at, so a job meant for one match is never counted for the next."""
    from sqlalchemy.exc import IntegrityError
    import database
    from models import TournamentGroundJob
    _open(tour, team)
    slot = _slot(slot)
    if not isinstance(job, str) or job not in JOBS:
        raise Refused("Choose roll, water or rest.")
    played, games = _played(session, team), _next(session, tour, team)
    done = _jobs(session, team, played)
    if not played:
        raise Refused("The pitches are new. Your groundstaff start after your first match.")
    changed = "Your matches have changed since you opened this. Look at your pitches again."
    if after is not None and str(after) != str(played[-1].id):
        raise Refused(changed)
    if len(played) in done:
        raise Refused("Your groundstaff have done their job. They can do the next one after your next match.")
    if not games:
        raise Refused("You have no home match left.")
    state = pitches(session, tour, team)
    if job == "rest":
        if sum(not p.shut for p in state) < 2 or state[slot].shut:
            raise Refused("That pitch can't rest now: one must stay open for your next home match.")
        if games[0].ground_slot == slot:
            raise Refused(f"Your next home match is on pitch {slot + 1}. Choose another pitch for it first.")
    if job != "rest" and not state[slot].wear and job == "roll":
        raise Refused(f"Pitch {slot + 1} has no wear to roll out.")
    try:
        with database.engine.begin() as db:
            _lock(db, team.id, only)
            if [r.id for r in _played(db, team)] != [r.id for r in played]:     # one ended while this was being decided
                raise Refused(changed)
            on_now = [g for g in _games(db, team) if g.status != "completed"]
            if any(g.status == "live" for g in on_now):
                raise Refused("A match is being played at your ground. Your groundstaff can work after it.")
            if any(g.ground_slot == slot and told(g) for g in on_now):
                raise Refused("Both captains have been told about this pitch. Wait until that match is over.")
            db.execute(TournamentGroundJob.__table__.insert().values(tournament_team_id=team.id, after_match_id=played[-1].id, slot=slot, job=job, done_by=by, done_at=datetime.utcnow()))
    except IntegrityError:      # the co-owner was first
        raise Refused("Your groundstaff have done their job. They can do the next one after your next match.") from None


# ── For the screens ──────────────────────────────────────────────────

def view(session, tour, team):
    """The three pitches as anyone can see them, or None."""
    from engine.pitch_registry import profile
    if not on(tour):
        return None
    return dict(stadium=team.home_stadium, pitches=[
        dict(slot=p.slot, type=p.type, about=profile(p.type).blurb, wear=p.wear, level=level(p.wear), damp=p.damp, resting=p.shut, matches=p.uses, helps=helps(p.type, p.wear, p.damp))
        for p in pitches(session, tour, team)])


def board(session, tour, team):
    """All the owner's screen needs, or None when the tournament has no home grounds."""
    from engine.pitch_registry import profile
    from services import pitch_draft
    from services.stats_hub.club import opponent
    seen = view(session, tour, team)
    if seen is None:
        return None
    played, games = _played(session, team), _next(session, tour, team)
    done = _jobs(session, team, played)
    draft = drafted(session, tour)
    auto, last = freshest(pitches(session, tour, team)).slot, done.get(len(played))
    return dict(
        seen, team=team.id, chosen=len(_listed(team.ground_pitches_json)) == PITCHES, open=not draft and not _began(session, team), draft=draft, new=pitch_draft.new_pitch(session, tour, team),
        types=[dict(name=k, about=profile(k).blurb, helps=helps(k, 0)) for k in every_type()], jobs=[dict(key=k, name=v[0], about=v[2]) for k, v in JOBS.items()],
        job=dict(ready=bool(played and games and last is None), done=dict(slot=last[0], job=last[1]) if last else None, first=not played, after=played[-1].id if played else None),
        matches=[dict(id=g.id, no=g.match_no, round=g.round_no, vs=opponent(session, g, team.id), slot=g.ground_slot, type=g.pitch_type, auto=auto if n == 0 else None, locked=told(g),
                      fixed=None if hosted(tour, g) else g.pitch_type) for n, g in enumerate(games[:AHEAD])], left=len(games))


def standing(session, tour, team):
    """``(state, words)`` for reminders: types | match | job | ok. None when it isn't used."""
    if not on(tour) or tour.status == "completed":
        return None
    games = _next(session, tour, team)
    if drafted(session, tour) in ("live", "paused"):
        return "draft", "The pitch draft is on. Pick three types when it is your turn."
    if not games:
        return "ok", "You have no home match left."
    if len(_listed(team.ground_pitches_json)) != PITCHES and not _began(session, team):
        return "types", "Choose the types of your three pitches before your first home match."
    state, game = pitches(session, tour, team), games[0]
    if hosted(tour, game) and game.ground_slot is None:
        auto = freshest(state)
        return "match", f"Choose the pitch for your next home match. Without a choice it is on pitch {auto.slot + 1}, the freshest."
    played = _played(session, team)
    if played and len(played) not in _jobs(session, team, played) and any(p.wear for p in state):
        return "job", "Your groundstaff can do one job: roll, water or rest a pitch."
    return "ok", "Your next pitch is chosen."


def turned(session, tour, team, fixtures=None):
    """Pitches that became worn or started to crumble in these matches, or in the team's last one: ``[Pitch]``."""
    if not on(tour):
        return []
    played = _played(session, team)
    slots = _slots(team, played)
    these, found = {f.id for f in fixtures} if fixtures is not None else {r.id for r in played[-1:]}, {}
    for n, (row, slot) in enumerate(zip(played, slots), 1):
        if row.id in these and slot is not None:
            was, now = (_state(session, tour, team, played, (m, n))[slot] for m in (n - 1, n))
            if now.wear >= 50 and level(now.wear) != level(was.wear):
                found[slot] = now._replace(type=row.pitch_type or now.type)
    return [found[slot] for slot in sorted(found)]


def website(session, tour):
    """The tournament page's section: every team's pitches."""
    from models import TournamentTeam
    if not on(tour):
        return None
    teams = session.query(TournamentTeam).filter_by(tournament_id=tour.id).order_by(TournamentTeam.sort_order, TournamentTeam.id).all()
    return [dict(team=t, chosen=len(_listed(t.ground_pitches_json)) == PITCHES, now=standing(session, tour, t), **view(session, tour, t)) for t in teams]
