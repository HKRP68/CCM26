"""Everything about a tournament in one file, for a video, a website or a poster.

Read only. Names people see, never Telegram ids. Each part is read on its own: one that
fails is named under ``not_available`` and the rest is still there.
"""
from datetime import datetime, timedelta
import logging

logger = logging.getLogger(__name__)
IST = timedelta(hours=5, minutes=30)


def _day(at):
    return (at + IST).strftime("%Y-%m-%d %H:%M") + " IST" if at else None


def _prices(session, tour):
    """``{(franchise, player): price in rupees}`` from the auction that made the squads."""
    from models import AuctionFranchise, AuctionLot, AuctionSeason
    season = session.query(AuctionSeason.id).filter_by(league_id=tour.league_id).order_by(AuctionSeason.id.desc()).first() if tour.league_id else None
    if season is None:
        return {}
    rows = session.query(AuctionFranchise.name, AuctionLot.name, AuctionLot.sold_price_lakh).filter(
        AuctionLot.season_id == season[0], AuctionLot.sold_to_id == AuctionFranchise.id, AuctionLot.status == "sold")
    return {(team, player): price * 100_000 for team, player, price in rows if price}


def _squad(session, team, captain, prices):
    from models import ChallengePlayer
    from services import xi_rules
    from services.cipl_match import cp_to_player_dict
    rows = session.query(ChallengePlayer).filter_by(team_id=team.challenge_team_id).order_by(ChallengePlayer.sort_order, ChallengePlayer.id).all() if team.challenge_team_id else []
    out = []
    for row in rows:
        p = cp_to_player_dict(row)
        out.append(dict(name=row.name, role=xi_rules.challenge_player_category(row), rating=xi_rules.challenge_rating_or_none(row), batting=p["bat_rating"] if row.details_json else None,
                        bowling=p["bowl_rating"] if row.details_json else None, bats=p["bat_hand"], bowls=p["bowl_style"] or None, overseas=bool(p["is_overseas"]),
                        captain=row.id == captain, price=prices.get((team.name, row.name))))
    return sorted(out, key=lambda p: -(p["rating"] or 0))


def _teams(session, tour, say):
    from models import ChallengeTeam, TournamentTeam
    from services import club_coaches, home_ground, tournament_service
    from services.captain_broadcast_branding import designated_captain
    prices = say("auction prices", lambda: _prices(session, tour)) or {}
    clubs = say("coaches", lambda: club_coaches.world(session, tour.id))
    out = []
    for team in session.query(TournamentTeam).filter_by(tournament_id=tour.id).order_by(TournamentTeam.sort_order, TournamentTeam.id):
        captain = say(f"captain of {team.name}", lambda: designated_captain(session, session.get(ChallengeTeam, team.challenge_team_id)) if team.challenge_team_id else None)
        club = clubs.clubs.get(team.id) if clubs else None
        out.append(dict(
            name=team.name, short_name=team.short_name, owner=team.owner_name, captain=captain.name if captain else None,
            home_stadium=team.home_stadium, home_pitches=(say(f"pitches of {team.name}", lambda: home_ground.types(team)) if home_ground.on(tour) else None) or ([team.home_pitch] if team.home_pitch else []),
            coaches=[dict(name=c.name, job=club_coaches.KINDS[c.kind][0], stars=c.stars, price=c.price, fee_per_home_match=c.fee) for c in club_coaches._sorted(club.staff)] if club else [],
            club=dict(purse=club.purse, seats=club.seats, ticket=club.ticket, sponsor=club.sponsor) if club else None,
            players=say(f"players of {team.name}", lambda: _squad(session, team, captain.id if captain else None, prices)) or [],
            table=dict(played=team.played, won=team.won, lost=team.lost, points=team.points) if team.played else None))
    return out


def _matches(session, tour, names):
    from models import TournamentMatch as F
    from services.tournament_webapp import STAGE_LABEL
    rows = session.query(F.match_no, F.match_day, F.opens_at, F.round_no, F.stage, F.team1_id, F.team2_id, F.slot1_label, F.slot2_label, F.home_team_id, F.venue, F.pitch_type, F.status, F.result_text).filter(
        F.tournament_id == tour.id).order_by(F.match_no, F.id)
    return [dict(no=r.match_no, day=r.match_day, opens=_day(r.opens_at), stage=STAGE_LABEL.get(r.stage or "league", r.stage), round=r.round_no, team1=names.get(r.team1_id) or r.slot1_label,
                 team2=names.get(r.team2_id) or r.slot2_label, home=names.get(r.home_team_id), stadium=r.venue, pitch=r.pitch_type, result=r.result_text if r.status == "completed" else None) for r in rows]


def _facts(session, tour):
    from services import match_days, qualification
    from services.stats_hub.views import guide
    about = guide(session, tour)
    days = match_days.days(session, tour) if match_days.enabled(tour) else []
    return dict(name=tour.name, season=tour.season_number, overs=tour.overs, league=about["layout"], playoffs=about["knockout"], teams_in_playoffs=qualification.spots_for(tour) or None,
                points=about["points"], squad_rules=about["squad"], injuries=about["injuries"], starts=_day(days[0].opens_at) if days else None,
                days=len(days) or None, matches_a_day=tour.match_rounds_per_day if days else None)


def _honours(session, tour):
    """Who won what in the seasons before."""
    from models import Tournament, TournamentHonour as H
    rows = session.query(H).join(Tournament, Tournament.id == H.tournament_id).filter(Tournament.league_id == tour.league_id, H.tournament_id != tour.id).order_by(H.id)
    return [dict(tournament=h.tournament_name, award=h.award.replace("_", " "), team=h.team_name, player=h.player_name, value=h.value) for h in rows]


def _missing(teams):
    """What the owners haven't settled yet, in words."""
    needs = (("captain", "no captain"), ("home_stadium", "no home stadium"), ("home_pitches", "no pitches"), ("coaches", "no coaches"), ("players", "no players"))
    return [f"{t['name']}: {', '.join(words)}" for t in teams if (words := [w for key, w in needs if not t[key]])]


def collect(session, tour):
    """The whole file as plain values."""
    from models import TournamentTeam
    failed = []

    def say(what, read):
        try:
            with session.begin_nested():
                return read()
        except Exception:
            logger.exception("Tournament info: %s could not be read for %s", what, tour.id)
            failed.append(what)
            return None
    names = {i: name for i, name in session.query(TournamentTeam.id, TournamentTeam.name).filter_by(tournament_id=tour.id)}
    teams = say("teams", lambda: _teams(session, tour, say)) or []
    matches = say("matches", lambda: _matches(session, tour, names)) or []
    return dict(made=_day(datetime.utcnow()), money="Prices, fees and purses are in rupees.", tournament=say("the tournament", lambda: _facts(session, tour)) or dict(name=tour.name),
                totals=dict(teams=len(teams), players=sum(len(t["players"]) for t in teams), coaches=sum(len(t["coaches"]) for t in teams), matches=len(matches)),
                still_missing=_missing(teams), not_available=failed, teams=teams, matches=matches, past_winners=say("past winners", lambda: _honours(session, tour)) or [])
