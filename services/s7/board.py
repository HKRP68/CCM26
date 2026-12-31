"""The Match Approach board for a Season 7 tournament match.

The figures, the signed link and the upload are the league board's
(``services/cipl_card_image.py`` and ``services/ispl_card_image.py``); this
module says which matches get the Season 7 drawing, and draws it.
"""

import logging
import time

from services import cipl_card_image as league
from services.cipl_card_image import BAT, BOWLER, INNINGS, LIVE, PLAN
from services.s7 import brand as B, flat as F, link
from services.warmups import look

logger = logging.getLogger(__name__)
MODE = "s7"
#: Bumped when the drawing changes, so Telegram does not reuse an old picture.
VERSION = 5
W, EDGE, HEAD, OVERS, TURN = F.W, F.EDGE, F.HEAD, F.OVERS, F.TURN
RACE, BALLS, NOTE = 150, 122, 58
PICKS = {BOWLER: "PICK A BOWLER FOR OVER {}", PLAN: "PICK YOUR BOWLING PLAN FOR OVER {}",
         BAT: "PICK YOUR BATTING APPROACH FOR OVER {}"}


# ── Which matches, and whose colours ─────────────────────────────────

def applies(state):
    """A tournament match in the chat, six-ball overs, up to 20 of them."""
    return (bool(state) and state.get("mode") == "cipl_approach" and bool(look(state))
            and state.get("play_mode") != "app" and state.get("ball_format", "T20") == "T20"
            and int(state.get("overs") or 20) <= league.MOST_OVERS
            and not any(state.get(key) for key in (
                "ispl", "threetc", "threetc_board", "mtest", "is_letsplay", "mode_name", "official_event",
                "t20_championship", "standalone_super_over")))


def wanted(state):
    return applies(state) and link.uses(look(state))


_sides = {}         # (tournament, team name) -> (when to read again, colour, has a logo)


def _key(state, which):
    return int(look(state)), str(state.get(f"{which}_team_name") or "")


def prepare(state):
    """Read the setting, and colours of sides that aren't season franchises. Blocking."""
    if not applies(state) or not link.uses(look(state), read=True):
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
        return signed({**_attributes(state, build(_colours(state))), "m": MODE, "v": VERSION, "tid": int(look(state))})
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


# ── Pieces ───────────────────────────────────────────────────────────

def _race(image, view, a, b, top):
    """Where the innings is heading: one track, with par or the other side on it."""
    B.shape(image, [(0, top), (W, top), (W, top + RACE), (0, top + RACE)], B.DEEP)
    chase, runs = view["c"], view["s"][0]
    small, big = ("name", 44), ("figure", 66)
    x0, x1, y = EDGE + 10, W - EDGE - 10, top + 92
    marks, tail = [], ""
    rates = [("RUN RATE", "name", 34, B.SOFT), (view["crr"], "figure", 48, B.WHITE)]
    if chase:
        end, tail = chase["target"], f"TARGET {chase['target']}"
        said = [("NEED", *small, B.STRIP), (chase["need"], *big, B.WHITE), ("FROM", *small, B.STRIP), (chase["balls"], *big, B.WHITE),
                ("BALL" if chase["balls"] == 1 else "BALLS", *small, B.STRIP)]
        rates = [("NEEDED", "name", 34, B.SOFT), (chase["rrr"], "figure", 48, B.PINK)] + rates
        if chase["then"]:
            then, down = chase["then"]
            marks.append((then, f"{view['b'][0]} WERE {then}{'' if down is None else f'/{down}'} HERE", B.PINK))
    elif view["p"]:
        end = int(max(view["p"], view["par"] or 0) * 1.08)
        said = [("HEADING FOR", *small, B.STRIP), (view["p"], *big, B.WHITE)]
        if view["par"]:
            marks.append((view["par"], f"PAR ON THIS PITCH {view['par']}", B.PINK))
    else:
        end, rates = 1, [("FIRST BALL COMING UP", "name", 40, B.WHITE)]
        said = [("PAR ON THIS PITCH", *small, B.STRIP), (view["par"], *big, B.WHITE)] if view["par"] else [("OVER 1", *big, B.WHITE)]
    B.row(image, x0 + 8, top + 62, said, slant=True)
    B.row(image, x1, top + 58, rates, anchor="r", slant=True)
    at = lambda value: x0 + (x1 - x0) * min(1, value / max(end, 1))
    B.bar(image, x0, y - 9, x1, y + 9, B.mix(B.DEEP, B.BLUE, .4), slip=8)
    if not chase and view["p"]:
        for x in range(int(at(runs)) + 8, int(at(view["p"])) - 8, 26):   # still to come
            B.bar(image, x, y - 5, x + 13, y + 5, B.BLUE, slip=5)
    if runs:
        B.bar(image, x0, y - 9, max(at(runs), x0 + 12), y + 9, B.ice(900, 30, (B.WHITE, B.PALE, B.CYAN, B.SKY), cell=60, seed=2), slip=8)
        B.bar(image, at(runs) - 5, y - 17, at(runs) + 5, y + 17, B.WHITE, slip=12)
    room = x1 - (B.write(image, x1, top + 140, tail, "text", 30, B.SOFT, anchor="rs") + 26 if tail else 0)
    lead = x0
    if chase and chase["then"]:
        gap = runs - chase["then"][0]
        words = f"{gap} AHEAD" if gap > 0 else f"{-gap} BEHIND" if gap else "LEVEL"
        lead += B.write(image, x0, top + 140, words, "figure", 34, B.GREEN if gap >= 0 else B.RED) + 24
    for value, words, colour in marks:
        x = at(value)
        B.bar(image, x - 4, y - 15, x + 4, y + 15, colour, slip=10)
        wide = B.font("text", 30).getlength(words)
        B.write(image, max(lead, min(x - wide / 2, room - wide)), top + 140, words, "text", 30, colour)


def _field(image, view, a, b, y):
    y = F.titles(image, y, "BATTING", F.BAT_AT)
    for i, p in enumerate(view["bat"][:2]):
        y = F.batter(image, y, p, a, lit=i == 0)
    if view["bowl"]:
        y = F.titles(image, y, "BOWLING", F.BOWL_AT)
        for i, p in enumerate(view["bowl"][:2]):
            y = F.bowler(image, y, p, b, lit=i == 0 and view["now"])
    y += NOTE - 18
    stand, balls = view["ps"]
    out = view["out"]
    B.row(image, EDGE + 10, y, [("STAND", "name", 32, B.STRIP), (f"{stand} ({balls})", "figure", 38, B.WHITE)], slant=True)
    if out:
        words = f"{out[0].upper()}, {out[1]} ({out[2]})"
        wide = B.write(image, W - EDGE, y, words, "text", 34, B.WHITE, anchor="rs", width=520)
        B.lean(image, W - EDGE - wide - 14, y, "LAST OUT", "name", 32, B.STRIP, anchor="r")
    else:
        B.row(image, W - EDGE, y, [("EXTRAS", "name", 32, B.STRIP), (view["x"], "figure", 38, B.WHITE)], anchor="r", slant=True)


def _last_over(image, view, top):
    """The last over as chips of ice, in the order they were bowled."""
    B.shape(image, [(0, top), (W, top), (W, top + BALLS), (0, top + BALLS)], B.ice(W, BALLS, (B.PALE, B.WHITE, B.FROST, B.PALE), cell=130, seed=12))
    balls = view["l"]
    label = f"OVER {max(1, len(view['or']))}"        # by number: "last" also means the final one
    B.lean(image, 44, top + 56, label, "figure", 44, B.NAVY)
    B.lean(image, 34, top + 98, f"{view['or'][-1]} RUN{'' if view['or'][-1] == 1 else 'S'}" if balls and view["or"] else "ABOUT TO START", "name", 36, B.BLUE)
    pitch = B.lean(image, W - 40, top + 56, f"{view['pitch'].upper()}", "figure", 44, B.NAVY, anchor="r", width=210)
    B.lean(image, W - 50, top + 98, "PITCH", "name", 36, B.BLUE, anchor="r")
    if not balls:
        return
    x0, x1 = 270, W - 90 - max(pitch, 110)
    step = min(112, (x1 - x0) / len(balls))
    x = x0 + ((x1 - x0) - step * len(balls)) / 2
    for ball in balls:
        out = ball == "W" or ball.endswith("+W")
        fill = (B.RED if out else B.PINK if ball == "6" else B.STRIP if ball == "4" else (150, 176, 214) if ball == "0" else B.NAVY)
        B.bar(image, x, top + 20, x + step - 12, top + BALLS - 20, B.NAVY, slip=18)
        B.bar(image, x + 4, top + 24, x + step - 16, top + BALLS - 24, fill if fill != B.NAVY else B.DEEP, slip=16)
        text = "•" if ball == "0" else "W" if out else ball.upper()
        size = 62 if len(text) == 1 else 44 if len(text) == 2 else 32
        B.lean(image, x + (step - 12) / 2 + 9, top + BALLS / 2 + size * .35, text, "figure", size, B.NAVY if fill != B.NAVY else B.WHITE,
               anchor="m", width=step - 24)
        x += step


def _tall(view):
    """How much room the players' lines take."""
    return F.TITLE + F.LINE * len(view["bat"][:2]) + (F.TITLE + F.LINE * len(view["bowl"][:2]) if view["bowl"] else 0) + NOTE


def draw_live(view, a, b):
    a, b = B.apart(a, b)
    turn = TURN if view["turn"] else 0
    field = _tall(view)
    height = HEAD + RACE + field + BALLS + OVERS + turn
    image = F.ground(height)
    middle = [("OVERS", "name", 36, B.STRIP), (f"{view['ov']}/{view['n']}", "figure", 42, B.WHITE)]
    if view["tag"]:
        middle.append((view["tag"].upper(), "figure", 36, B.PINK))
    small, big = ("name", 38), ("figure", 46)
    if view["c"]:
        mine = [("CHASING", *small, B.WHITE)] if view["w"] is None else [(f"{view['w']}%", *big, B.WHITE), ("TO WIN", *small, B.STRIP)]
        inn = view["inn1"]
        theirs = [("MADE", *small, B.STRIP), (f"{inn[0]}/{inn[1]}", *big, B.WHITE), (f"({inn[2]})", *small, B.SOFT)]
    else:
        mine, theirs = [("BATTING FIRST", *small, B.WHITE)], [("YET TO BAT", *small, B.WHITE)]
    F.header(image, a, b, f"{view['s'][0]}/{view['s'][1]}", middle, (mine, theirs))
    top = HEAD
    _race(image, view, a, b, top)
    _field(image, view, a, b, top + RACE)
    _last_over(image, view, top + RACE + field)
    F.over_bars(image, view, a, b, top + RACE + field + BALLS)
    if turn:
        who = a if view["turn"] == BAT else b
        F.banner(image, height - TURN, f"{view['a' if who is a else 'b'][0]}, {PICKS[view['turn']].format(view['o'])}", who)
    return image


# ── The finished innings ─────────────────────────────────────────────

def draw_innings(view, a, b):
    a, b = B.apart(a, b)
    rows, bowl = view["rows"], view["bowl"]
    height = HEAD + F.TITLE + F.LINE * len(rows) + (46 if view["dnb"] else 0) + (F.TITLE + F.LINE * len(bowl) if bowl else 0) + 10 + OVERS + TURN
    image = F.ground(height)
    middle = [("OVERS", "name", 36, B.STRIP), (view["ov"], "figure", 42, B.WHITE)]
    if view["all"]:
        middle.append(("ALL OUT", "figure", 36, B.PINK))
    F.header(image, a, b, f"{view['s'][0]}/{view['s'][1]}", middle, ([(view["t"].upper() or "INNINGS", "name", 38, B.WHITE)], [("BOWLING", "name", 38, B.WHITE)]))
    best = max(rows, key=lambda r: (r["r"], -r["b"])) if rows else None
    y = F.titles(image, HEAD, "BATTING", F.BAT_AT)
    for r in rows:
        y = F.batter(image, y, r, a, lit=r is best and r["r"] > 0, how=r["how"] or "not out")
    if view["dnb"]:
        B.write(image, EDGE + 10, y + 30, "Did not bat: " + ", ".join(view["dnb"]), "text", 29, B.SOFT, width=W - 80)
        y += 46
    if bowl:
        y = F.titles(image, y, "BOWLING", F.BOWL_AT)
        for i, p in enumerate(bowl):
            y = F.bowler(image, y, p, b, lit=i == 0 and p["w"] > 0)
    F.over_bars(image, {**view, "gor": None, "o": 0}, a, b, y + 10)
    F.totals(image, height - TURN, (("EXTRAS", view["x"]), ("RUN RATE", view["rr"])), f"{view['s'][0]}/{view['s'][1]}")
    return image
