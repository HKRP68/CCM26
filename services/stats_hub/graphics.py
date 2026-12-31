"""Draws a board in the main bot's match graphics.

There are five looks. A tournament with its own special graphics gets those
(Spacial, Spacial Type 2, Captain Broadcast or Season 7, which
``services/s7/table.py`` paints); every other answer follows the
scorecard theme chosen on the website, Diwali and Christmas editions included.

Pillow only: the server this runs on has a fraction of a processor, so nothing
here starts a browser, and finished pictures are kept.
"""
from collections import OrderedDict
from dataclasses import dataclass
from functools import lru_cache
import hashlib
import io
import json
import logging
from pathlib import Path
import re
import threading
import time

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

from services import rich_message as R
from services.stats_hub import boards
from services.stats_hub.book import norm

logger = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[2]
FONTS = ROOT / "assets" / "fonts"
FACES = {"head": "ArchivoBlack-Regular.ttf", "body": "Montserrat-ExtraBold.ttf", "label": "BebasNeue-Regular.ttf"}
FALLBACK = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
W, EDGE, ROW, HEAD = 1280, 36, 88, 216
LINE = 44  # room for the line under the last team that goes through
DOT = dict(green=(46, 204, 113), red=(235, 64, 72), amber=(255, 200, 50), orange=(255, 145, 40),
           white=(235, 238, 245), grey=(120, 126, 140))
MEDAL = {"1": (255, 205, 74), "2": (206, 214, 226), "3": (222, 150, 92)}


@dataclass(frozen=True)
class Look:
    key: str
    ink: tuple          # the headline
    accent: tuple       # its last word, rules and headings
    pill: tuple
    pill_ink: tuple
    row: tuple          # two row colours, RGBA
    alt: tuple
    text: tuple
    muted: tuple
    value: tuple        # the ranked figure
    bar: tuple          # a section's heading band
    bar_ink: tuple
    edge: tuple
    cut: int = 0        # slanted corners


LOOKS = {
    "theme": Look("theme", (255, 255, 255), (220, 174, 91), (8, 22, 39, 205), (255, 255, 255), (255, 255, 255, 250),
                  (243, 246, 250, 250), (9, 27, 52), (82, 96, 116), (9, 27, 52), (10, 28, 48, 245), (252, 230, 183), (220, 174, 91)),
    "spacial": Look("spacial", (255, 255, 255), (255, 62, 88), (228, 178, 62, 255), (20, 14, 4), (9, 13, 24, 224),
                    (18, 24, 40, 224), (255, 255, 255), (174, 184, 204), (255, 214, 92), (150, 12, 40, 240), (255, 255, 255), (228, 178, 62), 22),
    "type2": Look("type2", (246, 248, 255), (40, 218, 254), (24, 214, 246, 255), (0, 26, 58), (40, 6, 24, 232),
                  (24, 8, 24, 232), (245, 247, 250), (196, 178, 192), (255, 225, 123), (108, 8, 46, 245), (255, 255, 255), (40, 218, 254), 26),
    "captain": Look("captain", (255, 255, 255), (163, 239, 54), (163, 239, 54, 255), (18, 12, 40), (30, 20, 62, 236),
                    (42, 29, 84, 236), (255, 255, 255), (186, 178, 218), (163, 239, 54), (111, 69, 245, 250), (255, 255, 255), (163, 239, 54), 14),
}


# ── Lettering ────────────────────────────────────────────────────────

@lru_cache(maxsize=256)
def _face(name, size):
    try:
        return ImageFont.truetype(str(FONTS / FACES[name]) if name in FACES else name, size)
    except OSError:
        return ImageFont.load_default(size=size)


@lru_cache(maxsize=4096)
def _has(name, char):
    face = _face(name, 40)
    return char.isspace() or bytes(face.getmask(char)) != bytes(face.getmask("\uffff"))


def _font(name, size, text):
    return _face(name, size) if all(_has(name, c) for c in set(text)) else _face(FALLBACK, round(size * .9))


def _fit(text, face, size, width, floor=.68):
    """Shrink a little, then cut: names here are typed by people."""
    font, least = _font(face, size, text), int(size * floor)
    while font.getlength(text) > width and size > least:
        size -= 1
        font = _font(face, size, text)
    if font.getlength(text) > width:
        while text and font.getlength(text + "…") > width:
            text = text[:-1]
        text = text.rstrip(" ·-(") + "…"
        font = _font(face, size, text)
    return text, font


def _write(d, x, y, text, size, fill, *, face="body", anchor="lm", width=9999, floor=.68):
    text, font = _fit(str(text), face, size, width, floor)
    d.text((x, y), text, font=font, fill=fill, anchor=anchor)
    return font.getlength(text)


def _slanted(image, x, y, words, size, width):
    """The headline: upright letters leaned over, its last word in the accent."""
    text = " ".join(w for w, _c in words)
    text, font = _fit(text, "head", size, width - 40, .5)
    left = ImageDraw.Draw(image)
    height, shear = font.size, .2
    layer = Image.new("RGBA", (int(font.getlength(text)) + height, round(height * 1.5)))
    d, cursor, taken = ImageDraw.Draw(layer), 4, 0
    for n, (word, colour) in enumerate(words):
        part = text[taken:taken + len(word) + 1]
        taken += len(word) + 1
        d.text((cursor + 4, layer.height // 2 + 5), part, font=font, fill=(0, 0, 0, 120) if sum(words[0][1]) > 300 else (255, 255, 255, 190), anchor="lm")
        # Themes put moons, lights and flags up here, so light letters get an edge.
        edge = dict(stroke_width=4, stroke_fill=(8, 12, 26, 255)) if sum(colour[:3]) > 300 else {}
        d.text((cursor, layer.height // 2), part, font=font, fill=colour, anchor="lm", **edge)
        cursor += font.getlength(part)
    lean = int(layer.height * shear)
    layer = layer.transform((layer.width + lean, layer.height), Image.Transform.AFFINE,
                            (1, shear, -lean, 0, 1, 0), Image.Resampling.BICUBIC)
    image.alpha_composite(layer, (int(x), max(0, int(y - layer.height / 2))))
    return left


# ── Shapes ───────────────────────────────────────────────────────────

@lru_cache(maxsize=32)
def _mask(width, height, radius, cut):
    """A smooth-edged panel: rounded, or with two corners sliced off."""
    n = 3
    mask = Image.new("L", (width * n, height * n))
    d = ImageDraw.Draw(mask)
    if cut:
        c, w, h = min(cut, height) * n, width * n - 1, height * n - 1
        d.polygon([(c, 0), (w, 0), (w, h - c), (w - c, h), (0, h), (0, c)], fill=255)
    else:
        d.rounded_rectangle((0, 0, width * n - 1, height * n - 1), radius * n, fill=255)
    return mask.resize((width, height), Image.Resampling.LANCZOS)


def _panel(image, box, colour, radius=10, cut=0):
    x0, y0, x1, y1 = map(round, box)
    if x1 <= x0 or y1 <= y0:
        return
    mask = _mask(x1 - x0, y1 - y0, radius, cut)
    alpha = colour[3] if len(colour) > 3 else 255
    if alpha < 255:
        mask = mask.point(lambda v: v * alpha // 255)
    image.paste(Image.new("RGBA", mask.size, (*colour[:3], 255)), (x0, y0), mask)


def _mix(a, b, t):
    return tuple(round(x + (y - x) * t) for x, y in zip(a[:3], b[:3]))


def _on(colour):
    return (12, 18, 32) if .299 * colour[0] + .587 * colour[1] + .114 * colour[2] > 160 else (255, 255, 255)


# ── Backgrounds ──────────────────────────────────────────────────────

def _cover(art, width, height):
    scale = max(width / art.width, height / art.height)
    art = art.resize((round(art.width * scale), round(art.height * scale)), Image.Resampling.BILINEAR)
    left = (art.width - width) // 2
    return art.crop((left, 0, left + width, height))


@lru_cache(maxsize=2)
def _type2_field(height):
    small = Image.new("RGB", (64, 64))
    stops = ((0, (0, 37, 83)), (.48, (7, 22, 43)), (1, (0, 85, 149)))
    for y in range(64):
        for x in range(64):
            t = (x + y) / 126
            a, b = (stops[0], stops[1]) if t < .48 else (stops[1], stops[2])
            small.putpixel((x, y), _mix(a[1], b[1], (t - a[0]) / (b[0] - a[0])))
    return small.resize((W, height), Image.Resampling.BICUBIC)


@lru_cache(maxsize=2)  # about 16 MB each
def _background(key, theme, height):
    image = Image.new("RGBA", (W, height), (7, 14, 28, 255))
    try:
        if key == "theme":
            from services.scorecard_themes import draw_theme_background
            draw_theme_background(image, theme, scale=W / 1675, footer_height=60, header_height=280)
        elif key == "spacial":
            # The original's stadium has a finished scorecard printed on it, so
            # the plain floodlit one stands in behind the crimson slashes.
            with Image.open(ROOT / "static" / "scorecard_themes" / "normal.webp") as art:
                art = ImageEnhance.Color(_cover(art.convert("RGB"), W, height)).enhance(.55)
            image.paste(ImageEnhance.Brightness(art).enhance(.5))
        elif key == "type2":
            image.paste(_type2_field(height))
        else:
            folder = ROOT / "assets" / "captain_broadcast" / "s6"
            with Image.open(folder / "stadium.webp") as art:
                image.paste(ImageEnhance.Brightness(_cover(art.convert("RGB"), W, height)).enhance(.45))
            image.alpha_composite(Image.new("RGBA", image.size, (26, 16, 60, 170)))
            with Image.open(folder / "pattern.webp") as art:
                band = _cover(art.convert("RGB"), W, HEAD - 14)
            image.paste(band, (0, 0), Image.linear_gradient("L").rotate(90).resize(band.size).point(lambda v: v * 200 // 255))
    except Exception:
        logger.warning("stats picture background unavailable for %s", key, exc_info=True)
    over = Image.new("RGBA", image.size)
    d = ImageDraw.Draw(over)
    if key == "spacial":
        for x, tone in ((880, (228, 22, 52, 170)), (1010, (150, 10, 34, 150)), (1180, (228, 22, 52, 110))):
            d.polygon([(x + 90, 0), (x + 140, 0), (x - 20, HEAD), (x - 70, HEAD)], fill=tone)
    elif key == "type2":
        d.polygon([(1120, 0), (W, 0), (W, 120), (1060, 190)], fill=(24, 214, 246, 70))
        d.polygon([(W - 90, height), (W, height - 260), (W, height)], fill=(0, 132, 254, 110))
        d.polygon([(0, height), (0, height - 200), (70, height)], fill=(24, 214, 246, 60))
    elif key == "captain":
        d.rectangle((0, 0, 9, height), fill=(111, 69, 245, 255))
        d.rectangle((0, HEAD - 14, W, HEAD - 9), fill=(163, 239, 54, 255))
    image.alpha_composite(over)
    return image


@lru_cache(maxsize=4)
def _badge(key, size):
    path = ROOT / "assets" / "logo.png"
    if key == "captain":
        path = ROOT / "assets" / "captain_broadcast" / "s6" / "mark.png"
    try:
        with Image.open(path) as art:
            art = art.convert("RGBA")
            box = art.getchannel("A").getbbox()
            art = art.crop(box) if box else art
            art.thumbnail((size, size), Image.Resampling.LANCZOS)
            return art
    except OSError:
        return None


# ── Who is on the board ──────────────────────────────────────────────

class Cast:
    """Crests, colours and faces for the names in one tournament's answers.

    An answer without a tournament (all seasons together) uses every one that
    is public, newest first, since a team keeps its name from season to season.
    """

    def __init__(self, session, tournament_id):
        from models import ChallengeTeam, Tournament, TournamentTeam
        from services.card_identity import team_colour
        from services.stats_hub import book as B, dbcache
        self.made = time.monotonic()
        tours = B.visible_query(session)
        if tournament_id:
            tours = tours.filter(Tournament.id == tournament_id)
        tours = tours.order_by(Tournament.id.desc()).limit(6).all()
        self.key, self.theme = _look_for(session, tours[0] if tournament_id and tours else None)
        self.tour = tours[0].name if tournament_id and tours else ""
        self.teams, self.logos, self.faces = {}, {}, {}
        from services import player_art
        drawn = player_art.index(session)
        self.credit = drawn.credit if drawn else ""
        every = session.query(TournamentTeam).filter(TournamentTeam.tournament_id.in_([t.id for t in tours])).order_by(TournamentTeam.id).all() if tours else []
        linked = [t.challenge_team_id for t in every if t.challenge_team_id]
        dbcache.keep(session, *tours, *every, *(session.query(ChallengeTeam).filter(ChallengeTeam.id.in_(linked)) if linked else ()))
        for tour in tours:
            for team in [t for t in every if t.tournament_id == tour.id]:
                entry = (team.id, team.name, team.short_name or B.short_name(team.name),
                         team_colour(session, tournament_team_id=team.id, tournament_id=tour.id, team_name=team.name))
                for name in {norm(team.name), norm(entry[2])}:
                    self.teams.setdefault(name, entry)
        if tournament_id and tours:
            for player in B.read(session, tours[0]).players.values():
                if player.get("face"):
                    self.faces.setdefault(norm(player["name"]), player["pid"])

        # The same names, colours and faces draw the same picture; a new crest shows within half an hour.
        self.mark = repr((self.teams, self.faces, drawn.mark, int(self.made // 1800)))

    def team(self, *texts):
        """The team these words are about, if they name one."""
        for text in texts:
            for part in re.split(r"\s+·\s+|\s+vs?\s+", text or ""):
                found = self.teams.get(norm(re.sub(r"^(vs|at)\s+|\s*(\*|\(.*\))+$", "", part.strip())))
                if found:
                    return found
        return None


def _look_for(session, tour):
    """A tournament's own design first, then the website's scorecard theme."""
    from services.captain_broadcast_branding import enabled
    from services.config_service import get_scorecard_theme
    from services.scorecard_theme_catalog import SPACIAL, SPACIAL_TYPE2, normalize_theme
    if tour is not None and tour.special_graphics_enabled:
        if enabled(tour):
            return "captain", None
        from services.s7.link import enabled as season7
        if season7(tour):
            return "s7", None
        if tour.special_graphics_type in (1, 2):
            return ("spacial", "type2")[tour.special_graphics_type - 1], None
    theme = normalize_theme(get_scorecard_theme(session))
    return {SPACIAL: "spacial", SPACIAL_TYPE2: "type2"}.get(theme, "theme"), theme


@lru_cache(maxsize=96)
def _round_art(data, size, square=False):
    art = Image.open(io.BytesIO(data)).convert("RGBA")
    art.thumbnail((size, size), Image.Resampling.LANCZOS)
    out = Image.new("RGBA", (size, size))
    out.alpha_composite(art, ((size - art.width) // 2, (size - art.height) // 2))
    if not square:
        out.putalpha(Image.composite(out.getchannel("A"), Image.new("L", out.size), _mask(size, size, size // 2, 0)))
    return out


# ── Painting ─────────────────────────────────────────────────────────

def _sentence(d, x, y, text, size, fill, width):
    """A line of context whose coloured circles are drawn, not written."""
    cursor = x
    for part in re.split("([" + "".join(boards.DOTS) + "])", text):
        if part in boards.DOTS:
            r = size * .36
            d.ellipse((cursor, y - r, cursor + 2 * r, y + r), fill=DOT[boards.DOTS[part]])
            cursor += 2 * r + 8
        elif part.strip():
            cursor += _write(d, cursor, y, part.strip(), size, fill, width=max(40, x + width - cursor)) + 12


def _logo(image, session, cast, team, box):
    """A crest, or the team's initials on its colour."""
    from services.stats_hub import media
    x, y, size = box
    art = None
    if team[0] not in cast.logos:
        try:
            found = media.team_logo(session, team[0])
        except media.Busy:
            found = None
        cast.logos[team[0]] = found[0] if isinstance(found, tuple) else found
    if cast.logos[team[0]]:
        art = _round_art(cast.logos[team[0]], size, True)
    if art is not None:
        image.alpha_composite(art, (x, y))
        return
    colour = _rgb(team[3])
    _panel(image, (x, y, x + size, y + size), colour, radius=size // 4)
    _write(ImageDraw.Draw(image), x + size / 2, y + size / 2, team[2][:4], round(size * .4), _on(colour), face="head", anchor="mm", width=size - 8)


def _portrait(session, player_id, team=None):
    from services.stats_hub import media
    try:
        found = media.face(session, player_id, team[0] if team else None) if player_id else None
    except media.Busy:
        found = None
    return found[0] if isinstance(found, tuple) else found


def _rgb(colour):
    if isinstance(colour, (tuple, list)):
        return tuple(colour[:3])
    from services.card_identity import hex_to_rgb
    return hex_to_rgb(colour, (90, 104, 128))


def _columns(section):
    """How wide each figure's column must be, dropping the last if they can't fit."""
    count = max((len(r.values) for r in section.rows), default=0)
    heads = list(section.heads) + [""] * (count - len(section.heads))
    for size in (36, 33, 30, 27):
        widths = []
        for n in range(count):
            big = size + 8 if n == section.key or section.key < 0 else size
            texts = [r.values[n] for r in section.rows if n < len(r.values)]
            widths.append(max([_font("body", big, t).getlength(t) for t in texts] + [_font("label", 28, heads[n]).getlength(heads[n].upper()), 34]) + 30)
        if sum(widths) <= 690:
            return widths, heads, size
    while sum(widths) > 690:
        widths.pop()
    return widths, heads, size


def _height(section):
    line = LINE if section.through else 0
    top = line + 62 if section.title or any(section.heads) else line
    if section.kind == "tiles":
        return top + -(-len(section.rows) // boards.across(section)) * 132 + 18
    return top + len(section.rows) * _row_height(section) + (44 if section.more else 0) + 18


def _row_height(section):
    """Taller rows when the line under a name needs two lines."""
    return ROW + 30 if any(len(r.sub) > 58 for r in section.rows) else ROW


def _two_lines(text, face, size, width):
    """Break after a dot, so a figure is never split from its label."""
    font = _font(face, size, text)
    if font.getlength(text) <= width:
        return [text]
    parts, first = text.split(" · "), ""
    while len(parts) > 1 and font.getlength(" · ".join(filter(None, (first, parts[0])))) <= width:
        first = " · ".join(filter(None, (first, parts.pop(0))))
    return [first, " · ".join(parts)] if first else [text]


def _line(d, y, through, look):
    """The dashes under the last team that goes through."""
    words, font = f"TOP {through} QUALIFY", _font("label", 30, "TOP")
    half, ink = font.getlength(words) / 2 + 24, look.muted if look.key != "theme" else (226, 232, 242)
    for x in range(EDGE + 6, W - EDGE - 20, 34):
        if x + 20 < W / 2 - half or x > W / 2 + half:
            d.rectangle((x, y - 2, x + 20, y + 2), fill=look.edge)
    _write(d, W / 2, y + 1, words, 30, ink, face="label", anchor="mm")


def _paint_section(image, session, cast, look, section, y):
    d = ImageDraw.Draw(image)
    left, right = EDGE, W - EDGE
    if section.title or any(section.heads):
        _panel(image, (left, y, right, y + 54), look.bar, radius=8, cut=look.cut and 14)
        d.rectangle((left, y + 50, right, y + 54), fill=look.edge)
    if section.kind == "tiles":
        if section.title:
            _write(d, left + 24, y + 26, section.title.upper(), 34, look.bar_ink, face="label", width=1100)
            y += 62
        across, gap, count = boards.across(section), 10, len(section.rows)
        for n, (label, value, note) in enumerate(section.rows):
            shown = min(across, count - n // across * across)  # a short last row fills the width
            size = (right - left - gap * (shown - 1)) / shown
            x, top = left + (n % across) * (size + gap), y + n // across * 132
            _panel(image, (x, top, x + size, top + 122), look.row, radius=12, cut=look.cut and 14)
            d.rectangle((x + 18, top + 16, x + 24, top + 42), fill=look.edge)
            _write(d, x + 36, top + 30, label.upper(), 30, look.muted, face="label", width=size - 50)
            if note:
                _write(d, x + 18, top + 72, value, 42, look.value, face="head", width=size - 34)
                _write(d, x + 18, top + 104, note, 22, look.muted, width=size - 34)
            else:
                _write(d, x + 18, top + 82, value, 50, look.value, face="head", width=size - 34, floor=.55)
        return
    widths, heads, size = _columns(section)
    edges, x = [], right - 24
    for width in reversed(widths):
        edges.insert(0, x)
        x -= width
    if section.title or any(heads):
        if section.title:
            _write(d, left + 24, y + 26, section.title.upper(), 34, look.bar_ink, face="label", width=x - left - 40)
        for n, edge in enumerate(edges):
            _write(d, edge, y + 27, heads[n].upper(), 28, look.bar_ink, face="label", anchor="rm")
        y += 62
    ranked, tall = any(r.rank for r in section.rows), _row_height(section)
    first, few = section.rows[0].values, len(section.rows) <= 7
    # Gold, silver and bronze are for a ranking, not for a numbered list.
    medals = bool(first) and bool(re.match(r"[+-]?\d", first[section.key]))
    start = y
    for n, row in enumerate(section.rows):
        y = start + (LINE if section.through and n >= section.through else 0)
        if section.through and n == section.through:
            _line(d, start + n * tall - 6 + LINE / 2 + 3, section.through, look)
        top, bottom, middle = y + n * tall, y + (n + 1) * tall - 6, y + n * tall + (tall - 6) // 2
        team = cast.team(row.name, row.sub)
        base = look.alt if n % 2 else look.row
        if medals and row.rank == "1":
            base = (*_mix(base, look.edge, .2), base[3])
        _panel(image, (left, top, right, bottom), base, radius=8, cut=look.cut and 12)
        d.rectangle((left, top + (12 if look.cut else 6), left + 7, bottom - 6), fill=_rgb(team[3]) if team else look.edge)
        x0 = left + 24
        if ranked:
            place = row.rank or "–"
            if medals and place in MEDAL:
                d.ellipse((x0, middle - 26, x0 + 52, middle + 26), fill=MEDAL[place])
                _write(d, x0 + 26, middle, place, 32, (24, 20, 12), face="head", anchor="mm")
            else:
                _write(d, x0 + 26, middle, place, 30, look.muted, face="head", anchor="mm", width=66)
            x0 += 74
        sides = [cast.team(part) for part in re.split(r"\s+vs?\s+", row.name)] if re.search(r"\S\s+vs?\s", row.name) else [team]
        person = cast.faces.get(norm(row.name)) if few else None
        portrait = _portrait(session, person, team)
        if portrait:
            _panel(image, (x0, middle - 32, x0 + 64, middle + 32), _mix(_rgb(team[3]), (10, 16, 30), .3) if team else (30, 44, 68), radius=32)
            image.alpha_composite(_round_art(portrait, 64), (x0, middle - 32))
            x0, sides = x0 + 78, []
        for side in filter(None, sides):
            _logo(image, session, cast, side, (x0, middle - 31, 62))
            x0 += 70
        x0 += 8 if any(sides) else 0
        room = x - x0 - 6
        under = [] if not row.sub else _two_lines(row.sub, "body", 25, room) if tall > ROW else [row.sub]
        name = team[1] if team and row.name == team[2] else row.name
        _write(d, x0, middle - 17 * len(under), name, 38, look.text, width=room)
        for m, line in enumerate(under):
            _write(d, x0, middle + 22 - 17 * (len(under) - 1) + 31 * m, line, 25, look.muted, width=room, floor=.84)
        for k, edge in enumerate(edges):
            if k < len(row.values) and row.values[k]:
                key = k == section.key or section.key < 0
                _write(d, edge, middle, row.values[k], size + (8 if key else 0), look.value if key else look.text, anchor="rm")
    if section.more:
        _write(d, W / 2, y + len(section.rows) * tall + 18, f"+{section.more} more in the text below", 26, look.muted if look.key != "theme" else (226, 232, 242), anchor="mm")


def paint(session, board, cast):
    """The finished picture as JPEG bytes."""
    if cast.key == "s7":
        from services.s7.table import paint as season7
        return season7(session, board, cast)
    look = LOOKS[cast.key]
    if look.key == "theme":
        from dataclasses import replace
        from services.scorecard_theme_catalog import theme_definition
        own = theme_definition(cast.theme)
        look = replace(look, ink=own.ink, accent=own.accent, edge=own.accent, bar=(*own.band[0], 245), bar_ink=own.pale)
    context = 46 * len(board.context)
    height = HEAD + context + (14 if context else 0) + sum(_height(s) for s in board.sections) + 58
    image = _background(look.key, cast.theme, height).copy()
    badge, x = _badge(look.key, 150), 44
    if badge is not None:
        image.alpha_composite(badge, (x, 28 + (150 - badge.height) // 2))
        x += badge.width + 26
    right = W - EDGE
    team = cast.team(board.title, board.subtitle) if len(board.title) < 60 else None
    lead = next((r.name for s in board.sections[:1] for r in s.rows if s.kind == "rows" and r.rank == "1"), "")
    face = cast.faces.get(norm(board.title)) or cast.faces.get(norm(lead))
    ring = team or cast.team(*(r.sub for s in board.sections[:1] if s.kind == "rows" for r in s.rows[:1]))
    portrait = _portrait(session, face, ring)
    if portrait:
        art = _round_art(portrait, 176)
        _panel(image, (right - 190, 10, right, 200), look.edge, radius=95)
        _panel(image, (right - 185, 15, right - 5, 195), _mix(_rgb(ring[3]), (10, 16, 30), .35) if ring else (24, 36, 58), radius=90)
        image.alpha_composite(art, (right - 183, 17))
        right -= 210
    elif team:
        _logo(image, session, cast, team, (right - 160, 26, 156))
        right -= 180
    words = board.title.upper().split()
    split = max(1, len(words) - 1) if len(words) > 1 else 0
    painted = [(w, look.ink if n < split else look.accent) for n, w in enumerate(words)]
    _slanted(image, x - 6, 82, painted, 82, right - x)
    d = ImageDraw.Draw(image)
    if board.subtitle:
        text, font = _fit(board.subtitle.upper(), "label", 36, right - x - 60)
        wide = font.getlength(text) + 52
        _panel(image, (x, 138, x + wide, 190), look.pill, radius=26, cut=look.cut and 16)
        if look.key == "theme":
            d.rounded_rectangle((x, 138, x + wide, 190), 26, outline=look.edge, width=2)
        d.text((x + 26, 165), text, font=font, fill=look.pill_ink, anchor="lm")
    y = HEAD
    if board.context:
        _panel(image, (EDGE, y, W - EDGE, y + context), (*look.bar[:3], 215), radius=10, cut=look.cut and 14)
        for line in board.context:
            _sentence(d, EDGE + 24, y + 24, line, 29, look.bar_ink, W - 2 * EDGE - 48)
            y += 46
        y += 14
    for section in board.sections:
        _paint_section(image, session, cast, look, section, y)
        y += _height(section)
    _panel(image, (0, height - 46, W, height), (6, 10, 20, 215), radius=0)
    _write(d, EDGE, height - 22, "CRICMASTER ULTRA  ·  STATS HQ", 28, look.accent, face="label")
    out = io.BytesIO()
    image.convert("RGB").save(out, "JPEG", quality=88)
    return out.getvalue()


# ── Keeping what was drawn ───────────────────────────────────────────

_casts, _done, _lock = OrderedDict(), OrderedDict(), threading.Lock()
CAST_SECONDS, KEPT = 300, 48


def clear():
    with _lock:
        _casts.clear()
        _done.clear()


def forget_artwork():
    """The parts pictures are put together from. They are drawn again when needed."""
    for part in (_mask, _type2_field, _background, _round_art):
        part.cache_clear()
    clear()


def _cast(session, tournament_id):
    found = _casts.get(tournament_id)
    if found is None or time.monotonic() - found.made > CAST_SECONDS:
        found = _casts[tournament_id] = Cast(session, tournament_id)
        while len(_casts) > 12:
            _casts.popitem(last=False)
    return found


def _standings(session, tournament_id, board, cast):
    """On a points table: where the line runs, and the last match it counts."""
    tables = [s for s in board.sections if s.kind == "rows" and "PTS" in s.heads and all(cast.team(r.name) for r in s.rows)]
    if not tournament_id or not tables:
        return
    from models import Tournament, TournamentMatch as M
    from services import qualification, tournament_service as TS
    from services.stats_hub.book import LEAGUE_STAGES
    tour = session.get(Tournament, int(tournament_id))
    if tour is None:
        return
    try:
        spots = qualification.spots_for(tour)
    except ValueError:                  # a setting nobody can read draws no line
        spots = 0
    # So many from each group can't be shown on one table of all of them.
    if str(tour.knockout_type or "").startswith("groups") and not TS.uses_separate_group_tables(tour):
        spots = 0
    for section in tables:
        section.through = spots if 0 < spots < len(section.rows) else 0
    played = session.query(M).filter(M.tournament_id == tour.id, M.status == "completed", M.stage.in_(LEAGUE_STAGES))
    last = played.order_by(M.completed_at.desc(), M.id.desc()).first()
    if last is not None:
        board.match = str(last.match_no or played.count())
        if cast.key != "s7":
            board.subtitle = " · ".join(filter(None, (board.subtitle, f"After Match {board.match}")))


def picture(session, blocks, tournament_id=None):
    """JPEG bytes for these blocks, or ``None`` when they hold no figures."""
    board = boards.read(blocks)
    if board is None:
        return None
    # One at a time: two at once on a small server only makes both late.
    with _lock:
        cast = _cast(session, tournament_id)
        if cast.key == "s7":
            board = boards.read(blocks, table_rows=16)  # the season has 15 teams
        _standings(session, tournament_id, board, cast)
        key = hashlib.sha256(json.dumps([repr(board), tournament_id, cast.key, cast.theme, cast.mark]).encode()).hexdigest()
        if key not in _done:
            _done[key] = paint(session, board, cast)
            while len(_done) > KEPT:
                _done.popitem(last=False)
        _done.move_to_end(key)
        return _done[key]


def fold(blocks):
    """The answer under its picture: the same words and figures, behind a tap."""
    kept = [b for b in blocks if b.get("type") in ("buttons", "footer", "details")]
    text = [b for b in blocks if b.get("type") not in ("buttons", "footer", "details", "photo")]
    return ([R.details("Show as text", text)] if text else []) + kept


def for_message(blocks, tournament_id, drawn=None):
    """``(picture, blocks to send under it)`` for the bot, or ``None``.

    ``drawn`` is what to paint when that differs from what is written.
    """
    from database import get_session
    if any(b.get("type") == "photo" for b in blocks):
        return None
    session = get_session()
    try:
        drawn = picture(session, drawn or blocks, tournament_id)
    finally:
        session.rollback()
        session.close()
    return (drawn, fold(blocks)) if drawn else None
