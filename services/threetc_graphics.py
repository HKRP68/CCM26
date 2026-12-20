"""Draw the combined innings and three-place podium directly from archived data."""

import io
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from services.threetc_scorecard import bat_line, bowl_line, overs, half_line

NAVY, PANEL, INK = "#081729", "#112941", "#F5F8F9"
MINT, SOFT, RULE = "#5CF1CA", "#B6CBDD", "#29405A"
MEDALS = ("#FFCE65", "#CFDDEC", "#EEA074")
WIDTH = 1200
FONTS = Path(__file__).resolve().parents[1] / "assets" / "fonts"


@lru_cache(maxsize=64)
def _font(size, bold):
    name = "Montserrat-ExtraBold" if bold else "BricolageGrotesque-Regular"
    try:
        return ImageFont.truetype(str(FONTS / (name + ".ttf")), size)
    except OSError:
        return ImageFont.load_default(size=size)


def _text(draw, x, y, text, size=32, colour=INK, *, bold=False, right=False, width=None):
    text = " ".join(str(text).split())
    font = _font(size, bold)
    if width and font.getlength(text) > width:
        while text and font.getlength(text + "…") > width:
            text = text[:-1]
        text += "…"
    draw.text((x, y), text, font=font, fill=colour, anchor="rm" if right else "lm")


def _canvas(data, height, label):
    img = Image.new("RGB", (WIDTH, height), NAVY)
    d = ImageDraw.Draw(img)
    d.rectangle((0, 0, WIDTH, 90), MINT)
    for x in (167, 193, 219):
        d.polygon([(x, 0), (x + 13, 0), (x - 30, 90), (x - 43, 90)], fill=NAVY)
    _text(d, 40, 45, "3TC", 44, NAVY, bold=True)
    if data.get("classic"):
        label = "CLASSIC   /   " + label
    _text(d, 254, 45, label, 33, NAVY, bold=True, width=614)
    _text(d, 1158, 45, f"CMU  /  #{data['match_id']}", 28, NAVY, right=True, bold=True)
    return img, d


def _summary(data):
    img, d = _canvas(data, 1080, "MATCH SUMMARY")
    category = "RANKED" if data.get("ranked") else "UNRANKED"
    _text(d, 42, 139, f"{category}   /   {data['league'] or 'Three-Team Cricket'}",
          32, bold=True, width=680)
    _text(d, 1158, 139, f"{data['overs']} overs each   /   {data['pitch']} pitch",
          29, SOFT, right=True, width=415)
    for i, team in enumerate(data["teams"]):
        y = 186 + i * 244
        place = team["place"]
        accent = MEDALS[place - 1]
        d.rounded_rectangle((36, y, 1164, y + 224), 17, fill=PANEL)
        d.rounded_rectangle((58, y + 22, 139, y + 103), 40, fill=accent)
        _text(d, 83, y + 61, place, 45, NAVY, bold=True)
        _text(d, 164, y + 44, team["name"], 44, bold=True, width=697)
        info = team.get("rating")
        _text(d, 165, y + 94, team.get("captain") or "Captain", 30, SOFT,
              width=350 if info else 645)
        if info:
            _text(d, 545, y + 94, f"Rating  {info['after']} ({info['delta']:+d})",
                  27, MINT, bold=True, width=320)
        _text(d, 1134, y + 54, f"{team['runs']}/{team['wickets']}", 69, accent,
              bold=True, right=True)
        if data.get("classic"):
            _text(d, 1134, y + 108, half_line(team), 25, SOFT, right=True, width=246)
        else:
            _text(d, 1134, y + 108, f"{team['overs']} overs", 28, SOFT, right=True)
        d.line((65, y + 139, 1135, y + 139), fill=RULE, width=2)
        for key, x, title, fmt in (("bat", 66, "BAT", bat_line), ("bowl", 619, "BOWL", bowl_line)):
            row = team[key]
            _text(d, x, y + 180, title, 23, MINT, bold=True)
            if row:
                _text(d, x + 94, y + 180, row["name"], 30, width=246)
                _text(d, x + 515, y + 180, fmt(row), 28, right=True, bold=True)
    # Reserve three lines for a result settled on wickets or balls used.
    words = data["result"].split()
    for i in range(3):
        if not words:
            break
        line = words.pop(0)
        while words and _font(30, True).getlength(line + " " + words[0]) < 1115:
            line += " " + words.pop(0)
        if i == 2 and words:
            line += "…"
        _text(d, 45, 944 + 43 * i, line, 30, MINT, bold=True, width=1115)
    return img


def _rate(value, balls):
    return f"{value / balls:.2f}" if balls else "–"


def _innings(data):
    groups = data["bowling"]
    rows = len(data["batting"]) + sum(len(g["rows"]) for g in groups)
    height = 436 + 63 * rows + 82 * len(groups)
    img, d = _canvas(data, height, f"INNINGS  {data['number']} / 3")
    _text(d, 42, 159, data["name"], 49, bold=True, width=758)
    _text(d, 1158, 157, f"{data['runs']}/{data['wickets']}", 72, MINT, right=True, bold=True)
    detail = f"{data['overs']} overs    /    Extras  {data['extras']}"
    if data.get("classic"):
        detail += "    /    " + half_line(data)
    _text(d, 44, 219, detail, 31, SOFT, width=792)
    _text(d, 1158, 219, "Run rate  " + _rate(data["runs"] * 6, data["balls"]),
          31, SOFT, right=True)

    def columns(y, values, header=False):
        for i, (x, value) in enumerate(zip((690, 785, 893, 996, 1154), values)):
            _text(d, x, y, value, 26 if header else 31, MINT if header else INK,
                  right=True, bold=header or i == 0)

    y = 294
    d.rectangle((0, y - 34, WIDTH, y + 33), fill=PANEL)
    _text(d, 44, y, "BATTING", 27, MINT, bold=True)
    columns(y, ("R", "B", "4s", "6s", "SR"), True)
    for row in data["batting"]:
        y += 63
        _text(d, 44, y, row["name"], 31, bold=True, width=280)
        _text(d, 338, y, row["dismissal"], 26, SOFT, width=258)
        columns(y, (row["runs"], row["balls"], row["fours"], row["sixes"],
                    _rate(row["runs"] * 100, row["balls"])))
        d.line((44, y + 31, 1156, y + 31), fill=RULE)
    for group in groups:
        y += 82
        d.rectangle((0, y - 34, WIDTH, y + 33), fill=PANEL)
        _text(d, 44, y, group["name"] + "  /  Bowling", 28, MINT, bold=True, width=535)
        columns(y, ("O", "M", "R", "W", "ECON"), True)
        for row in group["rows"]:
            y += 63
            _text(d, 44, y, row["name"], 31, bold=True, width=535)
            columns(y, (overs(row["balls"]), row["maidens"], row["runs"], row["wickets"],
                        _rate(row["runs"] * 6, row["balls"])))
            d.line((44, y + 31, 1156, y + 31), fill=RULE)
    wickets = "   ".join(f"{r}/{w}" for r, w, *_ in data["fow"])
    _text(d, 44, y + 83, "Fall of wickets    " + (wickets or "None"), 28, SOFT, width=1100)
    return img


def render(data):
    img = _summary(data) if "teams" in data else _innings(data)
    buf = io.BytesIO()
    img.save(buf, format="PNG", compress_level=3)
    return buf.getvalue()
