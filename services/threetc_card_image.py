"""The 3TC scoreboards: a floodlit night arena with a run ring for each side.

Two pictures: the board that leads every over-by-over card, and the one shown
at a break. A two-team board cannot say where the third side stands, so both
carry all three. The look is 3TC's own (``services/threetc_theme.py``).

``board`` reduces the 3TC super-state to JSON-safe values. The play loop keeps
them on the innings view, where the shared Approach card finds them. Signing,
upload and the link are ``services/ispl_card_image.py``'s; it hands a view
marked ``"m": "threetc"`` back here to be drawn.
"""

import io
import logging

from services import cipl_match as cm, threetc_match as T, threetc_theme as A
from services.ispl_card_image import _latin, batter_rows, bowler_rows, link
from services.threetc_theme import colours

logger = logging.getLogger(__name__)

#: Bumped when the drawing changes, so Telegram does not reuse an old picture.
VERSION = 2
MODE = T.MODE
SUPER, LEAD, LAST, POWER = "super", "lead", "last", "pp"


# ── What the pictures show ───────────────────────────────────────────────

def label(team, index):
    """What a board calls a side: its code, or a short name for an own squad."""
    if _latin(team.get("code")):
        return _latin(team["code"])
    words = _latin(team.get("name"), f"Team {index + 1}").split()
    short = words.pop(0)
    while words and len(f"{short} {words[0]}") <= 12:
        short += " " + words.pop(0)
    return short if len(short) <= 12 else short[:11] + "…"


def _rows(state):
    """``[label, colour, runs, wickets, overs, status]`` in batting order.

    Status is ``"bat"`` for the side at the crease, ``"done"`` for one with a
    score, else ``"wait"``. In a gold Super Over the race is the Super Over.
    """
    paint = colours(state["teams"])
    view = state.get("view") or {}
    if view.get("classic_super"):
        pair, scored = T.classic_period(state), {r["idx"]: r for r in state["shootouts"][-1]}
        rows = []
        for idx in sorted(pair, key=lambda i: i not in scored):
            row = scored.get(idx)
            values = ([row["runs"], row["wickets"], row["overs"], "done"] if row else
                      [view["total_runs"], view["total_wickets"], cm.format_overs(view), "bat"]
                      if idx == pair[0] else [0, 0, "0.0", "wait"])
            rows.append([label(state["teams"][idx], idx), paint[idx], *values])
        return rows
    return [[label(state["teams"][e["idx"]], e["idx"]), paint[e["idx"]],
             int(e["runs"]), int(e["wickets"]), str(e["overs"]),
             "bat" if e["is_batting"] else "done" if e["batted"] else "wait"]
            for e in T.team_lines(state)]


def _leader(rows):
    """The best finished score among the sides not batting, or None."""
    done = [row for row in rows if row[5] == "done"]
    return max(done, key=lambda r: (r[2], -r[3])) if done else None


def _resuming(state):
    """A Classic side walking back out: its last over was a half ago."""
    return (bool(state.get("classic")) and 3 <= state["current_innings"] < 6
            and cm.balls_bowled(state["view"]) == 36)


def _goal(state, rows):
    """``(tape, line under it)``: what the batting side is chasing, or None."""
    view = state["view"]
    chase = cm.chase(view)
    if chase:
        balls = chase["balls_remaining"]
        return [f"NEED {chase['runs_required']}", f"for gold, off {balls} ball{'' if balls == 1 else 's'}"]
    if view.get("classic_super"):
        return ["SET A TARGET", "Six balls, two wickets"]
    best = _leader(rows)
    if best is None:
        return None
    half = bool(state.get("classic")) and state["current_innings"] < 3
    balls = max(0, (36 if half else cm.total_balls(view)) - cm.balls_bowled(view))
    left = f"{balls} ball{'' if balls == 1 else 's'}"
    diff = view["total_runs"] - best[2]
    if diff > 0:
        return [f"LEAD BY {diff}", f"ahead of {best[0]}, {left} left"]
    if diff == 0:
        return ["SCORES LEVEL", f"with {best[0]}, {left} left"]
    if half:
        return [f"{-diff} BEHIND", f"{best[0]}, {left} this half"]
    return [f"NEED {1 - diff}", f"to pass {best[0]} off {left}"]


def _banner(state, rows):
    """``(kind, note)`` for the over about to be bowled."""
    view = state["view"]
    over, overs = int(view["current_over"]), int(view["overs"])
    if view.get("classic_super"):
        return SUPER, "Six balls for gold"
    best, runs = _leader(rows), view.get("over_runs") or []
    if best and runs and not _resuming(state):
        if view["total_runs"] - int(runs[-1]) <= best[2] < view["total_runs"]:
            return LEAD, f"{label_of(rows)} go past {best[0]}"
    if state.get("classic"):
        if over == 6:
            return LAST, "Then the sides rotate"
        if over == overs:
            return LAST, "End of the innings"
    elif over == overs and overs > 1:
        final = state["current_innings"] == T.NUM_TEAMS - 1
        return LAST, "The match ends here" if final else "Make it count"
    if cm.approach_phase(view) == "powerplay" and overs > 2:
        total = sum(cm.approach_phase({**view, "current_over": n}) == "powerplay"
                    for n in range(1, overs + 1))
        return POWER, f"Over {over} of {total}"
    return None, ""


def label_of(rows):
    return next((row[0] for row in rows if row[5] == "bat"), "")


def _heading(state):
    n = state["current_innings"]
    if not state.get("classic"):
        return f"Innings {n + 1} of {T.NUM_TEAMS}"
    return f"Decider, innings {1 + n % 2} of 2" if n >= 6 else f"Half {1 + n // 3}, turn {1 + n % 3} of 3"


def board(state):
    """The three-team part of the live board. Needs an innings in progress."""
    view, teams, paint = state["view"], state["teams"], colours(state["teams"])
    tc, over = view["threetc"], int(view["current_over"])
    rows = _rows(state)
    kind, note = _banner(state, rows)
    third, last_by = None, None
    if state.get("classic"):
        idx = 3 - tc["bat_idx"] - tc["bowl_now"]
        third = ["In the dugout", label(teams[idx], idx), paint[idx]]
    else:
        if over < int(view["overs"]):
            idx = T.bowling_team_for_over(tc["pair"], over + 1)
            third = ["Next over", label(teams[idx], idx), paint[idx]]
        if over > 1:
            idx = T.bowling_team_for_over(tc["pair"], over - 1)
            last_by = label(teams[idx], idx)
    return {"h": _heading(state), "rows": rows, "g": _goal(state, rows), "k": kind, "kn": note,
            "x": third, "lb": last_by, "a": paint[tc["bat_idx"]], "b": paint[tc["bowl_now"]],
            "bc": label(teams[tc["bowl_now"]], tc["bowl_now"]), "new": _resuming(state)}


def _on_switch():
    from services.config_service import get_threetc_graphic_card
    return get_threetc_graphic_card()


def picture_url(view, *, projected=None, bowlers=(), names=None):
    """The link naming this over's board, or None to use the plain card."""
    if not view.get("threetc_board"):
        return None
    try:
        if not _on_switch():
            return None
        return link(view_from_state(view, projected=projected, bowlers=bowlers, names=names))
    except Exception:
        logger.exception("3TC card picture skipped")
        return None


def view_from_state(view, *, projected=None, bowlers=(), names=None):
    """The drawn values of a live board, from an innings view carrying ``board``."""
    names, runs, b = names or {}, view.get("over_runs") or [], view["threetc_board"]
    fresh = not runs or b["new"]
    return {**b, "m": MODE, "v": VERSION, "ac": label_of(b["rows"]),
            "s": cm.format_score(view), "ov": cm.format_overs(view), "ln": len(runs), "n": int(view["overs"]),
            "bat": batter_rows(view, names), "bowl": bowler_rows(bowlers, names),
            "l": [] if fresh else [str(x) for x in view.get("last_over_timeline") or []][:12],
            "lr": 0 if fresh else int(runs[-1]),
            "r": [projected, f"{cm.current_run_rate(view):.2f}"]}


def break_view(state):
    """The drawn values of a break board. Needs an innings still to come."""
    n, teams, paint = state["current_innings"], state["teams"], colours(state["teams"])
    rows = _rows(state)
    nxt = T.current_bat_idx(state)
    best = _leader(rows)
    if state.get("classic"):
        bowl = T.classic_period(state)[1]
        title = "Gold Super Over" if n >= 6 else "Halftime" if n == 3 else "Change of sides"
        side = _heading(state) if n < 6 else "Scores level at the top"
        who = f"{label(teams[bowl], bowl)} to bowl"
        if n >= 6 and n % 2:
            first = state["shootouts"][-1][0]
            aim = [f"{first['runs'] + 1}", "to win gold"]
        else:
            aim = None
    else:
        pair = [label(teams[i], i) for i in T.bowl_pair_for(nxt)]
        title, side = "Innings break", f"{n} of {T.NUM_TEAMS} done"
        who = f"{pair[0]} and {pair[1]} share the bowling"
        aim = [f"{best[2] + 1}", "to lead"] if best else None
    top = best[2] if best else None
    level = sum(r[5] == "done" and r[2] == top for r in rows) > 1
    rows = [[_latin(teams[i].get("name"), r[0]), *r[1:],
             ("Level" if level else "Leading") if r[5] == "done" and r[2] == top else ""]
            for i, r in zip(state["bat_order"], rows)]
    return {"m": MODE, "v": VERSION, "k": "break", "h": title, "hs": side, "rows": rows,
            "nx": [label(teams[nxt], nxt), paint[nxt]], "who": who, "aim": aim}


def break_url(state):
    """The link naming a break board, or None to use the text."""
    try:
        return link(break_view(state)) if _on_switch() else None
    except Exception:
        logger.exception("3TC break picture skipped")
        return None


# ── Drawing ──────────────────────────────────────────────────────────────

_RIBBON = {SUPER: ("GOLD SUPER OVER", A.GOLD), LEAD: ("NEW LEADERS", A.LIME),
           LAST: ("FINAL OVER", A.RED), POWER: ("POWERPLAY", A.CYAN)}


def _status(rows, index):
    status = rows[index][5]
    if status == "bat":
        return "Batting"
    if status == "wait":
        return "Yet to bat"
    scored = [row[2] for row in rows if row[5] != "wait"]
    if rows[index][2] < max(scored):
        return "Innings done"
    return "Level" if scored.count(max(scored)) > 1 else "Leading"


def _draw_rings(art, view, cx, cy):
    """One ring a side, filled by runs, round the batting side's LED score."""
    rows = view["rows"]
    projected = view["r"][0] or 0
    scale = max([row[2] for row in rows] + [projected if len(rows) == 3 else 0, 1])
    radii = (276, 232, 188)
    art.rings(cx, cy, 34, [(radii[i], A.rgb(row[1]), row[2] / scale if row[5] != "wait" else 0)
                           for i, row in enumerate(rows)])
    best = _leader(rows)
    if best and scale:
        art.ring_mark(cx, cy, radii[len(rows) - 1] - 26, 302, best[2] / scale)
    paint = A.rgb(view["a"])
    art.write(cx, cy - 78, view["ac"].upper(), "display", 44, paint, anchor="mm", width=230)
    art.led(cx, cy + 2, view["s"], paint, 286)
    over = f"{view['ov']}/{view['n']} overs" if view["n"] > 1 else "One over"
    art.write(cx, cy + 82, over, "bold", 28, A.WHITE, anchor="mm", width=250)


def _draw_sides(art, view, top):
    rows = view["rows"]
    height = 180 if len(rows) == 3 else 220
    for index, (name, colour, runs, wickets, overs, status) in enumerate(rows):
        y, paint = top + index * (height + 14), A.rgb(colour)
        live, waiting = status == "bat", status == "wait"
        art.panel(660, y, 1240, y + height, paint, lit=live)
        middle = y + height / 2
        art.write(706, middle - 6, name.upper(), "display", 56, A.WHITE if not waiting else A.DIM, width=250)
        art.write(706, middle + 46, _status(rows, index), "bold", 28, paint, width=250)
        if waiting:
            art.write(1204, middle + 16, "–", "display", 60, A.DIM, anchor="rs")
            continue
        art.write(1204, middle + 8, f"{runs}/{wickets}", "display", 72, A.WHITE, anchor="rs", width=240)
        art.write(1204, middle + 50, f"{overs} overs", "text", 30, A.DIM, anchor="rs")


def _draw_people(art, view, top):
    """Who is batting and who is bowling, side by side."""
    batting, bowling = A.rgb(view["a"]), A.rgb(view["b"])
    for left, right, paint, title, heads, rows in (
            (40, 630, batting, "At the crease", ("R", "B", "SR"),
             [(name, runs, balls, f"{runs / balls * 100:.0f}" if balls else "–")
              for name, runs, balls in view["bat"]]),
            (650, 1240, bowling, f"{view['bc']} bowling", ("W", "R", "O"),
             [(name, wickets, runs, overs) for name, overs, runs, wickets in view["bowl"]])):
        art.panel(left, top, right, top + 232, paint)
        art.write(left + 36, top + 56, title, "bold", 28, paint, width=250)
        stops = (right - 206, right - 122, right - 30)
        for at, head in zip(stops, heads):
            art.write(at, top + 56, head, "bold", 26, A.DIM, anchor="rs")
        for step, (name, first, *rest) in enumerate(rows):
            y = top + 124 + step * 66
            strong = step == 0 and left == 40
            if strong:
                art.triangle(left + 24, y - 14, 11, paint)
            art.write(left + 42 if left == 40 else left + 36, y, name, "text", 38,
                      A.WHITE if strong or left != 40 else A.SOFT, width=288 if left != 40 else 282)
            art.write(stops[0], y + 2, first, "display", 42, A.WHITE, anchor="rs")
            for at, value in zip(stops[1:], rest):
                art.write(at, y, value, "text", 34, A.SOFT, anchor="rs")
        if not rows:
            art.write(left + 36, top + 124, "First over coming up", "text", 38, A.SOFT, width=500)


def _draw_over(art, view, top):
    art.panel(40, top, 1240, top + 150, A.EDGE)
    edge = 1204
    if view["x"]:
        words, name, colour = view["x"]
        art.write(edge, top + 54, words, "bold", 26, A.DIM, anchor="rs")
        art.write(edge, top + 112, name.upper(), "display", 48, A.rgb(colour), anchor="rs", width=230)
        edge = 940
        art.draw.line((960, top + 28, 960, top + 122), fill=A.EDGE, width=3)
    if not view["l"]:
        art.write(76, top + 90, "Back in the middle" if view["new"] else "First ball coming up",
                  "display", 42, A.SOFT)
        return
    by = f"Over {view['ln']}, {view['lb']}"
    by = by if view["lb"] and A.font("bold", 26).getlength(by) <= 206 else f"Over {view['ln']}"
    art.write(76, top + 54, by, "bold", 26, A.DIM)
    art.write(76, top + 112, f"{view['lr']} run{'' if view['lr'] == 1 else 's'}", "display", 46, A.WHITE, width=200)
    count = len(view["l"])
    size = min(78, (edge - 300 - 8 * (count - 1)) / max(6, count))
    for index, ball in enumerate(view["l"]):
        wicket = ball.upper().startswith("W") and not ball.lower().startswith("wd")
        fill = A.RED if wicket else A.GOLD if ball == "6" else A.CYAN if ball == "4" else None
        art.hexagon(300 + index * (size + 8) + size / 2, top + 76, size / 2, fill, ball)


def render(view):
    """Draw a view. Returns a PIL image."""
    if view.get("k") == "break":
        return _render_break(view)
    ribbon = 104 if view.get("k") else 0
    paints = [A.rgb(row[1]) for row in view["rows"]]
    art = A.Arena(1302 + ribbon, paints, focus=A.rgb(view["a"]))
    art.header(view["h"], f"Run rate {view['r'][1]}" if view["r"][1] != "0.00" else "")
    if ribbon:
        words, colour = _RIBBON[view["k"]]
        art.ribbon(124, words, view["kn"], colour)
    top = 136 + ribbon
    _draw_rings(art, view, 330, top + 288)
    _draw_sides(art, view, top + 2)
    projected = view["r"][0]
    goal, under = view["g"] or ((f"{projected} PROJECTED", "Most runs wins") if projected
                                else ("BATTING FIRST", "Most runs wins"))
    art.goal(top + 594, goal, under, A.rgb(view["a"]))
    _draw_people(art, view, top + 732)
    _draw_over(art, view, top + 980)
    return art.finish()


def _render_break(view):
    paints = [A.rgb(row[1]) for row in view["rows"]]
    art = A.Arena(900, paints, focus=A.rgb(view["nx"][1]))
    art.header(view["h"], view["hs"])
    for index, (name, _, runs, wickets, overs, status, note) in enumerate(view["rows"]):
        left, paint = 40 + index * 405, paints[index]
        middle = left + 195
        art.beam(middle, 136, 640, 390, paint, 1 if note else .55)
        art.panel(left, 150, left + 390, 640, paint, lit=bool(note))
        art.names(middle, 226, name.upper(), 46, 340)
        if status == "wait":
            art.write(middle, 440, "Yet to bat", "display", 48, A.DIM, anchor="ms")
            continue
        art.led(middle, 400, f"{runs}/{wickets}", paint, 320)
        art.write(middle, 520, f"{overs} overs", "bold", 32, A.SOFT, anchor="ms")
        if note:
            art.pill(middle, 582, note, paint)
    name, colour = view["nx"]
    art.goal(668, f"{name.upper()} BAT NEXT", " ".join(view["aim"]) if view["aim"] else "", A.rgb(colour))
    art.write(640, 852, view["who"], "text", 38, A.SOFT, anchor="ms", width=1160)
    return art.finish()


def jpeg(view):
    """JPEG bytes, or None for a picture an older version named."""
    if view.get("v") != VERSION:
        return None
    out = io.BytesIO()
    render(view).save(out, "JPEG", quality=86)
    return out.getvalue()
