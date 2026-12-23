"""Test cards, drawn as an old hand-operated ground scoreboard.

Painted timber boards, white lettering, numbers on tin plates. A ball stands for
each day and wears as the match goes on: red, or pink for a day-night Test. A
Grand Final swaps the green paint for black and gold and hangs the Mace on the
board.

Drawn from archived data only, so ``/lsc`` can redraw a card at any time.
"""

import io
import random
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

FONTS = Path(__file__).resolve().parents[1] / "assets" / "fonts"
FACES = {"plate": "Anton-Regular.ttf", "sign": "BebasNeue-Regular.ttf"}
FALLBACK = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"

W, EDGE = 1600, 58
DAYS = 5
#: Leather new, leather old, seam.
RED = (166, 22, 40), (112, 66, 50), (240, 226, 200)
PINK = (232, 52, 124), (158, 92, 104), (30, 24, 30)
TIN, DIGIT, BULB = (13, 16, 15), "#F8F5EA", "#FFC83A"

GREEN = {"board": (19, 60, 46), "panel": (12, 41, 31), "line": (52, 98, 80),
         "paint": "#F4F1E6", "title": "#F4F1E6", "soft": "#A9C4B5", "win": (138, 20, 36), "edge": (236, 232, 218)}
MACE = {"board": (33, 27, 20), "panel": (20, 16, 11), "line": (92, 74, 42),
        "paint": "#F6EEDB", "title": "#F3CC6C", "soft": "#BBA67C", "win": (138, 20, 36), "edge": (214, 170, 84)}
#: The two sides when their own colours are missing, too dark or too alike, and a
#: draw. Checked for colour-blind readers on both boards.
SIDES, LEVEL = ((217, 130, 43), (57, 135, 229)), (214, 208, 188)


# ── lettering ────────────────────────────────────────────────────────

@lru_cache(maxsize=256)
def _face(name, size):
    try:
        return ImageFont.truetype(str(FONTS / FACES[name]) if name in FACES else name, size)
    except OSError:
        return ImageFont.load_default(size=size)


@lru_cache(maxsize=4096)
def _has(name, char):
    face = _face(name, 40)
    return char.isspace() or bytes(face.getmask(char)) != bytes(face.getmask("\uffff"))


def _font(name, size, text):
    """The sign face, or DejaVu for a name written in letters it lacks."""
    if all(_has(name, c) for c in set(text)):
        return _face(name, size)
    return _face(FALLBACK, round(size * 0.74))


def _text(d, x, y, text, size, fill, *, face="sign", anchor="lm", width=None):
    """Write one line, shrinking and then cutting it to fit. Returns its width."""
    text = " ".join(str(text).split()).upper()
    font, floor = _font(face, size, text), int(size * 0.68)
    while width and font.getlength(text) > width and size > floor:
        size -= 1
        font = _font(face, size, text)
    if width and font.getlength(text) > width:
        while text and font.getlength(text + "...") > width:
            text = text[:-1]
        text = text.rstrip() + "..."
    d.text((x, y), text, font=font, fill=fill, anchor=anchor)
    return font.getlength(text)


# ── the board and what hangs on it ───────────────────────────────────

@lru_cache(maxsize=8)
def _timber(height, final):
    """Horizontal painted boards with a faint grain."""
    theme, rng = (MACE if final else GREEN), random.Random(11)
    img = Image.new("RGB", (W, height), theme["board"])
    d, plank = ImageDraw.Draw(img), 64
    for y in range(0, height, plank):
        lift = rng.uniform(0.93, 1.07)
        d.rectangle((0, y, W, y + plank), fill=tuple(int(c * lift) for c in theme["board"]))
        for _ in range(16):
            gy, gx, shade = y + rng.randrange(6, plank - 4), rng.randrange(-200, W), rng.choice((0.94, 1.05))
            d.line((gx, gy, gx + rng.randrange(150, 620), gy),
                   fill=tuple(int(c * lift * shade) for c in theme["board"]))
        d.line((0, y, W, y), fill=tuple(int(c * 1.28) for c in theme["board"]), width=2)
        d.line((0, y + plank - 2, W, y + plank - 2),
               fill=tuple(int(c * 0.55) for c in theme["board"]), width=3)
    # Floodlight from above, darker toward the ground.
    shade = Image.linear_gradient("L").resize((W, height)).point(lambda v: 255 - int(v * 0.34))
    return ImageChops.multiply(img, Image.merge("RGB", (shade,) * 3))


def _board(height, final):
    img, theme = _timber(height, final).copy(), MACE if final else GREEN
    d = ImageDraw.Draw(img)
    d.rectangle((20, 20, W - 21, height - 21), outline=theme["edge"], width=5)
    d.rectangle((31, 31, W - 32, height - 32), outline=theme["line"], width=2)
    for x in (42, W - 43):
        for y in (42, height - 43):
            d.ellipse((x - 5, y - 5, x + 5, y + 5), fill=theme["edge"])
    return img, d, theme


def _panel(d, box, theme):
    d.rectangle(box, fill=theme["panel"], outline=theme["line"], width=2)


def _plates(img, right, y, value, height, slots=0):
    """Tin number plates ending at ``right``. Empty slots stay blank."""
    d, value = ImageDraw.Draw(img), str(value)
    w, gap = round(height * 0.64), max(4, height // 22)
    chars = value.rjust(max(slots, len(value)))
    x = left = right - len(chars) * (w + gap) + gap
    face = _face("plate", round(height * 0.74))
    for c in chars:
        d.rectangle((x + 4, y + 6, x + w + 4, y + height + 6), fill=(5, 12, 9))
        d.rectangle((x, y, x + w, y + height), fill=TIN, outline=(70, 76, 73), width=2)
        d.rectangle((x + 3, y + 3, x + w - 3, y + height // 2), fill=(29, 33, 31))
        for hx in (x + w * 0.25, x + w * 0.75):
            d.ellipse((hx - 3, y + 7, hx + 3, y + 13), fill=(120, 126, 122))
        if c != " ":
            d.text((x + w / 2, y + height * 0.53), c, font=face, fill=DIGIT, anchor="mm")
        x += w + gap
    return left


@lru_cache(maxsize=32)
def _ball(size, wear, pink=False):
    """A cricket ball, from shiny new (0) to scuffed (1)."""
    n, rng = size * 4, random.Random(int(wear * 100) + 3)
    new, old, stitch = PINK if pink else RED
    img = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    base = [a + (b - a) * wear for a, b in zip(new, old)]
    for i in range(40):                                # shading, dark rim to lit side
        t = i / 39
        r, k = n * (0.5 - 0.42 * t), 0.45 + 0.75 * t ** 0.7
        cx, cy = n * (0.5 - 0.10 * t), n * (0.5 - 0.12 * t)
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=tuple(min(255, int(c * k)) for c in base))
    if wear < 0.75:                                    # the shine goes first
        glow = Image.new("RGBA", (n, n), (255, 255, 255, 0))
        ImageDraw.Draw(glow).ellipse((n * 0.22, n * 0.14, n * 0.46, n * 0.30),
                                     fill=(255, 255, 255, int(170 * (1 - wear / 0.75))))
        img.alpha_composite(glow.filter(ImageFilter.GaussianBlur(n * 0.035)))
    for _ in range(int(60 * wear)):
        x, y, r = rng.uniform(.14, .82) * n, rng.uniform(.14, .82) * n, rng.uniform(.006, .022) * n
        d.ellipse((x - r * 2, y - r, x + r * 2, y + r), fill=(196, 160, 128, 120))
    seam = tuple(int(c * (1 - 0.25 * wear)) for c in stitch)
    seams = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    sd = ImageDraw.Draw(seams)
    for off in (-0.045, 0.0, 0.045):
        sd.arc((n * (0.36 + off), -n * 0.30, n * (1.56 + off), n * 1.30), 105, 255,
               fill=seam, width=max(2, round(n * (0.010 if off else 0.016))))
    for i in range(13):
        y = n * (0.08 + i * 0.07)
        x = n * 0.96 - n * 0.60 * (1 - ((y / n - 0.5) / 0.80) ** 2) ** 0.5
        for off in (-0.075, 0.03):
            sd.line((x + n * off, y - n * 0.012, x + n * (off + 0.045), y + n * 0.012),
                    fill=seam, width=max(2, round(n * 0.013)))
    mask = Image.new("L", (n, n), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, n - 1, n - 1), fill=255)
    img.alpha_composite(seams)
    img.putalpha(mask)
    return img.resize((size, size), Image.LANCZOS)


@lru_cache(maxsize=2)
def _mace(height):
    """The Championship Mace: a ball held by stumps on a gold shaft."""
    n, k = height * 3, 3
    w = round(n * 0.34)
    img = Image.new("RGBA", (w, n), (0, 0, 0, 0))
    d, mid = ImageDraw.Draw(img), w / 2
    gold = ((122, 84, 24), (246, 208, 112), (178, 128, 44))

    def bar(half, y0, y1):
        for x in range(int(mid - half), int(mid + half) + 1):
            t = (x - mid + half) / (2 * half)
            a, b, u = (gold[0], gold[1], t / .4) if t < .4 else (gold[1], gold[2], (t - .4) / .6)
            d.line((x, y0, x, y1), fill=tuple(int(p + (q - p) * u) for p, q in zip(a, b)))
    bar(n * 0.030, n * 0.40, n * 0.95)
    for y in (0.40, 0.47, 0.62, 0.77):
        bar(n * 0.052, n * y, n * (y + 0.024))
    bar(n * 0.085, n * 0.94, n * 0.985)
    for dx in (-0.095, 0, 0.095):                       # the stumps
        for i in range(5 * k):
            d.line((mid + n * dx * 0.35 + i - 2 * k, n * 0.41, mid + n * dx * 1.25 + i - 2 * k, n * 0.13),
                   fill=gold[1] if k <= i < 3 * k else gold[2])
    img = img.resize((w // 3, height), Image.LANCZOS)
    size = round(height * 0.26)
    ball = _ball(size, 0.0)
    img.alpha_composite(ball, ((img.width - size) // 2, round(height * 0.02)))
    return img


def _picture(img, png, box, *, align="centre"):
    """Fit an uploaded image inside ``box``. False when there is none."""
    if not png:
        return False
    try:
        art = Image.open(io.BytesIO(png)).convert("RGBA")
        x0, y0, x1, y1 = (round(v) for v in box)
        art.thumbnail((x1 - x0, y1 - y0), Image.LANCZOS)
        img.paste(art, (x0 + (x1 - x0 - art.width) // 2, y0 + (y1 - y0 - art.height) // 2), art)
        return True
    except Exception:
        return False


def _crest(img, d, png, cx, cy, size, name, colour):
    """The side's badge, or its initials on a painted disc of its colour."""
    half = size / 2
    if _picture(img, png, (cx - half, cy - half, cx + half, cy + half)):
        return
    disc = Image.new("L", (size * 4, size * 4), 0)
    ImageDraw.Draw(disc).ellipse((0, 0, size * 4 - 1, size * 4 - 1), fill=255)
    rgb = _rgb(colour)
    img.paste(Image.new("RGB", (size, size), rgb), (round(cx - half), round(cy - half)),
              disc.resize((size, size), Image.LANCZOS))
    ink = "#14201B" if sum(c * k for c, k in zip(rgb, (.299, .587, .114))) > 160 else "#FFFFFF"
    letters = "".join(w[0] for w in str(name).split())[:3] or "?"
    _text(d, cx, cy + size * 0.03, letters, round(size * 0.48), ink, anchor="mm", width=size * 0.8)


def _rgb(value, default=(150, 158, 152)):
    if isinstance(value, tuple):
        return value
    value = str(value or "").lstrip("#")
    try:
        return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4)) if len(value) == 6 else default
    except ValueError:
        return default


def _lab(rgb):
    """OKLab, where distance is how different two colours look."""
    r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
               for c in (v / 255 for v in rgb))
    l, m, s = (max(0.0, v) ** (1 / 3) for v in (
        0.4122 * r + 0.5363 * g + 0.0515 * b, 0.2119 * r + 0.6807 * g + 0.1074 * b,
        0.0883 * r + 0.2817 * g + 0.6300 * b))
    return (0.2105 * l + 0.7936 * m - 0.0041 * s, 1.9780 * l - 2.4286 * m + 0.4506 * s,
            0.0259 * l + 0.7828 * m - 0.8087 * s)


def _apart(a, b):
    return 100 * sum((p - q) ** 2 for p, q in zip(_lab(a), _lab(b))) ** 0.5


def _sides(visuals):
    """One colour a side: their own when the two can be told apart on the board."""
    own = [_rgb(visuals.get(f"colour{side}"), None) for side in (0, 1)]
    board = GREEN["panel"]
    if None in own or _apart(*own) < 18 or min(_apart(c, board) for c in own) < 22 or min(
            _apart(c, LEVEL) for c in own) < 12:
        return SIDES
    return tuple(own)


def _png(img):
    out = io.BytesIO()
    img.save(out, "PNG", compress_level=6)
    return out.getvalue()


def _sign(img, d, theme, final, title, line, ball=None):
    """The painted name board across the top of every card."""
    x = EDGE + 6
    if _picture(img, _logo(), (x, 48, x + 150, 198)):
        x += 178
    _text(d, x, 98, title, 96, theme["title"], face="plate", width=W - x - 260)
    _text(d, x, 176, line, 42, theme["soft"], width=W - x - 260)
    if final:
        mace = _mace(176)
        img.paste(mace, (W - EDGE - 80 - mace.width // 2, 40), mace)
    else:
        ball = ball or _ball(140, 0.0)
        img.paste(ball, (W - EDGE - 152, 53), ball)
    d.line((EDGE, 214, W - EDGE, 214), fill=theme["edge"], width=4)


@lru_cache(maxsize=1)
def _logo():
    try:
        return (FONTS.parent / "logo.png").read_bytes()
    except OSError:
        return None


# ── the match poster ─────────────────────────────────────────────────

def _score_note(inn):
    if inn["declared"]:
        return f"{inn['wickets']} wkts dec"
    return "all out" if inn["all_out"] else f"for {inn['wickets']}"


def _blank_note(p, side, turn, played):
    """What a board says where there is no score."""
    if not p.get("live"):
        return "did not bat" if p["winner"] is None or p["forfeit"] else "not needed"
    return "yet to bat" if turn == 0 and not played else ""


def _scores(img, d, theme, p, visuals, y):
    """Two sides down, two innings across: the board itself."""
    colours = _sides(visuals)
    _panel(d, (EDGE, y, W - EDGE, y + 474), theme)
    ends = (1130, 1500)
    for x, label in zip(ends, ("1st innings", "2nd innings")):
        _text(d, x, y + 34, label, 38, theme["soft"], anchor="rm")
    for side in (0, 1):
        top, name = y + 62 + side * 206, p["sides"][side]
        d.line((EDGE + 20, top, W - EDGE - 20, top), fill=theme["line"], width=2)
        colour = colours[side]
        d.rectangle((EDGE + 2, top + 2, EDGE + 14, top + 203), fill=colour)
        _crest(img, d, visuals.get(f"logo{side}"), EDGE + 94, top + 103, 122, name, colour)
        _text(d, EDGE + 176, top + 90, name, 76, theme["paint"], width=630)
        won = p["winner"] == side
        _text(d, EDGE + 176, top + 150, " · ".join(v for v in ("Winners" if won else "", p["captains"][side]) if v), 38,
              BULB if won else theme["soft"], width=630)
        played = [i for i in p["innings"] if i["side"] == side]
        for k, end in enumerate(ends):
            if k < len(played):
                inn = played[k]
                _plates(img, end, top + 22, inn["runs"], 118, 3)
                note = _score_note(inn) + f"  ({inn['overs']})" + ("  f/o" if inn["follow_on"] else "")
                _text(d, end, top + 172, note, 36, BULB if inn.get("live") else theme["paint"],
                      anchor="rm", width=330)
            else:
                _plates(img, end, top + 22, "", 118, 3)
                _text(d, end, top + 172, _blank_note(p, side, k, played), 36, theme["soft"], anchor="rm")
    return y + 474


def _verdict(img, d, theme, p, y):
    """The result on a painted plank, and under it how close it was."""
    drawn, note = p["winner"] is None, p.get("note")
    fill = (233, 226, 203) if drawn else theme["win"]
    ink, height = "#1B2A23" if drawn else "#FFF6E2", 156 if note else 112
    d.rectangle((EDGE + 5, y + 7, W - EDGE + 5, y + height + 7), fill=(5, 12, 9))
    d.rectangle((EDGE, y, W - EDGE, y + height), fill=fill)
    d.rectangle((EDGE + 8, y + 8, W - EDGE - 8, y + height - 8), outline=ink, width=2)
    _text(d, W / 2, y + 57, p["result"], 74, ink, face="plate", anchor="mm", width=W - 2 * EDGE - 70)
    if note:
        _text(d, W / 2, y + 121, note, 42, ink, anchor="mm", width=W - 2 * EDGE - 70)
    return y + height


def _best(img, d, theme, p, y):
    """Each side's three best scores and spells of the match."""
    height, half = 420, (W - 2 * EDGE - 24) // 2
    tag = {1: "1st", 2: "2nd"}
    for side in (0, 1):
        x = EDGE + side * (half + 24)
        _panel(d, (x, y, x + half, y + height), theme)
        _text(d, x + 26, y + 38, p["sides"][side], 44, theme["paint"], width=half - 52)
        bats = [(r, tag[i["turn"]]) for i in p["innings"] if i["side"] == side for r in i["batters"]]
        bowls = [(r, tag[i["turn"]]) for i in p["innings"] if i["side"] != side for r in i["bowlers"]]
        bats.sort(key=lambda v: (-v[0]["runs"], v[0]["balls"]))
        bowls.sort(key=lambda v: (-v[0]["wickets"], v[0]["runs"]))
        row = y + 90
        for rows, show in ((bats, lambda r: (f"{r['runs']}{'' if r['out'] else '*'}", f"{r['balls']} balls")),
                           (bowls, lambda r: (f"{r['wickets']}/{r['runs']}", f"{r['overs']} ov"))):
            d.line((x + 20, row - 24, x + half - 20, row - 24), fill=theme["line"], width=2)
            for r, turn in rows[:3]:
                figure, small = show(r)
                _text(d, x + 26, row + 6, turn, 28, theme["soft"])
                star = r["name"] == p["potm_name"] and side == p["potm_side"]
                _text(d, x + 82, row + 5, r["name"], 42, BULB if star else theme["paint"], width=350)
                _text(d, x + half - 150, row + 4, figure, 44, BULB if star else theme["paint"],
                      face="plate", anchor="rm")
                _text(d, x + half - 26, row + 6, small, 32, theme["soft"], anchor="rm", width=112)
                row += 53
            row = y + 90 + 176
    return y + height


def _marks(d, theme, cx, y, winners, colours):
    """A painted dot for each session of a day, in the colour of who won it: empty
    when it was shared, a dash when there was hardly any play."""
    for k, winner in enumerate(winners):
        x = cx + (k - (len(winners) - 1) / 2) * 34
        if winner == "rain":
            d.line((x - 9, y, x + 9, y), fill=theme["soft"], width=4)
            continue
        d.ellipse((x - 11, y - 11, x + 11, y + 11), outline=theme["soft"], width=2,
                  fill=theme["panel"] if winner is None else colours[winner])


def _days(img, d, theme, p, visuals, y):
    """A ball for each day, wearing as the match goes on."""
    step, sessions = (W - 2 * EDGE) / DAYS, any(day.get("sessions") for day in p["days"])
    d.line((EDGE + step / 2, y + 62, W - EDGE - step / 2, y + 62), fill=theme["line"], width=4)
    for i in range(DAYS):
        cx = round(EDGE + step * (i + 0.5))
        day = p["days"][i] if i < len(p["days"]) else None
        if day:
            ball = _ball(96, i / (DAYS - 1), bool(p.get("pink")))
            img.paste(ball, (cx - 48, y + 14), ball)
        else:
            d.ellipse((cx - 34, y + 28, cx + 34, y + 96), fill=theme["panel"], outline=theme["line"], width=3)
        last = bool(day and day.get("final"))
        _text(d, cx, y + 138, f"Day {i + 1}", 36, theme["soft"], anchor="mm")
        _text(d, cx, y + 180, day["line"] if day else "No play", 44,
              BULB if last else theme["paint"] if day else theme["soft"], anchor="mm", width=step - 20)
        if day and sessions:
            _marks(d, theme, cx, y + 226, day.get("sessions") or (), _sides(visuals))
    if sessions:
        won = [w for day in p["days"] for w in day.get("sessions") or ()]
        _text(d, W / 2, y + 268, f"Sessions won: {p['sides'][0]} {won.count(0)} · {p['sides'][1]} "
              f"{won.count(1)} · shared {won.count(None)}", 36, theme["soft"], anchor="mm",
              width=W - 2 * EDGE)
    return y + (290 if sessions else 206)


def _player(img, d, theme, p, visuals, y):
    """Player of the match, hung on the bottom of the board."""
    _panel(d, (EDGE, y, W - EDGE, y + 236), theme)
    x = EDGE + 30
    if _picture(img, visuals.get("card") or visuals.get("photo"), (x, y + 12, x + 170, y + 224)):
        x += 200
    _text(d, x, y + 48, "Player of the match", 40, BULB)
    _text(d, x, y + 124, p["potm_name"], 92, theme["paint"], face="plate", width=1030 - x)
    _text(d, x, y + 194, p["sides"][p["potm_side"]], 40, theme["soft"], width=1030 - x)
    cells = [c for c in p["potm_cells"]][:2]
    for (value, label), right in zip(reversed(cells), (W - EDGE - 40, W - EDGE - 300)):
        _text(d, right, y + 104, value, 88, theme["paint"], face="plate", anchor="rm", width=220)
        _text(d, right, y + 182, label, 36, theme["soft"], anchor="rm", width=220)
    return y + 236


def poster(p, visuals=None):
    """The match card. ``p`` is ``mtest_scorecard.summary_card``'s payload."""
    visuals, final, gap = visuals or {}, bool(p.get("final")), 24
    height = 238 + 474 + 112 + 420 + 206 + 236 + 5 * gap + 34
    if not p.get("potm_name"):
        height -= 236 + gap
    height += 44 * bool(p.get("note")) + 84 * any(day.get("sessions") for day in p["days"])
    img, d, theme = _board(height, final)
    _sign(img, d, theme, final, p["title"], p.get("mace") or p["place"],
          _ball(140, 0.0, bool(p.get("pink"))))
    y = _scores(img, d, theme, p, visuals, 238) + gap
    y = _verdict(img, d, theme, p, y) + gap
    y = _best(img, d, theme, p, y) + gap
    y = _days(img, d, theme, p, visuals, y) + gap
    if p.get("potm_name"):
        _player(img, d, theme, p, visuals, y)
    return _png(img)


# ── the board at Stumps ──────────────────────────────────────────────

def _sessions(d, theme, p, visuals, y):
    """The three sessions of the day, each under the colour of who won it."""
    colours, gap, height = _sides(visuals), 24, 172
    wide = (W - 2 * EDGE - 2 * gap) / 3
    for k, s in enumerate(p["sessions"][:3]):
        x = EDGE + k * (wide + gap)
        _panel(d, (x, y, x + wide, y + height), theme)
        d.rectangle((x + 2, y + 2, x + wide - 2, y + 14),
                    fill=theme["line"] if s["winner"] is None else colours[s["winner"]])
        _text(d, x + 24, y + 46, s["name"], 38, theme["soft"])
        _text(d, x + wide - 24, y + 46, s["overs"], 34, theme["soft"], anchor="rm")
        _text(d, x + 24, y + 94, s["score"], 54, theme["paint"], face="plate", width=wide - 48)
        _text(d, x + 24, y + 146, s["verdict"], 36, theme["paint"], width=wide - 48)
    return y + height


def _pair(img, d, theme, p, y):
    """Who is batting overnight, beside the best of the day."""
    height, half = 232, (W - 2 * EDGE - 24) // 2
    for k, (title, rows, foot) in enumerate(((p["crease_title"], p["crease"], p["crease_foot"]),
                                             ("Best of the day", p["best"], p["best_foot"]))):
        x = EDGE + k * (half + 24)
        _panel(d, (x, y, x + half, y + height), theme)
        _text(d, x + 26, y + 38, title, 38, BULB)
        for i, (name, figure, small) in enumerate(rows[:2]):
            mid = y + 94 + i * 54
            _text(d, x + 26, mid + 2, name, 46, theme["paint"], width=half - 330)
            _text(d, x + half - 158, mid, figure, 46, theme["paint"], face="plate", anchor="rm")
            _text(d, x + half - 26, mid + 2, small, 32, theme["soft"], anchor="rm", width=118)
        if rows:
            _text(d, x + 26, y + height - 30, foot, 34, theme["soft"], width=half - 52)
        else:
            _text(d, x + 26, y + 122, foot, 46, theme["paint"], width=half - 52)
    return y + height


def _odds(d, theme, p, visuals, y):
    """Who wins from here: one bar in three parts, every share written out."""
    height, x0, x1 = 142, EDGE + 26, W - EDGE - 26
    _panel(d, (EDGE, y, W - EDGE, y + height), theme)
    colours = _sides(visuals)
    parts = [(p["odds"][0], colours[0]), (p["odds"][1], LEVEL), (p["odds"][2], colours[1])]
    names = (p["codes"][0], "Draw", p["codes"][1])
    for (share, colour), name, anchor, x in zip(parts, names, "lmr", (x0, W / 2, x1)):
        label = f"{name} {share}%"
        size = _font("sign", 46, label.upper()).getlength(label.upper())
        left = x if anchor == "l" else x - size / 2 - 20 if anchor == "m" else x - size - 40
        d.ellipse((left, y + 30, left + 26, y + 56), fill=colour)
        _text(d, left + 40, y + 45, label, 46, theme["paint"])
    gap, shown = 8, [q for q in parts if q[0] > 0]
    room, x = x1 - x0 - gap * (len(shown) - 1), float(x0)
    for share, colour in shown:
        end = x + room * share / 100
        d.rounded_rectangle((round(x), y + 78, max(round(x) + 8, round(end)), y + 118), 8, fill=colour)
        x = end + gap
    return y + height


def _sky(d, x, y, kind, ink):
    """A little sun, cloud or shower, ``x`` being its middle."""
    cloud = lambda dx, dy: [d.ellipse((x + a + dx, y + b + dy, x + a + dx + w, y + b + dy + w), fill=ink)
                            for a, b, w in ((-26, -6, 26), (-12, -18, 32), (6, -6, 24))] + [
        d.rectangle((x - 14 + dx, y + 4 + dy, x + 18 + dx, y + 19 + dy), fill=ink)]
    if kind in ("sun", "part"):
        dx, dy, r = (-12, -8, 11) if kind == "part" else (0, 0, 14)
        for k in range(8):
            a, b = ((1, 0), (.7, .7), (0, 1), (-.7, .7), (-1, 0), (-.7, -.7), (0, -1), (.7, -.7))[k]
            d.line((x + dx + a * (r + 5), y + dy + b * (r + 5), x + dx + a * (r + 12), y + dy + b * (r + 12)),
                   fill=BULB, width=4)
        d.ellipse((x + dx - r, y + dy - r, x + dx + r, y + dy + r), fill=BULB)
    if kind != "sun":
        cloud(4 if kind == "part" else 0, 4 if kind == "part" else -4 if kind == "rain" else 0)
    if kind == "rain":
        for k in (-14, 0, 14):
            d.line((x + k + 4, y + 20, x + k - 4, y + 32), fill="#7FB4E6", width=4)


def stumps(p, visuals=None):
    """The board at the end of a day. ``p`` is ``mtest_scorecard.stumps_payload``'s."""
    visuals, final, gap = visuals or {}, bool(p.get("final")), 24
    odds, rows = p.get("odds"), bool(p["sessions"])
    height = (238 + 474 + 112 + 232 + 64 + 4 * gap + 40 + 44 * bool(p.get("note"))
              + rows * (172 + gap) + bool(odds) * (142 + gap))
    img, d, theme = _board(height, final)
    _sign(img, d, theme, final, p["title"], p["place"],
          _ball(140, (p["day"] - 1) / (DAYS - 1), bool(p.get("pink"))))
    y = _scores(img, d, theme, p, visuals, 238) + gap
    y = _verdict(img, d, theme, p, y) + gap
    if rows:
        y = _sessions(d, theme, p, visuals, y) + gap
    y = _pair(img, d, theme, p, y) + gap
    if odds:
        y = _odds(d, theme, p, visuals, y) + gap
    kind, tomorrow, clock = p["foot"]
    _sky(d, EDGE + 40, y + 32, kind, theme["paint"])
    _text(d, EDGE + 88, y + 34, tomorrow, 42, theme["paint"], width=880)
    _text(d, W - EDGE - 10, y + 34, clock, 42, theme["soft"], anchor="rm", width=520)
    return _png(img)


# ── innings cards ────────────────────────────────────────────────────

ROW = 64


def _innings_head(img, d, theme, p, visuals, name, line):
    _sign(img, d, theme, bool(p.get("final")), p.get("board_title") or "CMU TEST", p["match_title"],
          _ball(140, 0.0, bool(p.get("pink"))))
    colour = visuals.get("accent_hex")
    _panel(d, (EDGE, 236, W - EDGE, 420), theme)
    d.rectangle((EDGE + 2, 238, EDGE + 14, 418), fill=_rgb(colour))
    _crest(img, d, visuals.get("team_logo_png"), EDGE + 94, 328, 122, name, colour)
    _text(d, EDGE + 176, 306, name, 84, theme["paint"], width=770)
    _text(d, EDGE + 176, 374, line, 42, theme["soft"], width=770)


def _score_plates(img, d, theme, runs, note):
    _plates(img, W - EDGE - 30, 256, runs, 106, 3)
    _text(d, W - EDGE - 30, 394, note, 36, theme["paint"], anchor="rm", width=330)


def _head_row(d, theme, y, left, columns):
    d.rectangle((EDGE, y, W - EDGE, y + 54), fill=theme["edge"])
    _text(d, EDGE + 26, y + 29, left, 38, "#14201B")
    for x, label in columns:
        _text(d, x, y + 29, label, 38, "#14201B", anchor="rm")


def _wickets(d, theme, y, falls):
    """Fall of wickets as a scorer writes it: 1-9, 2-36."""
    _panel(d, (EDGE, y, W - EDGE, y + 92), theme)
    _text(d, EDGE + 26, y + 48, "Fall of wickets", 38, theme["soft"])
    x, step = EDGE + 270, (W - 2 * EDGE - 290) / 10
    if not falls:
        _text(d, x, y + 48, "None", 44, theme["paint"])
    for i, (number, runs, _over) in enumerate(falls[:10]):
        _text(d, x + step * (i + .5), y + 48, f"{number}-{runs}", 44, theme["paint"],
              anchor="mm", width=step - 10)


def batting(p, visuals=None):
    """One innings, batting side. Players who weren't needed share one line."""
    visuals = visuals or {}
    rows = [r for r in p["batsmen_rows"] if r["status"] != "dnb"]
    rest = [r["name"] for r in p["batsmen_rows"] if r["status"] == "dnb"]
    height = 442 + 54 + ROW * len(rows) + (64 if rest else 0) + 82 + 20 + 92 + 60
    img, d, theme = _board(height, bool(p.get("final")))
    _innings_head(img, d, theme, p, visuals, p["team_name"], f"Batting v {p['opponent_name']}")
    _score_plates(img, d, theme, p["total_runs"], f"{p['score_note']}  ({p['overs_str']})")
    cols = (1070, 1180, 1270, 1360, 1506)
    y = 442
    _head_row(d, theme, y, "Batter", zip(cols, ("Runs", "Balls", "4s", "6s", "SR")))
    y += 54
    top = max((r["runs"] for r in rows), default=0)
    for i, r in enumerate(rows):
        if i % 2 == 0:
            d.rectangle((EDGE, y, W - EDGE, y + ROW), fill=theme["panel"])
        mid, best = y + ROW // 2 + 2, r["runs"] == top and top > 0
        ink = BULB if best else theme["paint"]
        _text(d, EDGE + 26, mid, r["name"], 46, ink, width=390)
        out = r["status"] == "out"
        _text(d, EDGE + 440, mid, r["dismissal"], 34, theme["soft"] if out else theme["paint"], width=450)
        _text(d, cols[0], mid, f"{r['runs']}{'' if out else '*'}", 46, ink, face="plate", anchor="rm")
        for x, value in zip(cols[1:], (r["balls"], r["fours"], r["sixes"], f"{r['strike_rate']:.1f}")):
            _text(d, x, mid, value, 44, theme["paint"], anchor="rm")
        y += ROW
    if rest:
        _text(d, EDGE + 26, y + 34, "Did not bat", 34, theme["paint"])
        _text(d, EDGE + 176, y + 34, ", ".join(rest), 34, theme["soft"], width=W - 2 * EDGE - 202)
        y += 64
    d.line((EDGE, y, W - EDGE, y), fill=theme["edge"], width=3)
    _text(d, EDGE + 26, y + 44, f"Extras {p['extras_dict'].get('total', 0)}", 44, theme["paint"])
    _text(d, W / 2, y + 44, f"Run rate {p['run_rate']:.2f}", 44, theme["paint"], anchor="mm")
    _text(d, W - EDGE - 26, y + 44, p["place"], 40, theme["soft"], anchor="rm", width=480)
    _wickets(d, theme, y + 102, p["fall_of_wickets"])
    return _png(img)


def bowling(p, visuals=None):
    """One innings, bowling side. Each wicket is a ball beside the name."""
    visuals, rows = visuals or {}, p["bowlers_rows"]
    height = 442 + 54 + ROW * max(1, len(rows)) + 24 + 92 + 60
    img, d, theme = _board(height, bool(p.get("final")))
    _innings_head(img, d, theme, p, visuals, p["team_name"], f"Bowling to {p['opponent_name']}")
    _score_plates(img, d, theme, p["opp_score"], f"{p['score_note']}  ({p['opp_overs']})")
    cols, y = (980, 1090, 1200, 1310, 1506), 442
    quiet, tidy = ("Mdns", "maidens") if p.get("fiveday") else ("Dots", "dots")
    _head_row(d, theme, y, "Bowler", zip(cols, ("Overs", quiet, "Runs", "Wkts", "Econ")))
    y += 54
    best = min(rows, key=lambda r: (-r["wickets"], r["runs_conceded"]), default=None)
    for i, r in enumerate(rows):
        if i % 2 == 0:
            d.rectangle((EDGE, y, W - EDGE, y + ROW), fill=theme["panel"])
        mid, lit = y + ROW // 2 + 2, r is best and r["wickets"] > 0
        ink = BULB if lit else theme["paint"]
        end = EDGE + 26 + _text(d, EDGE + 26, mid, r["name"], 46, ink, width=420)
        for k in range(r["wickets"]):
            ball = _ball(30, 0.0, bool(p.get("pink")))
            img.paste(ball, (round(end + 20 + k * 35), mid - 17), ball)
        for x, value in zip(cols, (r["overs"], r[tidy], r["runs_conceded"], r["wickets"],
                                   f"{r['economy']:.2f}")):
            wicket = x == cols[3]
            _text(d, x, mid, value, 46 if wicket else 44, ink if wicket else theme["paint"],
                  face="plate" if wicket else "sign", anchor="rm")
        y += ROW
    d.line((EDGE, y, W - EDGE, y), fill=theme["edge"], width=3)
    _wickets(d, theme, y + 24, p["fall_of_wickets"])
    return _png(img)
