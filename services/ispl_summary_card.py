"""The ISPL match summary: a street poster, not the broadcast scorecard.

Drawn with the same painted walls, tape and chalk as the over-by-over
scoreboard (``services/ispl_card_image.py``), in a tall shape that fills a
phone. ``match_summary_card.generate_match_summary`` hands over its arguments
whenever a match carries ``street``, so live matches, ``/lastscorecard`` and
``/sim ISPL`` all get it.
"""

import io

from PIL import Image, ImageDraw

from services.ispl_card_image import (
    CHALK, DEFAULT_COLOURS, GREEN, INK, RED, TEAM_COLOURS, WHITE, YELLOW,
    _asset, _chalk_line, _font, _latin, _mark, _mix, _on, _painted, _rgb,
    _signed, _tape, _write)

WIDTH = 1280
RESULT_H, SCORE_H, STREET_H, FIGURES_H, POTM_H = 452, 372, 300, 560, 316
HEIGHT = RESULT_H + SCORE_H + STREET_H + FIGURES_H + POTM_H
DIM, SOFT = (178, 180, 182), (222, 222, 220)
#: Each innings' column on the asphalt: left edge and right edge.
COLUMNS = ((46, 596), (684, 1234))


def _colours(data):
    """One wall colour per innings: what the match showed, kept apart."""
    chosen = []
    for index in (0, 1):
        rows = data["street"]
        emoji = rows[index].get("emoji") if index < len(rows) else None
        colour = TEAM_COLOURS.get(emoji) or data.get(f"inn{index + 1}_color")
        try:
            chosen.append(_rgb(colour))
        except (TypeError, ValueError):
            chosen.append(_rgb(DEFAULT_COLOURS[index]))
    if sum(abs(a - b) for a, b in zip(*chosen)) < 60:
        chosen[1] = max((_rgb(c) for c in DEFAULT_COLOURS),
                        key=lambda c: sum(abs(a - b) for a, b in zip(chosen[0], c)))
    return chosen


def _picture(data, size):
    """A PNG fitted inside ``size``, or None."""
    if not data:
        return None
    try:
        image = Image.open(io.BytesIO(data)).convert("RGBA")
        image.thumbnail(size, Image.LANCZOS)
        return image
    except Exception:
        return None


def _shade(colour):
    return _mix(colour, (0, 0, 0), .55) if _on(colour) == WHITE else _mix(colour, WHITE, .62)


def _team(data, index):
    return _latin(data.get(f"inn{index + 1}_team"), f"Team {index + 1}")


def _overs(value):
    return str(value or 0).removesuffix(".0")


def _winner(data):
    """Index of the winning innings, or None for a tie."""
    name = str(data.get("winner_name") or "")
    for index in (0, 1):
        if name and name == str(data.get(f"inn{index + 1}_team") or ""):
            return index
    return None


def _draw_result(image, data, colours):
    winner = _winner(data)
    wall = colours[winner] if winner is not None else (44, 47, 52)
    front = _on(wall)
    image.paste(_painted((WIDTH, RESULT_H), wall), (0, 0))
    draw = ImageDraw.Draw(image)
    where = [f"Match {data['match_no']}"] if data.get("match_no") else []
    where += [_latin(data.get("stadium"))] if _latin(data.get("stadium")) else []
    if data.get("season_number") and data.get("tournament_name"):
        where.append(f"Season {data['season_number']}")
    crest = _picture(data.get(f"inn{winner + 1}_logo_png"), (230, 230)) if winner is not None else None
    room = 1188 - (crest.width + 40 if crest else 0)
    _write(draw, 46, 84, "ISPL street cricket", "chalk", 64, front, width=560)
    _write(draw, 1234, 80, "  ·  ".join(where), "bold", 28, front, anchor="rs", width=600)
    if winner is None:
        name, line = "MATCH TIED", _latin(data.get("win_margin_text"))
        line = "" if line.upper() == name else line
    else:
        name, line = _latin(data["winner_name"], "WINNER").upper(), _latin(data.get("win_margin_text"))
    _write(draw, 42, 272, name, "sign", 168, front, width=room, depth=9, shade=_shade(wall))
    if line:
        size = 82
        while size > 44 and _font("sign", size).getlength(line.upper()) > 1090:
            size -= 4
        _tape(image, 26, 304, line.upper(), size, INK if wall != INK else YELLOW, angle=1)
    if crest:
        image.paste(crest, (1234 - crest.width, 112), crest)


def _draw_scores(image, data, colours, top):
    left = _painted((WIDTH, SCORE_H), colours[0], 300)
    right = _painted((WIDTH, SCORE_H), colours[1], 300)
    mask = Image.new("L", (WIDTH, SCORE_H), 0)
    ImageDraw.Draw(mask).polygon([(666, 0), (WIDTH, 0), (WIDTH, SCORE_H), (614, SCORE_H)], fill=255)
    left.paste(right, (0, 0), mask)
    slash = _asset("slash").crop((0, 200, 110, 200 + SCORE_H))
    left.paste(slash, (584, 0), slash)
    image.paste(left, (0, top))
    draw = ImageDraw.Draw(image)
    for index, (x, edge) in enumerate(COLUMNS):
        colour = colours[index]
        front, width = _on(colour), edge - x - 20
        _write(draw, x, top + 68, f"{'1st' if index == 0 else '2nd'} innings", "chalk", 52, front)
        _write(draw, x, top + 134, _team(data, index).upper(), "sign", 58, front, width=width)
        score = f"{data.get(f'inn{index + 1}_runs') or 0}/{data.get(f'inn{index + 1}_wickets') or 0}"
        _write(draw, x - 4, top + 300, score, "sign", 176, front, width=width,
               depth=9, shade=_shade(colour))
        _write(draw, x, top + 348, f"{_overs(data.get(f'inn{index + 1}_overs'))} overs", "bold", 32, front)
    _chalk_line(image, -8, top, WIDTH + 16)


def _draw_street(image, data, top):
    """What each side made of the 50-50, the tape ball and the fence."""
    draw = ImageDraw.Draw(image)
    for row, (x, edge) in zip(data["street"], COLUMNS):
        f50 = row.get("fifty50")
        if f50:
            passed, ink = f50["met"], YELLOW if f50["met"] else (255, 92, 70)
            draw.rounded_rectangle((x, top + 34, x + 224, top + 134), 14,
                                   fill=GREEN if passed else (74, 22, 18), outline=ink, width=6)
            _mark(draw, x + 46, top + 84, 21, passed, ink, 11)
            _write(draw, x + 84, top + 84, "PASS" if passed else "FAIL", "sign", 68, ink, anchor="lm")
            _write(draw, x + 252, top + 72, "50-50 over", "chalk", 46, CHALK, width=290)
            _write(draw, x + 252, top + 126, f"{f50['runs']} scored, {_signed(f50['swing'])}", "bold", 32,
                   WHITE, width=290)
        else:
            _write(draw, x, top + 98, "No 50-50 over", "chalk", 50, DIM)
        ball = _asset("ball").resize((76, 76), Image.LANCZOS)
        image.paste(ball, (x - 4, top + 172), ball)
        tape = " and ".join(str(over) for over in row.get("tape") or ())
        many = len(row.get("tape") or ()) > 1
        _write(draw, x + 86, top + 204, "Tape ball", "chalk", 42, CHALK)
        _write(draw, x + 86, top + 244, f"Over{'s' if many else ''} {tape}" if tape else "Not used",
               "bold", 28, WHITE if tape else DIM, width=220)
        nines = int(row.get("nines") or 0)
        draw.ellipse((x + 310, top + 176, x + 378, top + 244), fill=(255, 126, 51) if nines else (70, 73, 78))
        _write(draw, x + 344, top + 210, "9", "sign", 44, INK if nines else DIM, anchor="mm")
        _write(draw, x + 392, top + 204, "Nine runs", "chalk", 42, CHALK, width=156)
        _write(draw, x + 392, top + 244, f"{nines} hit" if nines else "None", "bold", 28,
               WHITE if nines else DIM)
    _chalk_line(image, 40, top + STREET_H - 6, 560)
    _chalk_line(image, 680, top + STREET_H - 6, 560)


def _draw_figures(image, data, top):
    draw = ImageDraw.Draw(image)
    best = str(data.get("potm_name") or "")
    for index, (x, edge) in enumerate(COLUMNS):
        rows = (data.get("top_per_team") or {}).get(f"inn{index + 1}") or {}
        _write(draw, x, top + 64, "Top bats", "chalk", 50, CHALK)
        y = top + 122
        for batter in (rows.get("batters") or [])[:3]:
            star = best and batter.get("name") == best
            _write(draw, x, y, _latin(batter.get("name"), "Batter"), "bold" if star else "text",
                   32 if star else 38, YELLOW if star else SOFT, width=340)
            score = f"{batter.get('runs') or 0}{'' if batter.get('out') else '*'}"
            _write(draw, edge - 92, y + 4, score, "sign", 50, WHITE, anchor="rs")
            _write(draw, edge, y, f"({batter.get('balls') or 0})", "text", 34, DIM, anchor="rs")
            y += 64
        other = _team(data, 1 - index)
        _write(draw, x, top + 350, f"{other} bowling", "chalk", 50, CHALK, width=edge - x)
        y = top + 408
        for bowler in (rows.get("bowlers") or [])[:2]:
            star = best and bowler.get("name") == best
            _write(draw, x, y, _latin(bowler.get("name"), "Bowler"), "bold" if star else "text",
                   32 if star else 38, YELLOW if star else SOFT, width=340)
            _write(draw, edge - 92, y + 4, f"{bowler.get('wickets') or 0}/{bowler.get('runs') or 0}",
                   "sign", 50, WHITE, anchor="rs")
            _write(draw, edge, y, f"({_overs(bowler.get('overs'))})", "text", 34, DIM, anchor="rs")
            y += 64


def _draw_potm(image, data, top):
    from services.match_summary_card import DASH, _potm_metrics
    image.paste(_painted((WIDTH, POTM_H), YELLOW, 500), (0, top))
    draw = ImageDraw.Draw(image)
    x = 46
    card = _picture(data.get("potm_card_png") or data.get("potm_photo_png"), (260, POTM_H - 36))
    if card:
        image.paste(card, (x, top + (POTM_H - card.height) // 2), card)
        x += card.width + 40
    _write(draw, x, top + 74, "Player of the match", "chalk", 60, INK)
    _write(draw, x, top + 176, _latin(data.get("potm_name"), "Not awarded").upper(), "sign", 104, INK,
           width=1234 - x, depth=5, shade=_mix(YELLOW, WHITE, .62))
    figures = _potm_metrics(
        data.get("potm_stats"), data.get("potm_runs"), data.get("potm_balls"),
        data.get("potm_fours"), data.get("potm_sixes"), data.get("potm_sr"),
        wickets=data.get("potm_wickets"), conceded=data.get("potm_conceded"),
        overs=data.get("potm_overs"), economy=data.get("potm_economy"), dots=data.get("potm_dots"))
    shown = [(value, label) for value, label in figures if value != DASH][:4]
    for value, label in shown:
        wide = _write(draw, x, top + 262, value, "sign", 60, RED if label in ("BATTING", "BOWLING") else INK)
        name = {"BATTING": "bat", "BOWLING": "ball", "S/R": "strike rate"}.get(label, label.lower())
        x += wide + 12
        x += _write(draw, x, top + 260, name, "bold", 28, INK) + 44


def generate(data):
    """PNG bytes for ``generate_match_summary``'s arguments."""
    colours = _colours(data)
    image = Image.new("RGB", (WIDTH, HEIGHT))
    ground = _asset("asphalt").convert("RGB")
    for y in range(0, HEIGHT, ground.height):
        image.paste(ground if (y // ground.height) % 2 == 0
                    else ground.transpose(Image.FLIP_TOP_BOTTOM), (0, y))
    _draw_result(image, data, colours)
    _draw_scores(image, data, colours, RESULT_H)
    _draw_street(image, data, RESULT_H + SCORE_H)
    _draw_figures(image, data, RESULT_H + SCORE_H + STREET_H)
    _draw_potm(image, data, HEIGHT - POTM_H)
    out = io.BytesIO()
    image.save(out, "PNG", compress_level=6)
    return out.getvalue()
