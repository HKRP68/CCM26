"""Premium player card generator matching reference design."""

import asyncio
import io
import logging
from functools import lru_cache
from PIL import Image, ImageDraw, ImageFont

logger = logging.getLogger(__name__)


@lru_cache(maxsize=256)
def _cached_truetype(path, size):
    """Parse a TTF once per (path, size) and reuse it.

    Rendering a single card loads ~10 fonts; every scorecard/market/summary
    render did the same. ``ImageFont.truetype`` re-reads and re-parses the
    font file (allocating a fresh glyph table) on each call, so without a
    cache the bot churns megabytes of short-lived font objects per image.
    Fonts are immutable once loaded, so caching by (path, size) is safe.
    lru_cache does not cache exceptions, so missing-path fallbacks still work.
    """
    return ImageFont.truetype(path, size)

W, H = 700, 420

# ── Tier definitions from reference images ──────────────────────────
TIERS = {
    "ultimate": {  # 95-100: Gold/dark olive
        "bg": (35, 35, 18), "bg2": (22, 22, 8),
        "border": (184, 150, 11), "accent": (255, 215, 0),
        "cat_col": (200, 170, 50),
    },
    "legend": {  # 90-94: Dark navy/indigo
        "bg": (15, 23, 42), "bg2": (30, 27, 75),
        "border": (67, 56, 202), "accent": (129, 140, 248),
        "cat_col": (129, 140, 248),
    },
    "epic": {  # 85-89: Purple
        "bg": (75, 30, 150), "bg2": (55, 20, 120),
        "border": (124, 58, 237), "accent": (167, 139, 250),
        "cat_col": (190, 170, 240),
    },
    "rare": {  # 80-84: Chocolate/amber
        "bg": (72, 40, 12), "bg2": (50, 26, 8),
        "border": (184, 134, 11), "accent": (218, 165, 32),
        "cat_col": (218, 165, 32),
    },
    "super": {  # 75-79: Dark brown/orange
        "bg": (62, 33, 10), "bg2": (42, 22, 6),
        "border": (160, 100, 30), "accent": (184, 115, 51),
        "cat_col": (200, 150, 60),
    },
    "silver": {  # 60-74: Steel/slate
        "bg": (55, 65, 81), "bg2": (31, 41, 55),
        "border": (107, 114, 128), "accent": (148, 163, 184),
        "cat_col": (148, 163, 184),
    },
    "bronze": {  # 50-59: Bronze/dark brown
        "bg": (52, 28, 8), "bg2": (35, 18, 4),
        "border": (120, 85, 20), "accent": (139, 105, 20),
        "cat_col": (160, 120, 40),
    },
}


def _get_tier(rating):
    if rating >= 95: return TIERS["ultimate"]
    if rating >= 90: return TIERS["legend"]
    if rating >= 85: return TIERS["epic"]
    if rating >= 80: return TIERS["rare"]
    if rating >= 75: return TIERS["super"]
    if rating >= 60: return TIERS["silver"]
    return TIERS["bronze"]


COUNTRY_CODES = {
    "India": "IND", "Australia": "AUS", "England": "ENG", "Pakistan": "PAK",
    "South Africa": "SA", "New Zealand": "NZ", "Sri Lanka": "SL",
    "Bangladesh": "BAN", "Afghanistan": "AFG", "West Indies": "WI",
    "Zimbabwe": "ZIM", "Ireland": "IRE", "Netherlands": "NED",
    "Scotland": "SCO", "UAE": "UAE", "Nepal": "NEP", "USA": "USA",
    "Canada": "CAN", "Italy": "ITA", "Oman": "OMN", "Namibia": "NAM",
}


def _font(size, bold=False):
    paths = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold
        else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    for p in paths:
        try:
            return _cached_truetype(p, size)
        except (OSError, IOError):
            continue
    return ImageFont.load_default()


def _draw_corner_brackets(draw, w, h, color, dot_color):
    """Draw L-shaped corner brackets with dots like the reference."""
    blen = 35  # bracket arm length
    bw = 2     # bracket line width
    m = 18     # margin from edge
    dc = 4     # dot circle radius

    # Top-left
    draw.line([(m, m), (m + blen, m)], fill=color, width=bw)
    draw.line([(m, m), (m, m + blen)], fill=color, width=bw)
    draw.ellipse([m - dc, m - dc, m + dc, m + dc], fill=dot_color)

    # Top-right
    draw.line([(w - m, m), (w - m - blen, m)], fill=color, width=bw)
    draw.line([(w - m, m), (w - m, m + blen)], fill=color, width=bw)
    draw.ellipse([w - m - dc, m - dc, w - m + dc, m + dc], fill=dot_color)

    # Bottom-left
    draw.line([(m, h - m), (m + blen, h - m)], fill=color, width=bw)
    draw.line([(m, h - m), (m, h - m - blen)], fill=color, width=bw)
    draw.ellipse([m - dc, h - m - dc, m + dc, h - m + dc], fill=dot_color)

    # Bottom-right
    draw.line([(w - m, h - m), (w - m - blen, h - m)], fill=color, width=bw)
    draw.line([(w - m, h - m), (w - m, h - m - blen)], fill=color, width=bw)
    draw.ellipse([w - m - dc, h - m - dc, w - m + dc, h - m + dc], fill=dot_color)


def _hex_shape(w, h, cut_x=28, cut_y=50):
    """Card outline polygon — slightly clipped corners."""
    return [
        (cut_x, 0), (w - cut_x, 0),
        (w, cut_y), (w, h - cut_y),
        (w - cut_x, h), (cut_x, h),
        (0, h - cut_y), (0, cut_y),
    ]


def _draw_gradient_text(draw, pos, text, font, top_color, bottom_color):
    """Draw text with a top-to-bottom color gradient."""
    x, y = pos
    bbox = draw.textbbox((0, 0), text, font=font)
    text_h = bbox[3] - bbox[1]

    # Create a temporary image for gradient text
    tmp = Image.new("RGBA", (bbox[2] - bbox[0] + 10, text_h + 10), (0, 0, 0, 0))
    tmp_draw = ImageDraw.Draw(tmp)
    tmp_draw.text((0, 0), text, fill=top_color, font=font)

    # Simple gradient: blend top and bottom colors
    for row in range(text_h):
        t = row / max(text_h - 1, 1)
        r = int(top_color[0] * (1 - t) + bottom_color[0] * t)
        g = int(top_color[1] * (1 - t) + bottom_color[1] * t)
        b = int(top_color[2] * (1 - t) + bottom_color[2] * t)
        for col in range(tmp.width):
            px = tmp.getpixel((col, row))
            if px[3] > 0:
                tmp.putpixel((col, row), (r, g, b, px[3]))

    return tmp, (x, y)


# ── Website-managed cards (ported from v7.1 HTML generator) ───────────────

_TEMPLATE_W, _TEMPLATE_H = 1536, 1024
_DARK_GREEN = (0, 86, 50, 255)
_LIGHT_GREEN = (92, 174, 88, 255)
_RED = (237, 37, 67, 255)
_LINE_GREEN = (124, 178, 145, 255)


def _template_font(tcfg, size):
    """Use the admin-uploaded font, with a condensed bold fallback."""
    paths = [
        tcfg.get("font_path"),
        "/usr/share/fonts/truetype/dejavu/DejaVuSansCondensed-BoldOblique.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ]
    for path in paths:
        if not path:
            continue
        try:
            return _cached_truetype(path, max(1, int(size)))
        except (OSError, IOError):
            continue
    return ImageFont.load_default()


def _tracked_text_width(draw, text, font, letter_gap=0):
    """Return rendered width for text with an extra gap between characters."""
    text = str(text or "")
    if not text:
        return 0
    character_width = sum(draw.textlength(character, font=font) for character in text)
    return character_width + letter_gap * (len(text) - 1)


def _fit_template_font(draw, tcfg, text, max_width, start_size, min_size, letter_gap=0):
    size = int(start_size)
    while size > int(min_size):
        font = _template_font(tcfg, size)
        if _tracked_text_width(draw, text, font, letter_gap) <= max_width:
            return font
        size -= 2
    return _template_font(tcfg, min_size)


def _draw_tracked_text(draw, xy, text, font, color, letter_gap=0, anchor="la"):
    """Draw text with CSS-like letter spacing while preserving its anchor."""
    text = str(text or "")
    if not text:
        return
    width = _tracked_text_width(draw, text, font, letter_gap)
    x, y = xy
    if anchor.startswith("m"):
        x -= width / 2
    elif anchor.startswith("r"):
        x -= width
    character_anchor = f"l{anchor[1:]}" if len(anchor) > 1 else "la"
    for character in text:
        draw.text((x, y), character, font=font, fill=color, anchor=character_anchor)
        x += draw.textlength(character, font=font) + letter_gap


def _draw_fit(draw, tcfg, text, xy, max_width, start_size, min_size, color,
              anchor="la", letter_gap=0):
    text = str(text or "")
    font = _fit_template_font(draw, tcfg, text, max_width, start_size, min_size,
                              letter_gap)
    _draw_tracked_text(draw, xy, text, font, color, letter_gap, anchor)


def _split_template_name(name):
    parts = str(name or "").strip().upper().split()
    if not parts:
        return "", ""
    return parts[0], " ".join(parts[1:])


def _trim_transparent(portrait):
    """Match the HTML auto-trim control by dropping transparent PNG padding."""
    alpha = portrait.getchannel("A")
    bbox = alpha.getbbox()
    return portrait.crop(bbox) if bbox else portrait


def _composite_template_portrait(base, player, settings, force_global_portrait=False):
    """Draw the player-page cutout, or the global PNG when previewing it."""
    try:
        from services.player_portrait_service import (get_global_player_portrait,
                                                      get_player_portrait)
        portrait = (get_global_player_portrait() if force_global_portrait
                    else get_player_portrait(player))
    except Exception:
        portrait = None
    if portrait is None:
        return
    if settings["trim_transparent"]:
        portrait = _trim_transparent(portrait)
    box_w, box_h = settings["player_w"], settings["player_h"]
    scale = min(box_w / portrait.width, box_h / portrait.height)
    scale *= settings["player_scale"] / 100
    width, height = max(1, int(portrait.width * scale)), max(1, int(portrait.height * scale))
    portrait = portrait.resize((width, height), Image.LANCZOS)
    if settings["player_opacity"] < 100:
        alpha = portrait.getchannel("A").point(
            lambda value: int(value * settings["player_opacity"] / 100))
        portrait.putalpha(alpha)
    x = int(settings["player_x"] + (box_w - width) / 2)
    y = int(settings["player_y"] + box_h - height)
    base.alpha_composite(portrait, (x, y))


def _restore_bottom_box(base, clean_template):
    """Redraw the v7.1 bottom-right details polygon above the cutout."""
    mask = Image.new("L", (_TEMPLATE_W, _TEMPLATE_H), 0)
    ImageDraw.Draw(mask).polygon([(1032, 833), (1536, 833), (1536, 1024),
                                  (845, 1024)], fill=255)
    base.paste(clean_template, (0, 0), mask)


def _draw_india_flag(draw, bbox):
    x, y, width, height = bbox
    stripe = height / 3
    draw.rectangle((x, y, x + width, y + stripe), fill=(255, 153, 51, 255))
    draw.rectangle((x, y + stripe, x + width, y + 2 * stripe), fill=(255, 255, 255, 255))
    draw.rectangle((x, y + 2 * stripe, x + width, y + height), fill=(19, 136, 8, 255))
    cx, cy, radius = x + width / 2, y + height / 2, max(8, height / 8)
    draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius),
                 outline=(16, 47, 90, 255), width=3)


def _draw_template_flag(base, draw, tcfg, country, settings):
    """Draw a website-uploaded country PNG at the same configurable flag size as v7.1."""
    frame_x, frame_y, frame_w, frame_h = 66, 846, 280, 122
    scale = settings["flag_scale"] / 100
    width, height = max(1, int(frame_w * scale)), max(1, int(frame_h * scale))
    x = int(frame_x + (frame_w - width) / 2)
    y = int(frame_y + (frame_h - height) / 2 + settings["flag_y_offset"])
    try:
        from services.country_flag_service import get_country_flag
        flag = get_country_flag(country)
    except Exception:
        flag = None
    if flag is not None:
        base.alpha_composite(flag.resize((width, height), Image.LANCZOS), (x, y))
    elif str(country).strip().lower() == "india":
        _draw_india_flag(draw, (x, y, width, height))
    else:
        draw.rectangle((x, y, x + width, y + height), outline=_DARK_GREEN, width=3)
        _draw_fit(draw, tcfg, str(country).upper(),
                  (x + width / 2, y + height / 2), width - 20, 30, 16,
                  _DARK_GREEN, anchor="mm")


def _template_batting_style(player):
    return f"{str(getattr(player, 'bat_hand', '') or '').upper()}-HANDED"


def _template_bowling_style(player):
    hand = str(getattr(player, "bowl_hand", "") or "").upper()
    style = str(getattr(player, "bowl_style", "") or "").upper()
    return f"{hand} ARM {style}".strip()


def _session_for(player):
    """The open Session this player is attached to, or None.

    Card rendering reads a handful of config rows, and it is nearly always
    called from code that already holds a session. Reusing that one keeps a
    render to a single pooled connection; opening more while the caller's is
    still checked out is what let a burst of Mini App card requests exhaust
    the pool and block every other database user in the process.
    """
    try:
        from sqlalchemy.orm import object_session
        session = object_session(player)
    except Exception:
        return None  # synthetic/unmapped player (e.g. /statscl SimpleNamespace)
    # A session mid-rollback would fail every query we handed it, and these
    # reads are all optional — fall back to opening a short-lived one.
    return session if (session is not None and session.is_active) else None


def generate_template_card(player, force_global_portrait=False, template_variant=None,
                           preview_settings=None, preview_show_portrait=None,
                           session=None) -> bytes | None:
    """Render a card using the website-managed v7.1 HTML layer order.

    Preview-only overrides let the admin page display unsaved layout changes
    without changing the settings used by normal bot card generation.
    """
    try:
        from services.card_template_service import get_template_config, player_template_variant
        variant = template_variant or player_template_variant(player)
        tcfg = get_template_config(session=session or _session_for(player),
                                   variant=variant)
    except Exception:
        logger.exception("template config load failed")
        return None
    if not tcfg.get("image_path"):
        return None
    is_live_preview = preview_settings is not None or preview_show_portrait is not None
    if preview_settings is not None:
        from services.card_template_service import normalise_template_settings
        # Unspecified keys keep this variant's saved layout, so a partial
        # preview payload never silently snaps back to the v7.1 defaults.
        tcfg["settings"] = normalise_template_settings(preview_settings,
                                                       defaults=tcfg["settings"])
        # show_portrait lives in the per-variant settings now, so a preview that
        # toggles it has to move the top-level copy the renderer reads too.
        tcfg["show_portrait"] = tcfg["settings"].get("show_portrait",
                                                     tcfg.get("show_portrait", True))
    if preview_show_portrait is not None:
        tcfg["show_portrait"] = bool(preview_show_portrait)
    _sync_catalogue_revision()
    cache_key = (player.id, bool(force_global_portrait), tcfg["variant"])
    cached = None if is_live_preview else _TEMPLATE_CARD_CACHE.get(cache_key)
    if cached is not None:
        return cached
    try:
        clean_template = Image.open(tcfg["image_path"]).convert("RGBA")
        clean_template = clean_template.resize((_TEMPLATE_W, _TEMPLATE_H), Image.LANCZOS)
        base = clean_template.copy()
        settings = tcfg["settings"]
        if tcfg.get("show_portrait", True):
            _composite_template_portrait(base, player, settings, force_global_portrait)
        if settings["protect_bottom_box"]:
            _restore_bottom_box(base, clean_template)

        draw = ImageDraw.Draw(base)
        # Text colours are per-variant, so a dark Career face template can use
        # light text while the rarity cards keep the original v7.1 palette.
        from services.card_template_service import color_to_rgba, DEFAULT_COLOR_SETTINGS

        def _color(key):
            return color_to_rgba(settings.get(key), DEFAULT_COLOR_SETTINGS[key])

        first_name, last_name = _split_template_name(player.name)
        name_color = _color("name_color")
        _draw_fit(draw, tcfg, first_name, (settings["name_x"], settings["name_y"] + 110),
                  settings["name_max_width"], settings["name_font_size"], 20, name_color,
                  letter_gap=settings["name_letter_gap"])
        if last_name:
            _draw_fit(draw, tcfg, last_name, (settings["name_x"], settings["name_y"] + 110 + settings["name_line_gap"]),
                      settings["name_max_width"], settings["name_font_size"], 20, name_color,
                      letter_gap=settings["name_letter_gap"])
        _draw_fit(draw, tcfg, str(player.category).upper(),
                  (settings["cat_x"], settings["cat_y"]), settings["cat_max_width"],
                  settings["cat_font_size"], 18, _color("cat_color"),
                  letter_gap=settings["cat_letter_gap"])
        _draw_fit(draw, tcfg, int(player.rating), (settings["ovr_x"], settings["ovr_y"]),
                  settings["ovr_max_width"], settings["ovr_font_size"], 20,
                  _color("ovr_color"), anchor="mm",
                  letter_gap=settings["ovr_letter_gap"])
        _draw_fit(draw, tcfg, int(player.bat_rating), (settings["bat_x"], settings["bat_y"]),
                  settings["bat_max_width"], settings["bat_font_size"], 20,
                  _color("bat_color"), anchor="mm",
                  letter_gap=settings["bat_letter_gap"])
        _draw_fit(draw, tcfg, int(player.bowl_rating), (settings["bowl_x"], settings["bowl_y"]),
                  settings["bowl_max_width"], settings["bowl_font_size"], 20,
                  _color("bowl_color"), anchor="mm",
                  letter_gap=settings["bowl_letter_gap"])
        _draw_template_flag(base, draw, tcfg, player.country, settings)
        _draw_fit(draw, tcfg, str(player.country).upper(), (settings["country_x"], settings["country_y"]), settings["country_max_width"],
                  settings["country_font_size"], 20, _color("country_color"),
                  letter_gap=settings["country_letter_gap"])
        _draw_fit(draw, tcfg, _template_batting_style(player),
                  (settings["bat_style_x"], settings["bat_style_y"]),
                  settings["bat_style_max_width"], settings["bat_style_font_size"], 20,
                  _color("bat_style_color"), letter_gap=settings["bat_style_letter_gap"])
        _draw_fit(draw, tcfg, _template_bowling_style(player),
                  (settings["bowl_style_x"], settings["bowl_style_y"]),
                  settings["bowl_style_max_width"], settings["bowl_style_font_size"], 20,
                  _color("bowl_style_color"), letter_gap=settings["bowl_style_letter_gap"])
        draw.line((1030, 939, 1442, 939), fill=_color("line_color"), width=2)

        buf = io.BytesIO()
        base.convert("RGB").save(buf, format="JPEG", quality=90, optimize=True)
        result = buf.getvalue()
        if len(_TEMPLATE_CARD_CACHE) > 500:
            _TEMPLATE_CARD_CACHE.clear()
        if not is_live_preview:
            _TEMPLATE_CARD_CACHE[cache_key] = result
        return result
    except Exception:
        logger.exception("Template card generation failed")
        return None

def generate_card(player) -> bytes | None:
    """Generate a premium card PNG matching the reference design.

    If the admin has uploaded a custom card image for this player and it's
    active, returns those bytes instead. Falls back to the auto-generated
    card otherwise.

    For players with an uploaded portrait (or the global fallback PNG), renders
    onto the matching Base, Star, or Legend website template before falling back
    to the procedural tier card.

    Generated cards are cached in memory by player_id — a player's card art
    doesn't change at runtime, so re-generating it is wasted CPU + memory.
    Cache is invalidated when admin edits a player.
    """
    # Every database read below reuses the session the player is already
    # attached to, when there is one. Opening fresh sessions here instead meant
    # a card rendered inside a web request held that request's connection *plus*
    # one or two of its own, so ~10 simultaneous card renders could drain a
    # 20-connection pool and stall the whole process, bot included.
    session = _session_for(player)

    # Custom image override — short-circuit if admin uploaded one
    try:
        from services.player_image_service import get_custom_image_bytes
        custom = get_custom_image_bytes(player.id, session=session)
        if custom:
            return custom
    except Exception:
        pass  # Fall through to auto-generation

    # Website card with player image comes before the original procedural card
    # whenever the admin selected the website-template option. Do not require a
    # portrait here: uploading a blank template must immediately switch bot card
    # output to the website design, even if a player cutout is missing.
    try:
        from services.card_template_service import get_template_config
        from services.card_template_service import player_template_variant
        tcfg = get_template_config(session=session,
                                   variant=player_template_variant(player))
        if tcfg.get("style") == "template":
            tpl = generate_template_card(player, session=session)
            if tpl is not None:
                return tpl
            # Missing rarity template → fall through to original auto card.
    except Exception:
        logger.exception("website-template card dispatch failed; using tier card")

    # Generated-card cache check
    _sync_catalogue_revision()
    cached = _CARD_CACHE.get(player.id)
    if cached is not None:
        return cached

    try:
        # Read all attributes
        name = str(player.name)
        rating = int(player.rating)
        category = str(player.category)
        country = str(player.country)
        bat_hand = str(player.bat_hand)
        bowl_style = str(player.bowl_style)
        bat_rating = int(player.bat_rating)
        bowl_rating = int(player.bowl_rating)

        tier = _get_tier(rating)

        # ── Canvas ──────────────────────────────────────────────────
        img = Image.new("RGB", (W, H), (5, 5, 5))
        draw = ImageDraw.Draw(img)

        # Background shape with gradient
        shape = _hex_shape(W, H)
        # Draw outer border shape
        draw.polygon(shape, fill=tier["border"])
        # Inner shape (3px inset)
        inner = _hex_shape(W - 6, H - 6, cut_x=26, cut_y=48)
        inner = [(x + 3, y + 3) for x, y in inner]

        # Fill inner with gradient (top to bottom)
        bg1, bg2 = tier["bg"], tier["bg2"]
        for y in range(H):
            t = y / H
            r = int(bg1[0] * (1 - t) + bg2[0] * t)
            g = int(bg1[1] * (1 - t) + bg2[1] * t)
            b = int(bg1[2] * (1 - t) + bg2[2] * t)
            draw.line([(4, y), (W - 4, y)], fill=(r, g, b))

        # Re-draw outer border lines only
        draw.polygon(shape, outline=tier["border"], fill=None)

        # Corner brackets
        _draw_corner_brackets(draw, W, H, tier["border"], tier["accent"])

        # ── LEFT: OVR number (metallic gradient) ────────────────────
        f_ovr = _font(110, bold=True)
        ovr_text = str(rating)

        gradient_top = (220, 220, 220)
        gradient_bot = (140, 140, 140)
        ovr_img, _ = _draw_gradient_text(draw, (0, 0), ovr_text, f_ovr, gradient_top, gradient_bot)
        img.paste(ovr_img, (50, 50), ovr_img)

        # "OVR" label
        f_ovr_label = _font(14, bold=True)
        draw.text((55, 175), "O V R", fill=(255, 255, 255, 140), font=f_ovr_label)

        # Country code badge
        cc = COUNTRY_CODES.get(country, country[:3].upper())
        f_cc = _font(18, bold=True)
        badge_x, badge_y = 50, 220
        draw.rounded_rectangle([badge_x, badge_y, badge_x + 80, badge_y + 45],
                               radius=6, fill=(30, 50, 80))
        draw.rounded_rectangle([badge_x + 1, badge_y + 1, badge_x + 79, badge_y + 44],
                               radius=5, fill=(40, 60, 100))
        bbox = draw.textbbox((0, 0), cc, font=f_cc)
        tw = bbox[2] - bbox[0]
        draw.text((badge_x + (80 - tw) // 2, badge_y + 10), cc, fill=(255, 255, 255), font=f_cc)

        # ── RIGHT: Player name (large, bold, uppercase) ─────────────
        rx = 230
        f_name = _font(52, bold=True)

        # Split name into lines if too long
        words = name.upper().split()
        lines = []
        current = ""
        for w in words:
            test = (current + " " + w).strip()
            bbox = draw.textbbox((0, 0), test, font=f_name)
            if bbox[2] - bbox[0] > 430:
                if current:
                    lines.append(current)
                current = w
            else:
                current = test
        if current:
            lines.append(current)

        name_y = 30
        for line in lines[:2]:  # max 2 lines
            draw.text((rx, name_y), line, fill=(255, 255, 255), font=f_name)
            name_y += 58

        # Category (spaced uppercase)
        cat_spaced = "  ".join(category.upper())
        f_cat = _font(12, bold=True)
        draw.text((rx, name_y + 5), cat_spaced, fill=tier["cat_col"], font=f_cat)

        # ── Batting / Bowling ratings ───────────────────────────────
        rating_y = name_y + 45
        f_rat = _font(50, bold=True)
        f_rat_label = _font(11, bold=True)

        draw.text((rx, rating_y), str(bat_rating), fill=(255, 255, 255), font=f_rat)
        draw.text((rx, rating_y + 56), "B A T T I N G", fill=(255, 255, 255, 120), font=f_rat_label)

        draw.text((rx + 200, rating_y), str(bowl_rating), fill=(255, 255, 255), font=f_rat)
        draw.text((rx + 200, rating_y + 56), "B O W L I N G", fill=(255, 255, 255, 120), font=f_rat_label)

        # ── Divider ─────────────────────────────────────────────────
        div_y = rating_y + 90
        draw.line([(rx, div_y), (W - 45, div_y)], fill=(255, 255, 255, 50), width=1)

        # ── Style info ──────────────────────────────────────────────
        f_label = _font(11, bold=True)
        f_val = _font(13, bold=True)

        row_y = div_y + 18
        draw.text((rx, row_y), "B A T T I N G   S T Y L E", fill=(255, 255, 255, 90), font=f_label)
        draw.text((rx + 300, row_y), f"{bat_hand}-hand bat", fill=(255, 255, 255), font=f_val)

        row_y += 32
        draw.text((rx, row_y), "B O W L I N G   S T Y L E", fill=(255, 255, 255, 90), font=f_label)
        draw.text((rx + 300, row_y), bowl_style, fill=(255, 255, 255), font=f_val)

        # ── Export ──────────────────────────────────────────────────
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=90, optimize=True)
        buf.seek(0)
        result = buf.getvalue()
        # Cache so we don't regenerate this card. Cap to avoid runaway memory.
        if len(_CARD_CACHE) > 500:
            _CARD_CACHE.clear()
        _CARD_CACHE[player.id] = result
        return result

    except Exception:
        logger.exception("Card generation failed")
        return None


# Module-level cache for generated cards. Player art doesn't change at runtime,
# so we keep up to 500 generated cards in memory. Invalidated when admin edits
# the underlying Player row.
_CARD_CACHE = {}

# Separate cache for template-rendered cards. Invalidated when the admin changes
# the template image, font, layout controls, or the underlying player.
_TEMPLATE_CARD_CACHE = {}

# In-memory L1 cache of Telegram file_ids for *generated* (procedural/template)
# cards, so repeat sends within a process skip the re-upload (the "send quick"
# fast path). Keyed by player_id. Deliberately separate from Player.card_file_id,
# which is the admin /setcardid manual override — a generated id must never be
# written there or it would clobber that override. Backed by an L2 store in the
# DB column ``Player.gen_card_file_id`` so the cache survives restarts/redeploys
# (the first send after a cold start reuses the persisted id instead of paying a
# full Pillow re-render + photo re-upload). Cleared whenever the card could
# change (player edit or template/style change via the invalidate hooks below).
_GENERATED_FILE_ID_CACHE = {}
_seen_catalogue_revision = None


def _sync_catalogue_revision():
    global _seen_catalogue_revision
    from services.player_catalogue_sync import poll_revision
    revision = poll_revision()
    if revision is not None and revision != _seen_catalogue_revision:
        _CARD_CACHE.clear()
        _TEMPLATE_CARD_CACHE.clear()
        _GENERATED_FILE_ID_CACHE.clear()
        _seen_catalogue_revision = revision


def _is_persistable_player_id(player_id):
    """Only real player rows (positive int ids) are persisted in the DB.

    Synthetic cards (e.g. /statscl's negative-id SimpleNamespace players) still
    use the in-memory L1 cache but have no row to write to.
    """
    return isinstance(player_id, int) and not isinstance(player_id, bool) and player_id > 0


def _db_get_gen_file_id(player_id):
    """Read the persisted generated-card file_id for a real player row, or None."""
    if not _is_persistable_player_id(player_id):
        return None
    try:
        from database import SessionLocal
        from models import Player
        with SessionLocal() as s:
            row = (s.query(Player.gen_card_file_id)
                   .filter(Player.id == player_id).first())
            return row[0] if row else None
    except Exception:
        logger.debug("read gen_card_file_id failed", exc_info=True)
        return None


def _db_set_gen_file_id(player_id, file_id):
    """Persist (or clear, when file_id is None) the generated-card file_id in the DB."""
    if not _is_persistable_player_id(player_id):
        return
    try:
        from database import SessionLocal
        from models import Player
        with SessionLocal() as s:
            s.query(Player).filter(Player.id == player_id).update(
                {Player.gen_card_file_id: file_id}, synchronize_session=False)
            s.commit()
    except Exception:
        logger.debug("persist gen_card_file_id failed", exc_info=True)


def _db_clear_all_gen_file_ids():
    """Clear every persisted generated-card file_id (bulk cache invalidation)."""
    try:
        from database import SessionLocal
        from models import Player
        with SessionLocal() as s:
            (s.query(Player)
             .filter(Player.gen_card_file_id.isnot(None))
             .update({Player.gen_card_file_id: None}, synchronize_session=False))
            s.commit()
    except Exception:
        logger.debug("bulk clear gen_card_file_id failed", exc_info=True)


def get_generated_card_file_id(player_id):
    """Return the cached Telegram file_id for a player's generated card, or None.

    Checks the in-memory L1 cache first, then the persistent DB column. A DB hit
    is promoted into L1 so subsequent sends in this process skip the query.
    """
    _sync_catalogue_revision()
    if player_id in _GENERATED_FILE_ID_CACHE:
        return _GENERATED_FILE_ID_CACHE[player_id]
    file_id = _db_get_gen_file_id(player_id)
    if file_id:
        if len(_GENERATED_FILE_ID_CACHE) > 2000:
            _GENERATED_FILE_ID_CACHE.clear()
        _GENERATED_FILE_ID_CACHE[player_id] = file_id
    return file_id


def set_generated_card_file_id(player_id, file_id):
    """Cache the Telegram file_id of a freshly uploaded generated card (L1 + DB)."""
    if player_id is None or not file_id:
        return
    if len(_GENERATED_FILE_ID_CACHE) > 2000:
        _GENERATED_FILE_ID_CACHE.clear()
    _GENERATED_FILE_ID_CACHE[player_id] = file_id
    _db_set_gen_file_id(player_id, file_id)


def drop_generated_card_file_id(player_id):
    """Forget a cached generated file_id (e.g. after a stale-send failure)."""
    _GENERATED_FILE_ID_CACHE.pop(player_id, None)
    _db_set_gen_file_id(player_id, None)


def cache_sent_card_file_id(player_id, sent_msg):
    """Best-effort: persist the file_id Telegram returned for a sent photo."""
    try:
        if sent_msg is not None and getattr(sent_msg, "photo", None) and player_id is not None:
            set_generated_card_file_id(player_id, sent_msg.photo[-1].file_id)
    except Exception:
        logger.debug("cache_sent_card_file_id failed", exc_info=True)


async def send_generated_card(reply_photo, player, **photo_kwargs):
    """Send a player's generated/template card, preferring a cached file_id.

    ``reply_photo`` is any async callable accepting ``photo=`` plus the given
    keyword args (e.g. ``update.message.reply_photo`` or a bound ``send_photo``).
    Tries the cached Telegram file_id first (zero render, zero upload); on a
    miss it renders once off-thread, sends the bytes, and persists the returned
    file_id. Returns the sent Message, or None if no card could be sent.
    """
    from telegram.error import TelegramError
    pid = getattr(player, "id", None)
    file_id = get_generated_card_file_id(pid) if pid is not None else None
    if file_id:
        try:
            return await reply_photo(photo=file_id, **photo_kwargs)
        except TelegramError:
            # A Telegram-side failure (most often a stale/rotated file_id) — drop
            # the cached id and re-render. Non-Telegram errors (e.g. a malformed
            # caption) would fail the bytes path too, so we let them propagate
            # instead of needlessly evicting a still-valid file_id.
            logger.warning("cached generated file_id send failed; re-rendering")
            drop_generated_card_file_id(pid)

    try:
        gen_bytes = await asyncio.to_thread(generate_card, player)
    except Exception:
        gen_bytes = None
    if not gen_bytes:
        return None

    try:
        sent = await reply_photo(photo=io.BytesIO(gen_bytes), **photo_kwargs)
    except Exception:
        logger.warning("generated card bytes send failed")
        return None
    cache_sent_card_file_id(pid, sent)
    return sent


def drop_cached_cards(player_id):
    """Drop this player's cached cards from memory ONLY — no database write.

    ``invalidate_card_cache`` also nulls ``players.gen_card_file_id`` through a
    second, short-lived session. That is right for a caller that has nothing
    open, but a caller already inside its own transaction on that same row (for
    example ``career_service.upgrade_attribute``) would be waiting on a lock it
    itself holds — an 8-second stall on SQLite and a block-until-commit on
    Postgres. Such callers clear the column on their own ORM object and use this
    instead.
    """
    _CARD_CACHE.pop(player_id, None)
    _GENERATED_FILE_ID_CACHE.pop(player_id, None)
    for key in tuple(_TEMPLATE_CARD_CACHE):
        if key[0] == player_id:
            _TEMPLATE_CARD_CACHE.pop(key, None)


def invalidate_card_cache(player_id=None):
    """Drop procedural and website-template cards after a player edit."""
    if player_id is None:
        _CARD_CACHE.clear()
        _TEMPLATE_CARD_CACHE.clear()
        _GENERATED_FILE_ID_CACHE.clear()
        _db_clear_all_gen_file_ids()
    else:
        _CARD_CACHE.pop(player_id, None)
        _GENERATED_FILE_ID_CACHE.pop(player_id, None)
        _db_set_gen_file_id(player_id, None)
        for key in tuple(_TEMPLATE_CARD_CACHE):
            if key[0] == player_id:
                _TEMPLATE_CARD_CACHE.pop(key, None)


def invalidate_template_card_cache(player_id=None):
    """Drop cached template cards after editing an image, font, or layout."""
    if player_id is None:
        _TEMPLATE_CARD_CACHE.clear()
        _GENERATED_FILE_ID_CACHE.clear()
        _db_clear_all_gen_file_ids()
    else:
        _GENERATED_FILE_ID_CACHE.pop(player_id, None)
        _db_set_gen_file_id(player_id, None)
        for key in tuple(_TEMPLATE_CARD_CACHE):
            if key[0] == player_id:
                _TEMPLATE_CARD_CACHE.pop(key, None)
