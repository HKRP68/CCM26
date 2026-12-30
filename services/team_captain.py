"""The owner names the captain, in Stats HQ. The admin still can, on the website's Challenge Data page.

There is one captain for each franchise, kept where the admin's choice is
(``captain_broadcast_branding``), so both see and change the same one. What a
captain gives is worked out as a match starts: a match being played keeps the
one it started with.
"""
import json
import logging
import threading

from services.team_sheet import MAIN, Refused, _still_theirs

logger = logging.getLogger(__name__)


def _squad(session, tour, team):
    from models import ChallengePlayer, ChallengeTeam
    side = session.get(ChallengeTeam, team.challenge_team_id) if team is not None and team.challenge_team_id and tour.league_id else None
    return side, session.query(ChallengePlayer).filter_by(team_id=side.id).order_by(ChallengePlayer.sort_order, ChallengePlayer.name).all() if side else []


def _last(session, team):
    """``(roster id, name)`` of the captain in the team's last match, or None."""
    from models import CaptainMatchPerformance as P
    row = session.query(P.captain_roster_id, P.captain_name).filter_by(tournament_team_id=team.id).order_by(P.seq.desc(), P.id.desc()).first()
    return (row[0], row[1]) if row and row[0] else None


def board(session, tour, team):
    """All the choice needs, or None for a team without a squad."""
    from services import dressing_room, injury_service, team_sheet, tournament_dynamics as TD, xi_rules as R
    from services.captain_broadcast_branding import designated_captain
    from services.tournament_dynamics_config import get_config, match_power
    side, squad = _squad(session, tour, team)
    if not squad:
        return None
    now = designated_captain(session, side)
    hurt = {int(r.roster_id): int(r.matches_remaining or 0) for r in injury_service.unavailable_for_team(session, tour, side.id)[1] if r.roster_id is not None}
    used = TD.is_enabled(session, tour.id)
    cfg = get_config(session) if used else None
    gives = bool(cfg and cfg["match_power_enabled"])
    power = match_power(cfg, tour.dynamics_strength) if gives else None
    sheet = team_sheet.saved(session, team.id).get(MAIN) if team_sheet.enabled(tour) else None
    named = set(sheet["xi"]) if sheet else None
    last = _last(session, team) if used else None
    players = []
    for p in squad:
        role = R.challenge_player_category(p)
        players.append(dict(id=p.id, name=p.name, role=role, rating=R.challenge_rating_or_none(p), hurt=hurt.get(p.id), playing=p.id in named if named is not None else None,
                            bonus=dressing_room.captain_bonus(TD.normalize_role(role), power) if gives else None))
    players.sort(key=lambda p: (bool(p["hurt"]), p["playing"] is False, -(p["rating"] or 0), p["name"]))
    # A new captain unsettles the team once, except when the old one is hurt.
    cost = -cfg["unity"]["captain_changed"] if last and last[0] not in hurt else 0
    return dict(team=team.id, captain=now.id if now else None, name=now.name if now else None, players=players, sheet=named is not None,
                last=last[0] if last else None, last_name=last[1] if last else None, cost=round(cost, 1) if cost > 0 else 0)


def words(board):
    """What is wrong with the captain now, or None."""
    now = next((p for p in board["players"] if p["id"] == board["captain"]), None)
    if now is None:
        return "No captain is set, so the players get no captain bonus."
    if now["hurt"]:
        return f"{now['name']} is injured, so there is no captain bonus. Choose another captain."
    if now["playing"] is False:
        return f"{now['name']} is not in your saved Playing XI. The captain gives a bonus only from the starting eleven."
    return None


def _announce(session, tour, team, player_id):
    """The new captain's card for the channel, drawn beside this so that the owner doesn't wait."""
    try:
        from services import player_art
        from services.s7 import link, players
        if tour.status in ("active", "paused") and link.enabled(tour) and player_art.index(session):
            threading.Thread(target=players.new_captain, args=(tour.id, team.id, player_id), daemon=True).start()
    except Exception:
        logger.exception("the captain could not be announced")


def choose(session, tour, team, player_id, *, only=None):
    """Make a player of the squad the captain. ``only``: the Telegram id that must still run the team as it is written."""
    import database
    from models import ChallengePlayer, ChallengeTeam
    from services.captain_broadcast_branding import designated_captain, player_revision, read_branding
    side, squad = _squad(session, tour, team)
    if not squad or tour.status == "completed":
        raise Refused("A captain can't be named in this tournament.")
    try:
        player_id = int(player_id)
    except (TypeError, ValueError):
        raise Refused("That could not be read. Open the page again.") from None
    now = designated_captain(session, side)
    teams, players = ChallengeTeam.__table__, ChallengePlayer.__table__
    with database.engine.begin() as db:
        _still_theirs(db, team.id, only)
        # The team first, then the player: another tab, the admin's page or a trade may be changing them.
        row = db.execute(teams.select().with_only_columns(teams.c.broadcast_branding_json).where(teams.c.id == side.id).with_for_update()).first()
        man = db.execute(players.select().where((players.c.id == player_id) & (players.c.team_id == side.id))).first()
        if row is None or man is None:
            raise Refused("That player is not in your squad.")
        data = read_branding(row)
        data["captain_id"], data["captain_revision"] = man.id, player_revision(man)
        db.execute(teams.update().where(teams.c.id == side.id).values(broadcast_branding_json=json.dumps(data, separators=(",", ":"), sort_keys=True)))
    if now is None or now.id != man.id:
        _announce(session, tour, team, man.id)
    return man.name


def find(session, tour, team, text):
    """The squad players a typed name can mean."""
    from services.stats_hub.book import norm
    wanted, squad = norm(text), _squad(session, tour, team)[1]
    same = [p for p in squad if norm(p.name) == wanted]
    return same or [p for p in squad if wanted and wanted in norm(p.name)]
