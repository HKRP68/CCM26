"""The CIPL over-by-over scoreboard, drawn as a daytime TV broadcast graphic.

DESIGN SAMPLE: nothing in the bot uses this yet. ``render`` draws a dict of
plain values; ``tools/cipl_card_samples.py`` holds worked examples of it.

The look is CIPL's own: both sides' colours across the top, white panels below
and a runs-per-over chart. ISPL is a painted street wall and 3TC a night arena.

A view has:
``i`` innings, ``t`` title, ``k`` phase tag, ``hot`` true for a deciding over,
``a``/``b`` batting and bowling colours, ``ac``/``bc`` their codes, ``an``/``bn``
their names, ``s`` score,
``o``/``n`` over and overs, ``bs`` the bowling side's total or None,
``c`` ``[need, balls, rrr, crr]`` or ``r`` ``[projected, crr]``,
``bat`` ``[name, runs, balls, milestone]`` (striker first), ``ps`` ``[runs, balls]``,
``bowl`` ``[name, wickets, runs, overs]``, ``lw`` the last wicket or None, ``l`` last over's balls, ``lr`` its
runs, ``or``/``ow`` runs and wickets per over, ``w`` batting win % or None.
"""

from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

FONTS = Path(__file__).resolve().parents[1] / "assets" / "fonts"
WIDTH, TOP, BAND, STRIP, BOARD, FOOT = 1280, 76, 292, 104, 452, 76
INK, PAPER, PANEL, WHITE = (15, 21, 33), (229, 233, 239), (255, 255, 255), (255, 255, 255)
SOFT, RULE = (84, 94, 112), (214, 220, 228)
RED, GREEN, AMBER = (212, 32, 48), (16, 138, 82), (255, 190, 26)
_FILES = {"figure": "BebasNeue-Regular", "bold": "Montserrat-ExtraBold",
          "text": "BricolageGrotesque-Regular"}


@lru_cache(maxsize=96)
def _font(kind, size):
    return ImageFont.truetype(str(FONTS / f"{_FILES[kind]}.ttf"), size)


def _rgb(value):
    value = str(value).lstrip("#")
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))


def _mix(a, b, part):
    return tuple(round(x + (y - x) * part) for x, y in zip(a, b))


def _on(colour):
    return INK if .299 * colour[0] + .587 * colour[1] + .114 * colour[2] > 150 else WHITE


def _write(draw, x, y, text, kind, size, fill, *, anchor="ls", width=None):
    """Draw text, shrinking then trimming it to ``width``. Returns its width."""
    text = str(text)
    least = int(size * .72)
    while width and size > least and _font(kind, size).getlength(text) > width:
        size -= 2
    font = _font(kind, size)
    if width and font.getlength(text) > width:
        while text and font.getlength(text + "…") > width:
            text = text[:-1]
        text = text.rstrip() + "…"
    draw.text((x, y), text, font=font, fill=fill, anchor=anchor)
    return font.getlength(text)


def _smooth(image, box, fill, paint):
    """Fill the shape ``paint`` draws in ``box``, with clean edges."""
    over, left, top = 4, int(box[0]), int(box[1])
    w, h = int(box[2] - left) + 2, int(box[3] - top) + 2
    mask = Image.new("L", (w * over, h * over), 0)
    paint(ImageDraw.Draw(mask), lambda x, y: ((x - left) * over, (y - top) * over))
    image.paste(fill, (left, top), mask.resize((w, h), Image.LANCZOS))


def _dot(image, x, y, r, fill):
    box = (x - r, y - r, x + r, y + r)
    _smooth(image, box, fill, lambda d, at: d.ellipse((*at(*box[:2]), *at(*box[2:])), fill=255))


def _tile(image, box, fill):
    _smooth(image, box, fill, lambda d, at: d.rounded_rectangle((*at(*box[:2]), *at(*box[2:])), 40, fill=255))


def _name(draw, x, y, name, size, fill, width):
    """A side's name on one line, or two when that keeps it larger."""
    words, font = name.upper().split(), _font("figure", size)
    whole = " ".join(words)
    if font.getlength(whole) <= width or len(words) < 2:
        return _write(draw, x, y, whole, "figure", size, fill, width=width)
    pairs = [(" ".join(words[:i]), " ".join(words[i:])) for i in range(1, len(words))]
    pair = min(pairs, key=lambda p: max(font.getlength(line) for line in p))
    small = int(size * .92)
    for step, line in enumerate(pair):
        _write(draw, x, y + int((step * 1.0 - .5) * small), line, "figure", small, fill, width=width)


def _slab(size, colour, lean):
    """A side's colour, lit from the outer edge."""
    ramp = Image.linear_gradient("L").rotate(90 if lean > 0 else -90).resize(size)
    dark = _mix(colour, (0, 0, 0), .3 if _on(colour) == WHITE else .1)
    return ImageOps.colorize(ramp, _mix(colour, WHITE, .07), dark)


def _crest(image, cx, cy, size, code, colour, logo=None):
    """The side's logo on a white disc, or its code when it has none."""
    over = 3
    disc = Image.new("L", (size * over, size * over), 0)
    ImageDraw.Draw(disc).ellipse((0, 0, size * over - 1, size * over - 1), fill=255)
    disc = disc.resize((size, size), Image.LANCZOS)
    at = (int(cx - size / 2), int(cy - size / 2))
    image.paste(WHITE, at, disc)
    if logo is not None:
        inner = int(size * .74)
        logo = ImageOps.contain(logo.convert("RGBA"), (inner, inner), Image.LANCZOS)
        image.paste(logo, (int(cx - logo.width / 2), int(cy - logo.height / 2)), logo)
        return
    ink = colour if _on(colour) == WHITE else _mix(colour, INK, .72)
    size_ = int(size * .52)
    while _font("figure", size_).getlength(code) > size * .74:
        size_ -= 2
    box = _font("figure", size_).getbbox(code, anchor="ls")
    ImageDraw.Draw(image).text((cx, cy - (box[1] + box[3]) / 2), code,
                               font=_font("figure", size_), fill=ink, anchor="ms")


def _header(image, view):
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, WIDTH, TOP), fill=INK)
    room = 1190
    if view.get("k"):
        tag, hot = view["k"].upper(), view.get("hot")
        wide = _font("figure", 46).getlength(tag) + 64
        draw.rectangle((WIDTH - wide, 0, WIDTH, TOP), fill=RED if hot else AMBER)
        _write(draw, WIDTH - wide / 2, 55, tag, "figure", 46, WHITE if hot else INK, anchor="ms")
        room -= wide
    _write(draw, 44, 55, view["t"].upper(), "figure", 46, WHITE, width=room)


def _band(image, view, a, b, logos):
    """Both sides across the frame, the batting side taking the larger share."""
    y = TOP
    image.paste(_slab((WIDTH, BAND), a, 1), (0, y))
    over = 3                             # drawn large, so the slope is smooth
    mask = Image.new("L", (WIDTH * over, BAND * over), 0)
    edge = [(882, 0), (WIDTH, 0), (WIDTH, BAND), (818, BAND)]
    ImageDraw.Draw(mask).polygon([(p * over, q * over) for p, q in edge], fill=255)
    mask = mask.resize((WIDTH, BAND), Image.LANCZOS)
    image.paste(_slab((WIDTH, BAND), b, -1), (0, y), mask)
    draw = ImageDraw.Draw(image)
    for shift in range(-4, 5):
        draw.line((882 + shift, y, 818 + shift, y + BAND), fill=WHITE, width=2)

    front, back = _on(a), _on(b)
    _crest(image, 138, y + 146, 188, view["ac"].upper(), a, logos[0])
    x = 268
    _write(draw, x, y + 72, view["an"].upper(), "figure", 62, front, width=560)
    used = _write(draw, x - 6, y + 258, view["s"], "figure", 212, front, width=412)
    room = 812 - (x + used + 22)
    _write(draw, x + used + 22, y + 196, "OVER", "figure", 42, front, width=room)
    _write(draw, x + used + 22, y + 256, f"{view['o']}/{view['n']}", "figure", 64, front, width=room)

    _crest(image, 956, y + 88, 112, view["bc"].upper(), b, logos[1])
    _name(draw, 1030, y + 106, view["bn"], 50, back, 222)
    if view.get("bs"):
        total, overs = view["bs"]
        used = _write(draw, 900, y + 236, total, "figure", 100, back)
        _write(draw, 900 + used + 18, y + 234, f"({overs})", "text", 36, back)
    else:
        _write(draw, 900, y + 226, "Yet to bat", "bold", 42, back, width=340)


def _equation(image, view):
    """What it will take, on one line across the frame."""
    y = TOP + BAND
    draw = ImageDraw.Draw(image)
    hot = bool(view.get("hot"))
    draw.rectangle((0, y, WIDTH, y + STRIP), fill=RED if hot else INK)
    soft = WHITE if hot else (176, 186, 204)
    if view.get("c"):
        need, balls, rrr, crr = view["c"]
        rates = [("REQ. RATE", rrr), ("RUN RATE", crr)]
        words = f"NEED {need} FROM {balls} BALL{'' if balls == 1 else 'S'}"
    else:
        projected, crr = view["r"]
        rates = [("RUN RATE", crr)] if projected else []
        words = f"PROJECTED {projected}" if projected else "FIRST BALL COMING UP"
    x = 1240
    for label, value in reversed(rates):
        x -= _write(draw, x, y + 72, value, "figure", 60, WHITE, anchor="rs") + 14
        x -= _write(draw, x, y + 70, label, "figure", 38, soft, anchor="rs") + 40
    _write(draw, 44, y + 80, words, "figure", 84, WHITE, width=x - 44)


def _panel(draw, left, top, right, bottom):
    draw.rectangle((left, top, right, bottom), fill=PANEL)


def _ball(image, draw, cx, cy, size, ball):
    low = ball.lower()
    fill = (RED if low.startswith("w") and not low.startswith("wd") else
            {"4": (24, 92, 200), "6": (108, 42, 168)}.get(ball, (226, 231, 238)))
    half = size / 2
    _tile(image, (cx - half, cy - half, cx + half, cy + half), fill)
    if ball == "0":
        _dot(image, cx, cy, 8, SOFT)
        return
    points = int(size * .74) if len(ball) == 1 else int(size * .56)
    _write(draw, cx, cy + points * .35, ball.upper() if len(ball) == 1 else ball,
           "figure", points, _on(fill), anchor="ms")


def _people(image, view, a, b, y):
    draw = ImageDraw.Draw(image)
    _panel(draw, 24, y, 668, y + 252)
    _panel(draw, 684, y, 1256, y + 252)
    # A light side's colour is lost on white, so its marks get a dark edge.
    draw.rectangle((24, y, 668, y + 7), fill=a)
    draw.rectangle((684, y, 1256, y + 7), fill=b)

    for i, (name, runs, balls, tag) in enumerate(view["bat"]):
        line = y + 78 + i * 74
        if i == 0:
            _smooth(image, (44, line - 34, 66, line), RED, lambda d, at: d.polygon(
                [at(44, line - 34), at(44, line - 2), at(66, line - 18)], fill=255))
        right, wide = 640 - 78, _font("figure", 70).getlength(str(runs))
        if tag:                          # the milestone lights up the figure
            draw.rectangle((right - wide - 14, line - 54, right + 14, line + 14), fill=AMBER)
        _write(draw, 640, line, balls, "text", 38, SOFT, anchor="rs")
        _write(draw, right, line + 5, runs, "figure", 70, INK, anchor="rs")
        _write(draw, 82, line, name, "bold" if i == 0 else "text", 38 if i == 0 else 41,
               INK, width=right - wide - 24 - 82)
    draw.line((44, y + 184, 648, y + 184), fill=RULE, width=2)
    if view.get("ps"):
        used = _write(draw, 44, y + 230, "Partnership", "text", 34, SOFT)
        used += _write(draw, 44 + used + 16, y + 233, view["ps"][0], "figure", 48, INK) + 16
        _write(draw, 44 + used + 12, y + 230, f"({view['ps'][1]})", "text", 34, SOFT)
    else:
        _write(draw, 44, y + 230, "Openers at the crease", "text", 34, SOFT)

    tag = next((row[3] for row in view["bat"] if row[3]), None)
    if tag:
        pill = _font("figure", 40).getlength(tag) + 32
        draw.rectangle((648 - pill, y + 196, 648, y + 240), fill=AMBER)
        _write(draw, 648 - pill / 2, y + 233, tag, "figure", 40, INK, anchor="ms")

    if not view["bowl"]:
        _write(draw, 708, y + 78, f"{view['bc'].upper()} to open the bowling", "bold", 36, INK, width=524)
        _write(draw, 708, y + 134, "Captain is choosing", "text", 38, SOFT, width=524)
        return
    for i, (name, wickets, runs, overs) in enumerate(view["bowl"]):
        line = y + 78 + i * 74
        _write(draw, 1232, line, f"{overs} ov", "text", 34, SOFT, anchor="rs")
        used = _write(draw, 1232 - 104, line + 5, f"{wickets}/{runs}", "figure", 70, INK, anchor="rs")
        _write(draw, 708, line, name, "text", 41, INK, width=1232 - 104 - used - 18 - 708)
    draw.line((704, y + 184, 1236, y + 184), fill=RULE, width=2)
    if view.get("lw"):
        _write(draw, 708, y + 230, f"Last out: {view['lw']}", "text", 34, SOFT, width=524)
    else:
        _write(draw, 708, y + 230, "No wicket yet", "text", 34, SOFT)


def _over(image, view, a, y):
    """Last over, ball by ball, beside every over so far."""
    draw = ImageDraw.Draw(image)
    _panel(draw, 24, y, 668, y + 156)
    _panel(draw, 684, y, 1256, y + 156)
    if view["l"]:
        _write(draw, 44, y + 48, "Last over", "text", 34, SOFT)
        _write(draw, 648, y + 51, f"{view['lr']} RUN{'' if view['lr'] == 1 else 'S'}", "figure", 46, INK, anchor="rs")
        count = max(6, len(view["l"]))
        size = min(76, (604 - 10 * (count - 1)) / count)
        for i, ball in enumerate(view["l"]):
            _ball(image, draw, 44 + size / 2 + i * (size + 10), y + 104, size, ball)
    else:
        _write(draw, 44, y + 48, "Last over", "text", 34, SOFT)
        for i in range(6):
            _tile(image, (44 + i * 86, y + 66, 120 + i * 86, y + 142), RULE)
            _tile(image, (47 + i * 86, y + 69, 117 + i * 86, y + 139), PANEL)

    left, right, base, tall = 708, 1232, y + 138, 54
    _write(draw, left, y + 48, "Runs per over", "text", 34, SOFT)
    runs, wickets = view.get("or") or [], view.get("ow") or []
    if runs:
        _write(draw, right, y + 51, f"BEST {max(runs)}", "figure", 46, INK, anchor="rs")
    step = (right - left) / max(view["n"], 1)
    bar = max(3, step * .72)
    colour = a if _on(a) == WHITE else _mix(a, INK, .12)
    peak = max([12, *runs])
    for n in range(view["n"]):
        x = left + n * step
        if n < len(runs):
            top = base - max(3, tall * runs[n] / peak)
            draw.rectangle((x, top, x + bar, base), fill=colour)
            for w in range(min(2, wickets[n] if n < len(wickets) else 0)):
                r = min(6, bar / 2)
                middle, high = x + bar / 2, top - r - 3 - w * (r * 2 + 2)
                _dot(image, middle, high, r, RED)
        else:
            draw.rectangle((x, base - 3, x + bar, base), fill=RULE)


def _win(image, view, a, b, y):
    """The chase as a tug of war, closing the frame in both colours."""
    draw, win = ImageDraw.Draw(image), max(0, min(100, int(view["w"])))
    middle = WIDTH * win / 100
    draw.rectangle((0, y, WIDTH, y + FOOT), fill=b)
    if win:
        draw.rectangle((0, y, middle, y + FOOT), fill=a)
    draw.rectangle((middle - 4, y, middle + 4, y + FOOT), fill=WHITE)
    # A label only sits on its own colour, so a thin side's moves across.
    mine, theirs = f"{view['ac'].upper()} {win}%", f"{view['bc'].upper()} {100 - win}%"
    font = _font("figure", 56)
    if middle > font.getlength(mine) + 70:
        _write(draw, 44, y + 58, mine, "figure", 56, _on(a))
    if WIDTH - middle > font.getlength(theirs) + 70:
        _write(draw, 1236, y + 58, theirs, "figure", 56, _on(b), anchor="rs")
    ink = _on(a) if win >= 50 else _on(b)
    if 28 <= win <= 72:
        _write(draw, (44 + font.getlength(mine) + middle) / 2 if win >= 50 else
               (middle + 1236 - font.getlength(theirs)) / 2, y + 50, "Win chance", "text", 32, ink, anchor="ms")


def render(view, logos=(None, None)):
    """Draw a view. ``logos`` are the batting and bowling sides' PIL images."""
    chase = view.get("w") is not None
    image = Image.new("RGB", (WIDTH, TOP + BAND + STRIP + BOARD + (FOOT if chase else 0)), PAPER)
    a, b = _rgb(view["a"]), _rgb(view["b"])
    _header(image, view)
    _band(image, view, a, b, logos)
    _equation(image, view)
    y = TOP + BAND + STRIP + 16
    _people(image, view, a, b, y)
    _over(image, view, a, y + 252 + 12)
    if chase:
        _win(image, view, a, b, image.height - FOOT)
    return image
