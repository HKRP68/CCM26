"""Frozen pieces of the match board: the ground, glass, frames and figures.

The art is made once by ``tools/s7_winter_art.py``. Positions are given on a
card 1280 wide; the picture itself is ``S`` times that.
"""

from functools import lru_cache
import json

from PIL import Image, ImageDraw

from services.s7 import brand as B

ART = B.ART / "winter"
W, H, S = 1280, 1770, 1.6
SILVER, HUSH = (214, 230, 246), (150, 184, 222)
EDGE = (176, 224, 255)


@lru_cache(maxsize=None)
def _art(name):
    with Image.open(ART / f"{name}.webp") as art:
        art.load()
        return art


@lru_cache(maxsize=1)
def _figures():
    return json.loads((ART / "figures.json").read_text())


def px(value):
    return round(value * S)


# ── Drawing at the card's scale ──────────────────────────────────────

def write(image, x, y, text, kind, size, fill, *, anchor="ls", width=None, floor=.6):
    return B.write(image, x * S, y * S, text, kind, size * S, fill, anchor=anchor, width=width and width * S, floor=floor) / S


def lean(image, x, y, text, kind, size, fill, *, anchor="l", width=None, floor=.6):
    return B.lean(image, x * S, y * S, text, kind, size * S, fill, anchor=anchor, width=width and width * S, floor=floor) / S


def wide(text, kind, size):
    return B.font(kind, size * S).getlength(str(text)) / S


def row(image, x, y, parts, *, gap=12, anchor="l", slant=True):
    """Several ``(text, kind, size, fill)`` on one baseline."""
    total = sum(wide(t, k, s) for t, k, s, _ in parts) + gap * (len(parts) - 1)
    x -= {"l": 0, "m": total / 2, "r": total}[anchor]
    for text, kind, size, fill in parts:
        x += (lean if slant else write)(image, x, y, text, kind, size, fill) + gap
    return total


def shape(image, points, fill, alpha=255):
    B.shape(image, [(x * S, y * S) for x, y in points], fill, alpha)


# ── Frozen pieces ────────────────────────────────────────────────────

def ground(height):
    """Not kept in memory: it is by far the largest piece."""
    with Image.open(ART / "ground.jpg") as art:
        return art.crop((0, 0, px(W), px(height)))


@lru_cache(maxsize=32)
def _pane(w, h, round_):
    """``(shape, rim light)`` of a glass card."""
    over = 2
    full = Image.new("L", (w * over, h * over), 0)
    ImageDraw.Draw(full).rounded_rectangle((0, 0, w * over - 1, h * over - 1), round_ * over, fill=255)
    rim, t = full.copy(), px(1.6) * over
    ImageDraw.Draw(rim).rounded_rectangle((t, t, w * over - 1 - t, h * over - 1 - t), round_ * over - t, fill=0)
    # Light catches the top left of the rim and fades across it.
    fade = Image.linear_gradient("L").rotate(90).resize((w, h)).point(lambda v: 70 + (255 - v) * 165 // 255 if v > 0 else 235)
    from PIL import ImageChops
    return full.resize((w, h), Image.Resampling.BOX), ImageChops.multiply(rim.resize((w, h), Image.Resampling.BOX), fade)


def glass(image, box, *, tint=None, strength=.5, rime=True, corner=20):
    """A pane of frosted glass: what lies behind it blurred, a bright rim, frost in a corner."""
    x0, y0, x1, y1 = (px(v) for v in box)
    w, h = x1 - x0, y1 - y0
    small = _art("glass")
    k = small.width / px(W)
    pane = small.crop((int(x0 * k), int(y0 * k), max(int(x0 * k) + 2, int(x1 * k)), max(int(y0 * k) + 2, int(y1 * k)))).convert("RGB").resize((w, h), Image.Resampling.BICUBIC)
    if tint:
        pane = Image.blend(pane, Image.new("RGB", (w, h), tuple(tint[:3])), strength)
    sheen = Image.linear_gradient("L").resize((w, h)).point(lambda v: max(0, 34 - v // 3))
    pane.paste((255, 255, 255), (0, 0), sheen)
    if rime:
        frost = _art("rime")
        tall = min(1, h / frost.height)
        frost = frost.resize((int(frost.width * tall), int(frost.height * tall)))
        pane.paste(frost, (0, 0), frost.getchannel("A").point(lambda v: v * 5 // 10))
        frost = frost.transpose(Image.Transpose.ROTATE_180)
        pane.paste(frost, (w - frost.width, h - frost.height), frost.getchannel("A").point(lambda v: v * 4 // 10))
    full, rim = _pane(w, h, px(corner))
    image.paste(pane, (x0, y0), full.point(lambda v: v * 226 // 255))
    image.paste(EDGE, (x0, y0), rim)


def figures(image, x, y, text, high=1.0, room=None):
    """The frozen score, centred on ``x`` with its foot on ``y``."""
    set_ = _figures()
    at, pad, tall = set_["at"], set_["pad"], set_["tall"]
    tight = .965
    total = sum(at[c][2] for c in text) * tight
    if room:
        high = min(high, room * S / total)
    left = x * S - total * high / 2
    sheet = _art("figures")
    for c in text:
        x0, w, long = at[c]
        piece = sheet.crop((x0, 0, x0 + w, tall))
        if high != 1:
            piece = piece.resize((round(w * high), round(tall * high)), Image.Resampling.LANCZOS)
        image.paste(piece, (round(left - pad * high), round(y * S - (tall - pad) * high)), piece)
        left += long * high * tight
    return total * high / S


def frame(image, x, y, who, *, mirror=False):
    """A side's logo behind glass in a glowing ice border, 300 by 232."""
    border, inside = _art("frame"), _art("frame-inside").convert("L")
    room = px(34)
    if mirror:
        border, inside = (a.transpose(Image.Transpose.FLIP_LEFT_RIGHT) for a in (border, inside))
    at = (px(x) - room, px(y) - room)
    small = _art("glass").convert("RGB").crop((0, 0, 40, 30)).resize(border.size)
    pane = Image.blend(small, Image.new("RGB", border.size, who.colour), .42)
    glow = Image.radial_gradient("L").resize(border.size).point(lambda v: max(0, 120 - v))
    pane.paste((232, 246, 255), (0, 0), glow)
    image.paste(pane, at, inside.point(lambda v: v * 215 // 255))
    B.crest(image, who, tuple(px(v) for v in (x + 24, y + 18, x + 276, y + 214)))
    image.paste(border, at, border)


def frosted(image, points, alpha=255):
    """Frost growing over a shape already drawn."""
    xs, ys = [px(x) for x, _ in points], [px(y) for _, y in points]
    w, h = max(xs) - min(xs), max(ys) - min(ys)
    cover = Image.new("L", (w * 2, h * 2), 0)
    ImageDraw.Draw(cover).polygon([((px(x) - min(xs)) * 2, (px(y) - min(ys)) * 2) for x, y in points], fill=alpha)
    from PIL import ImageChops
    cover, rime = cover.resize((w, h), Image.Resampling.BOX), _art("rime")
    rime = rime.crop((0, 0, rime.height, rime.height)).resize((w, h))
    for ice in (rime, rime.transpose(Image.Transpose.ROTATE_180)):
        image.paste((236, 248, 255), (min(xs), min(ys)), ImageChops.multiply(ice.getchannel("A").point(lambda v: v), cover))


@lru_cache(maxsize=16)
def _flake(size, fill):
    edge = px(size * 1.6)
    from PIL import ImageFilter
    mask = Image.new("RGB", (edge * 2, edge * 2), 0)
    B.snowflake(mask, edge, edge, px(size), (255, 255, 255))
    mask = mask.convert("L")
    return mask, mask.filter(ImageFilter.GaussianBlur(px(5))).point(lambda v: min(255, v * 2))


def flake(image, x, y, size, fill=(255, 255, 255), glow=(70, 190, 255)):
    mask, halo = _flake(size, fill)
    at = (px(x) - mask.width // 2, px(y) - mask.height // 2)
    image.paste(glow, at, halo)
    image.paste(fill, at, mask)


def block(image, x0, y0, x1, y1, stops=((226, 246, 255), (92, 204, 255), (18, 104, 226)), alpha=255):
    """A bar cut from ice, with snow along the top."""
    x0, y0, x1, y1 = (px(v) for v in (x0, y0, x1, y1))
    w, h = max(2, x1 - x0), max(2, y1 - y0)
    ramp = Image.new("RGB", (1, 24))
    for i in range(24):
        ramp.putpixel((0, i), B._ramp(stops, i / 23))
    ice = ramp.resize((w, h), Image.Resampling.BICUBIC)
    light = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(light)
    d.polygon([(0, 0), (w * .42, 0), (w * .22, h), (0, h)], fill=64)
    d.line((w - 1, 0, w - 1, h), fill=110, width=max(1, px(1.2)))
    d.rectangle((0, 0, w, min(h, px(4))), fill=235)
    ice.paste((255, 255, 255), (0, 0), light)
    image.paste(ice, (x0, y0), None if alpha == 255 else Image.new("L", (w, h), alpha))


def stage(image, box, who, face=None):
    """A large pane in a side's ice: a player's photo rising from it, or the logo."""
    from PIL import ImageFilter
    x0, y0, x1, y1 = box
    corners = [(x0 + 40, y0), (x1 - 40, y0), (x1, y0 + 40), (x1, y1 - 40), (x1 - 40, y1), (x0 + 40, y1), (x0, y1 - 40), (x0, y0 + 40)]
    left, top, w, h, room = px(x0), px(y0), px(x1 - x0), px(y1 - y0), 60
    cover = Image.new("L", (w * 2, h * 2), 0)
    ImageDraw.Draw(cover).polygon([((px(x) - left) * 2, (px(y) - top) * 2) for x, y in corners], fill=255)
    cover = cover.resize((w, h), Image.Resampling.BOX)
    halo = Image.new("L", (w + 2 * room, h + 2 * room), 0)
    halo.paste(cover, (room, room))
    halo = halo.resize((halo.width // 4, halo.height // 4)).filter(ImageFilter.GaussianBlur(9)).resize(halo.size, Image.Resampling.BICUBIC)
    image.paste((90, 200, 255), (left - room, top - room), halo.point(lambda v: v * 150 // 255))
    pane = Image.blend(B.coat(who, w, h, 19), Image.new("RGB", (w, h), B.DEEP), .42)
    pane.paste((205, 235, 255), (0, 0), Image.radial_gradient("L").resize((w, h)).point(lambda v: max(0, 120 - v)))
    if face is not None:
        B.place(pane, face, (px(18), px(12), w - px(18), h), foot=True)
    else:
        inset = px(min(x1 - x0, y1 - y0) * .1)
        B.crest(pane, who, (inset, inset, w - inset, h - inset))
    image.paste(pane, (left, top), cover)
    d, r = ImageDraw.Draw(image), px(3.5)
    d.line([(px(x), px(y)) for x, y in corners + corners[:1]], fill=(226, 246, 255), width=2 * r)
    for x, y in corners:
        d.ellipse((px(x) - r, px(y) - r, px(x) + r, px(y) + r), fill=(226, 246, 255))


def thing(image, name, x, y, high):
    """One of the big frozen pieces (trophy, FINAL, CHAMPIONS, V), centred on ``x``, its top on ``y``."""
    art = _art(name)
    k = px(high) / art.height
    if abs(k - 1) > .01:
        art = art.resize((round(art.width * k), px(high)), Image.Resampling.LANCZOS)
    image.paste(art, (px(x) - art.width // 2, px(y)), art)
    return art.width / S
