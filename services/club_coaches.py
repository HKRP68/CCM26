"""Clubs with a purse, and the coaches they hire.

An admin switches it on for a tournament. Every club then has what the player
auction left it plus the same grant, and picks coaches in a draft: Head Coaches
first, then one of each other kind. A coach costs a price once and a fee after
every home match. Home matches bring ticket money, every match TV money.

When the draft is over, every club has the same for the season (``season_purse``),
whatever the auction and the draft left it. ``season_at`` is when that was.

A club that can't pay a fee has an angry coach: he helps no more and unsettles
the team. When his next fee can't be paid either he leaves, and any club can
sign him. ``power`` is all the coaches do in a match; it goes into the frozen
snapshot of ``tournament_dynamics`` and stays inside its limit.

Only what clubs do is kept (``TournamentClubDeal``). Purses, unpaid fees and who
has left are worked out from that and the completed matches, so taking a result
back also takes its money back. Money is in whole rupees.

A coach who is picked in the draft is not signed at once: for some time any club can
offer more (``counter``). The highest price gets him, when the time is up, when no
club is left that could offer more or hasn't said no (``decline``), or when an admin
says so (``sell``). A club that loses its pick that way picks again.

A new season of a league starts with the coaches and the sponsor each club had
at the end of the last one (``_carry``). The draft then fills the empty places.

Every change locks the tournament's draft row and reads again behind that lock,
so two clubs can't sign the same coach. Stats HQ can't write through a session,
so changes go through the engine.
"""
from datetime import datetime, timedelta
import json
import random
import re
from types import SimpleNamespace

from sqlalchemy import select

from services import club_business as Biz

from services.team_sheet import Refused, _still_theirs

LAKH, CRORE = 100_000, 10_000_000
GRANT, START = 10 * CRORE, 3 * CRORE     # to draft with, on top of what the auction left; to play the season with
SECONDS = 90
SEATS, TV = Biz.SEATS, 3 * LAKH
TICKETS = (50, 75, 100, 125, 150, 200)
KINDS = {
    "head": ("Head Coach", "A small lift for the whole team."),
    "bat": ("Batting Coach", "Better batting for batters and all-rounders."),
    "pace": ("Pace Coach", "Better bowling for the fast bowlers."),
    "spin": ("Spin Coach", "Better bowling for the spinners."),
    "field": ("Fielding Coach", "Fewer dropped catches and misfields."),
    "mental": ("Mental Coach", "Calmer under pressure. A defeat hurts morale less."),
}
ROUNDS = len(KINDS)
#: By stars: (price, fee) of a Head Coach and of the others.
PRICES = {"head": ((150, 9), (250, 15), (400, 21))}
OTHERS = ((50, 4), (100, 7), (200, 10))
NAMES = {
    "head": ("Chandrakant Pandit, Kumar Sangakkara, Andrew McDonald, Phil Simmons, Mickey Arthur, Hemang Badani",
             "Gautam Gambhir, Tom Moody, Brendon McCullum, Daniel Vettori, Justin Langer, Trevor Bayliss, Ravi Shastri",
             "Stephen Fleming, Ricky Ponting, Andy Flower, Ashish Nehra, Mahela Jayawardene, Rahul Dravid, Gary Kirsten"),
    "bat": ("Pravin Amre, Michael Di Venuto, Sitanshu Kotak, Neil McKenzie, Ashwell Prince",
            "Dinesh Karthik, Sanjay Bangar, Abhishek Nayar, Marcus Trescothick, Mohammad Yousuf",
            "Michael Hussey, Jacques Kallis, Vikram Rathour, Lance Klusener, Kieron Pollard"),
    "pace": ("Ottis Gibson, Chaminda Vaas, James Franklin, Lakshmipathy Balaji, Eric Simons",
             "Waqar Younis, Morne Morkel, Shane Bond, Courtney Walsh, Dwayne Bravo",
             "Dale Steyn, Lasith Malinga, Allan Donald, Zaheer Khan, Bharat Arun"),
    "spin": ("Narendra Hirwani, Jeetan Patel, Ramesh Powar, John Davison",
             "Rangana Herath, Sairaj Bahutule, Sunil Joshi, Sridharan Sriram",
             "Muttiah Muralitharan, Anil Kumble, Saqlain Mushtaq, Mushtaq Ahmed"),
    "field": ("Biju George, Richard Halsall, Mike Young, Carl Hopkinson",
              "Ryan ten Doeschate, James Pamment, Trevor Penney, Steve Rixon",
              "Jonty Rhodes, R. Sridhar, T. Dilip, Mohammad Kaif"),
    "mental": ("Steve Bull, Mark Bawden", "Jeremy Snape, Rudi Webster, Sandy Gordon", "Paddy Upton, Mike Horn"),
}
# Keep the additions separate so an existing or returning tournament can gain
# these coaches without restoring other defaults an admin deliberately removed.
EXTRA_NAMES = {
    "head": ("", "", "Charlotte Edwards, Lisa Keightley"),
    "bat": ("", "Anju Jain", "Amol Muzumdar, Devieka Palshikaar"),
    "pace": ("", "Umar Gul, Catherine Dalton", "Jhulan Goswami"),
    "spin": ("Richard Dawson", "Peter Such, Alex Hartley", "Saeed Ajmal, Carl Crowe, Kristen Beams"),
    "field": ("", "Nic Pothas, Grant Bradburn, Shane McDermott", "Paul Collingwood, Sarah Taylor, Lydia Greenway"),
    "mental": ("William Winstone, Joce Brooks, Bill Filby, Tom Cross, Sion Thomas",
               "Tom Dawson-Squibb, Mugdha Bavare, Rebecca Symes", "David Young"),
}
NAMES = {kind: tuple(", ".join(filter(None, (base, extra))) for base, extra in zip(by_stars, EXTRA_NAMES[kind]))
         for kind, by_stars in NAMES.items()}
WISHES = 30
LATE = timedelta(seconds=60)    # a pick the bot slept through for this long, or a tenth of its time, starts again
COUNTER, STEP, COUNTERS = 20, 25 * LAKH, 2      # seconds to offer more, how much more at least, and for how many picks of others in a draft
QUICK = 20                      # seconds for a club that let its last pick run out, or a fifth of a pick when that is more
DAY = 86400                     # the longest pick, in seconds
IST = timedelta(hours=5, minutes=30)
UNPAID, LEFT = -5.0, -8.0       # morale


def money(rupees):
    """"4 Cr", "24.6 lakh"."""
    sign, value = "-" if rupees < 0 else "", abs(rupees)
    size, unit = (CRORE, "Cr") if value >= CRORE else (LAKH, "lakh")
    return f"{sign}{value / size:.2f}".rstrip("0").rstrip(".") + f" {unit}"


def cost(kind, stars):
    price, fee = PRICES.get(kind, OTHERS)[stars - 1]
    return price * LAKH, fee * LAKH


# ── A club's money, without a database ───────────────────────────────

def crowd(form, ticket, playoff=False, seats=SEATS, fans=Biz.FANS, rivalry=False):
    """Who comes to a home match. ``form``: wins less losses in the last five. A club with many fans fills more of it, and so does a rival."""
    share = .625 + .03 * form + (.15 if playoff else 0) + (.12 if rivalry else 0) - .5 * (ticket / 100 - 1) + max(-.05, min(.15, (fans - Biz.FANS) / 400_000))
    return round(seats * max(.1, min(1.0, share)))


def fold(opening, events, team_id=0):
    """A club after ``events``, in order: ``("sign", coach, price, fee)``, ``("go", id)``, ``("pay", id)``,
    ``("ticket", price)``, ``("seats", price, how many)``, ``("pitch", price, note)``, ``("sponsor", key[, name])``, ``("season", what everybody has now)``, from last season ``("keep", coach, price, fee)`` and ``("owe", id, amount)``, ``("shop", item, price)``, ``("physio", name or None, price, fee)``, or ``("match", game)`` with ``game``: id, home, res (1, -1 or 0),
    playoff, final, counts, fans (before it), after (fans after it), rivalry. ``team_id``: whose sponsors they are.

    ``work``: what each coach did here, ``{id: coach, games, price, fees, since, left}``; ``left`` is None while he is
    in the staff, or go | angry | replaced | taken."""
    club = SimpleNamespace(purse=opening, ticket=100, staff=[], book=[], form=[], games={}, shaken=[], gate=None, sponsor=None, crowds=[], marks={}, done={}, on_now=False, seats=SEATS, pitches=[], work={},
                           shop={}, physio=None, walked=None, fans=Biz.FANS, crowds_won={})

    def move(at, what, amount, **more):
        club.purse += amount
        club.book.append(dict(at=at, what=what, amount=amount, purse=club.purse, **more))

    def drop(c, why="replaced"):
        club.staff.remove(c)
        club.work[c.id].left = why

    def paid(c, amount):
        club.work[c.id].fees += amount
    for at, what, *given in events:
        held = {c.id: c for c in club.staff}
        if what in ("sign", "keep"):
            coach, price, fee = given
            if coach.id in held:        # he had left and come back, and the result that made him leave was taken back
                continue
            for other in [c for c in club.staff if c.kind == coach.kind]:       # the same, and someone else had replaced him
                drop(other)
            club.staff.append(SimpleNamespace(id=coach.id, name=coach.name, kind=coach.kind, stars=coach.stars, price=price, fee=fee, owed=0, since=at, kept=what == "keep"))
            job = club.work.setdefault(coach.id, SimpleNamespace(coach=coach, games=[], price=0, fees=0, since=at, left=None))
            job.left, job.price = None, job.price + (price if what == "sign" else 0)
            if what == "sign":
                move(at, "sign", -price, coach=coach.name)
        elif what == "owe" and given[0] in held:        # still angry from last season
            held[given[0]].owed = given[1]
        elif what == "taken" and given[0] in held:      # signed elsewhere since: only after a result was taken back
            drop(held[given[0]], "taken")
        elif what == "go" and given[0] in held:
            c = held[given[0]]
            last = min(max(0, club.purse), c.owed or c.fee)
            move(at, "go", -last, coach=c.name)
            paid(c, last)
            drop(c, "go")
        elif what == "pay" and given[0] in held and 0 < held[given[0]].owed <= club.purse:
            c = held[given[0]]
            move(at, "pay", -c.owed, coach=c.name)
            paid(c, c.owed)
            c.owed = 0
        elif what == "season":
            move(at, "season", given[0] - club.purse)
        elif what == "ticket":
            club.ticket = given[0]
        elif what == "seats":
            club.seats += given[1]
            if given[0]:
                move(at, "seats", -given[0], name=f"{club.seats:,} seats now")
        elif what == "pitch":
            club.pitches.append(given[1])
            move(at, "pitch", -given[0], name="Pitch {}: {}".format(*(given[1] or "?:?").split(":")))
        elif what == "shop" and given[0] in Biz.ITEM and given[0] not in club.shop:
            club.shop[given[0]] = SimpleNamespace(since=at, earned=0)
            if given[1]:
                move(at, "stock", -given[1], name=Biz.ITEM[given[0]].title)
        elif what == "physio":
            name, price, fee = given
            club.physio = SimpleNamespace(name=name, stars=Biz.PHYSIOS[name], price=price or Biz.CARE[Biz.PHYSIOS[name]][0], fee=fee, since=at) if name in Biz.PHYSIOS else None
            club.walked = None
            if club.physio and price:
                move(at, "physio", -price, coach=name)
        elif what == "nophysio" and club.physio and club.physio.name == given[0]:     # signed elsewhere since: only after a result was taken back
            club.physio = None
        elif what == "sponsor" and Biz.may_sign(club):
            club.sponsor = Biz.sponsor(team_id, *given)
        elif what == "match":
            game = given[0]
            calm = max((c.stars for c in club.staff if c.kind == "mental" and not c.owed), default=0)
            club.shaken, mood = [], 0.0
            unpaid, left, walked = [], [], None
            known, after, hot = getattr(game, "fans", None), getattr(game, "after", None), getattr(game, "rivalry", False)
            before = club.fans if known is None else known
            club.fans = Biz.guess(before, game.res, hot) if after is None else after
            for c in club.staff:        # whoever is there when it is played has the match, also one who leaves after it
                club.work[c.id].games.append(game)
            if game.counts:
                came = crowd(sum(club.form[-5:]), club.ticket, game.playoff, club.seats, before, hot) if game.home else None
                if came is not None:
                    club.gate = dict(match=game.id, crowd=came, ticket=club.ticket, income=came * club.ticket)
                    club.crowds.append(came)
                    move(at, "tickets", came * club.ticket, match=game.id, crowd=came, ticket=club.ticket)
                move(at, "tv", TV, match=game.id)
                first = game.playoff and not club.marks.get("playoffs")
                if club.sponsor:
                    move(at, "sponsor", Biz.pays(club.sponsor, game.res, first), match=game.id, name=club.sponsor["name"])
                for kind in ("shop", "ground"):
                    sold = {key: Biz.earns(Biz.ITEM[key], before, game.res, came, game.playoff) for key in club.shop if Biz.ITEM[key].kind == kind}
                    for key, amount in sold.items():
                        club.shop[key].earned += amount
                    if sum(sold.values()):
                        move(at, kind, sum(sold.values()), match=game.id, name=", ".join(Biz.ITEM[key].title for key in sorted(sold, key=sold.get, reverse=True)[:2]))
                for need, bonus in Biz.CROWDS:
                    if club.fans >= need and need not in club.crowds_won:
                        club.crowds_won[need] = game.id
                        move(at, "fans", bonus, match=game.id, name=f"{need:,} fans")
                Biz.count(club.marks, game.res, game.home, came, game.playoff, game.final)
                for target in Biz.TARGETS:
                    if target.key not in club.done and club.marks[target.key] >= target.need:
                        club.done[target.key] = game.id
                        move(at, "target", target.bonus, match=game.id, name=target.title)
                for c in sorted(club.staff, key=lambda c: c.kind != "head") if game.home else ():
                    if club.purse >= c.owed + c.fee:
                        move(at, "fee", -c.owed - c.fee, match=game.id, coach=c.name)
                        paid(c, c.owed + c.fee)
                        c.owed = 0
                    elif c.owed:
                        left.append(c.name)
                        drop(c, "angry")
                    else:
                        c.owed = c.fee
                        unpaid.append(c.name)
                if game.home and club.physio:
                    if club.purse >= club.physio.fee:
                        move(at, "care", -club.physio.fee, match=game.id, coach=club.physio.name)
                    else:
                        walked = club.walked = club.physio.name
                        club.physio = None
                club.shaken, mood = left, UNPAID * len(unpaid) + LEFT * len(left)
            club.form.append(game.res)
            club.games[game.id] = dict(unpaid=unpaid, left=left, walked=walked, mood=mood, calm=1 - .12 * calm)
    return club


# ── What they do in a match ──────────────────────────────────────────

#: Rating points for each star, on "normal". ``field``: points of fielding, ``mental``: lean of the captaincy band.
#: Measured with ``tools/dynamics_impact.py``.
POWER = {"head": .35, "bat": .5, "pace": .8, "spin": .8, "field": 6, "mental": .3}
#: Catches and stops save the bowlers runs: their points for each point of fielding.
SAVES = 1 / 15
ANGRY, SHAKEN = .5, .8          # what an unpaid coach costs every player, and one who just left


def power(club):
    """``{head, bat, pace, spin, field, mental, trouble}`` for the match snapshot, or None without coaches."""
    out = {c.kind: POWER[c.kind] * c.stars for c in club.staff if not c.owed}
    trouble = ANGRY * sum(1 for c in club.staff if c.owed) + SHAKEN * len(club.shaken)
    return dict(out, trouble=trouble) if out or trouble else None


# ── Reading a tournament ─────────────────────────────────────────────

def _tables():
    from models import TournamentClubDeal, TournamentCoach, TournamentCoachDraft, TournamentMatch, TournamentTeam
    return SimpleNamespace(draft=TournamentCoachDraft.__table__, coach=TournamentCoach.__table__, deal=TournamentClubDeal.__table__,
                           team=TournamentTeam.__table__, match=TournamentMatch.__table__)


def draft_of(db, tour_id):
    d = _tables().draft
    return db.execute(select(d).where(d.c.tournament_id == int(tour_id))).first()


def on(db, tour):
    return tour is not None and draft_of(db, tour.id) is not None


def world(db, tour_id):
    """Everything of one tournament, or None where clubs have no purse. ``db``: a session or a connection."""
    t, draft = _tables(), draft_of(db, tour_id)
    if draft is None:
        return None
    of = lambda table: table.c.tournament_id == draft.tournament_id
    teams = db.execute(select(t.team.c.id, t.team.c.name, t.team.c.short_name, t.team.c.club_purse, t.team.c.owner_tg_id, t.team.c.user_tg_id, t.team.c.co_owner_ids_json,
                              t.team.c.coach_wishes_json).where(of(t.team)).order_by(t.team.c.sort_order, t.team.c.id)).all()
    coaches = {c.id: c for c in db.execute(select(t.coach).where(of(t.coach)).order_by(t.coach.c.stars.desc(), t.coach.c.id))}
    deals = db.execute(select(t.deal).where(of(t.deal)).order_by(t.deal.c.at, t.deal.c.id)).all()
    m = t.match
    fans = _fans(db, draft.tournament_id)
    games = db.execute(select(m.c.id, m.c.match_id, m.c.team1_id, m.c.team2_id, m.c.home_team_id, m.c.winner_team_id, m.c.stage, m.c.rivalry, m.c.inn1_balls, m.c.result_type, m.c.completed_at, m.c.status)
                       .where(of(m), m.c.status.in_(("completed", "live"))).order_by(m.c.completed_at, m.c.id)).all()
    on_now = {i for g in games if g.status == "live" for i in (g.team1_id, g.team2_id)}
    games = [g for g in games if g.status == "completed"]
    events, taken, cares = {team.id: [] for team in teams}, {}, {}
    for d in deals:
        if d.tournament_team_id not in events:
            continue
        if d.what in ("sign", "keep"):
            coach = coaches.get(d.coach_id)
            if coach is None:
                continue
            for other in {taken.get(d.coach_id)} - {None, d.tournament_team_id}:
                events[other].append((d.at, 0, "taken", d.coach_id))
            taken[d.coach_id] = d.tournament_team_id
            given = (d.what, coach, d.price, d.fee)
        elif d.what == "sponsor":
            given = (d.what, Biz.OFFERS[d.price].key, d.fee)
        elif d.what == "owe":
            given = (d.what, d.coach_id, d.price)
        elif d.what == "seats":
            given = (d.what, d.price, d.fee)
        elif d.what == "pitch":
            given = (d.what, d.price, d.note)
        elif d.what == "shop":
            given = (d.what, d.note, d.price)
        elif d.what == "physio":
            for other in {cares.get(d.note)} - {None, d.tournament_team_id} if d.note else ():
                events[other].append((d.at, 0, "nophysio", d.note))
            cares[d.note] = d.tournament_team_id
            given = (d.what, d.note, d.price or 0, d.fee or 0)
        else:
            given = (d.what, d.price if d.what == "ticket" else d.coach_id)
        events[d.tournament_team_id].append((d.at, 0, *given))
    now = {}
    for g in games:
        for team in {g.team1_id, g.team2_id} & set(events):
            at = g.completed_at or draft.created_at
            before = now.get(team, Biz.FANS)
            now[team] = None if fans is None else before + fans.get((team, g.match_id or -g.id), 0)
            events[team].append((at, 1, "match", SimpleNamespace(
                id=g.id, at=at, home=g.home_team_id == team, res=0 if not g.winner_team_id else 1 if g.winner_team_id == team else -1,
                playoff=(g.stage or "league") not in ("league", "group"), final=g.stage == "final", nr=g.result_type == "no_result", rivalry=bool(g.rivalry), fans=None if fans is None else max(Biz.FEWEST, before), after=now[team] and max(Biz.FEWEST, now[team]), counts=bool(g.inn1_balls and g.result_type != "no_result" and at >= draft.created_at))))
    if draft.season_purse and draft.season_at:
        for rows in events.values():
            rows.append((draft.season_at, .5, "season", draft.season_purse))
    clubs = {}
    for team in teams:
        rows = sorted(events[team.id], key=lambda e: e[:2])     # stable: deals of one moment stay in order
        clubs[team.id] = club = fold((team.club_purse or 0) + draft.grant, [(at, *rest) for at, _rank, *rest in rows], team.id)
        club.team, club.opening, club.on_now = team, (team.club_purse or 0) + draft.grant, team.id in on_now
        club.played = [given[0] for _at, _rank, what, *given in rows if what == "match"]
    hired = {c.id: team_id for team_id, club in clubs.items() for c in club.staff}
    bid = json.loads(draft.bid_json) if draft.bid_json else None
    if bid and not (bid["c"] in coaches and {bid["t"], bid["o"]} <= set(clubs)):     # a team was removed: ``tick`` calls the club again
        bid = None
    return SimpleNamespace(draft=draft, coaches=coaches, clubs=clubs, hired=hired, deals=deals, bid=bid and SimpleNamespace(**bid), order=json.loads(draft.order_json or "[]"), log=json.loads(draft.log_json or "[]"))


def _fans(db, tour_id):
    """``{(team, match): how many fans it brought or cost}`` as ``tournament_dynamics`` counted them, or None where it doesn't."""
    from models import ClubLedger, Tournament, TournamentTeam
    L, T, tour = ClubLedger.__table__, TournamentTeam.__table__, Tournament.__table__
    if not db.execute(select(tour.c.dynamics_enabled).where(tour.c.id == int(tour_id))).scalar():
        return None
    team = {f"challenge:{side}": i for i, side in db.execute(select(T.c.id, T.c.challenge_team_id).where(T.c.tournament_id == int(tour_id))) if side}
    return {(team[key], match): int(moved or 0) for key, match, moved in db.execute(select(L.c.club_key, L.c.source_match_id, L.c.fan_delta).where(L.c.tournament_id == int(tour_id))) if key in team}


def physios(w):
    """``{name: team id}`` of those who have a club."""
    return {club.physio.name: team_id for team_id, club in w.clubs.items() if club.physio}


def care(session, tour_id):
    """``{team id: stars}`` of the clubs with a physio, for ``injury_service``."""
    w = world(session, tour_id)
    return {i: club.physio.stars for i, club in w.clubs.items() if club.physio} if w is not None else {}


def free(w, kind=None):
    return [c for c in w.coaches.values() if c.id not in w.hired and kind in (None, c.kind)]


def options(w, team_id):
    """The coaches a club may sign now: a Head Coach first, one of each kind, none it can't afford."""
    club = w.clubs[team_id]
    have = {c.kind for c in club.staff}
    can = [c for c in free(w) if c.kind not in have and c.price <= club.purse]
    heads = [c for c in can if c.kind == "head"]
    return heads or can


def span(seconds):
    """"90 seconds", "15 minutes", "2 hours", "1 hour 30 min", "3.8 days"."""
    s = max(0, round(seconds))
    if s < 120:
        return f"{s} seconds"
    if s < 3600 and (s % 60 == 0 or s >= 600):
        return f"{round(s / 60)} minutes"
    if s < 3600:
        return f"{s // 60} min {s % 60} sec"
    if s >= 2 * DAY:
        return f"{round(s / DAY, 1):g} days"
    hours, minutes = divmod(round(s / 60), 60)
    return f"{hours} hour{'' if hours == 1 else 's'}" + (f" {minutes} min" if minutes else "")


def until(ends_at, now=None):
    """" (until 21:40 IST)" for a time that is half an hour away or more, else nothing."""
    now = now or datetime.utcnow()
    if ends_at is None or (ends_at - now).total_seconds() < 1700:
        return ""
    end, today = ends_at + IST, now + IST
    return f" (until {end:%H:%M} IST{'' if end.date() == today.date() else f' on {end.day} {end:%B}'})"


def last_call(seconds):
    """With how many seconds left the owner is told again. Never for a short pick."""
    return min(seconds // 6, 1800) if seconds >= 1800 else 0


def read_time(form, name):
    """A number with a unit from the website, in seconds. None when it isn't one."""
    try:
        value, unit = float(form.get(name)), int(form.get(name + "_unit") or 1)
        return round(value * unit) if unit in (1, 60, 3600) and 0 <= value <= DAY else None
    except (TypeError, ValueError):
        return None


def in_units(seconds):
    """``(number, unit)`` as the website shows a time: whole hours, whole minutes, or seconds."""
    return next(((seconds // unit, unit) for unit in (3600, 60) if seconds >= unit and seconds % unit == 0), (seconds, 1))


def contested(w, coach):
    """Can other clubs offer more for this coach when he is picked?"""
    return bool(w.draft.counter_seconds)


def counters(w, team_id):
    """For how many picks of others a club has offered more in this draft."""
    return sum(team_id in e.get("x", ()) for e in w.log) + (w.bid is not None and team_id in w.bid.x)


def _whole(price):
    """An admin can price a coach in parts of a lakh. Clubs offer whole ones."""
    return -(-price // LAKH) * LAKH


def waiting(w):
    """The clubs that can still offer more for the coach on the table and haven't said no."""
    return [i for i, club in w.clubs.items() if i not in getattr(w.bid, "out", ()) and _run_by(club.team) and no_counter(w, i) is None] if w.bid else []


def least(bid):
    """The next offer for the coach on the table."""
    return _whole(bid.p + STEP)


def raises(price):
    """Prices to offer at a tap, above what he costs."""
    return [_whole(price + more) for more in (50 * LAKH, CRORE, 2 * CRORE)]


def no_counter(w, team_id, price=None):
    """Why this club can't offer ``price`` (None: the least) for the coach on the table, or None."""
    bid, club = w.bid, w.clubs[team_id]
    if bid is None:
        return "There is no pick to counter now."
    coach, need = w.coaches[bid.c], least(bid)
    if bid.t == team_id:
        return f"{money(bid.p)} for {coach.name} is your own offer, and it is the highest."
    if any(s.kind == coach.kind for s in club.staff):
        return f"You already have a {KINDS[coach.kind][0]}."
    if team_id != bid.o and team_id not in bid.x and counters(w, team_id) >= COUNTERS:
        return f"You have countered {COUNTERS} picks of other clubs. That is all in one draft."
    if price is not None and price < need:
        return f"The next offer for {coach.name} is at least {money(need)}."
    if max(need, price or 0) > club.purse:
        return f"You have {money(club.purse)}, and an offer for {coach.name} is at least {money(need)}." if price is None or need > club.purse else f"You have only {money(club.purse)}."
    return None


def rupees(text):
    """"5", "5.25 cr", "550 lakh" as rupees, in whole lakh. None when it can't be read."""
    found = re.fullmatch(r"(\d{1,5}(?:\.\d{1,2})?)\s*(c|cr|crore|crores|l|lakh|lakhs)?", str(text or "").strip().lower())
    if not found:
        return None
    value = round(float(found[1]) * (LAKH if (found[2] or "c")[0] == "l" else CRORE))
    return value if value % LAKH == 0 else None


def _place(w, turn=None):
    """Whose place in the order it is. Every round goes the other way round."""
    n = len(w.order)
    turn = w.draft.turn if turn is None else turn
    if not n or turn >= n * ROUNDS:
        return None
    lap, place = divmod(turn, n)
    return w.order[place if lap % 2 == 0 else n - 1 - place]


def on_turn(w, turn=None):
    """The club whose pick it is. None after the last pick, and for a team that was removed: ``tick`` moves on."""
    team_id = _place(w, turn)
    return team_id if team_id in w.clubs else None


def _run_by(team):
    from services.stats_hub.club import people
    return people(team)


# ── Changing it ──────────────────────────────────────────────────────

class _Change:
    """One transaction behind the tournament's lock. ``w`` is the tournament as it is now."""

    def __init__(self, tour_id):
        self.tour_id = int(tour_id)

    def __enter__(self):
        import database
        from models import Tournament
        d = _tables().draft
        self.begun = database.engine.begin()
        self.db = self.begun.__enter__()
        try:
            # The tournament first, as recording a result does: the other way round the two wait for each other.
            self.db.execute(select(Tournament.id).where(Tournament.id == self.tour_id).with_for_update()).first()
            self.db.execute(select(d.c.tournament_id).where(d.c.tournament_id == self.tour_id).with_for_update()).first()
            self.look()
            if self.w is None:
                raise Refused("This tournament doesn't use club purses and coaches.")
        except BaseException as exc:
            self.begun.__exit__(type(exc), exc, exc.__traceback__)
            raise
        return self

    def __exit__(self, *exc):
        return self.begun.__exit__(*exc)

    def look(self):
        self.w = world(self.db, self.tour_id)

    def begun_season(self):
        return any(club.played or club.on_now for club in self.w.clubs.values())

    def set(self, **values):
        d = _tables().draft
        if "status" in values and not (self.w.draft.season_at and self.begun_season()):     # the draft is over, or goes on after all
            values.setdefault("season_at", datetime.utcnow() if values["status"] == "done" else None)
        self.db.execute(d.update().where(d.c.tournament_id == self.tour_id).values(rev=d.c.rev + 1, **values))
        self.look()

    def deal(self, team_id, what, **values):
        if self.w.draft.status == "setup":      # below zero: before the draft, so its picks can still be taken back
            values["turn"] = self.early()
        self.db.execute(_tables().deal.insert().values(tournament_id=self.tour_id, tournament_team_id=team_id, what=what, at=datetime.utcnow(), **values))

    def early(self):
        return min([0, *(d.turn for d in self.w.deals if d.turn is not None)]) - 1

    def moods(self, off=False):
        """Fees that count as paid now, or coaches that never came, change what earlier matches did
        to morale: fold it again, saved together with the change itself."""
        from sqlalchemy.orm import Session
        from services import tournament_dynamics
        with Session(bind=self.db, join_transaction_mode="rollback_only") as session:
            tournament_dynamics.refresh_morale(session, self.tour_id, off)
            session.commit()        # into this transaction, which goes on


def _team(c, team_id, only):
    club = c.w.clubs.get(int(team_id))
    if club is None:
        raise Refused("That team isn't in this tournament.")
    _still_theirs(c.db, int(team_id), only)
    if only is not None:
        from models import Tournament
        T = Tournament.__table__
        if c.db.execute(select(T.c.status).where(T.c.id == c.tour_id)).scalar() == "completed":
            raise Refused("This tournament is over, and so is the club's season.")
    return club


def _coach(c, coach_id):
    found = c.w.coaches.get(int(coach_id)) if str(coach_id).isdigit() else None
    if found is None:
        raise Refused("That coach isn't in this tournament.")
    return found


def _why_not(w, team_id, coach):
    """Why this club can't sign him, or None."""
    if coach.id in options_ids(w, team_id):
        return None
    club, name = w.clubs[team_id], KINDS[coach.kind][0]
    if coach.id in w.hired:
        return f"{coach.name} is with {w.clubs[w.hired[coach.id]].team.name}."
    if any(c.kind == coach.kind for c in club.staff):
        return f"You already have a {name}."
    if coach.price > club.purse:
        return f"{coach.name} costs {money(coach.price)} and you have {money(club.purse)}."
    return "Sign your Head Coach first."


def options_ids(w, team_id):
    return {c.id for c in options(w, team_id)}


# ── The draft ────────────────────────────────────────────────────────

def last_season(session, tour):
    """The tournament of the season before in the same league, if its clubs had coaches."""
    from services import league_season_service as seasons
    season = seasons.season_for_tournament(session, tour.id)
    before = seasons.season_tournament(session, seasons.previous_season(session, season)) if season else None
    return before if on(session, before) else None


def open_for(session, tour, *, grant=None, start=None, seconds=None, counter=None, fresh=False):
    """Switch it on: the catalogue, and what each club had left. Coaches and sponsors of last season stay
    with their club, unless ``fresh``. Returns ``(coaches, sponsors)`` that stayed. The caller commits."""
    from models import Tournament, TournamentCoach, TournamentCoachDraft, TournamentTeam
    if draft_of(session, tour.id) is not None:
        raise Refused("Coaches are on already.")
    before, now, stayed = None if fresh else last_season(session, tour), datetime.utcnow(), (0, 0)
    if before:      # its deals and results of one moment: whoever changes them waits for this lock
        session.query(Tournament.id).filter_by(id=before.id).with_for_update().first()
    was = world(session, before.id) if before else None
    grant = grant if grant is not None else was.draft.grant if was else GRANT
    if start is None:
        start = was.draft.season_purse if was and was.draft.season_purse is not None else START
    seconds = seconds if seconds is not None else was.draft.seconds if was else SECONDS
    counter = counter if counter is not None else was.draft.counter_seconds if was else COUNTER
    session.add(TournamentCoachDraft(tournament_id=tour.id, status="setup", grant=grant, season_purse=start, seconds=seconds, counter_seconds=counter, turn=0, rev=0, created_at=now))
    if was:
        stayed = _carry(session, tour, was, now)
        _add_extra_coaches(session, tour.id)
    else:
        for kind, by_stars in NAMES.items():
            for stars, names in enumerate(by_stars, 1):
                price, fee = cost(kind, stars)
                session.add_all(TournamentCoach(tournament_id=tour.id, name=n, kind=kind, stars=stars, price=price, fee=fee) for n in names.split(", "))
    left = remaining(session, tour)
    for team in session.query(TournamentTeam).filter_by(tournament_id=tour.id):
        if team.club_purse is None:
            team.club_purse = left.get(team.id)
    session.flush()
    return stayed


def _same_clubs(session, tour, was):
    """``{team id: its team id of last season}``: the same side of the league, else the franchise an admin linked
    to it (it may have a new name), else the name. The surest match goes first, and nobody is matched twice."""
    from models import AuctionFranchise, LeagueSeason, TournamentTeam
    from services.auction_service import _team_key
    plain = lambda name: " ".join((name or "").casefold().split())
    teams = lambda tid: session.query(TournamentTeam).filter_by(tournament_id=tid).order_by(TournamentTeam.sort_order, TournamentTeam.id).all()
    linked = {plain(f.name): f.previous_team_id for f in session.query(AuctionFranchise).join(LeagueSeason, LeagueSeason.auction_season_id == AuctionFranchise.season_id)
              .filter(LeagueSeason.tournament_id == tour.id, AuctionFranchise.previous_team_id.isnot(None))}
    old, new, out = teams(was.draft.tournament_id), teams(tour.id), {}
    for before, now in ((lambda t: t.challenge_team_id, lambda t: t.challenge_team_id), (lambda t: t.challenge_team_id, lambda t: linked.get(plain(t.name))),
                        (lambda t: plain(t.name), lambda t: plain(t.name)), (lambda t: _team_key(t.name), lambda t: _team_key(t.name))):
        for team in new:
            found = [o.id for o in old if o.id not in out.values() and now(team) and before(o) == now(team)]
            if team.id not in out and len(found) == 1:
                out[team.id] = found[0]
    return out


def _carry(session, tour, was, now):
    """Last season's list of coaches, and with each club that is back the coaches and the sponsor it ended with:
    at the same fees, and with what it still owes them. New stands, what was built at the ground and the physio stay too. Its money is new."""
    from models import TournamentClubDeal, TournamentCoach, TournamentTeam
    new = {old: TournamentCoach(tournament_id=tour.id, name=c.name, kind=c.kind, stars=c.stars, price=c.price, fee=c.fee) for old, c in sorted(was.coaches.items())}
    session.add_all(new.values())
    session.flush()
    coaches, sponsors, turn, same = 0, 0, 0, _same_clubs(session, tour, was)

    def deal(team, what, **values):
        nonlocal turn
        turn -= 1
        session.add(TournamentClubDeal(tournament_id=tour.id, tournament_team_id=team.id, what=what, turn=turn, at=now, **values))
        session.flush()         # one moment, so they are read in the order of their ids
    for team in session.query(TournamentTeam).filter_by(tournament_id=tour.id).order_by(TournamentTeam.sort_order, TournamentTeam.id):
        club = was.clubs.get(same.get(team.id))
        if club is None:
            continue
        for c in _sorted(club.staff):
            deal(team, "keep", coach_id=new[c.id].id, price=c.price, fee=c.fee)
            if c.owed:
                deal(team, "owe", coach_id=new[c.id].id, price=c.owed)
        if club.sponsor:
            offer = club.sponsor["key"]
            deal(team, "sponsor", price=[o.key for o in Biz.OFFERS].index(offer), fee=Biz.SPONSORS[offer].index(club.sponsor["name"]))
        if club.seats > SEATS:
            deal(team, "seats", price=0, fee=club.seats - SEATS)
        for key in club.shop:
            if Biz.ITEM[key].kind == "ground":
                deal(team, "shop", price=0, note=key)
        if club.physio:
            deal(team, "physio", price=0, fee=club.physio.fee, note=club.physio.name)
        coaches, sponsors = coaches + len(club.staff), sponsors + bool(club.sponsor)
    return coaches, sponsors


def stayed_words(stayed):
    """"Clubs kept 40 coaches and 8 sponsors from last season." or nothing."""
    parts = [f"{n} {word}{'' if n == 1 else 's' if word == 'sponsor' else 'es'}" for n, word in zip(stayed, ("coach", "sponsor")) if n]
    return f"Clubs kept {' and '.join(parts)} from last season." if parts else ""


def auction_of(session, tour):
    """The id of the player auction or draft behind this tournament, or None."""
    from models import AuctionSeason, LeagueSeason
    link = session.query(LeagueSeason.auction_season_id).filter(LeagueSeason.tournament_id == tour.id, LeagueSeason.auction_season_id.isnot(None)).first()
    if link is None and tour.league_id:
        link = session.query(AuctionSeason.id).filter_by(league_id=tour.league_id).order_by(AuctionSeason.id.desc()).first()
    return link[0] if link else None


def remaining(session, tour):
    """``{team id: rupees}`` left in the purses of the player auction or draft behind this tournament."""
    from models import AuctionFranchise, TournamentTeam
    season_id = auction_of(session, tour)
    if season_id is None:
        return {}
    plain = lambda name: " ".join((name or "").casefold().split())
    rows = session.query(AuctionFranchise).filter_by(season_id=season_id).all()
    by_name, by_team = {plain(f.name): f for f in rows}, {f.previous_team_id: f for f in rows if f.previous_team_id}
    out = {}
    for team in session.query(TournamentTeam).filter_by(tournament_id=tour.id):
        found = by_name.get(plain(team.name)) or by_team.get(team.challenge_team_id)
        if found is not None:
            out[team.id] = max(0, int(found.purse_remaining_lakh or 0)) * LAKH
    return out


def _settle(c, now):
    """Move past the clubs that can't pick, and start the clock of the next one that can."""
    w, turn, log = c.w, c.w.draft.turn, list(c.w.log)
    while (team_id := _place(w, turn)) is not None and not (_run_by(w.clubs[team_id].team) and options(w, team_id) if team_id in w.clubs else False):
        log.append(dict(n=turn, t=team_id, w="skip", r=w.draft.rev + 1))
        turn += 1
    if team_id is None:
        c.set(turn=turn, status="done", ends_at=None, left=None, bid_json=None, log_json=json.dumps(log))
        return
    before = next((e["w"] for e in reversed(log) if e["t"] == team_id), None)
    c.set(turn=turn, status="live", ends_at=now + timedelta(seconds=min(max(QUICK, w.draft.seconds // 5), w.draft.seconds) if before == "time" else w.draft.seconds), left=None, bid_json=None, log_json=json.dumps(log))


def _after(c, what, now, coach=None, **more):
    """This turn is over."""
    d = c.w.draft
    entry = dict(n=d.turn, t=_place(c.w), w=what, r=d.rev + 1, **more)
    if coach is not None:
        entry["c"] = coach.id
    t = _tables().draft
    c.db.execute(t.update().where(t.c.tournament_id == c.tour_id).values(turn=d.turn + 1, log_json=json.dumps([*c.w.log, entry])))
    c.look()
    _settle(c, now)


def _offer(c, team_id, coach, price, what, now, by=None):
    """The club on the clock names its coach. He is on the table while others can offer more, or signed at once."""
    no = _why_not(c.w, team_id, coach)
    if no:
        raise Refused(no)
    bid = dict(n=c.w.draft.rev + 1, c=coach.id, p=price, t=team_id, o=team_id, q=None, x=[], w=what, by=by)
    if contested(c.w, coach):
        c.w.bid = SimpleNamespace(**bid)
        if waiting(c.w):
            c.set(bid_json=json.dumps(bid), ends_at=now + timedelta(seconds=c.w.draft.counter_seconds))
            return
    _sign(c, team_id, coach, by=by, turn=c.w.draft.turn, price=price)
    c.look()
    _after(c, what, now, coach, p=price)


def _award(c, now):
    """Nobody offers more: the highest price gets the coach. A club that lost its pick picks again."""
    w, bid = c.w, c.w.bid
    coach, club, took = w.coaches[bid.c], w.clubs[bid.t], bid.t != bid.o
    if coach.id in w.hired or bid.p > club.purse or any(s.kind == coach.kind for s in club.staff):     # an admin or a result changed it meanwhile
        return _settle(c, now)
    turn = c.early() if took else w.draft.turn
    c.deal(bid.t, "sign", coach_id=coach.id, price=bid.p, fee=coach.fee, turn=turn, done_by=bid.by)
    if not took:
        c.look()
        return _after(c, bid.w, now, coach, p=bid.p, x=bid.x)
    c.set(bid_json=None, log_json=json.dumps([*w.log, dict(n=w.draft.turn, t=bid.t, w="counter", r=w.draft.rev + 1, c=coach.id, p=bid.p, o=bid.o, x=bid.x, d=turn)]))
    _settle(c, now)


def counter(tour, team_id, price, *, by=None, only=None, n=None):
    """Offer more for the coach on the table, also the club that picked him. ``n``: the pick they were looking at."""
    with _Change(tour.id) as c:
        _team(c, team_id, only)
        team_id, now, bid = int(team_id), datetime.utcnow(), c.w.bid
        if c.w.draft.status != "live":
            raise Refused("The draft is paused." if c.w.draft.status == "paused" else "The draft isn't running.")
        if bid is None or n is not None and n != bid.n or c.w.draft.ends_at <= now:
            raise Refused("Too late: that pick is over." if bid is None or n is not None and n != bid.n else "Too late: the time is up.")
        if not isinstance(price, int) or isinstance(price, bool) or price % LAKH:
            raise Refused("Give the price in crore, for example 5 or 5.25.")
        no = no_counter(c.w, team_id, price)
        if no:
            raise Refused(no)
        new = dict(vars(bid), p=price, t=team_id, q=bid.t, x=sorted({*bid.x, team_id} - {bid.o}), by=by, out=[i for i in getattr(bid, "out", ()) if i != team_id])
        c.set(bid_json=json.dumps(new), ends_at=now + timedelta(seconds=c.w.draft.counter_seconds or COUNTER))
        coach = c.w.coaches[bid.c]
        if not waiting(c.w):
            _award(c, now)
        return coach


def _on_table(c, n):
    """The coach on the table, who can be sold now. ``n``: the pick they were looking at."""
    if c.w.draft.status != "live":
        raise Refused("The draft is paused." if c.w.draft.status == "paused" else "The draft isn't running.")
    if c.w.bid is None:
        raise Refused("There is no coach on the table now.")
    if n is not None and str(n) != str(c.w.bid.n):
        raise Refused("Too late: that pick is over.")
    return c.w.bid


def decline(tour, team_id, *, only=None, n=None):
    """A club doesn't want the coach on the table. When no club is left that could, he is sold at once.
    Returns the names of the clubs that can still offer more."""
    with _Change(tour.id) as c:
        _team(c, team_id, only)
        team_id, bid = int(team_id), _on_table(c, n)
        no = no_counter(c.w, team_id)
        if no:
            raise Refused(no)
        c.set(bid_json=json.dumps(dict(vars(bid), out=sorted({*getattr(bid, "out", ()), team_id}))))
        left = [c.w.clubs[i].team.name for i in waiting(c.w)]
        if not left:
            _award(c, datetime.utcnow())
        return left


def sell(tour, *, n=None):
    """An admin: nobody else wants him, so the highest offer gets him now. Returns ``(coach, club, price)``."""
    with _Change(tour.id) as c:
        bid = _on_table(c, n)
        sold = c.w.coaches[bid.c], c.w.clubs[bid.t].team.name, bid.p
        _award(c, datetime.utcnow())
        return sold


def _sign(c, team_id, coach, *, by=None, turn=None, price=None):
    no = _why_not(c.w, team_id, coach)
    if no:
        raise Refused(no)
    c.deal(team_id, "sign", coach_id=coach.id, price=price or coach.price, fee=coach.fee, turn=turn, done_by=by)


def _is_live(tour):
    """No bot shows a tournament that isn't activated, so nobody would hear of its draft."""
    if getattr(tour, "status", None) == "draft":
        raise Refused("Activate the tournament first. Until then the bots don't show it, and no owner would hear of the draft.")


def needs_team_management(tour):
    from services import tournament_dynamics
    from database import get_session
    session = get_session()
    try:
        ready = tournament_dynamics.is_enabled(session, tour.id)
    finally:
        session.close()
    if not ready:
        raise Refused("Turn on Team Management for this tournament first: coaches work through it.")


def set_order(c, rng=random):
    """The smallest purse picks first; equal ones are drawn by lot."""
    order = sorted(c.w.clubs, key=lambda i: (c.w.clubs[i].purse, rng.random()))
    if len(order) < 2:
        raise Refused("The draft needs at least two teams.")
    c.set(order_json=json.dumps(order), turn=0)


def start(tour, rng=random):
    _is_live(tour)
    needs_team_management(tour)
    with _Change(tour.id) as c:
        if c.w.draft.status != "setup":
            raise Refused("The draft has started already.")
        set_order(c, rng)
        _settle(c, datetime.utcnow())


def pick(tour, team_id, coach_id, *, price=None, by=None, only=None, turn=None):
    """The club whose turn it is picks a coach. After the draft: any club signs one that is free.
    ``price``: what the club offers when that is more than he costs, to keep others away.
    ``turn``: the pick they were looking at, so one tap never counts for the next one."""
    with _Change(tour.id) as c:
        _team(c, team_id, only)
        coach, status, team_id = _coach(c, coach_id), c.w.draft.status, int(team_id)
        if status == "done":
            _sign(c, team_id, coach, by=by)
            c.set()
            return coach
        if status != "live":
            raise Refused("The draft is paused." if status == "paused" else "The draft hasn't started yet.")
        _same(c, turn)
        if on_turn(c.w) is None:
            raise Refused("The next club is being called. Try again in a moment.")
        if on_turn(c.w) != team_id:
            raise Refused(f"It's {c.w.clubs[on_turn(c.w)].team.name}'s turn.")
        _nothing_on_table(c)
        if price is not None and price != coach.price:
            if not isinstance(price, int) or isinstance(price, bool) or price % LAKH:
                raise Refused("Give the price in crore, for example 5 or 5.25.")
            if price < coach.price:
                raise Refused(f"{coach.name} costs at least {money(coach.price)}.")
            if not contested(c.w, coach):
                raise Refused(f"Nobody can counter this pick, so {coach.name} costs you only {money(coach.price)}.")
            if price > c.w.clubs[team_id].purse:
                raise Refused(f"You have only {money(c.w.clubs[team_id].purse)}.")
        _offer(c, team_id, coach, price or coach.price, "sign", datetime.utcnow(), by)
        return coach


def _nothing_on_table(c):
    if c.w.bid is not None:
        raise Refused(f"{c.w.coaches[c.w.bid.c].name} is on the table. Wait until the time to counter is over.")


def _same(c, turn):
    if turn is not None and turn != c.w.draft.turn:
        raise Refused("That pick is over.")


def skip(tour, team_id, *, only=None, turn=None):
    """The club whose turn it is takes nobody this round."""
    with _Change(tour.id) as c:
        _team(c, team_id, only)
        if c.w.draft.status != "live" or on_turn(c.w) != int(team_id):
            raise Refused("It isn't your turn.")
        _same(c, turn)
        _nothing_on_table(c)
        _after(c, "pass", datetime.utcnow())


def tick(tour_id, now=None):
    """Time is up: the coach on the table is signed, or the club's own list picks, or it takes nobody.
    True when something happened."""
    now = now or datetime.utcnow()
    with _Change(tour_id) as c:
        d = c.w.draft
        if d.status == "live" and (on_turn(c.w) is None or d.bid_json and c.w.bid is None):         # that team was removed
            _settle(c, now)
            return True
        if d.status != "live" or d.ends_at is None or d.ends_at > now:
            return False
        full = d.counter_seconds or COUNTER if c.w.bid else d.seconds
        if now - d.ends_at > max(LATE, timedelta(seconds=full // 10)):
            c.set(ends_at=now + timedelta(seconds=full))
            return True
        if c.w.bid is not None:
            _award(c, now)
            return True
        team_id = on_turn(c.w)
        can = {coach.id: coach for coach in options(c.w, team_id)}
        wish = next((can[i] for i in wishes(c.w.clubs[team_id].team) if i in can), None)
        if wish is not None:
            _offer(c, team_id, wish, wish.price, "list", now)
        else:
            _after(c, "time", now)
        return True


def ticking(db, now=None):
    """Tournaments whose draft is on, with when the pick ends: ``[(id, ends_at)]``."""
    d = _tables().draft
    return [(r.tournament_id, r.ends_at) for r in db.execute(select(d.c.tournament_id, d.c.ends_at).where(d.c.status == "live"))]


def pause(tour, now=None):
    with _Change(tour.id) as c:
        if c.w.draft.status != "live":
            raise Refused("The draft isn't running.")
        c.set(status="paused", left=max(10, round((c.w.draft.ends_at - (now or datetime.utcnow())).total_seconds())), ends_at=None)


def resume(tour, now=None):
    with _Change(tour.id) as c:
        if c.w.draft.status != "paused":
            raise Refused("The draft isn't paused.")
        c.set(status="live", ends_at=(now or datetime.utcnow()) + timedelta(seconds=c.w.draft.left or c.w.draft.seconds), left=None)


def undo(tour):
    """Take the last pick back, and stop there. The clubs between that couldn't pick are asked again too.
    What the AI picked (``coach_ai``) is one pick, and goes back as a whole."""
    with _Change(tour.id) as c:
        w, log = c.w, c.w.log
        if w.bid is not None:
            return c.set(status="paused", left=w.draft.seconds, ends_at=None, bid_json=None)
        at = next((i for i in range(len(log) - 1, -1, -1) if log[i]["w"] != "skip"), None)
        if at is None or w.draft.status == "setup":
            raise Refused("There is no pick to take back.")
        last, deal = log[at], _tables().deal
        since = max((d.id for d in w.deals if d.turn in last.get("ds", ())), default=0)        # the AI also picks after the draft
        if w.draft.status == "done" and any(d.id > since and d.turn is None and d.what not in ("ticket", "sponsor", "seats", "pitch") for d in w.deals):
            raise Refused("Clubs have signed, paid or let go of coaches since the draft, so its picks can't be taken back.")
        c.db.execute(deal.delete().where(deal.c.tournament_id == c.tour_id, deal.c.turn.in_(last.get("ds") or [last.get("d", last["n"])])))
        c.set(status="done" if _place(w, last["n"]) is None else "paused", turn=last["n"], log_json=json.dumps(log[:at]), left=w.draft.seconds, ends_at=None, bid_json=None)
        c.moods()


def finish(tour):
    """End it early. Who is left can be signed by anyone. A coach on the table goes to the highest price."""
    with _Change(tour.id) as c:
        if c.w.draft.status not in ("live", "paused"):
            raise Refused("The draft isn't running.")
        if c.w.bid is not None:
            _award(c, datetime.utcnow())
        c.set(status="done", ends_at=None, left=None, bid_json=None)


# ── What an owner does ───────────────────────────────────────────────

def wishes(team):
    try:
        return [int(i) for i in json.loads(team.coach_wishes_json or "[]")]
    except (TypeError, ValueError):
        return []


def wish(tour, team_id, ids, *, only=None):
    """Save the list the draft picks from when the owner is away, best first."""
    if not isinstance(ids, (list, tuple)) or not all(isinstance(i, int) and not isinstance(i, bool) for i in ids):
        raise Refused("That list could not be read. Open the page again.")
    ids = list(dict.fromkeys(ids))
    if len(ids) > WISHES:
        raise Refused(f"A list holds up to {WISHES} coaches.")
    with _Change(tour.id) as c:
        _team(c, team_id, only)
        if any(i not in c.w.coaches for i in ids):
            raise Refused("One of those coaches isn't in this tournament any more. Open the page again.")
        t = _tables().team
        c.db.execute(t.update().where(t.c.id == int(team_id)).values(coach_wishes_json=json.dumps(ids)))


def _mine(c, team_id, coach_id, only):
    club = _team(c, team_id, only)
    held = next((s for s in club.staff if str(s.id) == str(coach_id)), None)
    if held is None:
        raise Refused("That coach isn't with your club.")
    _not_now(c)
    return club, held


def _not_now(c):
    if c.w.draft.status not in ("setup", "done"):
        raise Refused("Wait until the draft is over.")


def add_seats(tour, team_id, *, by=None, only=None, seats=None):
    """Build a stand. ``seats``: how many the owner saw, so two taps don't build two."""
    with _Change(tour.id) as c:
        club = _team(c, team_id, only)
        _not_now(c)
        if seats is not None and seats != club.seats:
            raise Refused(f"Your ground has {club.seats:,} seats by now. Look again.")
        if club.seats + Biz.MORE_SEATS > Biz.MOST_SEATS:
            raise Refused(f"Your ground is as big as it can be: {club.seats:,} seats.")
        if club.purse < Biz.STAND:
            raise Refused(f"{Biz.MORE_SEATS:,} more seats cost {money(Biz.STAND)} and you have {money(club.purse)}.")
        c.deal(int(team_id), "seats", price=Biz.STAND, fee=Biz.MORE_SEATS, done_by=by)
        c.set()
        return c.w.clubs[int(team_id)].seats


def _season(c):
    """What is bought before the season's purse is there would be for nothing."""
    if c.w.draft.status != "done":
        raise Refused("This opens when the coach draft is over.")


def buy(tour, team_id, key, *, by=None, only=None):
    """Something new for the club shop or the ground. Returns its name."""
    with _Change(tour.id) as c:
        club, item = _team(c, team_id, only), Biz.ITEM.get(key) if isinstance(key, str) else None
        _season(c)
        if item is None:
            raise Refused("Choose something from the list.")
        if key in club.shop:
            raise Refused(f"You have it already: {item.title}.")
        if club.fans < item.need:
            raise Refused(f"{item.title}: you need {item.need:,} fans and have {club.fans:,}.")
        if club.purse < item.price:
            raise Refused(f"{item.title}: {money(item.price)}, and you have {money(club.purse)}.")
        c.deal(int(team_id), "shop", price=item.price, note=key, done_by=by)
        c.set()
        return item.title


def hire_physio(tour, team_id, name, *, by=None, only=None):
    """First come, first served. A physio the club has now makes room."""
    from models import Tournament
    from services import injury_service
    with _Change(tour.id) as c:
        club, n = _team(c, team_id, only), Biz.PHYSIOS.get(name) if isinstance(name, str) else None
        _season(c)
        T = Tournament.__table__
        if not c.db.execute(select(T.c.injuries_enabled).where(T.c.id == c.tour_id)).scalar():
            raise Refused("Injuries are off in this tournament, so a physio has nothing to do.")
        if n is None:
            raise Refused("Choose a physio from the list.")
        there = physios(c.w).get(name)
        if there is not None:
            raise Refused(f"{name} works for {'you already' if there == int(team_id) else c.w.clubs[there].team.name}.")
        price, fee = Biz.CARE[n]
        if club.purse < price:
            raise Refused(f"{name} costs {money(price)} and you have {money(club.purse)}.")
        c.deal(int(team_id), "physio", price=price, fee=fee, note=name, done_by=by)
        c.set()


def drop_physio(tour, team_id, *, by=None, only=None):
    with _Change(tour.id) as c:
        club = _team(c, team_id, only)
        _season(c)
        if not club.physio:
            raise Refused("You have no physio.")
        c.deal(int(team_id), "physio", price=0, fee=0, note="", done_by=by)
        c.set()


def pay(tour, team_id, coach_id, *, by=None, only=None):
    """Pay an angry coach what he is owed."""
    with _Change(tour.id) as c:
        club, held = _mine(c, team_id, coach_id, only)
        if not held.owed:
            raise Refused(f"{held.name} has been paid.")
        if held.owed > club.purse:
            raise Refused(f"You owe {held.name} {money(held.owed)} and have {money(club.purse)}.")
        c.deal(int(team_id), "pay", coach_id=held.id, done_by=by)
        c.set()


def let_go(tour, team_id, coach_id, *, by=None, only=None):
    """End a contract. It costs one more match fee, or what he is still owed."""
    with _Change(tour.id) as c:
        club, held = _mine(c, team_id, coach_id, only)
        cost = held.owed or held.fee
        if cost > club.purse:
            raise Refused(f"Letting {held.name} go costs {money(cost)} and you have {money(club.purse)}.")
        c.deal(int(team_id), "go", coach_id=held.id, done_by=by)
        c.set()
        return held.name


def let_gone(w):
    """The coaches clubs let go of since the draft, newest first, each club and coach once: what ``give_back`` can undo."""
    first = {}
    for d in w.deals:
        if d.what == "go" and d.turn is None and d.tournament_team_id in w.clubs and d.coach_id in w.coaches:
            first.setdefault((d.tournament_team_id, d.coach_id), d)
    return sorted(first.values(), key=lambda d: -d.id)


def _follows(w, d):
    """What happened because of this goodbye: everything later about the coach, and who the club signed in that place."""
    kind = w.coaches[d.coach_id].kind
    return [o for o in w.deals if o.id > d.id and o.what in ("sign", "go", "pay") and (
        o.coach_id == d.coach_id or o.tournament_team_id == d.tournament_team_id and o.coach_id in w.coaches and w.coaches[o.coach_id].kind == kind)]


def give_back(tour, team_id, coach_id=None):
    """An admin undoes a goodbye that was a mistake (no ``coach_id``: every one of this club). The coach is back with the same
    contract and the club has its money again. A club that signed the coach since gets its price back.
    Only while none of these clubs has played since. Returns the coaches' names and the clubs that lost one."""
    with _Change(tour.id) as c:
        _not_now(c)
        chosen = [d for d in let_gone(c.w) if str(d.tournament_team_id) == str(team_id) and coach_id in (None, str(d.coach_id), d.coach_id)]
        if not chosen:
            raise Refused("There is nothing to give back. Open the page again.")
        t, names, lost = _tables(), [], {}
        for d in sorted(chosen, key=lambda d: d.id):
            coach, rows = c.w.coaches[d.coach_id], [d, *_follows(c.w, d)]
            for i in {o.tournament_team_id for o in rows}:
                club = c.w.clubs.get(i)
                if club and (club.on_now or any(game.at >= d.at for game in club.played)):
                    raise Refused(f"{club.team.name} have played since {coach.name} was let go, so that can't be undone any more.")
            for o in rows[1:]:
                if o.what == "sign" and o.tournament_team_id != d.tournament_team_id and o.tournament_team_id in c.w.clubs:
                    lost.setdefault(c.w.clubs[o.tournament_team_id].team.name, []).append(f"{coach.name} ({money(o.price)} back)")
            c.db.execute(t.deal.delete().where(t.deal.c.id.in_([o.id for o in rows])))
            c.look()
            names.append(coach.name)
        c.set()
        c.moods()
        return names, lost


def sign_sponsor(tour, team_id, key, *, by=None, only=None):
    """One of the club's three offers, for the whole season. One that stayed can be changed until the first match."""
    with _Change(tour.id) as c:
        club = _team(c, team_id, only)
        number = next((n for n, offer in enumerate(Biz.OFFERS) if offer.key == key), None)
        if number is None:
            raise Refused("Choose one of the three offers.")
        if not Biz.may_sign(club):
            raise Refused(f"{club.sponsor['name']} is on your shirt for this season.")
        c.deal(int(team_id), "sponsor", price=number, done_by=by)
        c.look()
        return c.w.clubs[int(team_id)].sponsor["name"]


def set_ticket(tour, team_id, price, *, by=None, only=None):
    with _Change(tour.id) as c:
        club = _team(c, team_id, only)
        if price not in TICKETS or isinstance(price, bool):
            raise Refused("Choose one of the ticket prices.")
        if price != club.ticket:
            c.deal(int(team_id), "ticket", price=price, done_by=by)


# ── What an admin does ───────────────────────────────────────────────

def _add_extra_coaches(db, tour_id):
    """Append missing additions, keeping existing names, ids and terms. Caller locks and commits."""
    t = _tables().coach
    key = lambda name: " ".join(name.casefold().split())
    have = {key(name) for name in db.execute(select(t.c.name).where(t.c.tournament_id == tour_id)).scalars()}
    rows = []
    for kind, by_stars in EXTRA_NAMES.items():
        for stars, names in enumerate(by_stars, 1):
            price, fee = cost(kind, stars)
            for name in filter(None, names.split(", ")):
                if key(name) not in have:
                    rows.append(dict(tournament_id=tour_id, name=name, kind=kind, stars=stars, price=price, fee=fee))
                    have.add(key(name))
    if rows:
        db.execute(t.insert(), rows)
    return len(rows)


def add_extra_coaches(tour):
    """An admin adds the new catalogue entries to this tournament, once per name."""
    with _Change(tour.id) as c:
        added = _add_extra_coaches(c.db, tour.id)
        if added:
            c.set()
        return added


def close(session, tour):
    """Switch it off. Everything the clubs did with it goes too. ``session``: or a connection."""
    t = _tables()
    for table in (t.deal, t.coach, t.draft):
        session.execute(table.delete().where(table.c.tournament_id == tour.id))
    session.execute(t.team.update().where(t.team.c.tournament_id == tour.id).values(club_purse=None, coach_wishes_json=None))


def _timing(seconds, counter):
    if seconds is not None and not 20 <= seconds <= DAY:
        raise Refused("A pick takes between 20 seconds and 24 hours.")
    if counter is not None and counter != 0 and not 10 <= counter <= DAY:
        raise Refused("The time to counter is between 10 seconds and 24 hours, or 0 for no counters.")


def times(tour, *, seconds=None, counter=None):
    """The time for a pick, or to counter one, in seconds. It counts from the next pick or offer on."""
    _timing(seconds, counter)
    with _Change(tour.id) as c:
        if c.w.draft.status == "done":
            raise Refused("The draft is over.")
        c.set(**{k: v for k, v in dict(seconds=seconds, counter_seconds=counter).items() if v is not None})


def longest(w):
    """How many seconds the draft takes when every pick and one offer for each coach run to the last second. More offers take longer."""
    picks = max(0, len(w.clubs) * ROUNDS - sum(len(c.staff) for c in w.clubs.values() if w.draft.status == "setup"))
    return picks * w.draft.seconds + min(picks, sum(contested(w, c) for c in free(w))) * w.draft.counter_seconds


def settings(tour, *, grant, seconds, purses, start=None, counter=None):
    """The grant, what every club starts the season with (0: what the draft left it), the seconds for a pick and to counter one, and what each club had left, in rupees."""
    if not 0 <= grant <= 1000 * CRORE or not 0 <= (start or 0) <= 1000 * CRORE or any(not 0 <= v <= 1000 * CRORE for v in purses.values()):
        raise Refused("A purse is between 0 and 1,000 crore.")
    _timing(seconds, counter)
    with _Change(tour.id) as c:
        t = _tables().team
        for team_id, value in purses.items():
            if team_id in c.w.clubs:
                c.db.execute(t.update().where(t.c.id == team_id).values(club_purse=value))
        if start is not None:
            c.set(season_purse=start, **(dict(season_at=datetime.utcnow()) if start and c.w.draft.status == "done" and not c.w.draft.season_at else {}))
        c.set(grant=grant, seconds=seconds, **({} if counter is None else dict(counter_seconds=counter)))
        poor = next((club.team.name for club in c.w.clubs.values() if club.purse < 0), None)
        if poor and c.w.draft.status != "setup":
            raise Refused(f"{poor} has already spent more than that.")
        c.moods()


def _checked(name, kind, stars, price, fee):
    name = " ".join(str(name or "").split())
    if not 2 <= len(name) <= 80:
        raise Refused("Give the coach a name.")
    if kind not in KINDS or stars not in (1, 2, 3):
        raise Refused("Choose what the coach does and one to three stars.")
    if not 0 <= price <= 100 * CRORE or not 0 <= fee <= 10 * CRORE:
        raise Refused("Give a price up to 100 crore and a fee up to 10 crore.")
    return dict(name=name, kind=kind, stars=stars, price=price, fee=fee)


def save_coach(tour, coach_id, *, name, kind, stars, price, fee):
    """Add a coach (``coach_id`` None) or change one nobody has signed."""
    from sqlalchemy.exc import IntegrityError
    values, t = _checked(name, kind, stars, price, fee), _tables().coach
    try:
        with _Change(tour.id) as c:
            if coach_id is None:
                c.db.execute(t.insert().values(tournament_id=tour.id, **values))
            else:
                c.db.execute(t.update().where(t.c.id == _unsigned(c, coach_id).id).values(**values))
            c.set()
    except IntegrityError:
        raise Refused(f"{values['name']} is in the list already.") from None


def remove_coach(tour, coach_id):
    with _Change(tour.id) as c:
        t, teams, gone = _tables().coach, _tables().team, _unsigned(c, coach_id).id
        for team_id, club in c.w.clubs.items():
            if gone in (held := wishes(club.team)):
                c.db.execute(teams.update().where(teams.c.id == team_id).values(coach_wishes_json=json.dumps([i for i in held if i != gone])))
        c.db.execute(t.delete().where(t.c.id == gone))
        c.set()


def _unsigned(c, coach_id):
    coach = _coach(c, coach_id)
    if any(d.what in ("sign", "keep") and d.coach_id == coach.id for d in c.w.deals):
        raise Refused(f"{coach.name} has been signed, so he can't be changed.")
    if c.w.bid is not None and c.w.bid.c == coach.id:
        raise Refused(f"A club wants {coach.name} at this moment, so he can't be changed.")
    return coach


# ── For the screens ──────────────────────────────────────────────────

def stars(n):
    return "⭐" * n


def _entry(w, e):
    coach = w.coaches.get(e.get("c"))
    return dict(n=e["n"], team=e["t"], what=e["w"], rev=e["r"], coach=coach.id if coach else None, price=e.get("p") or (coach.price if coach else None), lost=e.get("o"), count=len(e.get("k", ())))


def board(session, tour, now=None):
    """The draft and every club's staff as anyone may see them, or None."""
    w = world(session, tour.id) if tour is not None else None
    if w is None:
        return None
    d, up = w.draft, on_turn(w) if w.draft.status in ("live", "paused") else None
    n, bid = len(w.order) or len(w.clubs), w.bid
    return dict(
        status=d.status, grant=d.grant, start=d.season_purse or 0, seconds=d.seconds, rounds=ROUNDS, rev=d.rev, seats=SEATS, tv=TV,
        left=max(0, round((d.ends_at - (now or datetime.utcnow())).total_seconds())) if d.ends_at else d.left,
        counter=d.counter_seconds, bid=bid and dict(n=bid.n, coach=bid.c, price=bid.p, team=bid.t, by=bid.o, least=least(bid), waiting=len(waiting(w))),
        turn=dict(n=d.turn, team=up, round=d.turn // n + 1, pick=d.turn % n + 1) if up else None,
        order=w.order or sorted(w.clubs, key=lambda i: w.clubs[i].purse),
        next=[i for i in (on_turn(w, d.turn + k) for k in range(1, 6)) if i] if up else [],
        log=[_entry(w, e) for e in w.log],
        kinds=[dict(key=k, name=v[0], about=v[1]) for k, v in KINDS.items()],
        coaches=[dict(id=c.id, name=c.name, kind=c.kind, stars=c.stars, price=c.price, fee=c.fee, team=w.hired.get(c.id)) for c in w.coaches.values()],
        played=any(club.form for club in w.clubs.values()),
        clubs=[dict(team=i, purse=club.purse, value=Biz.value(club), sponsor=club.sponsor and club.sponsor["name"], staff=[dict(id=s.id, name=s.name, kind=s.kind, stars=s.stars, unhappy=bool(s.owed)) for s in _sorted(club.staff)]) for i, club in w.clubs.items()])


def _sorted(staff):
    return sorted(staff, key=lambda s: list(KINDS).index(s.kind))


def staff(session, tour, team):
    """A club's coaches for its page, or None."""
    w = world(session, tour.id)
    return [dict(id=s.id, name=s.name, kind=s.kind, about=KINDS[s.kind][0], stars=s.stars, unhappy=bool(s.owed),
                 won=sum(g.res > 0 for g in w.clubs[team.id].work[s.id].games), lost=sum(g.res < 0 for g in w.clubs[team.id].work[s.id].games)) for s in _sorted(w.clubs[team.id].staff)] if w and team.id in w.clubs else None


def desk(session, tour, team):
    """The board, with what only the club's owner sees and does."""
    out = board(session, tour)
    if out is None:
        return None
    w, over = world(session, tour.id), tour.status == "completed"
    club = w.clubs[team.id]
    return dict(out, mine=dict(over=over,
        team=team.id, purse=club.purse, opening=club.opening, had=club.team.club_purse, ticket=club.ticket, tickets=list(TICKETS), gate=club.gate,
        sponsor=club.sponsor, offers=[] if over or not Biz.may_sign(club) else Biz.offers(team.id), played=len(club.form),
        targets=[dict(key=t.key, title=t.title, need=t.need, bonus=t.bonus, now=min(t.need, club.marks.get(t.key, 0)), done=t.key in club.done) for t in Biz.TARGETS],
        fees=sum(s.fee for s in club.staff), wishes=wishes(club.team), can=[c.id for c in options(w, team.id)] if out["status"] != "setup" and not over else [],
        seats=dict(now=club.seats, more=Biz.MORE_SEATS, price=Biz.STAND, most=Biz.MOST_SEATS,
                   brings=(crowd(0, club.ticket, seats=club.seats + Biz.MORE_SEATS) - crowd(0, club.ticket, seats=club.seats)) * club.ticket),
        fans=dict(now=club.fans, steps=[dict(need=need, bonus=bonus, done=need in club.crowds_won) for need, bonus in Biz.CROWDS]),
        shop=_shop(club) if out["status"] == "done" else None, physio=_physio(tour, w, club) if out["status"] == "done" else None,
        counter=dict(no=no_counter(w, team.id), left=COUNTERS - counters(w, team.id), out=team.id in getattr(w.bid, "out", ())) if w.bid and w.draft.status == "live" else None,
        staff=[dict(id=s.id, name=s.name, kind=s.kind, stars=s.stars, price=s.price, fee=s.fee, owed=s.owed, kept=s.kept) for s in _sorted(club.staff)],
        book=_book(club)))


def _shop(club):
    """Everything an owner can add, with what it would bring now: a lost and a won match, at home where that matters."""
    came = crowd(sum(club.form[-5:]), club.ticket, seats=club.seats, fans=club.fans)
    return [dict(key=i.key, kind=i.kind, title=i.title, about=i.about, price=i.price, need=i.need, home=bool(i.visitor or i.home), only_win=bool(i.win), by_fans=bool(i.fan or i.win),
                 low=Biz.earns(i, club.fans, -1, came), high=Biz.earns(i, club.fans, 1, came), have=i.key in club.shop, earned=club.shop[i.key].earned if i.key in club.shop else 0) for i in Biz.ITEMS]


def _physio(tour, w, club):
    """The club's physio and all the others, or None where nobody gets injured."""
    if not getattr(tour, "injuries_enabled", False):
        return None
    have = physios(w)
    row = lambda name, n: dict(name=name, stars=n, price=Biz.CARE[n][0], fee=Biz.CARE[n][1], fewer=round(Biz.FEWER * n * 100), shorter=n >= Biz.SHORTER, team=have.get(name))
    return dict(mine=club.physio and row(club.physio.name, club.physio.stars), walked=club.walked, all=[row(name, n) for name, n in Biz.PHYSIOS.items()])


def _book(club, most=60):
    """The last of the money, newest first, with the fees of one match in one line."""
    out = []
    for b in club.book:
        if out and b["what"] == "fee" == out[-1]["what"] and b["match"] == out[-1]["match"]:
            out[-1].update(amount=out[-1]["amount"] + b["amount"], purse=b["purse"], coaches=out[-1]["coaches"] + 1)
        else:
            out.append(dict(b, at=b["at"].isoformat() + "Z", coaches=1))
    return out[:-most - 1:-1]


def standing(session, tour, team):
    """``(state, words)`` for reminders: setup | pick | unpaid | hire | sponsor | ok | over. None where it isn't used."""
    w = world(session, tour.id) if tour is not None else None
    if w is None or team.id not in w.clubs:
        return None
    club, status = w.clubs[team.id], w.draft.status
    have = f"Your purse: {money(club.purse)}."
    if tour.status == "completed":
        return "over", f"The season is over. Your purse at the end: {money(club.purse)}."
    angry = [s for s in club.staff if s.owed]
    if status == "setup" and not angry and len(club.staff) < ROUNDS:
        kept = f"{len(club.staff)} of your coaches stayed from last season. Make a list for the free places." if club.staff else "Make a list of the coaches you want."
        return "setup", f"The coach draft is coming. {have} {kept}"
    if status in ("live", "paused"):
        if on_turn(w) == team.id and status == "live":
            if w.bid is None:
                return "pick", "It's your turn in the coach draft."
        return "draft", f"The coach draft is {'on' if status == 'live' else 'paused'}. {have}"
    if angry:
        return "unpaid", " ".join(f"{s.name} is angry: you owe {money(s.owed)}." for s in angry) + " If the next fee can't be paid either, the coach leaves."
    if not any(s.kind == "head" for s in club.staff):
        return "hire", f"You have no Head Coach. {have}"
    if club.sponsor is None:
        return "sponsor", f"Three shirt sponsors want your club. Choose one: until then none of them pays. {have}"
    return "ok", f"{len(club.staff)} {'coach' if len(club.staff) == 1 else 'coaches'}. {have}"


def after_match(session, tour, team, fixtures):
    """What these matches did to the club's money, line by line, for the owner's message."""
    w = world(session, tour.id)
    if w is None or team.id not in w.clubs:
        return []
    club, these, said = w.clubs[team.id], {f.id for f in fixtures}, []
    rows = [b for b in club.book if b.get("match") in these]
    for b in rows:
        if b["what"] == "tickets":
            said.append(f"🎟 {b['crowd']:,} fans at {b['ticket']} a ticket: +{money(b['amount'])}")
    tv, shirt, fees, shop, ground, physio = (sum(b["amount"] for b in rows if b["what"] == what) for what in ("tv", "sponsor", "fee", "shop", "ground", "care"))
    moves = [f"TV money +{money(tv)}" if tv else "", f"{club.sponsor['name']} +{money(shirt)}" if shirt else "", f"club shop +{money(shop)}" if shop else "", f"stadium +{money(ground)}" if ground else "",
             f"coaches {money(fees)}" if fees else "", f"physio {money(physio)}" if physio else ""]
    if any(moves):
        said.append("💰 " + " · ".join(filter(None, moves)) + f" · purse {money(club.purse)}")
    said += [f"🎯 Target reached: {b['name'].lower()}. +{money(b['amount'])}" for b in rows if b["what"] == "target"]
    said += [f"📣 {b['name']}! +{money(b['amount'])}" for b in rows if b["what"] == "fans"]
    for f in fixtures:
        game = club.games.get(f.id) or {}
        if game.get("walked"):
            said.append(f"🚪 {game['walked']}, your physio, couldn't be paid and has left.")
        said += [f"😡 {name} wasn't paid and is angry. Pay before your next home match, or the coach may leave." for name in game.get("unpaid", ())]
        said += [f"🚪 {name} wasn't paid again and has left. Your next match will be harder." for name in game.get("left", ())]
    return said


# ── For the matches ──────────────────────────────────────────────────

def for_match(session, tour_id, team_id):
    """What a club's coaches do in the match that starts now."""
    w = world(session, tour_id)
    club = w.clubs.get(team_id) if w is not None else None
    return power(club) if club is not None else None


def moods(session, tour_id, team_id):
    """``{TournamentMatch id: {mood, calm}}``: what unpaid and Mental coaches did to morale."""
    w = world(session, tour_id)
    club = w.clubs.get(team_id) if w is not None else None
    return club.games if club is not None else {}


def _amount(form, name, unit):
    """A number typed in crore or lakh, as rupees."""
    try:
        value = float(form.get(name) or 0)
        if not 0 <= value <= 100_000:
            raise ValueError
        return round(value * unit)
    except (TypeError, ValueError):
        raise Refused("Type amounts as numbers, such as 2.5.") from None


def from_website(session, tour, form):
    """One of the buttons of the section. Returns what to say."""
    what = form.get("do")
    if what == "on":
        stayed = open_for(session, tour, fresh=bool(form.get("fresh")))
        return " ".join(filter(None, ["Clubs have a purse now.", stayed_words(stayed), "Check what each had left, then start the draft."]))
    session.commit()        # what follows has its own transaction
    if what == "extra_coaches":
        added = add_extra_coaches(tour)
        return f"Added {added} extra {'coach' if added == 1 else 'coaches'}." if added else "The extra coaches are in the list already."
    if what == "off":
        with _Change(tour.id) as c:
            close(c.db, tour)
            c.moods(off=True)
        return "Clubs and coaches are off."
    if what in ("start", "pause", "resume", "undo", "finish"):
        dict(start=start, pause=pause, resume=resume, undo=undo, finish=finish)[what](tour)
        return dict(start="The draft has started.", pause="The draft is paused.", resume="The draft goes on.", undo="Taken back. Press Go on when you are ready." if draft_of(session, tour.id).status == "paused" else "What the AI picked was taken back.", finish="The draft is over.")[what]
    if what == "ai":
        from services import coach_ai
        return coach_ai.said(coach_ai.run(tour))
    if what == "give_back":
        names, lost = give_back(tour, form.get("team"), form.get("coach") or None)
        return " ".join([f"{', '.join(names)}: back with the same contract.", *(f"{club} no longer have {', '.join(gone)}. Tell their owner." for club, gone in lost.items())])
    if what == "sell":
        coach, club, price = sell(tour, n=form.get("n"))
        return f"{coach.name} is sold to {club} for {money(price)}."
    if what == "settings":
        settings(tour, grant=_amount(form, "grant", CRORE), start=_amount(form, "start", CRORE) if "start" in form else None, seconds=read_time(form, "seconds") or 0, counter=read_time(form, "counter"),
                 purses={int(key[6:]): _amount(form, key, CRORE) for key in form if key.startswith("purse_") and key[6:].isdigit()})
        return "Purses saved."
    if what == "coach":
        if form.get("remove"):
            remove_coach(tour, form.get("coach"))
            return "The coach was removed."
        save_coach(tour, form.get("coach") or None, name=form.get("name"), kind=form.get("kind"), stars=_number(form.get("stars")), price=_amount(form, "price", LAKH), fee=_amount(form, "fee", LAKH))
        return "The coach was saved."
    raise Refused("That could not be read.")


def _number(value):
    return int(value) if str(value or "").isdigit() and len(str(value)) < 7 else 0


def website(session, tour):
    """The tournament page's section. ``on`` False: only the switch."""
    from services import tournament_dynamics
    w = world(session, tour.id)
    if w is None:
        return dict(on=False, before=getattr(last_season(session, tour), "name", None), found=len(remaining(session, tour)), spirit=tournament_dynamics.is_enabled(session, tour.id))
    signed = {d.coach_id for d in w.deals if d.what in ("sign", "keep")}
    up = on_turn(w) if w.draft.status in ("live", "paused") else None
    gone = {}
    for d in let_gone(w) if w.draft.status == "done" else ():
        now = w.hired.get(d.coach_id)
        gone.setdefault(d.tournament_team_id, []).append(dict(id=d.coach_id, name=f"{w.coaches[d.coach_id].name} {stars(w.coaches[d.coach_id].stars)}", kind=KINDS[w.coaches[d.coach_id].kind][0], at=d.at + IST,
                                                            now="free" if now is None else "signed again, and paid for again" if now == d.tournament_team_id else f"now with {w.clubs[now].team.name}", other=now not in (None, d.tournament_team_id)))
    return dict(on=True, gone=[(w.clubs[i].team, rows) for i, rows in gone.items()], table=w.bid and dict(n=w.bid.n, coach=w.coaches[w.bid.c].name, club=w.clubs[w.bid.t].team.name, price=money(w.bid.p), waiting=[w.clubs[i].team.name for i in waiting(w)]), spirit=tournament_dynamics.is_enabled(session, tour.id), draft=w.draft, pick_time=in_units(w.draft.seconds), counter_time=in_units(w.draft.counter_seconds), longest=span(longest(w)), crore=CRORE, lakh=LAKH, start=money(w.draft.season_purse or 0), up=w.clubs[up].team.name if up in w.clubs else None,
                clubs=[dict(team=c.team, purse=money(c.purse), had=c.team.club_purse, owner=bool(_run_by(c.team)), staff=[f"{s.name} {stars(s.stars)}" + (" 😡" if s.owed else "") for s in _sorted(c.staff)] + ([f"{c.physio.name} (physio)"] if c.physio else [])) for c in w.clubs.values()],
                kinds=KINDS, coaches=[dict(c=c, by=w.clubs[w.hired[c.id]].team.name if c.id in w.hired else None, fixed=c.id in signed) for c in sorted(w.coaches.values(), key=lambda c: (list(KINDS).index(c.kind), -c.stars, c.name))],
                kept=sum(s.kept for c in w.clubs.values() for s in c.staff), missing=sum(len(KINDS) - len({s.kind for s in c.staff}) for c in w.clubs.values()), ai=bool(w.log and w.log[-1]["w"] == "ai"), picks=sum(len(e.get("k", (0,))) for e in w.log if e["w"] in ("sign", "list", "counter", "ai")))
