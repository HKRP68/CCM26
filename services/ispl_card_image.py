"""The ISPL over-by-over scoreboard, painted as a street wall.

The Approach card keeps its text, tap-to-open sections and buttons; this draws
only its scoreboard. The three street calls each get a banner of their own: the
tape-ball over, the 50-50 over and the power-plays.

``view_from_state`` reduces a match state to the few values that are drawn, so
the picture (and its link) changes only when something on it does. The link
carries those values, signed. ``services/ispl_card_sender.py`` uploads the
picture it names; ``admin.py`` can also serve it. Nothing is stored.
"""

import base64
import hashlib
import hmac
import io
import json
import logging
import os
import time
import zlib
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from services import ispl_rules

logger = logging.getLogger(__name__)

ASSETS = Path(__file__).resolve().parents[1] / "assets"
WIDTH, HEIGHT, BANNER = 1280, 800, 176
#: The 50-50 verdict gets a deeper banner: it carries the sum as well.
RESULT_BANNER = 252
#: After Telegram refuses a picture every way, leave that one off this long.
RETRY_SECONDS = 60
#: Bumped when the drawing changes, so Telegram does not reuse an old picture.
VERSION = 2

INK, WHITE, CHALK = (20, 21, 25), (255, 255, 255), (255, 253, 244)
RED, YELLOW, TEAL = (207, 46, 28), (255, 201, 40), (13, 100, 104)
#: Team colour by the marker emoji every match state already carries.
TEAM_COLOURS = {"🔴": "#c22a24", "🟠": "#e0661b", "🟡": "#efa91c", "🟢": "#1d8a4c",
                "🔵": "#1f56c4", "🟣": "#6b35b0", "🟤": "#7a4a2a",
                "⚪": "#cfd3d8", "⚫": "#3a3f47"}
DEFAULT_COLOURS = ("#efa31a", "#1f56c4")
TAPE, FIFTY, BAT_PP, BOWL_PP = "tape", "5050", "batpp", "bowlpp"
RESULT = "5050result"
GREEN, TEAL_LIGHT = (24, 130, 72), (191, 238, 233)

_refused = {}       # token -> when it may be tried again


# ── What the picture shows ───────────────────────────────────────────────

def _latin(text, fallback=""):
    """Drop characters the display fonts have no glyph for (emoji, mostly)."""
    clean = "".join(ch for ch in str(text or "") if ch.isprintable() and ord(ch) < 0x250)
    return " ".join(clean.split()) or fallback


def _banner(state, ask=None):
    """``(kind, power-play tag)`` for the over about to be bowled."""
    over = ispl_rules.current_over(state)
    power = (BAT_PP if state.get("batting_pp") == over
             else BOWL_PP if ispl_rules.is_bowling_pp_over(over) else None)
    if ask:
        return ask, False
    if ispl_rules.is_fifty50_over(state, over):
        return FIFTY, bool(power)
    if ispl_rules.is_tape_over(state, over):
        return TAPE, bool(power)
    if not power and _fifty50_result(state):
        return RESULT, False
    return power, False


def _fifty50_result(state):
    """The settled 50-50 when it was the over just bowled, else None."""
    f50 = state.get("fifty50") or {}
    if f50.get("resolved") and f50.get("over") == ispl_rules.current_over(state) - 1:
        return f50
    return None


def batter_rows(state, names):
    """``[name, runs, balls]`` for whoever is at the crease, striker first."""
    out = []
    for key in ("striker_idx", "non_striker_idx"):
        if key == "non_striker_idx" and state.get("last_man"):
            continue
        player = state["batting_order"][state[key]]
        rid = str(player["roster_id"])
        row = (state.get("bat_stats") or {}).get(rid, {})
        out.append([_latin(names.get(("bat", rid)) or player.get("name"), "Batter"),
                    int(row.get("runs") or 0), int(row.get("balls") or 0)])
    return out


def bowler_rows(bowlers, names):
    """``[name, overs, runs, wickets]`` for the last two who bowled."""
    out = []
    for entry in list(bowlers)[:2]:
        row, rid = entry.get("stats") or {}, str(entry.get("roster_id"))
        balls = int(row.get("balls") or 0)
        out.append([_latin(names.get(("bowl", rid)) or entry.get("name"), "Bowler"),
                    f"{balls // 6}.{balls % 6}" if balls % 6 else str(balls // 6),
                    int(row.get("runs") or 0), int(row.get("wickets") or 0)])
    return out


def view_from_state(state, *, ask=None, win=None, projected=None, bowlers=(), names=None):
    """The drawn values, JSON-safe. ``ask`` is the street call being offered.

    ``bowlers`` are those who have already bowled: the one picked for this over
    is named in the text, so picking them does not change the picture.
    """
    from services import cipl_match as cm
    names = names or {}
    innings = int(state.get("innings") or 1)
    bat = TEAM_COLOURS.get(state.get("bat_team_emoji"))
    bowl = TEAM_COLOURS.get(state.get("bowl_team_emoji"))
    bat = bat or DEFAULT_COLOURS[innings - 1]
    if not bowl or bowl == bat:
        bowl = next(c for c in DEFAULT_COLOURS if c != bat)
    chase = cm.chase(state)
    kind, power = _banner(state, ask)
    f50 = state.get("fifty50") or {}
    over_runs = state.get("over_runs") or []
    view = {
        "v": VERSION, "i": innings, "a": bat, "b": bowl,
        "ac": _latin(state.get("bat_team_code") or state.get("bat_team_name"), "BAT"),
        "bc": _latin(state.get("bowl_team_code") or state.get("bowl_team_name"), "BOWL"),
        "s": cm.format_score(state), "o": ispl_rules.current_over(state),
        "ov": cm.format_overs(state), "ln": len(over_runs),
        "n": int(state.get("overs") or 10),
        "bat": batter_rows(state, names), "bowl": bowler_rows(bowlers, names),
        "l": [str(x) for x in (state.get("last_over_timeline") or [])][:12] if over_runs else [],
        "lr": int(over_runs[-1]) if over_runs else 0,
        "w": win, "k": kind, "p": power, "q": bool(ask),
        "t": int(f50.get("target") or ispl_rules.FIFTY50_MIN_TARGET),
        "tu": ispl_rules.tape_overs_used(state),
    }
    result = _fifty50_result(state)
    if result:
        # The runs the over was judged on. ``over_runs`` already has the swing
        # in it, which would not add up to the balls shown.
        view["lr"] = int(result.get("over_runs") or 0)
        view["f"] = [bool(result.get("met")), view["lr"], int(result.get("adjustment") or 0)]
    if chase and chase["runs_required"] > 0:
        view["c"] = [int(chase["runs_required"]), int(chase["balls_remaining"]), f"{chase['rrr']:.2f}"]
    else:
        view["r"] = [projected, f"{cm.current_run_rate(state):.2f}"]
    return view


# ── The signed URL ───────────────────────────────────────────────────────

def _secret():
    return os.getenv("BOT_TOKEN", "").strip().encode()


def _sign(body):
    return hmac.new(_secret(), b"ispl-card:" + body.encode(), hashlib.sha256).hexdigest()[:32]


def encode(view):
    raw = json.dumps(view, separators=(",", ":"), ensure_ascii=False, sort_keys=True)
    body = base64.urlsafe_b64encode(zlib.compress(raw.encode(), 9)).decode().rstrip("=")
    return f"{body}.{_sign(body)}"


def decode(token):
    """The view in a token this bot signed, or None."""
    body, _, signature = str(token or "").partition(".")
    if not _secret() or len(body) > 1800 or not hmac.compare_digest(
            _sign(body).encode(), signature.encode()):
        return None
    try:
        raw = zlib.decompressobj().decompress(
            base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)), 8192)
        return json.loads(raw)
    except (ValueError, zlib.error):
        return None


def note_refused(token):
    """Telegram would not take this picture. Others are not held back by it."""
    now = time.monotonic()
    for old in [key for key, until in _refused.items() if until <= now]:
        del _refused[old]
    _refused[token] = now + RETRY_SECONDS
    logger.warning("ISPL card picture refused every way; text card for %ss", RETRY_SECONDS)


def link(view):
    """The signed link naming a view, or None while it is being left alone."""
    from services.match_broadcast import _webapp_host
    token = encode(view)
    if not _secret() or time.monotonic() < _refused.get(token, 0):
        return None
    return f"{_webapp_host() or ''}/ispl-card/{token}.jpg"


def picture_url(state, **kwargs):
    """The link naming this over's scoreboard, or None to use the plain card."""
    if not ispl_rules.is_ispl(state) or not _secret():
        return None
    try:
        from services.config_service import get_ispl_graphic_card
        if not get_ispl_graphic_card():
            return None
        return link(view_from_state(state, **kwargs))
    except Exception:
        logger.exception("ISPL card picture skipped")
        return None


# ── Drawing ──────────────────────────────────────────────────────────────

_FILES = {"sign": "Anton-Regular", "bold": "Montserrat-ExtraBold",
          "text": "BricolageGrotesque-Regular", "chalk": "Caveat-Bold"}


@lru_cache(maxsize=96)
def _font(kind, size):
    return ImageFont.truetype(str(ASSETS / "fonts" / f"{_FILES[kind]}.ttf"), size)


@lru_cache(maxsize=16)
def _asset(name):
    image = Image.open(ASSETS / "ispl_card" / f"{name}.webp")
    image.load()
    return image


def _rgb(value):
    value = str(value).lstrip("#")
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))


def _mix(a, b, part):
    return tuple(round(x + (y - x) * part) for x, y in zip(a, b))


def _on(colour):
    return INK if .299 * colour[0] + .587 * colour[1] + .114 * colour[2] > 150 else WHITE


def _write(draw, x, y, text, kind, size, fill, *, anchor="ls", width=None, depth=0, shade=None):
    """Draw text, shrinking then trimming it to ``width``. Returns its width."""
    text, font = str(text), _font(kind, size)
    while width and size > 28 and font.getlength(text) > width:
        size -= 2
        font = _font(kind, size)
    if width and font.getlength(text) > width:
        while text and font.getlength(text + "…") > width:
            text = text[:-1]
        text += "…"
    for step in range(depth, 0, -1):       # sign-painter's drop shade
        draw.text((x + step, y + step), text, font=font, fill=shade, anchor=anchor)
    draw.text((x, y), text, font=font, fill=fill, anchor=anchor)
    return font.getlength(text)


def _tape(image, x, y, text, size, colour, *, angle=0, width=None, kind="sign", pad=34):
    """A torn strip of electrical tape with ``text`` on it."""
    font = _font(kind, size)
    w = int(width or font.getlength(text) + pad * 2)
    h = int(size * 1.42)
    layer = Image.new("RGBA", (w + 8, h + 8), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    teeth = 7
    left = [(4 + (0 if i % 2 else 11), 4 + h * i / teeth) for i in range(teeth + 1)]
    right = [(w + 4 - (11 if i % 2 else 0), 4 + h * i / teeth) for i in range(teeth, -1, -1)]
    draw.polygon(left + right, fill=colour + (255,))
    draw.line((16, 9, w - 8, 9), fill=_mix(colour, WHITE, .35) + (255,), width=4)
    draw.line((16, h, w - 8, h), fill=_mix(colour, (0, 0, 0), .3) + (255,), width=4)
    draw.text((pad + 4, 4 + h / 2), text, font=font, fill=_on(colour), anchor="lm")
    if angle:
        layer = layer.rotate(angle, Image.BICUBIC, expand=True)
    image.paste(layer, (int(x), int(y)), layer)
    return layer.width


def _painted(size, colour, offset=0):
    """A painted brick wall in ``colour``."""
    wall = Image.new("RGB", size, colour)
    texture = _asset("wall").crop((0, offset, size[0], offset + size[1]))
    wall.paste(texture, (0, 0), texture)
    return wall


def _chalk_line(image, x, y, width):
    line = _asset("line").resize((width, 20))
    image.paste(line, (x, y - 10), line)


def _ring(image, x, y, size, inside):
    """A chalk field: ring, pitch and the fielders kept inside it."""
    ring = _asset("ring").resize((size, size), Image.LANCZOS)
    image.paste(ring, (x, y), ring)
    draw = ImageDraw.Draw(image)
    for px, py in inside:
        cx, cy = x + px * size, y + py * size
        draw.ellipse((cx - 8, cy - 8, cx + 8, cy + 8), fill=YELLOW)


_FIELD = ((.26, .36), (.32, .72), (.5, .2), (.72, .34), (.74, .66), (.5, .82))


def _mark(draw, x, y, size, passed, colour, width):
    """A painted tick or cross centred on (x, y)."""
    if passed:
        strokes = [[(x - size, y), (x - size * .25, y + size * .75), (x + size * 1.1, y - size * .85)]]
    else:
        strokes = [[(x - size * .8, y - size * .8), (x + size * .8, y + size * .8)],
                   [(x + size * .8, y - size * .8), (x - size * .8, y + size * .8)]]
    for points in strokes:
        draw.line(points, fill=colour, width=width, joint="curve")
        for px, py in points:
            draw.ellipse((px - width / 2, py - width / 2, px + width / 2, py + width / 2), fill=colour)


def _signed(value):
    return f"+{value}" if value > 0 else f"−{abs(value)}"


def _draw_result(image, view):
    """The 50-50 verdict: a stamped PASS or FAIL, then the sum behind it."""
    passed, runs, swing = view["f"]
    wall = GREEN if passed else (52, 24, 24)
    ink = YELLOW if passed else (255, 92, 70)
    image.paste(_painted((WIDTH, RESULT_BANNER), wall, 200), (0, 0))

    stamp = Image.new("RGBA", (470, 190), (0, 0, 0, 0))
    draw = ImageDraw.Draw(stamp)
    draw.rounded_rectangle((6, 6, 463, 183), 18, fill=_mix(wall, (0, 0, 0), .45) + (255,),
                           outline=ink + (255,), width=10)
    _mark(draw, 86, 94, 40, passed, ink + (255,), 20)
    draw.text((158, 92), "PASS" if passed else "FAIL", font=_font("sign", 142),
              fill=ink + (255,), anchor="lm")
    stamp = stamp.rotate(4, Image.BICUBIC, expand=True)
    image.paste(stamp, (24, 14), stamp)

    draw = ImageDraw.Draw(image)
    _write(draw, 552, 66, f"50-50 over, target {view['t']}", "chalk", 56, CHALK, width=690)
    # Each figure stands on its own word: scored, swing, what the over was worth.
    columns = ((640, str(runs), "scored", WHITE),
               (876, _signed(swing), "bonus" if passed else "penalty", ink),
               (1130, str(runs + swing), "from the over", WHITE))
    for x, figure, label, colour in columns:
        _write(draw, x, 188, figure, "sign", 108, colour, anchor="ms",
               depth=6, shade=_mix(wall, (0, 0, 0), .6))
        _write(draw, x, 232, label, "bold", 28, CHALK, anchor="ms")
    _write(draw, 1002, 176, "=", "sign", 76, CHALK, anchor="ms")


def _draw_banner(image, view):
    kind, ask = view["k"], view["q"]
    if kind == RESULT:
        return _draw_result(image, view)
    draw = ImageDraw.Draw(image)
    if kind == TAPE:
        image.paste(_painted((WIDTH, BANNER), (29, 79, 159)), (0, 0))
        text = "TAPE THE BALL?" if ask else "TAPE-BALL OVER"
        draw.rectangle((150, 36, WIDTH, 142), fill=RED)
        draw.line((150, 42, WIDTH, 42), fill=_mix(RED, WHITE, .35), width=5)
        draw.line((150, 138, WIDTH, 138), fill=_mix(RED, (0, 0, 0), .35), width=6)
        ball = _asset("ball").resize((206, 206), Image.LANCZOS)
        image.paste(ball, (26, -14), ball)
        wide = _write(draw, 262, 124, text, "sign", 82, WHITE)
        note = (f"{view['tu']} of {ispl_rules.TAPE_MAX} used" if ask
                else "Quicker off the pitch")
        _write(draw, 262 + wide + 34, 110, note, "chalk", 48, CHALK,
               width=WIDTH - 330 - wide - (240 if view["p"] else 0))
    elif kind == FIFTY:
        image.paste(_painted((WIDTH, BANNER), (201, 52, 32)), (0, 0))
        teal = _painted((WIDTH, BANNER), TEAL)
        mask = Image.new("L", (WIDTH, BANNER), 0)
        ImageDraw.Draw(mask).polygon([(700, 0), (WIDTH, 0), (WIDTH, BANNER), (600, BANNER)], fill=255)
        image.paste(teal, (0, 0), mask)
        draw = ImageDraw.Draw(image)
        draw.line((700, 0, 600, BANNER), fill=CHALK, width=8)
        _write(draw, 44, 136, "50-50 TIMEOUT" if ask else "50-50 OVER", "sign", 104, YELLOW,
               depth=8, shade=(94, 17, 8), width=530)
        if ask:
            _write(draw, 726, 84, "Pick over 6, 7 or 8", "bold", 40, WHITE, width=510)
            _write(draw, 706, 140, "and the bowler you challenge", "chalk", 46, CHALK, width=530)
        else:
            for x, y, passed, runs, swing in (
                    (730, 84, True, f"{view['t']} or more", "+HALF"),
                    (706, 156, False, f"{view['t'] - 1} or fewer", "−HALF")):
                _mark(draw, x + 22, y - 20, 17, passed, YELLOW if passed else TEAL_LIGHT, 9)
                _write(draw, x + 58, y - 4, runs, "bold", 34, WHITE)
                _write(draw, 1236, y, swing, "sign", 58, YELLOW if passed else TEAL_LIGHT, anchor="rs")
    elif kind in (BAT_PP, BOWL_PP):
        batting = kind == BAT_PP
        colour = YELLOW if batting else (31, 127, 134)
        image.paste(_painted((WIDTH, BANNER), (44, 47, 52)), (0, 0))
        _ring(image, 34, 6, 164, _FIELD)
        who = "BATTING" if batting else "BOWLING"
        wide = _tape(image, 226, 30, f"{who} POWER-PLAY" + ("?" if ask else ""), 76, colour, angle=1)
        note = ("Take it this over?" if ask else "Field is up. Go big."
                if batting else f"Over {view['o']} of 2")
        _write(ImageDraw.Draw(image), 226 + wide + 24, 104, note, "chalk", 50, CHALK,
               width=WIDTH - 270 - wide)
    if view["p"]:
        x, y = (1000, 110) if kind == TAPE else (392, -2)
        _tape(image, x, y, "+ POWER-PLAY", 32, YELLOW, angle=2, pad=22)


def render(view):
    """Draw a view. Returns a PIL image."""
    top = RESULT_BANNER if view.get("k") == RESULT else BANNER if view.get("k") else 0
    image = Image.new("RGB", (WIDTH, HEIGHT + top))
    if top:
        _draw_banner(image, view)
    a, b = _rgb(view["a"]), _rgb(view["b"])
    front = _on(a)
    shade = _mix(a, (0, 0, 0), .55) if front == WHITE else _mix(a, WHITE, .62)

    # Right: the asphalt. Left: the batting side's painted wall.
    board = _asset("asphalt").crop((0, 0, WIDTH, HEIGHT)).convert("RGB")
    mask = Image.new("L", (WIDTH, HEIGHT), 0)
    ImageDraw.Draw(mask).polygon([(0, 0), (560, 0), (500, HEIGHT), (0, HEIGHT)], fill=255)
    board.paste(_painted((WIDTH, HEIGHT), a, 90), (0, 0), mask)
    slash = _asset("slash").crop((0, 10, 110, 10 + HEIGHT))
    board.paste(slash, (475, 0), slash)
    draw = ImageDraw.Draw(board)

    _write(draw, 46, 78, f"{'1st' if view['i'] == 1 else '2nd'} innings", "chalk", 56, front)
    _write(draw, 46, 194, view["ac"].upper(), "sign", 100, front, width=440, depth=5, shade=shade)
    _write(draw, 40, 426, view["s"], "sign", 226, front, width=450, depth=11, shade=shade)
    _write(draw, 46, 502, f"{view['ov']}/{view['n']} overs", "bold", 40, front)
    if view.get("c"):
        need, balls, rate = view["c"]
        _tape(board, 22, 548, f"NEED {need}", 94, INK, angle=2)
        _write(draw, 46, 758, f"off {balls} {'ball' if balls == 1 else 'balls'} · RRR {rate}",
               "bold", 34, front, width=440)
    else:
        projected, rate = view["r"]
        if projected:
            _tape(board, 22, 548, f"{projected} PROJECTED", 66, INK, angle=2)
        _write(draw, 46, 758, f"Run rate {rate}" if projected else "Street rules. Play on.",
               "bold", 34, front, width=440)

    x, right = 606, 1234
    dim, soft = (178, 180, 182), (222, 222, 220)
    for at, label in ((1010, "R"), (1112, "B"), (right, "SR")):
        _write(draw, at, 72, label, "chalk", 44, dim, anchor="rs")
    _write(draw, x, 72, "At the crease", "chalk", 48, CHALK)
    for i, (name, runs, balls) in enumerate(view["bat"]):
        y = 146 + i * 88
        if i == 0:
            draw.rounded_rectangle((x - 24, y - 46, x - 13, y + 10), 5, fill=YELLOW)
        _write(draw, x, y, name, "bold" if i == 0 else "text", 40 if i == 0 else 44,
               WHITE if i == 0 else soft, width=325)
        _write(draw, 1010, y + 6, runs, "sign", 62, WHITE, anchor="rs")
        _write(draw, 1112, y, balls, "text", 40, dim, anchor="rs")
        _write(draw, right, y, f"{runs / balls * 100:.0f}" if balls else "–", "text", 40, dim, anchor="rs")
    _chalk_line(board, x - 6, 274, 634)

    _write(draw, x, 334, f"{view['bc']} bowling", "chalk", 48, CHALK, width=340)
    if view["bowl"]:
        for at, label in ((1010, "O"), (1112, "R"), (right, "W")):
            _write(draw, at, 334, label, "chalk", 44, dim, anchor="rs")
        for i, (name, overs, runs, wickets) in enumerate(view["bowl"]):
            y = 398 + i * 64
            _write(draw, x, y, name, "text", 42, soft, width=325)
            _write(draw, 1010, y, overs, "text", 40, dim, anchor="rs")
            _write(draw, 1112, y, runs, "text", 40, dim, anchor="rs")
            _write(draw, right, y + 4, wickets, "sign", 48, WHITE, anchor="rs")
    else:
        _write(draw, x, 402, "Yet to bowl", "text", 40, soft)
    _chalk_line(board, x - 6, 496, 634)

    if view["l"]:
        wide = _write(draw, x, 556, f"Over {view['ln']}", "chalk", 48, CHALK)
        _write(draw, right, 554, f"{view['lr']} {'run' if view['lr'] == 1 else 'runs'}",
               "bold", 30, WHITE, anchor="rs")
        if view.get("f") and view["k"] != RESULT:
            # Another call has the banner now, so the verdict moves down here.
            passed, _, swing = view["f"]
            _tape(board, x + wide + 24, 508, f"50-50 {'PASS' if passed else 'FAIL'} {_signed(swing)}",
                  32, YELLOW if passed else RED, angle=-1, pad=20)
        count = max(6, len(view["l"]))
        size = min(82, (right - x - 10 * (count - 1)) / count)
        for i, ball in enumerate(view["l"]):
            cx, cy, r = x + i * (size + 10) + size / 2, 616, size / 2
            fill = {"4": YELLOW, "6": YELLOW, "9": (255, 126, 51)}.get(
                ball, RED if ball.upper().startswith("W") and not ball.lower().startswith("wd") else None)
            draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=fill or (70, 73, 78),
                         outline=CHALK if not fill else None, width=3)
            _write(draw, cx, cy, ball, "sign" if len(ball) < 2 else "bold",
                   int(size * .56) if len(ball) < 2 else max(16, int(size * .32)), _on(fill or INK), anchor="mm")
    else:
        _write(draw, x, 604, "First ball coming up", "chalk", 56, CHALK)

    if view.get("w") is not None:
        win, y = int(view["w"]), 730
        middle = x + (right - x) * win / 100
        draw.rounded_rectangle((x, y, right, y + 24), 6, fill=_mix(b, WHITE, .1))
        if win:
            draw.rounded_rectangle((x, y, max(middle, x + 12), y + 24), 6, fill=a)
        draw.rectangle((middle - 2, y - 7, middle + 3, y + 31), fill=CHALK)
        _write(draw, x, y - 14, f"{view['ac'].upper()[:9]} {win}%", "bold", 28, WHITE, width=290)
        _write(draw, right, y - 14, f"{view['bc'].upper()[:9]} {100 - win}%", "bold", 28, WHITE, anchor="rs", width=290)
    elif view["i"] == 1:
        _write(draw, x, 752, f"{view['bc'].upper()} yet to bat", "bold", 32, soft, width=620)
    image.paste(board, (0, top))
    return image


@lru_cache(maxsize=64)
def jpeg_for(token):
    """The picture a signed link asks for, or None when the link is not ours."""
    view = decode(token)
    if view is None:
        return None
    if view.get("m") == "threetc":      # 3TC shares the link, not the drawing
        from services import threetc_card_image
        return threetc_card_image.jpeg(view)
    if view.get("m") == "cipl":         # nor do the league matches
        from services import cipl_card_image
        return cipl_card_image.jpeg(view)
    if view.get("m") == "s7":           # nor Season 7 tournaments
        from services.s7 import board
        return board.jpeg(view)
    if view.get("m") == "wt":           # nor the World Tour
        from services.world_tour import board
        return board.jpeg(view)
    return jpeg(view) if view.get("v") == VERSION else None


def jpeg(view):
    out = io.BytesIO()
    render(view).save(out, "JPEG", quality=84)
    return out.getvalue()
