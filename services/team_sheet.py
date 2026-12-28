"""Team sheets: a tournament side named before the match, not after the toss.

The owner saves a Playing XI in batting order and five Impact Player options in
Stats HQ, whenever they like: the Bat First XI (``main``). A second sheet, the
Bowl First XI (``bowl``), can name another eleven; without it the first plays both ways. After the toss the match takes the right sheet by itself.
Someone who is injured or has left by then is replaced from the options; a team
that has saved nothing plays its last XI, or its best one. In the match the
Impact Player can only be one of the five.

Both bots and the website use this. Stats HQ can't write through a session, so
``save`` and ``clear`` write directly through the engine.
"""
from collections import namedtuple
from datetime import datetime
import json
import logging

from services import xi_rules as R

logger = logging.getLogger(__name__)
MAIN, BOWL = "main", "bowl"
PLANS = {MAIN: "Bat First XI", BOWL: "Bowl First XI"}
OPTIONS = 5
TRIES = 7               # stand-ins tried for each empty place

#: ``fit``: the squad without the injured. ``args`` go to ``validate_challenge_xi``.
Club = namedtuple("Club", "team squad fit hurt args options")


class Refused(ValueError):
    """The sheet breaks a rule. The message is for the person saving it."""


def enabled(tour):
    from services import tournament_service as TS
    return bool(tour is not None and getattr(tour, "team_sheets_enabled", True) and tour.league_id
                and TS.tournament_kind(tour) == TS.KIND_CHALLENGE)


def has_impact(session, tour):
    """One-day matches have no Impact Player."""
    from models import ChallengeLeague
    from services.match_formats import ball_format_for_overs
    league = session.get(ChallengeLeague, tour.league_id) if tour.league_id else None
    form = (getattr(league, "match_format", None) or "T20")
    return (ball_format_for_overs(tour.overs) if tour.overs and form in ("T20", "ODI") else form) != "ODI"


def club(session, tour, team):
    """A team's squad and the rules it is picked by, or None when it has no squad."""
    from models import ChallengePlayer as P
    from services import injury_service, tournament_service as TS
    if not enabled(tour) or team is None or not team.challenge_team_id:
        return None
    squad = session.query(P).filter_by(team_id=team.challenge_team_id).order_by(P.sort_order, P.name).all()
    _ids, rows = injury_service.unavailable_for_team(session, tour, team.challenge_team_id)
    hurt = {int(r.roster_id): int(r.matches_remaining or 0) for r in rows if r.roster_id is not None}
    rule = TS.tournament_overseas_rule(session, tour)
    fit = [p for p in squad if p.id not in hurt]
    options = min(OPTIONS, max(0, len(fit) - 11)) if has_impact(session, tour) else 0
    return Club(team, squad, fit, hurt, (*rule.limits, TS.rating_rules(tour), rule.overseas_rule_mode), options)


# ── What is saved ────────────────────────────────────────────────────

def _ids(text):
    try:
        return [int(i) for i in json.loads(text or "[]")]
    except (TypeError, ValueError):
        return []


def saved(session, team_id):
    """``{plan: {xi, impact, at, by}}`` of a tournament team."""
    from models import TournamentTeamSheet as S
    return {r.plan: dict(xi=_ids(r.xi_json), impact=_ids(r.impact_json), at=r.saved_at, by=r.saved_by)
            for r in session.query(S).filter_by(tournament_team_id=int(team_id)) if r.plan in PLANS}


def problem(side, xi, impact):
    """Why these ids can't be a team sheet now, or None."""
    by_id, chosen = {p.id: p for p in side.squad}, [*xi, *impact]
    if len(set(chosen)) != len(chosen):
        return "A player can be named only once."
    if any(i not in by_id for i in chosen):
        return "Someone on the sheet is no longer in your squad."
    out = [by_id[i].name for i in chosen if i in side.hurt]
    if out:
        return f"Injured: {', '.join(out)}."
    legal, error = R.validate_challenge_xi([by_id[i] for i in xi], *side.args)
    if not legal:
        return error
    if len(impact) != side.options:
        return f"Choose exactly {side.options} Impact Player options." if side.options else "This tournament has no Impact Player."
    return None


def save(session, tour, team, xi, impact, *, plan=MAIN, by=None, only=None):
    """Check a sheet and keep it. Raises ``Refused`` with the reason.

    ``only``: the Telegram id that must still run the team as it is written.
    """
    side = club(session, tour, team)
    if side is None or tour.status == "completed":
        raise Refused("Teams can't be named in this tournament.")
    if not isinstance(plan, str) or plan not in PLANS:
        raise Refused("Choose the Bat First XI or the Bowl First XI.")
    try:
        xi, impact = [int(i) for i in xi], [int(i) for i in impact]
    except (TypeError, ValueError):
        raise Refused("That team could not be read. Open the page again.") from None
    if len(xi) != 11:
        raise Refused(f"Choose 11 players. You have {len(xi)}.")
    wrong = problem(side, xi, impact)
    if wrong:
        raise Refused(wrong)
    _write(team.id, plan, dict(xi_json=json.dumps(xi), impact_json=json.dumps(impact), saved_by=by, saved_at=datetime.utcnow()), only)


def _still_theirs(db, team_id, person):
    """In the transaction that writes: a team can get a new owner while a page is open."""
    if person is None:
        return
    from models import TournamentTeam
    from services.stats_hub.club import people
    table = TournamentTeam.__table__
    row = db.execute(table.select().where(table.c.id == int(team_id)).with_for_update(key_share=True)).first()
    if row is None or int(person) not in people(row):
        raise Refused("You don't run this team any more.")


def _write(team_id, plan, values, only=None):
    from sqlalchemy.exc import IntegrityError
    import database
    from models import TournamentTeamSheet
    table = TournamentTeamSheet.__table__
    here = (table.c.tournament_team_id == int(team_id)) & (table.c.plan == plan)
    for last in (False, True):
        with database.engine.begin() as db:
            _still_theirs(db, team_id, only)
            if db.execute(table.update().where(here).values(**values)).rowcount:
                return
        try:
            with database.engine.begin() as db:
                db.execute(table.insert().values(tournament_team_id=int(team_id), plan=plan, **values))
            return
        except IntegrityError:      # the co-owner saved at the same moment
            if last:
                raise


def clear(team_id, plan=None, *, only=None):
    """Forget one sheet, or all of a team's."""
    import database
    from models import TournamentTeamSheet
    table = TournamentTeamSheet.__table__
    gone = table.delete().where(table.c.tournament_team_id == int(team_id))
    with database.engine.begin() as db:
        _still_theirs(db, team_id, only)
        db.execute(gone.where(table.c.plan == plan) if plan else gone)


# ── Choosing for a team ──────────────────────────────────────────────

def _legal(xi, side):
    return R.validate_challenge_xi(xi, *side.args)[0]


def best_options(side, xi, kept=()):
    """``kept`` and then the most useful of the rest: batting and bowling in turn."""
    named = {p.id for p in xi} | {p.id for p in kept}
    rest = [p for p in side.fit if p.id not in named]
    # Someone the overseas or rating rules would never let on is no option.
    useful = [p for p in rest if any(_legal([*xi[:n], p, *xi[n + 1:]], side) for n in range(len(xi)))]
    out, bat = list(kept)[:side.options], True
    for pool in (useful, rest):
        pool = [p for p in pool if p not in out]
        while pool and len(out) < side.options:
            figure = R.challenge_bat_rating if bat else R.challenge_bowl_rating
            pick = max(pool, key=lambda p: (figure(p), R.challenge_numeric_rating(p)))
            pool.remove(pick)
            out.append(pick)
            bat = not bat
    return out


def best(side):
    """The strongest legal eleven in batting order with its options; empty when there is none."""
    from services.bot_xi_builder import build_challenge_bot_xi, legal_challenge_xi
    xi = build_challenge_bot_xi(side.fit, *side.args)
    if not _legal(xi, side):
        xi = legal_challenge_xi(side.fit, *side.args)
    return (xi, best_options(side, xi)) if xi else ([], [])


def _mended(side, wanted, options):
    """``wanted`` (None where someone is missing) with stand-ins, or None.

    The team's own options come first, someone of the same role before others.
    """
    holes = [n for n, (p, _role) in enumerate(wanted) if p is None]
    if len(holes) > 3:
        return None
    listed = [p.id for p in options]

    def fill(xi, left):
        if not left:
            return xi if _legal(xi, side) else None
        role, here = wanted[left[0]][1], {p.id for p in xi if p}
        pool = sorted((p for p in side.fit if p.id not in here), key=lambda p: (
            p.id not in listed, R.challenge_player_category(p) != role, listed.index(p.id) if p.id in listed else 0, -R.challenge_numeric_rating(p)))
        # The last place may need someone particular, a keeper or a local say.
        for p in pool if len(left) == 1 else pool[:TRIES]:
            found = fill([*xi[:left[0]], p, *xi[left[0] + 1:]], left[1:])
            if found:
                return found
        return None
    return fill([p for p, _role in wanted], holes)


def named(session, tour, team, *, bowling_first=False, last=()):
    """The side that plays now: ``{xi, impact, how, changes}`` of players.

    ``how`` is ``saved``, ``last`` or ``best``. ``changes`` is ``[(out, in)]`` by
    name. None when the squad can't field a legal eleven. ``last``: ids of the
    eleven the captain picked the last time.
    """
    side = club(session, tour, team)
    if side is None:
        return None
    sheets, fit = saved(session, team.id), {p.id: p for p in side.fit}
    everyone = {p.id: p for p in side.squad}
    tries = [("saved", sheets[plan]["xi"], sheets[plan]["impact"]) for plan in ((BOWL, MAIN) if bowling_first else (MAIN,)) if plan in sheets]
    if len(set(last)) == 11:
        tries.append(("last", list(last), []))
    for how, xi, impact in tries:
        options = [fit[i] for i in impact if i in fit]
        wanted = [(fit.get(i), R.challenge_player_category(everyone[i]) if i in everyone else None) for i in xi]
        found = _mended(side, wanted, options)
        if found:
            changes = [(everyone[i].name if i in everyone else "A player who left", p.name) for i, p in zip(xi, found) if p.id != i]
            here = {p.id for p in found}
            return dict(xi=found, impact=best_options(side, found, [p for p in options if p.id not in here]), how=how, changes=changes)
    xi, impact = best(side)
    return dict(xi=xi, impact=impact, how="best", changes=[]) if xi else None


def set_right(session, tour, team, *, by=None, only=None):
    """Save a legal team in one go: what is saved with its gaps filled, or the best eleven."""
    done = False
    for plan in [MAIN, *(p for p in saved(session, team.id) if p == BOWL)]:
        found = named(session, tour, team, bowling_first=plan == BOWL)
        if found:
            save(session, tour, team, [p.id for p in found["xi"]], [p.id for p in found["impact"]], plan=plan, by=by, only=only)
            session.expire_all()
            done = True
    if not done:
        raise Refused("Your squad can't make a legal Playing XI now.")


def save_best(session, tour, team, plan=MAIN):
    """The best eleven as this plan, whatever was there."""
    side = club(session, tour, team)
    xi, impact = best(side) if side else ([], [])
    if not xi:
        raise Refused("Your squad can't make a legal Playing XI now.")
    save(session, tour, team, [p.id for p in xi], [p.id for p in impact], plan=plan)


def website(session, tour, open_team=None, plan=MAIN):
    """What the tournament's page shows: every team's state, and one team's form."""
    from models import TournamentTeam
    if not tour.league_id or tour.status == "completed":
        return None
    teams = session.query(TournamentTeam).filter_by(tournament_id=tour.id).order_by(TournamentTeam.sort_order, TournamentTeam.id).all()
    out = dict(on=enabled(tour), teams=[(t, standing(session, tour, t)) for t in teams], team=None)
    team = next((t for t in teams if str(t.id) == str(open_team)), None)
    found = board(session, tour, team) if team else None
    if found:
        plan = plan if plan in PLANS else MAIN
        now = found["saved"].get(plan) or found["saved"].get(MAIN) or found["best"]
        place = {**{i: str(n) for n, i in enumerate(now["xi"], 1)}, **{i: "I" for i in now["impact"]}}
        rows = sorted(found["players"], key=lambda p: ((0, int(place[p["id"]])) if place.get(p["id"], "I") != "I" else (1, 0) if p["id"] in place else (2, -(p["rating"] or 0))))
        out.update(team=team, plan=plan, plans=PLANS, kept=plan in found["saved"], options=found["options"], rows=[(p, place.get(p["id"], "")) for p in rows])
    return out


def from_form(form):
    """``(xi, impact)`` from the website's form: ``p_<id>`` is 1 to 11, ``I`` or empty."""
    places, impact = {}, []
    for key, value in form.items():
        if not key.startswith("p_") or not value:
            continue
        if value == "I":
            impact.append(key[2:])
        elif value in places:
            raise Refused(f"Two players have number {value}.")
        else:
            places[value] = key[2:]
    return [places[str(n)] for n in range(1, 12) if str(n) in places], impact


# ── For the editors ──────────────────────────────────────────────────

def standing(session, tour, team):
    """``(state, words)``: none | ready | fix, for reminders. None when it isn't used."""
    side = club(session, tour, team)
    if side is None:
        return None
    sheets = saved(session, team.id)
    if MAIN not in sheets:
        return "none", "No Playing XI is saved."
    for plan, sheet in sorted(sheets.items(), key=lambda s: s[0] != MAIN):
        wrong = problem(side, sheet["xi"], sheet["impact"])
        if wrong:
            return "fix", f"{PLANS[plan]}: {wrong}"
    return "ready", "The Playing XI is ready."


def _captain(session, team):
    from models import ChallengeTeam
    from services.captain_broadcast_branding import designated_captain
    man = designated_captain(session, session.get(ChallengeTeam, team.challenge_team_id))
    return man.id if man else None


def board(session, tour, team):
    """All an editor needs. For the people who run the team only: it is secret until the toss."""
    side = club(session, tour, team)
    if side is None:
        return None
    from services import rating_rules
    low, high, ratings, mode = side.args
    kept, (xi, impact) = saved(session, team.id), best(side)
    figure = lambda v: round(v) if v else None
    return dict(
        team=team.id, options=side.options, plans=[dict(key=k, name=v) for k, v in PLANS.items()],
        rules=dict(overseas=None if mode == "none" else [low, high], rating=[dict(r, words=rating_rules.describe(r)) for r in ratings]),
        players=[dict(id=p.id, name=p.name, role=R.challenge_player_category(p), rating=R.challenge_rating_or_none(p), bat=figure(R.challenge_bat_rating(p)),
                      bowl=figure(R.challenge_bowl_rating(p)), overseas=R.challenge_is_overseas(p), keeper=R.challenge_is_wicket_keeper(p),
                      bowler=R.challenge_is_bowling_option(p), hurt=side.hurt.get(p.id)) for p in side.squad],
        saved={plan: dict(xi=s["xi"], impact=s["impact"], at=f"{s['at']:%Y-%m-%dT%H:%M:%SZ}", problem=problem(side, s["xi"], s["impact"])) for plan, s in kept.items()},
        best=dict(xi=[p.id for p in xi], impact=[p.id for p in impact]), captain=_captain(session, team))
