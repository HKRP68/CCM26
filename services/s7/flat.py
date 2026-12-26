"""What the Season 7 cards share: flat ice, leaning panels, white lettering on navy."""

from functools import lru_cache

from PIL import Image, ImageDraw

from services.cipl_card_image import _overs as overs_of
from services.s7 import brand as B

W, EDGE = 1280, 24
HEAD, OVERS, TURN = 262, 188, 92
THEIRS = (72, 96, 156)      # the other innings, standing behind this one
PLATE = B.mix(B.DEEP, B.BLUE, .16)
WHITE_ICE = (B.WHITE, B.FROST, B.WHITE, B.PALE, (150, 222, 255))


def ground(height, seed=13):
    return B.night(W, height, seed).copy()


# ── Bands across the card ────────────────────────────────────────────

def header(image, a, b, score, middle, under):
    """Two sides in their own ice, the score on the night between them."""
    B.shape(image, [(0, 0), (470, 0), (394, HEAD), (0, HEAD)], B.coat(a, 470, HEAD, 51))
    B.shape(image, [(886, 0), (W, 0), (W, HEAD), (810, HEAD)], B.coat(b, 470, HEAD, 53, turn=-1))
    B.bar(image, 398, 0, 407, HEAD, B.WHITE, slip=76)
    B.bar(image, 798, 0, 807, HEAD, B.WHITE, slip=76)
    B.crest(image, a, (16, 10, 392, HEAD - 62))
    B.crest(image, b, (900, 10, W - 14, HEAD - 62))
    B.shape(image, [(0, HEAD - 54), (410, HEAD - 54), (394, HEAD), (0, HEAD)], B.NAVY, 226)
    B.shape(image, [(826, HEAD - 54), (W, HEAD - 54), (W, HEAD), (810, HEAD)], B.NAVY, 226)
    B.mark(image, 642, 8, 66, anchor="m")
    B.lean(image, 640, 196, score, "figure", 142, B.WHITE, anchor="m", width=318)
    B.row(image, 604, 244, middle, anchor="m", slant=True)
    B.row(image, 22, HEAD - 14, under[0], slant=True)
    B.row(image, W - 22, HEAD - 14, under[1], anchor="r", slant=True)


def banner(image, y, words, who=None, *, tall=TURN, marks=True):
    """The strip that says whose turn it is or who won, in that side's ice."""
    B.shape(image, [(0, y), (W, y), (W, y + tall), (0, y + tall)], B.coat(who, W, tall, 61) if who else B.STRIP)
    ink = B.on(who.colour) if who else B.NAVY
    size = round(tall * .61)
    used = min(1010, B.font("figure", size).getlength(words))
    B.lean(image, W / 2, y + tall * .72, words, "figure", size, ink, anchor="m", width=1010)
    if marks:
        for x in (W / 2 - used / 2 - 66, W / 2 + used / 2 + 66):
            for drop in (0, 22):
                B.shape(image, [(x - 24, y + 24 + drop), (x, y + 40 + drop), (x + 24, y + 24 + drop), (x + 24, y + 35 + drop),
                                (x, y + 51 + drop), (x - 24, y + 35 + drop)], ink)


def totals(image, y, facts, total):
    """The cyan strip under a scorecard. ``facts``: ``(word, value)``."""
    B.shape(image, [(0, y), (W, y), (W, y + TURN), (0, y + TURN)], B.STRIP)
    said = []
    for word, value in facts:
        said += [((" " if said else "") + word, "name", 38, B.NAVY), (value, "figure", 48, B.NAVY)]
    B.row(image, 40, y + 63, said, slant=True)
    B.row(image, W - 40, y + 66, [("TOTAL", "name", 40, B.NAVY), (total, "figure", 66, B.NAVY)], anchor="r", slant=True)


def white(image, y, tall, words):
    """A band of white ice with a line of small print."""
    B.shape(image, [(0, y), (W, y), (W, y + tall), (0, y + tall)], B.ice(W, tall, (B.PALE, B.WHITE, B.FROST, B.PALE), cell=130, seed=12))
    B.lean(image, W / 2, y + tall * .72, words, "name", round(tall * .62), B.NAVY, anchor="m", width=W - 90)


# ── A player's line ──────────────────────────────────────────────────

TITLE, LINE, NOTE, NAME, CHIP = 50, 82, 58, 60, 590
BAT_AT = ((746, "R"), (858, "B"), (960, "6s"), (1062, "4s"), (1216, "SR"))
BOWL_AT = ((716, "O"), (802, "M"), (902, "R"), (990, "W"), (1100, "DOTS"), (1216, "ECON"))


def titles(image, y, title, columns, rated=True):
    B.lean(image, EDGE + 10, y + 40, title, "name", 36, B.STRIP)
    for x, words in (*(((CHIP + 27, "OVR"),) if rated else ()), *columns):
        B.lean(image, x, y + 40, words, "name", 32, B.SOFT, anchor="r")
    return y + TITLE


def line(image, y, p, side, columns, values, *, lit, big, tag=None):
    """Name, overall, then a figure in each column. ``lit``: the one in the middle now, on ice."""
    slip, x1 = 18, W - 24
    B.bar(image, EDGE - 4, y, x1, y + LINE - 8, B.FROST if lit else B.mix(B.DEEP, B.BLUE, .16), slip=slip)
    B.bar(image, EDGE - 4, y, EDGE + 10, y + LINE - 8, B.bright(side.colour, 90), slip=slip)
    ink, faint = (B.NAVY, (44, 70, 118)) if lit else (B.WHITE, (204, 220, 246))
    how = p.get("st")
    room = CHIP - 62 - NAME
    if how is None:
        used = B.write(image, NAME, y + 55, p["n"].upper(), "name", 52, ink, width=room)
        if tag and used + 140 < room:
            B.strip(image, NAME + used + 18, y + 20, NAME + used + 136, y + 54, tag, fill=B.PINK, size=28, pad=8)
    else:
        B.write(image, NAME, y + 41, p["n"].upper(), "name", 44, ink, width=room)
        B.write(image, NAME, y + 67, how or "Bowler", "text", 27, B.BLUE if lit else B.STRIP, width=room)
    if p["rt"]:
        B.bar(image, CHIP - 32, y + 18, CHIP + 26, y + 57, side.colour, slip=8)
        B.lean(image, CHIP + 1, y + 50, p["rt"], "figure", 36, B.on(side.colour), anchor="m", width=48)
    for n, ((x, _), value) in enumerate(zip(columns, values)):
        if n == big:
            B.lean(image, x, y + 60, value, "figure", 64, ink, anchor="r", width=128)
        else:
            B.lean(image, x, y + 54, value, "figure", 44, faint, anchor="r", width=100)
    return y + LINE


def batter(image, y, p, side, *, lit, how=None):
    """Name, overall, runs, balls, sixes, fours, strike rate. ``how`` they got out goes under the name."""
    rate = f"{p['r'] * 100 / p['b']:.1f}" if p["b"] else "–"
    tag = None if how is not None else "HUNDRED" if p["r"] >= 100 else "FIFTY" if p["r"] >= 50 else None
    return line(image, y, {**p, "st": how}, side, BAT_AT, (p["r"], p["b"], p["6"], p["4"], rate), lit=lit, big=0, tag=tag)


def bowler(image, y, p, side, *, lit):
    """Name, how they bowl, overall; then overs, maidens, runs, wickets, dots, economy."""
    overs = p["o"] if "o" in p else overs_of(p["b"])
    rate = p["e"] if "e" in p else f"{p['r'] * 6 / p['b']:.1f}" if p["b"] else "–"
    return line(image, y, {**p, "st": p.get("st")}, side, BOWL_AT, (overs, p.get("m", 0), p["r"], p["w"], p["d"], rate), lit=lit, big=3)


# ── Runs each over ───────────────────────────────────────────────────

def over_bars(image, view, a, b, top):
    """Runs each over. ``gor`` is the other innings, ``o`` the over about to be bowled."""
    theirs = view.get("gor") or []
    B.shape(image, [(0, top), (W, top), (W, top + OVERS), (0, top + OVERS)], B.NAVY)
    mine = B.bright(a.colour)
    x = EDGE + 12 + B.lean(image, EDGE + 12, top + 38, "RUNS EACH OVER", "name", 34, B.STRIP) + 34
    if theirs:
        for code, colour in ((view["a"][0], mine), (view["b"][0], THEIRS)):
            B.bar(image, x, top + 15, x + 22, top + 37, colour, slip=5)
            x += 36
            x += B.write(image, x, top + 38, code, "text", 32, B.SOFT) + 26
    if view["or"]:
        B.row(image, W - EDGE - 10, top + 38, [("BEST", "name", 34, B.STRIP), (max(view["or"]), "figure", 40, B.WHITE)], anchor="r", slant=True)
    n, base, tall = view["n"], top + 152, 80
    peak = max([14, *view["or"], *theirs])
    step = (W - 2 * EDGE - 24) / n
    wide = step * .72
    for i in range(n):
        x = EDGE + 8 + i * step
        high = lambda runs: base - max(5, tall * runs / peak)
        B.bar(image, x, base - 3, x + wide, base, (30, 48, 104), slip=1)
        if theirs and i < len(theirs):
            y = high(theirs[i])
            B.bar(image, x, y, x + wide, base, THEIRS, slip=(base - y) * .18)
        if i < len(view["or"]):
            y, inset = high(view["or"][i]), wide * .2 if theirs else 0
            B.bar(image, x + inset, y, x + wide - inset, base, mine, slip=(base - y) * .18)
            for w in range(min(3, view["ow"][i])):
                cx, cy = x + wide / 2 + (base - y) * .18, y - 10 - w * 16
                B.shape(image, [(cx, cy - 8), (cx + 8, cy), (cx, cy + 8), (cx - 8, cy)], B.RED)
        if i == view.get("o", 0) - 1:           # the over about to be bowled
            B.shape(image, [(x + wide / 2 - 11, base + 24), (x + wide / 2 + 11, base + 24), (x + wide / 2, base + 7)], B.PINK)
        elif (i + 1) % 5 == 0:
            B.write(image, x + wide / 2, base + 29, i + 1, "text", 27, B.SOFT, anchor="ms")


# ── The cup ──────────────────────────────────────────────────────────

_CUP = {        # on a grid 100 wide and 126 high
    "handle": [(21, 14), (4, 14), (0, 21), (6, 42), (29, 55), (26, 45), (13, 37), (8, 22), (21, 22)],
    "rim": [(17, 0), (83, 0), (80, 9), (20, 9)],
    "bowl": [(21, 11), (79, 11), (72, 46), (58, 64), (42, 64), (28, 46)],
    "stem": [(45, 65), (55, 65), (54, 79), (63, 88), (37, 88), (46, 79)],
    "foot": [(31, 90), (69, 90), (74, 103), (26, 103)],
    "base": [(20, 105), (80, 105), (84, 126), (16, 126)],
}


@lru_cache(maxsize=4)
def _cup(high):
    over, unit = 2, high / 126
    size = round(100 * unit) * over, round(126 * unit) * over
    art = Image.new("RGBA", size, (0, 0, 0, 0))

    def piece(points, stops, seed):
        mask = Image.new("L", size, 0)
        ImageDraw.Draw(mask).polygon([(x * unit * over, y * unit * over) for x, y in points], fill=255)
        art.paste(B.ice(size[0] // over, size[1] // over, stops, cell=max(24, round(20 * unit)), seed=seed, rough=.3).resize(size, Image.Resampling.NEAREST), (0, 0), mask)
    cold, bright = (B.PALE, B.CYAN, B.SKY, B.BLUE), (B.WHITE, B.FROST, B.PALE, B.CYAN)
    piece(_CUP["handle"], cold, 3)
    piece([(100 - x, y) for x, y in _CUP["handle"]], cold, 4)
    piece(_CUP["bowl"], (B.WHITE, B.PALE, B.CYAN, B.SKY), 7)
    piece(_CUP["rim"], bright, 8)
    piece(_CUP["stem"], (B.CYAN, B.SKY, B.BLUE), 9)
    piece(_CUP["foot"], (B.WHITE, B.PALE, B.CYAN), 10)
    piece(_CUP["base"], (B.BLUE, (0, 66, 170), B.BLUE), 11)
    # The pink splinter from the mark, across the base.
    ImageDraw.Draw(art).polygon([(x * unit * over, y * unit * over) for x, y in ((17.6, 118), (82.2, 109), (82.8, 113.5))], fill=(*B.PINK, 255))
    art = art.resize((size[0] // over, size[1] // over), Image.Resampling.LANCZOS)
    flat = Image.new("RGB", art.size)
    flat.paste(art, (0, 0))
    B.snowflake(flat, art.width / 2, 33 * unit, 15 * unit, B.NAVY)
    flat.putalpha(art.getchannel("A"))
    return flat


def cup(image, x, y, high):
    """The cup in flat ice, its middle at ``x`` and its top at ``y``."""
    art = _cup(int(high))
    B.place(image, art, (x - art.width / 2, y, x + art.width / 2 + 1, y + art.height))
