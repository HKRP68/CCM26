"""Make the frozen art the Season 7 match board is put together from.

``python3 -m tools.s7_winter_art`` writes ``assets/cmu_s7/winter``. The bot only
pastes these, so the slow work is done here once. Everything is computed; no
outside pictures are used.
"""

import json
import math
import random

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from services.s7 import brand as B
from services.s7.winter import ART, H, S, W

NAVY = np.array((3, 8, 38), float)


def blur(a, r):
    """A soft blur in floats: three box passes."""
    r = max(1, int(r))
    for _ in range(3):
        for axis in (0, 1):
            pad = [(0, 0), (0, 0)]
            pad[axis] = (r + 1, r)
            c = np.cumsum(np.pad(a, pad, mode="edge"), axis=axis)
            n = a.shape[axis]
            hi, lo = np.take(c, range(2 * r + 1, 2 * r + 1 + n), axis), np.take(c, range(n), axis)
            a = (hi - lo) / (2 * r + 1)
    return a


def cells(w, h, step, seed):
    """Broken ice: ``(shade 0..1 of each plate, distance to the nearest crack)``."""
    dice = np.random.default_rng(seed)
    gw, gh = w // step + 3, h // step + 3
    px = (np.arange(gw)[None, :] - 1 + dice.uniform(.05, .95, (gh, gw))) * step
    py = (np.arange(gh)[:, None] - 1 + dice.uniform(.05, .95, (gh, gw))) * step
    tone = dice.uniform(0, 1, (gh, gw))
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    cx, cy = (x // step).astype(int) + 1, (y // step).astype(int) + 1
    first, second, shade = np.full((h, w), 1e9, np.float32), np.full((h, w), 1e9, np.float32), np.zeros((h, w), np.float32)
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            j, i = np.clip(cy + dy, 0, gh - 1), np.clip(cx + dx, 0, gw - 1)
            d = np.hypot(px[j, i] - x, py[j, i] - y)
            near = d < first
            second = np.where(near, first, np.minimum(second, d))
            shade = np.where(near, tone[j, i], shade)
            first = np.where(near, d, first)
    return shade, second - first


def fern(draw, dice, x, y, angle, length, wide, depth=0):
    """One frond of frost, branching at sixty degrees as ice does."""
    steps = max(4, int(length / (13 if depth else 17)))
    step, bend = length / steps, dice.uniform(-.012, .012)
    for i in range(steps):
        nx, ny = x + math.cos(angle) * step, y + math.sin(angle) * step
        left = 1 - i / steps
        draw.line((x, y, nx, ny), fill=int(70 + 185 * left * (.8 if depth else 1)), width=max(1, round(wide * left)))
        x, y, angle = nx, ny, angle + bend
        if depth < 2 and i > 0:
            for side in (-1, 1):
                if dice.random() < .93:
                    reach = length * (.40 if depth == 0 else .32) * (left ** .75) * dice.uniform(.55, 1.1)
                    if reach > 7:
                        fern(draw, dice, x, y, angle + side * math.pi / 3 * dice.uniform(.88, 1.08), reach, wide * .55, depth + 1)


def frost(w, h, seeds, seed):
    """Ferns as light 0..1. ``seeds``: ``(x, y, angle, length)``."""
    dice, layer = random.Random(seed), Image.new("L", (w * 2, h * 2), 0)
    d = ImageDraw.Draw(layer)
    for x, y, angle, length in seeds:
        fern(d, dice, x * 2, y * 2, angle, length * 2, 5 * S)
    a = np.asarray(layer.resize((w, h), Image.Resampling.BOX), float) / 255
    return np.clip(a + blur(a, 5 * S) * .5 + blur(a, 22 * S) * .45, 0, 1)


def ground():
    w, h = int(W * S), int(H * S)
    dice = np.random.default_rng(7)
    small = 4
    y, x = np.mgrid[0:h // small + 1, 0:w // small + 1].astype(float)
    u, v = x / x.max(), y * small / w                     # both in card widths
    base = NAVY + np.exp(-((u - .5) ** 2 * 5 + (v - .27) ** 2 * 9))[..., None] * np.array((4, 24, 66))
    base += (v / v.max())[..., None] * np.array((0, 6, 22))
    # Curtains of aurora behind the header, silver at their hem.
    for at, sway, tall, tint, power in ((.10, .055, .34, (20, 140, 246), .75), (.17, .04, .30, (84, 236, 250), .62), (.07, .07, .25, (206, 224, 246), .52),
                                        (.92, .05, .24, (20, 110, 235), .34)):
        p = dice.uniform(0, 6.3, 4)
        hem = at + .12 + sway * (np.sin(u * 5.1 + p[0]) + .55 * np.sin(u * 11.3 + p[1]))
        up = hem - v
        rays = .55 + .28 * np.sin(u * 41 + 3 * np.sin(u * 7 + p[2])) + .17 * np.sin(u * 97 + p[3])
        glow = np.where(up > 0, np.exp(-up / (tall * .42)), np.exp(up / .018)) * np.clip(rays, .08, 1) * power
        base += blur(glow, 2)[..., None] * np.array(tint) * .50
    base = np.asarray(Image.fromarray(np.clip(base, 0, 255).astype(np.uint8)).resize((w, h), Image.Resampling.BICUBIC), float)
    # Plates of ice under the surface, their cracks catching the light.
    for step, seed, lit in ((int(210 * S), 3, .15), (int(84 * S), 9, .06)):
        shade, crack = cells(w, h, step, seed)
        base *= 1 + (shade[..., None] - .5) * lit * 1.5
        base += np.exp(-crack / (1.3 * S))[..., None] * np.array((92, 160, 226)) * lit
    # Frost creeping in from the edges.
    k, seeds = random.Random(21), []
    for side in (0, 1):
        for n in range(17):
            py = (n + k.uniform(.1, .9)) / 17 * h
            aim = k.uniform(-.75, .75)
            seeds.append((0 if side == 0 else w, py, aim if side == 0 else math.pi + aim, k.uniform(80, 230) * S))
    for n in range(11):
        seeds.append(((n + k.uniform(.1, .9)) / 11 * w, h, -math.pi / 2 + k.uniform(-.6, .6), k.uniform(80, 190) * S))
        seeds.append(((n + k.uniform(.1, .9)) / 11 * w, 0, math.pi / 2 + k.uniform(-.6, .6), k.uniform(60, 150) * S))
    base += frost(w, h, seeds, 5)[..., None] * np.array((150, 205, 250)) * .44
    image = Image.fromarray(np.clip(base, 0, 255).astype(np.uint8))
    glass = Image.fromarray(np.clip(np.asarray(image.filter(ImageFilter.GaussianBlur(20 * S)), float) * .80 + np.array((17, 36, 74)), 0, 255).astype(np.uint8))
    # Snow in the air, some of it out of focus.
    for r, count, alpha in ((1.6, 210, 150), (3, 60, 120), (9, 12, 34)):
        layer = Image.new("L", image.size, 0)
        d = ImageDraw.Draw(layer)
        for _ in range(count):
            px, py, q = k.uniform(0, w), k.uniform(0, h), r * S * k.uniform(.5, 1.3)
            d.ellipse((px - q, py - q, px + q, py + q), fill=int(alpha * k.uniform(.4, 1)))
        image.paste((226, 243, 255), (0, 0), layer.filter(ImageFilter.GaussianBlur(r * S * .22)))
    image.save(ART / "ground.jpg", quality=90, subsampling=0)
    # The glass is only ever soft, so a small copy is as good.
    glass.resize((w // 8, h // 8), Image.Resampling.BOX).save(ART / "glass.webp", quality=95, method=6)


def frozen(m, pad, seed):
    """``m`` (0..1) as a thing cut out of ice, with snow on top and icicles below."""
    tall, w = m.shape
    dice = np.random.default_rng(40 + seed)
    y, x = np.mgrid[0:tall, 0:w].astype(float)
    # Rounded edges, lit from the upper left.
    high = (blur(m, 3 * S) * .35 + blur(m, 7 * S) * .65) * m
    gy, gx = np.gradient(high)
    k = 17 * S
    nz = 1 / np.sqrt(1 + (gx * k) ** 2 + (gy * k) ** 2)
    lit = (-gx * k * -.45 + gy * k * .75) * nz                      # above 0 faces the light
    shade, crack = cells(w, tall, int(44 * S), 70 + seed)
    down = np.clip((y - pad) / (tall - 2 * pad), 0, 1)
    ink = np.array((255, 255, 255)) * (1 - down[..., None]) + np.array((203, 232, 255)) * down[..., None]
    ink = ink * (1 - .13 * (1 - shade[..., None]) * (.35 + .65 * down[..., None]))
    ink += np.exp(-crack / (1.1 * S))[..., None] * np.array((-74, -42, -14)) * (.25 + .75 * down[..., None])
    ink += np.clip(lit, 0, 1)[..., None] * 90
    ink += np.clip(-lit, 0, 1)[..., None] * np.array((-196, -128, -52))
    ink += np.array((-60, -26, 0)) * (np.clip(down - .62, 0, 1) ** 1.3)[..., None] * 1.5
    # Snow lying on whatever faces up.
    wave = blur(dice.uniform(0, 1, (tall, w)), 7 * S)
    wave = (wave - wave.min()) / (np.ptp(wave) + 1e-9)
    deep = (4 + 13 * wave) * S
    above = np.zeros_like(m)
    for step in range(1, int(18 * S)):
        shifted = np.zeros_like(m)
        shifted[step:] = m[:-step]
        above = np.where((step < deep), np.maximum(above, 1 - shifted), above)
    lifted = np.zeros_like(m)
    up = int(5 * S)
    lifted[:-up] = m[up:]
    snow = blur(np.clip(np.maximum(m * above, lifted * (1 - m) * (wave > .25)), 0, 1) * (blur(np.abs(gx), 2) < blur(np.abs(gy), 2) * 1.5 + .002), 1.2 * S)
    snow = np.clip(snow * 1.5, 0, 1)
    # Icicles from what hangs free, longest first.
    ice = Image.new("L", (w * 2, tall * 2), 0)
    d, roll = ImageDraw.Draw(ice), random.Random(90 + seed)
    solid = m > .5
    px = pad
    while px < w - pad:
        ends = [r for r in range(pad, tall - 2) if solid[r, int(px)] and not solid[r + 1, int(px)]]
        if ends and roll.random() < .75:
            r, wide, drop = roll.choice(ends), roll.uniform(3, 6.5) * S, roll.uniform(9, 34) * S
            r -= 4 * S
            d.polygon([((px - wide) * 2, r * 2), ((px + wide) * 2, r * 2), ((px - drop * .06) * 2, (r + drop + 4 * S) * 2)], fill=255)
        px += roll.uniform(8, 19) * S
    hang = np.asarray(ice.resize((w, tall), Image.Resampling.BOX), float) / 255 * (1 - m)
    body = np.clip(m + hang, 0, 1)
    ink = np.where((hang > .02)[..., None], np.array((176, 222, 255)) + np.clip(blur(hang, 2 * S) * 90 - 20, 0, 60)[..., None], ink)
    ink = ink * (1 - snow[..., None]) + np.array((255, 255, 255)) * snow[..., None]
    body = np.maximum(body, snow)
    # A dark rim keeps it off the background; a cold glow goes round that.
    rim = np.clip(blur(body, 4 * S) * 3.2, 0, 1)
    glow = np.clip(blur(body, 13 * S) * .85, 0, .8)
    alpha = np.maximum(np.maximum(body, rim * .92), glow)
    dark = np.array((2, 22, 78)) * rim[..., None] + np.array((60, 176, 255)) * (1 - rim[..., None])
    out = np.dstack([np.clip(ink, 0, 255) * body[..., None] + dark * (1 - body[..., None]), alpha * 255])
    return Image.fromarray(np.clip(out, 0, 255).astype(np.uint8), "RGBA")


def figures():
    """0-9 and the stroke, cut out of ice with snow on top."""
    size, pad, lean = int(318 * S), int(46 * S), .15
    face, sheet, at, x0 = B.font("figure", size), [], {}, 0
    tall = int(size * .74) + 2 * pad
    for n, char in enumerate("0123456789/"):
        long = face.getlength(char)
        slip = int(tall * lean)
        w = int(long) + 2 * pad + slip
        mask = Image.new("L", (w * 2, tall * 2), 0)
        big = B.font("figure", size * 2)
        base = tall - pad
        ImageDraw.Draw(mask).text((pad * 2, base * 2), char, font=big, fill=255, anchor="ls")
        mask = mask.transform(mask.size, Image.Transform.AFFINE, (1, lean, -lean * base * 2, 0, 1, 0), Image.Resampling.BICUBIC)
        m = np.asarray(mask.resize((w, tall), Image.Resampling.BOX), float) / 255
        sheet.append(frozen(m, pad, n))
        at[char] = [x0, w, round(long, 1)]
        x0 += w
    strip = Image.new("RGBA", (x0, tall))
    for picture, (x, _w, _l) in zip(sheet, at.values()):
        strip.paste(picture, (x, 0))
    strip.save(ART / "figures.webp", quality=92, method=6)
    (ART / "figures.json").write_text(json.dumps({"pad": pad, "tall": tall, "at": at}))


def frames():
    """The glowing ice border a logo sits in. The other corner's is its mirror."""
    w, h, room = int(300 * S), int(232 * S), int(34 * S)
    cut = 40 * S
    def outline(inset):
        a, b, c = room + inset, w + room - inset, h + room - inset
        t = room + inset
        k = cut - inset * .4
        return [(a, t), (b - k, t), (b, t + k), (b, c - k * 1.6), (b - k * 1.6, c), (a + k, c), (a, c - k)]
    full = (w + 2 * room, h + 2 * room)
    def filled(inset):
        big = Image.new("L", (full[0] * 2, full[1] * 2), 0)
        ImageDraw.Draw(big).polygon([(x * 2, y * 2) for x, y in outline(inset)], fill=255)
        return np.asarray(big.resize(full, Image.Resampling.BOX), float) / 255
    outer, inner = filled(0), filled(8 * S)
    band = outer - inner
    dice, k = random.Random(4), []
    corners = outline(4 * S)
    for (ax, ay), (bx, by) in zip(corners, corners[1:] + corners[:1]):
        n = max(2, int(math.hypot(bx - ax, by - ay) / (22 * S)))
        inward = math.atan2(by - ay, bx - ax) + math.pi / 2
        for i in range(n):
            t = (i + dice.random()) / n
            k.append((ax + (bx - ax) * t, ay + (by - ay) * t, inward + dice.uniform(-.7, .7), dice.uniform(14, 58) * S))
    ferns = frost(*full, k, 8) * outer
    shade, crack = cells(*full, int(26 * S), 31)
    glow = np.clip(blur(band, 5 * S) * 1.1 + blur(band, 13 * S) * 1.1, 0, 1)
    alpha = np.clip(np.maximum(np.maximum(band, glow * .85), ferns * .62), 0, 1)
    ice = np.array((214, 241, 255)) * (.80 + .28 * shade[..., None]) + np.exp(-crack / (1.2 * S))[..., None] * 60
    tint = ice * band[..., None] + (1 - band[..., None]) * (np.array((70, 186, 255)) * (1 - ferns[..., None]) + np.array((224, 244, 255)) * ferns[..., None])
    Image.fromarray(np.clip(np.dstack([tint, alpha * 255]), 0, 255).astype(np.uint8), "RGBA").save(ART / "frame.webp", quality=92, method=6)
    Image.fromarray((filled(4 * S) * 255).astype(np.uint8)).save(ART / "frame-inside.webp", lossless=True)


def rime():
    """Frost for the corner of a glass card, and for over the pitch."""
    w, h, k = int(330 * S), int(150 * S), random.Random(12)
    seeds = [(0, k.uniform(0, h), k.uniform(-.5, .6), k.uniform(20, 80) * S) for _ in range(9)]
    seeds += [(k.uniform(0, w * .8), 0, math.pi / 2 + k.uniform(-.6, .6), k.uniform(12, 52) * S) for _ in range(16)] + [(0, 0, .5, 150 * S)]
    a = frost(w, h, seeds, 2)
    Image.fromarray(np.dstack([np.full((h, w, 3), (222, 243, 255)), a * 190]).astype(np.uint8), "RGBA").save(ART / "rime.webp", quality=90, method=6)


def words():
    """The big words of the playoffs, in the same ice as the score."""
    for n, (name, text, high) in enumerate((("final", "FINAL", 230), ("champions", "CHAMPIONS", 224), ("versus", "V", 150))):
        size, pad, lean = int(high * S), int(40 * S), .15
        big, tall = B.font("figure", size * 2), int(size * .74) + 2 * pad
        w, base = int(big.getlength(text) / 2) + 2 * pad + int(tall * lean), tall - pad
        mask = Image.new("L", (w * 2, tall * 2), 0)
        ImageDraw.Draw(mask).text((pad * 2, base * 2), text, font=big, fill=255, anchor="ls")
        mask = mask.transform(mask.size, Image.Transform.AFFINE, (1, lean, -lean * base * 2, 0, 1, 0), Image.Resampling.BICUBIC)
        frozen(np.asarray(mask.resize((w, tall), Image.Resampling.BOX), float) / 255, pad, 20 + n).save(ART / f"{name}.webp", quality=90, method=6)


def trophy():
    """The cup the season is played for, carved out of ice."""
    w, tall, pad, k = int(470 * S), int(560 * S), int(44 * S), 3
    mask = Image.new("L", (w * k, tall * k), 0)
    d, cx = ImageDraw.Draw(mask), w / 2
    at = lambda x, y: ((cx + x * S) * k, (pad + y * S) * k)
    def sides(points):
        d.polygon([at(x, y) for x, y in points] + [at(-x, y) for x, y in reversed(points)], fill=255)
    for turn in (-1, 1):            # the handles
        for r, fill in ((92, 255), (62, 0)):
            x0, y0 = at(turn * 118 - r * .92, 96 - r)
            x1, y1 = at(turn * 118 + r * .92, 96 + r)
            d.ellipse((x0, y0, x1, y1), fill=fill)
    curve = [(136 - 8 * t - 104 * t ** 3.2, 26 + 236 * t) for t in (i / 30 for i in range(31))]
    sides(curve)
    sides([(150, 0), (150, 24), (138, 32)])
    sides([(24, 250), (17, 300), (24, 344)])
    sides([(40, 286), (46, 299), (40, 312)])
    sides([(64, 340), (84, 372)])
    sides([(104, 384), (122, 462)])
    sides([(140, 462), (140, 486)])
    m = np.asarray(mask.resize((w, tall), Image.Resampling.BOX), float) / 255
    cup = frozen(m, pad, 33)
    glow = Image.new("RGB", cup.size, 0)
    B.snowflake(glow, w // 2, int(pad + 132 * S), int(66 * S), (255, 255, 255))
    flake = glow.convert("L")
    cup.paste((14, 92, 214), (0, 0), flake.filter(ImageFilter.GaussianBlur(5 * S)).point(lambda v: v * 3 // 4))
    cup.paste((255, 255, 255), (0, 0), flake)
    cup.save(ART / "trophy.webp", quality=90, method=6)


if __name__ == "__main__":
    ART.mkdir(parents=True, exist_ok=True)
    for make in (ground, figures, frames, rime, words, trophy):
        make()
    print({p.name: f"{p.stat().st_size // 1024} KB" for p in sorted(ART.iterdir())})
