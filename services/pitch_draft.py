"""The pitch draft: every team picks three different types for its home ground.

There is a fixed number of pitches of each type, seven for fifteen teams, so not
everybody can have a spinners' ground. The order is the coach draft's the other
way round: who picked first there picks last here. Three rounds, each the other
way round than the one before. Picks are free, and everybody ends up with three:
when the time is up, or a team has no owner, the pick is made for them.

During the season a team can lay a new pitch from the spare ones, for club money
(``relay``). The old one goes back, the new one is fresh. How many are spare is
counted from what the teams have.

The changes go through ``_Change``, like the coach draft's: the lock of the
tournament, then of the draft.
"""
from collections import Counter
from datetime import datetime, timedelta
import json
import random
from types import SimpleNamespace

from sqlalchemy import select

from services import club_business as Biz, club_coaches as C, home_ground as G
from services.team_sheet import Refused, _still_theirs

SECONDS = 60
LEFT = 10               # at least this long when a paused pick goes on
LATE = timedelta(minutes=5)     # nobody watched the clock: the team gets its time again


def copies(teams):
    """Pitches of each type: enough for three a team, and some to spare. 15 teams: 7 of each, 49."""
    return teams * G.PITCHES // len(G.every_type()) + 1


def _draft():
    from models import TournamentPitchDraft
    return TournamentPitchDraft.__table__


def world(db, tour_id):
    """The draft as it is, or None. ``clubs``: ``{team id: (team, kinds)}``, ``left``: ``{type: spare ones}``."""
    from models import TournamentTeam
    draft = db.execute(select(_draft()).where(_draft().c.tournament_id == int(tour_id))).first()
    if draft is None:
        return None
    t, log, order = TournamentTeam.__table__, json.loads(draft.log_json or "[]"), json.loads(draft.order_json or "[]")
    clubs = {team.id: SimpleNamespace(team=team, kinds=[]) for team in db.execute(select(t).where(t.c.tournament_id == int(tour_id)).order_by(t.c.sort_order, t.c.id))}
    for e in log:
        if e["t"] in clubs:
            clubs[e["t"]].kinds.append(e["k"])
    if draft.status == "done":      # an admin or the club's purse may have changed them since
        for club in clubs.values():
            club.kinds = G.types(club.team)
    used = Counter(k for club in clubs.values() for k in club.kinds)
    return SimpleNamespace(draft=draft, order=order, log=log, clubs=clubs, bid=None, left={k: draft.copies - used[k] for k in G.every_type()})


def on_turn(w, turn=None):
    """The team whose pick it is. None after the last one, and for a team that was removed: ``tick`` moves on."""
    team_id = _place(w, turn)
    return team_id if team_id in w.clubs else None


def _place(w, turn=None):
    n, turn = len(w.order), w.draft.turn if turn is None else turn
    if not n or turn >= n * G.PITCHES:
        return None
    lap, place = divmod(turn, n)
    return w.order[place if lap % 2 == 0 else n - 1 - place]


def token(w):
    """Names this very pick. A draft that is held again starts at pick 0 too, so the number alone isn't enough."""
    return f"{round((w.draft.created_at - datetime(1970, 1, 1)).total_seconds() * 1000)}-{w.draft.turn}"


def _enough(left, needs):
    """Can all these teams still get their pitches? ``needs``: ``[(types they have, how many more)]``."""
    given = {k: [] for k in left}

    def find(i, tried):
        for k in left:
            if k in needs[i][0] or i in given[k] or k in tried:
                continue
            tried.add(k)
            if len(given[k]) < left[k]:
                given[k].append(i)
                return True
            for other in given[k]:
                if find(other, tried):      # it takes another type instead
                    given[k][given[k].index(other)] = i
                    return True
        return False
    return all(find(i, set()) for i, (_has, more) in enumerate(needs) for _ in range(more))


def options(w, team_id):
    """The types this team can pick: those that are left, and leave three different ones for everybody."""
    def fits(kind):
        needs = [([*c.kinds, kind], G.PITCHES - len(c.kinds) - 1) if i == team_id else (c.kinds, G.PITCHES - len(c.kinds)) for i, c in w.clubs.items() if i in w.order]
        return _enough({k: n - (k == kind) for k, n in w.left.items()}, needs)
    return [k for k in w.left if w.left[k] > 0 and k not in w.clubs[team_id].kinds and fits(k)]


def _best(w, team_id):
    """The pick made for a team: what it had before, else the type with the most to spare."""
    can = options(w, team_id)
    return next((k for k in G.types(w.clubs[team_id].team) if k in can), None) or max(can, key=lambda k: w.left[k])


def _entry(w, team_id, kind, how):
    """A line of the log. ``r``: the revision it comes with, so the group hears of a pick that replaced another."""
    return dict(n=w.draft.turn, t=team_id, k=kind, w=how, r=w.draft.rev + 1)


class _Change:
    """One transaction behind the tournament's lock, for the draft in ``w``."""

    def __init__(self, tour_id, new=False):
        self.tour_id, self.new = int(tour_id), new

    def __enter__(self):
        import database
        from models import Tournament
        self.begun = database.engine.begin()
        self.db = self.begun.__enter__()
        try:
            self.db.execute(select(Tournament.id).where(Tournament.id == self.tour_id).with_for_update()).first()
            self.look()
            if self.w is None and not self.new:
                raise Refused("This tournament has no pitch draft.")
        except BaseException as exc:
            self.begun.__exit__(type(exc), exc, exc.__traceback__)
            raise
        return self

    def __exit__(self, *exc):
        return self.begun.__exit__(*exc)

    def look(self):
        self.w = world(self.db, self.tour_id)

    def set(self, **values):
        d = _draft()
        self.db.execute(d.update().where(d.c.tournament_id == self.tour_id).values(rev=d.c.rev + 1, **values))
        self.look()


def _settle(c, turn, log, now):
    """Pick for the teams nobody runs, and start the clock of the next one. After the last pick the teams get their pitches."""
    c.set(turn=turn, log_json=json.dumps(log))
    while (team_id := _place(c.w)) is not None:
        if team_id in c.w.clubs:
            if C._run_by(c.w.clubs[team_id].team):
                return c.set(status="live", ends_at=now + timedelta(seconds=c.w.draft.seconds), left=None)
            log = [*log, _entry(c.w, team_id, _best(c.w, team_id), "auto")]
        c.set(turn=c.w.draft.turn + 1, log_json=json.dumps(log))
    for team_id, club in c.w.clubs.items():
        if len(club.kinds) == G.PITCHES:
            G.put(c.db, c.tour_id, team_id, club.kinds)
    c.set(status="done", ends_at=None, left=None)


def _began(db, teams, hold=False):
    """Is any of these grounds in use? ``hold``: and keep it so until this transaction ends."""
    return any([G._began(db, team, hold) for team in teams])


def start(tour, *, seconds=SECONDS, rng=random):
    """Draw up the order and put the first team on the clock."""
    if not G.on(tour):
        raise Refused("Turn on home grounds for this tournament first.")
    if tour.status == "completed":
        raise Refused("This tournament is over.")
    C._timing(seconds, None)
    C._is_live(tour)
    with _Change(tour.id, new=True) as c:
        from models import TournamentTeam
        if c.w is not None and c.w.draft.status != "done":
            raise Refused("The pitch draft has started already.")
        t, d = TournamentTeam.__table__, _draft()
        teams = c.db.execute(select(t).where(t.c.tournament_id == c.tour_id)).all()
        if len(teams) < 2:
            raise Refused("The draft needs at least two teams.")
        if _began(c.db, teams, hold=True):
            raise Refused("A home match has been played or announced already, so the pitches can't be drafted any more.")
        clubs = C.world(c.db, c.tour_id)
        if clubs and clubs.draft.status in ("live", "paused"):
            raise Refused("Finish the coach draft first: its order decides who picks first here.")
        if clubs and any(club.pitches for club in clubs.clubs.values()):
            raise Refused("A club has paid for a new pitch already, so the pitches can't be drafted any more.")
        last = {team: n for n, team in enumerate(clubs.order if clubs else ())}
        order = sorted((team.id for team in teams), key=lambda i: (-last.get(i, -1), rng.random()))
        c.db.execute(d.delete().where(d.c.tournament_id == c.tour_id))
        c.db.execute(d.insert().values(tournament_id=c.tour_id, status="live", seconds=seconds, copies=copies(len(teams)), order_json=json.dumps(order), turn=0, rev=0, created_at=datetime.utcnow()))
        c.look()
        _settle(c, 0, [], datetime.utcnow())


def pick(tour, team_id, kind, *, only=None, turn=None):
    """``turn``: the ``token`` of the pick the owner was looking at, so a late tap never counts for the next one."""
    with _Change(tour.id) as c:
        w = c.w
        if w.draft.status == "paused":
            raise Refused("The draft is paused.")
        if w.draft.status != "live" or turn is not None and turn != token(w):
            raise Refused("Too late: that pick is over.")
        if on_turn(w) != int(team_id):
            raise Refused("It isn't your turn.")
        _still_theirs(c.db, int(team_id), only)
        now = datetime.utcnow()
        if w.draft.ends_at and w.draft.ends_at <= now:
            raise Refused("Too late: the time is up.")
        if kind in w.clubs[int(team_id)].kinds:
            raise Refused(f"You have a {kind} pitch already. Choose three different types.")
        if not isinstance(kind, str) or kind not in options(w, int(team_id)):
            if not isinstance(kind, str) or kind not in w.left:
                raise Refused("Choose one of the types.")
            raise Refused(f"All {kind} pitches are gone." if w.left[kind] < 1 else f"The last {kind} pitch is needed by a team that has no other choice. Choose another type.")
        _settle(c, w.draft.turn + 1, [*w.log, _entry(w, int(team_id), kind, "pick")], now)


def tick(tour_id, now=None):
    """Time is up: the pick is made for them. True when something happened."""
    now = now or datetime.utcnow()
    with _Change(tour_id) as c:
        w, d = c.w, c.w.draft
        if d.status != "live":
            return False
        team_id = on_turn(w)
        if team_id is None:
            _settle(c, d.turn, w.log, now)
        elif d.ends_at is None or d.ends_at > now:
            return False
        elif now - d.ends_at > max(LATE, timedelta(seconds=d.seconds // 10)):
            c.set(ends_at=now + timedelta(seconds=d.seconds))
        else:
            _settle(c, d.turn + 1, [*w.log, _entry(w, team_id, _best(w, team_id), "time")], now)
        return True


def times(tour, seconds):
    """The time for a pick, from the next one on."""
    C._timing(seconds, None)
    with _Change(tour.id) as c:
        if c.w.draft.status == "done":
            raise Refused("The draft is over.")
        c.set(seconds=seconds)


def pause(tour, now=None):
    with _Change(tour.id) as c:
        if c.w.draft.status != "live":
            raise Refused("The draft isn't running.")
        c.set(status="paused", left=max(LEFT, round((c.w.draft.ends_at - (now or datetime.utcnow())).total_seconds())), ends_at=None)


def resume(tour, now=None):
    with _Change(tour.id) as c:
        if c.w.draft.status != "paused":
            raise Refused("The draft isn't paused.")
        c.set(status="live", ends_at=(now or datetime.utcnow()) + timedelta(seconds=c.w.draft.left or c.w.draft.seconds), left=None)


def undo(tour):
    """Take the last pick of an owner back, with those made for others after it, and stop there."""
    with _Change(tour.id) as c:
        w = c.w
        at = next((i for i in range(len(w.log) - 1, -1, -1) if w.log[i]["w"] != "auto"), None)
        if at is None:
            raise Refused("There is no pick to take back.")
        if w.draft.status == "done":
            clubs = C.world(c.db, c.tour_id)
            if _began(c.db, [club.team for club in w.clubs.values()], hold=True) or clubs and any(club.pitches for club in clubs.clubs.values()):
                raise Refused("The pitches are in use by now, so the picks can't be taken back.")
        c.set(status="paused", turn=w.log[at]["n"], log_json=json.dumps(w.log[:at]), left=w.draft.seconds, ends_at=None)


def finish(tour):
    """End it early: every pick that is left is made for them."""
    with _Change(tour.id) as c:
        if c.w.draft.status not in ("live", "paused"):
            raise Refused("The draft isn't running.")
        while (team_id := _place(c.w)) is not None:
            log = [*c.w.log, _entry(c.w, team_id, _best(c.w, team_id), "auto")] if team_id in c.w.clubs else c.w.log
            c.set(turn=c.w.draft.turn + 1, log_json=json.dumps(log))
        _settle(c, c.w.draft.turn, c.w.log, datetime.utcnow())


# ── A new pitch during the season ────────────────────────────────────

def _spare(w, team, kinds):
    """``{type: how many are left}`` a team could lay now. Without a draft there are always some: None."""
    return {k: max(0, w.left[k]) if w else None for k in G.every_type() if k not in kinds}


def price(club):
    """Of the next new pitch, or None when the club has had them all."""
    return Biz.PITCHES[len(club.pitches)] if len(club.pitches) < len(Biz.PITCHES) else None


def relay(tour, team_id, slot, kind, *, by=None, only=None, cost=None):
    """Lay a new, fresh pitch of another type. ``cost``: the price the owner saw."""
    G._open(tour, SimpleNamespace(tournament_id=tour.id))
    slot = G._slot(slot)
    with C._Change(tour.id) as c:
        club = C._team(c, team_id, only)
        C._not_now(c)
        from models import TournamentTeam
        t = TournamentTeam.__table__
        w, team = world(c.db, tour.id), c.db.execute(select(t).where(t.c.id == club.team.id)).first()
        if w and w.draft.status != "done":
            raise Refused("Wait until the pitch draft is over.")
        games = G._games(c.db, team, hold=True)
        G._lock(c.db, team.id, only)
        kinds, asks = G.types(team), price(club)
        if not w and not G._began(c.db, team):
            raise Refused("You can still change your pitches for free, until your first home match.")
        if asks is None:
            raise Refused(f"You have laid {len(Biz.PITCHES)} new pitches this season. That is the most.")
        if cost is not None and cost != asks:
            raise Refused(f"A new pitch costs {C.money(asks)} now. Look again.")
        if kind in kinds:
            raise Refused(f"You have a {kind} pitch already. Choose three different types.")
        if not isinstance(kind, str) or kind not in G.every_type():
            raise Refused("Choose one of the types.")
        if w and w.left[kind] < 1:
            raise Refused(f"No {kind} pitch is spare: other teams have them all.")
        if club.purse < asks:
            raise Refused(f"A new pitch costs {C.money(asks)} and you have {C.money(club.purse)}.")
        if any(g.status == "live" for g in games):
            raise Refused("A match is being played at your ground. Wait until it is over.")
        if any(g.ground_slot == slot and g.status != "completed" and G.told(g) for g in games):
            raise Refused("Both captains have been told about this pitch. Wait until that match is over.")
        kinds[slot] = kind
        G.put(c.db, tour.id, team.id, kinds)
        c.deal(team.id, "pitch", price=asks, note=f"{slot + 1}:{kind}", done_by=by)
        c.set()
    return kind


def new_pitch(session, tour, team):
    """For the owner's screen: ``{price, left, no, types}``, or None where pitches are not for sale."""
    w, clubs = world(session, tour.id), C.world(session, tour.id)
    club = clubs and clubs.clubs.get(team.id)
    if not club or tour.status == "completed" or w and w.draft.status != "done" or not w and not G._began(session, team):
        return None
    asks = price(club)
    no = None
    if clubs.draft.status in ("live", "paused"):
        no = "Wait until the coach draft is over."
    elif asks is None:
        no = f"You have laid {len(Biz.PITCHES)} new pitches this season. That is the most."
    elif club.purse < asks:
        no = f"A new pitch costs {C.money(asks)} and you have {C.money(club.purse)}."
    return dict(price=asks, purse=club.purse, left=len(Biz.PITCHES) - len(club.pitches), no=no, types=[dict(name=k, spare=n) for k, n in _spare(w, team, G.types(team)).items() if n != 0])


# ── For the screens ──────────────────────────────────────────────────

def board(session, tour, now=None):
    """The draft as anyone can see it, or None."""
    from engine.pitch_registry import profile
    w = world(session, tour.id) if G.on(tour) else None
    if w is None:
        return None
    d, up = w.draft, on_turn(w) if w.draft.status in ("live", "paused") else None
    left = max(0, round((d.ends_at - (now or datetime.utcnow())).total_seconds())) if d.ends_at else d.left
    n = len(w.order) or 1
    return dict(
        status=d.status, seconds=d.seconds, copies=d.copies, left=left,
        turn=dict(team=up, no=token(w), round=d.turn // n + 1, pick=d.turn % n + 1, next=[i for i in (on_turn(w, d.turn + k) for k in (1, 2, 3)) if i], can=options(w, up)) if up else None,
        types=[dict(name=k, about=profile(k).blurb, helps=G.helps(k, 0), left=max(0, w.left[k])) for k in w.left],
        teams=[dict(id=i, kinds=w.clubs[i].kinds) for i in [*(i for i in w.order if i in w.clubs), *(i for i in w.clubs if i not in w.order)]],
        last=[dict(team=e["t"], kind=e["k"], what=e["w"]) for e in w.log[::-1][:6] if e["t"] in w.clubs])


def from_website(tour, form):
    """One of the buttons of the section. Returns what to say."""
    what = form.get("do")
    if what == "start":
        start(tour, seconds=C.read_time(form, "seconds") or 0)
        return "The pitch draft has started."
    if what == "time":
        times(tour, C.read_time(form, "seconds") or 0)
        return "The time for a pick is saved. It counts from the next pick on."
    done = dict(pause=(pause, "The pitch draft is paused."), resume=(resume, "The pitch draft goes on."), undo=(undo, "The last pick was taken back. Press Go on when you are ready."),
                finish=(finish, "The pitch draft is over. Every team has three pitches."))
    if what not in done:
        raise Refused("That could not be read.")
    done[what][0](tour)
    return done[what][1]


def website(session, tour):
    w = world(session, tour.id) if G.on(tour) else None
    if w is None:
        return dict(draft=None, time=C.in_units(SECONDS))
    up = on_turn(w) if w.draft.status in ("live", "paused") else None
    return dict(draft=w.draft, time=C.in_units(w.draft.seconds), up=w.clubs[up].team.name if up else None, left=w.left, taken={i: c.kinds for i, c in w.clubs.items()}, began=_began(session, [club.team for club in w.clubs.values()]))
