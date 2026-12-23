"""The 3TC innings card and podium, drawn directly from archived data.

Lit like the live 3TC board (``services/threetc_theme.py``). Everything comes
from the stored payload, so ``/lastscorecard`` can redraw it. Payloads archived
before sides had colours, second-best players or boundary counts still draw,
without those.
"""

import io
import re

from services import threetc_theme as A
from services.ispl_card_image import _latin
from services.threetc_scorecard import bat_line, bowl_line, overs

MEDALS = (A.GOLD, (206, 214, 228), (232, 150, 96))


def _paint(row, index=0):
    try:
        return A.rgb(row["color"])
    except (KeyError, TypeError, ValueError):
        return A.rgb(A.DEFAULT_LIGHTS[int(row.get("idx", index)) % 3])


def _name(row, index=0):
    return _latin(row.get("name"), f"Team {int(row.get('idx', index)) + 1}")


def _short(value):
    return str(value or 0).removesuffix(".0")


def _rate(value, balls):
    return f"{value / balls:.2f}" if balls else "–"


# ── The podium ───────────────────────────────────────────────────────────

def headline(data):
    """``(who, how)`` for the top of the poster."""
    teams = data["teams"]
    top = [i for i, team in enumerate(teams) if team["place"] == 1]
    if len(top) == 3:
        return "ALL SQUARE", "Gold for all three"
    if len(top) == 2:
        return "TIED AT THE TOP", " and ".join(_name(teams[i], i) for i in top)
    first, second = teams[0], teams[1]
    gap = first["runs"] - second["runs"]
    if gap > 0:
        how = f"Won by {gap} run{'' if gap == 1 else 's'}"
    elif data.get("shootouts"):
        how = "Won in the Super Over"
    elif first["wickets"] != second["wickets"]:
        how = "Won on fewer wickets lost"
    else:
        how = "Won on fewer balls used"
    return _name(first).upper(), how


def _draw_podium(art, data, paints, top):
    """Second, first, third, each on a lit column as high as its place."""
    floor = top + 700
    for column, index in enumerate((1, 0, 2)):
        team, paint = data["teams"][index], paints[index]
        middle, medal = 234 + column * 406, MEDALS[team["place"] - 1]
        height = {1: 226, 2: 164, 3: 112}[team["place"]]
        head = floor - height
        art.beam(middle, 0, floor, 380, paint, 1.15 if team["place"] == 1 else .7)
        art.glow(middle - 190, head, middle + 190, floor, paint, .4 if team["place"] == 1 else .2)
        art.panel(middle - 190, head, middle + 190, floor, paint, lit=team["place"] == 1)
        art.draw.rectangle((middle - 164, head - 5, middle + 190, head + 7), fill=medal)
        art.write(middle, head + height / 2 + 6, team["place"], "display", int(height * .62), medal, anchor="mm")
        base = head - (112 if data.get("classic") else 74)
        lines, size = A.two_lines(_name(team, index).upper(), "display", 42, 372)
        art.names(middle, base - 158 - (len(lines) - 1) * int(size * 1.16), _name(team, index).upper(), 42, 372)
        art.led(middle, base - 70, f"{team['runs']}/{team['wickets']}", paint, 330)
        art.write(middle, base + 40, f"{_short(team['overs'])} overs", "bold", 28, A.SOFT, anchor="ms")
        if data.get("classic"):
            art.write(middle, base + 80, f"{team['half_runs']}/{team['half_wickets']} at half-time",
                      "text", 28, A.SOFT, anchor="ms", width=370)
    return floor


def _draw_side(art, team, index, paint, top):
    """One side's captain, rating, boundaries and best two of each."""
    art.panel(40, top, 1240, top + 238, paint, lit=team["place"] == 1)
    said = art.write(80, top + 66, _name(team, index).upper(), "display", 42, paint, width=600)
    captain = _latin(str(team.get("captain") or "").lstrip("@"))
    info = team.get("rating")
    room = art.write(1204, top + 64, f"Rating {info['after']} ({info['delta']:+d})", "bold", 28,
                     A.LIME if info["delta"] > 0 else A.SOFT, anchor="rs") if info else 0
    hits = f"{team['fours']} fours, {team['sixes']} sixes" if "fours" in team else ""
    left, spare = 80 + said + 28, 1204 - room - 136 - said
    line = "  ·  ".join(part for part in (captain, hits) if part)
    if A.font("text", 30).getlength(line) > spare:
        line = captain or hits
    if line:
        art.write(left, top + 64, line, "text", 30, A.SOFT, width=spare)
    for key, single, left, edge, figures in (("bats", "bat", 80, 616, bat_line),
                                             ("bowls", "bowl", 672, 1204, bowl_line)):
        rows = team.get(key) or ([team[single]] if team.get(single) else [])
        if not rows:
            art.write(left, top + 140, "Did not bat" if key == "bats" else "Did not bowl", "text", 34, A.DIM)
        for step, row in enumerate(rows[:2]):
            y = top + 138 + step * 62
            figure, _, detail = figures(row).partition(" ")
            art.write(left, y, _latin(row["name"], "Player"), "text", 38, A.WHITE if step == 0 else A.SOFT, width=310)
            art.write(edge - 92, y + 2, figure, "display", 40, A.WHITE, anchor="rs")
            art.write(edge, y, detail.replace(".0)", ")") if key == "bowls" else detail,
                      "text", 32, A.DIM, anchor="rs")
    art.draw.line((644, top + 104, 644, top + 210), fill=A.EDGE, width=3)


def _shootout_line(data):
    """The last gold Super Over in words, or ``""``."""
    if not data.get("shootouts"):
        return ""
    names = {team.get("idx"): _name(team, i) for i, team in enumerate(data["teams"])}
    return "Super Over:  " + ",  ".join(
        f"{names.get(row['idx'], '')} {row['runs']}/{row['wickets']}".strip() for row in data["shootouts"][-1])


def _summary(data):
    paints = [_paint(team, i) for i, team in enumerate(data["teams"])]
    extra = _shootout_line(data)
    winner = sum(team["place"] == 1 for team in data["teams"]) == 1
    art = A.Arena(1948 + (64 if extra else 0), paints, focus=paints[0] if winner else A.GOLD)
    art.header("3TC Classic" if data.get("classic") else "3-Team Cricket", f"Match {data['match_id']}")
    floor = _draw_podium(art, data, paints, 340)
    who, how = headline(data)
    art.write(640, 238, who, "display", 104, A.WHITE, anchor="ms", width=1180)
    art.pill(640, 296, how, paints[0] if winner else A.GOLD, size=38)
    top = floor + 28
    for index, team in enumerate(data["teams"]):
        _draw_side(art, team, index, paints[index], top)
        top += 254
    if extra:
        art.write(640, top + 42, extra, "bold", 32, A.GOLD, anchor="ms", width=1160)
        top += 64
    where = [_latin(data.get("league")), f"{data['overs']} overs a side",
             f"{_latin(data.get('pitch'), 'Hard')} pitch", "Ranked" if data.get("ranked") else "Unranked"]
    art.write(640, top + 58, "   ·   ".join(part for part in where if part), "text", 34, A.SOFT,
              anchor="ms", width=1160)
    return art.finish()


# ── The innings card ─────────────────────────────────────────────────────

_STOPS = (800, 900, 990, 1080, 1204)
_ROW = 60


def _table(art, top, paint, title, heads, rows, strong):
    """A glass table. ``rows`` are ``(name, note, values, highlight)``."""
    bottom = top + 92 + _ROW * len(rows) + 14
    art.panel(40, top, 1240, bottom, paint)
    art.write(80, top + 60, title, "display", 34, paint, width=600)
    for at, head in zip(_STOPS, heads):
        art.write(at, top + 58, head, "bold", 26, A.DIM, anchor="rs")
    for step, (name, note, values, highlight) in enumerate(rows):
        y = top + 126 + step * _ROW
        if step % 2 == 0:
            art.draw.rectangle((50, y - 42, 1226, y + 16), fill=A.mix(A.GLASS, paint, .13))
        if highlight:
            art.triangle(64, y - 14, 10, paint)
        art.write(84, y, name, "text", 36, A.WHITE, width=300 if note else 560)
        if note:
            art.write(398, y, note, "text", 28, A.SOFT if note == "not out" else A.DIM, width=300)
        for index, (at, value) in enumerate(zip(_STOPS, values)):
            main = index == strong
            art.write(at, y + 2 * main, value, "display" if main else "text", 38 if main else 34,
                      A.WHITE if main else A.SOFT, anchor="rs")
    return bottom + 18


def _innings(data):
    paint, groups = _paint(data), data["bowling"]
    chips = _chips(data["fow"])
    rows = len(data["batting"]) + sum(len(g["rows"]) for g in groups)
    height = 412 + 124 * (1 + len(groups)) + _ROW * rows + 76 + 70 * len(chips) + 24
    art = A.Arena(height, [paint, *(_paint(g, i) for i, g in enumerate(groups))], focus=paint)
    art.header("3TC Classic" if data.get("classic") else f"Innings {data['number']} of 3",
               f"Match {data['match_id']}")
    art.panel(40, 136, 1240, 392, paint, lit=True)
    lines, size = A.two_lines(_name(data).upper(), "display", 68, 660)
    art.names(80, 236 if len(lines) == 1 else 206, _name(data).upper(), 68, 660, anchor="ls")
    art.led(1010, 232, f"{data['runs']}/{data['wickets']}", paint, 390, tall=136)
    detail = [f"{_short(data['overs'])} overs", f"Run rate {_rate(data['runs'] * 6, data['balls'])}",
              f"Extras {data['extras']}"]
    if data.get("classic"):
        detail.append(f"{data['half_runs']}/{data['half_wickets']} at half-time")
    art.write(80, 356, "   ·   ".join(detail), "bold", 30, A.WHITE, width=1120)

    best = max((row["runs"] for row in data["batting"]), default=0)
    top = _table(art, 412, paint, "BATTING", ("R", "B", "4s", "6s", "SR"), [
        (_latin(row["name"], "Batter"), _dismissal(row["dismissal"], 300),
         (f"{row['runs']}{'*' if row['dismissal'] == 'not out' else ''}", row["balls"], row["fours"], row["sixes"],
          f"{row['runs'] * 100 / row['balls']:.0f}" if row["balls"] else "–"), best and row["runs"] == best)
        for row in data["batting"]], 0)
    for index, group in enumerate(groups):
        most = max((row["wickets"] for row in group["rows"]), default=0)
        top = _table(art, top, _paint(group, index), f"{_name(group, index).upper()} BOWLING",
                     ("O", "M", "R", "W", "Econ"), [
            (_latin(row["name"], "Bowler"), "", (_short(overs(row["balls"])), row["maidens"], row["runs"],
             row["wickets"], _rate(row["runs"] * 6, row["balls"])), most and row["wickets"] == most)
            for row in group["rows"]], 3)
    art.write(48, top + 44, "Fall of wickets", "bold", 30, A.SOFT)
    if not chips:
        art.write(340, top + 44, "None", "text", 32, A.DIM)
    for step, line in enumerate(chips):
        x = 70
        for text in line:
            wide = A.font("display", 28).getlength(text) + 44
            y = top + 96 + step * 70
            art.draw.polygon([(x - 18, y - 26), (x + wide - 34, y - 26), (x + wide - 46, y + 26), (x - 30, y + 26)],
                             fill=A.mix(A.GLASS, paint, .3))
            art.write(x + wide / 2 - 32, y + 1, text, "display", 28, A.WHITE, anchor="mm")
            x += wide
    return art.finish()


def _dismissal(text, width):
    """How a batter got out, with first names cut to initials if it is long."""
    text = _latin(text, "out")
    if A.font("text", 28).getlength(text) <= width:
        return text
    parts = re.split(r"(\bc & b |\blbw b |\bst |\bc | b |^b |[()])", text)
    for index in range(2, len(parts), 2):       # odd parts are the words between names
        words = parts[index].split()
        if len(words) > 1:
            parts[index] = " ".join([words[0][0], *words[1:]])
    return "".join(parts)


def _chips(fow):
    """The fall of wickets, broken into lines that fit the card."""
    lines, used = [], 0
    for runs, wicket, *_ in fow or ():
        text = f"{wicket}-{runs}"
        wide = A.font("display", 28).getlength(text) + 44
        if not lines or used + wide > 1170:
            lines.append([])
            used = 0
        lines[-1].append(text)
        used += wide
    return lines


def render(data):
    image = _summary(data) if "teams" in data else _innings(data)
    out = io.BytesIO()
    image.save(out, "PNG", compress_level=6)
    return out.getvalue()
