"""A team as the person running it sees it: progress, dressing room, what is next.

Morale, unity, the captain, fans and reputation are kept by
``services.tournament_dynamics`` and worked out in ``services.dressing_room``.
This only reads them, for the Mini App's team screens, ``/myclub`` and the
private messages in ``owner_news``. No Telegram ids leave this module except
through ``people``, which is for sending only.
"""
from html import escape
import json

from services.stats_hub import book as B

LAST = 12           # matches in the history


def _fixtures(session, tour, team_id):
    from sqlalchemy.orm import defer
    from models import TournamentMatch as F
    return (session.query(F).options(defer(F.scorecard_json)).filter(F.tournament_id == tour.id, (F.team1_id == team_id) | (F.team2_id == team_id))
            .order_by(F.round_no, F.match_no, F.id).all())


def path(session, team, cfg):
    """Morale and unity after each match, oldest first, with what moved them."""
    from models import (CaptainMatchPerformance as Captain, ClubLedger as Ledger, TournamentMatch as F, TournamentTeam,
                        TournamentTeamDynamicsEvent as Event)
    from services import tournament_dynamics as TD
    events = session.query(Event).filter_by(tournament_team_id=team.id).order_by(Event.seq, Event.id).all()
    if not events:
        return []
    led = {c.source_match_id: c for c in session.query(Captain).filter_by(tournament_team_id=team.id)}
    club = TD.club_key_for_tteam(team)
    fans = {r.source_match_id: r for r in session.query(Ledger).filter_by(club_key=club, tournament_id=team.tournament_id)} if club else {}
    games = {TD._match_key(f): f for f in session.query(F.id, F.match_id, F.match_no, F.team1_id, F.team2_id).filter(
        F.tournament_id == team.tournament_id, F.status == "completed")}
    names = dict(session.query(TournamentTeam.id, TournamentTeam.name).filter_by(tournament_id=team.tournament_id))
    was = (cfg["morale"]["default"], cfg["unity"]["default"])
    out = []
    coached = TD.coach_moods(session, team)
    for event, morale, unity, streak in TD.fold_team(events, cfg, coached):
        key = event.source_match_id
        game, captain, ledger = games.get(key), led.get(key), fans.get(key)
        row = dict(match=game.id if game else None, no=game.match_no if game else None, res=RESULT.get(event.result_type, "N"),
                   vs=names.get(game.team2_id if game.team1_id == team.id else game.team1_id) if game else None,
                   morale=round(morale), unity=round(unity), morale_was=round(was[0]), unity_was=round(was[1]),
                   why=TD.event_reasons(event, streak) + TD.coach_reasons(coached.get(key)), fans=ledger.fan_delta if ledger else None, captain=None)
        if captain is not None and captain.evidence_available and captain.captain_name:
            row["captain"] = dict(name=captain.captain_name, score=round(captain.contribution_norm), line=_line(captain))
        out.append(row)
        was = morale, unity
    return out


RESULT = {"win": "W", "forfeit_win": "W", "loss": "L", "forfeit_loss": "L", "tie": "T"}


def _line(c):
    said = [f"{c.runs} ({c.balls})"] if c.balls else []
    return " and ".join(said + ([f"{c.wickets}/{c.runs_conceded}"] if c.balls_bowled else []))


def room(session, tour, team, cfg=None, *, full=True):
    """The dressing room of one team, or None where the tournament doesn't use it."""
    from models import CaptainDecisionReview as Review, ClubProfile
    from services import dressing_room, tournament_dynamics as TD
    from services.cl_tournament_view import _morale_word, _unity_word
    from services.tournament_dynamics_config import get_config
    if not TD.is_enabled(session, tour.id):
        return None
    cfg = cfg or get_config(session)
    now = dressing_room.standing(session, tour, team, home=True, cfg=cfg)
    key = TD.club_key_for_tteam(team)
    club = session.query(ClubProfile).filter_by(club_key=key).first() if key else None
    out = {k: now[k] for k in ("id", "name", "morale", "unity", "cpi", "momentum", "fans", "captain", "captain_hurt", "captain_bonus")}
    out.update(morale_word=_morale_word(now["morale"]), unity_word=_unity_word(now["unity"]), counts=bool(cfg["match_power_enabled"]),
               spirit=round(now["spirit"], 1), crowd=round(now["crowd"], 1),
               reputation=club.reputation if club else None, tier=club.reputation_tier if club else None)
    if not full:
        return out
    review = session.query(Review).filter_by(tournament_team_id=team.id).order_by(Review.id.desc()).first()
    out["path"] = path(session, team, cfg)[-LAST:]
    out["review"] = _review(review) if review is not None and review.evidence_available and review.score is not None else None
    return out


def _review(row):
    """The last review for the screen: what it says, then up to three lines of each kind."""
    def lines(raw):
        try:
            return [dict(title=str(r.get("title") or ""), detail=str(r.get("detail") or "")) for r in json.loads(raw or "[]") if r.get("key")]
        except (TypeError, ValueError, AttributeError):
            return []
    best, improve = lines(row.best_json), lines(row.improve_json)
    text = row.summary_text or ""       # with the lines under it, only its first words are needed
    return dict(score=row.score, text=text.split(":")[0] + "." if best or improve else text, best=best, improve=improve)


def rooms(session, tour, teams):
    """Every team's figures for the comparison, best spirit first."""
    from services import tournament_dynamics as TD
    from services.tournament_dynamics_config import get_config
    if not TD.is_enabled(session, tour.id):
        return []
    cfg = get_config(session)
    return sorted((room(session, tour, t, cfg, full=False) for t in teams), key=lambda r: (-(r["morale"] + r["unity"]), -r["cpi"], r["name"]))


# ── Progress ─────────────────────────────────────────────────────────

def places(session, tour):
    """``{team id: (place, of how many, group or None, its row)}`` as the points table has them."""
    from services.tournament_service import standings_tables
    return {t.id: (n, len(rows), group.name if group else None, t) for group, rows in standings_tables(session, tour) for n, t in enumerate(rows, 1)}


def place_without(session, tour, team, matches):
    """The team's place before ``matches``, or None when the table can't tell."""
    from models import TournamentTeam
    from services import standings, tournament_service as TS, tournament_studio
    if tournament_studio.current_table_stage(session, tour.id) is not None or any(f.stage not in B.LEAGUE_STAGES for f in matches):
        return None
    sides = session.query(TournamentTeam).filter_by(tournament_id=tour.id)
    if TS.uses_separate_group_tables(tour):
        sides = sides.filter_by(group_id=team.group_id)
    skip = {f.id for f in matches}
    games = [f for f in TS.completed_league_matches(session, tour.id) if f.id not in skip]
    if not games:
        return None
    points = tour.points_win or 0, tour.points_tie or 0       # a loss may cost points
    none = tour.points_no_result or 0
    table = standings.tally([(t.id, t.name, t.points_adjust) for t in sides], games, *points, tour.points_loss or 0, none, quota=B.num(tour.overs) * 6)
    ranked = standings.order(table.values(), tour.tiebreak or "nrr", games, *points, none)
    return next((n for n, row in enumerate(ranked, 1) if row.id == team.id), None)


def progress(session, tour, team):
    """Where a team stands and what it still has to do."""
    from services import injury_service, qualification
    from services.cl_tournament_view import team_forms
    marks, spots = qualification.table_marks(session, tour)
    mark = marks.get(team.id)
    games = _fixtures(session, tour, team.id)
    place, of, group, row = places(session, tour).get(team.id, (None, None, None, team))
    hurt = [i for i in injury_service.active_injuries(session, tour.id) if i.tournament_team_id == team.id] if injury_service.enabled_for(tour) else []
    note = qualification.need_line("", mark, spots).lstrip(": ") if mark else ""
    return dict(place=place, of=of, group=group, points=row.points or 0, played=row.played or 0, won=row.won or 0, lost=row.lost or 0, form=list(reversed(team_forms(session, tour.id).get(team.id, ()))),
                mark=getattr(mark, "mark", None), need=note[:1].upper() + note[1:],
                left=sum(f.status != "completed" for f in games),
                next=[f for f in games if f.status != "completed"],
                hurt=[(i.player_name, i.injury_type, i.matches_remaining) for i in hurt])


def opponent(session, fixture, team_id):
    from models import TournamentTeam
    other = fixture.team2_id if fixture.team1_id == team_id else fixture.team1_id
    team = session.get(TournamentTeam, other) if other else None
    return team.name if team else (fixture.slot2_label if fixture.team1_id == team_id else fixture.slot1_label) or "to be decided"


def next_line(session, fixture, team_id, now=None):
    """``v Delhi, home, Eden Gardens, Dusty pitch, opens 28 Dec, 09:00 IST``"""
    from datetime import datetime
    from utils.tournament_time import format_ist
    said = [f"v {opponent(session, fixture, team_id)}"]
    if fixture.home_team_id:
        said.append("home" if fixture.home_team_id == team_id else "away")
    from models import Tournament
    from services import home_ground
    said += filter(None, (fixture.venue, fixture.pitch_type and f"{fixture.pitch_type} pitch", home_ground.condition(session, session.get(Tournament, fixture.tournament_id), fixture)))
    if fixture.opens_at and fixture.opens_at > (now or datetime.utcnow()):
        said.append(f"opens {format_ist(fixture.opens_at, '%d %b, %H:%M')}")
    return ", ".join(said)


def people(team):
    """Who gets a message about this team."""
    from services.tournament_service import team_member_ids
    ids = [team.user_tg_id, *team_member_ids(team)]
    return list(dict.fromkeys(int(i) for i in ids if i))


def mine(session, telegram_id, tour=None):
    """``[(tournament, team)]`` this person runs, the running tournaments first."""
    from models import Tournament, TournamentTeam
    from services.stats_hub import views
    own = [r for r in views.my_teams(session, telegram_id) if tour is None or r["t"] == tour.id]
    rows = [(session.get(Tournament, r["t"]), session.get(TournamentTeam, r["id"])) for r in own]
    return sorted(rows, key=lambda r: (r[0].status != "active", -r[0].id))


def run_by(session, tour, telegram_id):
    """The teams of ``tour`` this person owns or co-owns."""
    from models import TournamentTeam
    return [t for t in session.query(TournamentTeam).filter_by(tournament_id=tour.id) if int(telegram_id) in people(t)]


def sheet(session, tour_id, team_id):
    """``{state, words}`` of a team's saved Playing XI, or None where teams aren't named ahead."""
    from models import Tournament, TournamentTeam
    from services import team_sheet
    tour = session.get(Tournament, tour_id)
    found = team_sheet.standing(session, tour, session.get(TournamentTeam, team_id)) if tour and tour.status != "completed" else None
    return dict(state=found[0], words=found[1]) if found else None


def shirts(session, tour_id, team_id):
    """Whether this team's players wear numbered jerseys."""
    from models import Tournament, TournamentTeam
    from services import shirts as numbers
    from services.s7 import brand
    tour, team = session.get(Tournament, tour_id), session.get(TournamentTeam, team_id)
    return bool(tour and team and tour.status != "completed" and brand.franchise(team.name) and numbers.on(session, tour))


def captain(session, tour_id, team_id):
    """``{name, words}`` of a team's captain, or None where there is no captain to name. ``words``: what is wrong with it."""
    from models import Tournament, TournamentTeam
    from services import team_captain
    tour = session.get(Tournament, tour_id)
    found = team_captain.board(session, tour, session.get(TournamentTeam, team_id)) if tour and tour.status != "completed" else None
    return dict(name=found["name"], words=team_captain.words(found)) if found else None


def ground(session, tour_id, team_id):
    """``{state, words}`` of a team's home pitches, or None where the tournament has none."""
    from models import Tournament, TournamentTeam
    from services import home_ground
    tour = session.get(Tournament, tour_id)
    found = home_ground.standing(session, tour, session.get(TournamentTeam, team_id)) if tour else None
    return dict(state=found[0], words=found[1]) if found else None


def coaches(session, tour_id, team_id):
    """``{state, words}`` of a club's coaches and money, or None where they aren't used."""
    from models import Tournament, TournamentTeam
    from services import club_coaches
    found = club_coaches.standing(session, session.get(Tournament, tour_id), session.get(TournamentTeam, team_id))
    return dict(state=found[0], words=found[1]) if found else None


def bold(value):
    return f"<b>{escape(str(value))}</b>"
