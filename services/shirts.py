"""The number on every player's shirt.

The owner chooses numbers in Stats HQ, the rest are filled in. A chosen number
is kept with the franchise, where its captain is (``broadcast_branding_json``),
so it is free again when the player leaves.
"""
import json
import threading
import time

from services.team_sheet import Refused, _still_theirs

LEAST, MOST, KEEP = 1, 99, 30
_lock, _held = threading.Lock(), {}


def _given(data, squad):
    """``{player id: number}`` the owner chose, for those still in the squad."""
    kept, here = data.get("shirts"), {p.id for p in squad}
    out = {}
    for key, number in sorted((kept if isinstance(kept, dict) else {}).items()):
        if str(key).isdigit() and int(key) in here and isinstance(number, int) and LEAST <= number <= MOST and number not in out.values():
            out[int(key)] = number
    return out


def numbers(side, squad):
    """``{player id: number}`` for everybody: no two alike, and the same every time."""
    from services.captain_broadcast_branding import read_branding
    out = _given(read_branding(side), squad)
    taken = set(out.values())
    # Those who joined last are last, so a newcomer never takes someone's number.
    for p in sorted(squad, key=lambda p: p.id):
        if p.id in out:
            continue
        number = (p.source_player_id or p.id) * 37 % MOST + 1
        for _ in range(MOST):
            if number not in taken:
                out[p.id] = number
                taken.add(number)
                break
            number = number % MOST + 1
    return out


def forget():
    with _lock:
        _held.clear()


def of_team(session, tournament_id, name):
    """``{player id or plain name: number}`` of a side of this tournament, remembered for a short time."""
    from models import ChallengePlayer, ChallengeTeam, TournamentTeam as T
    from services.player_art import plain
    key, now = (str(session.get_bind().url), int(tournament_id), plain(name)), time.monotonic()
    held = _held.get(key)
    if held and held[0] > now:
        return held[1]
    team = next((t for t in session.query(T).filter(T.tournament_id == int(tournament_id), T.challenge_team_id.isnot(None)) if plain(t.name) == key[2]), None)
    side, out = session.get(ChallengeTeam, team.challenge_team_id) if team else None, {}
    if side is not None:
        squad = session.query(ChallengePlayer).filter_by(team_id=side.id).all()
        given = numbers(side, squad)
        for p in squad:
            out[plain(p.name)] = given.get(p.id)
            if p.source_player_id:
                out[p.source_player_id] = given.get(p.id)
    with _lock:
        if len(_held) > 200:
            _held.clear()
        _held[key] = (now + KEEP, out)
    return out


def number(session, tournament_id, team, player_id=None, name=None):
    """One player's number in this side, or None."""
    from services.player_art import plain
    if not (tournament_id and team):
        return None
    found = of_team(session, tournament_id, team)
    return found.get(player_id) or found.get(plain(name))


# ── The owner's page ─────────────────────────────────────────────────

def on(session, tour):
    """Whether this tournament has jerseys to number."""
    from services import player_art
    from services.s7 import link
    return link.enabled(tour) and bool(player_art.index(session))


def board(session, tour, team):
    """Everything the page needs, or None where there are no jerseys."""
    from services import own_pictures, player_art, xi_rules as R
    from services.captain_broadcast_branding import read_branding
    from services.s7 import brand
    from services.team_captain import _squad
    if not on(session, tour) or not brand.franchise(team.name):
        return None
    side, squad = _squad(session, tour, team)
    if not squad:
        return None
    given, chosen, art = numbers(side, squad), _given(read_branding(side), squad), player_art.index(session)
    own = own_pictures.states(session, side.id, squad)
    return dict(team=team.id, least=LEAST, most=MOST, players=sorted(
        (dict(id=p.id, name=p.name, role=R.challenge_player_category(p), number=given.get(p.id), chosen=p.id in chosen,
              pid=p.source_player_id, face=art.find(p.source_player_id, p.name) is not None or p.source_player_id in art.own_ids, own=own.get(p.id)) for p in squad), key=lambda p: p["number"] or 0))


def choose(session, tour, team, player_id, wanted, *, only=None):
    """Give a player a number. Whoever only had it by chance gets another one."""
    import database
    from models import ChallengePlayer, ChallengeTeam
    from services.captain_broadcast_branding import read_branding
    from services.team_captain import _squad
    side, squad = _squad(session, tour, team)
    if not squad or tour.status == "completed":
        raise Refused("Shirt numbers can't be changed in this tournament.")
    try:
        player_id, wanted = int(player_id), int(wanted)
    except (TypeError, ValueError):
        raise Refused(f"Give a number from {LEAST} to {MOST}.") from None
    if not LEAST <= wanted <= MOST:
        raise Refused(f"Give a number from {LEAST} to {MOST}.")
    teams, players = ChallengeTeam.__table__, ChallengePlayer.__table__
    with database.engine.begin() as db:
        _still_theirs(db, team.id, only)
        row = db.execute(teams.select().with_only_columns(teams.c.broadcast_branding_json).where(teams.c.id == side.id).with_for_update()).first()
        men = db.execute(players.select().where(players.c.team_id == side.id)).all()
        man = next((m for m in men if m.id == player_id), None)
        if row is None or man is None:
            raise Refused("That player is not in your squad.")
        data = read_branding(row)
        given = _given(data, men)
        holder = next((m for m in men if m.id != man.id and given.get(m.id) == wanted), None)
        if holder is not None:
            raise Refused(f"{holder.name} wears {wanted}. Give {holder.name} another number first.")
        data["shirts"] = {str(k): v for k, v in {**given, man.id: wanted}.items()}
        db.execute(teams.update().where(teams.c.id == side.id).values(broadcast_branding_json=json.dumps(data, separators=(",", ":"), sort_keys=True)))
    forget()
    return man.name
