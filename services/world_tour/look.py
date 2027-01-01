"""What the World Tour pictures share: flat side colours, gold on dark ink, one clear line per player.

The lettering and shapes are those of the Season 7 cards (``services.s7.brand``), the
season's mark and its blue ice are not. A historic side wears a badge with its year, the
captain's own side its crest and colour.
"""
from functools import lru_cache
import logging
import time

from PIL import Image, ImageDraw

from services.s7 import brand as B
from services.world_tour import boss, heritage, teams as T

logger = logging.getLogger(__name__)
W, EDGE = 1280, 28
NIGHT, PLATE, INK = (9, 12, 24), (24, 31, 54), (14, 17, 32)
WHITE, CREAM, SOFT = (255, 255, 255), (255, 247, 226), (172, 184, 208)
GOLD, RED, GREEN, TRACK = (255, 198, 64), (255, 86, 86), (84, 220, 146), (46, 55, 86)
OWN = (22, 116, 226)                    # a captain who has not picked a colour
HEAD, TITLE, LINE, BAR = 262, 52, 80, 88
KEEP_SECONDS = 600
SIDES = {s.name: s for s in T.STAGES + boss.BOSSES + heritage.STAGES}


# ── The two sides ────────────────────────────────────────────────────

_own = {}                               # (user, team name) -> (when to read again, colour, crest)


def _mine(uid, name):
    """The captain's own colour and crest. Blocking."""
    key, now = (uid, name), time.monotonic()
    if _own.get(key, (0,))[0] <= now:
        colour = crest = None
        try:
            from services import card_identity as I
            from services.s7 import link
            session = I.open_session()
            try:
                colour = I.hex_to_rgb(I.team_colour(session, user_id=uid, team_name=name))
                crest = link.picture(I.team_logo_png(session, user_id=uid, team_name=name), 420)
            finally:
                if session is not None:
                    session.close()
        except Exception:
            logger.warning("World Tour picture: no crest for a side", exc_info=True)
        if len(_own) > 300:
            _own.clear()
        _own[key] = (now + KEEP_SECONDS, colour, crest)
    return _own[key][1:]


def sides(mine, theirs, uid=None, foe=None):
    """Your side and theirs. ``uid`` is ``None`` when your side is a lent one, and ``foe``
    is another captain when you play their champion XI."""
    out = []
    for name, user in ((mine, uid), (theirs, foe)):
        stage = SIDES.get(name)
        if stage is not None and user is None:
            colour = B.rgb(T.COLOURS[stage.code])
            code, year = T.badge(stage)
            out.append(B.Side(name, code, colour, B.mix(colour, NIGHT, .6), None, year))
        else:
            colour, crest = _mine(user, name) if user else (None, None)
            colour = tuple(colour or OWN)
            out.append(B.Side(name, B.initials(name) if B.latin(name) else "XI", colour, B.mix(colour, NIGHT, .6), crest))
    return B.apart(*out)                # when both look alike, the historic side is recoloured


def called(who):
    """The side's name as the fonts can write it. In a script they lack it is "My XI"."""
    return B.name(who.name, "My XI")


def short(who):
    return f"{who.code} {who.key}" if who.key[-1:].isdigit() else who.code


def crest(image, who, box):
    """The side's own crest, or a badge: letters, and the year of a historic side."""
    if who.logo is not None:
        B.place(image, who.logo, box)
        return
    x0, y0, x1, y1 = box
    r, cx, cy = min(x1 - x0, y1 - y0) / 2, (x0 + x1) / 2, (y0 + y1) / 2
    shield = [(-.86, -.96), (.86, -.96), (.86, .22), (0, 1), (-.86, .22)]
    for size, colour in ((1, GOLD), (.93, who.deep)):
        B.shape(image, [(cx + x * r * size, cy + y * r * size) for x, y in shield], colour)
    if who.key:
        B.write(image, cx, cy - r * .06, who.code, "figure", r * .82, WHITE, anchor="ms", width=r * 1.45, floor=.3)
        B.write(image, cx, cy + r * .5, who.key, "figure", r * .56, GOLD, anchor="ms", width=r * 1.0, floor=.3)
    else:
        B.write(image, cx, cy + r * .2, who.code, "figure", r * .9, WHITE, anchor="ms", width=r * 1.45, floor=.3)


@lru_cache(maxsize=64)
def _coat(colour, deep, wide, tall, turn):
    """A side's colour: flat, with two broad stripes like a shirt."""
    art = Image.new("RGB", (wide, tall), colour)
    for at, part in ((.16, .13), (.44, .07)):
        x = wide * (at if turn > 0 else 1 - at)
        B.shape(art, [(x, 0), (x + 74, 0), (x + 74 - tall * .28, tall), (x - tall * .28, tall)], B.mix(colour, WHITE, part))
    return art


def coat(who, wide, tall, turn=1):
    return _coat(who.colour, who.deep, int(wide), int(tall), turn)


# ── Bands ────────────────────────────────────────────────────────────

def ground(tall):
    return Image.new("RGB", (W, int(tall)), NIGHT)


def fill(image, y, tall, colour):
    ImageDraw.Draw(image).rectangle((0, y, W, y + tall - 1), fill=colour)


def mark(image, x, y, word="WORLD TOUR", size=34):
    """A small gold globe and the name of the tour. ``x``: its middle, ``y``: its baseline."""
    long, r, over = B.font("figure", size).getlength(word), size * .42, 4
    left, edge = x - (long + 2 * r + 12) / 2, int(r * over) + over
    globe = Image.new("L", (2 * edge, 2 * edge), 0)
    d, wide = ImageDraw.Draw(globe), max(4, int(r * .16 * over))
    d.ellipse((over, over, 2 * edge - over, 2 * edge - over), outline=255, width=wide)
    d.ellipse((edge * .58, over, edge * 1.42, 2 * edge - over), outline=255, width=wide)
    d.line((over, edge, 2 * edge - over, edge), fill=255, width=wide)
    globe = globe.resize((2 * edge // over,) * 2, Image.Resampling.LANCZOS)
    image.paste(GOLD, (int(left), int(y - size * .35 - r)), globe)
    B.lean(image, left + 2 * r + 12, y, word, "figure", size, GOLD)


def header(image, a, b, plates, tall=HEAD):
    """Both sides in their colours, room for the score between them. ``plates``: a line under each."""
    foot = 58
    B.shape(image, [(0, 0), (436, 0), (362, tall), (0, tall)], coat(a, 436, tall))
    B.shape(image, [(W - 362, 0), (W, 0), (W, tall), (W - 436, tall)], coat(b, 436, tall, -1))
    crest(image, a, (20, 14, 380, tall - foot - 12))
    crest(image, b, (W - 380, 14, W - 20, tall - foot - 12))
    slip = 74 * foot / tall
    B.shape(image, [(0, tall - foot), (362 + slip, tall - foot), (362, tall), (0, tall)], INK)
    B.shape(image, [(W - 436 + slip, tall - foot), (W, tall - foot), (W, tall), (W - 436, tall)], INK)
    for (words, colour), x, anchor in zip(plates, (24, W - 24), "lr"):
        B.write(image, x, tall - 16, words, "name", 40, colour, anchor=anchor + "s", width=330)


def banner(image, y, words, who=None, tall=BAR, gold=False):
    """Whose turn it is, or who won."""
    colour = GOLD if gold or who is None else who.colour
    fill(image, y, tall, colour)
    B.lean(image, W / 2, y + tall * .71, words, "figure", tall * .6, B.on(colour), anchor="m", width=W - 80, floor=.4)


def label(image, x, y, words, anchor="l", size=34):
    B.lean(image, x, y, words, "name", size, GOLD, anchor=anchor)


# ── A player's line ──────────────────────────────────────────────────

BAT_AT = ((770, "R"), (892, "B"), (990, "4s"), (1088, "6s"), (1232, "SR"))
BOWL_AT = ((812, "O"), (944, "R"), (1068, "W"), (1232, "ECON"))


def titles(image, y, words, columns):
    label(image, EDGE, y + 38, words)
    for x, word in columns:
        B.write(image, x, y + 38, word, "name", 31, SOFT, anchor="rs")
    return y + TITLE


def line(image, y, side, name, note, values, columns, big, *, lit):
    """One player. ``lit``: the one in the middle of things, on a pale plate."""
    ImageDraw.Draw(image).rectangle((EDGE - 6, y, W - EDGE + 6, y + LINE - 9), fill=CREAM if lit else PLATE)
    ImageDraw.Draw(image).rectangle((EDGE - 6, y, EDGE + 6, y + LINE - 9), fill=B.bright(side.colour, 80))
    ink, faint = (INK, (92, 88, 82)) if lit else (WHITE, SOFT)
    small = B.fit(note, "text", 30, 200)[0] if note else ""
    room = 640 - (B.font("text", 30).getlength(small) + 16 if small else 0) - EDGE
    long = B.write(image, EDGE + 24, y + 53, B.name(name, "Player").upper(), "name", 50, ink, width=room)
    if small:
        B.write(image, EDGE + 40 + long, y + 52, small, "text", 30, faint)
    for n, ((x, _), value) in enumerate(zip(columns, values)):
        if n == big:
            B.write(image, x, y + 58, value, "figure", 62, ink, anchor="rs", width=130)
        else:
            B.write(image, x, y + 54, value, "text", 42, faint, anchor="rs", width=118)
    return y + LINE


def overs(balls):
    return f"{balls // 6}.{balls % 6}" if balls % 6 else str(balls // 6)


def batter(image, y, side, p, *, lit):
    rate = f"{100 * p['r'] / p['b']:.0f}" if p["b"] else "–"
    return line(image, y, side, p["n"], str(p["rt"]), (p["r"], p["b"], p["4"], p["6"], rate), BAT_AT, 0, lit=lit)


def bowler(image, y, side, p, *, lit):
    rate = f"{6 * p['r'] / p['b']:.1f}" if p["b"] else "–"
    return line(image, y, side, p["n"], f"{p['rt']} · {p['st']}", (overs(p["b"]), p["r"], p["w"], rate), BOWL_AT, 2, lit=lit)


# ── Small pieces ─────────────────────────────────────────────────────

def star(image, x, y, r, got, lost=False):
    from math import cos, pi, sin
    points = lambda k: [(x + sin(i * pi / 5) * r * k * (1 if i % 2 == 0 else .46),
                         y - cos(i * pi / 5) * r * k * (1 if i % 2 == 0 else .46)) for i in range(10)]
    B.shape(image, points(1), GOLD if got else TRACK if lost else SOFT)
    if not got:
        B.shape(image, points(.72), NIGHT)


def wrap(text, kind, size, width, most=2):
    face, out = B.font(kind, size), [""]
    for word in str(text).split():
        longer = f"{out[-1]} {word}".strip()
        if out[-1] and face.getlength(longer) > width and len(out) < most:
            out.append(word)
        else:
            out[-1] = longer
    return out


def star_row(image, y, tall, stars, x0=EDGE, x1=W - EDGE):
    """``stars``: ``(state, text)``. State 1 is won, 0 still open, -1 out of reach."""
    step = (x1 - x0) / len(stars)
    for i, (state, text) in enumerate(stars):
        x = x0 + i * step
        star(image, x + 34, y + tall / 2, 32, state > 0, state < 0)
        lines = wrap(text, "name", 33, step - 96)
        for n, words in enumerate(lines):
            B.write(image, x + 78, y + tall / 2 + 12 + (n - (len(lines) - 1) / 2) * 34, words, "name", 33,
                    GOLD if state > 0 else SOFT if state < 0 else WHITE, width=step - 90)


def over_bars(image, y, tall, rows, length, now=0):
    """Runs each over. ``rows``: ``(side, runs, wickets)``, one or two, drawn next to each other."""
    label(image, EDGE, y + 38, "RUNS EACH OVER")
    x = EDGE + 236
    colours = [B.bright(side.colour, 84) for side, _, _ in rows]
    for (side, _, _), colour in zip(rows, colours):
        ImageDraw.Draw(image).rectangle((x, y + 16, x + 20, y + 36), fill=colour)
        x += 30 + B.write(image, x + 30, y + 38, short(side), "text", 30, SOFT) + 28
    n, base = max([length, *(len(r) for _, r, _ in rows)]), y + tall - 38
    peak, step, high = max([12, *(v for _, r, _ in rows for v in r)]), (W - 2 * EDGE) / n, tall - 108
    wide = min(48, step * .8 / len(rows))
    draw = ImageDraw.Draw(image)
    draw.rectangle((EDGE, base, W - EDGE, base + 2), fill=TRACK)
    for k, ((_, runs, wickets), colour) in enumerate(zip(rows, colours)):
        for i, scored in enumerate(runs):
            left = EDGE + (i + .5) * step + (k - len(rows) / 2) * wide
            top = base - max(3, high * scored / peak)
            draw.rectangle((left, top, left + wide - max(1, wide * .1), base - 1), fill=colour)
            for w in range(min(3, wickets[i] if i < len(wickets) else 0)):
                r, cx, cy = min(8, max(4, wide * .3)), left + wide * .45, top - 11 - w * 17
                B.shape(image, [(cx, cy - r), (cx + r, cy), (cx, cy + r), (cx - r, cy)], RED)
    each = 1 if n <= 10 else 5 if n <= 50 else 10
    for i in range(each, n + 1, each):
        B.write(image, EDGE + (i - .5) * step, base + 31, i, "text", 26, GOLD if i == now else SOFT, anchor="ms")


def chips(image, y, balls, x0, x1, tall=72):
    """The balls of an over, in the order they were bowled."""
    if not balls:
        return
    step = min(100, (x1 - x0) / len(balls))
    x = x1 - step * len(balls)
    for ball in balls:
        out = ball == "W" or ball.endswith("+W")
        colour = RED if out else GOLD if ball in ("4", "6") else TRACK if ball in ("0", "•") else CREAM
        ImageDraw.Draw(image).rounded_rectangle((x, y, x + step - 10, y + tall), 12, fill=colour)
        words = "•" if ball == "0" else "W" if out else ball.upper()
        size = 52 if len(words) == 1 else 38 if len(words) == 2 else 28
        B.write(image, x + (step - 10) / 2, y + tall / 2 + size * .35, words, "figure", size,
                WHITE if out or colour == TRACK else INK, anchor="ms", width=step - 16, floor=.4)
        x += step


def jpeg(image, gold=False):
    """The bytes of a picture. ``gold`` puts a frame round it."""
    if gold:
        framed = Image.new("RGB", (image.width + 32, image.height + 32), GOLD)
        framed.paste(image, (16, 16))
        image = framed
    return B.jpeg(image, 90)
