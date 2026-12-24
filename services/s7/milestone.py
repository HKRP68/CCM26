"""Season 7 milestone cards: one for a moment in a match, one for the season."""

from services.s7 import brand as B

W, H = 1280, 720
#: In-match moments that get a card: the big word, and what it counts.
MOMENTS = {
    "fifty": ("FIFTY", "runs"), "century": ("CENTURY", "runs"),
    "three_fer": ("THREE-FER", "wickets"), "five_fer": ("FIVE-FER", "wickets"), "hattrick": ("HAT-TRICK", "wickets"),
    "partnership_50": ("50 STAND", "partnership"), "partnership_100": ("100 STAND", "partnership"),
    "team_100": ("TEAM 100", "team_runs"), "team_150": ("TEAM 150", "team_runs"), "team_200": ("TEAM 200", "team_runs"),
}


def _stage(who, face):
    """The right side: the team's ice cut like the mark's 7, and who it is about."""
    image = B.night(W, H, 9).copy()
    B.shape(image, [(842, 0), (W, 0), (W, H), (642, H)], B.coat(who, W - 642, H, 31))
    B.bar(image, 618, 0, 632, H, B.WHITE, slip=200)
    B.shape(image, [(560, 676), (W, 520), (W, 560)], B.PINK)
    B.snowflake(image, W - 74, 76, 44, B.on(who.colour), 210)
    if face is not None:
        B.place(image, face, (730, 60, W - 10, H), foot=True)
    else:
        B.crest(image, who, (776, 120, W - 40, H - 90))
    return image


def _tiles(image, x, y, facts, width=590):
    """Up to four figures with their labels, on leaning plates."""
    facts = [f for f in facts if f[1] not in (None, "")][:4]
    if not facts:
        return
    each = (width - 12 * (len(facts) - 1)) / len(facts)
    for i, (label, value) in enumerate(facts):
        left = x + i * (each + 12)
        B.bar(image, left, y, left + each, y + 104, B.DEEP, slip=18)
        B.bar(image, left, y, left + 7, y + 104, B.STRIP, slip=18)
        B.lean(image, left + each / 2 + 9, y + 58, value, "figure", 52, B.WHITE, anchor="m", width=each - 34)
        B.lean(image, left + each / 2 + 4, y + 92, label, "name", 29, B.STRIP, anchor="m", width=each - 24)


def _foot(image, words, right):
    B.shape(image, [(0, H - 62), (W, H - 62), (W, H), (0, H)], B.NAVY)
    B.strip(image, -20, H - 62, 878, H, words, anchor="l", pad=48, size=44)
    if right:
        B.lean(image, W - 34, H - 16, right, "figure", 42, B.WHITE, anchor="r", width=340)


def draw(view):
    who = view["who"]
    image = _stage(who, view.get("face"))
    B.mark(image, 30, 22, 118)
    size, x = 176, 34
    word, face = B.fit(view["word"], "figure", size, 640, .4)
    B.lean(image, x + 26, 330, word, "figure", face.size, B.WHITE, texture=B.ice(640, 220, (B.WHITE, B.PALE, B.WHITE, B.CYAN, B.SKY), cell=90, seed=4))
    if view.get("over"):
        B.lean(image, x + 34, 186, view["over"], "name", 40, B.PINK, width=600)
    for i, (name, figure) in enumerate(view["people"][:2]):
        two = len(view["people"]) > 1
        y = (400 if two else 416) + i * 64
        tall = 54 if two else 74
        end = 640 - i * 14
        used = B.lean(image, end - 8, y, figure, "figure", tall, B.STRIP, anchor="r", width=230) if figure else 0
        B.lean(image, 44 - i * 12, y, name, "figure", tall, B.WHITE, width=end - used - 74, floor=.5)
    if view.get("line"):
        B.lean(image, 34, 466, view["line"], "name", 36, B.SOFT, width=590)
    _tiles(image, 34, 500, view["tiles"], 566)
    _foot(image, view["foot"], view["right"])
    return image


def _dot(*parts):
    return "  ·  ".join(str(p) for p in parts if p not in (None, "")).upper()


def moment(event, fields, who, face=None):
    """The view of an in-match event from ``services.milestones``."""
    word, _counts = MOMENTS[event]
    get = lambda key: B.latin(fields.get(key))
    num = lambda key: int(fields.get(key) or 0)
    people, tiles, line = [], [], who.name.upper()
    if event in ("fifty", "century"):
        runs, balls = num("runs"), num("balls")
        people = [(get("player").upper() or "BATTER", str(runs))]
        tiles = [("BALLS", balls), ("FOURS", num("fours")), ("SIXES", num("sixes")), ("STRIKE RATE", f"{runs * 100 / balls:.0f}" if balls else "")]
    elif event in ("three_fer", "five_fer", "hattrick"):
        people = [(get("player").upper() or "BOWLER", f"{num('wickets')}/{num('runs_conceded')}")]
        tiles = [("WICKETS", num("wickets")), ("RUNS", num("runs_conceded")), ("OVERS", get("bowling_overs")), ("ECONOMY", get("economy"))]
    elif event.startswith("partnership"):
        people = [(get(f"batter{n}").upper(), f"{num(f'batter{n}_runs')} ({num(f'batter{n}_balls')})") for n in (1, 2) if get(f"batter{n}")]
        tiles, line = [("STAND", num("partnership")), ("TEAM SCORE", get("score")), ("RUN RATE", get("run_rate"))], ""
    else:
        people, line = [(who.lines[1], get("score"))], who.lines[0]
        tiles = [("OVERS", get("overs")), ("RUN RATE", get("run_rate")), ("WICKETS DOWN", num("team_wickets"))]
    return {"who": who, "word": word, "people": people, "line": line, "tiles": tiles, "face": face,
            "foot": _dot(f"vs {get('opponent')}" if get("opponent") else "", get("venue")),
            "right": "" if event.startswith("team_") else _dot(get("score"), f"{get('overs')} ov" if get("overs") else "").replace("  ·  ", "  ")}


# ── The season's own milestones ──────────────────────────────────────

def draw_season(view):
    """Bright ice, not night: a season milestone must not look like a match one."""
    who = view["who"]
    image = B.ice(W, H, (B.WHITE, B.FROST, B.PALE, B.FROST, (150, 205, 250)), cell=170, seed=17, rough=.26).copy()
    B.shape(image, [(0, 0), (520, 0), (330, H), (0, H)], B.coat(who, 520, H, 41) if who else B.ice(520, H, seed=8))
    B.bar(image, 338, 0, 350, H, B.NAVY, slip=190)
    B.shape(image, [(300, 640), (W, 88), (W, 116)], B.PINK, 150)
    if view.get("face") is not None:
        B.place(image, view["face"], (-10, 150, 430, H - 62), foot=True)
        B.crest(image, who, (24, 20, 184, 160))
    elif who:
        B.crest(image, who, (18, 130, 412, 560))
    else:
        B.snowflake(image, 214, 330, 160)
    B.mark(image, W - 34, 24, 132, anchor="r")
    B.lean(image, 556, 96, "SEASON 7", "figure", 62, B.NAVY)
    B.lean(image, 544, 146, "MILESTONE", "figure", 62, B.BLUE)
    number = B.lean(image, 500, 372, view["number"], "figure", 262, B.NAVY, width=470,
                    texture=B.ice(500, 300, (B.DEEP, B.BLUE, (0, 70, 180), B.BLUE, B.SKY), cell=100, seed=23, rough=.3))
    B.lean(image, 500 + number + 30, 372, view["unit"], "figure", 118, B.NAVY, width=W - 500 - number - 84, floor=.4)
    B.shape(image, [(452, 408), (W, 408), (W, 522), (422, 522)], B.NAVY)
    B.lean(image, 474, 492, view["name"], "figure", 78, B.WHITE, width=W - 474 - 330)
    if view.get("tag"):
        B.lean(image, W - 30, 484, view["tag"], "name", 44, B.STRIP, anchor="r", width=270)
    _tiles(image, 416, 540, view["tiles"], W - 416 - 40)
    B.shape(image, [(0, H - 62), (W, H - 62), (W, H), (0, H)], B.NAVY)
    B.strip(image, -20, H - 62, W - 330, H, view["foot"], anchor="l", pad=48, size=44)
    B.ticks(image, W - 130, H - 50, 36)
    return image
