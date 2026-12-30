"""The Playing XI card, posted after the toss: both elevens in batting order and
the five players each side may bring on as its Impact Player.

Every tournament with team sheets gets it; the season's mark is only on the ones
that wear the season's design.
"""

from services.s7 import brand as B, flat as F, link
from services.s7.matchday import _head

W, EDGE = F.W, F.EDGE
HEAD, TOSS, PLAIN, TITLE, SHORT, FOOT = 408, 74, 66, 62, 58, 66
TALL, SMALL = 84, 70                # the rows when the players are drawn
ROLES = {"Batsman": "BAT", "Wicket Keeper": "WK", "All-rounder": "AR", "Bowler": "BOWL"}
INK, FAINT = B.NAVY, (62, 90, 142)
def _man(image, x0, x1, y, tall, side, p, number=None):
    """One player: place in the order, name, marks, role and overall."""
    slip, lit = 14, number is not None
    B.bar(image, x0, y, x1, y + tall - 7, B.FROST if lit and number % 2 else (218, 233, 250) if lit else F.PLATE, slip=slip)
    B.bar(image, x0, y, x0 + (62 if lit else 12), y + tall - 7, side.colour if lit else B.bright(side.colour, 90), slip=slip)
    base = y + tall * .66
    if lit:
        B.lean(image, x0 + 38, base + 1, number, "figure", 42, B.on(side.colour), anchor="m")
    seen = p.get("face") is not None
    if seen:
        room = tall * 1.1
        left = x0 + (62 if lit else 12)
        B.bar(image, left, y, left + room, y + tall - 7, B.coat(side, 120, tall, 77), slip=slip)
        B.place(image, p["face"], (left + 5, y - 2, left + room + 9, y + tall - 7), foot=True, shade=False)
    ink, faint = (INK, FAINT) if lit else (B.WHITE, B.SOFT)
    end = x1 - 12
    if p["rating"]:
        B.lean(image, end, base, p["rating"], "figure", 40 if lit else 36, ink, anchor="r", width=54)
    B.lean(image, end - 58, base - 2, ROLES.get(p["role"], p["role"][:4].upper()), "name", 28, faint, anchor="r", width=62)
    skip = (84 if lit else 36) + (round(tall * 1.1) if seen else 0)
    at, room = x0 + skip, end - 134 - x0 - skip
    marks = (52 if p["captain"] else 0) + (36 if p["overseas"] else 0)
    used = B.write(image, at, base, p["name"].upper(), "name", 44 if lit else 39, ink, width=room - marks, floor=.5)
    at += used + 12
    if p["captain"]:
        B.bar(image, at, y + tall / 2 - 19, at + 38, y + tall / 2 + 12, B.PINK, slip=7)
        B.lean(image, at + 20, base - 2, "C", "figure", 31, B.WHITE, anchor="m")
        at += 50
    if p["overseas"]:
        B.plane(image, at + 13, y + (tall - 7) / 2, 27, B.BLUE if lit else B.STRIP)


def draw(view):
    a, b = B.apart(view["a"], view["b"])
    most = max(len(o) for o in view["impact"])
    rows = max(len(x) for x in view["xi"])
    drawn = any(p.get("face") is not None for men in (*view["xi"], *view["impact"]) for p in men)
    ROW, OPTION = (TALL, SMALL) if drawn else (PLAIN, SHORT)
    image = F.ground(HEAD + TOSS + 10 + rows * ROW + (TITLE + most * OPTION if most else 0) + 8 + FOOT)
    _head(image, a, b, HEAD, 84)
    middle = W / 2
    if view["mark"]:
        B.mark(image, middle + 34, 14, 84, anchor="m")
    else:
        B.lean(image, middle + 30, 74, view["tournament"], "name", 40, B.STRIP, anchor="m", width=290, floor=.4)
    B.lean(image, middle + 16, 186, "PLAYING", "figure", 84, B.WHITE, anchor="m", width=300)
    B.lean(image, middle - 6, 326, "XI", "figure", 156, B.WHITE, anchor="m", texture=B.ice(200, 200, F.WHITE_ICE, cell=60, seed=4))
    B.lean(image, middle - 24, 382, view["match"], "name", 40, B.STRIP, anchor="m", width=280)
    B.strip(image, -40, HEAD, W + 40, HEAD + TOSS, "", fill=B.STRIP)
    B.lean(image, middle, HEAD + 53, view["toss"], "figure", 46, B.NAVY, anchor="m", width=W - 80)
    top = HEAD + TOSS + 12
    half = ((EDGE - 6, middle - 14), (middle + 2, W - EDGE - 6))
    for side, (x0, x1), men in zip((a, b), half, view["xi"]):
        for n, p in enumerate(men):
            _man(image, x0, x1, top + n * ROW, ROW, side, p, n + 1)
    y = top + rows * ROW
    if most:
        B.strip(image, EDGE - 6, y + 2, W - EDGE - 6, y + TITLE - 8, "", fill=B.PINK)
        B.lean(image, middle, y + 41, "IMPACT PLAYER: ONE OF THESE FIVE" if most == 5 else "IMPACT PLAYER: ONE OF THESE", "figure", 38, B.WHITE, anchor="m")
        y += TITLE
        for side, (x0, x1), men in zip((a, b), half, view["impact"]):
            for n, p in enumerate(men):
                _man(image, x0, x1, y + n * OPTION, OPTION, side, p)
        y += most * OPTION
    F.white(image, y + 6, FOOT, view["foot"])
    return image


def man(p, captain=None):
    """A squad player as the card takes them."""
    from services import xi_rules as R
    rating = R.challenge_rating_or_none(p)
    return dict(name=B.name(p.name, "Player"), id=p.id, pid=getattr(p, "source_player_id", None), role=R.challenge_player_category(p), rating=rating, overseas=R.challenge_is_overseas(p),
                captain=captain is not None and p.id == captain)


def view_of(session, tour, sides, *, toss, match="", venue="", pitch=""):
    """``sides``: the one batting first and the other, each ``(tournament team, xi, impact)``."""
    from models import ChallengeTeam
    from services import player_art
    from services.captain_broadcast_branding import designated_captain
    captains = [designated_captain(session, session.get(ChallengeTeam, team.challenge_team_id)) for team, _xi, _impact in sides]
    leads = [c.id if c else None for c in captains]
    who = [link.side(session, team.name, tournament_team_id=team.id, tournament_id=tour.id) for team, _xi, _impact in sides]
    def dressed(p, lead, side):
        p = man(p, lead)
        # Drawn players only: on a card with photos some would stand out.
        return dict(p, face=link.portrait(session, name=p["name"], player_id=p["pid"], who=side, tournament_id=tour.id, close=True) if drawn and side.key else None)
    drawn = link.enabled(tour) and bool(player_art.index(session))
    where = [B.latin(tour.name), B.latin(venue or ""), f"{B.latin(pitch)} pitch" if pitch else ""]
    return dict(a=who[0], b=who[1], mark=link.enabled(tour), tournament=B.latin(tour.name, "Tournament").upper(), match=match, toss=B.latin(toss).upper(),
                xi=[[dressed(p, lead, side) for p in xi] for (_t, xi, _i), lead, side in zip(sides, leads, who)],
                impact=[[dressed(p, lead, side) for p in impact] for (_t, _x, impact), lead, side in zip(sides, leads, who)],
                foot="  ·  ".join(filter(None, where)))
