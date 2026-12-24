"""A picture of the field that is set, for the bowling and batting cards.

It is drawn from a handful of values, so there are only a few dozen different
pictures and Telegram keeps each one after the first upload. The signed link,
the upload and the route are the ones the ISPL and 3TC boards use
(``services/ispl_card_image.py``).
"""

import io
import logging

from PIL import Image, ImageDraw, ImageFilter

from engine import field_settings as F
from services.ispl_card_image import DEFAULT_COLOURS, TEAM_COLOURS, _font, _on, _rgb, link

logger = logging.getLogger(__name__)

MODE, VERSION = "field", 1
WIDTH, HEIGHT = 1280, 760
CX, CY, RX, RY = 424, 380, 392, 346        # the ground, tilted like a TV camera
SCALE = 2                                  # drawn large, then shrunk for smooth edges
NIGHT, PANEL, CREAM, MUTED = (13, 27, 33), (20, 40, 48), (250, 246, 232), (158, 180, 184)
GRASS, STRIPE, ROPE = (47, 125, 66), (55, 138, 74), (250, 246, 232)
GOOD, BAD = (112, 214, 132), (255, 134, 108)
ACCENT = {"powerplay": (255, 201, 40), "middle": (88, 196, 255), "death": (255, 112, 72)}


def view_from_state(state):
    """The drawn values: phase, field and the bowling side's colour."""
    from services import cipl_match as cm
    phase = cm.approach_phase(state)
    return {"m": MODE, "v": VERSION, "p": phase, "f": F.current_key(state, phase),
            "c": TEAM_COLOURS.get(state.get("bowl_team_emoji")) or DEFAULT_COLOURS[1]}


def picture_url(state):
    """The link naming this field's picture, or None to use words alone."""
    if not F.active(state):
        return None
    try:
        return link(view_from_state(state))
    except Exception:
        logger.exception("field picture skipped")
        return None


def _at(x, y):
    return (CX + x * RX) * SCALE, (CY + y * RY) * SCALE


def _oval(draw, r, **kw):
    x0, y0 = _at(-r, -r)
    x1, y1 = _at(r, r)
    draw.ellipse((x0, y0, x1, y1), **kw)


def _ground(image):
    draw = ImageDraw.Draw(image)
    _oval(draw, 1.07, fill=(28, 84, 48))
    turf = Image.new("RGB", image.size, GRASS)
    lines = ImageDraw.Draw(turf)
    step = int(RY * SCALE / 6)
    for i, y in enumerate(range(0, image.height, step)):
        if i % 2:
            lines.rectangle((0, y, image.width, y + step), fill=STRIPE)
    mask = Image.new("L", image.size, 0)
    _oval(ImageDraw.Draw(mask), 1.0, fill=255)
    image.paste(turf, (0, 0), mask)
    _oval(draw, 1.0, outline=ROPE, width=4 * SCALE)
    # The 30-yard ring, dashed.
    x0, y0 = _at(-F.RING, -F.RING)
    x1, y1 = _at(F.RING, F.RING)
    for deg in range(0, 360, 12):
        draw.arc((x0, y0, x1, y1), deg, deg + 7, fill=(214, 236, 214), width=3 * SCALE)
    # The pitch, with a crease at each end.
    left, top = _at(-0.045, -0.20)
    right, bottom = _at(0.045, 0.20)
    draw.rectangle((left, top, right, bottom), fill=(214, 190, 142))
    for y in (-0.155, 0.155):
        _x, line = _at(0, y)
        draw.line((left - 6 * SCALE, line, right + 6 * SCALE, line), fill=CREAM, width=2 * SCALE)


def _dot(draw, x, y, r, fill, edge):
    px, py = _at(x, y)
    r *= SCALE
    draw.ellipse((px - r, py - r, px + r, py + r), fill=fill, outline=edge, width=4 * SCALE)


def _people(image, view):
    spots = F.positions(view["f"], view["p"])
    everyone = [(x, y) for _n, x, y in spots] + [F.KEEPER, F.BOWLER]
    shade = Image.new("L", image.size, 0)
    marks = ImageDraw.Draw(shade)
    for x, y in everyone:
        px, py = _at(x, y)
        marks.ellipse((px - 22 * SCALE, py - 4 * SCALE, px + 26 * SCALE, py + 26 * SCALE), fill=130)
    image.paste((8, 30, 16), (0, 0), shade.filter(ImageFilter.GaussianBlur(5 * SCALE)))
    draw, colour = ImageDraw.Draw(image), _rgb(view["c"])
    for x, y in (F.KEEPER, F.BOWLER):
        _dot(draw, x, y, 15, CREAM, colour)
    for _name, x, y in spots:
        _dot(draw, x, y, 21, colour, CREAM)
    _dot(draw, 0.02, -0.15, 9, (24, 24, 28), CREAM)     # the batter


def _lines(text, font, width):
    out = [""]
    for word in text.split():
        trial = f"{out[-1]} {word}".strip()
        if out[-1] and font.getlength(trial) > width:
            out.append(word)
        else:
            out[-1] = trial
    return out


def _panel(image, view):
    draw, field = ImageDraw.Draw(image), F.FIELDS[view["f"]]
    accent, x, width = ACCENT[view["p"]], 878, 366
    draw.rounded_rectangle((846, 34, WIDTH - 30, HEIGHT - 34), 26, fill=PANEL)
    draw.rounded_rectangle((846, 34, 856, HEIGHT - 34), 5, fill=accent)
    label = F.PHASE_LABELS[view["p"]][1].upper()
    font = _font("bold", 30)
    draw.rounded_rectangle((x, 66, x + font.getlength(label) + 36, 118), 26, fill=accent)
    draw.text((x + 18, 92), label, font=font, fill=_on(accent), anchor="lm")
    y = 142
    for line in field["label"].upper().split():
        draw.text((x, y), line, font=_font("sign", 86), fill=CREAM, anchor="lt")
        y += 96
    y += 14
    body = _font("text", 34)
    out = F.outside_ring(view["f"], view["p"])
    for line in _lines(field["hint"], body, width):
        draw.text((x, y), line, font=body, fill=CREAM, anchor="lt")
        y += 42
    draw.text((x, y + 6), f"{9 - out} in the ring, {out} out", font=body, fill=MUTED, anchor="lt")
    y += 76
    for title, text, colour in (("GOOD AGAINST", field["best"], GOOD), ("WEAK AGAINST", field["weak"], BAD)):
        if not text:
            continue
        draw.text((x, y), title, font=_font("bold", 26), fill=colour, anchor="lt")
        y += 36
        for line in _lines(text, body, width):
            draw.text((x, y), line, font=body, fill=CREAM, anchor="lt")
            y += 42
        y += 14


def render(view):
    ground = Image.new("RGB", (WIDTH * SCALE, HEIGHT * SCALE), NIGHT)
    _ground(ground)
    _people(ground, view)
    image = ground.resize((WIDTH, HEIGHT), Image.LANCZOS)
    _panel(image, view)
    return image


def jpeg(view):
    """The picture of a decoded view, or None when it is not one we draw now."""
    if view.get("v") != VERSION or view.get("f") not in F.PHASE_FIELDS.get(view.get("p"), ()):
        return None
    out = io.BytesIO()
    render(view).save(out, "JPEG", quality=86)
    return out.getvalue()
