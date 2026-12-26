"""The Lets Play scoreboard, built from the bot's own logo.

DESIGN SAMPLE: nothing in the bot uses this yet. ``tools/letsplay_card_sample.py``
plays a match through the real engine and draws it.

Each part of the logo has a job. The steel shield and carbon are the frame; the
slanted nameplate carries the score; the gold burst is the innings, one spike an
over, longer for more runs and red where a wicket fell; the bats are the two
batters and the ball is the bowler; the shards are the last over's balls; and
the crown is on the match's best player so far.
"""

import math
import random
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

from services.cipl_card_image import BAT, BOWLER, PLAN, _chip, _font, _latin, _mix, _on, _write, paints

ASSETS = Path(__file__).resolve().parents[1] / "assets"
WIDTH, HEIGHT = 1280, 1424
WHITE, SILVER, DIM = (255, 255, 255), (206, 211, 219), (150, 156, 168)
GOLD, FIRE, RED, BLUE, INK = (255, 190, 44), (240, 104, 20), (214, 30, 52), (46, 140, 238), (15, 16, 20)
#: Where the burst comes from: behind the nameplate, as on the logo.
CENTRE, REACH, CORE = (640, 706), 400, 120
SHIELD = [(24, 74), (330, 40), (640, 12), (950, 40), (1256, 74), (1256, 1204), (1050, 1340), (640, 1412), (230, 1340), (24, 1204)]


# ── Materials ────────────────────────────────────────────────────────────

def _down(size, colours):
    """A top-to-bottom blend through ``colours``: ``[(place, rgb), …]``."""
    at = np.linspace(0, 1, max(1, size[1]))
    places = [p for p, _ in colours]
    rows = np.stack([np.interp(at, places, [c[i] for _, c in colours]) for i in range(3)], -1)
    return Image.fromarray(np.repeat(rows[:, None], size[0], 1).astype(np.uint8))


STEEL = [(0, (238, 241, 246)), (.42, (150, 156, 168)), (.5, (84, 88, 98)), (.58, (176, 182, 192)), (1, (104, 108, 118))]
CHROME = [(0, (255, 255, 255)), (.5, (232, 236, 243)), (.53, (150, 158, 172)), (.7, (214, 219, 228)), (1, (255, 255, 255))]


@lru_cache(1)
def _weave():
    """Carbon fibre, as on the logo's bats and shield."""
    y, x = np.mgrid[0:HEIGHT, 0:WIDTH]
    cell = 9
    over = ((x // cell + y // cell) % 2).astype(float)
    sheen = np.where(over > 0, (x % cell) / cell, (y % cell) / cell)
    tone = 20 + 13 * np.sin(sheen * math.pi) + 5 * over
    far = np.hypot((x - WIDTH / 2) / WIDTH, (y - 560) / HEIGHT)
    tone = tone * np.clip(1.5 - far * 1.35, .45, 1.5)
    return Image.fromarray(np.stack([tone * .98, tone, tone * 1.13], -1).clip(0, 255).astype(np.uint8))


def _mask(points, size=None, blur=0, scale=2):
    """A smooth-edged polygon as a mask the size of the card."""
    width, height = size or (WIDTH, HEIGHT)
    big = Image.new("L", (width * scale, height * scale))
    ImageDraw.Draw(big).polygon([(x * scale, y * scale) for x, y in points], fill=255)
    small = big.resize((width, height), Image.LANCZOS)
    return small.filter(ImageFilter.GaussianBlur(blur)) if blur else small


def _box(points, grow=0):
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return (max(0, int(min(xs)) - grow), max(0, int(min(ys)) - grow),
            min(WIDTH, int(max(xs)) + grow + 1), min(HEIGHT, int(max(ys)) + grow + 1))


def _fill(image, points, paint, *, shadow=0):
    """Paint a polygon with a colour or a picture, cropped to where it is."""
    box = _box(points, 4 + shadow * 3)
    size = (box[2] - box[0], box[3] - box[1])
    moved = [(x - box[0], y - box[1]) for x, y in points]
    if shadow:
        dark = _mask([(x + 4, y + shadow) for x, y in moved], size, shadow)
        image.paste((0, 0, 0), box, dark.point(lambda v: int(v * .75)))
    if isinstance(paint, list):
        top, low = _box(points)[1], _box(points)[3]
        body = Image.new("RGB", size)
        body.paste(_down((size[0], low - top), paint), (0, top - box[1]))
        paint = body
    elif isinstance(paint, Image.Image):
        paint = paint.crop(box)
    else:
        paint = Image.new("RGB", size, paint)
    image.paste(paint, box, _mask(moved, size))


def _inset(points, by):
    """The same outline, ``by`` further in. The shapes here are all convex."""
    out, count = [], len(points)
    area = sum(points[i][0] * points[(i + 1) % count][1] - points[(i + 1) % count][0] * points[i][1] for i in range(count))
    turn = 1 if area > 0 else -1
    lines = []
    for i in range(count):
        (x1, y1), (x2, y2) = points[i], points[(i + 1) % count]
        size = math.hypot(x2 - x1, y2 - y1)
        nx, ny = -(y2 - y1) / size * turn, (x2 - x1) / size * turn
        lines.append((nx, ny, nx * (x1 + nx * by) + ny * (y1 + ny * by)))
    for i in range(count):
        (a, b, c), (d, e, f) = lines[i - 1], lines[i]
        det = a * e - b * d
        out.append(points[i] if abs(det) < 1e-6 else ((c * e - b * f) / det, (a * f - c * d) / det))
    return out


def _bevel(image, points, widths=(7, 5, 4), inside=None, shadow=10):
    """A steel rim with a dark groove, as round the logo's shield."""
    _fill(image, points, STEEL, shadow=shadow)
    points = _inset(points, widths[0])
    _fill(image, points, (30, 32, 38))
    points = _inset(points, widths[1])
    _fill(image, points, [(0, (120, 125, 136)), (1, (56, 59, 68))])
    points = _inset(points, widths[2])
    _fill(image, points, inside or _weave())
    return points


# ── Parts of the logo ────────────────────────────────────────────────────

@lru_cache(4)
def _emblem(height):
    logo = Image.open(ASSETS / "logo.png").convert("RGBA")
    logo = logo.crop(logo.getchannel("A").point(lambda a: 255 if a > 40 else 0).getbbox())
    return logo.resize((round(logo.width * height / logo.height), height), Image.LANCZOS)


def _spike(angle, far, half):
    """One ray of the burst, a long kite: foot, left edge, tip, right edge."""
    def at(degrees, length):
        turn = math.radians(degrees)
        return CENTRE[0] + math.cos(turn) * length * 1.2, CENTRE[1] - math.sin(turn) * length
    wide = CORE + (far - CORE) * .34
    return at(angle, CORE * .5), at(angle + half, wide), at(angle, far), at(angle - half, wide)


def _burst(image, view):
    """The innings: a spike an over, the first at the left."""
    overs = view["n"]
    step = 164 / overs
    runs, wickets, theirs = view["or"], view["ow"], view.get("gor") or []
    most = max([12, *runs, *theirs])
    y, x = np.mgrid[0:HEIGHT:4, 0:WIDTH:4]
    far = np.hypot((x - CENTRE[0]) / 1.2, y - CENTRE[1]) / REACH
    heat = np.clip(1 - far, 0, 1)[..., None]
    glow = np.array([255, 120, 14]) * heat ** 1.5 * .95 + np.array([255, 214, 130]) * np.clip(1 - far * 2.5, 0, 1)[..., None] ** 1.2
    glow = Image.fromarray(glow.clip(0, 255).astype(np.uint8)).resize(image.size, Image.BICUBIC)
    inside = _mask(_inset(SHIELD, 21))
    image.paste(ImageChops.screen(image, glow), (0, 0), inside)
    length = lambda value: CORE + 46 + (REACH - CORE - 46) * value / most

    for place in range(overs):
        angle = 172 - step * (place + .5)
        if place < len(theirs):         # what the other side made in this over
            foot, one, tip, two = _spike(angle, length(theirs[place]), step * .5)
            _fill(image, (foot, one, tip, two), (18, 19, 24))
            foot, one, tip, two = _spike(angle, length(theirs[place]) - 6, step * .43)
            _fill(image, (foot, one, tip), (128, 134, 148))
            _fill(image, (foot, tip, two), (74, 79, 92))
        elif place >= len(runs):
            _fill(image, _spike(angle, CORE + 46, step * .42), (56, 60, 70))
    for place, made in enumerate(runs):
        angle, far = 172 - step * (place + .5), length(made)
        down = place < len(wickets) and wickets[place]
        light, dark = ((255, 84, 88), (158, 6, 32)) if down else ((255, 226, 104), (238, 112, 10))
        _fill(image, _spike(angle, far, step * .5), INK, shadow=4)
        foot, one, tip, two = _spike(angle, far - 7, step * .43)
        _fill(image, (foot, one, tip), light)
        _fill(image, (foot, tip, two), dark)
    draw = ImageDraw.Draw(image)
    best = max(range(len(runs)), key=lambda i: runs[i]) if runs else None
    for place in {best, len(runs) - 1} if runs else ():
        angle = 172 - step * (place + .5)
        reach = max(length(runs[place]), length(theirs[place]) if place < len(theirs) else 0) + 28
        x, y = _spike(angle, reach, 1)[2]
        draw.text((x, y), str(runs[place]), font=_font("figure", 44), fill=WHITE, anchor="mm", stroke_width=4, stroke_fill=INK)
    # What the colours mean.
    keys = [((255, 190, 60), (238, 112, 10), f"{view['a'][0]} RUNS"), ((255, 84, 88), (158, 6, 32), "WICKET")]
    if theirs:
        keys.append(((128, 134, 148), (74, 79, 92), f"{view['b'][0]} RUNS"))
    for i, (light, dark, words) in enumerate(keys):
        y = 506 + i * 46
        _fill(image, [(62, y), (76, y - 9), (106, y)], light)
        _fill(image, [(62, y), (106, y), (76, y + 9)], dark)
        _write(draw, 118, y + 12, words, "text", 34, SILVER, width=170)


def _metal(image, centre, text, size, lean=.2, tilt=0, paint=CHROME):
    """Slanted silver lettering, as in CRICMASTER ULTRA."""
    font = ImageFont.truetype(str(ASSETS / "fonts" / "RussoOne-Regular.ttf"), size * 2)
    left, top, right, low = font.getbbox(text)
    pad = 60
    wide, high = right - left + pad * 2, low - top + pad * 2
    face, edge = Image.new("L", (wide, high)), Image.new("L", (wide, high))
    ImageDraw.Draw(face).text((pad - left, pad - top), text, font=font, fill=255)
    ImageDraw.Draw(edge).text((pad - left, pad - top), text, font=font, fill=255, stroke_width=13)
    body = Image.new("RGB", (wide, high))
    body.paste(_down((wide, low - top), paint), (0, pad))
    art = Image.new("RGBA", (wide, high), (0, 0, 0, 0))
    art.paste((8, 9, 12), (0, 0), edge)
    art.paste(body, (0, 0), face)
    more = int(high * lean)
    art = art.transform((wide + more, high), Image.AFFINE, (1, lean, -more, 0, 1, 0), Image.BICUBIC)
    art = art.rotate(tilt, Image.BICUBIC, expand=True)
    art = art.resize((art.width // 2, art.height // 2), Image.LANCZOS)
    image.paste(art, (round(centre[0] - art.width / 2), round(centre[1] - art.height / 2)), art)


def _crown(image, cx, cy, wide):
    """The logo's crown: gold facets, light on the left of each point."""
    unit = wide / 100
    at = lambda points: [(cx + x * unit, cy + y * unit) for x, y in points]
    _fill(image, at([(-54, -31), (-24, -8), (0, -42), (24, -8), (54, -31), (40, 34), (-40, 34)]), INK, shadow=4)
    for light, dark in ((((-48, -21), (-35, 28), (-17, 28), (-20, 0)), ((-48, -21), (-20, 0), (-17, 28), (-26, 10))),
                        (((0, -34), (-20, 0), (-17, 28), (0, 28)), ((0, -34), (0, 28), (17, 28), (20, 0))),
                        (((48, -21), (20, 0), (17, 28), (26, 10)), ((48, -21), (20, 0), (17, 28), (35, 28)))):
        _fill(image, at(light), (255, 214, 92))
        _fill(image, at(dark), (226, 116, 20))
    _fill(image, at([(-36, 22), (36, 22), (35, 30), (-35, 30)]), (255, 232, 150))


def _shard(image, cx, cy, text, colour, high=104):
    """A splinter of the logo's spray, with one ball of the last over on it."""
    wide = high * .72
    outer = [(cx - wide * .5, cy + high * .12), (cx - wide * .12, cy - high * .5), (cx + wide * .5, cy - high * .14),
             (cx + wide * .14, cy + high * .5)]
    _fill(image, outer, INK, shadow=5)
    inner = _inset(outer, 4)
    _fill(image, inner, colour)
    middle = (cx + wide * .02, cy)
    _fill(image, (inner[0], inner[1], middle), _mix(colour, WHITE, .42))
    _fill(image, (inner[1], inner[2], middle), _mix(colour, WHITE, .16))
    _fill(image, (inner[2], inner[3], middle), _mix(colour, INK, .34))
    size = {1: 58, 2: 42}.get(len(text), 32)
    ImageDraw.Draw(image).text((cx, cy + 1), text, font=_font("figure", size), fill=WHITE, anchor="mm", stroke_width=4,
                               stroke_fill=_mix(colour, INK, .72))


def _bat(image, side, top, who, facts, *, strike):
    """A batter on the blade of a bat; the handle runs in behind the ball."""
    flip = (lambda x: x) if side == "left" else (lambda x: WIDTH - x)
    high = 196
    middle = top + high / 2
    grip = [(flip(x), y) for x, y in ((430, middle - 27), (640, middle - 27), (640, middle + 27), (430, middle + 27))]
    _fill(image, grip, [(0, (150, 156, 168)), (.3, (74, 78, 90)), (1, (20, 21, 27))], shadow=6)
    draw = ImageDraw.Draw(image)
    for x in range(462, 640, 13):       # the wound rubber
        draw.line((flip(x), middle - 27, flip(x + 9), middle + 26), fill=(16, 17, 22), width=5)
    # A rounded toe outside, and shoulders curving down to the handle.
    toe = [(74 - 26 * math.cos(t), top + 26 - 26 * math.sin(t)) for t in np.linspace(0, math.pi / 2, 7)]
    neck = [(392 + 62 * math.sin(t), top + 66 - 66 * math.cos(t)) for t in np.linspace(0, math.pi / 2, 9)]
    upper = toe + neck
    outline = [(flip(x), y) for x, y in upper + [(x, 2 * middle - y) for x, y in reversed(upper)]]
    if strike:
        box = _box(outline, 60)
        halo = _mask([(x - box[0], y - box[1]) for x, y in outline], (box[2] - box[0], box[3] - box[1]), 18)
        image.paste(GOLD, box, halo.point(lambda v: int(v * .8)))
    _fill(image, outline, [(0, (255, 230, 140)), (1, (218, 104, 14))] if strike else STEEL, shadow=0 if strike else 8)
    _fill(image, _inset(outline, 6), INK)
    face = _inset(outline, 9)
    _fill(image, face, _weave())
    tint = Image.new("RGB", image.size, (150, 84, 8) if strike else (92, 100, 122))
    box = _box(face)
    shade = _mask([(x - box[0], y - box[1]) for x, y in face], (box[2] - box[0], box[3] - box[1]))
    fall = _down(shade.size, [(0, (120,) * 3), (.5, (54,) * 3), (1, (16,) * 3)]).convert("L")
    image.paste(tint.crop(box), box, ImageChops.multiply(shade, fall))
    draw = ImageDraw.Draw(image)
    for y in (middle - 24, middle + 24):        # the splice, where handle meets blade
        draw.line((flip(447), y, flip(414), middle), fill=GOLD if strike else (150, 156, 170), width=4)
    left, right = (72, 388) if side == "left" else (892, 1208)
    _write(draw, left, top + 62, who["n"].upper(), "name", 60, WHITE, width=right - left)
    figure = str(who["r"])
    _write(draw, left, top + 168, figure, "figure", 108, GOLD if strike else WHITE)
    beside = left + _font("figure", 108).getlength(figure) + 20
    chip = _chip(image, beside, top + 120, f"BAT {who['rt']}", GOLD if strike else SILVER, INK, size=32)
    draw = ImageDraw.Draw(image)
    if strike:
        _write(draw, beside + chip + 12, top + 120, "ON STRIKE", "text", 32, GOLD, width=right - beside - chip)
    _write(draw, beside, top + 166, facts, "text", 36, SILVER, width=right + (20 if side == "left" else 4) - beside)


@lru_cache(2)
def _leather(size):
    """The logo's faceted red ball."""
    big = size * 2
    y, x = np.mgrid[0:big, 0:big]
    u, v = (x - big / 2) / (big / 2), (y - big / 2) / (big / 2)
    far = np.hypot(u, v)
    light = np.clip(1.15 - np.hypot(u + .32, v + .42) * .78, .16, 1.15)
    rng = random.Random(5)
    spots = [(rng.uniform(-1, 1), rng.uniform(-1, 1), rng.uniform(.86, 1.14)) for _ in range(26)]
    near = np.argmin(np.stack([(u - a) ** 2 + (v - b) ** 2 for a, b, _ in spots]), 0)
    light = light * np.array([c for *_, c in spots])[near]
    rgb = np.stack([light * 206, light * 26, light * 40], -1) + (np.clip(light - .92, 0, 1) * 330)[..., None]
    ball = Image.fromarray(rgb.clip(0, 255).astype(np.uint8)).convert("RGBA")
    draw = ImageDraw.Draw(ball)
    for shift in (-.10, -.05, .05, .10):        # the seam, stitched on a slant
        for i in range(-24, 25):
            along = i / 25
            cx = big / 2 + (along * .74 + shift * 1.9) * big / 2
            cy = big / 2 + (-along * .60 + shift * 2.2) * big / 2 - (1 - along ** 2) * big * .0
            draw.line((cx - 4, cy - 7, cx + 5, cy + 5), fill=(238, 196, 178), width=4)
    ball.putalpha(Image.fromarray(((far < .985) * 255).astype(np.uint8)))
    return ball.resize((size, size), Image.LANCZOS)


# ── The card ─────────────────────────────────────────────────────────────

def _side(image, view, code, name, colour, note, side, logo=None):
    """A captain's own team: crest, name and what they are doing."""
    left = side == "left"
    x = (lambda v: v) if left else (lambda v: WIDTH - v)
    panel = [(48, 100), (470, 60), (430, 236), (48, 236)]
    panel = [(x(a), b) for a, b in panel]
    _fill(image, panel, [(0, _mix(colour, WHITE, .12)), (1, _mix(colour, INK, .5))])
    _fill(image, [(x(48), 236), (x(430), 236), (x(428), 244), (x(48), 244)], colour)
    cx, cy, r = x(118), 160, 54
    big = Image.new("L", (r * 4 + 8, r * 4 + 8))
    ImageDraw.Draw(big).ellipse((0, 0, r * 4 + 7, r * 4 + 7), fill=255)
    disc = big.resize((r * 2 + 4, r * 2 + 4), Image.LANCZOS)
    image.paste(WHITE, (cx - r - 2, cy - r - 2), disc)
    draw = ImageDraw.Draw(image)
    if logo:
        mark = logo.copy()
        mark.thumbnail((r * 2 - 14, r * 2 - 14), Image.LANCZOS)
        image.paste(mark, (cx - mark.width // 2, cy - mark.height // 2), mark)
    else:
        size = 50
        while _font("figure", size).getlength(code) > r * 1.6:
            size -= 2
        draw.text((cx, cy), code, font=_font("figure", size), fill=_mix(colour, INK, .45), anchor="mm")
    ink = _on(colour)
    edge, anchor = x(188), "ls" if left else "rs"
    words = name.upper().split()
    lines = [name.upper()] if len(words) < 2 else [" ".join(words[:-1]), words[-1]]
    for i, line in enumerate(lines):
        _write(draw, edge, (132, 178)[i] if len(lines) == 2 else 164, line, "name", 50, ink, anchor=anchor, width=236)
    _write(draw, edge, 222, note, "text", 34, _mix(ink, colour, .15), anchor=anchor, width=232)


def _stat(draw, x, y, label, value, colour, anchor):
    _write(draw, x, y, label, "text", 36, DIM, anchor=anchor)
    _write(draw, x, y + 66, value, "figure", 74, colour, anchor=anchor)


def render_live(view, logos=(None, None)):
    """The board before an over. ``view`` is ``cipl_card_image.live_view``'s,
    with ``best`` added: ``[name, figures]`` of the crown's holder."""
    a, b = paints(view["colours"])
    image = Image.new("RGB", (WIDTH, HEIGHT), (6, 7, 9))
    _bevel(image, SHIELD, (9, 6, 5), shadow=6)
    chase = view.get("c")

    _burst(image, view)
    _side(image, view, view["a"][0], view["a"][1], a, "CHASING" if chase else "BATTING FIRST", "left", logos[0])
    note = f"{view['inn1'][0]}/{view['inn1'][1]} ({view['inn1'][2]})" if chase else "YET TO BAT"
    _side(image, view, view["b"][0], view["b"][1], b, note, "right", logos[1])
    emblem = _emblem(252)
    image.paste(emblem, (640 - emblem.width // 2, 18), emblem)

    draw = ImageDraw.Draw(image)
    if chase:
        _stat(draw, 60, 312, "NEED", str(chase["need"]), WHITE, "ls")
        _write(draw, 60, 424, f"FROM {chase['balls']} BALL{'' if chase['balls'] == 1 else 'S'}", "text", 40, SILVER)
        _stat(draw, 1220, 312, "NEEDED AN OVER", chase["rrr"], GOLD, "rs")
        _write(draw, 1220, 424, f"SCORING {view['crr']}", "text", 40, SILVER, anchor="rs")
    else:
        _stat(draw, 60, 312, "HEADING FOR", str(view["p"] or "-"), GOLD, "ls")
        _stat(draw, 1220, 312, "RUN RATE", str(view["crr"]), WHITE, "rs")

    # The nameplate, slanted across the foot of the burst.
    plate = [(110, 678), (1140, 588), (1206, 632), (1180, 752), (150, 842), (76, 798)]
    _bevel(image, plate, (6, 5, 3), [(0, (44, 47, 56)), (.5, (24, 26, 32)), (1, (14, 15, 19))], shadow=16)
    _metal(image, (452, 734), f"{view['s'][0]}/{view['s'][1]}", 164, tilt=5)
    _metal(image, (916, 662), f"OVER {view['o']}", 68, tilt=5, paint=[(0, (255, 240, 170)), (.5, GOLD), (1, FIRE)])
    under = f"OF {view['n']}"
    if chase and chase["then"]:
        gap = view["s"][0] - chase["then"][0]
        under = f"{abs(gap)} {'AHEAD' if gap > 0 else 'BEHIND'}" if gap else "LEVEL"
    _metal(image, (918, 733), under, 52, tilt=5)

    # Bats and ball.
    top = 880
    one, two = [*view["bat"], None][:2]
    rate = lambda p: f"{p['b']} BALL{'' if p['b'] == 1 else 'S'}  SR {round(p['r'] * 100 / p['b'])}" if p["b"] else "YET TO FACE"
    if two:
        _bat(image, "right", top, two, rate(two), strike=False)
    _bat(image, "left", top, one, rate(one), strike=True)
    size = 284
    ball, spot = _leather(size), (640 - size // 2, top - 36)
    dark = Image.new("L", image.size)
    ImageDraw.Draw(dark).ellipse((spot[0] - 8, spot[1] - 2, spot[0] + size + 8, spot[1] + size + 14), fill=235)
    image.paste((0, 0, 0), (0, 0), dark.filter(ImageFilter.GaussianBlur(9)))
    image.paste(ball, spot, ball)
    bowler = view["bowl"][0]
    draw = ImageDraw.Draw(image)
    draw.text((640, top + 92), f"{bowler['w']}/{bowler['r']}", font=_font("figure", 116), fill=WHITE, anchor="mm",
              stroke_width=7, stroke_fill=(74, 4, 16))
    draw.text((640, top + 172), f"BOWL {bowler['rt']}", font=_font("figure", 38), fill=(255, 226, 214), anchor="mm",
              stroke_width=4, stroke_fill=(74, 4, 16))
    _fill(image, [(462, top + 206), (818, top + 206), (838, top + 236), (818, top + 266), (462, top + 266), (442, top + 236)],
          STEEL, shadow=6)
    _fill(image, [(466, top + 210), (814, top + 210), (832, top + 236), (814, top + 262), (466, top + 262), (448, top + 236)], INK)
    _write(ImageDraw.Draw(image), 640, top + 255, bowler["n"].upper(), "name", 50, WHITE, anchor="ms", width=340)

    # The last over in splinters, and the crown.
    draw = ImageDraw.Draw(image)
    foot = 1206
    if view["l"]:
        _write(draw, 62, foot - 66, "LAST OVER", "text", 34, DIM)
        balls = view["l"]
        gap = min(84, 560 / max(1, len(balls)))
        for i, ball in enumerate(balls):
            out = ball == "W" or ball.endswith("+W")
            colour = RED if out else {"4": BLUE, "6": (240, 150, 16), "0": (62, 66, 77)}.get(ball, (128, 134, 147))
            _shard(image, 116 + i * gap, foot, "•" if ball == "0" else "W" if out else ball, colour, high=min(104, gap * 1.24))
    if view.get("best"):
        _crown(image, 722, foot - 4, 100)
        draw = ImageDraw.Draw(image)
        _write(draw, 788, foot - 22, "BEST PLAYER SO FAR", "text", 34, DIM)
        name = view["best"][0].upper()
        wide = _write(draw, 788, foot + 34, name, "name", 54, WHITE, width=236)
        _write(draw, 802 + wide, foot + 34, view["best"][1], "figure", 50, GOLD, width=1172 - 802 - wide)

    # Whose pick it is, in the tip of the shield.
    asked, colour = (view["b"], b) if view["turn"] in (BOWLER, PLAN) else (view["a"], a)
    words = {BOWLER: "PICK YOUR BOWLER", PLAN: "PICK YOUR BOWLING PLAN", BAT: "PICK YOUR APPROACH"}.get(view["turn"])
    if words:
        tip = [(150, 1286), (1130, 1286), (1050, 1326), (640, 1398), (230, 1326)]
        _fill(image, tip, [(0, _mix(colour, WHITE, .14)), (1, _mix(colour, INK, .34))])
        _write(ImageDraw.Draw(image), 640, 1344, f"{asked[0]}, {words}", "figure", 54, _on(colour), anchor="ms", width=760)
    return image
