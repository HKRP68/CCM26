"""The approach card of a World Tour match, as a picture.

It leads the card you play from. :func:`view` reduces a match to the few values that are
drawn, so the picture changes only when something on it does: picking a bowler or a pace
does not. In the middle of an over the card is in words: one picture an over is enough, and
playing ball by ball stays quick. The signed link and the upload are the ones of every other approach card
(``services.ispl_card_image``, ``services.ispl_card_sender``).
"""
import logging

from PIL import ImageDraw

from services import cipl_card_image as league, cipl_match as cm
from services.s7 import brand as B
from services.world_tour import boss, game as G, heritage, look as L, moments, teams as T

logger = logging.getLogger(__name__)
MODE, VERSION = "wt", 1                 # bump the version when the drawing changes
W, EDGE = L.W, L.EDGE
RACE, OVER, STARS, BARS, LEAD = 142, 104, 104, 190, 214
ASKS = {"bat": "HOW DO YOU BAT?", "bowl": "PICK A BOWLER AND A PLAN",
        "follow_on": "ENFORCE THE FOLLOW-ON?"}


# ── What is drawn ────────────────────────────────────────────────────

def _title(g):
    kind = g["kind"]
    if kind == "tour":
        ladder = T.ladder(g["fmt"])
        place = f"{T.FORMATS[g['fmt']]['short']} · side {ladder.index(T.BY_ID[g['stage']]) + 1} of {len(ladder)}"
        return place + (f" · defence {g['level']}" if g["level"] else "")
    if kind == "heritage":
        return f"Heritage · champions of season {heritage.BY_ID[g['stage']].season}"
    return {"daily": lambda: f"Daily chase · day {g['day']}", "boss": lambda: f"Weekly boss · week {g['week']}",
            "duel": lambda: "Challenge a friend", "throne": lambda: "Champion XI", "moment": lambda: "Great moments"}[kind]()


def _stars(g):
    stage = G.stage_of(g)
    if stage is None:
        return None
    seen, state = G.facts_now(g), {"★": 1, "☆": 0, "✖": -1}
    return [[0, "Win the match"]] + [
        [state[mark], text] for mark, text in (T.goal_now(goal, seen) for goal in stage.stars)]


def _style(p):
    arm = "Left-arm " if p.get("bowl_hand") == "Left" and "Left" not in p["bowl_style"] else ""
    return arm + p["bowl_style"]


def _over_view(g, asked):
    s = g["live"]
    balls, left = cm.balls_bowled(s), cm.total_balls(s) - cm.balls_bowled(s)
    raw = league.live_view(s, league.BAT if asked == "bat" else league.BOWLER, colours=[])
    styles = {league._latin(p["name"], "Bowler"): _style(p) for p in s["bowl_xi"]}
    v = dict(
        k="o", ask=asked, s=raw["s"], o=L.overs(balls), n=raw["n"],
        bat=raw["bat"], bowl=[dict(p, st=styles.get(p["n"], "")) for p in raw["bowl"]], now=raw["now"],
        ps=raw["ps"], pit=raw["pitch"], sup=bool(g["super"]))
    # The overs of a great moment before you came in are not known, so there is no chart.
    if g["kind"] != "moment" and not g["super"]:
        v.update({"or": raw["or"], "ow": raw["ow"], "gor": raw["gor"]})
    if raw["or"] and not (g["kind"] == "moment" and not g["last"]):
        v.update(l=raw["l"], lr=raw["or"][-1])
    if raw["c"]:
        chance = None if g["super"] else G.my_chance(s)
        v["c"] = dict(need=raw["c"]["need"], balls=left, rrr=raw["c"]["rrr"], target=s["target"], crr=raw["crr"],
                      then=raw["c"]["then"] if "gor" in v else None, win=chance)
        if g["kind"] not in ("daily", "moment") and not g["super"]:
            v["inn1"] = raw["inn1"]
    elif balls:
        v["crr"] = raw["crr"]
        if balls >= 12:
            v["p"] = round(s["total_runs"] + cm.current_run_rate(s) * left / 6)
    return v


def _test_view(g, asked):
    from services import fiveday_match as fd, mtest_forecast, mtest_match as M
    s, me = g["live"], g["me"]
    v = s["view"]
    past = [[inn["bat"] == me, int(inn["runs"]), int(inn["wickets"]), bool(inn.get("declared"))] for inn in s["archive"]]
    out = dict(k="t", ask=asked, day=int(s["clock"]["day"]), days=len(s["days"]) if isinstance(s.get("days"), list) else 5,
               ses=fd.session_name(s), past=past, lead=M.lead(s, me), no=int(s["innings_no"]), pit=fd.pitch_label(s))
    if asked == "follow_on":
        return out
    pair = [str(r) for r in ((v.get("field") or {}).get("bowlers") or ())] if asked == "bat" else []
    used = pair or [str(r) for r in v.get("pair") or ()]
    attack = {str(p["roster_id"]): p for p in v["bowl_xi"]}
    order = v["batting_order"]
    at = [i for i in dict.fromkeys((v["striker_idx"], v["non_striker_idx"])) if i < len(order)]
    out.update(
        s=[int(v["total_runs"]), int(v["total_wickets"])], o=L.overs(cm.balls_bowled(v)),
        bat=[league._batter(v, order[i]) for i in at], ps=[int(v.get("partnership_runs") or 0), int(v.get("partnership_balls") or 0)],
        bowl=[dict(league._bowler(v, attack[r]), st=_style(attack[r])) for r in used if r in attack][:2], now=bool(pair),
        left=fd.overs_left(s), ball=fd.ball_label(v))
    if v["target"]:
        out["need"] = int(v["target"] - v["total_runs"])
    odds = mtest_forecast.forecast(s)
    if odds:
        mine, foe = ("bat", "bowl") if M.batting_idx(s) == me else ("bowl", "bat")
        out["odds"] = [int(odds[mine]), int(odds["draw"]), int(odds[foe])]
    if g["last"]:
        o = g["last"][-1]
        out["sp"] = [int(o["runs"]), int(o["wickets"]), int(o["overs"])]
    return out


def view(g, uid=None):
    """The drawn values of a match in progress, JSON-safe, or ``None`` when there is no picture to show."""
    asked = G.turn(g)
    if asked not in ("bat", "bowl", "follow_on") or g["live"].get("over_in_progress"):
        return None
    lent = g["kind"] in ("daily", "moment") or g.get("lent")
    v = _test_view(g, asked) if g["fmt"] == "test" else _over_view(g, asked)
    batting = asked == "bat" or asked == "follow_on"
    v = dict(v, m=MODE, v=VERSION, u=None if lent else uid, w=g["names"], me=batting, t=_title(g), st=_stars(g))
    return dict(v, foe=g["owner"]) if g["kind"] == "throne" else v


def url(g, uid=None):
    """The signed link that names this picture, or ``None`` to use the card in words."""
    from services.ispl_card_image import decode, link
    try:
        v = view(g, uid)
        found = v and link(v)
        # A link too long to be read back would only come up empty.
        return found if found and decode(found.rsplit("/", 1)[1].removesuffix(".jpg")) else None
    except Exception:
        logger.exception("World Tour approach picture skipped")
        return None


# ── Drawing ──────────────────────────────────────────────────────────

def _middle(image, big, small, title):
    L.mark(image, W / 2, 44)
    B.lean(image, W / 2, 168, big, "figure", 132, L.WHITE, anchor="m", width=430, floor=.4)
    B.write(image, W / 2 - 8, 212, small, "name", 40, L.WHITE, anchor="ms", width=400)
    B.write(image, W / 2 - 14, 248, title.upper(), "name", 28, L.SOFT, anchor="ms", width=380)


def _race(image, y, v, a, b):
    """What is needed or where it is heading, and one track for it."""
    c, runs = v.get("c"), v["s"][0]
    L.fill(image, y, RACE, L.INK)
    small, big = ("name", 42), ("figure", 62)
    x0, x1, at = EDGE, W - EDGE, y + 88
    foot, marks = [], []
    if c:
        end = c["target"]
        said = [("NEED", *small, L.GOLD), (c["need"], *big, L.WHITE), ("FROM", *small, L.GOLD), (c["balls"], *big, L.WHITE)]
        right = [("YOUR CHANCE", *small, L.GOLD), (f"{c['win']}%", *big, L.WHITE)] if c["win"] is not None else []
        foot = [f"Rate {c['crr']}", f"Needed {c['rrr']}"]
        tail = f"Target {end}"
        if c["then"]:
            then, down = c["then"]
            marks.append(then)
            gap = runs - then
            foot.append(f"{L.short(b)} were {then}" + ("" if down is None else f"/{down}") + " here"
                        + (f", you are {abs(gap)} {'ahead' if gap > 0 else 'behind'}" if gap and v["me"] else ""))
    elif v.get("p"):
        end = v["p"]
        said = [("HEADING FOR", *small, L.GOLD), (end, *big, L.WHITE)]
        right, tail = [("RUN RATE", *small, L.GOLD), (v["crr"], *big, L.WHITE)], ""
        foot = [f"{v['pit']} pitch"]
    else:
        end, tail, right = 1, "", []
        said = [("A NEW INNINGS" if not v["s"][0] else "SETTLING IN", *big, L.WHITE)]
        foot = [f"{v['pit']} pitch"]
    B.row(image, x0, y + 60, said, slant=True)
    if right:
        B.row(image, x1, y + 60, right, anchor="r", slant=True)
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((x0, at - 7, x1, at + 7), 7, fill=L.TRACK)
    share = min(1, runs / max(end, 1)) if c or v.get("p") else 0
    if share:
        draw.rounded_rectangle((x0, at - 7, max(x0 + 14, x0 + (x1 - x0) * share), at + 7), 7, fill=B.bright(a.colour, 90))
    for value in marks:
        x = x0 + (x1 - x0) * min(1, value / max(end, 1))
        draw.rectangle((x - 3, at - 14, x + 3, at + 14), fill=L.WHITE)
    B.write(image, x0, y + 130, "  ·  ".join(foot), "text", 31, L.SOFT, width=x1 - x0 - 190)
    if tail:
        B.write(image, x1, y + 130, tail, "text", 31, L.SOFT, anchor="rs")


def _people(image, y, v, a, b):
    y = L.titles(image, y, "BATTING", L.BAT_AT)
    for i, p in enumerate(v["bat"][:2]):
        y = L.batter(image, y, a, p, lit=i == 0)
    if v["bowl"]:
        y = L.titles(image, y, "BOWLING NOW" if v["now"] else "BOWLING", L.BOWL_AT)
        for i, p in enumerate(v["bowl"][:2]):
            y = L.bowler(image, y, b, p, lit=v["now"] and (i == 0 or v["k"] == "t"))
    return y


def _people_tall(v):
    return L.TITLE + L.LINE * len(v["bat"][:2]) + (L.TITLE + L.LINE * len(v["bowl"][:2]) if v["bowl"] else 0)


def _last(image, y, v):
    """The stand on the left, the last over on the right."""
    runs, balls = v["ps"]
    L.label(image, EDGE, y + 44, "TOGETHER")
    B.write(image, EDGE, y + 88, f"{runs} off {balls}", "figure", 42, L.WHITE)
    if v.get("l"):
        L.label(image, 420, y + 44, "LAST OVER", "r")
        B.write(image, 412, y + 88, f"{v['lr']} run{'' if v['lr'] == 1 else 's'}", "figure", 42, L.WHITE, anchor="rs")
        L.chips(image, y + 16, v["l"], 450, W - EDGE + 10)


def _draw_overs(v, mine, theirs):
    a, b = (mine, theirs) if v["me"] else (theirs, mine)
    stars, bars = STARS if v["st"] else 0, BARS if v.get("or") else 0
    people = _people_tall(v)
    image = L.ground(L.HEAD + RACE + people + OVER + stars + bars + L.BAR)
    inn = v.get("inn1")
    made = f"{L.short(b)} made {inn[0]}/{inn[1]}" if inn else "Bowling"
    L.header(image, a, b, ((L.called(a).upper(), L.WHITE), (made.upper() if inn else L.called(b).upper(), L.WHITE)))
    _middle(image, f"{v['s'][0]}/{v['s'][1]}", "SUPER OVER" if v["sup"] else f"{v['o']} of {v['n']} overs", v["t"])
    _race(image, L.HEAD, v, a, b)
    y = _people(image, L.HEAD + RACE, v, a, b)
    _last(image, y, v)
    y += OVER
    if stars:
        L.fill(image, y, stars, L.INK)
        L.star_row(image, y, stars, v["st"])
        y += stars
    if bars:
        rows = [(a, v["or"], v["ow"])]
        if v.get("gor"):
            rows.insert(0, (b, v["gor"], []))
        L.over_bars(image, y, bars, rows, v["n"])
    L.banner(image, image.height - L.BAR, ASKS[v["ask"]], mine)
    return image


def _innings(image, y, v, mine, theirs):
    """The innings already played, one box each."""
    x = EDGE
    for own, runs, wickets, declared in v["past"]:
        who = mine if own else theirs
        words = f"{runs}" + ("" if wickets >= 10 else f"/{wickets}") + (" dec" if declared else "")
        ImageDraw.Draw(image).rectangle((x, y + 14, x + 10, y + 58), fill=B.bright(who.colour, 80))
        x += 22 + B.write(image, x + 22, y + 52, L.short(who), "name", 38, L.SOFT) + 12
        x += B.write(image, x, y + 53, words, "figure", 44, L.WHITE) + 40


def _lead(image, y, v, mine, theirs):
    """The state of a Test in one line, then your chances as one bar in three parts."""
    L.fill(image, y, LEAD, L.INK)
    small, big = ("name", 42), ("figure", 62)
    if v.get("need") is not None:
        said = [("NEED", *small, L.GOLD), (v["need"], *big, L.WHITE), ("MORE", *small, L.GOLD)]
    elif v["no"] == 1:
        said = [("FIRST INNINGS", *big, L.WHITE)]
    elif not v["lead"]:
        said = [("SCORES LEVEL", *big, L.WHITE)]
    else:
        said = [("YOU LEAD BY" if v["lead"] > 0 else "YOU TRAIL BY", *small, L.GOLD), (abs(v["lead"]), *big, L.WHITE)]
    B.row(image, EDGE, y + 60, said, slant=True)
    B.row(image, W - EDGE, y + 58, [(f"{v['left']} OVERS LEFT", "name", 40, L.SOFT)], anchor="r", slant=True)
    x0, x1, top = EDGE, W - EDGE, y + 82
    if v.get("odds"):
        x, draw = x0, ImageDraw.Draw(image)
        for share, word, colour in zip(v["odds"], ("WIN", "DRAW", "LOSE"), (L.GREEN, L.SOFT, L.RED)):
            wide = (x1 - x0) * share / max(1, sum(v["odds"]))
            draw.rectangle((x, top, x + max(0, wide - 4), top + 44), fill=colour)
            words = f"{word} {share}%"
            if wide > B.font("figure", 34).getlength(words) + 16:
                B.write(image, x + (wide - 4) / 2, top + 35, words, "figure", 34, L.INK, anchor="ms")
            elif wide > 50:
                B.write(image, x + (wide - 4) / 2, top + 34, f"{share}%", "figure", 28, L.INK, anchor="ms", width=wide - 8)
            x += wide
    if v["past"]:
        _innings(image, y + 140, v, mine, theirs)
    else:
        B.write(image, x0, y + 190, f"{v['pit']} pitch  ·  {v['ball']}", "text", 32, L.SOFT)


def _days(image, y, v):
    """Five boxes, today's in gold."""
    L.label(image, EDGE, y + 44, "TOGETHER")
    B.write(image, EDGE, y + 88, f"{v['ps'][0]} off {v['ps'][1]}", "figure", 42, L.WHITE)
    if v.get("sp"):
        runs, wickets, overs = v["sp"]
        L.label(image, 300, y + 44, "LAST SPELL")
        B.write(image, 292, y + 88, f"{runs}/{wickets} in {overs}", "figure", 42, L.WHITE)
    draw = ImageDraw.Draw(image)
    for day in range(1, 6):
        x, now = W - EDGE - (6 - day) * 132 + 12, day == v["day"]
        draw.rounded_rectangle((x, y + 18, x + 120, y + 88), 10, fill=L.GOLD if now else L.PLATE if day > v["day"] else L.TRACK)
        B.write(image, x + 60, y + (50 if now else 66), f"DAY {day}", "figure", 34, L.INK if now else L.SOFT, anchor="ms")
        if now:
            B.write(image, x + 60, y + 78, v["ses"].upper(), "name", 25, L.INK, anchor="ms", width=108)


def _draw_test(v, mine, theirs):
    a, b = (mine, theirs) if v["me"] else (theirs, mine)
    stars = STARS if v["st"] else 0
    ask = v["ask"] == "follow_on"
    image = L.ground(L.HEAD + (150 if ask else LEAD + _people_tall(v) + OVER) + stars + L.BAR)
    L.header(image, a, b, ((L.called(a).upper(), L.WHITE), (L.called(b).upper(), L.WHITE)))
    y = L.HEAD
    if ask:
        _middle(image, f"+{v['lead']}", f"Day {v['day']}, {v['ses'].lower()}", v["t"])
        L.fill(image, y, 150, L.INK)
        _innings(image, y + 40, v, mine, theirs)
        y += 150
    else:
        _middle(image, f"{v['s'][0]}/{v['s'][1]}", f"{v['o']} overs", v["t"])
        _lead(image, y, v, mine, theirs)
        y = _people(image, y + LEAD, v, a, b)
        _days(image, y, v)
        y += OVER
    if stars:
        L.fill(image, y, stars, L.INK)
        L.star_row(image, y, stars, v["st"])
    L.banner(image, image.height - L.BAR, "PICK TWO BOWLERS AND A PLAN" if v["ask"] == "bowl" else ASKS[v["ask"]], mine)
    return image


def draw(v):
    return (_draw_test if v["k"] == "t" else _draw_overs)(v, *L.sides(*v["w"], v["u"], v.get("foe")))


def jpeg(v):
    """JPEG bytes for ``ispl_card_image.jpeg_for``. ``None`` for a drawing of an older version."""
    return B.jpeg(draw(v), 82, light=True) if v.get("v") == VERSION else None
