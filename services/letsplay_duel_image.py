"""The Lets Play scoreboard as a card duel.

DESIGN SAMPLE: nothing in the bot uses this yet. ``tools/letsplay_duel_sample.py``
plays a match through the real engine and draws it.

Lets Play is people playing their own collected cards, so the over is two cards
facing each other: the batter on strike against the bowler. The table is lit in
the two sides' colours, and the seam between them moves with the chance of
winning. The last over lies between them as tiles, and each captain's cards
still to be played are in hand along the bottom.
"""

import math
import random
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter

from services.cipl_card_image import BAT, BOWLER, PLAN, _bright, _font, _light, _mix, _on, _write, paints

FACES = Path(__file__).resolve().parents[1] / "static" / "players"
WIDTH, HEIGHT = 1280, 1500
WHITE, SOFT, DIM, NIGHT, INK = (255, 255, 255), (214, 219, 230), (160, 168, 184), (9, 10, 16), (13, 14, 20)
GOLD, RED, BLUE, PURPLE = (255, 200, 60), (222, 36, 56), (44, 128, 240), (150, 78, 232)
#: From this rating up: the frame's light, middle and dark, and the glow behind the player.
TIERS = ((90, ((255, 240, 176), (242, 178, 44), (142, 80, 8)), (255, 176, 40)),
         (85, ((226, 200, 255), (146, 84, 236), (66, 24, 132)), (170, 96, 255)),
         (80, ((190, 226, 255), (50, 136, 236), (14, 54, 128)), (60, 150, 255)),
         (0, ((240, 244, 250), (150, 160, 178), (66, 74, 90)), (150, 170, 200)))


def _tier(rating):
    return next(row[1:] for row in TIERS if rating >= row[0])


# ── Players ──────────────────────────────────────────────────────────────

@lru_cache(1)
def _index():
    return {path.stem.lower().replace("_", " "): path for path in FACES.glob("*.jpg")}


@lru_cache(128)
def _cutout(name):
    """A player's portrait without its backdrop, or None when there is none."""
    path = _index().get(name.lower())
    if not path:
        return None
    face = Image.open(path).convert("RGB")
    face = face.resize((face.width * 3, face.height * 3), Image.LANCZOS)
    art = np.asarray(face).astype(np.float32)
    # Each row of the backdrop is one flat colour, read at the picture's edge.
    rows = np.median(np.concatenate([art[:, 3:12], art[:, -12:-3]], 1), 1)[:, None]
    away = np.abs(art - rows).max(2)
    foot = int(np.where((away > 26).mean(1) > .3)[0].max(initial=face.height - 1))
    near = Image.fromarray(np.where(away < 13, 0, 255).astype(np.uint8)).filter(ImageFilter.MaxFilter(5))
    for corner in ((2, 2), (face.width - 3, 2), (2, face.height // 3), (face.width - 3, face.height // 3)):
        if near.getpixel(corner) == 0:
            ImageDraw.floodfill(near, corner, 128)
    keep = near.point(lambda v: 0 if v == 128 else 255).filter(ImageFilter.MinFilter(5)).filter(ImageFilter.GaussianBlur(1.6))
    face.putalpha(keep)
    face = face.crop((0, 0, face.width, foot - 6))
    return face.crop(face.getchannel("A").point(lambda v: 255 if v > 90 else 0).getbbox())


def _stand(image, name, box):
    """Put a player in ``box``, feet on its floor; a plain figure if unknown."""
    left, top, right, low = box
    who = _cutout(name)
    if who is None:
        wide, high = right - left, low - top
        draw, cx = ImageDraw.Draw(image), (left + right) // 2
        r = wide * .19
        draw.ellipse((cx - r, top + high * .2, cx + r, top + high * .2 + r * 2.3), fill=(30, 33, 44))
        draw.rounded_rectangle((cx - wide * .38, top + high * .66, cx + wide * .38, low + 80), int(wide * .16), fill=(30, 33, 44))
        return
    size = min((right - left) * 1.02 / who.width, (low - top) / who.height)
    who = who.resize((round(who.width * size), round(who.height * size)), Image.LANCZOS)
    at = (round((left + right - who.width) / 2), low - who.height)
    dark = Image.new("L", image.size)
    dark.paste(who.getchannel("A"), (at[0] + 8, at[1] + 6))
    image.paste((0, 0, 0), (0, 0), dark.filter(ImageFilter.GaussianBlur(14)).point(lambda v: int(v * .7)))
    image.paste(who, at, who)


# ── Cards ────────────────────────────────────────────────────────────────

def _round(size, box, r):
    mask = Image.new("L", size)
    ImageDraw.Draw(mask).rounded_rectangle(box, r, fill=255)
    return mask


def _slope(size, colours, lean=.45):
    """A blend through ``colours`` on a slant."""
    y, x = np.mgrid[0:size[1], 0:size[0]]
    at = np.clip((y / size[1]) * (1 - lean) + (x / size[0]) * lean, 0, 1)
    stops = np.linspace(0, 1, len(colours))
    return Image.fromarray(np.stack([np.interp(at, stops, [c[i] for c in colours]) for i in range(3)], -1).astype(np.uint8))


@lru_cache(16)
def _backdrop(size, glow, seed):
    """What the player stands in front of: rays out of their tier's light."""
    y, x = np.mgrid[0:size[1], 0:size[0]]
    dx, dy = x - size[0] / 2, y - size[1] * .52
    far, angle = np.hypot(dx, dy) / size[0], np.arctan2(dy, dx)
    rays = (np.sin(angle * 22 + seed) > .1) * .30 + (np.sin(angle * 9 + seed * 2) > .55) * .22
    light = np.clip(1.12 - far * 1.35, 0, 1.2)
    tone = (light ** 1.6 * .78 + rays * light * .62)[..., None]
    base = np.array(_mix(glow, NIGHT, .86))
    return Image.fromarray((base + (np.array(glow) - base) * np.clip(tone, 0, 1)).clip(0, 255).astype(np.uint8))


def _name_of(name):
    """The name as a card has it: the last word large, the rest above it."""
    first, _, last = name.rpartition(" ")
    return first, last


def _hero(who, rating, role, figure, facts, colour, tag=None):
    """A full card, drawn at twice its size on the table."""
    wide, high = 940, 1230
    (light, middle, dark), glow = _tier(rating)
    card = Image.new("RGB", (wide, high), INK)
    card.paste(_slope(card.size, [light, middle, dark, light, middle, dark]))
    card.paste(INK, (0, 0), _round(card.size, (22, 22, wide - 23, high - 23), 52))
    card.paste(_slope(card.size, [dark, middle, light, middle, dark]), (0, 0), _round(card.size, (30, 30, wide - 31, high - 31), 46))
    inside = _round(card.size, (38, 38, wide - 39, high - 39), 40)
    stage = _backdrop(card.size, glow, 3).copy()
    _stand(stage, who, (110, 96, wide - 40, 836))
    # A holographic streak, as on a foil card.
    y, x = np.mgrid[0:high, 0:wide]
    streak = np.exp(-(((x + y * .62 - 1010) / 74) ** 2)) * .20 + np.exp(-(((x + y * .62 - 1150) / 22) ** 2)) * .26
    foil = np.stack([255 * streak, 246 * streak, 255 * streak], -1).astype(np.uint8)
    stage = ImageChops.screen(stage, Image.fromarray(foil))
    # The lower part goes dark for the words.
    fall = np.interp(np.arange(high), [660, 800, high], [0, 240, 250]).astype(np.uint8)
    stage.paste(_mix(dark, NIGHT, .72), (0, 0), Image.fromarray(np.repeat(fall[:, None], wide, 1)))
    draw = ImageDraw.Draw(stage)
    first, last = _name_of(who)
    draw.line((90, 958, wide - 90, 958), fill=middle, width=4)
    if first:
        _write(draw, wide / 2, 818, first.upper(), "text", 62, light, anchor="ms", width=760)
    _write(draw, wide / 2, 936, last.upper(), "name", 138, WHITE, anchor="ms", width=800)
    # Runs or figures, with what they came from beside them.
    wide_of = _font("figure", 250).getlength(figure)
    beside = max(_font("text", 74).getlength(line) for line in facts)
    left = (wide - wide_of - 36 - beside) / 2
    size = 250
    if left < 70:
        size = int(250 * (wide - 176 - beside) / wide_of)
        left = 70
    end = left + _write(draw, left, 1158, figure, "figure", size, _bright(light))
    for i, line in enumerate(facts):
        _write(draw, end + 36, 1068 + i * 82, line, "text", 74, SOFT)
    # The rating, on a flag of the side's own colour.
    flag = [(78, 0), (268, 0), (268, 262), (173, 312), (78, 262)]
    draw.polygon([(x + 8, y + 10) for x, y in flag], fill=(0, 0, 0))
    draw.polygon(flag, fill=light)
    draw.polygon([(88, 0), (258, 0), (258, 256), (173, 300), (88, 256)], fill=_mix(colour, INK, .12))
    ink = _on(_mix(colour, INK, .12))
    draw.text((173, 128), str(rating), font=_font("figure", 146), fill=ink, anchor="mm")
    draw.text((173, 222), role, font=_font("figure", 58), fill=ink, anchor="mm")
    if tag:
        length = _font("figure", 60).getlength(tag) + 56
        draw.rounded_rectangle((wide - 78 - length, 74, wide - 78, 160), 18, fill=GOLD)
        draw.text((wide - 78 - length / 2, 117), tag, font=_font("figure", 60), fill=INK, anchor="mm")
    card.paste(stage, (0, 0), inside)
    card.putalpha(_round(card.size, (0, 0, wide - 1, high - 1), 66))
    return card


def _lay(image, card, centre, size, tilt, glow=None):
    """Put a card on the table: turned, with its shadow and its light."""
    card = card.resize((size[0] * 2, size[1] * 2), Image.LANCZOS).rotate(tilt, Image.BICUBIC, expand=True)
    card = card.resize((card.width // 2, card.height // 2), Image.LANCZOS)
    at = (round(centre[0] - card.width / 2), round(centre[1] - card.height / 2))
    shape = Image.new("L", image.size)
    shape.paste(card.getchannel("A"), at)
    small = shape.resize((WIDTH // 4, HEIGHT // 4))
    if glow:
        light = small.filter(ImageFilter.GaussianBlur(11)).resize(image.size, Image.BICUBIC)
        image.paste(glow, (0, 0), light.point(lambda v: int(v * .62)))
    dark = ImageChops.offset(small, 2, 5).filter(ImageFilter.GaussianBlur(5)).resize(image.size, Image.BICUBIC)
    image.paste((0, 0, 0), (0, 0), dark.point(lambda v: int(v * .72)))
    image.paste(card, at, card)


def _mini(image, x, y, size, who, rating, foot, *, left=None):
    """A small card in a hand: face, rating, one line, and the overs a bowler has left."""
    wide, high = size[0] * 2, size[1] * 2
    (light, middle, dark), glow = _tier(rating)
    card = Image.new("RGB", (wide, high), INK)
    card.paste(_slope(card.size, [light, middle, dark, middle]))
    stage = _backdrop(card.size, glow, 5).copy()
    _stand(stage, who, (4, 26, wide - 4, high - 62))
    draw = ImageDraw.Draw(stage)
    draw.rectangle((0, high - 66, wide, high), fill=_mix(dark, NIGHT, .55))
    draw.text((wide / 2, high - 36), foot, font=_font("name", _fit(foot, "name", 54, wide - 28)), fill=WHITE, anchor="mm")
    draw.rounded_rectangle((-20, -20, 82, 64), 18, fill=INK)
    draw.text((44, 36), str(rating), font=_font("figure", 58), fill=light, anchor="mm")
    if left:
        draw.rounded_rectangle((wide - 74, 14, wide - 14, 124), 16, fill=GOLD)
        draw.text((wide - 44, 48), str(left), font=_font("figure", 58), fill=INK, anchor="mm")
        draw.text((wide - 44, 98), "OV", font=_font("figure", 38), fill=INK, anchor="mm")
    card.paste(stage, (0, 0), _round(card.size, (8, 8, wide - 9, high - 9), 18))
    card.putalpha(_round(card.size, (0, 0, wide - 1, high - 1), 24))
    card = card.resize(size, Image.LANCZOS)
    image.paste((0, 0, 0), (x + 3, y + 5), card.getchannel("A").point(lambda v: int(v * .5)))
    image.paste(card, (x, y), card)


def _fit(text, kind, size, room):
    while size > 20 and _font(kind, size).getlength(text) > room:
        size -= 2
    return size


# ── The table ────────────────────────────────────────────────────────────

def _table(a, b, seam):
    """Two colours of light meeting at a jagged seam. Returns it and the seam."""
    rng = random.Random(11)
    points, y = [], 0
    while y < HEIGHT + 60:
        points.append((seam + (18 if len(points) % 2 else -18) + rng.uniform(-13, 13) - (y - 640) * .10, y))
        y += rng.uniform(46, 96)
    gy, gx = np.mgrid[0:HEIGHT:2, 0:WIDTH:2]
    edge = np.interp(gy[:, 0], [p[1] for p in points], [p[0] for p in points])[:, None]
    fade = np.clip(1.08 - np.abs(gy - 640) / 900, .16, 1)
    rays = lambda cx, wave: .82 + .18 * (np.sin(np.arctan2(gy - 640, gx - cx) * wave) > 0)
    left = np.array(_bright(a)) * (np.clip(.70 - np.hypot(gx - 330, gy - 640) / 1250, .10, .7) * fade * rays(330, 18))[..., None]
    right = np.array(_bright(b)) * (np.clip(.70 - np.hypot(gx - 950, gy - 640) / 1250, .10, .7) * fade * rays(950, 18))[..., None]
    near = np.abs(gx - edge)
    art = np.where((gx < edge)[..., None], left, right) + np.array(NIGHT)
    art += np.array([255, 236, 190]) * (np.exp(-near / 16) * .55 + np.exp(-near / 70) * .20)[..., None]
    table = Image.fromarray(art.clip(0, 255).astype(np.uint8)).resize((WIDTH, HEIGHT), Image.BICUBIC)
    draw = ImageDraw.Draw(table)
    draw.line(points, fill=(255, 226, 150), width=9, joint="curve")
    draw.line(points, fill=WHITE, width=4, joint="curve")
    for _ in range(70):                 # sparks off the seam
        y = rng.uniform(300, 960)
        x = np.interp(y, [p[1] for p in points], [p[0] for p in points]) + rng.gauss(0, 60)
        r = rng.uniform(1.2, 4)
        draw.ellipse((x - r, y - r, x + r, y + r), fill=(255, 214, 130))
    return table, lambda at: float(np.interp(at, [p[1] for p in points], [p[0] for p in points]))


def _shade(image, box, alpha, r=0):
    mask = _round(image.size, box, r).point(lambda v: int(v * alpha))
    image.paste(NIGHT, (0, 0), mask)


def _team(image, team, colour, note, side, logo):
    """A captain's own team, in the top corner."""
    left = side == "left"
    draw = ImageDraw.Draw(image)
    x = (lambda v: v) if left else (lambda v: WIDTH - v)
    cx, cy, r = x(94), 92, 58
    disc = _round(((r * 2 + 4) * 4,) * 2, (0, 0, (r * 2 + 4) * 4 - 1, (r * 2 + 4) * 4 - 1), 999).resize((r * 2 + 4,) * 2, Image.LANCZOS)
    image.paste(WHITE, (cx - r - 2, cy - r - 2), disc)
    if logo:
        mark = logo.copy()
        mark.thumbnail((r * 2 - 14,) * 2, Image.LANCZOS)
        image.paste(mark, (cx - mark.width // 2, cy - mark.height // 2), mark)
    else:
        ink = colour if _light(colour) < 130 else _mix(colour, INK, .7)
        draw.text((cx, cy), team[0], font=_font("figure", _fit(team[0], "figure", 56, r * 1.6)), fill=ink, anchor="mm")
    words, anchor = team[1].upper().split(), "ls" if left else "rs"
    lines = [" ".join(words[:-1]), words[-1]] if len(words) > 1 else words
    for i, line in enumerate(lines):
        _write(draw, x(170), (82, 134)[i] if len(lines) == 2 else 108, line, "name", 56, WHITE, anchor=anchor, width=236)
    _write(draw, x(36), 206, note, "text", 42, SOFT, anchor=anchor, width=370)


def render_live(view, logos=(None, None)):
    """The board before an over. ``view`` is ``cipl_card_image.live_view``'s,
    with ``hand``: ``[[name, rating, None] …]`` still to bat, and ``pool``: the
    other bowlers, with their overs left third."""
    a, b = paints(view["colours"])
    chase, won = view.get("c"), view.get("w")
    seam = 640 if won is None else 640 + (max(8, min(92, won)) - 50) * 3.2
    image, at = _table(a, b, seam)

    # The score.
    fall = np.interp(np.arange(HEIGHT), [0, 226, 330], [246, 226, 0]).astype(np.uint8)
    image.paste(NIGHT, (0, 0), Image.fromarray(np.repeat(fall[:, None], WIDTH, 1)))
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, WIDTH // 2, 9), fill=_bright(a))
    draw.rectangle((WIDTH // 2, 0, WIDTH, 9), fill=_bright(b))
    _team(image, view["a"], a, "BATTING", "left", logos[0])
    _team(image, view["b"], b, f"MADE {view['inn1'][0]}/{view['inn1'][1]}" if chase else "BOWLING", "right", logos[1])
    draw = ImageDraw.Draw(image)
    draw.text((640, 164), f"{view['s'][0]}/{view['s'][1]}", font=_font("figure", 186), fill=WHITE, anchor="ms")
    _write(draw, 640, 216, f"OVER {view['o']} OF {view['n']}", "text", 44, SOFT, anchor="ms")

    # The two cards.
    striker, bowler = view["bat"][0], view["bowl"][0]
    rate = f"SR {round(striker['r'] * 100 / striker['b'])}" if striker["b"] else "NEW IN"
    done = bowler["b"]
    econ = f"ECON {bowler['r'] * 6 / done:.1f}" if done else "FIRST SPELL"
    overs = f"{done // 6}{'.' + str(done % 6) if done % 6 else ''} OVER{'' if done == 6 else 'S'}"
    size = (476, 623)
    _lay(image, _hero(bowler["n"], bowler["rt"], "BOWL", f"{bowler['w']}/{bowler['r']}", [overs, econ], b), (964, 640), size, -4,
         _tier(bowler["rt"])[1])
    _lay(image, _hero(striker["n"], striker["rt"], "BAT", str(striker["r"]), [f"{striker['b']} BALL{'' if striker['b'] == 1 else 'S'}", rate],
                      a, tag="ON STRIKE"), (316, 640), size, 4, _tier(striker["rt"])[1])

    # What the chase needs, on the seam.
    draw = ImageDraw.Draw(image)
    if chase:
        words = [("NEED ", SOFT), (str(chase["need"]), GOLD), (" FROM ", SOFT), (str(chase["balls"]), WHITE)]
    else:
        words = [("HEADING FOR ", SOFT), (str(view["p"] or "-"), GOLD)]
    font = _font("figure", 68)
    length = sum(font.getlength(t) for t, _ in words)
    _shade(image, (640 - length / 2 - 40, 236, 640 + length / 2 + 40, 318), .92, 41)
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((640 - length / 2 - 40, 236, 640 + length / 2 + 40, 318), 41, outline=GOLD, width=4)
    x = 640 - length / 2
    for text, colour in words:
        draw.text((x, 301), text, font=font, fill=colour, anchor="ls")
        x += font.getlength(text)
    if won is not None:
        cx, cy, r = 640, 640, 74
        for grow, fill in ((10, INK), (5, GOLD), (0, INK)):
            hexagon = Image.new("L", (720, 720))
            ImageDraw.Draw(hexagon).polygon([(360 + (r + grow) * 4 * math.cos(math.radians(d)),
                                              360 + (r + grow) * 4.48 * math.sin(math.radians(d))) for d in range(30, 390, 60)], fill=255)
            image.paste(fill, (cx - 90, cy - 90), hexagon.resize((180, 180), Image.LANCZOS))
        draw = ImageDraw.Draw(image)
        draw.text((cx, cy - 12), f"{won}%", font=_font("figure", 62), fill=WHITE, anchor="mm")
        draw.text((cx, cy + 34), f"{view['a'][0]} WIN", font=_font("figure", 32), fill=GOLD, anchor="mm")

    # The other batter, and the last over.
    under = Image.new("L", image.size)
    ImageDraw.Draw(under).rectangle((0, 985, WIDTH, HEIGHT), fill=248)
    image.paste(NIGHT, (0, 0), under)
    draw = ImageDraw.Draw(image)
    if len(view["bat"]) > 1:
        other = view["bat"][1]
        _mini(image, 32, 1004, (92, 114), other["n"], other["rt"], "BAT")
        draw = ImageDraw.Draw(image)
        _write(draw, 142, 1044, "OTHER END", "text", 36, DIM)
        long = _write(draw, 142, 1102, other["n"].upper(), "name", 56, WHITE, width=300)
        _write(draw, 158 + long, 1102, f"{other['r']} ({other['b']})", "figure", 54, _bright(a), width=590 - 158 - long + 40)
    if view["l"]:
        balls = view["l"]
        step = min(82, 560 / len(balls))
        left = WIDTH - 32 - step * len(balls) + (step - 72)
        _write(draw, WIDTH - 32, 1036, "LAST OVER", "text", 36, DIM, anchor="rs")
        for i, ball in enumerate(balls):
            out = ball == "W" or ball.endswith("+W")
            fill = RED if out else {"4": BLUE, "6": PURPLE, "0": (46, 50, 62)}.get(ball, (232, 236, 243))
            text = "•" if ball == "0" else "W" if out else ball
            x = left + i * step
            wide = int(min(72, step - 6))
            tile = Image.new("L", (wide * 4, 272))
            ImageDraw.Draw(tile).rounded_rectangle((0, 0, wide * 4 - 1, 271), 52, fill=255)
            image.paste(fill, (round(x), 1050), tile.resize((wide, 68), Image.LANCZOS))
            draw.text((x + wide / 2, 1084), text, font=_font("figure", _fit(text, "figure", 50, wide - 10)), fill=_on(fill), anchor="mm")

    # The cards still in hand.
    for side, cards, title, colour in (("left", view["hand"], "STILL TO BAT", a), ("right", view["pool"], "BOWLERS LEFT", b)):
        edge = 32 if side == "left" else 656
        draw = ImageDraw.Draw(image)
        draw.rectangle((edge, 1146, edge + 592, 1150), fill=_bright(colour))
        _write(draw, edge, 1192, title, "figure", 40, WHITE)
        more = len(cards) - 5
        if more > 0:
            _write(draw, edge + 592, 1192, f"+{more} MORE", "text", 36, DIM, anchor="rs")
        for i, (name, rating, left) in enumerate(cards[:5]):
            _mini(image, edge + i * 120, 1208, (112, 158), name, rating, _name_of(name)[1].upper(), left=left)

    # Whose pick it is.
    asked, colour = (view["b"], b) if view["turn"] in (BOWLER, PLAN) else (view["a"], a)
    words = {BOWLER: "PICK YOUR BOWLER", PLAN: "PICK YOUR BOWLING PLAN", BAT: "PICK YOUR APPROACH"}.get(view["turn"])
    if words:
        image.paste(_slope((WIDTH, 104), [_mix(colour, WHITE, .16), _mix(colour, INK, .30)], 0), (0, HEIGHT - 104))
        _write(ImageDraw.Draw(image), 640, HEIGHT - 32, f"{asked[1].upper()}, {words}", "figure", 62, _on(colour), anchor="ms", width=1200)
    return image
