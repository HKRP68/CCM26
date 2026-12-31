"""The CIPL scoreboards: the match laid out on its own cricket ground.

Two pictures: the board that leads the over-by-over card of a league match, and
the card for a finished innings at the break. ``applies`` says which matches get
them. ``tools/cipl_card_samples.py`` plays a match and draws them.

The live board is a ground seen from above. The match's own pitch runs down the
middle, looking like the surface it is, with the last over's balls lying on it.
Batters stand on one side and bowlers on the other. The innings card draws each
batter's stay against the overs.

``live_view`` and ``innings_view`` reduce a match state to plain values;
``render_live`` and ``render_innings`` draw them. Signing, upload and the link
are ``services/ispl_card_image.py``'s; it hands a view marked ``"m": "cipl"``
back here to be drawn. A side's colour and logo come from the database, so
``prepare`` looks them up off the event loop before a card is built.
"""

import io
import logging
import random
import time
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

logger = logging.getLogger(__name__)

FONTS = Path(__file__).resolve().parents[1] / "assets" / "fonts"
WIDTH = 1280
HEAD, CHASE, FIELD, OVERS, TURN = 264, 152, 476, 168, 96
NIGHT, PLATE, WHITE, INK = (10, 15, 14), (13, 30, 22), (255, 255, 255), (14, 18, 20)
SOFT, DIM = (196, 210, 202), (132, 150, 140)
RED, GOLD, BLUE, PURPLE, GREEN = (214, 34, 46), (255, 196, 38), (32, 104, 220), (126, 52, 196), (64, 206, 122)
_FILES = {"figure": "SairaCondensed-Black", "name": "SairaExtraCondensed-ExtraBold",
          "text": "SairaCondensed-SemiBold"}
#: What each surface looks like: colour, speckle, cracks, grass left on.
SURFACES = {"Dusty": ((184, 142, 96), 17, 16, 0), "Green": ((150, 160, 98), 11, 0, .75),
            "Dry": ((198, 162, 112), 12, 24, 0), "Bouncy": ((172, 142, 104), 7, 3, .12),
            "Even": ((192, 168, 122), 8, 4, .1), "Hard": ((206, 182, 136), 6, 2, 0),
            "Flat": ((214, 192, 148), 4, 0, 0), "Dead": ((206, 194, 166), 4, 0, 0)}
BOWLER, PLAN, BAT = "bowler", "plan", "bat"
MODE, LIVE, INNINGS = "cipl", "live", "innings"
#: Bumped when the drawing changes, so Telegram does not reuse an old picture.
VERSION = 2
#: Matches longer than this keep the text card for now.
MOST_OVERS = 20
#: How long a side's colour and logo are kept before they are read again.
KEEP_SECONDS = 600


# ── Which matches, and whose colours ─────────────────────────────────────

def applies(state):
    """Whether this is a league match the board is made for.

    Friendly league matches of up to 20 overs, against a player or the bot.
    ISPL, 3TC and Tests have looks of their own. Tournaments, ODIs, The Hundred,
    Lets Play, drafted squads and matches played in the Mini App still use the
    text card.
    """
    return (bool(state) and state.get("mode") == "cipl_approach" and bool(state.get("league_key"))
            and state.get("play_mode") != "app" and state.get("ball_format", "T20") == "T20"
            and int(state.get("overs") or 20) <= MOST_OVERS
            and not any(state.get(key) for key in (
                "ispl", "threetc", "threetc_board", "mtest", "is_letsplay", "mode_name", "tournament_id",
                "official_event", "t20_championship", "standalone_super_over")))


def wanted(state, *, read=False):
    """Whether this match's cards lead with a picture right now.

    Only ``prepare`` reads the switch: a card is built on the event loop, where
    a slow database would hold up every other match.
    """
    if not applies(state):
        return False
    from services.config_service import get_cipl_graphic_card
    return get_cipl_graphic_card(state.get("chat_id"), read=read)


_sides = {}         # side -> (when to read it again, colour, team id of its logo)


def _side(state, which):
    user = state.get(f"{which}_team_id")
    pinned = state.get("challenge_team_by_user") or {}
    return (int(pinned.get(str(user)) or pinned.get(user) or 0), str(state.get("league_key") or ""),
            str(state.get(f"{which}_team_name") or ""))


def prepare(state):
    """Read the switch and both sides' colours and logos. Blocking, so call it
    in a thread."""
    if not wanted(state, read=True):
        return
    from database import get_session
    from services.card_identity import _challenge_team, normalise_hex
    now = time.monotonic()
    stale = [side for side in {_side(state, "bat"), _side(state, "bowl")}
             if _sides.get(side, (0,))[0] <= now]
    if not stale:
        return
    session = get_session()
    try:
        for side in stale:
            team, league, name = side
            row = _challenge_team(session, name, league, challenge_team_id=team or None)
            _sides[side] = (now + KEEP_SECONDS, normalise_hex(getattr(row, "primary_color", None)),
                            row.id if row is not None and row.logo_url else 0)
    finally:
        session.close()
    if len(_sides) > 500:
        for side in [key for key, held in _sides.items() if held[0] <= now]:
            del _sides[side]


def _identity(state):
    """``(colours, logo ids)``, batting side first, from what ``prepare`` read."""
    from services.ispl_card_image import DEFAULT_COLOURS, TEAM_COLOURS
    held = [_sides.get(_side(state, which), (0, None, 0)) for which in ("bat", "bowl")]
    # A side with no colour keeps the same one when the teams change over.
    first = 0 if int(state.get("innings") or 1) == 1 else 1
    colours = [own or TEAM_COLOURS.get(state.get(f"{which}_team_emoji")) or DEFAULT_COLOURS[(first + i) % 2]
               for i, (which, (_, own, _)) in enumerate(zip(("bat", "bowl"), held))]
    return colours, [logo for _, _, logo in held]


_logos = {}         # team id -> (when to read it again, image or None)


def _logo(team_id):
    """A league team's logo, or None. Blocking."""
    now = time.monotonic()
    if not team_id:
        return None
    if _logos.get(team_id, (0,))[0] <= now:
        image = None
        try:
            from database import get_session
            from services.card_identity import event_logo_png
            session = get_session()
            try:
                data = event_logo_png(session, challenge_team_id=team_id)
            finally:
                session.close()
            if data:
                image = Image.open(io.BytesIO(data)).convert("RGBA")
                image.thumbnail((256, 256), Image.LANCZOS)
        except Exception:
            logger.warning("logo of team %s could not be drawn", team_id, exc_info=True)
        if len(_logos) > 200:
            _logos.clear()
        _logos[team_id] = (now + KEEP_SECONDS, image)
    return _logos[team_id][1]


def _picture(state, build):
    from services.ispl_card_image import link
    try:
        if not wanted(state):
            return None
        colours, logos = _identity(state)
        return link({**build(colours), "m": MODE, "v": VERSION, "lg": logos})
    except Exception:
        logger.exception("CIPL card picture skipped")
        return None


def picture_url(state, turn=None):
    """The link naming this over's board, or None to use the plain card."""
    def build(colours):
        from services import score_projection
        ahead = score_projection.project_first_innings(state) or {}
        return {**live_view(state, turn, colours=colours, win=score_projection.chase_win_chance(state),
                            projected=ahead.get("expected"), par=score_projection.pitch_par(state)), "is": LIVE}
    return _picture(state, build)


def break_url(state):
    """The link naming the innings that just ended. ``state`` is still in it."""
    return _picture(state, lambda colours: {**innings_view(state, colours=colours, title="1st innings"),
                                            "is": INNINGS})


def jpeg(view):
    if view.get("v") != VERSION:
        return None
    logos = [_logo(team) for team in view.get("lg") or (0, 0)]
    out = io.BytesIO()
    (render_innings if view.get("is") == INNINGS else render_live)(view, logos).save(out, "JPEG", quality=84)
    return out.getvalue()


# ── What the pictures show ───────────────────────────────────────────────

def _latin(text, fallback=""):
    clean = "".join(ch for ch in str(text or "") if ch.isprintable() and ord(ch) < 0x250)
    return " ".join(clean.split()) or fallback


def _overs(balls):
    return f"{balls // 6}.{balls % 6}" if balls % 6 else str(balls // 6)


def _mark(mark):
    """A ball as the board writes it: extras without their emoji."""
    from engine.delivery_extras import extra_kind
    mark, kind = str(mark), extra_kind(mark)
    if not kind:
        return mark
    runs = "".join(ch for ch in mark if ch.isdigit())
    return ("" if runs in ("", "1") else runs) + kind + ("+W" if mark.endswith("+W") else "")


def _batter(state, player):
    from services import cipl_match as cm, impact_player
    row = (state.get("bat_stats") or {}).get(str(player["roster_id"])) or {}
    return {"n": _latin(impact_player.display_name(player), "Batter"), "r": int(row.get("runs") or 0),
            "b": int(row.get("balls") or 0), "4": int(row.get("fours") or 0), "6": int(row.get("sixes") or 0),
            "rt": int(cm.display_rating(player, "bat_rating") or 0)}


def _bowler(state, player):
    from services import cipl_match as cm, impact_player
    row = (state.get("bowl_stats") or {}).get(str(player["roster_id"])) or {}
    return {"n": _latin(impact_player.display_name(player), "Bowler"), "w": int(row.get("wickets") or 0),
            "r": int(row.get("runs") or 0), "b": int(row.get("balls") or 0), "d": int(row.get("dots") or 0),
            "rt": int(cm.display_rating(player, "bowl_rating") or 0)}


def live_view(state, turn, *, colours, title="", win=None, projected=None, par=None):
    """The drawn values before an over. ``turn`` is the pick being asked, if any.

    ``ov`` is what has been bowled, as the card's own table says it; ``o`` is the over to come.
    """
    from services import cipl_match as cm, score_projection
    order, over, overs = state["batting_order"], int(state["current_over"]), int(state["overs"])
    attack = {str(p["roster_id"]): p for p in state["bowl_xi"]}
    # Until this over's bowler is picked, the last one to bowl is still in state.
    current = state.get("current_bowler") if turn in (PLAN, BAT) else None
    last, used = state.get("prev_bowler_rid"), []
    if current:
        attack[str(current["roster_id"])] = current
        used.append(str(current["roster_id"]))
    if last is not None and str(last) not in used:
        used.append(str(last))
    rest = sorted((r for r, s in state["bowl_stats"].items() if s.get("balls") and r not in used),
                  key=lambda r: -state["bowl_stats"][r]["balls"])
    used = [r for r in used + rest if r in attack][:2]
    phase = cm.approach_phase(state)
    view = {
        "i": int(state["innings"]), "t": title, "colours": colours, "turn": turn, "o": over, "n": overs,
        "ov": cm.format_overs(state),
        "a": [_latin(state["bat_team_code"], "BAT"), _latin(state["bat_team_name"], "Batting side")],
        "b": [_latin(state["bowl_team_code"], "BOWL"), _latin(state["bowl_team_name"], "Bowling side")],
        "s": [int(state["total_runs"]), int(state["total_wickets"])],
        "tag": "Final over" if over == overs else "Powerplay" if phase == "powerplay" else "Death"
               if phase == "death" else "",
        "bat": [_batter(state, order[state[end]]) for end in
                (("striker_idx",) if state.get("last_man") else ("striker_idx", "non_striker_idx"))],
        "ps": [int(state.get("partnership_runs") or 0), int(state.get("partnership_balls") or 0)],
        "bowl": [_bowler(state, attack[r]) for r in used], "now": bool(current),
        "pitch": state.get("pitch_type") or "Even", "x": int(state.get("extras_total") or 0),
        "l": [_mark(x) for x in state.get("last_over_timeline") or []][:12] if state["over_runs"] else [],
        "or": [int(x) for x in state["over_runs"]], "ow": [int(x) for x in state["over_wkts"]],
        "crr": f"{cm.current_run_rate(state):.2f}", "w": win, "p": projected, "par": par,
        "out": None, "c": None, "gor": None,
    }
    if state["fow"]:
        runs, wickets, name, when = state["fow"][-1]
        view["out"] = [_latin(name, "Batter"), f"{runs}/{wickets}", str(when)]
    chase = cm.chase(state)
    if chase:
        same = score_projection.compare_innings(state)
        then = [same["inn1"]["runs"], same["inn1"]["wkts"]] if same else None
        theirs = len(state.get("inn1_over_runs") or [])
        if theirs and cm.balls_bowled(state) >= theirs * 6:
            # Their innings was over by this stage, so they stood at their total.
            then = [int(state["inn1_runs"]), int(state["inn1_wickets"])]
        view["gor"] = [int(x) for x in state.get("inn1_over_runs") or []]
        view["inn1"] = [int(state["inn1_runs"]), int(state["inn1_wickets"]), str(state["inn1_overs"])]
        view["c"] = {"need": int(chase["runs_required"]), "balls": int(chase["balls_remaining"]),
                     "rrr": f"{chase['rrr']:.2f}", "target": int(state["target"]),
                     "then": then}
    return view


def innings_view(state, *, colours, title=""):
    """An innings just finished: every batter's stay, and the bowling."""
    from services import cipl_match as cm
    order, bats, bowls = state["batting_order"], state["bat_stats"], state["bowl_stats"]
    fow = {name: str(when) for _, _, name, when in state["fow"]}
    total, wickets = int(state["total_runs"]), int(state["total_wickets"])
    overs = str(cm.format_overs(state))

    def ball(when):
        whole, _, part = when.partition(".")
        return int(whole) * 6 + int(part or 0)
    end, ins, rows, waiting = ball(overs), [0, 0], [], []
    # Everyone below this place in the order went in, even if they faced nothing.
    went_in = int(state.get("next_batsman_idx") or 0)
    for place, player in enumerate(order):
        row = bats.get(str(player["roster_id"])) or {}
        if not (place < went_in or row.get("balls") or row.get("out")):
            waiting.append(_latin(player["name"]))
            continue
        # The next batter walks in when the first of the two in the middle goes.
        came = ins.pop(0) if ins else end
        left = ball(fow[player["name"]]) if player["name"] in fow else end
        ins = sorted(ins + [left])
        rows.append({**_batter(state, player), "in": came, "to": left,
                     "how": _latin(row.get("dismissal") or row.get("how_out"), "out") if row.get("out") else None})
    attack = [_bowler(state, p) for p in state["bowl_xi"]
              if (bowls.get(str(p["roster_id"])) or {}).get("balls")]
    attack.sort(key=lambda b: (-b["w"], b["r"] / b["b"]))
    extras = total - sum(r["r"] for r in rows)
    return {"t": title, "colours": colours,
            "a": [_latin(state["bat_team_code"], "BAT"), _latin(state["bat_team_name"], "Batting side")],
            "b": [_latin(state["bowl_team_code"], "BOWL"), _latin(state["bowl_team_name"], "Bowling side")],
            "all": wickets >= int(state.get("wicket_limit") or 10),
            "s": [total, wickets], "ov": overs, "n": int(state["overs"]), "rows": rows, "dnb": waiting,
            "bowl": attack[:8], "x": extras, "rr": f"{total / end * 6:.2f}" if end else "0.00"}


# ── Pieces ───────────────────────────────────────────────────────────────

@lru_cache(maxsize=128)
def _font(kind, size):
    return ImageFont.truetype(str(FONTS / f"{_FILES[kind]}.ttf"), size)


def _rgb(value):
    value = str(value).lstrip("#")
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))


def _mix(a, b, part):
    return tuple(round(x + (y - x) * part) for x, y in zip(a, b))


def _light(colour):
    return .299 * colour[0] + .587 * colour[1] + .114 * colour[2]


def _on(colour):
    return INK if _light(colour) > 150 else WHITE


def paints(colours):
    """Two sides' colours, moved apart when they would read as one."""
    a, b = _rgb(colours[0]), _rgb(colours[1])
    if sum(abs(x - y) for x, y in zip(a, b)) < 130:
        b = max(((232, 236, 240), (36, 44, 58), GOLD), key=lambda c: sum(abs(x - y) for x, y in zip(a, c)))
    return a, b


def _bright(colour):
    """A side's colour as it must be to show up on the dark."""
    while _light(colour) < 92:
        colour = _mix(colour, WHITE, .16)
    return colour


def _write(draw, x, y, text, kind, size, fill, *, anchor="ls", width=None):
    """Draw text, shrinking then trimming it to ``width``. Returns its width."""
    text, least = str(text), int(size * (.5 if kind == "name" else .7))
    while width and size > least and _font(kind, size).getlength(text) > width:
        size -= 2
    font = _font(kind, size)
    if width and font.getlength(text) > width:
        while text and font.getlength(text + "…") > width:
            text = text[:-1]
        text = text.rstrip() + "…"
    draw.text((x, y), text, font=font, fill=fill, anchor=anchor)
    return font.getlength(text)


def _runs_of(draw, x, y, parts, *, gap=12, anchor="ls"):
    """Several ``(text, kind, size, fill)`` on one baseline. Returns the end."""
    wide = sum(_font(k, s).getlength(str(t)) for t, k, s, _ in parts) + gap * (len(parts) - 1)
    x = x - wide if anchor == "rs" else x
    for text, kind, size, fill in parts:
        x += _write(draw, x, y, text, kind, size, fill) + gap
    return x - gap


def _smooth(image, box, fill, paint, alpha=255):
    """Fill the shape ``paint`` draws in ``box``, with clean edges."""
    over, left, top = 3, int(box[0]), int(box[1])
    w, h = int(box[2] - left) + 2, int(box[3] - top) + 2
    mask = Image.new("L", (w * over, h * over), 0)
    paint(ImageDraw.Draw(mask), lambda x, y: ((x - left) * over, (y - top) * over), alpha)
    image.paste(fill, (left, top), mask.resize((w, h), Image.BILINEAR))


def _shape(image, points, fill, alpha=255):
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    _smooth(image, (min(xs), min(ys), max(xs), max(ys)), fill,
            lambda d, at, a: d.polygon([at(*p) for p in points], fill=a), alpha)


def _disc(image, x, y, r, fill, alpha=255):
    _smooth(image, (x - r, y - r, x + r, y + r), fill,
            lambda d, at, a: d.ellipse((*at(x - r, y - r), *at(x + r, y + r)), fill=a), alpha)


def _plate(image, box, fill, alpha=255):
    """A panel with one clipped corner."""
    left, top, right, bottom = box
    _shape(image, [(left, top), (right - 22, top), (right, top + 22), (right, bottom), (left, bottom)], fill, alpha)


@lru_cache(maxsize=4)
def _turf(height, seed=3):
    """Mown grass under lights: stripes along the pitch, brighter in the middle."""
    rng = np.random.default_rng(seed)
    y, x = np.mgrid[0:height, 0:WIDTH].astype(np.float32)
    stripe = (((x - WIDTH / 2 + 64) // 128) % 2) * .16 + .84
    fall = 1.12 - .5 * np.hypot((x - WIDTH / 2) / (WIDTH * .62), (y - height / 2) / (height * .95))
    grain = rng.normal(0, .055, (height // 2 + 1, WIDTH // 2)).repeat(2, 0).repeat(2, 1)[:height]
    shade = np.clip(stripe * fall * (1 + grain), 0, 1.3)[..., None]
    return Image.fromarray(np.clip(np.array((26, 92, 54), np.float32) * shade, 0, 255).astype(np.uint8))


@lru_cache(maxsize=16)
def _pitch(kind, width, height):
    """The strip itself: colour, dust, cracks and grass for its surface."""
    colour, speckle, cracks, grass = SURFACES.get(kind, SURFACES["Even"])
    rng, dice = np.random.default_rng(len(kind) * 7 + ord(kind[0])), random.Random(kind)
    y, x = np.mgrid[0:height, 0:width].astype(np.float32)
    base = np.ones((height, width, 3), np.float32) * np.array(colour, np.float32)
    base += rng.normal(0, speckle, (height, width))[..., None]
    base += rng.normal(0, 5, width)[None, :, None]                      # the roller
    worn = np.exp(-((x - width / 2) / (width * .3)) ** 2) * 14
    base += worn[..., None]
    if grass:
        small = Image.fromarray((rng.random((height // 14 + 1, width // 14 + 1)) * 255).astype(np.uint8))
        patch = np.asarray(small.resize((width, height), Image.BICUBIC), np.float32) / 255
        blades = np.clip(patch * 1.5 - .4, 0, 1) * grass * (.75 + rng.random((height, width)) * .4)
        base += (np.array((74, 128, 60), np.float32) - base) * np.clip(blades, 0, 1)[..., None]
    edge = np.minimum(np.minimum(x, width - 1 - x) / 10, 1)[..., None]
    image = Image.fromarray(np.clip(base * (.78 + .22 * edge), 0, 255).astype(np.uint8))
    draw = ImageDraw.Draw(image, "RGBA")
    for _ in range(cracks):
        at = [dice.uniform(0, width), dice.uniform(0, height)]
        turn, line = dice.uniform(0, 6.3), [tuple(at)]
        for _ in range(dice.randint(4, 9)):
            turn += dice.uniform(-.8, .8)
            at = [at[0] + np.cos(turn) * 15, at[1] + np.sin(turn) * 15]
            line.append(tuple(at))
        draw.line(line, fill=(82, 54, 30, 170), width=2)
    return image


@lru_cache(maxsize=128)
def _ball(size, colour, text):
    """A cricket ball lit from the top left, with its result on it."""
    big = size * 3
    y, x = np.mgrid[0:big, 0:big].astype(np.float32)
    u, v = (x - big / 2) / (big / 2), (y - big / 2) / (big / 2)
    rr = u * u + v * v
    z = np.sqrt(np.clip(1 - rr, 0, 1))
    lit = np.clip(-.45 * u - .55 * v + .7 * z, 0, 1)
    rgb = np.array(colour, np.float32) * (.42 + .72 * lit)[..., None] + (lit ** 18 * 120)[..., None]
    alpha = np.where(rr <= 1, 255, 0)
    image = Image.fromarray(np.dstack([np.clip(rgb, 0, 255), alpha]).astype(np.uint8), "RGBA")
    draw, thread = ImageDraw.Draw(image), _mix(colour, WHITE if _light(colour) < 150 else INK, .5) + (190,)
    for reach in (.70, .80, .90):        # the seam: three close rows, round one side
        for step in range(-8, 9):
            v0 = step / 10.5
            px = big / 2 * (1 + reach * np.sqrt(1 - v0 * v0) * .97)
            py = big / 2 * (1 + v0)
            draw.line((px, py - big * .018, px, py + big * .018), fill=thread, width=max(3, big // 70))
    if text == "•":
        r = big * .1
        draw.ellipse((big / 2 - r, big / 2 - r, big / 2 + r, big / 2 + r), fill=_on(colour))
    else:
        font = _font("figure", int(big * (.72 if len(text) == 1 else .42 if len(text) < 3 else .32)))
        draw.text((big / 2, big / 2), text, font=font, fill=_on(colour), anchor="mm")
    return image.resize((size, size), Image.LANCZOS)


def _balls(image, balls, x, top, bottom):
    """The last over laid down the pitch, first ball nearest the top."""
    n = len(balls)
    rows = max(n, 6)
    step = (bottom - top) / rows
    size, sway = (76, 50) if rows <= 6 else (max(48, 76 - (rows - 6) * 5), 54)
    spots = [(x + (-sway if i % 2 == 0 else sway), top + step * (i + .5)) for i in range(n)]
    for (cx, cy), ball in zip(spots, balls):
        out = ball == "W" or ball.endswith("+W")
        colour = (RED if out else BLUE if ball == "4" else PURPLE if ball == "6" else
                  (72, 80, 84) if ball == "0" else (242, 240, 232))
        shadow = Image.new("L", (size + 40, size + 40), 0)
        ImageDraw.Draw(shadow).ellipse((26, 32, size + 24, size + 28), fill=130)
        image.paste((50, 32, 16), (int(cx - size / 2 - 14), int(cy - size / 2 - 14)),
                    shadow.filter(ImageFilter.GaussianBlur(6)))
        text = "•" if ball == "0" else "W" if out else ball.upper()
        art = _ball(size, colour, text)
        image.paste(art, (int(cx - size / 2), int(cy - size / 2)), art)


def _crest(image, cx, cy, size, code, colour, logo=None):
    """The side's logo on a white disc, or its code when it has none."""
    _disc(image, cx, cy, size / 2, WHITE)
    if logo is not None:
        logo = ImageOps.contain(logo.convert("RGBA"), (int(size * .76),) * 2, Image.LANCZOS)
        image.paste(logo, (int(cx - logo.width / 2), int(cy - logo.height / 2)), logo)
        return
    ink = colour if _light(colour) < 130 else _mix(colour, INK, .74)
    _write(ImageDraw.Draw(image), cx, cy + 1, code[:5], "figure", int(size * .5), ink, anchor="mm", width=size * .8)


def _slab(size, colour, seed):
    """A side's half of the header: its colour with stadium light across it."""
    w, h = size
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    beam = np.zeros((h, w), np.float32)
    for at, wide, power in ((.16, 74, .16), (.36, 34, .12), (.62, 110, .1), (.9, 46, .15)):
        near = at if seed else 1 - at
        lean = (h - y) * (.5 if seed else -.5)
        beam += np.clip(1 - np.abs(x - near * w - lean) / wide, 0, 1) * power
    shade = (1.02 - .34 * y / h)[..., None]
    base = np.array(colour, np.float32) * shade
    base += (255 - base) * beam[..., None]
    return Image.fromarray(np.clip(base, 0, 255).astype(np.uint8))


def _team(draw, x, y, name, fill, anchor, width):
    """A side's name on one line, or two when that keeps it larger."""
    words = name.upper().split()
    font, whole = _font("name", 58), " ".join(words)
    if len(words) < 2:
        return _write(draw, x, y + 22, whole, "name", 58, fill, anchor=anchor, width=width)
    pairs = [(" ".join(words[:i]), " ".join(words[i:])) for i in range(1, len(words))]
    pair = min(pairs, key=lambda p: max(font.getlength(line) for line in p))
    for step, line in enumerate(pair):
        _write(draw, x, y + step * 54, line, "name", 58, fill, anchor=anchor, width=width)


def _header(image, view, a, b, logos, middle, under):
    """Two sides facing each other across the score."""
    image.paste(_slab((WIDTH // 2, HEAD), a, 1), (0, 0))
    image.paste(_slab((WIDTH // 2, HEAD), b, 0), (WIDTH // 2, 0))
    plate = [(388, 0), (892, 0), (836, HEAD), (444, HEAD)]
    _shape(image, [(p + (14 if p > 640 else -14), q) for p, q in plate], WHITE, 70)
    _shape(image, plate, NIGHT)
    draw = ImageDraw.Draw(image)
    _crest(image, 98, 94, 128, view["a"][0], a, logos[0])
    _crest(image, WIDTH - 98, 94, 128, view["b"][0], b, logos[1])
    _team(draw, 178, 84, view["a"][1], _on(a), "ls", 208)
    _team(draw, WIDTH - 178, 84, view["b"][1], _on(b), "rs", 208)
    _write(draw, 640, 170, f"{view['s'][0]}/{view['s'][1]}", "figure", 184, WHITE, anchor="ms", width=404)
    _runs_of(draw, 640 - sum(_font(k, s).getlength(str(t)) for t, k, s, _ in middle) / 2 - 6 * (len(middle) - 1),
             226, middle)
    _runs_of(draw, 34, 232, [(*p, _on(a)) for p in under[0]])
    _runs_of(draw, WIDTH - 34, 232, [(*p, _on(b)) for p in under[1]], anchor="rs")


# ── The live board ───────────────────────────────────────────────────────

def _chase_strip(image, view, a, b, top):
    """Where the innings is heading, as a race along one track."""
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, top, WIDTH, top + CHASE), fill=NIGHT)
    runs, chase = view["s"][0], view["c"]
    left, right, line = 34, WIDTH - 34, top + 91
    mine, ghost = _bright(a), _bright(b)
    rates = [("RUN RATE", "text", 34, DIM), (view["crr"], "figure", 56, WHITE)]
    marks = []                          # (runs, words, colour) under the track
    if chase:
        end = chase["target"]
        words = [("NEED", "figure", 56, SOFT), (chase["need"], "figure", 80, GOLD),
                 ("FROM", "figure", 56, SOFT), (chase["balls"], "figure", 80, WHITE),
                 ("BALL" if chase["balls"] == 1 else "BALLS", "figure", 56, SOFT)]
        rates = [("NEEDED", "text", 34, DIM), (chase["rrr"], "figure", 56, GOLD), (" ", "text", 20, DIM)] + rates
        if chase["then"]:
            then, down = chase["then"]
            marks.append((then, f"{view['b'][0]} WERE {then}{'' if down is None else f'/{down}'} HERE", ghost))
        tail = f"TARGET {end}"
    elif view["p"]:
        end = int(max(view["p"], view["par"] or 0) * 1.08)
        words = [("HEADING FOR", "figure", 56, SOFT), (view["p"], "figure", 80, GOLD)]
        if view["par"]:
            marks.append((view["par"], f"PAR ON THIS PITCH {view['par']}", GOLD))
        tail = ""
    else:
        end, words, rates, tail = 1, [("FIRST BALL COMING UP", "figure", 66, WHITE)], [], ""
        if view["par"]:
            words = [("PAR ON THIS PITCH", "figure", 56, SOFT), (view["par"], "figure", 80, GOLD)]
            rates = [("FIRST BALL COMING UP", "text", 38, SOFT)]
    _runs_of(draw, left, top + 68, words, gap=14)
    if rates:
        _runs_of(draw, right, top + 66, rates, anchor="rs")
    at = lambda value: left + (right - left) * min(1, value / end)
    draw.rounded_rectangle((left, line - 8, right, line + 8), 8, fill=(38, 50, 46))
    if not chase and view["p"]:
        for x in range(int(at(runs)), int(at(view["p"])) - 8, 22):    # still to come
            draw.rectangle((x, line - 3, x + 11, line + 3), fill=_mix(NIGHT, mine, .7))
    if runs:
        draw.rounded_rectangle((left, line - 8, max(at(runs), left + 16), line + 8), 8, fill=mine)
        _disc(image, at(runs), line, 15, WHITE)
        _disc(image, at(runs), line, 10, mine)
    draw = ImageDraw.Draw(image)
    room = right - (_write(draw, right, top + 144, tail, "text", 32, SOFT, anchor="rs") + 30 if tail else 0)
    lead = left
    if chase and chase["then"]:
        gap = runs - chase["then"][0]
        said = f"{gap} AHEAD" if gap > 0 else f"{-gap} BEHIND" if gap else "LEVEL"
        lead += _write(draw, left, top + 144, said, "figure", 36, GREEN if gap >= 0 else (255, 108, 98)) + 26
    for value, words, colour in marks:
        x = at(value)
        _shape(image, [(x - 11, line + 24), (x + 11, line + 24), (x, line + 9)], colour)
        draw = ImageDraw.Draw(image)
        draw.line((x, line - 11, x, line + 11), fill=colour, width=4)
        wide = _font("text", 32).getlength(words)
        _write(draw, max(lead, min(x - wide / 2, room - wide)), top + 144, words, "text", 32, colour)


def _chip(image, x, y, text, fill, ink, *, size=32, anchor="ls"):
    """A small label. ``y`` is the text's baseline. Returns its width."""
    wide = _font("name", size).getlength(text) + 22
    x = x - wide if anchor == "rs" else x
    box = (x, y - size * .86, x + wide, y + size * .22)
    _smooth(image, box, fill, lambda d, at, a: d.rounded_rectangle((*at(*box[:2]), *at(*box[2:])), 18, fill=a))
    _write(ImageDraw.Draw(image), x + 11, y, text, "name", size, ink)
    return wide


def _person(image, box, who, figure, facts, colour, *, main, chip, tag=None):
    """One player: name and rating, a big figure, and the facts under it."""
    left, top, right, bottom = box
    tall = bottom - top
    _plate(image, box, colour if main else PLATE, 255 if main else 214)
    ink = _on(colour) if main else WHITE
    faint = _mix(ink, colour, .2) if main else SOFT
    draw = ImageDraw.Draw(image)
    size = 116 if main else 76
    used = _write(draw, right - 20, top + tall / 2 + size * .36, figure, "figure", size, ink, anchor="rs")
    room = right - 20 - used - 22 - (left + 20)
    line = top + (72 if main else 56)
    _write(draw, left + 20, line, who["n"].upper(), "name", 62 if main else 50, ink, width=room)
    below = bottom - (28 if main else 20)
    x = left + 20
    if who["rt"]:
        x += _chip(image, x, below, f"{chip} {who['rt']}", ink if main else (44, 70, 57),
                   colour if main and _light(colour) < 130 else WHITE if main and ink == INK else
                   INK if main else WHITE, size=32) + 14
    _write(ImageDraw.Draw(image), x, below, facts, "text", 34, faint, width=left + 20 + room - x)
    if tag:
        blends = sum(abs(x - y) for x, y in zip(colour, GOLD)) < 160
        _chip(image, left + 20, top + 122, tag, INK if blends else GOLD, GOLD if blends else INK, size=36)


def _striker_facts(p):
    rate = f"SR {p['r'] / p['b'] * 100:.0f}" if p["b"] else "NEW IN"
    return f"{p['b']} BALL{'' if p['b'] == 1 else 'S'}   {rate}"


def _field(image, view, a, b, top):
    ground = _turf(FIELD).copy()
    ImageDraw.Draw(ground, "RGBA").ellipse((190, -190, 1090, FIELD + 190), outline=(255, 255, 255, 58), width=4)
    image.paste(ground, (0, top))
    draw = ImageDraw.Draw(image, "RGBA")
    # The strip, its creases and both sets of stumps.
    wide, x0, x1 = 232, 640 - 116, 640 + 116
    draw.rectangle((x0 - 12, top, x1 + 12, top + FIELD), fill=(8, 30, 16, 90))
    image.paste(_pitch(view["pitch"], wide, FIELD), (x0, top))
    draw = ImageDraw.Draw(image, "RGBA")
    for crease, stumps in ((top + 76, top + 58), (top + FIELD - 78, top + FIELD - 60)):
        draw.line((x0 + 6, crease, x1 - 6, crease), fill=(255, 255, 255, 235), width=5)
        for i in (-1, 0, 1):
            draw.ellipse((640 + i * 15 - 6, stumps - 3, 640 + i * 15 + 7, stumps + 10), fill=(60, 36, 14, 130))
            draw.ellipse((640 + i * 15 - 6, stumps - 7, 640 + i * 15 + 6, stumps + 5), fill=(250, 232, 190, 255))
    if view["l"]:
        _balls(image, view["l"], 640, top + 80, top + FIELD - 82)
    total = f"OVER {len(view['or'])}: {view['or'][-1]} RUN{'' if view['or'][-1] == 1 else 'S'}" if view["or"] else "OVER 1"
    draw = ImageDraw.Draw(image)
    _write(draw, 640, top + 37, total, "figure", 40, INK, anchor="ms", width=214)
    _write(draw, 640, top + FIELD - 15, f"{view['pitch'].upper()} PITCH", "figure", 34, INK, anchor="ms", width=214)

    y, left, right = top + 14, (24, 500), (780, 1256)
    one, two = [*view["bat"], None][:2]
    tag = "HUNDRED" if one["r"] >= 100 else "FIFTY" if one["r"] >= 50 else None
    _person(image, (left[0], y, left[1], y + 190), one, one["r"], _striker_facts(one), a, main=True, chip="BAT", tag=tag)
    if two:
        _person(image, (left[0], y + 202, left[1], y + 338), two, two["r"], _striker_facts(two), a, main=False, chip="BAT")
    else:
        _plate(image, (left[0], y + 202, left[1], y + 338), PLATE, 214)
        _write(ImageDraw.Draw(image), left[0] + 20, y + 284, "Last batter, on their own", "text", 40, SOFT)
    runs, balls = view["ps"]
    boundaries = sum(p["4"] for p in view["bat"]), sum(p["6"] for p in view["bat"])
    _plate(image, (left[0], y + 350, left[1], y + 448), PLATE, 214)
    _facts(image, left[0], y + 350, left[1] - left[0],
           [("PARTNERSHIP", f"{runs} ({balls})"), ("THEIR 4s", boundaries[0]), ("THEIR 6s", boundaries[1])])

    for i in range(2):
        box = (right[0], y, right[1], y + 190) if i == 0 else (right[0], y + 202, right[1], y + 338)
        if i >= len(view["bowl"]):
            _plate(image, box, PLATE, 214)
            words = "Nobody has bowled yet" if i == 0 else "First change to come"
            _write(ImageDraw.Draw(image), box[0] + 20, (box[1] + box[3]) / 2 + 14, words, "text", 40, SOFT)
            continue
        p = view["bowl"][i]
        econ = f"ECON {p['r'] / p['b'] * 6:.1f}" if p["b"] else "YET TO BOWL"
        facts = f"{_overs(p['b'])} OV   {econ}" if p["b"] else econ
        _person(image, box, p, f"{p['w']}/{p['r']}", facts, b, main=i == 0 and view["now"], chip="BOWL")
        if i == 0 and p["b"]:
            on = _on(b) if view["now"] else SOFT
            _write(ImageDraw.Draw(image), box[0] + 20, y + 118, f"{p['d']} DOT BALL{'' if p['d'] == 1 else 'S'}", "text", 34, on)
    _plate(image, (right[0], y + 350, right[1], y + 448), PLATE, 214)
    out = view["out"]
    _facts(image, right[0], y + 350, right[1] - right[0],
           [("LAST OUT", out[0].upper()), ("AT", f"{out[1]} ({out[2]})")] if out else
           [("LAST OUT", "NO WICKET YET"), ("EXTRAS", view["x"])], first=.62)


def _facts(image, left, top, width, items, first=.46):
    draw = ImageDraw.Draw(image)
    spots = [0, first] if len(items) == 2 else [0, first, first + (1 - first) / 2]
    for i, ((label, value), spot) in enumerate(zip(items, spots)):
        x = left + 20 + (width - 20) * spot
        room = (width - 20) * ((spots + [1])[i + 1] - spot) - 16
        _write(draw, x, top + 36, label, "text", 28, DIM, width=room)
        _write(draw, x, top + 82, value, "name", 46, WHITE, width=room)


def _over_bars(image, view, a, b, top):
    """Runs in every over, with the other side's innings standing behind."""
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, top, WIDTH, top + OVERS), fill=NIGHT)
    left, right, base, tall = 34, WIDTH - 34, top + 132, 78
    mine, ghost = _bright(a), _bright(b)
    x = left + _write(draw, left, top + 38, "RUNS EACH OVER", "text", 32, SOFT) + 30
    if view["gor"]:
        draw.rectangle((x, top + 16, x + 22, top + 38), fill=mine)
        x += 32 + _write(draw, x + 32, top + 38, view["a"][0], "text", 32, SOFT) + 26
        draw.rectangle((x, top + 17, x + 21, top + 37), outline=ghost, width=3)
        _write(draw, x + 32, top + 38, view["b"][0], "text", 32, SOFT)
    if view["or"]:
        _runs_of(draw, right, top + 38, [("BEST", "text", 32, SOFT), (max(view["or"]), "figure", 40, WHITE)], anchor="rs")
    n, peak = view["n"], max([14, *view["or"], *(view["gor"] or [])])
    step = (right - left) / n
    wide = step * .74
    for i in range(n):
        x = left + i * step
        draw.rectangle((x, base - 2, x + wide, base), fill=(52, 66, 60))
        if view["gor"] and i < len(view["gor"]):
            y = base - max(4, tall * view["gor"][i] / peak)
            draw.rectangle((x, y, x + wide, base), fill=_mix(NIGHT, ghost, .16), outline=_mix(NIGHT, ghost, .72), width=2)
        if i < len(view["or"]):
            y = base - max(4, tall * view["or"][i] / peak)
            inset = wide * .16 if view["gor"] else 0
            draw.rectangle((x + inset, y, x + wide - inset, base), fill=mine)
            for w in range(min(3, view["ow"][i])):
                _disc(image, x + wide / 2, y - 9 - w * 15, 6, RED)
            draw = ImageDraw.Draw(image)
        if i == view["o"] - 1:           # the over about to be bowled
            _shape(image, [(x + wide / 2 - 10, base + 20), (x + wide / 2 + 10, base + 20), (x + wide / 2, base + 5)], GOLD)
            draw = ImageDraw.Draw(image)
        elif (i + 1) % 5 == 0:
            _write(draw, x + wide / 2, base + 28, i + 1, "text", 26, DIM, anchor="ms")


def _turn(image, view, a, b, top):
    """Whose pick it is, pointing at the buttons under the picture."""
    colour, code = (a, view["a"][0]) if view["turn"] == BAT else (b, view["b"][0])
    words = {BOWLER: f"PICK A BOWLER FOR OVER {view['o']}", PLAN: f"PICK YOUR BOWLING PLAN FOR OVER {view['o']}",
             BAT: f"PICK YOUR BATTING APPROACH FOR OVER {view['o']}"}[view["turn"]]
    image.paste(_slab((WIDTH, TURN), colour, 1), (0, top))
    draw, ink = ImageDraw.Draw(image), _on(colour)
    full = f"{code}, {words}"
    wide = min(_font("figure", 60).getlength(full), 1000)
    _write(draw, 640, top + 69, full, "figure", 60, ink, anchor="ms", width=1000)
    for x in (640 - wide / 2 - 62, 640 + wide / 2 + 62):
        for drop in (0, 22):
            y = top + 28 + drop
            _shape(image, [(x - 24, y), (x, y + 17), (x + 24, y), (x + 24, y + 11), (x, y + 28), (x - 24, y + 11)], ink)


def render_live(view, logos=(None, None)):
    a, b = paints(view["colours"])
    turn = TURN if view["turn"] else 0
    image = Image.new("RGB", (WIDTH, HEAD + CHASE + FIELD + OVERS + turn), NIGHT)
    middle = [("OVERS", "text", 32, SOFT), (f"{view['ov']}/{view['n']}", "figure", 40, WHITE)]
    if view["tag"]:
        middle.append((view["tag"].upper(), "figure", 35, (255, 108, 98) if view["tag"] == "Final over" else GOLD))
    big, small = ("figure", 62), ("text", 36)
    if view["c"]:
        mine, theirs = [("CHASING", *small)], [(f"({view['inn1'][2]})", *small), (f"{view['inn1'][0]}/{view['inn1'][1]}", *big)]
        if view["w"] is not None:
            mine = [(f"{view['w']}%", *big), ("TO WIN", *small)]
    else:
        mine, theirs = [("BATTING FIRST", "text", 40)], [("YET TO BAT", "text", 40)]
    _header(image, view, a, b, logos, middle, (mine, theirs))
    _chase_strip(image, view, a, b, HEAD)
    _field(image, view, a, b, HEAD + CHASE)
    _over_bars(image, view, a, b, HEAD + CHASE + FIELD)
    if turn:
        _turn(image, view, a, b, image.height - TURN)
    return image


# ── The finished innings ─────────────────────────────────────────────────

ROW = 78


def render_innings(view, logos=(None, None)):
    a, b = paints(view["colours"])
    rows, bowl = view["rows"], view["bowl"]
    lines = (len(bowl) + 1) // 2
    body = 58 + ROW * len(rows) + (46 if view["dnb"] else 0) + 44
    image = Image.new("RGB", (WIDTH, HEAD + body + 64 + lines * 72 + 20 + 92), NIGHT)
    all_out = view["all"]
    _header(image, view, a, b, logos,
            [("OVERS", "text", 36, SOFT), (view["ov"], "figure", 44, WHITE)]
            + ([("ALL OUT", "figure", 40, (255, 108, 98))] if all_out else []),
            ([(view["t"].upper() or "INNINGS", "text", 40)], [("BOWLING", "text", 40)]))
    image.paste(_turf(body), (0, HEAD))
    image.paste(NIGHT, (0, HEAD, WIDTH, HEAD + body), Image.new("L", (WIDTH, body), 120))
    draw = ImageDraw.Draw(image, "RGBA")
    top, x0, x1 = HEAD + 58, 470, 830
    balls = max(view["n"] * 6, 1)
    at = lambda ball: x0 + (x1 - x0) * ball / balls
    marks = range(0, view["n"] + 1, 5 if view["n"] <= 25 else 10)
    _write(draw, 34, HEAD + 42, "BATTER", "text", 30, SOFT)
    _write(draw, at(0) - 8, HEAD + 42, "TIME AT THE CREASE", "text", 30, SOFT)
    cols = ((926, "R"), (1006, "B"), (1076, "4s"), (1146, "6s"), (1246, "SR"))
    for x, label in cols:
        _write(draw, x, HEAD + 42, label, "text", 30, SOFT, anchor="rs")
    best = max(rows, key=lambda r: (r["r"], -r["b"])) if rows else None
    for i, row in enumerate(rows):
        y = top + i * ROW
        if i % 2 == 0:
            draw.rectangle((0, y, WIDTH, y + ROW), fill=(255, 255, 255, 13))
        if row is best and row["r"]:
            draw.rectangle((0, y, WIDTH, y + ROW), fill=(*GOLD, 44))
    for over in marks:
        draw.line((at(over * 6), top, at(over * 6), top + ROW * len(rows)), fill=(255, 255, 255, 34), width=2)
    mine = _bright(a)
    for i, row in enumerate(rows):
        y = top + i * ROW
        draw = ImageDraw.Draw(image, "RGBA")
        _write(draw, 34, y + 40, row["n"].upper(), "name", 44, WHITE, width=410)
        if row["how"]:
            _write(draw, 34, y + 69, row["how"], "text", 27, SOFT, width=410)
        else:
            _write(draw, 34, y + 69, "not out", "text", 27, GREEN)
        start, end = at(row["in"]), max(at(row["to"]), at(row["in"]) + 8)
        draw.rectangle((start, y + 28, end, y + 50), fill=mine)
        if row["how"]:
            _disc(image, end, y + 39, 11, RED)
        else:
            _shape(image, [(end, y + 22), (end + 20, y + 39), (end, y + 56)], mine)
        draw = ImageDraw.Draw(image)
        gold = row is best and row["r"]
        _write(draw, 926, y + 56, row["r"], "figure", 58, GOLD if gold else WHITE, anchor="rs")
        rate = f"{row['r'] / row['b'] * 100:.0f}" if row["b"] else "–"
        for x, value, strong in ((1006, row["b"], True), (1076, row["4"], row["4"]), (1146, row["6"], row["6"]),
                                 (1246, rate, True)):
            _write(draw, x, y + 52, value, "text", 38, SOFT if strong else (92, 112, 102), anchor="rs")
    y = top + ROW * len(rows)
    for over in marks[1:]:
        _write(draw, at(over * 6), y + 34, over, "text", 28, DIM, anchor="ms")
    _write(draw, at(0), y + 34, "Over", "text", 28, DIM, anchor="ms")
    if view["dnb"]:
        _write(draw, 34, y + 74, "Did not bat: " + ", ".join(view["dnb"]), "text", 30, SOFT, width=1210)
    # The attack, best figures first, two to a line.
    y = HEAD + body
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, y, WIDTH, image.height), fill=NIGHT)
    _write(draw, 34, y + 46, f"{view['b'][0]} BOWLING", "text", 32, SOFT)
    for i, p in enumerate(bowl):
        left, line = (24, 646)[i % 2], y + 64 + (i // 2) * 72
        lead = i == 0 and p["w"]
        _plate(image, (left, line, left + 610, line + 62), _mix(b, NIGHT, .12) if lead else (22, 34, 29))
        ink = _on(b) if lead else WHITE
        draw = ImageDraw.Draw(image)
        faint = ink if lead else SOFT
        used = _write(draw, left + 584, line + 44, f"{_overs(p['b'])} ov   {p['r'] / p['b'] * 6:.1f}", "text", 32, faint, anchor="rs")
        _write(draw, left + 400, line + 49, f"{p['w']}/{p['r']}", "figure", 50, ink, anchor="rs")
        _write(draw, left + 18, line + 46, p["n"].upper(), "name", 42, ink, width=270)
    y = image.height - 92
    image.paste(_slab((WIDTH, 92), a, 1), (0, y))
    draw, ink = ImageDraw.Draw(image), _on(a)
    _runs_of(draw, 34, y + 65, [("EXTRAS", "text", 36, ink), (view["x"], "figure", 54, ink), ("  RUN RATE", "text", 36, ink),
                                (view["rr"], "figure", 54, ink)])
    _runs_of(draw, WIDTH - 34, y + 68, [("TOTAL", "text", 40, ink), (f"{view['s'][0]}/{view['s'][1]}", "figure", 74, ink)], anchor="rs")
    return image
