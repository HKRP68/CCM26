"""The scorecard of a finished World Tour match, in the look of the approach card.

Both sides with their scores, the result, the best three batters and bowlers of each, the
runs of each over (or the days of a Test), the player of the match, and what the match
brought: stars and coins. A cup turns the result and the frame gold.
"""
import logging

from PIL import ImageDraw

from services.s7 import brand as B
from services.world_tour import boss, game as G, heritage, look as L, moments, teams as T

logger = logging.getLogger(__name__)
GOLD = L.GOLD
W, EDGE, HALF = L.W, L.EDGE, L.W // 2
HEAD, NAMES, ROW, SHOWN, CHART, STAR, PRIZE, FOOT = 330, 84, 62, 3, 210, 150, 128, 58


# ── What is drawn ────────────────────────────────────────────────────

def _best_batters(innings, name):
    rows = [b for i in innings if i["team"] == name for b in i["batting"] if b["balls"] or b["out"]]
    rows.sort(key=lambda b: (-b["runs"], b["balls"]))
    return [(b["name"], f"{b['runs']}{'' if b['out'] else '*'}", b["balls"]) for b in rows[:SHOWN]]


def _best_bowlers(innings, name):
    """Over the whole match: a Test gives a bowler two innings."""
    total = {}
    for inn in innings:
        if inn["team"] != name:
            for w in inn["bowling"]:
                row = total.setdefault(w["name"], [0, 0, 0])
                for k, key in enumerate(("wkts", "runs", "balls")):
                    row[k] += w[key]
    rows = sorted(total.items(), key=lambda kv: (-kv[1][0], kv[1][1] / max(1, kv[1][2])))
    return [(n, f"{w}/{r}", L.overs(b)) for n, (w, r, b) in rows[:SHOWN]]


def _star_line(innings, name):
    """What the player of the match did, in figures."""
    bats = [f"{b['runs']}{'' if b['out'] else '*'} ({b['balls']})" for i in innings for b in i["batting"]
            if b["name"] == name and (b["balls"] or b["out"])]
    taken = [w for i in innings for w in i["bowling"] if w["name"] == name]
    if taken and (sum(w["wkts"] for w in taken) or not bats):
        bats.append(f"{sum(w['wkts'] for w in taken)}/{sum(w['runs'] for w in taken)}")
    return "  ·  ".join(bats[-3:])


def _score(inn):
    return f"{inn['runs']}" + ("" if inn["all_out"] else f"/{inn['wickets']}")


def _title(g):
    """``(small line, large line)`` under the name of the tour."""
    if g["kind"] == "daily":
        return f"DAY {g['day']}", "DAILY CHASE"
    if g["kind"] == "moment":
        m = moments.BY_ID[g["moment"]]
        return (f"{m.year}" if m.year else "IT NEVER HAPPENED"), "GREAT MOMENT"
    if g["kind"] == "duel":
        return "10 OVERS", "CHALLENGE"
    if g["kind"] == "heritage":
        return f"SEASON {heritage.BY_ID[g['stage']].season} CHAMPIONS", "HERITAGE"
    if g["kind"] == "throne":
        return "10 OVERS", "CHAMPION XI"
    if g["kind"] == "boss":
        return f"WEEK {g['week']}", "WEEKLY BOSS"
    ladder = T.ladder(g["fmt"])
    return (f"SIDE {ladder.index(T.BY_ID[g['stage']]) + 1} OF {len(ladder)}"
            + (f" · DEFENCE {g['level']}" if g["level"] else "")), f"{T.FORMATS[g['fmt']]['short']} TOUR".upper()


def _cup(g):
    """What to write over a cup won in this match, or ``None``."""
    prize = g.get("reward") or {}
    if prize.get("crown"):
        return "TRIPLE CROWN WINNERS"
    if prize.get("heritage"):
        return "EVERY CMU CHAMPION BEATEN"
    if prize.get("title"):
        cup = T.FORMATS[g["fmt"]]["cup"].upper()
        return f"{cup} DEFENDED" if g["level"] else f"{cup} WINNERS"
    return None


# ── Pieces ───────────────────────────────────────────────────────────

def _head(image, g, a, b, scores):
    slip, inner = 80, 522
    foot = slip * NAMES / HEAD
    B.shape(image, [(0, 0), (inner, 0), (inner - slip, HEAD), (0, HEAD)], L.coat(a, inner, HEAD))
    B.shape(image, [(W - inner + slip, 0), (W, 0), (W, HEAD), (W - inner, HEAD)], L.coat(b, inner, HEAD, -1))
    B.shape(image, [(0, HEAD - NAMES), (inner - slip + foot, HEAD - NAMES), (inner - slip, HEAD), (0, HEAD)], L.INK)
    B.shape(image, [(W - inner + foot, HEAD - NAMES), (W, HEAD - NAMES), (W, HEAD), (W - inner, HEAD)], L.INK)
    L.crest(image, a, (22, 26, 212, HEAD - NAMES - 22))
    L.crest(image, b, (W - 212, 26, W - 22, HEAD - NAMES - 22))
    for who, lines, middle in ((a, scores[0], 342), (b, scores[1], W - 342)):
        ink = B.on(who.colour)
        if len(lines) == 1:
            big, small = lines[0]
            B.lean(image, middle, 150, big, "figure", 112, ink, anchor="m", width=226, floor=.4)
            B.write(image, middle - 6, 200, small, "name", 40, ink, anchor="ms", width=220)
        for n, (big, small) in enumerate(lines if len(lines) > 1 else ()):
            y = 108 + n * 92
            B.lean(image, middle + 28, y, big, "figure", 80, ink, anchor="r", width=150, floor=.4)
            B.write(image, middle + 44, y - 4, small, "name", 32, ink, width=84)
    B.write(image, 24, HEAD - 24, L.called(a).upper(), "name", 58, L.WHITE, width=inner - slip - 48)
    B.write(image, W - 24, HEAD - 24, L.called(b).upper(), "name", 58, L.WHITE, anchor="rs", width=inner - slip - 48)
    small, large = _title(g)
    L.mark(image, HALF, 58, size=33)
    B.lean(image, HALF, 150, large, "figure", 62, L.WHITE, anchor="m", width=236, floor=.4)
    B.write(image, HALF, 200, small, "name", 36, L.GOLD, anchor="ms", width=226)


def _people(image, x0, x1, y, words, rows, who, star):
    L.label(image, x0 + 6, y + 38, words)
    draw = ImageDraw.Draw(image)
    for n, (name, figure, small) in enumerate(rows):
        top, lit = y + 52 + n * ROW, name == star
        draw.rectangle((x0, top, x1, top + ROW - 8), fill=L.CREAM if lit else L.PLATE)
        draw.rectangle((x0, top, x0 + 9, top + ROW - 8), fill=B.bright(who.colour, 80))
        ink, faint = (L.INK, (92, 88, 82)) if lit else (L.WHITE, L.SOFT)
        B.write(image, x1 - 16, top + 40, small, "text", 32, faint, anchor="rs")
        B.write(image, x1 - 82, top + 43, figure, "figure", 46, ink, anchor="rs")
        room = x1 - 82 - B.font("figure", 46).getlength(figure) - x0 - 44
        B.write(image, x0 + 26, top + 41, B.name(name, "Player").upper(), "name", 43, ink, width=room)


def _days(image, y, g, a, b):
    """Where a Test stood each evening, and how it ended."""
    stumps = (g.get("extra") or {}).get("stumps") or []
    boxes = [(f"DAY {s['day']}", s["team"], f"{s['runs']}/{s['wickets']}") for s in stumps][:5]
    if len(boxes) < 5:
        end = [i for i in g["innings"] if not i["super"]][-1]
        boxes.append((f"DAY {g.get('days') or len(boxes) + 1}", end["team"], _score(end)))
    L.label(image, EDGE, y + 38, "DAY BY DAY")
    step, draw = (W - 2 * EDGE + 14) / len(boxes), ImageDraw.Draw(image)
    for n, (day, team, score) in enumerate(boxes):
        x, who = EDGE + n * step, a if team == a.name else b
        draw.rectangle((x, y + 54, x + step - 14, y + CHART - 22), fill=L.PLATE)
        draw.rectangle((x, y + 54, x + step - 14, y + 62), fill=B.bright(who.colour, 80))
        B.write(image, x + 16, y + 98, day, "name", 32, L.GOLD)
        B.write(image, x + step - 28, y + 98, L.short(who), "name", 32, L.SOFT, anchor="rs")
        B.write(image, x + 16, y + 162, score, "figure", 58, L.WHITE, width=step - 44)


def _player(image, y, name, side, figures, face):
    L.fill(image, y, STAR, L.INK)
    B.shape(image, [(0, y), (280, y), (238, y + STAR), (0, y + STAR)], L.coat(side, 280, STAR))
    if face is not None:
        B.place(image, face, (20, y + 6, 236, y + STAR), foot=True)
    else:
        L.crest(image, side, (40, y + 12, 216, y + STAR - 12))
    L.label(image, 312, y + 52, "PLAYER OF THE MATCH", size=36)
    used = B.lean(image, W - 34, y + 104, figures, "figure", 58, L.GOLD, anchor="r", width=440)
    B.lean(image, 302, y + 118, B.name(name, "Player").upper(), "figure", 66, L.WHITE, width=W - 34 - used - 340, floor=.5)


def _prize(image, y, g):
    """Stars and coins on a tour, a line about the match and the coins anywhere else."""
    prize = g.get("reward") or {}
    coins, gems, right = prize.get("coins") or 0, prize.get("gems") or 0, W - EDGE
    if coins:
        wide = B.lean(image, W - EDGE, y + 68, f"+{coins:,}", "figure", 66, L.GOLD, anchor="r")
        B.write(image, W - EDGE - 4, y + 106, "COINS" + (f" + {gems} GEMS" if gems else ""), "name", 34, L.SOFT, anchor="rs")
        right -= max(wide, 190) + 34
    stage = G.stage_of(g)
    if stage is not None:
        words = ["Win the match"] + [T.goal_text(goal) for goal in stage.stars]
        L.star_row(image, y, PRIZE, [[int(won), text] for won, text in zip(G.stars(g), words)], x1=right)
        return
    said = {"daily": lambda: g["chase"]["title"], "moment": lambda: moments.BY_ID[g["moment"]].title,
            "boss": lambda: boss.of(g["week"]).story, "duel": lambda: "The same ten overs for both captains",
            "throne": lambda: "The champions are beaten" if g["result"]["outcome"] == "won" else "The champions stay on their throne"}[g["kind"]]()
    lines = L.wrap(said, "name", 42, right - EDGE - 20)
    for n, text in enumerate(lines):
        B.write(image, EDGE, y + 80 + (n - (len(lines) - 1) / 2) * 46, text, "name", 42, L.WHITE, width=right - EDGE - 10)


def _face(name, player_id):
    """The portrait of the player of the match, if the bot has one. Blocking."""
    try:
        from services import card_identity as I
        from services.s7 import link
        session = I.open_session()
        try:
            return link.picture(I.potm_portrait_png(session, player_id=player_id, name=name), 700)
        finally:
            if session is not None:
                session.close()
    except Exception:
        logger.warning("World Tour scorecard: no portrait", exc_info=True)
        return None


# ── The card ─────────────────────────────────────────────────────────

def draw(g, uid=None):
    main = [i for i in g["innings"] if not i["super"]]
    lent = g["kind"] in ("daily", "moment") or g.get("lent")
    mine, theirs = L.sides(*g["names"], None if lent else uid, g.get("owner"))
    first = main[0]["team"]
    a, b = (mine, theirs) if first == mine.name else (theirs, mine)
    names = (first, next(n for n in g["names"] if n != first))
    test, single = g["fmt"] == "test", len(main) == 1
    scores = [[(_score(i), "dec" if i["declared"] else "" if test else f"{L.overs(i['legal_balls'])} overs")
               for i in main if i["team"] == name] for name in names]
    if single:                          # a chase: the other side is the target it set
        scores[1] = [(str(main[0]["target"]), "target")]
    elif not scores[1]:
        scores[1] = [("–", "did not bat")]
    res, cup = g["result"], _cup(g)
    star = res["potm"]
    rows = SHOWN
    if single:
        rows = max(len(_best_batters(main, names[0])), len(_best_bowlers(main, names[1])), 1)
    people = 52 + ROW * rows + 8
    tables = people if single else 2 * people
    chart = CHART if test or any(i["over_runs"] for i in main) and g["kind"] != "moment" else 0
    image = L.ground(HEAD + L.BAR + tables + 10 + chart + (STAR if star else 0) + PRIZE + FOOT)
    _head(image, g, a, b, scores)
    won = {"won": mine, "lost": theirs}.get(res["outcome"])
    text = res["text"].replace(mine.name, L.called(mine)).upper()
    extra = [i for i in g["innings"] if i["super"]][-2:]
    if extra:
        text += "  ·  " + " – ".join(_score(i) for i in extra)
    L.banner(image, HEAD, f"{cup}  ·  {text}" if cup else text, won, gold=bool(cup) or won is None)
    y = HEAD + L.BAR + 4
    left, right = (EDGE - 6, HALF - 12), (HALF + 12, W - EDGE + 6)
    if single:
        _people(image, *left, y, "BATTING", _best_batters(main, names[0]), a, star)
        _people(image, *right, y, "BOWLING", _best_bowlers(main, names[1]), b, star)
    else:
        for (x0, x1), name, who in ((left, names[0], a), (right, names[1], b)):
            _people(image, x0, x1, y, "BATTING", _best_batters(main, name), who, star)
            _people(image, x0, x1, y + people, "BOWLING", _best_bowlers(main, name), who, star)
    y += tables + 6
    if test:
        _days(image, y, g, a, b)
    elif chart:
        L.over_bars(image, y, chart, [(who, i["over_runs"], i["over_wkts"]) for who, i in zip((a, b), main)],
                    main[0]["max_overs"])
    y += chart
    if star:
        player = next((p for xi in g["xis"] for p in xi if p["name"] == star), {})
        _player(image, y, star, mine if res["potm_team"] == mine.name else theirs, _star_line(main, star),
                _face(star, player.get("player_id")))
        y += STAR
    _prize(image, y, g)
    where = [g["ground"], f"{g['pitch']} pitch"]
    if g["toss"].get("landed"):
        where.append(f"{'You' if g['toss']['winner'] == 'me' else theirs.name} won the toss")
    L.fill(image, image.height - FOOT, FOOT, L.CREAM)
    B.write(image, HALF, image.height - 17, "  ·  ".join(where).upper(), "name", 35, L.INK, anchor="ms", width=W - 80)
    return image


def render(g, uid=None):
    """JPEG bytes, or ``None`` when there is no card to draw."""
    if g["phase"] != "done" or not g["innings"]:
        return None
    return L.jpeg(draw(g, uid), gold=bool(_cup(g)))
