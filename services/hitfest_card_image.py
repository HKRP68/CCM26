"""HitFest's pictures.

* ``live``  one delivery: the score, what just happened and who is batting;
* ``turn``  the next manager walks out, with the last over above them;
* ``cast``  every manager's three batters, before the first ball;
* ``cover`` the result: the winner, the final table and the awards.

Each view holds only what is drawn, never the clock, so an edit that changes
nothing here reuses the picture Telegram already has. The look is HitFest's own
(``services/hitfest_theme.py``). Signing, upload and the link belong to
``services/ispl_card_image.py``; it hands a view marked ``"m": "hitfest"`` back
here to be drawn.
"""

import io
import logging

from services import hitfest_arena as A, hitfest_drama as D, hitfest_engine as E, hitfest_modes as M
from services import hitfest_theme as C
from services.hitfest_theme import GOLD, GREEN, LINE, NAVY, RED, SOFT, WHITE, long, mix, plain, side
from services.ispl_card_image import link

logger = logging.getLogger(__name__)

#: Bumped when the drawing changes, so Telegram does not reuse an old picture.
VERSION = 1
MODE = "hitfest"
MAX_ROWS = 10
ROLES = ("On strike", "Partner", "In reserve")


# ── What the pictures show ───────────────────────────────────────────────

def _seats(s):
    """Each manager's place by Telegram id, which rounds never reshuffle."""
    return {p["tg"]: i for i, p in enumerate(sorted(s["players"], key=lambda p: p["tg"]))}


def _name(p, seats):
    return plain(p["name"], f"Player {seats[p['tg']] + 1}")[:26]


def _format(s):
    mode = M.get(s.get("format") or "") or {}
    return plain(mode.get("label"), A.ruleset(s))


def _round(s):
    overs = int(s.get("overs") or 1)
    return "One over each" if overs == 1 else f"Round {min(overs, s.get('round', 0) + 1)} of {overs}"


def _page(battle, kind, /, **values):
    s = battle["state"]
    return {"m": MODE, "v": VERSION, "p": kind, "n": int(battle["id"]), "f": _format(s), **values}


def _glyph(d):
    """One ball, ``*`` at the end when it was played for the manager."""
    kind, runs = d.get("outcome"), int(d.get("runs") or 0)
    if kind == "wicket":
        mark = "W"
    elif kind == "lb":
        mark = f"LB{runs}"
    elif kind in ("wide", "noball"):
        mark = ("WD" if kind == "wide" else "NB") + (f"+{runs - 1}" if runs > 1 else "")
    else:
        mark = str(runs)
    return mark + ("*" if d.get("auto") else "")


def _over(over):
    balls = [_glyph(d) for d in over]
    return balls + [""] * max(0, E.LEGAL_BALLS - sum(bool(d.get("legal")) for d in over))


def _trio_name(p, index):
    trio = p.get("trio") or []
    known = isinstance(index, int) and 0 <= index < len(trio)
    return plain(trio[index].get("name"), "Batter")[:26] if known else ""


def _event(s, p):
    """``[kind, headline, line under it]`` for the last ball."""
    over = s.get("over") or []
    if not over:
        return ["ready", "READY", "Six balls, two wickets"]
    last = over[-1]
    kind, runs = last.get("outcome"), int(last.get("runs") or 0)
    batter = _trio_name(p, last.get("batter")) or "The batter"
    if kind in ("4", "6", "9"):
        run = A._streak(over, kind)
        word = {"4": "FOUR", "6": "SIX", "9": "NINE"}[kind]
        if run >= 3:
            return [kind, f"{run} {word}{'ES' if kind == '6' else 'S'}", f"{batter}, in a row"]
        return [kind, f"{word} AGAIN" if run == 2 else word, batter]
    if kind == "wicket":
        rows = (s.get("innings") or {}).get("bat") or ()
        how = plain(next((e.get("how") for e in rows if e["i"] == last.get("batter")), None), "out").lower()
        return ["W", "OUT", f"{batter}, {how}" if how != "out" else batter]
    if kind == "wide":
        return ["x", "WIDE", f"+{runs}, bowl it again"]
    if kind == "noball":
        return ["x", "NO BALL", f"+{runs}, free hit next"]
    if kind == "lb":
        return ["x", "LEG BYE", f"+{runs}"]
    if runs == 0:
        return ["0", "DOT BALL", batter]
    return ["r", f"{runs} RUN{'' if runs == 1 else 'S'}", batter]


def _goal(s, p, legal):
    """``[words, line under them]``: what this manager needs, or leads by."""
    left = max(0, E.LEGAL_BALLS - legal)
    balls = f"{left} ball{'' if left == 1 else 's'}"
    seats = _seats(s)
    others = [q for q in s["players"] if q is not p and not q.get("forfeited")]
    if not others:
        return None
    best = max(others, key=E.total)
    ahead = E.total(p) - E.total(best)
    if not any(q["balls"] or q["runs"] for q in others):
        return ["SET THE PACE", f"{balls} left, first to bat"]
    if ahead > 0:
        return [f"LEADS BY {ahead}", f"ahead of {_name(best, seats)}, {balls} left"]
    return [f"NEEDS {1 - ahead} TO LEAD", f"{_name(best, seats)} has {E.total(best)}, {balls} left"]


def _place(s, p):
    return next((rank for rank, q in E.standings(s) if q is p), 0)


def live_view(b):
    s = b["state"]
    p, seats, inn, over = E.active(s), _seats(s), s.get("innings"), s.get("over") or []
    legal = sum(bool(d.get("legal")) for d in over)
    runs = inn["runs"] if inn else sum(d.get("runs", 0) for d in over)
    wickets = inn["wkts"] if inn else sum(d.get("outcome") == "wicket" for d in over)
    bat = []
    for slot in dict.fromkeys((inn["strike"], inn["non_strike"])) if inn else ():
        e = inn["bat"][slot]
        if not e.get("out"):
            bat.append([_trio_name(p, e["i"]) or "Batter", e["runs"], e["balls"], e["fours"], e["sixes"],
                        slot == inn["strike"]])
    many = int(s.get("overs") or 1) > 1
    return _page(b, "live", h=_round(s), who=_name(p, seats), c=seats[p["tg"]], s=f"{runs}/{wickets}",
                 o=A.over_notation(legal), t=E.total(p) if many else None,
                 k=_place(s, p), np=len(s["players"]), b=_over(over), x=_event(s, p), bat=bat,
                 g=_goal(s, p, legal), d=runs if s.get("double") else None)


def turn_view(b):
    s = b["state"]
    p, seats, last = E.active(s), _seats(s), s.get("last_turn") or {}
    trio = p.get("trio") or []
    order = [i for i in (p.get("order") or [0, 1, 2]) if i < len(trio)]
    told = None
    if last:
        # The last over names its manager; their own log has its deliveries.
        who = next((q for q in s["players"] if q["name"] == last["name"] and E.total(q) == last["total"]), None)
        balls = [_glyph(d) for d in who["deliveries"] if d.get("round") == last.get("round")] if who else []
        told = [_name(who, seats) if who else plain(last["name"], "The last manager")[:26],
                seats[who["tg"]] if who else 0, f"{last['runs']}/{last['wickets']}", balls[:18],
                bool(last.get("forfeited"))]
    ended = last["round"] + 1 if last and last.get("round") is not None and last["round"] != s.get("round") else 0
    race = [[rank, _name(q, seats), E.total(q), seats[q["tg"]]] for rank, q in E.standings(s)
            if not q.get("forfeited")][:4]
    return _page(b, "turn", h=_round(s), who=_name(p, seats), c=seats[p["tg"]], t=E.total(p),
                 trio=[[_trio_name(p, i), int(trio[i].get("rating") or 0)] for i in order],
                 l=told, e=ended, r=race if last else [], g=_goal(s, p, 0))


def cast_view(b):
    s, seats = b["state"], _seats(b["state"])
    rows = []
    for p in s["players"][:MAX_ROWS]:
        trio = p.get("trio") or []
        order = [i for i in (p.get("order") or [0, 1, 2]) if i < len(trio)]
        rows.append([_name(p, seats), seats[p["tg"]],
                     [[_trio_name(p, i), int(trio[i].get("rating") or 0)] for i in order]])
    bowler = (s.get("bowlers") or [{}])[0]
    return _page(b, "cast", h=_round({**s, "round": 0}) if s.get("overs") == 1 else f"{s.get('overs')} rounds",
                 rows=rows, more=max(0, len(s["players"]) - MAX_ROWS), bowl=plain(bowler.get("name"))[:26])


def cover_view(b):
    s, seats = b["state"], _seats(b["state"])
    ordered = E.standings(s)
    winners = [p for rank, p in ordered if rank == 1]
    rows = [[rank, _name(p, seats), E.total(p), int(p["wickets"]), A.over_notation(p["balls"]), seats[p["tg"]],
             bool(p.get("forfeited"))] for rank, p in ordered]
    awards = D.match_awards(s)
    honours = []
    for key, title in (("six_machine", "Most sixes"), ("best_over", "Best over"),
                       ("best_strike_rate", "Best strike rate")):
        award = awards.get(key)
        if award:
            who = [next(_name(p, seats) for p in s["players"] if p["name"] == name) for name in award["who"]]
            names = who[0] if len(who) == 1 else f"{who[0]} and {len(who) - 1} more" if len(who) > 2 else " and ".join(who)
            honours.append([title, names, award["detail"].replace("SR ", "strike rate ")])
    top = winners[0] if winners else None
    return _page(b, "cover", h=f"{s.get('overs')} round{'' if s.get('overs') == 1 else 's'}",
                 win=[_name(p, seats) for p in winners][:3], ties=len(winners), c=seats[top["tg"]] if top else 0,
                 s=E.total(top) if top else 0,
                 st=[top["sixes"], top["fours"], top["nines"]] if len(winners) == 1 else None,
                 rows=rows[:MAX_ROWS], more=max(0, len(rows) - MAX_ROWS), aw=honours)


_VIEWS = {"live": live_view, "turn": turn_view, "cast": cast_view, "cover": cover_view}


def picture_url(b, page):
    """The link naming this page, or None to leave the card as text."""
    try:
        from services import community_config_service as config
        if not config.get("hitfest.graphic_card", True):
            return None
        return link(_VIEWS[page](b))
    except Exception:
        logger.exception("HitFest %s picture skipped", page)
        return None


# ── Drawing ──────────────────────────────────────────────────────────────

_FLIGHT = {"6": "six", "9": "six", "4": "four", "W": "out"}
LEFT, RIGHT = 36, 1244


def _ordinal(n):
    end = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{end}"


def _header(page, view):
    """The name of the game, and which battle and round this is."""
    page.card(LEFT, 34, LEFT + 12, 86, RED, radius=6, shadow=False)
    page.write(LEFT + 30, 83, "HITFEST", "figure", 70, NAVY)
    wide = page.tag(RIGHT, 60, view["h"], NAVY, WHITE, anchor="r")
    page.write(RIGHT - wide - 22, 70, view["f"], "text", 30, SOFT, anchor="rs", width=440)


def _goal_card(page, left, top, right, bottom, goal):
    words, note = goal
    good = words.startswith(("LEAD", "SET"))
    colour, middle = GREEN if good else RED, (left + right) / 2
    page.card(left, top, right, bottom)
    page.figure(middle, top + (bottom - top) * .4, words, 84, colour, anchor="m", width=right - left - 60)
    page.write(middle, top + (bottom - top) * .78, note, "text", 30, SOFT, anchor="mm", width=right - left - 60)


def _live(view):
    page = C.Page(956)
    _header(page, view)
    colour = side(view["c"])
    kind, word, note = view["x"]
    page.feature(LEFT, 120, RIGHT, 556, view["c"], flight=_FLIGHT.get(kind))
    light = mix(colour, WHITE, .86)
    # The manager, this over's score and where that leaves them.
    page.write(80, 196, view["who"], "name", 46, WHITE, width=600)
    page.figure(74, 338, view["s"], 290, WHITE, width=560)
    x = 80
    for words, strong in ((f"{view['o']} overs", False),
                          (f"Total {view['t']}" if view["t"] is not None else "", True),
                          (f"{_ordinal(view['k'])} of {view['np']}" if view["k"] else "", False)):
        if words:
            x += page.tag(x, 498, words, WHITE if strong else mix(colour, NAVY, .34), NAVY if strong else WHITE,
                          size=30) + 14
    # What just happened.
    loud = kind in _FLIGHT
    page.figure(1196, 306 if loud else 318, word, 210 if loud else 130, GOLD if kind in ("6", "9") else WHITE, anchor="r", width=520)
    page.write(1196, 440 if loud else 408, note, "text", 34, light, anchor="rs", width=500)
    if view["d"] is not None:
        page.tag(1196, 178, f"Double Trouble: {view['d']} of 10", GOLD, NAVY, anchor="r", size=26)
    # The over, ball by ball.
    page.card(LEFT, 580, RIGHT, 716)
    auto = any(g.endswith("*") for g in view["b"])
    page.balls(70, 638 if auto else 648, 1210, view["b"], 40 if auto else 44)
    # At the crease, and what they are playing for.
    page.card(LEFT, 740, 668, 916)
    rows = view["bat"] or [["At the crease", None, None, 0, 0, False]]
    for step, (name, runs, balls, _, _, strike) in enumerate(rows[:2]):
        y = (788, 868)[step] if len(rows) > 1 else 828
        if strike:
            page.dot(74, y, 9, colour)
        page.write(100, y + 1, name, "text", 36, NAVY if strike else SOFT, anchor="lm", width=340)
        if runs is not None:
            page.figure(538, y, runs, 62, NAVY, anchor="r")
            page.write(550, y + 1, f"off {balls}", "text", 28, SOFT, anchor="lm")
    if len(rows) > 1:
        page.card(70, 827, 634, 829, LINE, radius=1, shadow=False)
    if view["g"]:
        _goal_card(page, 692, 740, RIGHT, 916, view["g"])
    return page.finish()


def _lines(name, kind, size, width):
    """A long name on two lines rather than one tiny one."""
    words = name.split()
    if len(words) < 2 or long(name, kind, size) <= width:
        return [name]
    pairs = [(" ".join(words[:i]), " ".join(words[i:])) for i in range(1, len(words))]
    return list(min(pairs, key=lambda pair: max(long(line, kind, size) for line in pair)))


def _turn(view):
    page = C.Page(1064 if view["l"] else 904)
    _header(page, view)
    top = 120
    if view["l"]:                                  # the last over first
        name, index, score, balls, gone = view["l"]
        page.card(LEFT, top, RIGHT, top + 136)
        page.card(LEFT + 26, top + 30, LEFT + 34, top + 106, side(index), radius=4, shadow=False)
        page.write(96, top + 56, f"End of round {view['e']}" if view["e"] else "Last over", "text", 28, SOFT)
        page.write(96, top + 100, name, "name", 34, NAVY, width=330)
        page.figure(590, top + 70, "forfeit" if gone else score, 92, NAVY, anchor="r", width=150)
        auto = any(g.endswith("*") for g in balls)
        page.balls(620, top + (58 if auto else 68), 1216, balls, 34)
        top += 160
    colour = side(view["c"])
    page.feature(LEFT, top, RIGHT, top + 210, view["c"])
    page.write(80, top + 66, "You're up", "text", 36, mix(colour, WHITE, .86))
    page.write(78, top + 150, view["who"], "name", 84, WHITE, width=840)
    if view["l"]:
        page.write(1196, top + 66, "Total", "text", 32, mix(colour, WHITE, .86), anchor="rs")
        page.figure(1196, top + 128, view["t"], 130, WHITE, anchor="r")
    y, wide = top + 234, 386
    for step, (name, rating) in enumerate(view["trio"][:3]):
        left = LEFT + step * (wide + 25)
        page.card(left, y, left + wide, y + 250)
        page.write(left + 30, y + 52, ROLES[step], "text", 28, SOFT)
        page.figure(left + 28, y + 112, rating or "-", 108, colour if step < 2 else SOFT)
        lines = _lines(name, "name", 36, wide - 56)
        size = min(C.fit(line, "name", 36 if len(lines) < 2 else 31, wide - 56) for line in lines)
        for row, line in enumerate(lines):
            page.write(left + 30, y + 220 - (len(lines) - 1 - row) * size * 1.12, line, "name", size, NAVY,
                       width=wide - 56)
    y += 274
    race, goal = view["r"], view["g"] or ["SET THE PACE", "Six balls, two wickets"]
    goal = [goal[0].replace("NEEDS", "NEED").replace("LEADS", "LEAD"), goal[1]]
    if race:
        page.card(LEFT, y, 668, y + 200)
        row = 176 / max(3, len(race))
        for step, (rank, name, total, index) in enumerate(race):
            line = y + 12 + row * (step + .5 + max(0, 3 - len(race)) / 2)
            page.dot(82, line, row * .4, side(index), rank)
            page.write(118, line + 1, name, "text", min(32, row * .7), NAVY, anchor="lm", width=400)
            page.figure(636, line, total, min(48, row), NAVY, anchor="r")
    _goal_card(page, 692 if race else LEFT, y, RIGHT, y + 200, goal)
    return page.finish()


def _cast(view):
    rows = view["rows"]
    tall = 136 if len(rows) <= 5 else 112 if len(rows) <= 7 else 96
    foot = 76 if view["more"] or view["bowl"] else 20
    page = C.Page(222 + len(rows) * (tall + 16) + foot)
    _header(page, view)
    page.write(LEFT, 184, "The line-up", "name", 56, NAVY)
    for step, (name, index, trio) in enumerate(rows):
        y, colour = 214 + step * (tall + 16), side(index)
        page.card(LEFT, y, RIGHT, y + tall)
        page.feature(LEFT, y, 396, y + tall, index, radius=26)
        lines = _lines(name, "name", 32, 316)
        for row, line in enumerate(lines):
            page.write(216, y + tall / 2 + (row - (len(lines) - 1) / 2) * 36 + 1, line, "name", 32, WHITE, anchor="mm",
                       width=316)
        for place, (batter, rating) in enumerate(trio[:3]):
            x = 424 + place * 272
            page.figure(x, y + tall * .5, rating or "-", 62, colour if place < 2 else SOFT)
            lines = _lines(batter, "text", 28, 176)
            for row, line in enumerate(lines):
                page.write(x + 66, y + tall / 2 + (row - (len(lines) - 1) / 2) * 32 + 1, line, "text", 28, NAVY,
                           anchor="lm", width=190)
    y = 214 + len(rows) * (tall + 16) + 32
    if view["more"]:
        page.write(LEFT, y + 10, f"and {view['more']} more", "text", 30, SOFT)
    if view["bowl"]:
        page.write(RIGHT, y + 10, f"First to bowl: {view['bowl']}", "text", 30, SOFT, anchor="rs")
    return page.finish()


def _cover(view):
    others = [row for row in view["rows"] if row[0] != 1 or not view["win"]]
    tall = 76 if len(others) <= 4 else 62
    table = len(others) * tall + 28 if others else 0
    end = 706 + (table + 24 if table else 0)
    page = C.Page(end + (150 if view["aw"] else 0) + (50 if view["more"] else 16))
    _header(page, view)
    colour = side(view["c"])
    names = view["win"]
    page.feature(LEFT, 120, RIGHT, 682, view["c"], flight="six" if names else None)
    light = mix(colour, WHITE, .86)
    title = "No winner" if not names else "It's a tie" if view["ties"] > 1 else "Winner"
    page.tag(80, 190, title, GOLD, NAVY, size=36)
    if view["ties"] > len(names):
        names = names + [f"and {view['ties'] - len(names)} more"]
    lines = _lines(names[0], "name", 104, 960) if len(names) == 1 else names
    if lines:
        size = min(C.fit(line, "name", 104 if len(lines) < 2 else 84 if len(lines) < 3 else 54, 1000) for line in lines)
        base = 330 if len(lines) == 1 else 370
        for step, line in enumerate(lines):
            page.write(78, base - (len(lines) - 1 - step) * size * 1.08 + (len(lines) > 1) * 30, line, "name", size,
                       WHITE, width=1000)
        wide = page.figure(76, 500 if len(lines) < 2 else 530, view["s"], 236, WHITE)
        page.write(100 + wide, 580 if len(lines) < 2 else 610, "runs each" if view["ties"] > 1 else "runs", "text", 44, light)
    if view["st"]:
        words = [f"{n} {word}{'' if n == 1 else more}" for n, word, more in
                 ((view["st"][2], "nine", "s"), (view["st"][0], "six", "es"), (view["st"][1], "four", "s")) if n]
        if words:
            page.write(82, 650, ", ".join(words), "text", 34, light)
    if others:
        page.card(LEFT, 706, RIGHT, 706 + table)
        for step, (rank, name, total, wickets, overs, index, gone) in enumerate(others):
            y = 720 + tall * (step + .5)
            if step:
                page.card(70, y - tall / 2 - 1, 1210, y - tall / 2 + 1, LINE, radius=1, shadow=False)
            page.dot(94, y, tall * .33, side(index), "-" if gone else rank)
            page.write(138, y + 1, name, "name", tall * .44, SOFT if gone else NAVY, anchor="lm", width=600)
            page.write(1080, y + 1, "forfeited" if gone else f"{wickets} out, {overs} overs", "text", 28, SOFT,
                       anchor="rm")
            page.figure(1206, y, total, tall * .78, SOFT if gone else NAVY, anchor="r")
    count = len(view["aw"])
    wide = (RIGHT - LEFT - 24 * (count - 1)) / max(1, count)
    for step, (title, who, detail) in enumerate(view["aw"]):
        x = LEFT + step * (wide + 24)
        page.card(x, end, x + wide, end + 134)
        page.write(x + 26, end + 42, title, "text", 26, SOFT, width=wide - 52)
        page.write(x + 26, end + 80, who, "name", 30, NAVY, width=wide - 52)
        page.write(x + 26, end + 114, detail, "text", 26, RED, width=wide - 52)
    if view["more"]:
        page.write(LEFT, page.height - 16, f"and {view['more']} more managers", "text", 26, SOFT)
    return page.finish()


_DRAW = {"live": _live, "turn": _turn, "cast": _cast, "cover": _cover}


def render(view):
    return _DRAW[view["p"]](view)


def jpeg(view):
    if view.get("v") != VERSION or view.get("p") not in _DRAW:
        return None
    out = io.BytesIO()
    render(view).save(out, "JPEG", quality=86, optimize=False)
    return out.getvalue()
