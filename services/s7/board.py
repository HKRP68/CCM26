"""The Match Approach board for a Season 7 tournament match.

The figures, the signed link and the upload are the league board's
(``services/cipl_card_image.py`` and ``services/ispl_card_image.py``); this
module says which matches get the Season 7 drawing, and draws it.
"""

import logging
import time

from services import cipl_card_image as league
from services.cipl_card_image import BAT, BOWLER, INNINGS, LIVE, PLAN
from services.s7 import brand as B, link, winter as I

logger = logging.getLogger(__name__)
MODE = "s7"
#: Bumped when the drawing changes, so Telegram does not reuse an old picture.
VERSION = 3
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


def _styles(state):
    """How each of the bowling side bowls, and their maidens, by the name on the card."""
    from services import impact_player
    rows, known = state.get("bowl_stats") or {}, {}
    for p in [*state["bowl_xi"], state.get("current_bowler")]:
        if p:
            style, hand = B.latin(p.get("bowl_style")), B.latin(p.get("bowl_hand"))
            arm = f"{hand.capitalize()}-arm" if hand.lower() in ("left", "right") and "arm" not in style.lower() else ""
            known[league._latin(impact_player.display_name(p), "Bowler")] = {
                "st": " ".join(filter(None, (arm, style)))[:40], "m": int((rows.get(str(p["roster_id"])) or {}).get("maidens") or 0)}
    return known


def _attributes(state, view):
    known = _styles(state)
    return {**view, "bowl": [{**p, **known.get(p["n"], {})} for p in view["bowl"]]}


def _picture(state, build):
    from services.ispl_card_image import link as signed
    try:
        if not wanted(state):
            return None
        return signed({**_attributes(state, build(_colours(state))), "m": MODE, "v": VERSION, "tid": int(state["tournament_id"])})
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


# ── The winter board ─────────────────────────────────────────────────

LOW, SHARP = I.HUSH, I.SILVER
AQUA, WARM = (126, 236, 255), (255, 150, 190)
SIDE, RIGHT = 36, W - 36
MIDDLE = W / 2


def _head(image, view, a, b, middle, left, right, line):
    """Logos in the corners, the frozen score between them, one line under it."""
    I.frame(image, 34, 34, a)
    I.frame(image, W - 334, 34, b, mirror=True)
    B.mark(image, I.px(MIDDLE), I.px(28), I.px(118), anchor="m")
    I.row(image, MIDDLE, 202, middle, anchor="m")
    I.figures(image, MIDDLE, 482, f"{view['s'][0]}/{view['s'][1]}", room=720)
    for x, anchor, (figure, words) in ((184, "m", left), (W - 184, "m", right)):
        if figure:
            I.lean(image, x, 392, figure, "figure", 74, B.WHITE, anchor=anchor, width=250)
        I.lean(image, x, 436 if figure else 346, words, "name", 38, AQUA, anchor=anchor, width=250)
    total = sum(I.wide(t, k, z) for t, k, z, _ in line) + 14 * (len(line) - 1)
    I.glass(image, (MIDDLE - total / 2 - 46, 530, MIDDLE + total / 2 + 46, 612), rime=False, corner=41)
    I.row(image, MIDDLE, 593, line, gap=14, anchor="m")


def _columns(image, y, title, heads):
    """A glass table's title and headings. ``heads``: ``(right edge, word)``."""
    I.lean(image, SIDE + 30, y, title, "figure", 38, AQUA)
    for x, word in heads:
        I.lean(image, x, y, word, "name", 34, LOW, anchor="r")


def _rating(image, x, y, rating):
    """The overall rating, in a chip of ice."""
    if rating:
        I.shape(image, [(x - 26, y - 38), (x + 40, y - 38), (x + 28, y + 9), (x - 38, y + 9)], (208, 238, 255))
        I.lean(image, x + 1, y, str(rating), "figure", 42, B.NAVY, anchor="m")


BAT_AT = ((700, "R"), (806, "B"), (904, "6s"), (1000, "4s"), (RIGHT - 28, "SR"))
BOWL_AT = ((690, "O"), (780, "M"), (880, "R"), (972, "W"), (1086, "DOTS"), (RIGHT - 28, "ECON"))
NAME, CHIP, ROOM = SIDE + 56, 566, 420


def _batting(image, y, people, *, title="BATTING", on=0):
    """Name, overall, runs, balls, sixes, fours, strike rate."""
    tall = 66 + 74 * len(people) + 10
    I.glass(image, (SIDE, y, RIGHT, y + tall))
    _columns(image, y + 46, title, ((CHIP + 28, "OVR"), *BAT_AT))
    for i, p in enumerate(people):
        base = y + 66 + 74 * i + 52
        _divide(image, base - 54)
        lit = i == on
        if lit:
            I.shape(image, [(SIDE + 24, base - 36), (SIDE + 34, base - 36), (SIDE + 28, base + 3), (SIDE + 18, base + 3)], AQUA)
        I.write(image, NAME, base, p["n"].upper(), "name", 52, B.WHITE if lit or on is None else SHARP, width=ROOM)
        _rating(image, CHIP, base, p["rt"])
        rate = f"{p['r'] * 100 / p['b']:.1f}" if p["b"] else "–"
        for n, ((x, _), value) in enumerate(zip(BAT_AT, (f"{p['r']}{'*' if p.get('no') else ''}", p["b"], p["6"], p["4"], rate))):
            I.write(image, x, base + (3 if n == 0 else 0), value, "figure", 60 if n == 0 else 46, B.WHITE if n == 0 else SHARP, anchor="rs")
    return y + tall


def _bowling(image, y, people, *, title="BOWLING", on=0):
    """Name, how they bowl, overall; then overs, maidens, runs, wickets, dots, economy."""
    tall = 66 + 100 * len(people) + 6
    I.glass(image, (SIDE, y, RIGHT, y + tall))
    _columns(image, y + 46, title, ((CHIP + 28, "OVR"), *BOWL_AT))
    for i, p in enumerate(people):
        base = y + 66 + 100 * i + 46
        _divide(image, base - 48)
        lit = i == on
        if lit:
            I.shape(image, [(SIDE + 26, base - 36), (SIDE + 36, base - 36), (SIDE + 24, base + 38), (SIDE + 14, base + 38)], AQUA)
        I.write(image, NAME, base, p["n"].upper(), "name", 52, B.WHITE if lit or on is None else SHARP, width=ROOM)
        I.write(image, NAME, base + 36, p.get("st") or "Bowler", "text", 31, AQUA, width=ROOM)
        base += 16
        _rating(image, CHIP, base, p["rt"])
        rate = f"{p['r'] * 6 / p['b']:.1f}" if p["b"] else "–"
        for n, ((x, _), value) in enumerate(zip(BOWL_AT, (league._overs(p["b"]), p.get("m", 0), p["r"], p["w"], p["d"], rate))):
            I.write(image, x, base + (3 if n == 3 else 0), value, "figure", 60 if n == 3 else 46, B.WHITE if n == 3 else SHARP, anchor="rs")
    return y + tall


def _divide(image, y):
    I.shape(image, [(SIDE + 22, y), (RIGHT - 22, y), (RIGHT - 22, y + 1.6), (SIDE + 22, y + 1.6)], (150, 205, 250), 90)


def _last_over(image, view, y):
    """The last over as ice cubes."""
    edge = 838
    I.glass(image, (SIDE, y, edge, y + 132))
    balls = view["l"]
    I.lean(image, SIDE + 32, y + 56, "LAST OVER" if balls else f"OVER {view['o']}", "figure", 38, AQUA)
    said = f"{view['or'][-1]} RUN{'' if view['or'][-1] == 1 else 'S'}" if balls and view["or"] else "FIRST BALL COMING UP"
    I.lean(image, SIDE + 24, y + 102, said, "name", 38, SHARP)
    if not balls:
        return
    x0, x1 = SIDE + 226, edge - 24
    step = min(92, (x1 - x0) / len(balls))
    x = x1 - step * len(balls)
    for ball in balls:
        out = ball == "W" or ball.endswith("+W")
        fill, ink = ((WARM, B.NAVY) if out else ((236, 248, 255), B.NAVY) if ball == "6" else (AQUA, B.NAVY) if ball == "4"
                     else ((20, 52, 118), LOW) if ball == "0" else ((36, 88, 178), B.WHITE))
        cube = [(x + 14, y + 28), (x + step - 2, y + 28), (x + step - 14, y + 104), (x + 2, y + 104)]
        I.shape(image, cube, B.mix(fill, B.WHITE, .4))
        I.shape(image, [(cx + dx, cy + dy) for (cx, cy), (dx, dy) in zip(cube, ((2, 3), (-3, 3), (-3, -3), (3, -3)))], fill)
        I.shape(image, [(x + 16, y + 31), (x + step * .55, y + 31), (x + step * .36, y + 62), (x + 11, y + 62)], B.WHITE, 46)
        text = "•" if ball == "0" else "W" if out else ball.upper()
        I.lean(image, x + step / 2, y + (86 if len(text) == 1 else 80), text, "figure", 56 if len(text) == 1 else 36, ink, anchor="m", width=step - 20)
        x += step


SOIL = {"green": (70, 150, 104), "dusty": (196, 158, 112), "dry": (196, 158, 112), "flat": (178, 176, 150), "hard": (176, 168, 158),
        "bouncy": (150, 160, 150), "damp": (92, 128, 120), "wet": (78, 116, 130), "cracked": (186, 146, 108), "slow": (150, 142, 116)}


def _pitch(image, view, y):
    """The strip itself seen under frost, and its name."""
    x0 = 858
    I.glass(image, (x0, y, RIGHT, y + 132))
    name = str(view["pitch"])
    soil = next((c for word, c in SOIL.items() if word in name.lower()), (164, 172, 160))
    near, far = (x0 + 24, x0 + 158), (x0 + 58, x0 + 124)
    strip = [(far[0], y + 20), (far[1], y + 20), (near[1], y + 112), (near[0], y + 112)]
    I.shape(image, strip, B.mix(soil, (176, 212, 246), .42))
    I.frosted(image, strip)
    I.shape(image, [(far[0] + 2, y + 20), (far[0] + 30, y + 20), (near[0] + 52, y + 112), (near[0] + 3, y + 112)], B.WHITE, 34)
    for t, tall in ((.12, 13), (.80, 26)):
        at = y + 20 + 92 * t
        half = 26 + 38 * t
        I.shape(image, [(x0 + 91 - half, at), (x0 + 91 + half, at), (x0 + 91 + half, at + 2.5), (x0 + 91 - half, at + 2.5)], B.WHITE)
        for k in (-1, 0, 1):
            gap = 3 + 5 * t
            I.shape(image, [(x0 + 90 + k * gap, at - tall), (x0 + 92 + k * gap, at - tall), (x0 + 92 + k * gap, at), (x0 + 90 + k * gap, at)], B.WHITE)
    I.flake(image, x0 + 150, y + 30, 15)
    I.lean(image, x0 + 190, y + 56, "PITCH", "figure", 38, AQUA)
    I.lean(image, x0 + 182, y + 104, name.upper(), "figure", 48, B.WHITE, width=RIGHT - x0 - 206)


def _overs(image, view, a, b, y, tall=252):
    """Runs each over as blocks of ice. A snowflake sits where a wicket fell."""
    I.glass(image, (SIDE, y, RIGHT, y + tall))
    I.lean(image, SIDE + 32, y + 50, "RUNS EACH OVER", "figure", 38, AQUA)
    x = RIGHT - 30
    x -= I.write(image, x, y + 49, "WICKET", "text", 31, SHARP, anchor="rs") + 24
    I.flake(image, x, y + 38, 13)
    x -= 34
    theirs = view.get("gor") or []
    if theirs:
        for code, ice in ((view["b"][0], THEIRS), (view["a"][0], None)):
            x -= I.write(image, x, y + 49, code, "text", 31, SHARP, anchor="rs") + 34
            I.block(image, x, y + 26, x + 24, y + 50, *([ice] if ice else []))
            x -= 26
    n, base = view["n"], y + tall - 44
    step = (RIGHT - SIDE - 60) / n
    bar = min(step * .74, 90)
    peak = max([12, *view["or"], *theirs])
    high = lambda runs: max(5, (tall - 146) * runs / peak)
    for i in range(n):
        x = SIDE + 30 + i * step + (step - bar) / 2
        I.shape(image, [(x, base + 1), (x + bar, base + 1), (x + bar, base + 4), (x, base + 4)], (150, 205, 250), 90)
        top = base
        if i < len(theirs):
            top = base - high(theirs[i])
            I.block(image, x, top, x + bar, base, THEIRS, 150)
        if i < len(view["or"]):
            inset = bar * .2 if theirs else 0
            mine = base - high(view["or"][i])
            I.block(image, x + inset, mine, x + bar - inset, base)
            if view["ow"][i]:
                I.flake(image, x + bar / 2, min(top, mine) - 19, 14)
                if view["ow"][i] > 1:
                    I.write(image, x + bar / 2 + 17, min(top, mine) - 10, view["ow"][i], "figure", 27, B.WHITE)
        now = view.get("turn") and i == view.get("o", 0) - 1
        if now or n <= 10 or (i + 1) % 5 == 0 or i == 0:
            I.write(image, x + bar / 2, base + 33, i + 1, "figure" if now else "text", 31, AQUA if now else LOW, anchor="ms")


THEIRS = ((214, 224, 238), (132, 152, 186), (70, 92, 140))


def _foot(image, y, words, who=None):
    """The strip that says whose turn it is, in that side's colour."""
    fill = B.mix(who.colour, B.WHITE, .06) if who else (188, 230, 255)
    I.glass(image, (SIDE, y, RIGHT, y + 100), tint=fill, strength=.86)
    I.lean(image, MIDDLE, y + 71, words, "figure", 60, B.on(fill), anchor="m", width=RIGHT - SIDE - 150)
    for x in (SIDE + 48, RIGHT - 48):
        I.flake(image, x, y + 50, 21, glow=B.mix(fill, B.WHITE, .35))


GAP = 18


def draw_live(view, a, b):
    a, b = B.apart(a, b)
    people, bowlers = view["bat"][:2], view["bowl"][:2]
    start = 636
    height = start + (76 + 74 * len(people)) + GAP + (72 + 100 * len(bowlers) + GAP if bowlers else 0) + 132 + GAP + 252 + (GAP + 100 if view["turn"] else 0) + 40
    image = I.ground(height)
    small, big = ("name", 44, AQUA), ("figure", 66, B.WHITE)
    chase = view["c"]
    middle = [("OVER", "name", 40, AQUA), (f"{view['o']}/{view['n']}", "figure", 48, B.WHITE)]
    if view["tag"]:
        middle.append((view["tag"].upper(), "name", 40, WARM))
    left = (f"{view['w']}%", "TO WIN") if view["w"] is not None else ("", "BATTING")
    if chase:
        inn = view["inn1"]
        right = (f"{inn[0]}/{inn[1]}", f"IN {inn[2]} OVERS")
        line = [("NEED", *small), (chase["need"], *big), ("FROM", *small), (chase["balls"], *big), ("·", *small), ("RRR", *small), (chase["rrr"], *big),
                ("CRR", *small), (view["crr"], *big)]
    else:
        right = ("", "YET TO BAT")
        line = [("HEADING FOR", *small), (view["p"], *big)] if view["p"] else []
        if view["par"]:
            line += [("PAR" if line else "PAR ON THIS PITCH", *small), (view["par"], *big)]
        if view["or"]:
            line += [("CRR", *small), (view["crr"], *big)]
        line = line or [("FIRST BALL COMING UP", *small)]
    _head(image, view, a, b, middle, left, right, line)
    y = _batting(image, start, people) + GAP
    if bowlers:
        y = _bowling(image, y, bowlers, on=0 if view["now"] else None) + GAP
    _last_over(image, view, y)
    _pitch(image, view, y)
    _overs(image, view, a, b, y + 132 + GAP)
    if view["turn"]:
        who, code = (a, view["a"][0]) if view["turn"] == BAT else (b, view["b"][0])
        _foot(image, height - 140, f"{code}, {PICKS[view['turn']].format(view['o'])}", who)
    return image


# ── The finished innings ─────────────────────────────────────────────

BEST = 4        # batters and bowlers named; the full card is in the text


def draw_innings(view, a, b):
    a, b = B.apart(a, b)
    bats = sorted((r for r in view["rows"] if r["b"]), key=lambda r: (-r["r"], r["b"]))[:BEST - 1]
    bats = [{**r, "no": not r["how"]} for r in bats]
    bowlers = view["bowl"][:BEST - 1]
    start = 636
    height = start + (76 + 74 * len(bats) + GAP if bats else 0) + (72 + 100 * len(bowlers) + GAP if bowlers else 0) + 252 + GAP + 100 + 40
    image = I.ground(height)
    small, big = ("name", 44, AQUA), ("figure", 66, B.WHITE)
    line = [("RUN RATE", *small), (view["rr"], *big), ("EXTRAS", *small), (view["x"], *big)]
    middle = [("OVERS", "name", 40, AQUA), (view["ov"], "figure", 48, B.WHITE)] + ([("ALL OUT", "name", 40, WARM)] if view["all"] else [])
    _head(image, view, a, b, middle, ("", "BATTING"), ("", "BOWLING"), line)
    y = start
    if bats:
        y = _batting(image, y, bats, title="TOP BATTERS", on=None) + GAP
    if bowlers:
        y = _bowling(image, y, bowlers, title="TOP BOWLERS", on=None) + GAP
    _overs(image, view, a, b, y)
    _foot(image, height - 140, view["t"].upper() or "END OF THE INNINGS")
    return image
