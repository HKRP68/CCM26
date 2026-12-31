"""The Season 7 look, taken from the season mark.

Navy ground, faceted ice, slanted block lettering, a white divider, a cyan strip
and one pink shard. Everything the cards share is here.
"""

from dataclasses import dataclass
from functools import lru_cache
import io
import json
from pathlib import Path
import random
import re
import unicodedata

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

ROOT = Path(__file__).resolve().parents[2]
ART = ROOT / "assets" / "cmu_s7"
FONTS = ROOT / "assets" / "fonts"
NAVY, DEEP, WHITE = (2, 3, 32), (6, 14, 58), (255, 255, 255)
BLUE, SKY, CYAN, STRIP = (0, 104, 222), (26, 155, 255), (56, 216, 255), (122, 243, 253)
PALE, FROST, PINK = (183, 225, 254), (236, 246, 255), (255, 134, 185)
SOFT, DIM = (178, 204, 236), (112, 140, 184)
RED, GREEN = (255, 84, 104), (92, 230, 168)
ICE = (WHITE, PALE, CYAN, SKY, BLUE)
LEAN = .2
_FILES = {"figure": "SairaCondensed-Black", "name": "SairaExtraCondensed-ExtraBold", "text": "SairaCondensed-SemiBold"}


# ── Colour and letters ───────────────────────────────────────────────

def rgb(value):
    value = str(value).lstrip("#")
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))


def mix(a, b, part):
    return tuple(round(x + (y - x) * part) for x, y in zip(a[:3], b[:3]))


def light(colour):
    return .299 * colour[0] + .587 * colour[1] + .114 * colour[2]


def on(colour):
    return NAVY if light(colour) > 140 else WHITE


def bright(colour, least=110):
    """A colour lifted until it shows on navy."""
    while light(colour) < least:
        colour = mix(colour, WHITE, .14)
    return colour


def latin(text, fallback=""):
    """Only what the display fonts can draw."""
    clean = "".join(ch for ch in str(text or "") if ch.isprintable() and (ord(ch) < 0x250 or ch in "–—•’…"))
    return " ".join(clean.split()) or fallback


@lru_cache(maxsize=256)
def font(kind, size):
    return ImageFont.truetype(str(FONTS / f"{_FILES[kind]}.ttf"), int(size))


@lru_cache(maxsize=4096)
def _has(char):
    face = font("text", 40)
    return char.isspace() or bytes(face.getmask(char)) != bytes(face.getmask("\uffff"))


@lru_cache(maxsize=64)
def _plain_font(size):
    """For names in scripts the display fonts lack."""
    try:
        return ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", int(size * .78))
    except OSError:
        return ImageFont.load_default(size=int(size * .78))


@lru_cache(maxsize=4096)
def _plain_has(char):
    face = _plain_font(40)
    return bytes(face.getmask(char)) != bytes(face.getmask("\uffff"))


def name(text, fallback=""):
    """A person's name in its own script, where a font here has it. Emoji are left out."""
    whole = " ".join("".join(ch for ch in str(text or "") if ch.isprintable() and (latin(ch) or ch.isspace() or ch.isalpha() or ch.isdigit() or unicodedata.category(ch)[0] == "M")).split())
    return whole if whole and all(_has(c) or _plain_has(c) for c in whole) else latin(text, fallback)


def fit(text, kind, size, width=None, floor=.6):
    """Shrink a little, then trim. Returns ``(text, font)``."""
    text, least, size = str(text), int(size * floor), int(size)
    pick = (lambda s: font(kind, s)) if all(_has(c) for c in set(text)) else _plain_font
    while width and size > least and pick(size).getlength(text) > width:
        size -= 1
    face = pick(size)
    if width and face.getlength(text) > width:
        while text and face.getlength(text + "…") > width:
            text = text[:-1]
        text = text.rstrip(" ·-(") + "…"
    return text, face


def write(image, x, y, text, kind, size, fill, *, anchor="ls", width=None, floor=.6):
    text, face = fit(text, kind, size, width, floor)
    ImageDraw.Draw(image).text((x, y), text, font=face, fill=fill, anchor=anchor)
    return face.getlength(text)


def lean(image, x, y, text, kind, size, fill, *, anchor="l", width=None, floor=.6, texture=None):
    """Slanted lettering on the baseline ``y``. ``texture`` fills it with ice."""
    text, face = fit(text, kind, size, width, floor)
    long, tall = face.getlength(text), int(face.size * 1.3)
    slip = int(tall * LEAN) + 2
    base = int(face.size * 1.0)
    mask = Image.new("L", (int(long) + 2 * slip + 8, tall), 0)
    ImageDraw.Draw(mask).text((slip, base), text, font=face, fill=255, anchor="ls")
    mask = mask.transform(mask.size, Image.Transform.AFFINE, (1, LEAN, -LEAN * base, 0, 1, 0), Image.Resampling.BICUBIC)
    left = x - {"l": 0, "m": long / 2, "r": long}[anchor] - slip
    at = (int(left), int(y - base))
    if texture is not None:
        image.paste(texture.resize(mask.size), at, mask)
    else:
        image.paste(tuple(fill[:3]), at, mask)
    return long


def row(image, x, y, parts, *, gap=12, anchor="l", slant=False):
    """Several ``(text, kind, size, fill)`` on one baseline."""
    wide = sum(font(k, s).getlength(str(t)) for t, k, s, _ in parts) + gap * (len(parts) - 1)
    x -= {"l": 0, "m": wide / 2, "r": wide}[anchor]
    for text, kind, size, fill in parts:
        x += (lean if slant else write)(image, x, y, text, kind, size, fill) + gap
    return x - gap


# ── Shapes ───────────────────────────────────────────────────────────

def shape(image, points, fill, alpha=255):
    """A clean-edged polygon. ``fill`` is a colour or a picture to show in it."""
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    left, top = int(min(xs)), int(min(ys))
    w, h, over = int(max(xs)) - left + 2, int(max(ys)) - top + 2, 3
    mask = Image.new("L", (w * over, h * over), 0)
    ImageDraw.Draw(mask).polygon([((x - left) * over, (y - top) * over) for x, y in points], fill=alpha)
    mask = mask.resize((w, h), Image.Resampling.BOX)
    image.paste(fill.resize((w, h)) if isinstance(fill, Image.Image) else tuple(fill[:3]), (left, top), mask)


def bar(image, x0, y0, x1, y1, fill, alpha=255, slip=None):
    """The mark's leaning box. ``x0``/``x1`` are its bottom corners."""
    slip = (y1 - y0) * LEAN * 1.6 if slip is None else slip
    shape(image, [(x0 + slip, y0), (x1 + slip, y0), (x1, y1), (x0, y1)], fill, alpha)


def ticks(image, x, y, tall, fill=WHITE):
    """The three short strokes from the mark."""
    for i in range(3):
        bar(image, x + i * tall * .42, y, x + i * tall * .42 + tall * .2, y + tall, fill)


def shard(image, x0, y0, x1, y1, thick, fill=PINK):
    """The pink splinter: a point at the start, wide at the end."""
    shape(image, [(x0, y0), (x1, y1), (x1 - thick * .9, y1 + thick)], fill)


def snowflake(image, x, y, size, fill=WHITE, alpha=255):
    from math import cos, pi, sin
    over, edge = 3, int(size * 1.1)
    mask = Image.new("L", (edge * 2 * over,) * 2, 0)
    d, c, r = ImageDraw.Draw(mask), edge * over, size * over
    wide = max(3, int(r * .1))
    for arm in range(6):
        a = arm * pi / 3 + pi / 6
        d.line((c, c, c + cos(a) * r, c + sin(a) * r), fill=alpha, width=wide)
        for part in (.5, .74):
            px, py = c + cos(a) * r * part, c + sin(a) * r * part
            for turn in (-pi / 4, pi / 4):
                d.line((px, py, px + cos(a + turn) * r * .27, py + sin(a + turn) * r * .27), fill=alpha, width=wide)
    mask = mask.resize((edge * 2,) * 2, Image.Resampling.LANCZOS)
    image.paste(tuple(fill), (int(x - edge), int(y - edge)), mask)


# ── Ice ──────────────────────────────────────────────────────────────

#: Drawn on a grid 100 wide and high: a plane flying up, and a house, with its door left open.
_PLANE = [(50, 0), (57, 12), (57, 36), (98, 62), (98, 73), (57, 60), (57, 82), (70, 92), (70, 99), (50, 94), (30, 99), (30, 92), (43, 82), (43, 60), (2, 73), (2, 62), (43, 36), (43, 12)]
_HOUSE = [(50, 4), (98, 50), (84, 50), (84, 96), (60, 96), (60, 64), (40, 64), (40, 96), (16, 96), (16, 50), (2, 50)]


def plane(image, x, y, size, fill):
    """Leaning like the lettering. ``x``, ``y``: its middle."""
    turn = lambda px, py: ((px - 50) * .82 - (py - 50) * .57, (px - 50) * .57 + (py - 50) * .82)
    shape(image, [(x + a * size / 100, y + b * size / 100) for a, b in (turn(*p) for p in _PLANE)], fill)


def house(image, x, y, size, fill):
    shape(image, [(x + (px - 50) * size / 100, y + (py - 50) * size / 100) for px, py in _HOUSE], fill)


def ground_mark(image, x, y, home, size=44):
    """Who plays at home (a house on white) and who travels (a plane on navy). ``x``, ``y``: its middle."""
    half, slip = size / 2, size * .16
    edge = lambda more, fill: bar(image, x - half - slip / 2 - more, y - half - more, x + half - slip / 2 + more, y + half + more, fill, slip=slip)
    edge(3, NAVY if home else WHITE)
    edge(0, WHITE if home else NAVY)
    (house if home else plane)(image, x, y, size * (.66 if home else .74), NAVY if home else WHITE)


def _ramp(stops, t):
    t = max(0, min(.9999, t)) * (len(stops) - 1)
    return mix(stops[int(t)], stops[int(t) + 1], t - int(t))


@lru_cache(maxsize=96)
def ice(width, height, stops=ICE, *, cell=150, seed=7, rough=.34, turn=1):
    """Flat-shaded facets running through ``stops`` from one corner to the other."""
    dice, over = random.Random(seed * 7919 + width + height), 2
    across, down = max(2, round(width / cell)), max(2, round(height / (cell * .8)))
    spots = {}
    for j in range(down + 1):
        for i in range(across + 1):
            push = .36 if 0 < i < across else 0
            drop = .36 if 0 < j < down else 0
            spots[i, j] = ((i + dice.uniform(-push, push)) * width / across, (j + dice.uniform(-drop, drop)) * height / down)
    image = Image.new("RGB", (width * over, height * over), stops[len(stops) // 2])
    d = ImageDraw.Draw(image)
    for j in range(down):
        for i in range(across):
            a, b, c, e = spots[i, j], spots[i + 1, j], spots[i + 1, j + 1], spots[i, j + 1]
            for tri in ((a, b, c), (a, c, e)) if dice.random() < .5 else ((a, b, e), (b, c, e)):
                x, y = sum(p[0] for p in tri) / 3 / width, sum(p[1] for p in tri) / 3 / height
                t = (x if turn > 0 else 1 - x) * .62 + y * .38 + dice.uniform(-rough, rough)
                d.polygon([(p[0] * over, p[1] * over) for p in tri], fill=_ramp(stops, t))
    return image.resize((width, height), Image.Resampling.BOX)


def night(width, height, seed=3):
    """The dark ground: navy facets with a little of the season's blue."""
    return ice(width, height, (NAVY, (3, 8, 46), NAVY, (4, 22, 84)), cell=210, seed=seed, rough=.3)


def coat(who, width, height, seed=5, turn=1):
    """A side's own colour as ice."""
    main, down = who.colour, (.5, .85) if on(who.colour) == WHITE else (.1, .26)
    return ice(width, height, (mix(main, WHITE, .26), main, main, *(mix(main, who.deep, part) for part in down)),
               cell=130, seed=seed, rough=.2, turn=turn)


# ── Sides ────────────────────────────────────────────────────────────

@dataclass(frozen=True, eq=False)
class Side:
    name: str
    code: str
    colour: tuple
    deep: tuple
    logo: Image.Image = None
    key: str = ""

    @property
    def lines(self):
        """The town, then the name people use; one empty when there is one word."""
        if self.key and "lines" in franchises()[self.key]:
            return tuple(line.upper() for line in franchises()[self.key]["lines"])
        words = latin(self.name, "Team").upper().split()
        if len(words) < 2:
            return "", words[0]
        cut = min(range(1, len(words)), key=lambda i: abs(len(" ".join(words[:i])) - len(" ".join(words[i:]))))
        return " ".join(words[:cut]), " ".join(words[cut:])


def _plain(value):
    value = unicodedata.normalize("NFKD", re.sub(r"\s*\(.*?\)\s*$", "", str(value or ""))).upper()
    return "".join(ch for ch in value if ch.isascii() and ch.isalnum())


@lru_cache(maxsize=1)
def franchises():
    return json.loads((ART / "teams.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def _names():
    return {_plain(name): key for key, entry in franchises().items() for name in (entry["name"], *entry["also"])}


@lru_cache(maxsize=32)
def _logo(key):
    with Image.open(ART / "teams" / f"{key.lower()}.webp") as art:
        return art.convert("RGBA")


def franchise(name):
    """One of the 15 Season 7 sides by its full name, or None."""
    key = _names().get(_plain(name))
    if not key:
        return None
    entry = franchises()[key]
    return Side(entry["name"], key, rgb(entry["primary"]), rgb(entry["deep"]), _logo(key), key)


def logo_bytes(name):
    """The supplied logo as PNG bytes, for a caller that keeps bytes."""
    found = franchise(name)
    if not found:
        return None
    out = io.BytesIO()
    found.logo.save(out, "PNG")
    return out.getvalue()


def initials(name):
    words = re.findall(r"\w+", latin(name).upper()) or ["CMU"]
    return ("".join(w[0] for w in words) if len(words) > 1 else words[0])[:4]


def side(name, *, code=None, colour=None, logo=None):
    found = franchise(name)
    if found:
        return found
    main = colour if isinstance(colour, tuple) else rgb(colour) if colour else SKY
    return Side(latin(name, "Team"), latin(code) or initials(name), main, mix(main, NAVY, .78), logo)


def apart(a, b):
    """Two sides, the second recoloured when both would read as one."""
    if sum(abs(x - y) for x, y in zip(a.colour, b.colour)) >= 120:
        return a, b
    choices = ((232, 240, 250), (40, 70, 130), (240, 176, 40))
    colour = max(choices, key=lambda c: sum(abs(x - y) for x, y in zip(a.colour, c)))
    return a, Side(b.name, b.code, colour, mix(colour, NAVY, .78), b.logo, b.key)


def named(image, who, x, y, width, ink, *, size=60, anchor="l"):
    """A side's name on two lines; ``y`` is the lower baseline."""
    town, name = who.lines
    if town:
        lean(image, x + size * .84 * LEAN * (0 if anchor == "r" else 1), y - size * .86, town, "name", round(size * .64), ink, width=width, anchor=anchor)
    lean(image, x, y, name, "figure", size, ink, width=width, anchor=anchor)


# ── Pictures on the cards ────────────────────────────────────────────

def place(image, art, box, *, shade=True, foot=False):
    """Put ``art`` inside ``box``, on its own soft shadow."""
    x0, y0, x1, y1 = map(int, box)
    if art.info.get("credit"):
        image.info["credit"] = art.info["credit"]
    art = ImageOps.contain(art, (x1 - x0, y1 - y0), Image.Resampling.LANCZOS)
    x, y = x0 + (x1 - x0 - art.width) // 2, y1 - art.height if foot else y0 + (y1 - y0 - art.height) // 2
    if shade:
        room = max(6, art.width // 24)
        under = Image.new("L", (art.width + 4 * room, art.height + 4 * room), 0)
        under.paste(art.getchannel("A").point(lambda v: v * 150 // 255), (2 * room, 2 * room))
        image.paste(NAVY, (x - 2 * room, y - 2 * room + room // 2), under.filter(ImageFilter.GaussianBlur(room)))
    image.paste(art, (x, y), art)
    return x, y, art.width, art.height


def crest(image, who, box, **kwargs):
    """A side's logo, or its letters when it has none."""
    if who.logo is not None:
        place(image, who.logo, box, **kwargs)
        return
    x0, y0, x1, y1 = box
    r, cx, cy = min(x1 - x0, y1 - y0) / 2, (x0 + x1) / 2, (y0 + y1) / 2
    points = [(cx - r * .55, cy - r), (cx + r * .55, cy - r), (cx + r, cy), (cx + r * .55, cy + r), (cx - r * .55, cy + r), (cx - r, cy)]
    shape(image, points, WHITE)
    shape(image, [(cx + (x - cx) * .9, cy + (y - cy) * .9) for x, y in points], who.deep)
    lean(image, cx, cy + r * .3, who.code[:4], "figure", r * .84, WHITE, anchor="m", width=r * 1.45)


@lru_cache(maxsize=8)
def _mark(height):
    with Image.open(ART / "logo.webp") as art:
        art = art.convert("RGBA")
        return art.resize((round(art.width * height / art.height), height), Image.Resampling.LANCZOS)


def mark(image, x, y, height, *, anchor="l"):
    """The season mark. Returns its width."""
    art = _mark(height)
    x -= {"l": 0, "m": art.width / 2, "r": art.width}[anchor]
    image.paste(art, (int(x), int(y)), art)
    return art.width


def strip(image, x0, y0, x1, y1, text, *, size=None, fill=STRIP, ink=NAVY, anchor="m", pad=34):
    """The cyan line under the mark, carrying words."""
    bar(image, x0, y0, x1, y1, fill)
    tall, slip = y1 - y0, (y1 - y0) * LEAN * .8
    size = size or tall * .76
    x = {"l": x0 + pad + slip, "m": (x0 + x1) / 2 + slip, "r": x1 - pad + slip}[anchor]
    lean(image, x, (y0 + y1) / 2 + size * .35, text, "figure", size, ink, anchor=anchor, width=x1 - x0 - 2 * pad)


def apart_enough(a, b):
    """Whether one colour can be told from the other when laid on it."""
    return sum(abs(x - y) for x, y in zip(a, b)) > 190


def media_foot(image, y, tall):
    """The closing band of everything Stats HQ sends."""
    wide = image.width
    shape(image, [(0, y), (wide, y), (wide, y + tall), (0, y + tall)], ice(wide, tall, (PALE, WHITE, FROST, PALE), cell=130, seed=12))
    ticks(image, 28, y + tall * .28, tall * .44, BLUE)
    row(image, 40 + tall * .62, y + tall * .7, [("CMU", "figure", round(tall * .6), NAVY), ("MEDIA", "figure", round(tall * .6), BLUE)], gap=10, slant=True)
    lean(image, wide - 34, y + tall * .67, "OFFICIAL MEDIA PARTNER", "name", round(tall * .48), (66, 92, 138), anchor="r")


def credited(image):
    """The artist's name on a thin line below the picture, when it shows their work."""
    words = image.info.get("credit")
    if not words:
        return image
    tall = max(26, image.width // 44)
    out = Image.new("RGB", (image.width, image.height + tall), NAVY)
    out.paste(image, (0, 0))
    write(out, image.width - 24, image.height + tall * .74, latin(words), "text", tall * .72, SOFT, anchor="rs")
    return out


def png(image):
    image, out = credited(image), io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def jpeg(image, quality=88, light=False):
    """``light`` keeps less colour detail, as Telegram does itself: a third less to upload."""
    image, out = credited(image), io.BytesIO()
    image.save(out, "JPEG", quality=quality, subsampling=2 if light else 0)
    return out.getvalue()
