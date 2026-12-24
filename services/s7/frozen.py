"""What the frozen Season 7 cards share: glass tables, ice bars and the strip at the foot."""

from services.s7 import brand as B, winter as I

W = I.W
LOW, SHARP = I.HUSH, I.SILVER
AQUA, WARM = (126, 236, 255), (255, 150, 190)
SIDE, RIGHT = 36, W - 36
MIDDLE = W / 2
GAP = 18
THEIRS = ((214, 224, 238), (132, 152, 186), (70, 92, 140))
BAT_AT = ((700, "R"), (806, "B"), (904, "6s"), (1000, "4s"), (RIGHT - 28, "SR"))
BOWL_AT = ((690, "O"), (780, "M"), (880, "R"), (972, "W"), (1086, "DOTS"), (RIGHT - 28, "ECON"))
NAME, CHIP, ROOM = SIDE + 56, 566, 420


def _columns(image, y, title, heads):
    """A glass table's title and headings. ``heads``: ``(right edge, word)``."""
    I.lean(image, SIDE + 30, y, title, "figure", 38, AQUA)
    for x, word in heads:
        I.lean(image, x, y, word, "name", 34, LOW, anchor="r")


def _rating(image, x, y, rating):
    """The overall rating, in a chip of ice."""
    if rating:
        I.shape(image, [(x - 26, y - 38), (x + 40, y - 38), (x + 28, y + 9), (x - 38, y + 9)], (208, 238, 255))
        I.lean(image, x + 1, y, str(rating), "figure", 42, B.NAVY, anchor="m")


def _divide(image, y):
    I.shape(image, [(SIDE + 22, y), (RIGHT - 22, y), (RIGHT - 22, y + 1.6), (SIDE + 22, y + 1.6)], (150, 205, 250), 90)


def _overs(image, view, a, b, y, tall=252):
    """Runs each over as blocks of ice. A snowflake sits where a wicket fell."""
    I.glass(image, (SIDE, y, RIGHT, y + tall))
    I.lean(image, SIDE + 32, y + 50, "RUNS EACH OVER", "figure", 38, AQUA)
    x = RIGHT - 30
    x -= I.write(image, x, y + 49, "WICKET", "text", 31, SHARP, anchor="rs") + 24
    I.flake(image, x, y + 38, 13)
    x -= 34
    theirs = view.get("gor") or []
    if theirs:
        for code, ice in ((view["b"][0], THEIRS), (view["a"][0], None)):
            x -= I.write(image, x, y + 49, code, "text", 31, SHARP, anchor="rs") + 34
            I.block(image, x, y + 26, x + 24, y + 50, *([ice] if ice else []))
            x -= 26
    n, base = view["n"], y + tall - 44
    step = (RIGHT - SIDE - 60) / n
    bar = min(step * .74, 90)
    peak = max([12, *view["or"], *theirs])
    high = lambda runs: max(5, (tall - 146) * runs / peak)
    for i in range(n):
        x = SIDE + 30 + i * step + (step - bar) / 2
        I.shape(image, [(x, base + 1), (x + bar, base + 1), (x + bar, base + 4), (x, base + 4)], (150, 205, 250), 90)
        top = base
        if i < len(theirs):
            top = base - high(theirs[i])
            I.block(image, x, top, x + bar, base, THEIRS, 150)
        if i < len(view["or"]):
            inset = bar * .2 if theirs else 0
            mine = base - high(view["or"][i])
            I.block(image, x + inset, mine, x + bar - inset, base)
            if view["ow"][i]:
                I.flake(image, x + bar / 2, min(top, mine) - 19, 14)
                if view["ow"][i] > 1:
                    I.write(image, x + bar / 2 + 17, min(top, mine) - 10, view["ow"][i], "figure", 27, B.WHITE)
        now = view.get("turn") and i == view.get("o", 0) - 1
        if now or n <= 10 or (i + 1) % 5 == 0 or i == 0:
            I.write(image, x + bar / 2, base + 33, i + 1, "figure" if now else "text", 31, AQUA if now else LOW, anchor="ms")


def _foot(image, y, words, who=None):
    """The strip that says whose turn it is, in that side's colour."""
    fill = B.mix(who.colour, B.WHITE, .06) if who else (188, 230, 255)
    I.glass(image, (SIDE, y, RIGHT, y + 100), tint=fill, strength=.86)
    I.lean(image, MIDDLE, y + 71, words, "figure", 60, B.on(fill), anchor="m", width=RIGHT - SIDE - 150)
    for x in (SIDE + 48, RIGHT - 48):
        I.flake(image, x, y + 50, 21, glow=B.mix(fill, B.WHITE, .35))
