"""HitFest's own look: a clean, bright TV sports graphic.

ISPL is painted on a street wall, Tests on an old ground's board and 3TC lit in
a night arena. HitFest is daylight: white cards on a pale page, tall plain
figures, one strong colour for whoever is batting and the flight of the ball.
``Page`` is a canvas with those pieces. It takes coordinates in a 1280-wide
page and draws at twice that, so curves come out smooth.
"""

import unicodedata
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

FONTS = Path(__file__).resolve().parents[1] / "assets" / "fonts"
WIDTH, S = 1280, 2
NAVY, WHITE, PALE = (17, 24, 46), (255, 255, 255), (238, 241, 247)
SOFT, LINE = (98, 107, 133), (222, 227, 237)
GOLD, RED, BLUE, VIOLET, GREEN = (255, 200, 50), (222, 40, 58), (22, 104, 227), (122, 63, 224), (14, 150, 88)
#: A colour each manager keeps for the whole battle, and what it deepens to.
#: White reads on all of them.
SIDES = (("#e2452b", "#8c1130"), ("#1668e3", "#0b2f8a"), ("#d97c00", "#b03a0e"), ("#0e9658", "#04524d"),
         ("#7a3fe0", "#3c1a94"), ("#d62f7c", "#7d1560"), ("#0a8a92", "#064a63"), ("#a8552a", "#5c1d1d"),
         ("#5b8511", "#22501c"), ("#4551c9", "#23246f"))
_FILES = {"figure": "BebasNeue-Regular", "name": "ArchivoBlack-Regular", "text": "BricolageGrotesque-Regular"}
_PLAIN = str.maketrans({"ł": "l", "Ł": "L", "đ": "d", "Đ": "D", "ı": "i", "ħ": "h", "Ħ": "H",
                        "ŋ": "n", "Ŋ": "N", "ŧ": "t", "Ŧ": "T", "œ": "oe", "Œ": "OE", "ə": "e"})


def plain(text, fallback=""):
    """Text the fonts can write: rare accents dropped, emoji removed."""
    out = []
    for ch in str(text or "").translate(_PLAIN):
        if ord(ch) > 0xFF:
            ch = "".join(c for c in unicodedata.normalize("NFKD", ch) if ord(c) < 0x7F)
        out.append(ch if ch.isprintable() else " ")
    clean = " ".join("".join(out).split())
    return clean if any(ch.isalnum() for ch in clean) else fallback


def rgb(value):
    value = str(value).lstrip("#")
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))


def side(index):
    return rgb(SIDES[index % len(SIDES)][0])


def mix(a, b, part):
    return tuple(round(x + (y - x) * part) for x, y in zip(a, b))


@lru_cache(maxsize=128)
def font(kind, size):
    return ImageFont.truetype(str(FONTS / f"{_FILES[kind]}.ttf"), int(size * S))


def long(text, kind, size):
    return font(kind, size).getlength(str(text)) / S


def fit(text, kind, size, width, least=20):
    """The largest size up to ``size`` at which ``text`` fits ``width``."""
    while size > least and long(text, kind, size) > width:
        size -= 2
    return size


def trim(text, kind, size, width):
    text = str(text)
    if long(text, kind, size) <= width:
        return text
    while text and long(text + "…", kind, size) > width:
        text = text[:-1]
    return text.rstrip() + "…"


def ball_colours(glyph):
    """``(disc, lettering)`` for a delivery."""
    if glyph == "W":
        return RED, WHITE
    if glyph in ("9", "12"):
        return VIOLET, WHITE
    if glyph == "6":
        return GOLD, NAVY
    if glyph in ("4", "8"):
        return BLUE, WHITE
    if glyph[:2] in ("WD", "NB", "LB"):
        return (255, 226, 200), (140, 66, 10)
    return (226, 231, 241), NAVY


class Page:
    """One picture."""

    def __init__(self, height):
        self.height = height
        self.image = Image.new("RGB", (WIDTH * S, height * S), PALE)
        self.draw = ImageDraw.Draw(self.image)

    @staticmethod
    def _box(left, top, right, bottom):
        return [round(v * S) for v in (left, top, right, bottom)]

    def _shadow(self, left, top, right, bottom, radius):
        pad = 40
        w, h = int(right - left + pad * 2) // 4, int(bottom - top + pad * 2) // 4
        mask = Image.new("L", (w, h), 0)
        ImageDraw.Draw(mask).rounded_rectangle(
            (pad / 4, pad / 4 + 3, w - pad / 4, h - pad / 4 + 3), radius / 4, fill=46)
        mask = mask.filter(ImageFilter.GaussianBlur(4)).resize((w * 4 * S, h * 4 * S), Image.BICUBIC)
        self.image.paste(NAVY, (int((left - pad) * S), int((top - pad) * S)), mask)

    def card(self, left, top, right, bottom, fill=WHITE, *, radius=26, shadow=True):
        if shadow:
            self._shadow(left, top, right, bottom, radius)
        self.draw.rounded_rectangle(self._box(left, top, right, bottom), radius * S, fill=fill)

    def feature(self, left, top, right, bottom, index, *, flight=None, radius=34):
        """The main card: the batting side's colour, deepening to one corner,
        with the last ball's ``flight`` across it."""
        self._shadow(left, top, right, bottom, radius)
        box = self._box(left, top, right, bottom)
        w, h = box[2] - box[0], box[3] - box[1]
        colour, deep = (rgb(value) for value in SIDES[index % len(SIDES)])
        ramp = Image.linear_gradient("L").rotate(90).resize((w, h))
        art = Image.composite(Image.new("RGB", (w, h), deep),
                              Image.new("RGB", (w, h), colour), ramp)
        if flight:
            self._flight(art, flight, mix(colour, WHITE, .5))
        mask = Image.new("L", (w, h), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, w - 1, h - 1), radius * S, fill=255)
        self.image.paste(art, box[:2], mask)

    @staticmethod
    def _flight(art, kind, tint):
        """The ball's path from the bat, seen side on: over the rope for a six,
        along the ground for a four, into the stumps for a wicket."""
        w, h = art.size
        layer = Image.new("L", art.size, 0)
        draw = ImageDraw.Draw(layer)
        ground, start = h * .93, w * .45
        draw.line((start, ground, w, ground), fill=70, width=3 * S)
        if kind == "out":
            for step in range(3):
                x = w * .9 + (step - 1) * 26 * S
                draw.line((x + (step - 1) * 9 * S, ground - 52 * S, x, ground), fill=105, width=8 * S)
            draw.line((w * .9 - 52 * S, ground - 68 * S, w * .9 - 10 * S, ground - 61 * S), fill=105, width=7 * S)
            draw.line((w * .9 + 16 * S, ground - 61 * S, w * .9 + 56 * S, ground - 70 * S), fill=105, width=7 * S)
        else:
            points = []
            for step in range(121):
                t = step / 120
                if kind == "six":
                    y = ground - h * .8 * (1 - (1 - t) ** 2)
                else:                                       # a four, on the bounce
                    hop = (t * 3) % 1
                    y = ground - h * .2 * (1 - int(min(t * 3, 2)) * .32) * 4 * hop * (1 - hop) - 12 * S
                points.append((start + (w - start) * .97 * t, y))
            for index, (a, b) in enumerate(zip(points, points[1:])):
                draw.line((a, b), fill=int(20 + 95 * index / 120), width=(12 if kind == "six" else 9) * S)
            x, y = points[-1]
            draw.ellipse((x - 20 * S, y - 20 * S, x + 20 * S, y + 20 * S), fill=235)
        art.paste(tint, (0, 0), layer)

    def write(self, x, y, text, kind, size, fill=NAVY, *, anchor="ls", width=None, least=20):
        """Lettering, shrunk then trimmed to ``width``. Returns its width."""
        if width:
            size = fit(text, kind, size, width, least)
            text = trim(text, kind, size, width)
        self.draw.text((x * S, y * S), str(text), font=font(kind, size), fill=fill, anchor=anchor)
        return long(text, kind, size)

    def figure(self, x, middle, text, size, fill=NAVY, *, anchor="l", width=None):
        """A tall figure whose digits are centred on ``middle``."""
        if width:
            size = fit(text, "figure", size, width)
        self.write(x, middle + size * .35, text, "figure", size, fill, anchor=f"{anchor}s")
        return long(text, "figure", size)

    def tag(self, x, y, text, fill, ink, *, size=28, anchor="l", width=None):
        """A rounded label; ``y`` is its middle. Returns its width."""
        if width:
            size = fit(text, "text", size, width - size * 1.3)
            text = trim(text, "text", size, width - size * 1.3)
        wide, half = long(text, "text", size) + size * 1.3, size * .82
        x = x - wide if anchor == "r" else x - wide / 2 if anchor == "m" else x
        self.draw.rounded_rectangle(self._box(x, y - half, x + wide, y + half), half * S, fill=fill)
        self.write(x + wide / 2, y + 1, text, "text", size, ink, anchor="mm")
        return wide

    def dot(self, x, y, size, fill, text="", ink=WHITE, *, line=None):
        self.draw.ellipse(self._box(x - size, y - size, x + size, y + size), fill=fill, outline=line, width=3 * S)
        if text != "":
            big = size * (1.35 if len(str(text)) == 1 else 1.05 if len(str(text)) == 2 else .8)
            self.write(x, y + big * .35, text, "figure", big, ink, anchor="ms")

    def balls(self, left, middle, right, glyphs, size=40, *, note=SOFT):
        """A row of deliveries spread between ``left`` and ``right``."""
        step = min(size * 3.4, (right - left) / max(1, len(glyphs)))
        size = min(size, step * .42)
        start = (left + right - step * (len(glyphs) - 1)) / 2
        for index, glyph in enumerate(glyphs):
            x, mark = start + index * step, glyph.rstrip("*")
            if mark:
                fill, ink = ball_colours(mark)
                self.dot(x, middle, size, fill, mark, ink)
            else:
                self.dot(x, middle, size, None, line=LINE)
            if glyph.endswith("*"):
                self.write(x, middle + size + 20, "auto", "text", 22, note, anchor="mm")

    def finish(self):
        """The picture at reading size."""
        return self.image.reduce(S)
