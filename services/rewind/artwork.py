"""Render a portable 4:5 keepsake from a captain's own completed chapters."""
from io import BytesIO
from math import cos, pi, sin
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from services.rewind.game import RuleError

FONTS = Path(__file__).resolve().parents[2] / "assets" / "fonts"
DISPLAY = "Anton-Regular.ttf"
BODY = "BricolageGrotesque-Regular.ttf"
BOLD = "Montserrat-ExtraBold.ttf"


def _star(draw, x, y, radius, colour):
    points = []
    for i in range(8):
        r = radius if i % 2 == 0 else radius * .26
        points.append((x + cos(i * pi / 4) * r, y + sin(i * pi / 4) * r))
    draw.polygon(points, fill=colour)


def _ball(d, x, y, r, legacy):
    """Tilted double seam and punched stitches on a two-tone cricket ball."""
    dark, light = ("#B47425", "#FFDF84") if legacy else ("#AF1235", "#FF4648")
    d.ellipse((x - r, y - r, x + r, y + r), fill=dark)
    arc = [(x + r * cos(i * pi / 180), y + r * sin(i * pi / 180)) for i in range(140, 321)]
    d.polygon(arc, fill=light)
    for offset in (-28, -18, -8, 8, 18, 28):
        for step in range(-r, r, 18):
            def point(t):
                return x + t * .766 + offset * .643, y - t * .643 + offset * .766
            if (abs(step) + 10) ** 2 + offset ** 2 < (r - 3) ** 2:
                d.line([point(step), point(step + 11)], fill="#FFF2CD", width=4)
    d.arc((x - r + 10, y - r + 10, x + r - 10, y + r - 10),
          189, 271, fill="#FFF2CD", width=4)


def render(stats, legacy=False):
    if legacy and stats["days"] != 10:
        raise RuleError("Complete all ten memories to unlock your Legacy card.")
    bg, line, mint, light = (("#171531", "#413758", "#FFDB7C", "#FFF4D9") if legacy
                             else ("#052C30", "#185054", "#86F2BB", "#FCF5D9"))
    img = Image.new("RGB", (1080, 1350), bg)
    d = ImageDraw.Draw(img)

    def label(x, y, value, size, face=BODY, colour=light, limit=940, anchor="lt"):
        text = str(value)
        font_path = str(FONTS / face)
        if not text.isascii() and any(ord(c) > 0x024F for c in text):
            path = Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")
            if path.exists():
                font_path = str(path)
        font = ImageFont.truetype(font_path, size)
        if d.textlength(text, font=font) > limit:
            font = font.font_variant(size=max(23, int(size * limit / d.textlength(text, font=font))))
        if d.textlength(text, font=font) > limit:
            while len(text) > 1 and d.textlength(text + "…", font=font) > limit:
                text = text[:-1]
            text += "…"
        d.text((x, y), text, fill=colour, font=font, anchor=anchor)

    # Pitch markings and a ball under floodlights.
    for radius in range(170, 680, 32):
        d.arc((825 - radius, 266 - radius, 825 + radius, 266 + radius),
              182, 386, fill=line, width=3)
    d.rectangle((0, 0, 1080, 108), fill=bg)
    d.line((66, 104, 1014, 104), fill=line, width=3)
    label(65, 43, "CMU   /   REWIND", 33, BOLD, mint)
    label(1012, 45, "22 — 31   DEC   2026", 28, BOLD, light, anchor="rt")
    label(62, 150, "LEGACY" if legacy else "WRAPPED", 146, DISPLAY, light, 555)
    label(68, 332, "2026", 120, DISPLAY, mint)
    _ball(d, 828, 282, 144, legacy)
    for x, y, radius in [(629, 322, 20), (655, 150, 12), (981, 416, 19), (1006, 166, 9)]:
        _star(d, x, y, radius, mint)
    d.rectangle((0, 487, 1080, 674), fill=mint)
    label(67, 521, stats["name"], 75, BOLD, bg, 940)
    label(71, 610, stats["title"].upper(), 32, BOLD, bg)
    for i, (name, value) in enumerate([("RUNS", stats["runs"]), ("SIXES", stats["sixes"]),
                                       ("WINS", stats["wins"]), ("LAST-BALL WINS", stats["last_ball"])]):
        x = 70 + 237 * i
        label(x, 728, value, 90, DISPLAY, light, 200)
        label(x, 849, name, 25, BOLD, mint, 232)
    d.line((66, 913, 1014, 913), fill=line, width=3)
    for j, (name, value) in enumerate([("Leading batter", stats["mvp"]), ("Biggest rival", stats["rival"]),
                                       ("Opening score", stats["opening"] if stats["opening"] is not None else "—"),
                                       ("Final chase", stats["final"])]):
        y = 955 + j * 62
        label(68, y, name, 33, BODY, light)
        label(1010, y, value, 34, BOLD, mint, 665, anchor="rt")
    for idx in range(10):
        x = 69 + idx * 95
        d.rectangle((x, 1222, x + 84, 1233), fill=mint if idx < stats["days"] else line)
    label(68, 1272, f'{stats["days"]} / 10   MEMORIES', 28, BOLD, mint)
    label(1013, 1272, "LEGACY EDITION" if legacy else "ONE LAST CHASE", 28, BOLD, light, anchor="rt")
    out = BytesIO()
    img.save(out, format="PNG", optimize=False)
    out.name = "CMU_Legacy_2026.png" if legacy else "CMU_Wrapped_2026.png"
    out.seek(0)
    return out


def tree(stats):
    """A stable place for each new light. Large communities add a golden halo."""
    from random import Random

    count = stats["lights"]
    img = Image.new("RGB", (1080, 1080), "#052C30")
    d = ImageDraw.Draw(img)
    rng = Random(2026)
    for _ in range(120):
        x, y = rng.randrange(1080), rng.randrange(150, 865)
        _star(d, x, y, rng.randint(2, 8), "#396064")
    d.text((540, 56), "CMU   /   THE COMMUNITY TREE", font=ImageFont.truetype(
        str(FONTS / BOLD), 40), fill="#FCF5D9", anchor="mt")
    # Tiered evergreen and a cricket-ball bauble under the branches.
    d.rectangle((523, 780, 557, 839), fill="#FFDC90")
    for top, y, width, colour in [(505, 790, 375, "#07534C"), (325, 620, 288, "#087362"),
                                  (143, 437, 192, "#119574")]:
        d.polygon([(540, top), (540 - width, y), (540 + width, y)], fill=colour)
    _star(d, 540, 170, 61, "#FFDC90")
    _ball(d, 540, 821, 42, False)
    points = []
    for i in range(32):
        y = 234 + i * 17
        top, slope = (143, .6) if y < 438 else (325, .89) if y < 621 else (505, 1.21)
        width = (y - top) * slope
        for x in range(540 - int(width), 541 + int(width), 17):
            points.append((x, y))
    rng.shuffle(points)
    for i, (x, y) in enumerate(points[:count]):
        r = 7 if i < 80 else 4
        colour = ("#FFDC90", "#FFF6E2", "#99F5C4", "#FF6F64")[i % 4]
        if i % 8 == 0:
            _star(d, x, y, r * 2, colour)
        else:
            d.ellipse((x - r, y - r, x + r, y + r), fill=colour)
    if count > len(points):
        d.rounded_rectangle((24, 24, 1056, 1056), 36, outline="#FFDC90", width=5)
    d.text((540, 895), f"{count:,} LIGHTS", font=ImageFont.truetype(
        str(FONTS / DISPLAY), 81), fill="#FCF5D9", anchor="mt")
    d.text((540, 1000), f'{stats["captains"]:,} CAPTAINS   /   REWIND 2026',
           font=ImageFont.truetype(str(FONTS / BOLD), 28), fill="#86F2BB", anchor="mt")
    out = BytesIO()
    img.save(out, format="PNG")
    out.name = "CMU_Tree_2026.png"
    out.seek(0)
    return out
