"""Match summary renderer — the stadium broadcast design and seasonal editions.

The base design uses a floodlit stadium, midnight navy and brushed gold. Live
team colours lead the bright innings tables; a framed result bar and inset
Player of the Match showcase finish the card. Seasonal editions share its
geometry and cricket data, with their own artwork and palettes.

Every geometry constant below is expressed in *reference pixels* — the same
1675×939 space the reference image is measured in — and multiplied by ``SCALE``
at the point of use. The card is drawn at 2× and LANCZOS-downsampled, because
PIL does not antialias text or polygon edges and a 1× draw looks visibly ragged
at the sizes this design uses.

Two things are deliberately resolved outside the stored payload, by
``services.scorecard_delivery``: the per-innings accent colours and the team
crests. A card redrawn months later then follows the theme and the logos in
force *now*, which is what /lastscorecard should show.
"""

import io
import logging
import math
import os
import re
from datetime import datetime
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont, ImageFilter

from services.scorecard_themes import (
    NORMAL, SUMMARY_FOOTER_H, draw_theme_background, draw_theme_footer,
    draw_theme_panel, draw_header_ornament, normalize_theme,
)
from services.scorecard_theme_catalog import (
    CHRISTMAS, NEW_YEAR, REPUBLIC_DAY, SANKRANTI, HTML_SUMMARY_THEMES, SPACIAL_TYPE2, theme_definition,
)

try:
    from services.scorecard_card import normalize_scorecard_text_settings
except Exception:  # pragma: no cover - defensive import fallback for legacy paths
    normalize_scorecard_text_settings = None

logger = logging.getLogger(__name__)

# ── Canvas ───────────────────────────────────────────────────────────
CANVAS_W = 1675
# The POTM strip carries the award winner's collectible card now, and a card is
# 3:2 landscape — so the strip is deep enough to show one at a readable size and
# the canvas is that much taller. Everything above the strip is untouched: the
# header, both innings blocks and the result bar keep the coordinates they were
# measured at, and only the bottom of the poster grew.
CANVAS_H = 986
SCALE = 2

# ── Palette (from the reference's own :root tokens) ──────────────────
INK = (7, 26, 52)
INK_SOFT = (33, 38, 52)
GOLD = (199, 146, 44)
GOLD_BRIGHT = (255, 195, 45)
GOLD_PALE = (233, 201, 132)
TEAM_A = (170, 0, 27)
TEAM_B = (0, 101, 179)
PAPER = (252, 252, 254)
PAPER_EDGE = (237, 242, 247)
LINE = (217, 222, 231)
ROW_LINE = (226, 229, 234)
HEAD_WASH = (240, 243, 247)
COL_HEAD = (96, 112, 134)
NAME_INK = (16, 27, 45)
VALUE_INK = (12, 22, 38)
RESULT_ACCENT = (66, 185, 255)
POTM_BG_A = (7, 27, 53)
POTM_BG_B = (14, 48, 89)
METRIC_LABEL = (198, 212, 232)
WHITE = (255, 255, 255)
# Impact substitutes get a green row instead of their side's colour, so a
# changed XI is obvious on the card without reading the names.
IMPACT_GREEN = (22, 140, 66)
# Kept in step with services.impact_player.IMPACT_SUFFIX, imported lazily there
# to keep this renderer free of bot imports.
IMPACT_SUFFIX = "-ip"
# What an empty table row is filled with, in every place that pads one.
DASH = "—"
_PLACEHOLDERS = {DASH, "-", "--", "?"}

# ── Geometry, measured off the reference ─────────────────────────────
PAD_L = 51
PAD_R = 54
CONTENT_R = CANVAS_W - PAD_R            # 1621

HEADER_H = 182
LOGO_BOX = (44, 2, 296, 174)            # the CricMaster Ultra crest
BRAND_RULE_X = 300
BRAND_CAPS_X = 312
BRAND_CAPS_TOP = 50
BRAND_CAPS_LEAD = 29
HEADLINE_CY = 60                        # vertical centre of MATCH SUMMARY
HEADLINE_CX = 840
GOLD_RULE = (509, 109, 1135, 114)
PILL = (483, 126, 1190, 167)
HEADLINE_SPAN = 697                     # MATCH+SUMMARY, edge to edge
TAGLINE_X = 1322
TAGLINE_TOP = 47
TAGLINE_LEAD = 29
WATERMARK_BOX = (1452, 96, 1660, 166)

INN1_Y = 186
INN2_Y = 463
INN_H = 265
BAR_H = 68
CREST_X1_TOP = 292                      # crest panel's right edge at its top…
CREST_X1_BOT = 243                      # …and at its bottom (an angled cut)
TABLE_X = 217                           # the colour bar's left edge
SCORE_X = 1351                          # score panel's left edge
BAR_NAME_X = 292
OVERS_R = 1278                          # right edge of the "20 OVERS" label

HEAD_ROW_H = 34                         # column-header band inside a block
ROW_PITCH = 38.4
TABLE_DIV = 919                         # BATTERS | BOWLERS divider
NAME_L_X = 308
NAME_R_X = 959
COL_L1_CX = 686                         # RUNS
COL_L2_CX = 813                         # BALLS
COL_R1_CX = 1375                        # FIGURES
COL_R2_CX = 1520                        # OVERS

RESULT_X0 = 83
RESULT_X1 = 1603
RESULT_Y = 736
RESULT_H = 52
RESULT_BEVELS = ((290, 320), (1365, 1395))

POTM_Y = 794
POTM_H = 172
POTM_TROPHY_CX = 102
POTM_TITLE_X = 153
POTM_PHOTO = (318, 480)                 # photo band, x — only when one exists
# How tall a cut-out portrait is drawn. Fixed rather than derived from POTM_H:
# it is bottom-aligned and deliberately overshoots the strip by a little so it
# reads as standing on the bar, and tying it to a strip that got deeper for the
# collectible card would have it standing halfway up the result bar instead.
POTM_PHOTO_H = 141
# The collectible card's band. Wider than the portrait's, because a card is
# landscape: at the strip's usable height a 3:2 card comes out about 220px
# across, and the name block is shifted right by the difference rather than
# drawn over it.
POTM_CARD_BAND = (292, 524)
POTM_CARD_PAD = 13                      # breathing room above and below it
POTM_NAME_X_CARD = 546                  # name's left edge WITH the card…
POTM_NAME_X = 508                       # …with a portrait only…
POTM_NAME_X_BARE = 330                  # …and with neither, where the band was
POTM_DIVIDER_X = 792                    # gold rule before the showcase
POTM_SHOWCASE_CX = 1112
# BATTING and BOWLING carry a combined figure like "52*(31)", so the first two
# columns are wider than the three single numbers that follow.
POTM_METRIC_EDGES = (810, 952, 1090, 1202, 1314, 1426)
POTM_SCRIPT_CX = 1556
# The showcase's three rows, as offsets from the strip's vertical centre. They
# were written as offsets from its top while the strip was only as tall as they
# needed; a deeper strip would have left them pinned under the gold rule.
POTM_SHOWCASE_DY = -42                  # PERFORMANCE SHOWCASE
POTM_VALUE_DY = 4                       # the five numbers
POTM_METRIC_LABEL_DY = 30               # their labels
POTM_METRIC_RULE_DY = (-20, 40)         # the hairlines between the columns

_ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_LOGO_PATH = os.path.join(_ROOT_DIR, "assets", "logo.png")
_FONT_DIR = os.path.join(_ROOT_DIR, "assets", "fonts")

# Each family lists real filenames in fallback order. A name that is not on disk
# silently drops the whole family to DejaVu, which is how every "body" string on
# the old card ended up in the wrong face for months — so the test suite asserts
# these resolve.
_HEADLINE_FONTS = (
    # A wide black grotesque. The reference's headline, team names, scores and
    # metric values are all set in one, and a condensed face (Bebas, Anton)
    # lands about 40% narrow at the same cap height.
    os.path.join(_FONT_DIR, "ArchivoBlack-Regular.ttf"),
    os.path.join(_FONT_DIR, "Montserrat-ExtraBold.ttf"),
    os.path.join(_FONT_DIR, "Anton-Regular.ttf"),
    os.path.join(_FONT_DIR, "BebasNeue-Regular.ttf"),
)
_DISPLAY_FONTS = (
    os.path.join(_FONT_DIR, "BebasNeue-Regular.ttf"),
    "/usr/share/fonts/truetype/bebas-neue/BebasNeue-Regular.ttf",
    "/usr/share/fonts/opentype/bebas-neue/BebasNeue-Regular.otf",
)
_BODY_FONTS = (
    os.path.join(_FONT_DIR, "BricolageGrotesque-Regular.ttf"),
    os.path.join(_FONT_DIR, "RussoOne-Regular.ttf"),
)
_ITALIC_FONTS = (
    os.path.join(_FONT_DIR, "Lato-Italic.ttf"),
)
_SCRIPT_FONTS = (
    os.path.join(_FONT_DIR, "Caveat-Bold.ttf"),
)

# Backwards-compatible aliases for callers/tests that inspect the old constants.
_BEBAS_FONT_CANDIDATES = _DISPLAY_FONTS
_BODY_FONT_CANDIDATES = _BODY_FONTS
_BODY_ITALIC_FONT_CANDIDATES = _ITALIC_FONTS
_BRICOLAGE_FONT_CANDIDATES = _BODY_FONTS

_FAMILIES = {
    "headline": _HEADLINE_FONTS,
    "display": _DISPLAY_FONTS,
    "body": _BODY_FONTS,
    "italic": _ITALIC_FONTS,
    "script": _SCRIPT_FONTS,
}


# ══════════════════════════════════════════════════════════════════════
# Scaling, fonts, text
# ══════════════════════════════════════════════════════════════════════

def s(v):
    """Reference pixels → canvas pixels."""
    return int(round(v * SCALE))


def sbox(x0, y0, x1, y1):
    return [s(x0), s(y0), s(x1), s(y1)]


def _first_existing(paths):
    for path in paths:
        if path and os.path.exists(path):
            return path
    return None


@lru_cache(maxsize=512)
def _cached_truetype(path, size):
    # Fonts are immutable and a card loads dozens of (path, size) pairs;
    # ``truetype`` re-parses the file on every call. Exceptions aren't cached.
    return ImageFont.truetype(path, size)


def _font(size, family="body"):
    """A font at *reference* point size — the scale factor is applied here."""
    px = max(6, s(size))
    candidate = _first_existing(_FAMILIES.get(family, _BODY_FONTS))
    if candidate:
        try:
            return _cached_truetype(candidate, px)
        except (OSError, IOError):
            logger.warning("Unable to load bundled summary-card font %s", candidate)
    fallback = {
        "italic": "/usr/share/fonts/truetype/dejavu/DejaVuSans-Oblique.ttf",
        "headline": "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "display": "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    }.get(family, "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")
    try:
        return _cached_truetype(fallback, px)
    except (OSError, IOError):
        return ImageFont.load_default()


def _settings(text_settings):
    if normalize_scorecard_text_settings:
        try:
            return normalize_scorecard_text_settings(text_settings).get("summary", {})
        except Exception:
            return {}
    return {}


def _setting(text_settings, key):
    return _settings(text_settings).get(
        key, {"text": "", "font": "body", "size": 0, "x": 0, "y": 0})


def _font_for(text_settings, key, size, family="body"):
    cfg = _setting(text_settings, key)
    fam = cfg.get("font") or family
    if fam not in _FAMILIES:
        fam = family
    return _font(size + int(cfg.get("size", 0) or 0), family=fam)


def _xy(text_settings, key, x, y):
    cfg = _setting(text_settings, key)
    return x + int(cfg.get("x", 0) or 0), y + int(cfg.get("y", 0) or 0)


def _txt(text_settings, key, default):
    cfg = _setting(text_settings, key)
    return str(cfg.get("text") or default)


def _tw(draw, text, font):
    bb = draw.textbbox((0, 0), str(text), font=font)
    return (bb[2] - bb[0]) / SCALE


def _th(draw, text, font):
    bb = draw.textbbox((0, 0), str(text), font=font)
    return (bb[3] - bb[1]) / SCALE


def _tracked_w(draw, text, font, tracking=0):
    text = str(text)
    if not text:
        return 0
    return sum(_tw(draw, ch, font) for ch in text) + (len(text) - 1) * tracking


def _draw_text(draw, xy, text, font, fill, tracking=0, anchor="ls", weight=0):
    """Draw at a reference-pixel position. ``anchor`` follows PIL's convention;
    tracking (letter-spacing) is applied per character because PIL has none.

    ``weight`` thickens the strokes. Bricolage Grotesque ships Regular only, and
    the reference's player names are appreciably heavier than regular, so the
    weight is faked with a same-colour stroke rather than a second font file.
    """
    x, y = xy
    text = str(text)
    stroke = max(0, int(round(weight * SCALE)))
    if not tracking:
        draw.text((s(x), s(y)), text, font=font, fill=fill, anchor=anchor,
                  stroke_width=stroke, stroke_fill=fill)
        return
    total = _tracked_w(draw, text, font, tracking)
    if anchor[0] == "m":
        x -= total / 2
    elif anchor[0] == "r":
        x -= total
    cursor = x
    char_anchor = "l" + anchor[1]
    for ch in text:
        draw.text((s(cursor), s(y)), ch, font=font, fill=fill, anchor=char_anchor,
                  stroke_width=stroke, stroke_fill=fill)
        cursor += _tw(draw, ch, font) + tracking


def _fit(draw, text, font, max_w, min_len=4):
    """Ellipsise to fit. Team names here are user-supplied and up to 50 chars,
    so nothing on this card may assume the reference's short names."""
    text = str(text)
    while _tw(draw, text, font) > max_w and len(text) > min_len:
        text = text[:-2] + "…"
    return text


def _fitted_font(draw, text, family, size, max_w, min_size=None):
    """Shrink a font until the string fits, rather than ellipsising it."""
    min_size = min_size or max(10, int(size * 0.55))
    font = _font(size, family=family)
    while size > min_size and _tw(draw, text, font) > max_w:
        size -= 1
        font = _font(size, family=family)
    return font


def _draw_italic_text(img, xy, text, font, fill, shear=0.20, anchor="ls",
                      tracking=0):
    """Right-leaning text, for the headline and the big scores.

    None of the bundled display faces ship an italic, so the glyphs are drawn to
    a transparent layer and sheared. Doing it per string (rather than shearing
    the whole card) keeps the rest of the layout upright.
    """
    text = str(text)
    if not text:
        return
    probe = ImageDraw.Draw(img)
    w = _tracked_w(probe, text, font, tracking)
    h = _th(probe, text, font)
    pad = h * 1.2
    lw, lh = s(w + h * shear + pad * 2), s(h + pad * 2)
    layer = Image.new("RGBA", (lw, lh), (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)
    _draw_text(ld, (pad, pad + h), text, font, fill, tracking=tracking, anchor="ls")
    # Map output → input: x_in = x_out + shear*(y_out - height) leans the top right.
    layer = layer.transform(
        (lw, lh), Image.AFFINE, (1, shear, -shear * lh, 0, 1, 0),
        resample=Image.BICUBIC)
    x, y = xy
    if anchor[0] == "m":
        x -= w / 2
    elif anchor[0] == "r":
        x -= w
    if anchor[1] == "s":
        y -= h
    elif anchor[1] == "m":
        y -= h / 2
    img.alpha_composite(layer, (s(x - pad), s(y - pad)))


# ══════════════════════════════════════════════════════════════════════
# Colour helpers
# ══════════════════════════════════════════════════════════════════════

def _hex_to_rgb(value, default):
    if not value:
        return default
    try:
        raw = str(value).strip().lstrip("#")
        if len(raw) == 3:
            raw = "".join(ch * 2 for ch in raw)
        if len(raw) < 6:
            return default
        return tuple(int(raw[i:i + 2], 16) for i in (0, 2, 4))
    except (TypeError, ValueError):
        return default


def _shade(color, factor):
    return tuple(max(0, min(255, int(c * factor))) for c in color)


def _mix(a, b, t):
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


def _diagonal_gradient(size, c0, c1):
    """A 135° two-stop gradient, the crest panel's fill."""
    w, h = size
    grad = Image.new("RGB", size, c0)
    gd = ImageDraw.Draw(grad)
    span = w + h
    step = max(2, span // 120)
    for i in range(0, span, step):
        gd.line([(i, 0), (0, i)], fill=_mix(c0, c1, min(1.0, i / span)),
                width=step + 2)
    return grad


def _readable_on(color):
    """White or ink, whichever survives on ``color``."""
    lum = 0.299 * color[0] + 0.587 * color[1] + 0.114 * color[2]
    return INK if lum > 168 else WHITE


# ══════════════════════════════════════════════════════════════════════
# Background furniture
# ══════════════════════════════════════════════════════════════════════

def _draw_paper(img):
    """Compatibility name for the standard broadcast background."""
    draw_theme_background(img, NORMAL, scale=SCALE, footer_height=20)


def _load_logo(box):
    try:
        if not os.path.exists(_LOGO_PATH):
            return None
        img = Image.open(_LOGO_PATH).convert("RGBA")
        img.thumbnail((s(box[2] - box[0]), s(box[3] - box[1])), Image.LANCZOS)
        return img
    except Exception:
        logger.warning("summary card: brand logo unreadable", exc_info=True)
        return None


def _open_crest(png_bytes, target):
    """A team crest from raw bytes, contain-fitted into ``target`` (reference px).

    ``thumbnail`` only ever shrinks, so a small upload would sit lost in the
    middle of the panel; this scales in both directions and keeps the aspect.
    """
    if not png_bytes:
        return None
    try:
        crest = Image.open(io.BytesIO(png_bytes)).convert("RGBA")
        tw, th = s(target[0]), s(target[1])
        if not crest.width or not crest.height:
            return None
        factor = min(tw / crest.width, th / crest.height)
        size = (max(1, int(crest.width * factor)), max(1, int(crest.height * factor)))
        return crest.resize(size, Image.LANCZOS)
    except Exception:
        # A user-supplied image that PIL cannot decode must never cost the card.
        logger.warning("summary card: team crest unreadable", exc_info=True)
        return None


def _open_card(png_bytes, target):
    """The award winner's collectible card, contain-fitted into ``target``.

    Separate from :func:`_open_crest` because a card is artwork with edges: it
    is opaque, rectangular and wants its corners rounded and its border drawn,
    where a crest is a cut-out that wants neither.
    """
    if not png_bytes:
        return None
    try:
        card = Image.open(io.BytesIO(png_bytes)).convert("RGBA")
        tw, th = s(target[0]), s(target[1])
        if not card.width or not card.height:
            return None
        factor = min(tw / card.width, th / card.height)
        size = (max(1, int(card.width * factor)), max(1, int(card.height * factor)))
        return card.resize(size, Image.LANCZOS)
    except Exception:
        logger.warning("summary card: POTM card artwork unreadable", exc_info=True)
        return None


def _rounded_mask(size, radius):
    mask = Image.new("L", size, 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, size[0] - 1, size[1] - 1],
                                           radius=radius, fill=255)
    return mask


def _paste_potm_card(img, card, centre):
    """Drop the card into the strip: rounded, gold-edged, with a soft shadow.

    The frame is what stops it reading as a screenshot pasted onto the poster —
    the strip is navy, the card is full-bleed artwork, and without an edge the
    two just collide. Returns the box it occupied, or ``None``.
    """
    if card is None:
        return None
    try:
        radius = max(2, s(7))
        card.putalpha(_rounded_mask(card.size, radius))

        cx, cy = s(centre[0]), s(centre[1])
        x0, y0 = cx - card.width // 2, cy - card.height // 2

        # A shadow under it, so the card sits on the bar rather than in it.
        pad = max(2, s(3))
        shadow = Image.new("RGBA", (card.width + pad * 2, card.height + pad * 2),
                           (0, 0, 0, 0))
        ImageDraw.Draw(shadow).rounded_rectangle(
            [0, 0, shadow.width - 1, shadow.height - 1],
            radius=radius + pad, fill=(0, 0, 0, 110))
        shadow = shadow.filter(ImageFilter.GaussianBlur(max(1, s(2))))
        img.alpha_composite(shadow, (x0 - pad, y0 - pad + max(1, s(2))))

        img.alpha_composite(card, (x0, y0))
        ImageDraw.Draw(img, "RGBA").rounded_rectangle(
            [x0, y0, x0 + card.width - 1, y0 + card.height - 1],
            radius=radius, outline=(*GOLD_BRIGHT, 235), width=max(1, s(1.6)))
        return (x0, y0, x0 + card.width, y0 + card.height)
    except Exception:
        # The card is a bonus on a card that is already drawn. Never the card.
        logger.warning("summary card: POTM card could not be composited",
                       exc_info=True)
        return None


def _initials(name, limit=3):
    words = re.findall(r"[A-Za-z0-9]+", str(name or ""))
    if not words:
        return "?"
    if len(words) == 1:
        return words[0][:limit].upper()
    return "".join(w[0] for w in words[:limit]).upper()


# ══════════════════════════════════════════════════════════════════════
# Header
# ══════════════════════════════════════════════════════════════════════

def _draw_header(img, draw, ts, *, match_no, stadium, header_left, header_right,
                 tagline, theme=NORMAL, season_number=None):
    festive = theme != NORMAL
    palette = theme_definition(theme)
    header_ink = palette.ink
    soft_ink = (225, 231, 241) if theme != REPUBLIC_DAY else INK_SOFT
    header_accent = palette.accent
    logo = _load_logo(LOGO_BOX)
    if logo:
        lx = LOGO_BOX[0] + ((LOGO_BOX[2] - LOGO_BOX[0]) - logo.width / SCALE) / 2
        ly = LOGO_BOX[1] + ((LOGO_BOX[3] - LOGO_BOX[1]) - logo.height / SCALE) / 2
        img.alpha_composite(logo, (s(lx), s(ly)))

    draw.line([(s(BRAND_RULE_X), s(46)), (s(BRAND_RULE_X), s(140))],
              fill=(*header_accent, 210), width=s(2))
    caps_font = _font_for(ts, "brand_tagline", 14, family="display")
    caps = _txt(ts, "brand_tagline", "PLAY|MANAGE|COMPETE|DOMINATE").split("|")
    cx, cy = _xy(ts, "brand_tagline", BRAND_CAPS_X, BRAND_CAPS_TOP)
    for i, word in enumerate(caps[:4]):
        _draw_text(draw, (cx, cy + i * BRAND_CAPS_LEAD), word.strip().upper(),
                   caps_font, soft_ink, tracking=3.2, anchor="lm", weight=0.3)

    # MATCH SUMMARY — two words, two colours, one italic display face.
    left = (header_left or _txt(ts, "header_title", "MATCH")).upper()
    right = (header_right if header_right is not None
             else _txt(ts, "header_summary", "SUMMARY")).upper()
    gap = 22
    track = 1.5
    # Sized to the reference's own 697px headline footprint, so the two words
    # land where the poster puts them whatever the string is.
    f_head = _font_for(ts, "header_title", 67, family="headline")
    span = _tracked_w(draw, left, f_head, track) + gap + _tracked_w(draw, right, f_head, track)
    if span > HEADLINE_SPAN or span < HEADLINE_SPAN * 0.8:
        f_head = _fitted_font(draw, f"{left} {right}", "headline",
                              int(67 * HEADLINE_SPAN / max(span, 1)),
                              HEADLINE_SPAN, min_size=30)
    wl = _tracked_w(draw, left, f_head, track)
    wr = _tracked_w(draw, right, f_head, track)
    total = wl + gap + wr
    hx, hy = _xy(ts, "header_title", HEADLINE_CX - total / 2, HEADLINE_CY)
    _draw_italic_text(img, (hx, hy), left, f_head, (*header_ink, 255),
                      anchor="lm", tracking=track)
    _draw_italic_text(img, (hx + wl + gap, hy), right, f_head,
                      (*header_accent, 255),
                      anchor="lm", tracking=track)

    draw.rectangle(sbox(*GOLD_RULE), fill=(*header_accent, 255))
    if festive:
        draw_header_ornament(img, theme, scale=SCALE)

    # Venue pill.
    pill_font = _font_for(ts, "stadium", 21, family="display")
    venue = _txt(ts, "match_no", f"MATCH {match_no}" if match_no else "MATCH")
    place = _txt(ts, "stadium", (stadium or "").strip())
    label = f"{venue}   •   {place}".upper() if place else venue.upper()
    if season_number is not None:
        label = f"SEASON {season_number}   •   {label}"
    x0, y0, x1, y1 = PILL
    label = _fit(draw, label, pill_font, (x1 - x0) - 74, 8)
    width = max(_tracked_w(draw, label, pill_font, 2.4) + 74, 300)
    px0 = HEADLINE_CX - width / 2
    draw.rounded_rectangle(sbox(px0, y0, px0 + width, y1),
                           radius=s((y1 - y0) / 2), fill=(*INK, 255))
    draw.rounded_rectangle(sbox(px0, y0, px0 + width, y1),
                           radius=s((y1 - y0) / 2), outline=(*palette.pale, 255),
                           width=s(1.4))
    sx, sy = _xy(ts, "stadium", HEADLINE_CX, (y0 + y1) / 2 + 1)
    _draw_text(draw, (sx, sy), label, pill_font, WHITE, tracking=2.4, anchor="mm")

    # Right-hand strapline and the faded wordmark beneath it.
    tag_font = _font_for(ts, "tagline", 15, family="display")
    words = (tagline or _txt(ts, "tagline", "CRICKET|BEYOND|BOUNDARIES")).split("|")
    tx, ty = _xy(ts, "tagline", TAGLINE_X, TAGLINE_TOP)
    for i, word in enumerate(words[:3]):
        _draw_text(draw, (tx, ty + i * TAGLINE_LEAD), word.strip().upper(),
                   tag_font, soft_ink if i else header_accent, tracking=3.4, anchor="lm",
                   weight=0.3)
    mark_font = _font(62, family="headline")
    _draw_italic_text(img, ((WATERMARK_BOX[0] + WATERMARK_BOX[2]) / 2,
                            (WATERMARK_BOX[1] + WATERMARK_BOX[3]) / 2),
                      "CMU", mark_font, (*header_ink, 34), anchor="mm")


# ══════════════════════════════════════════════════════════════════════
# Innings block
# ══════════════════════════════════════════════════════════════════════

def _normalise_batters(rows):
    """(name, runs, balls, is_impact, not_out) — the flags ride along because
    ``_draw_rows`` tints an Impact row green and colours a not-out score."""
    out = []
    for b in (rows or [])[:4]:
        not_out = not b.get("out", False)
        out.append((b.get("name", "—"),
                    f"{b.get('runs', 0)}{'*' if not_out else ''}",
                    str(b.get("balls", 0)), bool(b.get("impact")), not_out))
    while len(out) < 4:
        out.append(("—", "—", "—", False, False))
    return out


def _normalise_bowlers(rows):
    out = []
    for b in (rows or [])[:4]:
        out.append((b.get("name", "—"),
                    f"{b.get('wickets', 0)}-{b.get('runs', 0)}",
                    str(b.get("overs", "0")), bool(b.get("impact")), False))
    while len(out) < 4:
        out.append(("—", "—", "—", False, False))
    return out


def _same_player(a, b):
    """Whether two row names are the same player.

    The award carries a bare name and the tables build theirs from the same XI
    dicts, so this is usually an exact match — but a caller that formats names
    for display appends the Impact substitute's ``-IP`` suffix, and a name that
    only differs by that suffix is still the same person.
    """
    def key(value):
        text = re.sub(r"\s+", " ", str(value or "")).strip().lower()
        if text.endswith(IMPACT_SUFFIX):
            text = text[:-len(IMPACT_SUFFIX)].strip()
        # A table shorter than four rows is padded with placeholders, and a
        # placeholder must never match anything — otherwise an award with no
        # name would badge every empty row.
        return "" if text in _PLACEHOLDERS else text
    left, right = key(a), key(b)
    return bool(left) and left == right


def _draw_rows(draw, ts, rows, *, x_name, cx1, cx2, top, potm_name,
               max_name_w):
    """Draw one four-row table. Returns the indexes marked Player of the Match.

    The POTM is marked wherever they appear — the batters table, the bowlers
    table, or both, when the award went to an all-rounder who did both. The
    return value is what the tests assert on, because the marking itself is
    pixels.

    Takes no team colour: every name and number here is ink, and the only
    colours in a row are the fixed gold of an award and the fixed green of an
    Impact substitute.
    """
    name_f = _font_for(ts, "row_name", 23, family="body")
    # RUNS/FIGURES carry the weight in the reference; BALLS/OVERS are regular.
    num_f = _font_for(ts, "row_number", 21, family="headline")
    alt_f = _font(23 + int(_setting(ts, "row_number").get("size", 0) or 0),
                  family="body")
    badge_f = _font(12, family="display")
    badge_w = _tw(draw, "POTM", badge_f) + 18
    row_x0, row_x1 = x_name - 18, cx2 + 60
    marked = []

    for i, row in enumerate(rows[:4]):
        # Tolerate a narrower tuple so a caller that has not been updated
        # degrades to "no green tint, no not-out colour" rather than an
        # IndexError halfway through a render.
        name, v1, v2 = row[0], row[1], row[2]
        impact = bool(row[3]) if len(row) > 3 else False
        not_out = bool(row[4]) if len(row) > 4 else False
        is_potm = _same_player(name, potm_name)
        if is_potm:
            marked.append(i)

        y0 = top + i * ROW_PITCH
        y1 = top + (i + 1) * ROW_PITCH
        cy = (y0 + y1) / 2

        # Row wash. The award outranks the Impact tint when a substitute won it
        # — gold is the rarer thing to say — but the name stays green below, so
        # neither signal is lost.
        if is_potm:
            draw.rectangle(sbox(row_x0, y0, row_x1, y1), fill=(*GOLD_BRIGHT, 34))
            draw.rectangle(sbox(row_x0, y0 + 3, row_x0 + 5, y1 - 3),
                           fill=(*GOLD, 255))
        elif impact:
            draw.rectangle(sbox(row_x0, y0, row_x1, y1), fill=(*IMPACT_GREEN, 30))
            draw.rectangle(sbox(row_x0, y0 + 3, row_x0 + 5, y1 - 3),
                           fill=(*IMPACT_GREEN, 210))
        draw.line([(s(row_x0), s(y1)), (s(row_x1), s(y1))],
                  fill=(*ROW_LINE, 255), width=s(1))

        # Reserve the badge's width before fitting the name. The badge used to
        # be dropped whenever the name ran long, which meant the one row it
        # exists to mark was the row most likely to lose it.
        budget = max_name_w - (badge_w + 12 if is_potm else 0)
        label = _fit(draw, str(name).upper(), name_f, max(60, budget))
        nx, ny = _xy(ts, "row_name", x_name, cy + 1)
        _draw_text(draw, (nx, ny), label, name_f,
                   IMPACT_GREEN if impact else NAME_INK, anchor="lm", weight=0.45)
        if is_potm:
            bx = min(nx + _tw(draw, label, name_f) + 12,
                     cx1 - 34 - badge_w)
            draw.rounded_rectangle(sbox(bx, cy - 11, bx + badge_w, cy + 11),
                                   radius=s(5), fill=(*GOLD_BRIGHT, 255))
            _draw_text(draw, (bx + badge_w / 2, cy + 1), "POTM", badge_f, INK,
                       tracking=0.8, anchor="mm")

        # Both value columns are plain ink. A not-out score used to be drawn in
        # the team's colour, but once teams pick their own that reads as the
        # number meaning something about the team rather than about the innings
        # — and the trailing "*" is what marks a not-out anyway, so the colour
        # was only ever repeating it.
        v1x, v1y = _xy(ts, "row_number", cx1, cy + 1)
        _draw_text(draw, (v1x, v1y), str(v1).upper(), num_f, VALUE_INK,
                   anchor="mm")
        _draw_text(draw, (cx2, cy + 1), str(v2).upper(), alt_f, VALUE_INK,
                   anchor="mm")
    return marked


def _draw_innings(img, draw, ts, y, *, team, runs, wickets, overs, overs_total,
                  is_hundred, batters, bowlers, color, crest_png, potm_name,
                  score_text=None, meta_text=None, theme=NORMAL):
    """One innings block at ``y``.

    ``score_text`` / ``meta_text`` replace the "180-5" score and the "20 OVERS"
    label — a Test innings reads "498" or "190-2 D" and "1ST INNINGS · 157.1
    OVERS". Left as None, the block draws exactly as it always has.
    """
    bar_y1 = y + BAR_H
    block_y1 = y + INN_H
    dark = _shade(color, 0.62)
    on_bar = _readable_on(color)

    # White card body first, so the crest and bar sit on top of it.
    draw.rounded_rectangle(sbox(PAD_L, y, CONTENT_R, block_y1), radius=s(16),
                           fill=(255, 255, 255, 255), outline=(*LINE, 190),
                           width=s(1))

    # Crest panel: rounded on the outside, cut on a diagonal down the inside
    # edge, so it narrows from CREST_X1_TOP to CREST_X1_BOT. Drawn as a
    # gradient rectangle behind a shaped mask — a polygon punched out of an
    # already-composited layer leaves black, not transparency.
    pw, ph = s(CREST_X1_TOP - PAD_L), s(block_y1 - y)
    panel = _diagonal_gradient((pw, ph), color, dark)
    mask = Image.new("L", (pw, ph), 0)
    md = ImageDraw.Draw(mask)
    md.rounded_rectangle([0, 0, pw - 1, ph - 1], radius=s(16), fill=255)
    md.polygon([(pw, 0), (pw, ph), (s(CREST_X1_BOT - PAD_L), ph)], fill=0)
    img.paste(panel, (s(PAD_L), s(y)), mask)

    crest = _open_crest(crest_png, (CREST_X1_BOT - PAD_L - 16, INN_H - 34))
    if crest:
        img.alpha_composite(crest, (s(PAD_L + (CREST_X1_BOT - PAD_L) / 2) - crest.width // 2,
                                    s(y + INN_H / 2) - crest.height // 2))
    else:
        mono = _fitted_font(draw, _initials(team), "headline", 56,
                            CREST_X1_BOT - PAD_L - 34)
        # Not hardcoded white: teams choose their own colour now, and white
        # initials on a light crest panel are invisible.
        _draw_text(draw, ((PAD_L + CREST_X1_BOT) / 2, y + INN_H / 2 + 4),
                   _initials(team), mono, (*_readable_on(_mix(color, dark, 0.5)), 232),
                   tracking=2, anchor="mm")

    # Colour bar across the top, with a darker score panel on the right.
    # Sized to the canvas actually in use: a taller card (a Test, or one with
    # a conditions strip) puts blocks below the poster's own 986px.
    bar = Image.new("RGBA", img.size, (0, 0, 0, 0))
    bd = ImageDraw.Draw(bar, "RGBA")
    bd.rounded_rectangle(sbox(TABLE_X, y, CONTENT_R, bar_y1), radius=s(14),
                         fill=(*color, 255))
    bd.rectangle(sbox(TABLE_X, y + BAR_H - 16, CONTENT_R, bar_y1), fill=(*color, 255))
    bd.polygon([(s(SCORE_X + 26), s(y)), (s(CONTENT_R), s(y)),
                (s(CONTENT_R), s(bar_y1)), (s(SCORE_X), s(bar_y1))],
               fill=(*dark, 255))
    bd.rounded_rectangle(sbox(CONTENT_R - 30, y, CONTENT_R, bar_y1), radius=s(14),
                         fill=(*dark, 255))
    bd.rectangle(sbox(CONTENT_R - 30, y + BAR_H - 16, CONTENT_R, bar_y1),
                 fill=(*dark, 255))
    img.alpha_composite(bar)

    name = str(team or "—").upper()
    avail = OVERS_R - BAR_NAME_X - 150
    f_team = _font_for(ts, "innings_team", 38, family="headline")
    if _tw(draw, name, f_team) > avail:
        f_team = _fitted_font(draw, name, "headline", 38, avail, min_size=20)
        name = _fit(draw, name, f_team, avail, 5)
    tx, ty = _xy(ts, "innings_team", BAR_NAME_X, y + BAR_H / 2 + 1)
    _draw_text(draw, (tx, ty), name, f_team, on_bar, tracking=1.4, anchor="lm")

    f_overs = _font_for(ts, "innings_meta", 20, family="display")
    meta = (meta_text if meta_text is not None else _txt(
        ts, "innings_meta",
        f"{overs}/{overs_total} BALLS" if is_hundred else f"{overs} OVERS")).upper()
    if meta_text is not None and _tw(draw, meta, f_overs) > OVERS_R - BAR_NAME_X - 420:
        f_overs = _fitted_font(draw, meta, "display", 20, OVERS_R - BAR_NAME_X - 420,
                               min_size=14)
    mx, my = _xy(ts, "innings_meta", OVERS_R, y + BAR_H / 2 + 1)
    _draw_text(draw, (mx, my), meta, f_overs, on_bar, tracking=1.6, anchor="rm")

    f_score = _font_for(ts, "innings_score", 53, family="headline")
    score = (score_text if score_text is not None
             else _txt(ts, "innings_score", f"{runs}-{wickets}")).upper()
    if score_text is not None:
        f_score = _fitted_font(draw, score, "headline", 53,
                               CONTENT_R - SCORE_X - 100, min_size=28)
    px, py = _xy(ts, "innings_score", (SCORE_X + 26 + CONTENT_R) / 2,
                 y + BAR_H / 2 + 2)
    _draw_italic_text(img, (px, py), score, f_score, (*_readable_on(dark), 255),
                      anchor="mm", tracking=1)

    # Column-header band.
    head_y0 = bar_y1
    head_y1 = bar_y1 + HEAD_ROW_H
    draw.rectangle(sbox(CREST_X1_BOT + 8, head_y0, CONTENT_R - 6, head_y1),
                   fill=(*HEAD_WASH, 255))
    f_col = _font_for(ts, "table_header", 17, family="display")
    heads = (
        (_txt(ts, "header_batters", "BATTERS"), NAME_L_X, "lm"),
        (_txt(ts, "header_runs", "RUNS"), COL_L1_CX, "mm"),
        (_txt(ts, "header_balls", "BALLS"), COL_L2_CX, "mm"),
        (_txt(ts, "header_bowlers", "BOWLERS"), NAME_R_X, "lm"),
        (_txt(ts, "header_figures", "FIGURES"), COL_R1_CX, "mm"),
        (_txt(ts, "header_overs", "OVERS"), COL_R2_CX, "mm"),
    )
    for label, x, anchor in heads:
        _draw_text(draw, (x, (head_y0 + head_y1) / 2 + 1), label.upper(), f_col,
                   COL_HEAD, tracking=1.5, anchor=anchor)
    draw.line([(s(CREST_X1_BOT + 8), s(head_y1)), (s(CONTENT_R - 6), s(head_y1))],
              fill=(*LINE, 255), width=s(1))

    # The team-coloured divider between the two tables.
    draw.rectangle(sbox(TABLE_DIV - 2, head_y0 + 6, TABLE_DIV + 2, block_y1 - 8),
                   fill=(*color, 255))

    _draw_rows(draw, ts, _normalise_batters(batters), x_name=NAME_L_X,
               cx1=COL_L1_CX, cx2=COL_L2_CX, top=head_y1,
               potm_name=potm_name, max_name_w=COL_L1_CX - NAME_L_X - 96)
    _draw_rows(draw, ts, _normalise_bowlers(bowlers), x_name=NAME_R_X,
               cx1=COL_R1_CX, cx2=COL_R2_CX, top=head_y1,
               potm_name=potm_name, max_name_w=COL_R1_CX - NAME_R_X - 96)
    draw_theme_panel(img, (PAD_L, y, CONTENT_R, block_y1), theme, scale=SCALE)


# ══════════════════════════════════════════════════════════════════════
# Conditions strip
# ══════════════════════════════════════════════════════════════════════

STRIP_H = 50          # chip row height, reference px
STRIP_GAP = 8         # breathing room below the header and above the first block


def _draw_glyph(draw, kind, cx, cy, r=11, color=GOLD):
    """Small drawn icons for the conditions chips.

    The bundled faces carry no emoji (a stadium or a cloud renders as tofu), so
    each glyph is built from primitives the way the trophy is.
    """
    c = (*color, 255)
    if kind == "venue":           # a stadium bowl: two stacked arcs and a pitch
        draw.arc([s(cx - r), s(cy - r * 0.7), s(cx + r), s(cy + r * 0.9)],
                 start=180, end=360, fill=c, width=s(2.4))
        draw.arc([s(cx - r * 0.62), s(cy - r * 0.28), s(cx + r * 0.62), s(cy + r * 0.62)],
                 start=180, end=360, fill=c, width=s(2))
        draw.rectangle(sbox(cx - r, cy + r * 0.32, cx + r, cy + r * 0.5), fill=c)
    elif kind == "pitch":         # the strip with stumps at both ends
        draw.rounded_rectangle(sbox(cx - r * 0.42, cy - r, cx + r * 0.42, cy + r),
                               radius=s(2), outline=c, width=s(2))
        for yy in (cy - r * 0.72, cy + r * 0.72):
            draw.line([(s(cx - r * 0.24), s(yy)), (s(cx + r * 0.24), s(yy))],
                      fill=c, width=s(2))
    elif kind == "weather":       # a sun peeking behind a cloud
        draw.ellipse(sbox(cx - r * 0.25, cy - r, cx + r * 0.85, cy + r * 0.1), fill=c)
        cloud = (*WHITE, 255)
        for bx, by, br in ((-0.45, 0.25, 0.48), (0.05, 0.05, 0.6), (0.55, 0.32, 0.42)):
            draw.ellipse(sbox(cx + (bx - br) * r, cy + (by - br) * r,
                              cx + (bx + br) * r, cy + (by + br) * r), fill=cloud)
        draw.rectangle(sbox(cx - r * 0.9, cy + r * 0.3, cx + r * 0.95, cy + r * 0.72),
                       fill=cloud)
    elif kind == "ball":          # a ball with its seam
        draw.ellipse(sbox(cx - r, cy - r, cx + r, cy + r), fill=c)
        draw.arc([s(cx - r * 1.5), s(cy - r * 1.1), s(cx + r * 0.3), s(cy + r * 1.1)],
                 start=-40, end=40, fill=(*WHITE, 230), width=s(1.6))
    elif kind == "toss":          # a coin
        draw.ellipse(sbox(cx - r, cy - r, cx + r, cy + r), fill=c)
        draw.ellipse(sbox(cx - r * 0.66, cy - r * 0.66, cx + r * 0.66, cy + r * 0.66),
                     outline=(*WHITE, 200), width=s(1.6))
    elif kind == "nine":          # a ball clearing the fence (ISPL street runs)
        # Deliberately only two shapes. At this size (r≈11px) anything more —
        # a trail, fence posts — collapses into a smudge; the ball sitting
        # above a rail reads as "over it" and nothing else does.
        draw.ellipse(sbox(cx - r * 0.5, cy - r, cx + r * 0.5, cy), fill=c)
        draw.line([(s(cx - r), s(cy + r * 0.62)), (s(cx + r), s(cy + r * 0.62))],
                  fill=c, width=s(2.6))
    elif kind == "tape":          # a tape ball: a ball with tape round the middle
        draw.ellipse(sbox(cx - r, cy - r, cx + r, cy + r), fill=c)
        draw.rectangle(sbox(cx - r * 0.95, cy - r * 0.26, cx + r * 0.95, cy + r * 0.26),
                       fill=(*GOLD_PALE, 255))
        draw.line([(s(cx - r * 0.95), s(cy)), (s(cx + r * 0.95), s(cy))],
                  fill=(*INK, 200), width=s(1.4))
    elif kind == "fifty50":       # a circle split in two: the 50-50 call
        draw.pieslice(sbox(cx - r, cy - r, cx + r, cy + r), start=90, end=270, fill=c)
        draw.pieslice(sbox(cx - r, cy - r, cx + r, cy + r), start=-90, end=90,
                      fill=(*WHITE, 235))
        draw.line([(s(cx), s(cy - r)), (s(cx), s(cy + r))], fill=(*INK, 200),
                  width=s(1.4))
    else:                         # a plain gold dot
        draw.ellipse(sbox(cx - r * 0.5, cy - r * 0.5, cx + r * 0.5, cy + r * 0.5), fill=c)


def _draw_conditions_strip(img, draw, ts, y, chips):
    """A row of navy chips — venue, pitch, weather, ball, toss — at ``y``.

    ``chips`` is ``[(kind, label, value), ...]`` (kind picks the glyph). Widths
    follow the text, then shrink together if the row would overflow.
    """
    chips = [c for c in (chips or []) if c and c[2]][:6]
    if not chips:
        return
    f_label = _font(13, family="display")
    f_value = _font(19, family="display")
    gap = 12
    avail = CONTENT_R - PAD_L
    widths = []
    for _kind, label, value in chips:
        w = 52 + max(_tracked_w(draw, str(label).upper(), f_label, 1.6),
                     _tracked_w(draw, str(value).upper(), f_value, 1.2)) + 18
        widths.append(w)
    total = sum(widths) + gap * (len(chips) - 1)
    if total > avail:
        k = (avail - gap * (len(chips) - 1)) / sum(widths)
        widths = [w * k for w in widths]
        total = avail
    x = PAD_L + (avail - total) / 2
    y0, y1 = y, y + STRIP_H
    for (kind, label, value), w in zip(chips, widths):
        draw.rounded_rectangle(sbox(x, y0, x + w, y1), radius=s(12), fill=(*INK, 255))
        draw.rounded_rectangle(sbox(x, y0, x + 6, y1), radius=s(3), fill=(*GOLD, 255))
        _draw_glyph(draw, kind, x + 30, (y0 + y1) / 2)
        tx = x + 52
        text_w = w - 52 - 12
        _draw_text(draw, (tx, y0 + 16), _fit(draw, str(label).upper(), f_label, text_w, 3),
                   f_label, GOLD_PALE, tracking=1.6, anchor="lm")
        _draw_text(draw, (tx, y0 + 36), _fit(draw, str(value).upper(), f_value, text_w, 4),
                   f_value, WHITE, tracking=1.2, anchor="lm")
        x += w + gap


# ══════════════════════════════════════════════════════════════════════
# Result bar
# ══════════════════════════════════════════════════════════════════════

def _draw_result(img, draw, ts, winner_name, win_margin_text, accent, y=RESULT_Y,
                 headline=None, theme=NORMAL):
    """The navy result bar at ``y``. ``headline`` replaces "<WINNER> WON" —
    a drawn Test has no winner to name."""
    y0, y1 = y, y + RESULT_H
    palette = theme_definition(theme)
    gold = palette.accent
    background = ((91, 15, 30) if theme == CHRISTMAS else palette.band[0]
                  if theme != NORMAL else INK)
    accent = palette.pale
    # The poster runs a gold diagonal off each edge, level with the result bar.
    for x_edge, sign in ((0, 1), (CANVAS_W, -1)):
        draw.polygon([(s(x_edge), s(y0 + 25)), (s(x_edge + sign * 92), s(y1 + 48)),
                      (s(x_edge + sign * 92), s(y1 + 70)), (s(x_edge), s(y0 + 47))],
                     fill=(*gold, 245))
    draw.rectangle(sbox(RESULT_X0, y0, RESULT_X1, y1), fill=(*background, 255))
    for bx0, bx1 in RESULT_BEVELS:
        draw.polygon([(s(bx0 + 14), s(y0)), (s(bx1), s(y0)),
                      (s(bx1 - 14), s(y1)), (s(bx0), s(y1))], fill=(*gold, 255))
    draw.polygon([(s(RESULT_X0 + 14), s(y0)), (s(RESULT_X0), s(y0)),
                  (s(RESULT_X0), s(y1)), (s(RESULT_X0 + 14), s(y1))],
                 fill=(*gold, 255))
    draw.polygon([(s(RESULT_X1 - 14), s(y0)), (s(RESULT_X1), s(y0)),
                  (s(RESULT_X1), s(y1)), (s(RESULT_X1 - 14), s(y1))],
                 fill=(*gold, 255))

    from services.result_card_text import result_parts
    head, tail = result_parts(winner_name, win_margin_text, headline=headline)
    f = _font_for(ts, "result", 32, family="headline")
    max_w = (RESULT_BEVELS[1][0] - RESULT_BEVELS[0][1]) - 40
    while (_tracked_w(draw, head + " " + tail, f, 1.6) > max_w
           and f.size > s(16)):
        f = _font((f.size / SCALE) - 1, family="headline")
    gap = _tw(draw, " ", f) + 1.6
    wh = _tracked_w(draw, head, f, 1.6)
    wt = _tracked_w(draw, tail, f, 1.6)
    cx = (RESULT_X0 + RESULT_X1) / 2
    rx, ry = _xy(ts, "result", cx - (wh + gap + wt) / 2, (y0 + y1) / 2 + 1)
    _draw_text(draw, (rx, ry), head, f, WHITE, tracking=1.6, anchor="lm")
    _draw_text(draw, (rx + wh + gap, ry), tail, f, accent, tracking=1.6,
               anchor="lm")
    draw_theme_panel(img, (RESULT_X0, y0, RESULT_X1, y1), theme,
                     scale=SCALE, radius=4)


# ══════════════════════════════════════════════════════════════════════
# Player of the Match
# ══════════════════════════════════════════════════════════════════════

def _draw_script(img, draw, xy, text, font, angle=8, color=GOLD_BRIGHT):
    """The gold script flourish, set on a rise like the reference's."""
    cx, cy = xy
    words = str(text).split(" ")
    lines = [" ".join(words[:-1]), words[-1]] if len(words) > 1 else [words[0]]
    lines = [ln for ln in lines if ln]
    layer = Image.new("RGBA", (s(320), s(150)), (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)
    for i, line in enumerate(lines):
        ld.text((s(160), s(52 + i * 44)), line, font=font, fill=(*color, 255),
                anchor="mm")
    # A tapered underline sweeping out from the last word.
    ly = 52 + (len(lines) - 1) * 44 + 26
    for k in range(9):
        ld.line([(s(78 + k * 2), s(ly + k * 0.18)), (s(244 - k * 1.4), s(ly + 8 + k * 0.5))],
                fill=(*color, 255 - k * 18), width=s(1.4))
    layer = layer.rotate(angle, resample=Image.BICUBIC, center=(s(160), s(75)))
    img.alpha_composite(layer, (s(cx - 160), s(cy - 75)))


def _draw_trophy(draw, cx, cy, h=52):
    """A gold trophy drawn from primitives.

    None of the bundled faces carry U+1F3C6, and DejaVu renders it as a tofu
    box, so the emoji is not an option on a card this size.
    """
    w = h * 0.62
    top, bot = cy - h / 2, cy + h / 2
    cup_b = top + h * 0.52
    draw.polygon([(s(cx - w / 2), s(top)), (s(cx + w / 2), s(top)),
                  (s(cx + w * 0.30), s(cup_b)), (s(cx - w * 0.30), s(cup_b))],
                 fill=(*GOLD_BRIGHT, 255))
    draw.ellipse([s(cx - w / 2), s(top - h * 0.06), s(cx + w / 2), s(top + h * 0.10)],
                 fill=(*GOLD_BRIGHT, 255))
    for side in (-1, 1):
        draw.arc([s(cx + side * w * 0.46 - w * 0.34), s(top + h * 0.02),
                  s(cx + side * w * 0.46 + w * 0.34), s(top + h * 0.40)],
                 start=0, end=360, fill=(*GOLD, 255), width=s(3.2))
    draw.rectangle([s(cx - w * 0.09), s(cup_b), s(cx + w * 0.09), s(bot - h * 0.16)],
                   fill=(*GOLD, 255))
    draw.rounded_rectangle([s(cx - w * 0.36), s(bot - h * 0.16), s(cx + w * 0.36), s(bot)],
                           radius=s(3), fill=(*GOLD_BRIGHT, 255))


def _draw_potm(img, draw, ts, *, name, team, photo_png, metrics, flourish,
               card_png=None, y=POTM_Y, theme=NORMAL):
    y0, y1 = y, y + POTM_H
    band = Image.new("RGBA", (s(CANVAS_W), s(y1 - y0)), (0, 0, 0, 0))
    bd = ImageDraw.Draw(band, "RGBA")
    palette = theme_definition(theme)
    pale = palette.pale
    bg_a, bg_b = palette.band
    for i in range(s(CANVAS_W)):
        bd.line([(i, 0), (i, s(y1 - y0))],
                fill=(*_mix(bg_a, bg_b, i / s(CANVAS_W)), 255))
    mask = Image.new("L", band.size)
    ImageDraw.Draw(mask).rounded_rectangle(sbox(38, 0, CANVAS_W - 38, POTM_H),
                                          radius=s(12), fill=255)
    band.putalpha(mask)
    img.alpha_composite(band, (0, s(y0)))
    draw_theme_panel(img, (38, y0, CANVAS_W - 38, y1), theme, scale=SCALE, radius=12)

    _draw_trophy(draw, POTM_TROPHY_CX, (y0 + y1) / 2)

    f_title = _font_for(ts, "potm_badge", 24, family="display")
    title = _txt(ts, "potm_badge", "PLAYER|OF THE MATCH").split("|")
    bx, by = _xy(ts, "potm_badge", POTM_TITLE_X, (y0 + y1) / 2)
    _draw_text(draw, (bx, by - 14), title[0].strip().upper(), f_title, WHITE,
               tracking=1.4, anchor="lm")
    if len(title) > 1:
        _draw_text(draw, (bx, by + 16), title[1].strip().upper(),
                   _font(17, family="display"), pale, tracking=1.4,
                   anchor="lm")

    # The award winner's own collectible card, beside their name — the card
    # people collect, on the card that says they won it. It takes the band
    # because it *is* the portrait and more: the artwork already carries the
    # player, so drawing a cut-out next to it would show them twice.
    card_box = None
    if card_png:
        band_w = POTM_CARD_BAND[1] - POTM_CARD_BAND[0]
        art = _open_card(card_png, (band_w, POTM_H - POTM_CARD_PAD * 2))
        if art is not None:
            card_box = _paste_potm_card(
                img, art,
                ((POTM_CARD_BAND[0] + POTM_CARD_BAND[1]) / 2, (y0 + y1) / 2))

    photo = None
    if card_box is None:
        photo = _open_crest(photo_png,
                            (POTM_PHOTO[1] - POTM_PHOTO[0], POTM_PHOTO_H))
        if photo:
            # Bottom-aligned, so a cut-out reads as standing on the bar.
            img.alpha_composite(
                photo, (s((POTM_PHOTO[0] + POTM_PHOTO[1]) / 2) - photo.width // 2,
                        s(y1) - photo.height))

    # The band is only reserved when something is actually in it. Most players
    # have no portrait, and holding 162px open for a picture that is not coming
    # left a dead gap between the title and the name.
    if card_box is not None:
        name_x = POTM_NAME_X_CARD
    elif photo:
        name_x = POTM_NAME_X
    else:
        name_x = POTM_NAME_X_BARE
    name_w = POTM_DIVIDER_X - name_x - 24

    parts = str(name or "—").strip().split()
    first, last = (" ".join(parts[:-1]), parts[-1]) if len(parts) > 1 else ("", parts[0] if parts else "—")
    nx, ny = _xy(ts, "potm_name", name_x, (y0 + y1) / 2)

    # Three lines in a 125px strip, so the leading is set deliberately rather
    # than by eye: first name and team sit clear of the surname's cap height.
    if first:
        first_txt = _fit(draw, first.upper(), _font(19, family="display"),
                         name_w, 3)
        _draw_text(draw, (nx, ny - 34), first_txt, _font(19, family="display"),
                   pale, tracking=2.4, anchor="lm", weight=0.25)
    f_last = _fitted_font(draw, last.upper(), "headline", 48, name_w, min_size=22)
    _draw_italic_text(img, (nx, ny + 6), last.upper(), f_last, (*WHITE, 255),
                      anchor="lm")
    if team:
        team_f = _font(14, family="display")
        team_txt = _fit(draw, str(team).upper(), team_f, name_w, 4)
        _draw_text(draw, (nx, ny + 38), team_txt, team_f, (168, 190, 216),
                   tracking=2.2, anchor="lm", weight=0.2)

    # A gold rule closing the identity block. Without it the name simply drifts
    # left into the space the photo used to hold.
    draw.rectangle(sbox(POTM_DIVIDER_X, y0 + 26, POTM_DIVIDER_X + 2, y1 - 26),
                   fill=(*GOLD, 170))

    cy = (y0 + y1) / 2
    _draw_text(draw, (POTM_SHOWCASE_CX, cy + POTM_SHOWCASE_DY),
               _txt(ts, "potm_label", "PERFORMANCE SHOWCASE").upper(),
               _font_for(ts, "potm_label", 15, family="display"), pale,
               tracking=3.0, anchor="mm")

    base_value = 31 + int(_setting(ts, "potm_value").get("size", 0) or 0)
    f_label = _font(12, family="display")
    for i, (value, label) in enumerate(metrics[:5]):
        x0, x1 = POTM_METRIC_EDGES[i], POTM_METRIC_EDGES[i + 1]
        if i:
            draw.line([(s(x0), s(cy + POTM_METRIC_RULE_DY[0])),
                       (s(x0), s(cy + POTM_METRIC_RULE_DY[1]))],
                      fill=(255, 255, 255, 62), width=s(1))
        mcx = (x0 + x1) / 2
        # "52*(31)" is far wider than "52", and a long one would otherwise run
        # into its column's divider — so each value is fitted to its own column.
        text = str(value).upper()
        f_value = _fitted_font(draw, text, "headline", base_value,
                               (x1 - x0) - 28, min_size=15)
        _draw_italic_text(img, (mcx, cy + POTM_VALUE_DY), text, f_value,
                          (*WHITE, 255), anchor="mm")
        _draw_text(draw, (mcx, cy + POTM_METRIC_LABEL_DY), str(label).upper(),
                   f_label, METRIC_LABEL, tracking=1.6, anchor="mm")

    script = ({NEW_YEAR: "Midnight Edition", SANKRANTI: "Kite Festival",
               REPUBLIC_DAY: "Pride of India"}.get(theme, palette.greeting)
              if theme != NORMAL else _txt(ts, "game_changer", flourish or "Game Changer!"))
    f_script = _font_for(ts, "game_changer", 34, family="script")
    gx, gy = _xy(ts, "game_changer", POTM_SCRIPT_CX, (y0 + y1) / 2)
    _draw_script(img, draw, (gx, gy), script, f_script,
                 color=palette.accent)


# ══════════════════════════════════════════════════════════════════════
# Entry point
# ══════════════════════════════════════════════════════════════════════

# Every stats-string format the callers actually send, because the showcase has
# to fill from whichever one arrives:
#
#   /playmatch   "🏏 52(31) | 🎳 4/27 (4)"     both halves
#   /cipl        "52(31) | 4/27 (4)"           both halves, no emoji
#   /sim         "52 runs, 3 wkts"             words, no balls or overs
#   Arena        "12 runs • 2 wickets"         words
#   designer     "4/25 (4 OVERS)"              bowling plus an overs word
#
# The lookbehind on the batting pattern is load-bearing: without it the trailing
# "(4)" of "4/27 (4)" reads as 27 runs off 4 balls.
_BAT_STAT_RE = re.compile(r"(?<![\d/\-])(\d+)\s*\*?\s*\((\d+)\)")
_BOWL_STAT_RE = re.compile(r"(\d+)\s*[-/]\s*(\d+)")
_RUNS_WORD_RE = re.compile(r"(\d+)\s*runs?\b", re.I)
_WKTS_WORD_RE = re.compile(r"(\d+)\s*(?:wkts?|wickets?)\b", re.I)
_OVERS_WORD_RE = re.compile(r"(\d+(?:\.\d+)?)\s*overs?\b", re.I)
# The overs a bowling figure trails in bare parentheses — "4/27 (4)". Anchored
# to the figure so it cannot pick up a batter's balls-faced bracket.
_BOWL_OVERS_RE = re.compile(r"\d+\s*[-/]\s*\d+\s*\((\d+(?:\.\d+)?)\)")


def _num(value):
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _potm_metrics(potm_stats, runs, balls, fours, sixes, sr, *,
                  wickets=None, conceded=None, overs=None, economy=None,
                  dots=None):
    """Five (value, label) pairs for the performance showcase.

    The first two columns always carry the two things that describe a cricket
    performance: what they scored, ``runs(balls)``, and what they took,
    ``wickets/runs-conceded``. An all-rounder gets both — the old version
    branched to one discipline and threw the other half away, even when the
    payload carried it.

    The last three adapt to what the player actually did, so a bowler is never
    shown FOURS and SIXES and a batter is never shown ECONOMY.

    Payload values always win. Anything missing is recovered from the
    ``potm_stats`` display string, which is the only thing some callers send and
    is all that archived rows have.
    """
    stats = str(potm_stats or "")

    # ── batting ──
    if runs is None or balls is None:
        m = _BAT_STAT_RE.search(stats)
        if m:
            runs = runs if runs is not None else m.group(1)
            balls = balls if balls is not None else m.group(2)
    if runs is None:
        m = _RUNS_WORD_RE.search(stats)
        if m:
            runs = m.group(1)

    # ── bowling ──
    if wickets is None or conceded is None:
        m = _BOWL_STAT_RE.search(stats)
        if m:
            wickets = wickets if wickets is not None else m.group(1)
            conceded = conceded if conceded is not None else m.group(2)
    if wickets is None:
        m = _WKTS_WORD_RE.search(stats)
        if m:
            wickets = m.group(1)
    if overs is None:
        m = _OVERS_WORD_RE.search(stats) or _BOWL_OVERS_RE.search(stats)
        if m:
            overs = m.group(1)

    batted = _num(runs) is not None
    bowled = _num(wickets) is not None
    if sr is None and _num(runs) is not None and _num(balls):
        sr = round(_num(runs) * 100.0 / _num(balls), 1)
    if economy is None and _num(conceded) is not None and _num(overs):
        economy = round(_num(conceded) / _num(overs), 2)

    def cell(value):
        return value if value not in (None, "") else DASH

    star = "*" if "*" in stats else ""
    batting = (f"{runs}{star}({balls})" if _num(balls) is not None
               else f"{runs}{star}") if batted else DASH
    bowling = (f"{wickets}/{conceded}" if _num(conceded) is not None
               else f"{wickets}") if bowled else DASH

    if batted and bowled:
        tail = [(cell(sr), "S/R"), (cell(overs), "OVERS"), (cell(economy), "ECON")]
    elif bowled:
        tail = [(cell(overs), "OVERS"), (cell(economy), "ECON"), (cell(dots), "DOTS")]
    else:
        # Also the "neither" case: a card with no numbers at all still reads as
        # a batting showcase full of dashes rather than something stranger.
        tail = [(cell(fours), "FOURS"), (cell(sixes), "SIXES"), (cell(sr), "S/R")]

    return [(batting, "BATTING"), (bowling, "BOWLING")] + tail


def _flourish(potm_stats, runs, wickets):
    """The script line. Named for what the player actually did, so the card
    reads as written rather than stamped."""
    try:
        if wickets is not None and int(wickets) >= 5:
            return "Five For!"
    except (TypeError, ValueError):
        pass
    try:
        if runs is not None and int(runs) >= 100:
            return "Century!"
        if runs is not None and int(runs) >= 50:
            return "Match Winner!"
    except (TypeError, ValueError):
        pass
    return "Game Changer!"


def generate_match_summary(*,
    inn1_team, inn1_runs, inn1_wickets, inn1_overs,
    inn2_team, inn2_runs, inn2_wickets, inn2_overs,
    winner_name, win_margin_text,
    overs_total,
    is_hundred=False,
    potm_name=None, potm_rating=None, potm_team=None,
    potm_stats=None, potm_impact=None,
    top_scorer=None,
    top_wicket=None,
    top_per_team=None,
    stadium=None,
    match_date=None,
    is_spectator=False,
    match_no=None,
    text_settings=None,
    header_left=None,
    header_right=None,
    inn1_color=None,
    inn2_color=None,
    inn1_logo_png=None,
    inn2_logo_png=None,
    potm_photo_png=None,
    # The award winner's collectible card, drawn into the strip beside their
    # name. Resolved by services.card_identity.potm_card_png and switched by
    # GameConfig.scorecard_potm_card_inline; absent simply falls back to the
    # cut-out portrait, the way the strip always worked.
    potm_card_png=None,
    potm_runs=None,
    potm_balls=None,
    potm_fours=None,
    potm_sixes=None,
    potm_wickets=None,
    potm_conceded=None,
    potm_overs=None,
    potm_economy=None,
    potm_dots=None,
    potm_sr=None,
    tagline=None,
    dynamic_flourish=False,
    conditions=None,
    # {"inn1": [runs of each over, wickets of each over], "inn2": ...}; only
    # the Season 7 card draws it.
    over_by_over=None,
    pitch_type=None,
    # "Warm-up 3" in place of the match number, on the Season 7 card.
    match_label=None,
    inn1_score_text=None,
    inn2_score_text=None,
    theme=NORMAL,
    special_graphics=False,
    special_graphics_type=1,
    tournament_name=None,
    season_number=None,
    # ISPL: each innings' street calls (ispl_rules.street_innings). Given them,
    # the match gets the street card instead of the broadcast one.
    street=None,
) -> bytes | None:
    """Render the match summary card. Returns PNG bytes or ``None`` on failure.

    ``conditions`` — ``[(kind, label, value), ...]`` chips (venue, pitch,
    weather, ball, toss) drawn in a strip under the header. The card grows by
    the strip's height; without chips it is the standard 1675×986 broadcast card.
    A seasonal ``theme`` adds its illustrated artwork, frame and footer.
    The default keeps the normal poster. Match values and branding stay live.
    ``special_graphics`` renders the supplied original HTML tournament design.
    """
    # Captain Broadcast resolves its assets through scorecard_delivery. A
    # failed custom render continues here with the configured supported theme.
    if special_graphics:
        from services.captain_broadcast_branding import VARIANT as CAPTAIN_BROADCAST
        special_graphics = special_graphics_type != CAPTAIN_BROADCAST
        from services.s7.link import VARIANT as SEASON7
        if special_graphics_type == SEASON7:
            try:
                from services.s7.summary import generate
                return generate(dict(locals()))
            except Exception:
                logger.exception("Season 7 summary failed; drawing the broadcast card")
                special_graphics = False
    if street and not special_graphics:
        try:
            from services.ispl_summary_card import generate
            return generate(dict(locals()))
        except Exception:
            logger.exception("ISPL summary card failed; drawing the broadcast card")
    if special_graphics or normalize_theme(theme) in HTML_SUMMARY_THEMES:
        payload = dict(locals())
        from services.tournament_summary_card import generate_tournament_summary
        variant = (special_graphics_type if special_graphics else
                   (2 if normalize_theme(theme) == SPACIAL_TYPE2 else 1))
        return generate_tournament_summary(payload, variant=variant)
    try:
        ts = text_settings
        theme = normalize_theme(theme)
        dy = (STRIP_H + STRIP_GAP * 2) if conditions else 0
        canvas_h = CANVAS_H + dy + (SUMMARY_FOOTER_H if theme != NORMAL else 0)
        img = Image.new("RGBA", (s(CANVAS_W), s(canvas_h)), (255, 255, 255, 255))
        if theme != NORMAL:
            draw_theme_background(img, theme, scale=SCALE)
        else:
            _draw_paper(img)
        draw = ImageDraw.Draw(img, "RGBA")

        colour_a = _hex_to_rgb(inn1_color, TEAM_A)
        colour_b = _hex_to_rgb(inn2_color, TEAM_B)

        venue = stadium or (match_date.strftime("%d %b %Y")
                            if isinstance(match_date, datetime) else "")
        _draw_header(img, draw, ts, match_no=match_no, stadium=venue,
                     header_left=header_left, header_right=header_right,
                     tagline=tagline, theme=theme, season_number=season_number)
        if conditions:
            _draw_conditions_strip(img, draw, ts, HEADER_H + STRIP_GAP, conditions)

        top_per_team = top_per_team or {}
        inn1 = top_per_team.get("inn1", {})
        inn2 = top_per_team.get("inn2", {})
        _draw_innings(img, draw, ts, INN1_Y + dy,
                      team=inn1.get("team") or inn1_team,
                      runs=inn1_runs, wickets=inn1_wickets, overs=inn1_overs,
                      overs_total=overs_total, is_hundred=is_hundred,
                      batters=inn1.get("batters", []),
                      bowlers=inn1.get("bowlers", []),
                      color=colour_a, crest_png=inn1_logo_png,
                      potm_name=potm_name, score_text=inn1_score_text, theme=theme)
        _draw_innings(img, draw, ts, INN2_Y + dy,
                      team=inn2.get("team") or inn2_team,
                      runs=inn2_runs, wickets=inn2_wickets, overs=inn2_overs,
                      overs_total=overs_total, is_hundred=is_hundred,
                      batters=inn2.get("batters", []),
                      bowlers=inn2.get("bowlers", []),
                      color=colour_b, crest_png=inn2_logo_png,
                      potm_name=potm_name, score_text=inn2_score_text, theme=theme)

        # The winner's own colour would vanish against the navy bar, so the
        # margin keeps the reference's fixed cyan.
        _draw_result(img, draw, ts, winner_name, win_margin_text, RESULT_ACCENT,
                     y=RESULT_Y + dy, theme=theme)

        metrics = _potm_metrics(potm_stats, potm_runs, potm_balls, potm_fours,
                                potm_sixes, potm_sr, wickets=potm_wickets,
                                conceded=potm_conceded, overs=potm_overs,
                                economy=potm_economy, dots=potm_dots)
        _draw_potm(img, draw, ts, name=potm_name, team=potm_team,
                   photo_png=potm_photo_png, card_png=potm_card_png,
                   metrics=metrics,
                   flourish=(_flourish(potm_stats, potm_runs, potm_wickets)
                             if dynamic_flourish else "Game Changer!"),
                   y=POTM_Y + dy, theme=theme)
        if theme != NORMAL:
            draw_theme_footer(img, theme, scale=SCALE)

        out = Image.new("RGB", img.size, (255, 255, 255))
        out.paste(img, mask=img.split()[-1])
        out = out.resize((CANVAS_W, canvas_h), Image.LANCZOS)
        buf = io.BytesIO()
        out.save(buf, format="PNG", optimize=True)
        return buf.getvalue()
    except Exception:
        logger.exception("Failed to render match summary card")
        return None
