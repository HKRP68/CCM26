"""Cards about the players themselves, in their jerseys: one player (a captain, a
new signing), a whole squad, and the captains of every team."""

import logging
from html import escape

from services.s7 import brand as B, flat as F, kit, link

logger = logging.getLogger(__name__)
W, H = 1280, 800
HEAD, TILE, NAME, GAP, FOOT = 190, 268, 72, 12, 66
KINDS = {"captain": ("CAPTAIN", "👑", "{name} is the captain"), "signing": ("NEW SIGNING", "✍️", "{name} joins"),
         "preview": ("PREVIEW", "🖼", "{name},")}


def one(view):
    """``dict(who, name, role, rating, number, face, tag, foot)``."""
    who, slip = view["who"], 170
    image = B.night(W, H, 41).copy()
    B.shape(image, [(720, 0), (W, 0), (W, H), (720 - slip, H)], B.coat(who, W - 540, H, 31))
    B.bar(image, 700 - slip, 0, 714 - slip, H, B.WHITE, slip=slip)
    B.shape(image, [(470, H - 96), (W, H - 216), (W, H - 186)], B.PINK)
    B.mark(image, 40, 30, 122)
    B.crest(image, who, (W - 190, 24, W - 28, 186))
    if view["face"] is not None:
        B.place(image, view["face"], (500, 70, W + 10, H - FOOT), foot=True)
    B.strip(image, 40, 292, 92 + 25 * len(view["tag"]), 352, view["tag"], fill=B.PINK, ink=B.WHITE, size=48, pad=8)
    first, _, last = view["name"].rpartition(" ")
    if first:
        B.lean(image, 58, 436, first, "name", 72, B.STRIP, width=500)
    B.lean(image, 40, 552, last, "figure", 132, B.WHITE, width=500, floor=.4, texture=B.ice(560, 220, F.WHITE_ICE, cell=80, seed=4))
    B.lean(image, 34, 616, who.name.upper(), "name", 46, B.bright(who.colour, 150), width=480)
    bits = [view["role"].upper(), f"{view['rating']} OVR" if view["rating"] else "", f"NO. {view['number']}" if view["number"] is not None else ""]
    B.lean(image, 26, 672, "  ·  ".join(filter(None, bits)), "name", 40, B.SOFT, width=470)
    F.white(image, H - FOOT, FOOT, view["foot"])
    return image


def many(view):
    """``dict(title, under, foot, across, men)``; each man is ``dict(who, name, line, face, captain)``."""
    across, men = view["across"], view["men"]
    down = -(-len(men) // across)
    image = F.ground(HEAD + down * (TILE + GAP) + 6 + FOOT, 37)
    who = view.get("who")
    B.shape(image, [(0, 0), (W, 0), (W, HEAD - 14), (0, HEAD - 14)], B.coat(who, W, HEAD, 31) if who else B.ice(W, HEAD, (B.SKY, B.BLUE, (0, 66, 170), (4, 30, 110)), cell=130, seed=29))
    B.shape(image, [(0, HEAD - 14), (W * .5, HEAD - 14), (W * .48, HEAD - 6), (0, HEAD - 6)], B.PINK)
    ink, x = B.on(who.colour) if who else B.WHITE, 44
    if who:
        B.crest(image, who, (28, 10, 188, HEAD - 24))
        x = 216
    B.lean(image, x + 8, 104, view["title"], "figure", 92, ink, width=900 - x, floor=.45)
    B.lean(image, x - 4, 154, view["under"], "name", 42, ink, width=900 - x)
    B.mark(image, W - 40, 22, 128, anchor="r")
    wide = (W - 2 * 28 - (across - 1) * GAP) / across
    for n, p in enumerate(men):
        x0, y0 = 28 + (n % across) * (wide + GAP), HEAD + (n // across) * (TILE + GAP)
        side, edge = p["who"], y0 + TILE - NAME
        B.shape(image, [(x0, y0), (x0 + wide, y0), (x0 + wide, edge), (x0, edge)], B.coat(side, round(wide), TILE - NAME, 61 + n % 3))
        if p["face"] is not None:
            B.place(image, p["face"], (x0 + 6, y0 + 6, x0 + wide - 6, edge), foot=True, shade=False)
        else:
            B.crest(image, side, (x0 + 40, y0 + 14, x0 + wide - 40, edge - 14), shade=False)
        B.shape(image, [(x0, edge), (x0 + wide, edge), (x0 + wide, y0 + TILE), (x0, y0 + TILE)], side.deep if B.light(side.deep) < 90 else B.NAVY)
        B.shape(image, [(x0, edge), (x0 + wide, edge), (x0 + wide, edge + 5), (x0, edge + 5)], B.PINK if p.get("captain") else B.STRIP)
        B.lean(image, x0 + 14, edge + 40, p["name"], "name", 36, B.WHITE, width=wide - 28, floor=.5)
        B.lean(image, x0 + 10, edge + 64, p["line"], "name", 23, B.PINK if p.get("captain") else B.STRIP, width=wide - 28, floor=.5)
    F.white(image, image.height - FOOT, FOOT, view["foot"])
    return image


# ── From the tournament ──────────────────────────────────────────────

def _player(session, tour, who, p, captain=None, face=None):
    from services import shirts, xi_rules as R
    number = shirts.number(session, tour.id, who.name, p.source_player_id, p.name)
    role, rating = R.challenge_player_category(p), R.challenge_rating_or_none(p)
    lead = captain is not None and captain.id == p.id
    return dict(who=who, name=B.latin(p.name, "Player").upper(), role=role, rating=rating, number=number, captain=lead,
                line="  ·  ".join(filter(None, ("CAPTAIN" if lead else "", role.upper(), str(rating or "")))),
                face=face if face is not None else link.portrait(session, name=p.name, player_id=p.source_player_id, who=who, tournament_id=tour.id))


def _teams(session, tour):
    """``[(tournament team, franchise team, side, squad, captain)]``, the sides of the season only."""
    from models import ChallengePlayer, ChallengeTeam, TournamentTeam as T
    from services.captain_broadcast_branding import designated_captain
    out = []
    for team in session.query(T).filter(T.tournament_id == tour.id, T.challenge_team_id.isnot(None)).order_by(T.name):
        who, side = B.franchise(team.name), session.get(ChallengeTeam, team.challenge_team_id)
        if who and side:
            squad = session.query(ChallengePlayer).filter_by(team_id=side.id).order_by(ChallengePlayer.sort_order, ChallengePlayer.name).all()
            out.append((team, side, who, squad, designated_captain(session, side)))
    return out


def _made(draw):
    from services.tg_storage_service import local_assets_only
    with local_assets_only():
        return B.jpeg(draw())


def _where(tour):
    return B.latin(tour.name, "CMU Season 7")


def squad(session, tour, team_id):
    """A team's whole squad as ``(JPEG, words)``, or None."""
    row = next((r for r in _teams(session, tour) if r[0].id == team_id and r[3]), None)
    if row is None:
        return None
    team, _side, who, men, captain = row
    # The captain first, then as the squad list has them.
    men = sorted(men, key=lambda p: captain is None or p.id != captain.id)
    view = lambda: dict(who=who, title=who.name.upper(), under=f"SQUAD  ·  {len(men)} PLAYERS", foot=_where(tour), across=5,
                        men=[_player(session, tour, who, p, captain) for p in men])
    return _made(lambda: many(view())), f"👕 <b>{escape(team.name)}</b>\n{escape(tour.name)}"


def captains(session, tour):
    """Every captain in the team's jersey as ``(JPEG, words)``, or None."""
    rows = [r for r in _teams(session, tour) if r[4] is not None]
    if not rows:
        return None

    def view():
        men = [dict(_player(session, tour, who, captain), line=who.name.upper()) for _t, _s, who, _m, captain in rows]
        return dict(title="THE CAPTAINS", under=f"{len(men)} TEAMS, {len(men)} JERSEYS" if len(men) > 1 else "", foot=_where(tour), across=5, men=men)
    words = [f"👑 <b>The captains</b>", escape(tour.name), "", *(f"{escape(team.name)}: {escape(captain.name)}" for team, _s, _w, _m, captain in rows)]
    return _made(lambda: many(view())), "\n".join(words)


def card(session, tour, team, player, kind, face=None):
    """One player's card as ``(JPEG, words)``, or None where the season's design isn't worn. ``face``: a picture not chosen yet."""
    who = B.franchise(team.name)
    if not link.enabled(tour) or who is None:
        return None
    tag, mark, said = KINDS[kind]
    view = lambda: dict(_player(session, tour, who, player, face=face), tag=tag, foot=_where(tour))
    words = said.format(name=f"<b>{escape(player.name)}</b>") + (f" of {escape(team.name)}" if kind == "captain" else f" {escape(team.name)}")
    return _made(lambda: one(view())), f"{mark} {words}\n{escape(tour.name)}"


# ── To the channel ───────────────────────────────────────────────────

def post(session, tour, key, made):
    """Put a card in line for the tournament's channels; the main bot sends it. Returns how many places."""
    from services import tournament_channels as TC
    places = TC.result_channels(tour)
    if made is None or not places:
        return 0
    return len(TC.queue(session, tour, key, "players", made[1], made[0], parse_mode="HTML", destinations=places))


def new_captain(tour_id, team_id, player_id):
    """After an owner chose: tell the channel, once for each captain of a team. Never fails the choice."""
    from database import get_session
    from models import ChallengePlayer, Tournament, TournamentTeam
    from services import player_art
    session = get_session()
    try:
        tour, team, man = session.get(Tournament, tour_id), session.get(TournamentTeam, team_id), session.get(ChallengePlayer, player_id)
        if tour is None or team is None or man is None or tour.status not in ("active", "paused") or not link.enabled(tour) or not player_art.index(session):
            return 0
        sent = post(session, tour, f"captain:{team.id}:{man.id}", card(session, tour, team, man, "captain"))
        session.commit()
        return sent
    except Exception:
        session.rollback()
        logger.exception("the captain of team %s could not be announced", team_id)
        return 0
    finally:
        session.close()
