"""3-Team Cricket's own look: a floodlit arena at night.

ISPL is painted on a street wall and Tests on an old ground's board. 3TC is
three lights in a dark stadium: glass panels, LED figures, glowing rings and
the triangle its three sides make. ``Arena`` is a canvas with those pieces.
"""

import math
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

FONTS = Path(__file__).resolve().parents[1] / "assets" / "fonts"
WIDTH = 1280
NIGHT, FLOOR, GLASS, EDGE = (9, 10, 28), (24, 16, 52), (22, 24, 54), (62, 66, 112)
WHITE, SOFT, DIM = (255, 255, 255), (206, 210, 234), (146, 152, 192)
GOLD, LIME, RED, CYAN = (255, 206, 58), (170, 240, 70), (255, 72, 96), (56, 214, 255)
#: Light, not paint: brighter than the ISPL walls so they read on the dark.
TEAM_LIGHTS = {"🔴": "#ff4a5c", "🟠": "#ff8b3d", "🟡": "#ffd035", "🟢": "#35e08c",
               "🔵": "#3f9dff", "🟣": "#b07bff", "🟤": "#d69a66", "⚪": "#e8edf6", "⚫": "#93a0b8"}
#: Sides whose emoji names no colour (own squads), in team order.
DEFAULT_LIGHTS = ("#38d6ff", "#ff5cae", "#aaf046")
_SPARE = DEFAULT_LIGHTS + ("#ffd035", "#b07bff", "#ff8b3d", "#e8edf6")
_FILES = {"display": "RussoOne-Regular", "bold": "Montserrat-ExtraBold",
          "text": "BricolageGrotesque-Regular"}
#: 5x7 dot-matrix figures, one string a row.
_DOTS = {
    "0": "01110 10001 10001 10001 10001 10001 01110", "1": "00100 01100 00100 00100 00100 00100 01110",
    "2": "01110 10001 00001 00110 01000 10000 11111", "3": "11110 00001 00001 01110 00001 00001 11110",
    "4": "00010 00110 01010 10010 11111 00010 00010", "5": "11111 10000 11110 00001 00001 10001 01110",
    "6": "01110 10000 10000 11110 10001 10001 01110", "7": "11111 00001 00010 00100 01000 01000 01000",
    "8": "01110 10001 10001 01110 10001 10001 01110", "9": "01110 10001 10001 01111 00001 00001 01110",
    "/": "00001 00001 00010 00100 01000 10000 10000"}


def rgb(value):
    value = str(value).lstrip("#")
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))


def mix(a, b, part):
    return tuple(round(x + (y - x) * part) for x, y in zip(a, b))


def _apart(a, b):
    return sum(abs(x - y) for x, y in zip(rgb(a), rgb(b)))


def colours(teams):
    """One light per team, by team index, never two alike."""
    chosen = []
    for index, team in enumerate(teams):
        colour = TEAM_LIGHTS.get(team.get("emoji")) or DEFAULT_LIGHTS[index % 3]
        if any(_apart(colour, other) < 110 for other in chosen):
            colour = max(_SPARE, key=lambda c: min(_apart(c, other) for other in chosen))
        chosen.append(colour)
    return chosen


@lru_cache(maxsize=96)
def font(kind, size):
    return ImageFont.truetype(str(FONTS / f"{_FILES[kind]}.ttf"), size)


def fit(text, kind, size, width, least=24):
    """The largest size up to ``size`` at which ``text`` fits ``width``."""
    while size > least and font(kind, size).getlength(text) > width:
        size -= 2
    return size


def two_lines(text, kind, size, width):
    """``(lines, size)``: a long name reads better on two lines than shrunk."""
    words, whole = str(text).split(), fit(text, kind, size, width)
    if len(words) < 2 or whole >= size * .8:
        return [text], whole
    pairs = [(" ".join(words[:i]), " ".join(words[i:])) for i in range(1, len(words))]
    pair = min(pairs, key=lambda p: max(font(kind, size).getlength(line) for line in p))
    both = min(fit(line, kind, int(size * .84), width) for line in pair)
    return (list(pair), both) if both > whole else ([text], whole)


@lru_cache(maxsize=8)
def _night(height):
    """The empty ground: dark, a faint triangle mesh and a lit far stand."""
    image = Image.new("RGB", (1, height))
    for y in range(height):
        image.putpixel((0, y), mix(NIGHT, FLOOR, y / height))
    image = image.resize((WIDTH, height))
    mesh = Image.new("L", (WIDTH, height), 0)
    draw, side = ImageDraw.Draw(mesh), 80
    rise = side * math.sqrt(3) / 2
    for step in range(int(height / rise) + 2):
        draw.line((0, step * rise, WIDTH, step * rise), fill=13, width=2)
    slope = height / math.sqrt(3)
    for step in range(-int(slope / side) - 1, int((WIDTH + slope) / side) + 2):
        x = step * side
        draw.line((x, 0, x + slope, height), fill=13, width=2)
        draw.line((x, 0, x - slope, height), fill=13, width=2)
    image.paste(WHITE, (0, 0), mesh)
    return image


class Arena:
    """A canvas of the arena, lit in the three sides' colours."""

    def __init__(self, height, paints, focus):
        self.height, self.paints = height, list(paints)
        self.image = _night(height).copy()
        # Floodlights from the top corners and one in the batting side's colour.
        light = Image.new("RGB", (WIDTH // 8, height // 8))
        draw = ImageDraw.Draw(light)
        for x, lean, colour in ((10, 70, paints[0]), (150, -70, paints[-1]), (80, 0, focus)):
            draw.polygon([(x - 5, -4), (x + 5, -4), (x + lean + 34, 92), (x + lean - 34, 92)],
                         fill=mix((0, 0, 0), colour, .3))
        light = light.filter(ImageFilter.GaussianBlur(9)).resize((WIDTH, height), Image.BICUBIC)
        self.image = ImageChops.screen(self.image, light)
        self.draw = ImageDraw.Draw(self.image)

    def _screen(self, box, layer):
        """Add light over a region; overlapping glows brighten, never cover."""
        x, y = int(box[0]), int(box[1])
        area = (x, y, x + layer.width, y + layer.height)
        self.image.paste(ImageChops.screen(self.image.crop(area), layer), area[:2])
        self.draw = ImageDraw.Draw(self.image)

    def glow(self, left, top, right, bottom, colour, strength=.5, spread=26):
        pad = spread * 2
        w, h = int(right - left + pad * 2), int(bottom - top + pad * 2)
        small = Image.new("RGB", (max(1, w // 4), max(1, h // 4)))
        ImageDraw.Draw(small).rounded_rectangle(
            (pad / 4, pad / 4, (w - pad) / 4, (h - pad) / 4), 5, fill=mix((0, 0, 0), colour, strength))
        small = small.filter(ImageFilter.GaussianBlur(spread / 4))
        self._screen((left - pad, top - pad), small.resize((w, h), Image.BICUBIC))

    def write(self, x, y, text, kind, size, fill, *, anchor="ls", width=None):
        """Draw text, shrinking then trimming it to ``width``. Returns its width."""
        text = str(text)
        if width:
            size = fit(text, kind, size, width)
            if font(kind, size).getlength(text) > width:
                while text and font(kind, size).getlength(text + "…") > width:
                    text = text[:-1]
                text += "…"
        self.draw.text((x, y), text, font=font(kind, size), fill=fill, anchor=anchor)
        return font(kind, size).getlength(text)

    def names(self, x, y, text, size, width, *, anchor="ms", fill=WHITE):
        """A side's full name on one line or two. Returns the last baseline."""
        lines, size = two_lines(text, "display", size, width)
        for step, line in enumerate(lines):
            self.write(x, y + step * int(size * 1.16), line, "display", size, fill, anchor=anchor, width=width)
        return y + (len(lines) - 1) * int(size * 1.16)

    def triangle(self, x, y, size, colour, *, down=False):
        turn = math.pi / 2 if down else -math.pi / 2
        self.draw.polygon([(x + size * math.cos(turn + i * 2 * math.pi / 3),
                            y + size * math.sin(turn + i * 2 * math.pi / 3)) for i in range(3)], fill=colour)

    def panel(self, left, top, right, bottom, colour, *, lit=False, cut=26):
        """Dark glass with two cut corners and a side's light down its edge."""
        if lit:
            self.glow(left, top, right, bottom, colour, .55)
        shape = [(left + cut, top), (right, top), (right, bottom - cut), (right - cut, bottom),
                 (left, bottom), (left, top + cut)]
        area = (int(left), int(top), int(right) + 1, int(bottom) + 1)
        mask = Image.new("L", (area[2] - area[0], area[3] - area[1]), 0)
        ImageDraw.Draw(mask).polygon([(x - left, y - top) for x, y in shape], fill=214)
        self.image.paste(mix(GLASS, colour, .2 if lit else .05), area[:2], mask)
        self.draw = ImageDraw.Draw(self.image)
        self.draw.line([*shape, shape[0]], fill=colour if lit else mix(GLASS, colour, .42),
                       width=4 if lit else 2, joint="curve")
        self.draw.line((left, top + cut, left, bottom), fill=colour, width=8)
        self.draw.line((left, top + cut, left + cut, top), fill=colour, width=6)

    def header(self, title, side):
        """The three-colour triangle, the format's name and what this is."""
        cx, cy, size = 88, 74, 50
        points = [(cx + size * math.cos(-math.pi / 2 + i * 2 * math.pi / 3),
                   cy + size * math.sin(-math.pi / 2 + i * 2 * math.pi / 3)) for i in range(3)]
        for index in range(3):
            colour = self.paints[index % len(self.paints)]
            a, b = points[index], points[(index + 1) % 3]
            self.draw.line((*a, *b), fill=colour, width=11)
        for index, (x, y) in enumerate(points):
            self.draw.ellipse((x - 8, y - 8, x + 8, y + 8), fill=WHITE)
        self.write(cx, cy + 7, "3", "display", 28, WHITE, anchor="mm")
        room = 1204 - self.write(1240, 88, side, "bold", 30, SOFT, anchor="rs", width=470) - 160
        self.write(160, 92, title.upper(), "display", 52, WHITE, width=room)

    def ribbon(self, top, words, note, colour):
        """A lit strip for a moment that matters."""
        self.glow(40, top + 6, 1240, top + 86, colour, .5)
        wide = font("display", 50).getlength(words) + 86
        self.draw.polygon([(40, top + 6), (1240, top + 6), (1214, top + 86), (40, top + 86)],
                          fill=mix(NIGHT, colour, .24))
        self.draw.polygon([(40, top + 6), (40 + wide + 26, top + 6), (40 + wide, top + 86), (40, top + 86)], fill=colour)
        self.write(74, top + 47, words, "display", 50, NIGHT, anchor="lm")
        self.write(40 + wide + 52, top + 48, note, "bold", 34, WHITE, anchor="lm", width=1110 - wide)

    def goal(self, top, words, under, colour):
        """What it will take, across the full width in one side's light."""
        self.glow(40, top, 1240, top + 112, colour, .45)
        self.draw.polygon([(66, top), (1240, top), (1214, top + 112), (40, top + 112)], fill=colour)
        ink = NIGHT
        room = 1100 - (font("bold", 36).getlength(under) + 40 if under else 0)
        room = max(room, 560)
        wide = self.write(92, top + 58, words, "display", 74, ink, anchor="lm", width=room)
        if under:
            self.write(1190, top + 58, under, "bold", 36, ink, anchor="rm", width=1060 - wide)

    def pill(self, x, y, words, colour, *, size=28):
        size = fit(words, "bold", size, 1080)
        wide, half = font("bold", size).getlength(words) + size * 1.9, size * .93
        self.draw.polygon([(x - wide / 2 + half / 2, y - half), (x + wide / 2, y - half),
                           (x + wide / 2 - half / 2, y + half), (x - wide / 2, y + half)], fill=colour)
        self.write(x, y + 1, words, "bold", size, NIGHT, anchor="mm")

    def led(self, x, y, text, colour, width, *, tall=None):
        """A dot-matrix score centred on ``(x, y)``, unlit bulbs showing."""
        columns = len(text) * 6 - 1
        pitch = min(width / columns, (tall or 104) / 7)
        w, h = pitch * columns, pitch * 7
        over = 3                        # drawn large, so the bulbs come out round
        dark = mix(NIGHT, colour, .1)
        board = Image.new("RGB", (int(w * over) + 2, int(h * over) + 2))
        draw = ImageDraw.Draw(board)
        step, bulb = pitch * over, pitch * over * .49
        lit = []
        for place, char in enumerate(text):
            for row, line in enumerate(_DOTS.get(char, "00000 " * 7).split()):
                for column, on in enumerate(line):
                    cx = ((place * 6 + column) + .5) * step
                    cy = (row + .5) * step
                    if on == "1":
                        lit.append((cx, cy))
                    else:
                        draw.ellipse((cx - bulb * .5, cy - bulb * .5, cx + bulb * .5, cy + bulb * .5), fill=dark)
        for cx, cy in lit:
            draw.ellipse((cx - bulb, cy - bulb, cx + bulb, cy + bulb), fill=mix(colour, WHITE, .22))
        board = board.resize((max(1, int(w)), max(1, int(h))), Image.LANCZOS)
        halo = Image.new("RGB", (board.width + 60, board.height + 60))
        halo.paste(board, (30, 30))
        halo = halo.resize((halo.width // 4, halo.height // 4)).filter(
            ImageFilter.GaussianBlur(4)).resize(halo.size, Image.BICUBIC)
        self._screen((x - w / 2 - 30, y - h / 2 - 30), halo)
        self._screen((x - w / 2, y - h / 2), board)

    def rings(self, cx, cy, thick, rings):
        """Concentric run rings from twelve o'clock. ``(radius, colour, part)``."""
        reach = max(radius for radius, *_ in rings) + thick
        size, over = reach * 2, 2
        dark = Image.new("L", (size * over, size * over), 0)
        light = Image.new("RGB", (size * over, size * over))
        track, draw = ImageDraw.Draw(dark), ImageDraw.Draw(light)
        for radius, colour, part in rings:
            box = [(reach - radius) * over, (reach - radius) * over, (reach + radius) * over, (reach + radius) * over]
            track.arc(box, -90, 270, fill=52, width=thick * over)
            if part <= 0:
                continue
            sweep = max(3, 360 * min(1, part))
            draw.arc(box, -90, -90 + sweep, fill=colour, width=thick * over)
            middle = (radius - thick / 2) * over
            for angle in ({-90, -90 + sweep} if part < 1 else ()):
                x = reach * over + middle * math.cos(math.radians(angle))
                y = reach * over + middle * math.sin(math.radians(angle))
                half = thick * over / 2
                draw.ellipse((x - half, y - half, x + half, y + half), fill=colour)
        at = (int(cx - reach), int(cy - reach))
        self.image.paste(DIM, at, dark.resize((size, size), Image.LANCZOS))
        halo = light.resize((size // 4, size // 4)).filter(ImageFilter.GaussianBlur(5)).resize((size, size), Image.BICUBIC)
        light = light.resize((size, size), Image.LANCZOS)
        self._screen(at, halo.point(lambda value: int(value * .6)))
        area = (*at, at[0] + size, at[1] + size)
        self.image.paste(ImageChops.lighter(self.image.crop(area), light), at)
        self.draw = ImageDraw.Draw(self.image)

    def ring_mark(self, cx, cy, inner, outer, part):
        """The score to beat, as a white line across the rings."""
        angle = math.radians(-90 + 360 * min(1, part))
        x, y = math.cos(angle), math.sin(angle)
        self.draw.line((cx + inner * x, cy + inner * y, cx + outer * x, cy + outer * y), fill=WHITE, width=6)
        self.draw.ellipse((cx + outer * x - 9, cy + outer * y - 9, cx + outer * x + 9, cy + outer * y + 9), fill=WHITE)

    def beam(self, x, top, bottom, width, colour, strength=1):
        """A spotlight falling on ``x``."""
        w, h = int(width + 120), int(bottom - top)
        layer = Image.new("RGB", (w // 8, h // 8))
        middle = w / 16
        ImageDraw.Draw(layer).polygon(
            [(middle - 5, 0), (middle + 5, 0), (middle + width / 16, h / 8), (middle - width / 16, h / 8)],
            fill=mix((0, 0, 0), colour, .42 * strength))
        layer = layer.filter(ImageFilter.GaussianBlur(4)).resize((w, h), Image.BICUBIC)
        self._screen((max(0, min(WIDTH - w, x - w / 2)), top), layer)

    def hexagon(self, x, y, size, fill, text):
        points = [(x + size * math.cos(math.radians(60 * i - 90)), y + size * math.sin(math.radians(60 * i - 90)))
                  for i in range(6)]
        self.draw.polygon(points, fill=fill or (46, 50, 92))
        if not fill:
            self.draw.line([*points, points[0]], fill=DIM, width=2)
        self.write(x, y + 1, text, "display", int(size * (1 if len(text) < 2 else .66)),
                   NIGHT if fill else WHITE, anchor="mm")

    def finish(self):
        return self.image
