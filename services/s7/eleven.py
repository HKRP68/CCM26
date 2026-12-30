"""Team of the Day: the best eleven players of a match day, the captain on top.

``services.team_of_day`` picks them; this draws them for a tournament that wears
the season's design.
"""
import logging

from services.s7 import brand as B, flat as F, link

logger = logging.getLogger(__name__)
W, EDGE = F.W, F.EDGE
HEAD, LEAD, ROW, FOOT = 236, 312, 92, 70
ROLES = {"bat": ("BAT", (0, 112, 214)), "wk": ("WK", (0, 148, 136)), "ar": ("AR", (128, 58, 226)), "bowl": ("BOWL", (214, 34, 110))}


def _head(image, view):
    B.shape(image, [(0, 0), (900, 0), (860, 166), (0, 166)], B.ice(900, 166, (B.SKY, B.BLUE, (0, 66, 170), (4, 30, 110)), cell=120, seed=29))
    B.bar(image, 860, 0, 872, 166, B.WHITE, slip=40)
    B.lean(image, 40, 134, "TEAM OF THE DAY", "figure", 128, B.WHITE, width=790, texture=B.ice(800, 200, F.WHITE_ICE, cell=70, seed=4))
    B.mark(image, W - 50, 12, 142, anchor="r")
    B.shape(image, [(0, 166), (W, 166), (W, 222), (0, 222)], B.STRIP)
    B.shape(image, [(0, 222), (W * .46, 222), (W * .44, 228), (0, 228)], B.PINK)
    B.lean(image, 38, 210, view["day"], "figure", 44, B.NAVY, width=420)
    B.lean(image, W - 40, 210, view["said"], "figure", 44, B.NAVY, anchor="r", width=760)


def _captain(image, y, p):
    """The day's best player, large, in the ice of the team."""
    who, cut, slip = p["who"], 900, 94
    B.shape(image, [(0, y), (W, y), (W, y + LEAD), (0, y + LEAD)], B.coat(who, W, LEAD, 31))
    B.shape(image, [(cut + slip, y), (W, y), (W, y + LEAD), (cut, y + LEAD)], B.NAVY)
    B.bar(image, cut - 9, y, cut, y + LEAD, B.WHITE, slip=slip)
    if p["face"] is not None:
        B.place(image, p["face"], (16, y + 10, 326, y + LEAD), foot=True)
    else:
        B.crest(image, who, (24, y + 20, 316, y + LEAD - 20))
    ink = B.on(who.colour)
    B.strip(image, 366, y + 30, 620, y + 74, "CAPTAIN", fill=B.PINK, ink=B.WHITE, size=36, pad=10)
    first, _, last = p["name"].rpartition(" ")
    if first:
        B.lean(image, 366, y + 132, first, "name", 54, ink, width=540)
    B.lean(image, 350, y + 216, last, "figure", 98, ink, width=540, floor=.42)
    B.lean(image, 344, y + 272, who.name.upper(), "name", 42, ink, width=520)
    B.lean(image, W - 42, y + 150, p["points"], "figure", 150, B.WHITE, anchor="r", width=280, texture=B.ice(320, 220, F.WHITE_ICE, cell=80, seed=4))
    B.lean(image, W - 52, y + 196, "POINTS", "name", 40, B.STRIP, anchor="r")
    for n, words in enumerate(p["line"][:2]):
        B.lean(image, W - 60 - 14 * n, y + 246 + 44 * n, words, "figure", 44, B.WHITE, anchor="r", width=290)


def _player(image, y, p, n):
    who, bottom, slip = p["who"], y + ROW - 8, 20
    B.bar(image, EDGE - 4, y, W - 40, bottom, B.FROST if n % 2 == 0 else (218, 233, 250), slip=slip)
    word, colour = ROLES[p["role"]]
    B.bar(image, EDGE - 4, y, 128, bottom, colour, slip=slip)
    B.lean(image, 80, y + 57, word, "figure", 38, B.WHITE, anchor="m", width=82)
    B.bar(image, 128, y, 262, bottom, B.coat(who, 160, ROW, 77), slip=slip)
    if p["face"] is not None:
        B.place(image, p["face"], (142, y + 2, 262, bottom), foot=True, shade=False)
    else:
        B.crest(image, who, (146, y + 4, 260, bottom - 4), shade=False)
    B.lean(image, W - 76, y + 60, p["points"], "figure", 56, B.BLUE, anchor="r", width=100)
    used = B.lean(image, W - 196, y + 58, "  &  ".join(p["line"]), "figure", 42, (40, 66, 116), anchor="r", width=370, floor=.5)
    room = W - 196 - used - 24 - 292
    B.write(image, 292, y + 45, p["name"], "name", 46, B.NAVY, width=room, floor=.5)
    B.write(image, 292, y + 75, who.name, "text", 27, (66, 92, 138), width=room)


def draw(view):
    image = F.ground(HEAD + LEAD + 14 + ROW * len(view["men"]) + 8 + FOOT, 37)
    _head(image, view)
    _captain(image, HEAD, view["captain"])
    for n, p in enumerate(view["men"]):
        _player(image, HEAD + LEAD + 14 + n * ROW, p, n)
    B.media_foot(image, image.height - FOOT, FOOT)
    return image


def view_of(session, tour, day, xi):
    sides = {}

    def side(name):
        if name not in sides:
            sides[name] = link.side(session, name, tournament_id=tour.id) if name else B.side("Team")
        return sides[name]
    men = [dict(name=B.latin(c.row.name, "Player").upper(), who=side(c.row.team_name), role=c.role, points=str(round(c.row.points)), line=list(c.row.bits), captain=c.captain,
                face=link.portrait(session, player_id=c.player.id if c.player is not None else None, name=c.row.name, who=side(c.row.team_name), tournament_id=tour.id, close=not c.captain)) for c in xi]
    return dict(day=f"DAY {day.day_no}", said=B.latin(tour.name, "CMU Season 7").upper(), captain=next(p for p in men if p["captain"]), men=[p for p in men if not p["captain"]])


def picture(session, tour, day, xi):
    """JPEG bytes, or None when the plain card should be used."""
    if not link.enabled(tour):
        return None
    try:
        from services.tg_storage_service import local_assets_only
        with local_assets_only():
            return B.jpeg(draw(view_of(session, tour, day, xi)))
    except Exception:
        logger.exception("S7 Team of the Day failed for tournament %s", tour.id)
        return None
