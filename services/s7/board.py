"""The Match Approach board for a Season 7 tournament match.

The figures, the signed link and the upload are the league board's
(``services/cipl_card_image.py`` and ``services/ispl_card_image.py``); this
module says which matches get the Season 7 drawing, and draws it.
"""

import logging
import time

from PIL import Image, ImageDraw

from services import cipl_card_image as league
from services.cipl_card_image import BAT, BOWLER, INNINGS, LIVE, PLAN
from services.s7 import brand as B, link

logger = logging.getLogger(__name__)
MODE = "s7"
#: Bumped when the drawing changes, so Telegram does not reuse an old picture.
VERSION = 2
W = 1280
PICKS = {BOWLER: "PICK A BOWLER FOR OVER {}", PLAN: "PICK YOUR BOWLING PLAN", BAT: "PICK YOUR BATTING APPROACH"}


# ── Which matches, and whose colours ─────────────────────────────────

def applies(state):
    """A tournament match in the chat, six-ball overs, up to 20 of them."""
    return (bool(state) and state.get("mode") == "cipl_approach" and bool(state.get("tournament_id"))
            and state.get("play_mode") != "app" and state.get("ball_format", "T20") == "T20"
            and int(state.get("overs") or 20) <= league.MOST_OVERS
            and not any(state.get(key) for key in (
                "ispl", "threetc", "threetc_board", "mtest", "is_letsplay", "mode_name", "official_event",
                "t20_championship", "standalone_super_over")))


def wanted(state):
    return applies(state) and link.uses(state["tournament_id"])


_sides = {}         # (tournament, team name) -> (when to read again, colour, has a logo)


def _key(state, which):
    return int(state["tournament_id"]), str(state.get(f"{which}_team_name") or "")


def prepare(state):
    """Read the setting, and colours of sides that aren't season franchises. Blocking."""
    if not applies(state) or not link.uses(state["tournament_id"], read=True):
        return
    now = time.monotonic()
    stale = [key for key in {_key(state, "bat"), _key(state, "bowl")}
             if not B.franchise(key[1]) and _sides.get(key, (0,))[0] <= now]
    if not stale:
        return
    from database import get_session
    from services import card_identity
    session = get_session()
    try:
        for tour, name in stale:
            _sides[tour, name] = (now + league.KEEP_SECONDS,
                                  card_identity.event_colour(session, team_name=name, tournament_id=tour))
    finally:
        session.close()
    if len(_sides) > 300:
        for key in [k for k, held in _sides.items() if held[0] <= now]:
            del _sides[key]


def _colours(state):
    from services.ispl_card_image import DEFAULT_COLOURS
    first = 0 if int(state.get("innings") or 1) == 1 else 1
    return [_sides.get(_key(state, which), (0, None))[1] or DEFAULT_COLOURS[(first + i) % 2]
            for i, which in enumerate(("bat", "bowl"))]


def _picture(state, build):
    from services.ispl_card_image import link as signed
    try:
        if not wanted(state):
            return None
        return signed({**build(_colours(state)), "m": MODE, "v": VERSION, "tid": int(state["tournament_id"])})
    except Exception:
        logger.exception("S7 board skipped")
        return None


def picture_url(state, turn=None):
    """The link naming this over's board, or None to use the plain card."""
    def build(colours):
        from services import score_projection
        ahead = score_projection.project_first_innings(state) or {}
        return {**league.live_view(state, turn, colours=colours, win=score_projection.chase_win_chance(state),
                                   projected=ahead.get("expected"), par=score_projection.pitch_par(state)), "is": LIVE}
    return _picture(state, build)


def break_url(state):
    """The link naming the innings that just ended. ``state`` is still in it."""
    return _picture(state, lambda colours: {**league.innings_view(state, colours=colours, title="End of the 1st innings"), "is": INNINGS,
                                            "or": [int(x) for x in state["over_runs"]], "ow": [int(x) for x in state["over_wkts"]]})


_logos = {}         # (tournament, team name) -> (when to read again, picture or None)


def _logo(tour, name):
    """A side's own logo when it isn't a season franchise. Blocking."""
    now, key = time.monotonic(), (tour, name)
    if _logos.get(key, (0,))[0] <= now:
        art = None
        try:
            from database import get_session
            from services import card_identity
            session = get_session()
            try:
                art = link.picture(card_identity.event_logo_png(session, team_name=name, tournament_id=tour), 320)
            finally:
                session.close()
        except Exception:
            logger.warning("S7 board: no logo for %s", name, exc_info=True)
        if len(_logos) > 200:
            _logos.clear()
        _logos[key] = (now + league.KEEP_SECONDS, art)
    return _logos[key][1]


def jpeg(view):
    if view.get("v") != VERSION:
        return None
    sides = []
    for which, colour in zip("ab", view["colours"]):
        code, name = view[which]
        logo = None if B.franchise(name) else _logo(view.get("tid"), name)
        sides.append(B.side(name, code=code, colour=colour, logo=logo))
    return B.jpeg((draw_innings if view.get("is") == INNINGS else draw_live)(view, *sides), 86)


# ── The seven ────────────────────────────────────────────────────────
#
# The season's 7 is the innings: one piece an over, lit when the over is bowled.
# Corners as (x, y) in the mark's own proportions.

BAR = ((95, 0), (470, 0)), ((38, 108), (255, 108))          # top edge, bottom edge
LEG = ((470, 0), (235, 435)), ((255, 108), (80, 435))       # outer edge, inner edge
SEVEN, LEFT, TOP = 1.36, 44, 48
QUIET = B.mix(B.NAVY, B.BLUE, .17)
RUNS = ((0, 92, 208), B.SKY, B.CYAN, B.PALE, B.WHITE)       # a maiden to 15 and more


def _point(edge, t):
    (x0, y0), (x1, y1) = edge
    return LEFT + (x0 + (x1 - x0) * t - 38) * SEVEN, TOP + (y0 + (y1 - y0) * t) * SEVEN


def pieces(overs):
    """The 7 as ``overs`` four-cornered pieces, from the start of the bar to the foot."""
    across = max(1, round(overs * .4)) if overs > 1 else 0
    out = []
    for (one, two), count in ((BAR, across), (LEG, overs - across)):
        gap = .011 if (one, two) == BAR else .0075
        for i in range(count):
            t0, t1 = i / count + (gap if i or (one, two) == LEG else 0), (i + 1) / count - (gap if i < count - 1 or (one, two) == BAR else 0)
            out.append((_point(one, t0), _point(one, t1), _point(two, t1), _point(two, t0)))
    return out


def _seven(image, view, overs):
    for i, (p, q, r, s) in enumerate(pieces(overs)):
        if i >= len(view["or"]):
            B.shape(image, [p, q, r, s], QUIET)
            if i == len(view["or"]) and view.get("turn"):       # the over being picked for
                ImageDraw.Draw(image).line([p, q, r, s, p], fill=B.WHITE, width=5, joint="curve")
            continue
        lit = B._ramp(RUNS, view["or"][i] / 15)
        B.shape(image, [p, q, r, s], lit)
        # Two facets to a piece; a wicket turns one of them pink.
        half = [p, q, r] if i % 2 else [q, r, s]
        B.shape(image, half, B.PINK if view["ow"][i] else B.mix(lit, B.BLUE, .18))


def _margin(y):
    """Where a line starts at ``y``: beside the 7, leaning with it."""
    return _point(LEG[0], 0)[0] + 64 - (y - TOP) * 235 / 435


# ── Around it ────────────────────────────────────────────────────────

RIGHT, FOOT, TALL = W - 52, 104, 838


def _top(image, view, a, b, over, of, line, aside=()):
    """The over inside the 7; the score, and one line that says where it stands."""
    B.lean(image, LEFT + 34, TOP + 236, "OVERS" if "ov" in view else "OVER", "name", 40, B.STRIP)
    B.lean(image, LEFT + 14, TOP + 340, over, "figure", 118, B.WHITE, width=150)
    B.lean(image, LEFT + 2, TOP + 386, of, "name", 40, B.DIM)
    x = _margin(92)
    x += B.lean(image, x, 92, view["a"][0], "figure", 54, B.WHITE) + 16
    x += B.lean(image, x, 92, "V", "name", 40, B.DIM) + 16
    B.lean(image, x, 92, view["b"][0], "figure", 54, B.DIM)
    B.crest(image, a, (RIGHT - 236, 44, RIGHT, 268))
    x = _margin(270)
    B.lean(image, x, 270, f"{view['s'][0]}/{view['s'][1]}", "figure", 214, B.WHITE, width=RIGHT - 262 - x)
    B.row(image, _margin(362), 362, line, slant=True)
    if aside:
        B.row(image, RIGHT, 362, aside, anchor="r", slant=True)


def _short(name, size, room):
    """The name, or its first letter and the surname when it is too long."""
    words = name.upper().split()
    if len(words) > 1 and B.font("name", size).getlength(" ".join(words)) > room:
        return f"{words[0][0]} {words[-1]}"
    return " ".join(words)


def _line(image, y, name, figure, small, *, ink=B.WHITE, side=None, x=None, right=RIGHT, size=50):
    """One person: a name, a figure and, quietly, what it took."""
    x = _margin(y) if x is None else x
    if side:
        B.bar(image, x - 26, y - size * .74, x - 16, y + 2, B.bright(side.colour), slip=8)
    small = f"({small})"
    B.write(image, right, y, small, "text", 36, B.SOFT, anchor="rs")
    edge = right - max(B.font("text", 36).getlength(small), 66) - 14
    used = B.lean(image, edge, y, figure, "figure", size + 8, ink, anchor="r")
    room = edge - used - 26 - x
    B.lean(image, x, y, _short(name, size, room), "name", size, ink, width=room)


def _rule(image, y):
    B.shape(image, [(_margin(y), y), (RIGHT, y), (RIGHT, y + 3), (_margin(y) - 2, y + 3)], B.mix(B.NAVY, B.BLUE, .32))


def _balls(image, view, y):
    """The last over, written small in the order it was bowled."""
    x = _margin(y)
    x += B.lean(image, x, y, "LAST OVER", "name", 40, B.DIM) + 30
    x = max(x, RIGHT - 64 * len(view["l"]))
    step = (RIGHT - x) / len(view["l"])
    for i, ball in enumerate(view["l"]):
        out = ball == "W" or ball.endswith("+W")
        text = "•" if ball == "0" else "W" if out else ball.upper()
        fill = B.PINK if out else B.STRIP if ball in ("4", "6") else B.DIM if ball == "0" else B.WHITE
        B.lean(image, x + (i + 1) * step - 4, y, text, "figure", 50 if len(text) == 1 else 36, fill, anchor="r", width=step - 6)


def _foot(image, words, fill):
    """The strip across the foot: whose turn it is, and the season."""
    y, ink = TALL - FOOT, B.on(fill)
    B.shape(image, [(0, y), (W, y), (W, TALL), (0, TALL)], fill)
    used = B.lean(image, RIGHT, y + 68, "CMU SEASON 7", "name", 42, B.mix(ink, fill, .3), anchor="r")
    B.lean(image, 48, y + 74, words, "figure", 60, ink, width=RIGHT - used - 90)


def draw_live(view, a, b):
    a, b = B.apart(a, b)
    image = Image.new("RGB", (W, TALL - (0 if view["turn"] else FOOT)), B.NAVY)
    _seven(image, view, view["n"])
    word, number = ("name", 48), ("figure", 72)
    chase, aside = view["c"], []
    if chase:
        line = [("NEED", *word, B.STRIP), (chase["need"], *number, B.WHITE), ("FROM", *word, B.STRIP), (chase["balls"], *number, B.WHITE)]
        if view["w"] is not None:
            aside = [(f"{view['w']}%", "figure", 50, B.WHITE), ("TO WIN", "name", 40, B.DIM)]
    elif view["p"]:
        line = [("HEADING FOR", *word, B.STRIP), (view["p"], *number, B.WHITE)]
        aside = [("PAR", "name", 40, B.DIM), (view["par"], "figure", 50, B.WHITE)] if view["par"] else []
    else:
        line = [("PAR ON THIS PITCH", *word, B.STRIP), (view["par"], *number, B.WHITE)] if view["par"] else [("FIRST BALL COMING UP", *word, B.STRIP)]
    _top(image, view, a, b, str(view["o"]), f"OF {view['n']}", line, aside)
    _rule(image, 398)
    y = 468
    for i, p in enumerate(view["bat"][:2]):
        _line(image, y, p["n"], str(p["r"]), str(p["b"]), ink=B.SOFT if i else B.WHITE, side=None if i else a)
        y += 62
    if view["bowl"]:
        p = view["bowl"][0]
        _line(image, y + 12, p["n"], f"{p['w']}/{p['r']}", league._overs(p["b"]), ink=B.WHITE if view["now"] else B.SOFT, side=b if view["now"] else None)
    if view["l"]:
        _balls(image, view, y + 80)
    if view["turn"]:
        who, code = (a, view["a"][0]) if view["turn"] == BAT else (b, view["b"][0])
        _foot(image, f"{code}, {PICKS[view['turn']].format(view['o'])}", who.colour)
    return image


# ── The finished innings ─────────────────────────────────────────────

def draw_innings(view, a, b):
    """The whole 7, the total, and who made it. The full card is in the text."""
    a, b = B.apart(a, b)
    image = Image.new("RGB", (W, TALL), B.NAVY)
    _seven(image, view, view["n"])
    word, number = ("name", 48), ("figure", 72)
    line = [("ALL OUT", *number, B.PINK)] if view["all"] else [("INNINGS CLOSED", *word, B.STRIP)]
    _top(image, view, a, b, view["ov"], f"OF {view['n']}", line, [("RUN RATE", "name", 40, B.DIM), (view["rr"], "figure", 50, B.WHITE)])
    _rule(image, 398)
    best = sorted((r for r in view["rows"] if r["b"]), key=lambda r: (-r["r"], r["b"]))[:3]
    for i in range(3):
        y, middle = 474 + i * 78, 826 - i * 34
        if i < len(best):
            r = best[i]
            _line(image, y, r["n"], f"{r['r']}{'' if r['how'] else '*'}", str(r["b"]), side=a, right=middle, size=44)
        if i < len(view["bowl"]):
            p = view["bowl"][i]
            _line(image, y, p["n"], f"{p['w']}/{p['r']}", league._overs(p["b"]), side=b, x=middle + 56, size=44)
    _foot(image, view["t"].upper() or "END OF THE INNINGS", B.STRIP)
    return image
