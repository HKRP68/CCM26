"""The card of a rivalry match: how the two stand over all seasons, and whom to watch out for.

``services.rivals`` has the figures; this draws them for a tournament that wears
the season's design.
"""
import logging

from services.s7 import brand as B, flat as F, link
from services.s7.matchday import _head

logger = logging.getLogger(__name__)
W, EDGE = F.W, F.EDGE
HEAD, LEAD, TITLE, ROW, DUEL, FOOT = 470, 168, 60, 104, 74, 74
FIRE = (255, 92, 36)
KINDS = {"bat": ("BAT", (0, 112, 214)), "bowl": ("BOWL", (214, 34, 110))}


def _standing(image, y, view, a, b):
    """The wins of each, and the last five meetings between them."""
    B.bar(image, EDGE - 4, y + 6, W - 46, y + LEAD - 6, F.PLATE, slip=34)
    B.bar(image, W / 2 - 236, y + 6, W / 2 + 204, y + LEAD - 6, B.FROST, slip=34)
    for value, x, anchor in ((view["won"][0], 100, "l"), (view["won"][1], W - 110, "r")):
        used = B.lean(image, x, y + 122, value, "figure", 130, B.WHITE, anchor=anchor)
        B.lean(image, x + (used + 26 if anchor == "l" else -used - 26), y + 116, "WIN" if value == 1 else "WINS", "name", 46, B.STRIP, anchor=anchor)
    B.lean(image, W / 2 - 6, y + 62, view["lead"], "figure", 48, B.NAVY, anchor="m", width=390, floor=.4)
    if view["form"]:
        step, at = 62, W / 2 - 31 * len(view["form"]) - 18
        for side in view["form"]:       # the newest last, in the colours of the winner
            colour = (150, 176, 214) if side is None else (a, b)[side].colour
            B.bar(image, at, y + 82, at + step - 8, y + 138, B.NAVY, slip=12)
            B.bar(image, at + 3, y + 85, at + step - 11, y + 135, colour, slip=11)
            B.lean(image, at + step / 2 + 1, y + 124, "-" if side is None else (a, b)[side].name[:1].upper(), "figure", 40, B.on(colour), anchor="m", width=36)
            at += step
    else:
        B.lean(image, W / 2 - 16, y + 122, "NOBODY LEADS YET", "name", 40, B.BLUE, anchor="m", width=370)


def _title(image, y, words, right=""):
    B.strip(image, EDGE, y, W - EDGE - 14, y + 50, "", fill=B.STRIP)
    B.lean(image, EDGE + 34, y + 38, words, "figure", 40, B.NAVY, width=700)
    if right:
        B.lean(image, W - EDGE - 40, y + 37, right, "name", 32, B.NAVY, anchor="r", width=420)
    return y + TITLE


def _man(image, y, p, who, n):
    bottom, slip = y + ROW - 8, 22
    B.bar(image, EDGE - 4, y, W - 40, bottom, B.FROST if n % 2 == 0 else (218, 233, 250), slip=slip)
    B.bar(image, EDGE - 4, y, 186, bottom, B.coat(who, 200, ROW, 77), slip=slip)
    if p["face"] is not None:
        B.place(image, p["face"], (40, y + 2, 186, bottom), foot=True, shade=False)
    else:
        B.crest(image, who, (46, y + 5, 180, bottom - 5), shade=False)
    word, colour = KINDS[p["kind"]]
    B.bar(image, 206, y + 16, 296, y + 52, colour, slip=8)
    B.lean(image, 251, y + 44, word, "figure", 30, B.WHITE, anchor="m", width=74)
    B.lean(image, 200, bottom - 13, p["against"], "name", 30, B.BLUE, width=300)
    B.write(image, 318, y + 48, p["name"], "name", 48, B.NAVY, width=390, floor=.5)
    B.lean(image, W - 66, y + 47, p["line"], "figure", 46, B.NAVY, anchor="r", width=500, floor=.45)
    B.lean(image, W - 80, bottom - 13, p["more"], "name", 34, (40, 66, 116), anchor="r", width=560)


def _battle(image, y, d):
    """The batter in the ice of the one team, the bowler in the other's."""
    bottom, slip = y + DUEL - 8, 16
    B.bar(image, EDGE - 4, y, W - 40, bottom, F.PLATE, slip=slip)
    B.bar(image, EDGE - 4, y, 378, bottom, B.coat(d["one"], 420, DUEL, 41), slip=slip)
    B.bar(image, 440, y, 800, bottom, B.coat(d["two"], 420, DUEL, 43, turn=-1), slip=slip)
    B.lean(image, 44, y + 47, d["bat"], "name", 42, B.on(d["one"].colour), width=312, floor=.45)
    B.lean(image, 410, y + 48, "V", "figure", 44, B.WHITE, anchor="m")
    B.lean(image, 460, y + 47, d["bowl"], "name", 42, B.on(d["two"].colour), width=316, floor=.45)
    B.lean(image, W - 66, y + 47, d["line"], "name", 38, B.WHITE, anchor="r", width=380, floor=.5)


def draw(view):
    a, b = B.apart(view["a"], view["b"])
    height = HEAD + 6 + LEAD + 8 + sum(TITLE + ROW * len(rows) + 8 for rows in view["watch"] if rows) + (TITLE + DUEL * len(view["battles"]) + 8 if view["battles"] else 0) + FOOT
    image = F.ground(height, 43)
    _head(image, a, b, HEAD, 96)
    middle = W / 2
    B.mark(image, middle + 38, 16, 92, anchor="m")
    B.lean(image, middle + 18, 184, "RIVALRY", "figure", 86, FIRE, anchor="m", width=300)
    B.lean(image, middle + 10, 226, view["match"], "name", 40, B.STRIP, anchor="m", width=290)
    B.lean(image, middle - 14, 388, "V", "figure", 190, B.WHITE, anchor="m", texture=B.ice(200, 240, F.WHITE_ICE, cell=60, seed=4))
    B.lean(image, middle - 36, 444, view["met"], "name", 38, B.WHITE, anchor="m", width=250)
    y = HEAD + 6
    _standing(image, y, view, a, b)
    y += LEAD + 8
    for who, rows in zip((a, b), view["watch"]):
        if rows:
            y = _title(image, y, f"WATCH OUT: {who.name.upper()}")
            for n, p in enumerate(rows):
                _man(image, y, p, who, n)
                y += ROW
            y += 8
    if view["battles"]:
        y = _title(image, y, "KEY BATTLES", "BALL BY BALL, ALL SEASONS")
        for d in view["battles"]:
            _battle(image, y, dict(d, one=(a, b)[d["side"]], two=(b, a)[d["side"]]))
            y += DUEL
        y += 8
    F.white(image, height - FOOT, FOOT, view["foot"])
    return image


def view_of(session, tour, fixture, a, b, found):
    from services import rivals as R
    up = lambda text: B.latin(text).upper()
    side = lambda t: link.side(session, t.name, tournament_team_id=t.id, tournament_id=tour.id)
    man = lambda r, own, foe: dict(name=B.latin(r["name"], "Player").upper(), kind=r["kind"], line=up(r["line"]), more=up(", ".join(r["more"])), against=up(R.against(r, foe)),
                              face=link.portrait(session, player_id=r["pid"], name=r["name"], who=own, tournament_id=tour.id, close=True))
    one, two = side(a), side(b)
    return dict(a=one, b=two, match="PLAYOFFS" if R.PLAYOFF(fixture.stage) else f"MATCH {fixture.match_no}", met=f"{R.many(found['met'], 'MATCH', 'MATCHES')} BEFORE" if found["met"] else "FIRST MEETING",
                lead=up(found["lead"]), won=(found["won"][a.id], found["won"][b.id]), form=[None if i is None else (a.id, b.id).index(i) for i in found["form"]][::-1],
                watch=([man(r, one, b) for r in found["watch"][a.id]], [man(r, two, a) for r in found["watch"][b.id]]),
                battles=[dict(side=(a.id, b.id).index(d["team"]), bat=up(d["bat"]), bowl=up(d["bowl"]), line=up(d["line"])) for d in found["battles"]],
                foot="  ·  ".join(filter(None, (B.latin(tour.name), B.latin(fixture.venue or ""), "Bigger crowd, extra fans for the winner"))))


def picture(session, tour, fixture, a, b, found):
    """JPEG bytes, or None: then only the words are posted."""
    if not link.enabled(tour):
        return None
    try:
        from services.tg_storage_service import local_assets_only
        with local_assets_only():
            return B.jpeg(draw(view_of(session, tour, fixture, a, b, found)))
    except Exception:
        logger.exception("S7 rivalry card failed for match %s", fixture.id)
        return None
