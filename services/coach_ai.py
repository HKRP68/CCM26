"""The AI finishes the coach draft: every club gets the kinds of coach it still misses.

Nobody waits and nobody counters. First every club gets one of each kind it can
pay, the cheapest there are. Then, in the order of the draft and one coach at a
time, each club takes the better coach that helps it most for the money:

- need: a Spin Coach is worth more to a club with three spinners than to one
  with none (``worth``, from the eleven that would play), and coaches on the
  owner's own list come first;
- purse: what every club starts the season with, or what is left when that is
  switched off, has to pay the match fees of the season, together with what
  tickets, TV and the sponsor are expected to bring.

The whole run is one entry of the draft's log, so "Take back the last pick"
takes all of it back.
"""
from collections import Counter
from datetime import datetime
import json
import random
import time
from types import SimpleNamespace

from services import club_coaches as C
from services.club_coaches import CRORE, KINDS, Refused

#: Who a club without a squad would be: batters and all-rounders, fast bowlers, spinners.
USUAL = (7, 4, 2)


# ── What a club needs ────────────────────────────────────────────────

def worth(bats, pace, spin):
    """What one star of each kind gives this eleven, in rating points of all its players."""
    bowls, p = pace + spin, C.POWER
    return dict(head=p["head"] * (bats + bowls), bat=p["bat"] * bats, pace=p["pace"] * pace, spin=p["spin"] * spin, field=p["field"] * C.SAVES * bowls + 1, mental=1.0)


def _eleven(session, tour, team):
    """``(batters and all-rounders, fast bowlers, spinners)`` in the side that would play now."""
    from engine.approach_modifiers import is_spin
    from models import ChallengePlayer as P
    from services import team_sheet, xi_rules as R
    from services.cipl_match import approach_bowling_type
    if not team.challenge_team_id:
        return USUAL
    found = team_sheet.named(session, tour, team)
    xi = found["xi"] if found else sorted(session.query(P).filter_by(team_id=team.challenge_team_id), key=lambda p: -R.challenge_numeric_rating(p))[:11]
    if len(xi) < 11:
        return USUAL
    role = {p.id: R.challenge_player_category(p) for p in xi}
    bowlers = [p for p in xi if role[p.id] in ("Bowler", "All-rounder")]
    spin = sum(is_spin(approach_bowling_type(R.challenge_player_details(p))) for p in bowlers)
    return sum(r != "Bowler" for r in role.values()), len(bowlers) - spin, spin


def _needs(tour):
    from database import get_session
    from models import Tournament, TournamentTeam
    session = get_session()
    try:
        tour = session.get(Tournament, tour.id)
        return {t.id: worth(*_eleven(session, tour, t)) for t in session.query(TournamentTeam).filter_by(tournament_id=tour.id)}
    finally:
        session.rollback()
        session.close()


def _season(db, w):
    """``{team id: (home matches, matches)}`` still to play. Before there is a schedule: everyone once."""
    from sqlalchemy import select
    m = C._tables().match
    rows = db.execute(select(m.c.team1_id, m.c.team2_id, m.c.home_team_id, m.c.status).where(m.c.tournament_id == w.draft.tournament_id)).all()
    if not rows:
        return {i: (len(w.clubs) // 2, len(w.clubs) - 1) for i in w.clubs}
    left, home = Counter(), Counter()
    for r in rows:
        if r.status != "completed":
            left.update({r.team1_id, r.team2_id} - {None})
            home[r.home_team_id] += 1
    return {i: (home[i], left[i]) for i in w.clubs}


def _clubs(db, w, needs):
    """What the plan knows of each club that misses a kind."""
    out, season, same = {}, _season(db, w), w.draft.season_purse if not w.draft.season_at else None
    for i, club in w.clubs.items():
        have = {s.kind for s in club.staff}
        missing = [k for k in KINDS if k not in have]
        if not missing:
            continue
        home, games = season[i]
        gate = C.crowd(sum(club.form[-5:]), club.ticket, seats=club.seats) * club.ticket
        income = home * gate + games * (C.TV + (club.sponsor["match"] if club.sponsor else 0))
        out[i] = SimpleNamespace(purse=club.purse, missing=missing, worth=needs.get(i) or worth(*USUAL), wishes=C.wishes(club.team), home=home,
                                 same=bool(same), spare=(same or club.purse) + income - sum(s.owed for s in club.staff) - home * sum(s.fee for s in club.staff))
    return out


# ── The plan ─────────────────────────────────────────────────────────

def _value(club, coach):
    """How much this club wants this coach. The owner's own list counts for more than a star."""
    wish = club.wishes.index(coach.id) if coach.id in club.wishes else None
    return club.worth[coach.kind] * coach.stars + (0 if wish is None else 2 + club.worth[coach.kind] * 1.5 / (1 + wish / 10))


def _over(club, staff):
    """How much these cost above the purse."""
    return max(0, sum(c.price for c in staff.values()) - club.purse)


def _lasts(club, staff):
    """Does the money last for the season with these?"""
    return sum((0 if club.same else c.price) + club.home * c.fee for c in staff.values()) <= club.spare


def plan(clubs, coaches, order=()):
    """``{team id: {kind: coach}}``. ``clubs``: from ``_clubs``. ``coaches``: who is free. ``order``: who chooses first."""
    order = [*dict.fromkeys(i for i in order if i in clubs), *(i for i in clubs if i not in order)]
    got, pool = {i: {} for i in clubs}, {k: sorted((c for c in coaches if c.kind == k), key=lambda c: (c.price, c.fee, c.id)) for k in KINDS}
    # One of each kind for everyone, the cheapest; where they differ, the dearer ones go to whoever has more left.
    for kind in KINDS:
        who = sorted((i for i in order if kind in clubs[i].missing), key=lambda i: sum(c.price for c in got[i].values()) - clubs[i].purse)
        cheap, pool[kind] = pool[kind][:len(who)], pool[kind][len(who):]
        # Too few of a kind: the first in the order of the draft get them.
        who = [i for i in who if i in sorted(who, key=order.index)[:len(cheap)]]
        for i, coach in zip(who, reversed(cheap)):
            got[i][kind] = coach
    _afford(clubs, got, pool)
    better, more = lambda i, c: _value(clubs[i], c) - _value(clubs[i], got[i][c.kind]), True
    while more:
        more = False
        for i in order:
            moves = []
            for kind, now in got[i].items():
                for coach in pool[kind]:
                    then = {**got[i], kind: coach}
                    gain = better(i, coach)
                    if gain > 1e-9 and not _over(clubs[i], then) and (_lasts(clubs[i], then) or coach.price <= now.price and coach.fee <= now.fee):
                        moves.append((gain / (max(0, coach.price - now.price) + CRORE / 4), gain, -coach.price, -coach.id, coach))
            if moves:
                coach = max(moves, key=lambda m: m[:4])[-1]
                pool[coach.kind].remove(coach)
                pool[coach.kind].append(got[i][coach.kind])
                got[i][coach.kind] = coach
                more = True
    return got


def _afford(clubs, got, pool):
    """Clubs that can't pay theirs change with one that can; when that isn't enough they go without the kind that helps them least."""
    for i in sorted(got, key=lambda i: clubs[i].purse):
        while over := _over(clubs[i], got[i]):
            best = None
            for kind, mine in got[i].items():
                for j in got:
                    theirs = got[j].get(kind)
                    if j == i or theirs is None or theirs.price >= mine.price or _over(clubs[j], {**got[j], kind: mine}):
                        continue
                    gain = min(over, mine.price - theirs.price)
                    if best is None or gain > best[0]:
                        best = gain, j, kind
            if best is None:
                kind = min(got[i], key=lambda k: (k == "head", clubs[i].worth[k]))
                pool[kind].append(got[i].pop(kind))
                continue
            _gain, j, kind = best
            got[i][kind], got[j][kind] = got[j][kind], got[i][kind]


# ── Doing it ─────────────────────────────────────────────────────────

def missing(w):
    """How many coaches the clubs still miss."""
    return sum(len(KINDS) - len({s.kind for s in club.staff}) for club in w.clubs.values())


def last(w):
    """The log entry of the AI when it was the last to pick, or None."""
    return w.log[-1] if w.log and w.log[-1]["w"] == "ai" else None


def run(tour, rng=random, *, by=None):
    """Pick for every club until the draft is over. Also before it starts, and after it for clubs that miss someone.
    A tournament with too few of a kind (its list was shorter once) gets the extra coaches first.
    Returns ``(coaches signed, extra coaches added, what clubs still miss and why)``."""
    C._is_live(tour)
    C.needs_team_management(tour)
    needs = _needs(tour)
    with C._Change(tour.id) as c:
        now = datetime.utcnow()
        if c.w.draft.status == "setup":
            C.set_order(c, rng)
            c.set(status="paused")
        if c.w.bid is not None:         # whoever offers the most has him
            C._award(c, now)
        if c.w.draft.season_at and not c.begun_season():      # the draft goes on, so with the money of the draft
            c.set(season_at=None)
        w = c.w
        clubs = _clubs(c.db, w, needs)
        if not clubs:
            raise Refused("Every club has all its coaches already.")
        added, wanted = 0, Counter(k for club in clubs.values() for k in club.missing)
        if any(len(C.free(w, k)) < n for k, n in wanted.items()):
            added = C._add_extra_coaches(c.db, c.tour_id)
            c.look()
            w = c.w
        places = [C._place(w, t) for t in range(w.draft.turn, len(w.order) * C.ROUNDS)]
        got = plan(clubs, C.free(w), places or w.order)
        turns, signed = [], []
        first = c.early()
        # Round by round, the Head Coaches first, as in the draft.
        for kind in KINDS:
            for i, staff in got.items():
                if kind in staff:
                    turns.append(first - len(turns))
                    signed.append(staff[kind].id)
                    c.deal(i, "sign", coach_id=staff[kind].id, price=staff[kind].price, fee=staff[kind].fee, turn=turns[-1], done_by=by)
        if not signed:
            raise Refused("No club can pay for a coach it misses. Give the clubs more money, or add cheaper coaches.")
        entry = dict(n=w.draft.turn, t=None, w="ai", r=w.draft.rev + 1, ds=turns, k=signed, a=int(time.time()))
        c.set(status="done", turn=max(w.draft.turn, len(w.order) * C.ROUNDS), ends_at=None, left=None, bid_json=None, log_json=json.dumps([*w.log, entry]))
        return len(signed), added, _short(c.w)


def _short(w):
    """``["Bravo: no Mental Coach, the purse is too small"]``"""
    out = []
    for club in w.clubs.values():
        for kind in (k for k in KINDS if k not in {s.kind for s in club.staff}):
            out.append(f"{club.team.name}: no {KINDS[kind][0]}, {'the purse is too small' if C.free(w, kind) else 'there are none left'}")
    return out


def said(result):
    """What to tell the admin."""
    n, added, short = result
    words = f"The AI signed {n} {'coach' if n == 1 else 'coaches'}. "
    if added:
        words += f"There were too few of a kind, so {added} extra coaches were added to the list. "
    return words + (f"Still missing: {'; '.join(short)}." if short else "Every club has all six kinds now.")
