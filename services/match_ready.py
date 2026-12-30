"""Match Ready: is a team ready for the matches it plays next, and what is missing.

Nobody ticks anything. Each line is read from what is saved: the Playing XI,
the captain, the injured players, the home pitch and the coaches. So a tick is
always true, and it goes away by itself when a player gets injured.

``board`` is the one answer. Stats HQ's club page, ``/ready``, its private
messages (``stats_hub.ready_news``) and the website's Match days page show it.
It is for the people who run the team and for the admins: what a team has not
done yet is an advantage for the opponent.
"""
from datetime import datetime, timedelta

import logging

from utils.tournament_time import IST_OFFSET

logger = logging.getLogger(__name__)

QUIET_UNTIL, QUIET_FROM = 8, 23     # hours in India: no message before, or from then on
LAST_CALL = timedelta(hours=6)      # before the day closes
TOO_LATE = timedelta(minutes=30)
APART = timedelta(hours=3)          # a second message sooner than this is only noise


# ── Which matches ────────────────────────────────────────────────────

def matches(session, tour, team, now=None):
    """``(day, [fixture])`` to be ready for: what the open day still holds for
    this team, else its next day. Without match days it is the next match and no day."""
    from services import league_schedule_service as lss, match_days
    now = now or datetime.utcnow()
    ours = lambda f: f.status == "scheduled" and f.team1_id and f.team2_id and team.id in (f.team1_id, f.team2_id)
    left = [f for f in match_days.fixtures(session, tour) if ours(f)]
    if not left:
        return None, []
    if match_days.enabled(tour):
        rows = {d.day_no: d for d in match_days.days(session, tour)}
        open_day = match_days.current(list(rows.values()), now)
        if open_day is not None:
            due = [f for f in left if f.match_day is not None and f.match_day <= open_day.day_no]
            if due:
                return open_day, due
        dated = [f for f in left if f.match_day in rows]
        if dated:
            first = min(f.match_day for f in dated)
            return rows[first], [f for f in dated if f.match_day == first]
    opened = lss.open_round(session, tour.id)
    return None, [next((f for f in left if not lss.is_round_locked(f, opened)), left[0])]


# ── What is asked of a team ──────────────────────────────────────────

def _item(key, ok, name, words=None, go=None):
    """``ok`` None: nothing is missing, but there is a choice worth knowing."""
    return dict(key=key, ok=ok, name=name, words=words, go=go or key)


def _team(session, tour, team):
    """The Playing XI: both elevens, and nobody injured in them."""
    from services import team_sheet as T
    side = T.club(session, tour, team)
    if side is None:
        return [], {}
    sheets, out, who = T.saved(session, team.id), [], {p.id: p.name for p in side.squad}
    if sheets:
        hurt = {who[i] for s in sheets.values() for i in (*s["xi"], *s["impact"]) if i in side.hurt and i in who}
        out.append(_item("fit", not hurt, "Injured, but still picked" if hurt else "No injured player in your team", ", ".join(sorted(hurt)) or None, "xi"))

    def wrong(sheet):
        said = T.problem(side, sheet["xi"], sheet["impact"])
        return None if said and said.startswith("Injured:") else said        # that is the line above
    main, bowl = sheets.get(T.MAIN), sheets.get(T.BOWL)
    trouble = wrong(main) if main else "Not saved. Without it the bot picks your team"
    out.append(_item("xi", not trouble, "Bat First XI" if trouble else "Bat First XI saved", trouble))
    if bowl:
        trouble = wrong(bowl)
        out.append(_item("bowl", not trouble, "Bowl First XI" if trouble else "Bowl First XI saved", trouble, "xi"))
    elif main:
        out.append(_item("bowl", None, "Bowl First XI: same as Bat First XI", None, "xi"))
    return out, sheets


def _captain(session, tour, team, sheets):
    from services import team_captain, team_sheet
    now = team_captain.board(session, tour, team)
    if now is None:
        return []
    trouble, bowl = team_captain.words(now), sheets.get(team_sheet.BOWL)
    if not trouble and bowl and now["captain"] not in bowl["xi"]:
        trouble = f"{now['name']} is not in your Bowl First XI"
    if now["captain"] is None:
        trouble = "Not named. Without one your players get no captain bonus"
    return [_item("captain", not trouble, "Captain" if trouble else f"Captain: {now['name']}", trouble)]


def _pitches(session, tour, team, games):
    from services import home_ground as G
    home = [f for f in games if f.home_team_id == team.id and G.hosted(tour, f)]
    stands = G.standing(session, tour, team) if home else None
    if stands is None or stands[0] == "draft":         # the pitch draft says so itself
        return []
    if stands[0] == "types":
        return [_item("pitch", False, "Home pitches", "Choose the types of your three pitches", "ground")]
    state, out = G.pitches(session, tour, team), []
    for f in home:
        name = "Home pitch" + (f" for Match {f.match_no}" if len(home) > 1 and f.match_no else "")
        if f.ground_slot is not None:
            out.append(_item("pitch", True, f"{name}: {f.ground_slot + 1}, {f.pitch_type or state[f.ground_slot].type}", None, "ground"))
        elif G.told(f):
            continue
        else:
            auto = G.freshest(state)
            out.append(_item("pitch", False, name, f"Not chosen. Without a choice it is pitch {auto.slot + 1}, {auto.type}", "ground"))
    return out


def _coaches(session, tour, team):
    from services import club_coaches
    now = club_coaches.standing(session, tour, team)
    said = {"ok": (True, "Coaches paid", None), "unpaid": (False, "Coaches", now and now[1]),
            "hire": (False, "Head Coach", "You have none"),
            "sponsor": (False, "Shirt sponsor", "Not chosen. Until you choose one, none of them pays")}
    return [_item("coaches", *said[now[0]])] if now and now[0] in said else []


def _game(session, tour, team, fixture):
    from services.stats_hub.club import opponent
    return dict(id=fixture.id, no=fixture.match_no if (fixture.stage or "league") in ("league", "group") else None, stage=fixture.stage or "league",
                vs=opponent(session, fixture, team.id), vs_id=fixture.team2_id if fixture.team1_id == team.id else fixture.team1_id,
                at=None if not fixture.home_team_id else "home" if fixture.home_team_id == team.id else "away",
                venue=fixture.venue, pitch=fixture.pitch_type)


def board(session, tour, team, now=None, *, scout=False):
    """``{day, opens, open, games, items, done, of, ready}``, or None when this team
    has no match left or this tournament asks nothing of a team.

    ``scout``: also a few words on each opponent (``scouting``)."""
    if tour is None or team is None or tour.status == "completed":
        return None
    now = now or datetime.utcnow()
    day, games = matches(session, tour, team, now)
    if not games:
        return None
    items, sheets = _team(session, tour, team)
    items += _captain(session, tour, team, sheets) + _pitches(session, tour, team, games) + _coaches(session, tour, team)
    asked = [i for i in items if i["ok"] is not None]
    if not asked:
        return None
    done = sum(i["ok"] for i in asked)
    shown = [_game(session, tour, team, f) for f in games]
    if scout:
        past = _past(session, tour)
        for game, fixture in zip(shown, games):
            game["scout"] = scouting(session, tour, fixture, game["vs_id"], past)
    return dict(team=team.id, day=day.day_no if day else None, opens=day.opens_at if day else None, open=day is None or day.opens_at <= now, games=shown, items=items,
                done=done, of=len(asked), ready=done == len(asked))


def missing(board):
    return [i for i in board["items"] if i["ok"] is False]


# ── The opponent, from what everybody can see ────────────────────────

def _figures(row):
    many = lambda n, one, more: f"{n} {one if n == 1 else more}"
    return " and ".join([many(row["r"], "run", "runs")] * bool(row["r"]) + [many(row["w"], "wicket", "wickets")] * bool(row["w"]))


def _past(session, tour):
    """Earlier seasons (``services.rivals``). They are only extra words: never in the way of the checklist."""
    try:
        from services import rivals
        return rivals.Past(session, tour)
    except Exception:
        logger.exception("The earlier matches of tournament %s could not be read", tour.id)
        return None


def scouting(session, tour, fixture, team_id, past=None):
    """``{form, man, pitches, against, rival}``. Only public figures: never what the opponent has saved.

    ``against``: who did well against this very owner before; it says more than ``man``, the best player so far.
    ``rival``: how two rivals stand."""
    from models import TournamentTeam
    from services import home_ground, injury_service
    from services.cl_tournament_view import team_forms
    from services.stats_hub import book as B
    foe = session.get(TournamentTeam, team_id) if team_id else None
    if foe is None:
        return None
    hurt = {B.norm(i.player_name) for i in injury_service.active_injuries(session, tour.id) if i.tournament_team_id == foe.id} if injury_service.enabled_for(tour) else set()
    man = None
    played = [p for p in B.read(session, tour).players.values() if p["tid"] == foe.id and B.norm(p["name"]) not in hurt and _figures(p)]
    if played:
        best = max(played, key=lambda p: (p["mvp"] or 0, p["r"], p["name"]))
        man = f"{best['name']}, {_figures(best)}"
    elif foe.challenge_team_id:
        from models import ChallengePlayer as P
        from services import xi_rules as R
        squad = [(R.challenge_rating_or_none(p) or 0, p.name) for p in session.query(P).filter_by(team_id=foe.challenge_team_id) if B.norm(p.name) not in hurt]
        if squad:
            rating, name = max(squad)
            man = f"{name}, rated {rating}" if rating else name
    pitches = []
    if fixture.home_team_id == foe.id and not fixture.pitch_type and home_ground.hosted(tour, fixture):
        pitches = list(dict.fromkeys(p.type for p in home_ground.pitches(session, tour, foe) if not p.shut))
    own, met, rival = session.get(TournamentTeam, fixture.team1_id if fixture.team2_id == foe.id else fixture.team2_id), [], None
    if past is not None and own is not None:
        from services import rivals
        met = rivals.warnings(session, tour, past, own, foe)
        if fixture.rivalry:
            rival = rivals.lead(rivals.record(past, own, foe), own, foe)
    return dict(form=team_forms(session, tour.id).get(foe.id, []), man=man, pitches=pitches, against=met, rival=rival)


# ── When to write ────────────────────────────────────────────────────

def _clock(at):
    return at + IST_OFFSET


def times(day):
    """``(first, last)`` for this day's two messages, never at night in India. ``last`` is None on a short day."""
    first = day.opens_at
    if _clock(first).hour < QUIET_UNTIL:
        first = _clock(first).replace(hour=QUIET_UNTIL, minute=0, second=0, microsecond=0) - IST_OFFSET
        if first > day.closes_at - LAST_CALL:
            first = day.opens_at
    elif _clock(first).hour >= QUIET_FROM:      # a day that opened early, late in the evening
        first = (_clock(first) + timedelta(days=1)).replace(hour=QUIET_UNTIL, minute=0, second=0, microsecond=0) - IST_OFFSET
    last = _clock(day.closes_at - LAST_CALL)
    if last.hour < QUIET_UNTIL:
        last -= timedelta(days=1)
    if last.hour < QUIET_UNTIL or last.hour >= QUIET_FROM:
        last = last.replace(hour=QUIET_FROM - 1, minute=0, second=0, microsecond=0)
    last -= IST_OFFSET
    return first, last if last - first >= APART else None


def stage(day, now):
    """``first`` or ``last`` when that message is due now, else None."""
    first, last = times(day)
    if now < first or now > day.closes_at - TOO_LATE:
        return None
    return "last" if last is not None and now >= last else "first"


# ── For the website ──────────────────────────────────────────────────

def overview(session, tour, now=None):
    """Every team that still plays: ``{day, ready, of, teams: [{team, board, missing}]}``, the ones with most to do first."""
    from models import TournamentTeam
    if tour is None or tour.status in ("completed", "cancelled"):
        return None
    rows = []
    for team in session.query(TournamentTeam).filter_by(tournament_id=tour.id):
        now_ = board(session, tour, team, now)
        if now_:
            rows.append(dict(team=team, board=now_, missing=missing(now_)))
    if not rows:
        return None
    rows.sort(key=lambda r: (-len(r["missing"]), r["team"].name))
    days = {r["board"]["day"] for r in rows}
    return dict(day=days.pop() if len(days) == 1 else None, ready=sum(r["board"]["ready"] for r in rows), of=len(rows), teams=rows)
