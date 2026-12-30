"""The Orange Cap and the Purple Cap: the leader, their figures, and who is chasing."""

from functools import lru_cache

from PIL import Image, ImageDraw

from services.s7 import brand as B, flat as F, link

W, EDGE = F.W, F.EDGE
HEAD, LEAD, FACTS, TITLES, ROW, FOOT = 200, 290, 132, 56, 96, 70
ORANGE, PURPLE = (255, 138, 28), (128, 58, 226)
CHASING = 4
#: right edges of the chasers' figures
AT = (708, 824, 948, 1096, 1246)


def _tones(colour):
    return (B.mix(colour, B.WHITE, .3), colour, colour, B.mix(colour, B.NAVY, .16), B.mix(colour, B.NAVY, .4))


@lru_cache(maxsize=8)
def _cap(colour, wide):
    """The cap itself, in flat facets like the season's mark."""
    over = 3
    unit = wide * over / 100
    art = Image.new("RGBA", (wide * over, int(74 * unit)), (0, 0, 0, 0))
    d = ImageDraw.Draw(art)
    tone = lambda light: (*(B.mix(colour, B.WHITE, light) if light >= 0 else B.mix(colour, B.NAVY, -light)), 255)
    piece = lambda points, light: d.polygon([(x * unit, y * unit) for x, y in points], fill=tone(light))
    crown = [(12, 52), (14, 34), (24, 17), (40, 8), (56, 9), (70, 20), (77, 36), (78, 52)]
    middle = (44, 34)
    for (a, b), light in zip(zip(crown, crown[1:]), (.12, .34, .62, .44, .16, -.1, -.28)):
        piece([a, b, middle], light)
    piece([crown[0], middle, crown[-1]], .02)
    piece([(40, 9), (43, 3), (51, 3), (55, 10)], .72)
    # The peak, out to the right, and its shadow side.
    piece([(12, 52), (78, 52), (98, 62), (92, 67), (60, 60), (12, 61)], .5)
    piece([(12, 61), (60, 60), (92, 67), (62, 68)], -.36)
    return art.resize((wide, int(74 * unit) // over), Image.Resampling.LANCZOS)


def _head(image, view):
    colour, cut, slip = view["colour"], 880, 60
    B.shape(image, [(0, 0), (W, 0), (W, HEAD), (0, HEAD)], B.NAVY)
    B.shape(image, [(0, 0), (cut + slip, 0), (cut, HEAD), (0, HEAD)], B.ice(cut + slip, HEAD, _tones(colour), cell=150, seed=23, rough=.24))
    B.bar(image, cut + 4, 0, cut + 13, HEAD, B.WHITE, slip=slip)
    ink = B.on(colour)
    # White lifts the cap off its own colour.
    B.bar(image, 26, 26, 218, HEAD - 26, B.WHITE, slip=34)
    art = _cap(colour, 166)
    B.place(image, art, (48, 34, 222, HEAD - 34), shade=False)
    B.lean(image, 274, 112, view["title"], "figure", 104, ink, width=600)
    B.lean(image, 262, 164, view["where"], "name", 42, ink, width=590)
    B.mark(image, 1100, 18, 104, anchor="m")
    B.lean(image, 1082, 176, view["what"], "figure", 50, B.bright(colour, 150), anchor="m", width=330)


def _leader(image, y, view):
    p, colour = view["rows"][0], view["colour"]
    who = p["who"]
    cut, slip = 880, 87
    B.shape(image, [(0, y), (W, y), (W, y + LEAD), (0, y + LEAD)], B.coat(who, W, LEAD, 31))
    B.shape(image, [(cut + slip, y), (W, y), (W, y + LEAD), (cut, y + LEAD)], B.NAVY)
    B.bar(image, cut - 9, y, cut, y + LEAD, B.WHITE, slip=slip)
    if view["face"] is not None:
        B.place(image, view["face"], (16, y + 10, 306, y + LEAD), foot=True)
    else:
        B.crest(image, who, (22, y + 20, 300, y + LEAD - 20))
    ink = B.on(who.colour)
    B.strip(image, 344, y + 26, 486, y + 68, "LEADER", fill=view["colour"] if B.apart_enough(colour, who.colour) else B.WHITE, ink=B.on(colour) if B.apart_enough(colour, who.colour) else B.NAVY, size=34, pad=10)
    first, _, last = p["name"].upper().rpartition(" ")
    if first:
        B.lean(image, 346, y + 124, first, "name", 54, ink, width=560)
    B.lean(image, 330, y + 206, last, "figure", 96, ink, width=560, floor=.42)
    B.lean(image, 324, y + 256, who.name.upper(), "name", 42, ink, width=540)
    B.lean(image, W - 42, y + 196, view["value"](p), "figure", 214, B.WHITE, anchor="r", width=300, texture=B.ice(320, 260, F.WHITE_ICE, cell=80, seed=4))
    B.lean(image, W - 54, y + 256, view["unit"], "figure", 54, B.bright(colour, 150), anchor="r", width=290)


def _facts(image, y, view):
    names, values, step = view["heads"][:4], view["rows"][0]["cells"], (W - 40) / 4
    for i, (name, value) in enumerate(zip(names, values)):
        x = 14 + i * step
        B.bar(image, x, y + 12, x + step - 12, y + FACTS - 4, F.PLATE, slip=24)
        B.bar(image, x, y + 12, x + 9, y + FACTS - 4, view["colour"], slip=24)
        B.lean(image, x + step / 2 + 14, y + 48, name, "name", 34, B.STRIP, anchor="m", width=step - 50)
        B.lean(image, x + step / 2 + 4, y + 108, value, "figure", 62, B.WHITE, anchor="m", width=step - 60)


def _chasers(image, y, view):
    B.strip(image, 14, y, W - 26, y + TITLES - 8, "", fill=B.STRIP)
    B.lean(image, 46, y + 37, "CHASING", "figure", 38, B.NAVY)
    for x, name in zip(AT, view["heads"]):
        B.lean(image, x, y + 36, name, "name", 32, B.NAVY, anchor="r")
    y += TITLES
    for n, p in enumerate(view["rows"][1:]):
        top, bottom, who, slip = y + n * ROW, y + (n + 1) * ROW - 7, p["who"], 18
        B.bar(image, 14, top, W - 32, bottom, B.FROST if n % 2 == 0 else (218, 233, 250), slip=slip)
        B.bar(image, 14, top, 84, bottom, B.NAVY, slip=slip)
        B.lean(image, 58, top + 61, n + 2, "figure", 50, B.WHITE, anchor="m")
        B.bar(image, 84, top, 208, bottom, B.coat(who, 150, ROW, 77), slip=slip)
        B.crest(image, who, (100, top + 3, 212, bottom - 3), shade=False)
        room = AT[0] - 236 - 96
        B.write(image, 236, top + 45, p["name"].upper(), "name", 46, B.NAVY, width=room)
        B.write(image, 236, top + 76, who.name, "text", 28, (66, 92, 138), width=room)
        for x, value in zip(AT, p["cells"]):
            B.lean(image, x, top + 60, value, "figure", 42, (40, 66, 116), anchor="r", width=122)
        B.lean(image, AT[-1] - 8, top + 65, view["value"](p), "figure", 62, B.BLUE, anchor="r", width=110)


def draw(view):
    behind = len(view["rows"]) - 1
    image = F.ground(HEAD + LEAD + FACTS + 10 + (TITLES + ROW * behind if behind else 0) + 4 + FOOT)
    _head(image, view)
    _leader(image, HEAD, view)
    _facts(image, HEAD + LEAD, view)
    if behind:
        _chasers(image, HEAD + LEAD + FACTS + 10, view)
    B.media_foot(image, image.height - FOOT, FOOT)
    return image


# ── The figures ──────────────────────────────────────────────────────

ONE = lambda top, bottom, factor=1, digits=1: f"{top * factor / bottom:.{digits}f}" if bottom else "–"


def _batting(r):
    return (r.matches or 0, f"{r.highest_score or 0}{'*' if r.highest_score_not_out else ''}", ONE(r.bat_runs, r.bat_outs), ONE(r.bat_runs, r.bat_balls, 100))


def _bowling(r):
    best = f"{r.best_bowl_wickets}/{r.best_bowl_runs}" if (r.best_bowl_runs if r.best_bowl_runs is not None else -1) >= 0 else "–"
    return r.matches or 0, best, ONE(r.bowl_runs, r.bowl_balls, 6, 2), ONE(r.bowl_runs, r.bowl_wickets)


#: key -> title, what it is for, colour, deciding figure, unit, headings, the other figures
CAPS = {
    "orange": ("ORANGE CAP", "MOST RUNS", ORANGE, "bat_runs", "RUNS", ("MATCHES", "BEST", "AVERAGE", "STRIKE RATE", "RUNS"), _batting),
    "purple": ("PURPLE CAP", "MOST WICKETS", PURPLE, "bowl_wickets", "WICKETS", ("MATCHES", "BEST", "ECONOMY", "AVERAGE", "WICKETS"), _bowling),
}


def standing(session, tournament_id):
    """``{cap: rows}``: the leader and the chasers, in the order the season's awards use."""
    from models import TournamentPlayerStats as P
    order = {"orange": (P.bat_runs, P.bat_sixes.desc()), "purple": (P.bowl_wickets, P.bowl_runs)}
    found = {cap: session.query(P).filter(P.tournament_id == tournament_id, figure > 0).order_by(figure.desc(), then, P.id).limit(1 + CHASING).all()
             for cap, (figure, then) in order.items()}
    return {cap: rows for cap, rows in found.items() if rows}


def view_of(session, tour, cap, rows, *, when=""):
    title, what, colour, figure, unit, heads, others = CAPS[cap]
    side = lru_cache(maxsize=None)(lambda name: link.side(session, name, tournament_id=tour.id) if name else B.side("Team"))
    best = rows[0]
    return dict(title=title, what=what, colour=colour, heads=heads, unit=unit if getattr(best, figure) != 1 else unit[:-1], value=lambda p: p["figure"],
                face=link.portrait(session, player_id=best.player_id, name=best.name, who=side(best.team_name), tournament_id=tour.id),
                where="  ·  ".join(filter(None, (B.latin(tour.name, "CMU Season 7"), when))).upper(),
                rows=[dict(name=B.latin(r.name, "Player"), who=side(r.team_name), figure=getattr(r, figure), cells=others(r)) for r in rows])
