"""Owner-only squad reports and advisory selections."""

from collections import Counter
from datetime import datetime

from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError

from models import ChallengePlayer, TournamentMatch, TournamentPlayerStats, TournamentStrategyNote, TournamentTeam
from services import bot_xi_builder, cl_tournament_view, injury_service, league_season_service as ls, standings, tournament_studio, xi_rules
from services import tournament_history, tournament_intelligence as intel, tournament_service as ts


def owned_team(session, tour, team_id, actor):
    team = session.query(TournamentTeam).filter_by(tournament_id=tour.id, id=team_id).first()
    if not team or not (team.user_tg_id == actor or ts.is_team_member(team, actor)):
        return None
    return team


def save_note(session, team, text):
    now = datetime.utcnow()
    row = session.get(TournamentStrategyNote, team.id)
    if row is None:
        try:
            with session.begin_nested():
                row = TournamentStrategyNote(team_id=team.id, text=text, updated_at=now)
                session.add(row)
                session.flush()
        except IntegrityError:
            row = session.get(TournamentStrategyNote, team.id)
    row.team_created_at = team.created_at
    row.text, row.updated_at = text, now


def _suggest(session, tour, players):
    if len(players) < 11:
        return None
    overseas = ts.tournament_overseas_rule(session, tour)
    xi_args = (*overseas.limits, ts.rating_rules(tour), overseas.overseas_rule_mode)
    lineup = bot_xi_builder.build_challenge_bot_xi(players, *xi_args)
    valid, _ = xi_rules.validate_challenge_xi(lineup, *xi_args)
    return [{"id": player.id, "name": player.name} for player in lineup] if valid else None


def report(session, tour, team):
    row = session.get(TournamentStrategyNote, team.id)
    if row and row.team_created_at != team.created_at:
        row = None
    players = (session.query(ChallengePlayer).filter_by(team_id=team.challenge_team_id)
               .order_by(ChallengePlayer.sort_order, ChallengePlayer.id).all()) if team.challenge_team_id else []
    unavailable, _ = injury_service.unavailable_for_team(session, tour, team.challenge_team_id) if players else (set(), [])
    available = [p for p in players if p.id not in unavailable]
    rivals = {}
    teams = {item.id: item for item in tour.teams}
    boundary = intel.schedule.open_round(session, tour.id)
    stage = tournament_studio.active_stage(session, tour.id)
    table_stage = tournament_studio.current_table_stage(session, tour.id)
    standings_by_team = {row["id"]: row for row in tournament_studio.stage_table(session, table_stage)} if table_stage else {}
    names = {key: value.name for key, value in teams.items()}
    fixtures = []
    for fx in (intel.fixtures_query(session, tour)
               .filter(TournamentMatch.status != "completed",
                       or_(TournamentMatch.team1_id == team.id, TournamentMatch.team2_id == team.id))
               .order_by(TournamentMatch.match_no, TournamentMatch.id)):
        if intel.schedule.is_round_locked(fx, boundary):
            continue
        fixtures.append(intel.fixture_view(tour, fx, names, boundary, stage.id if stage else None))
        other = teams.get(fx.team2_id if fx.team1_id == team.id else fx.team1_id)
        if other and other.id not in rivals:
            standing = standings_by_team.get(other.id)
            rivals[other.id] = {"name": other.name, "points": standing["points"] if standing else other.points,
                                "nrr": standing["nrr"] if standing else round(standings.nrr(other), 3),
                                "form": cl_tournament_view.team_form(session, tour.id, other.id, limit=5)}
    season = ls.season_for_tournament(session, tour.id)
    by_roster = {p.id: p for p in players}
    contracts = []
    if season and season.auction_season_id:
        rows = (session.query(TournamentPlayerStats).filter_by(tournament_id=tour.id)
                .filter(TournamentPlayerStats.roster_id.in_(by_roster)).all())
        cards = {stat.player_id: stat for stat in rows if stat.player_id}
        for lot in tournament_history._auction(session, {season.auction_season_id}, cards):
            stat = cards[lot["player_id"]]
            price = lot["price_lakh"]
            contracts.append({**lot, "appearances": stat.matches, "runs": stat.bat_runs,
                              "wickets": stat.bowl_wickets,
                              "runs_per_lakh": round(stat.bat_runs / price, 3) if price else None,
                              "wickets_per_lakh": round(stat.bowl_wickets / price, 3) if price else None})
    return {"name": team.name, "note": row.text if row else "", "team_id": team.id,
            "squad": [{"id": p.id, "name": p.name, "role": xi_rules.challenge_player_category(p),
                       "rating": xi_rules.challenge_rating_or_none(p),
                       "overseas": xi_rules.challenge_is_overseas(p), "available": p.id not in unavailable}
                      for p in players],
            "role_depth": dict(Counter(xi_rules.challenge_player_category(p) for p in available)),
            "suggestion": _suggest(session, tour, available) if tour.status != "completed" else None,
            "form": cl_tournament_view.team_form(session, tour.id, team.id, limit=5),
            "fixtures": fixtures[:20], "opponents": list(rivals.values())[:20], "auction_value": contracts}
