"""The Season 7 match summary: both innings as the season's 7, side by side.

Each 7 is cut into the overs of the innings, from the start of its bar to its
foot. A brighter piece is a bigger over; a snowflake marks an over with a wicket.
"""

from services.s7 import brand as B, frozen as K, winter as I

HALF = I.W / 2
SEVEN, TOP = 1.06, 172                  # its scale and where it starts
BAR = ((95, 0), (470, 0)), ((38, 108), (255, 108))          # top edge, bottom edge
LEG = ((470, 0), (235, 435)), ((255, 108), (80, 435))       # outer edge, inner edge
BIG_OVER = 16                           # runs that make a piece fully bright
SHOWN = 3                               # batters and bowlers of each side


def _overs(value, hundred):
    value = str(value).removesuffix(".0")
    return f"{value} BALLS" if hundred else f"{value} OVERS"


# ── The 7 ────────────────────────────────────────────────────────────

def _point(edge, t, left):
    (x0, y0), (x1, y1) = edge
    return left + (x0 + (x1 - x0) * t - 38) * SEVEN, TOP + (y0 + (y1 - y0) * t) * SEVEN


def pieces(overs, left=0):
    """The 7 as ``overs`` four-cornered pieces."""
    across = max(1, round(overs * .4)) if overs > 1 else 0
    out = []
    for (one, two), count in ((BAR, across), (LEG, overs - across)):
        gap = min(.008 if (one, two) == BAR else .005, .12 / max(1, count))
        for i in range(count):
            t0 = i / count + (gap if i or ((one, two) == LEG and across) else 0)
            t1 = (i + 1) / count - (gap if i < count - 1 or (one, two) == BAR else 0)
            out.append((_point(one, t0, left), _point(one, t1, left), _point(two, t1, left), _point(two, t0, left)))
    return out


def _outline(left):
    return [_point(BAR[0], 0, left), _point(BAR[0], 1, left), _point(LEG[0], 1, left), _point(LEG[1], 1, left), _point(LEG[1], 0, left), _point(BAR[1], 0, left)]


def _seven(image, left, inn, overs):
    """One innings. Without its overs the 7 is whole."""
    from PIL import Image, ImageChops, ImageDraw, ImageFilter
    outline = _outline(left)
    xs, ys, room = [I.px(x) for x, _ in outline], [I.px(y) for _, y in outline], I.px(40)
    box = min(xs) - room, min(ys) - room, max(xs) + room, max(ys) + room
    halo = Image.new("L", ((box[2] - box[0]) // 4, (box[3] - box[1]) // 4), 0)
    ImageDraw.Draw(halo).polygon([((x - box[0]) / 4, (y - box[1]) / 4) for x, y in zip(xs, ys)], fill=190)
    halo = halo.filter(ImageFilter.GaussianBlur(10)).resize((box[2] - box[0], box[3] - box[1]), Image.Resampling.BICUBIC)
    image.paste((40, 150, 255), box[:2], halo)
    colour = B.bright(inn["who"].colour, 74)
    ramp = (B.mix(colour, B.NAVY, .62), B.mix(colour, B.NAVY, .18), B.mix(colour, B.WHITE, .32), (244, 252, 255))
    runs, wickets = inn["or"], inn["ow"]
    if not runs:
        I.shape(image, outline, B.ice(I.px(460), I.px(462), (B.WHITE, B.mix(colour, B.WHITE, .5), colour, B.mix(colour, B.NAVY, .3)), cell=130, seed=9))
        return
    # A dark bed, so the cuts between the overs read as cracks.
    middle = sum(x for x, _ in outline) / 6, sum(y for _, y in outline) / 6
    I.shape(image, [(x + (x > middle[0]) * 6 - 3, y + (y > middle[1]) * 6 - 3) for x, y in outline], (3, 14, 62), 215)
    # The same broken ice runs through all the pieces, so they are one 7.
    x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
    facets = B.ice(x1 - x0, y1 - y0, ((255,) * 3, (234,) * 3, (212,) * 3, (190,) * 3), cell=120, seed=9, rough=.5)
    before = image.crop((x0, y0, x1, y1))
    flakes = []
    for i, (p, q, r, s) in enumerate(pieces(max(overs, len(runs)), left)):
        if i >= len(runs):
            I.shape(image, [p, q, r, s], (24, 52, 118), 170)
            continue
        lit = B._ramp(ramp, runs[i] / BIG_OVER)
        I.shape(image, [p, q, r, s], lit)
        if i < len(wickets) and wickets[i]:
            x, y = sum(c[0] for c in (p, q, r, s)) / 4, sum(c[1] for c in (p, q, r, s)) / 4
            dark = B.light(lit) > 150
            flakes.append((x, y, 13, B.NAVY if dark else B.WHITE, B.WHITE if dark else (20, 70, 190)))
    inside = Image.new("L", (x1 - x0, y1 - y0), 0)
    ImageDraw.Draw(inside).polygon([(x - x0, y - y0) for x, y in zip(xs, ys)], fill=255)
    lit = ImageChops.multiply(image.crop((x0, y0, x1, y1)), facets)
    lit = ImageChops.screen(lit, facets.point(lambda v: max(0, v - 222)))
    before.paste(lit, (0, 0), inside)
    image.paste(before, (x0, y0))
    for each in flakes:
        I.flake(image, *each)


# ── The rest of a half ───────────────────────────────────────────────

def _people(image, x0, x1, y, title, rows, who):
    I.glass(image, (x0, y, x1, y + 58 + 58 * SHOWN))
    I.lean(image, x0 + 24, y + 44, title, "figure", 34, K.AQUA)
    for i, (name, figure, small, impact, star) in enumerate(rows[:SHOWN]):
        base = y + 98 + 58 * i
        I.shape(image, [(x0 + 18, base - 44), (x1 - 18, base - 44), (x1 - 18, base - 42.4), (x0 + 18, base - 42.4)], (150, 205, 250), 90)
        if star:
            I.flake(image, x0 + 34, base - 15, 14)
        used = I.write(image, x1 - 24, base, small, "text", 32, K.SHARP, anchor="rs")
        used = max(used, 52) + 14
        used += I.write(image, x1 - 24 - used, base + 2, figure, "figure", 50, B.WHITE, anchor="rs")
        left = x0 + (58 if star else 24)
        room = x1 - 24 - used - left - (44 if impact else 20)
        long = I.write(image, left, base, B.latin(name, "Player").upper(), "name", 45, B.WHITE if not i or star else K.SHARP, width=room)
        if impact:
            x = left + long + 12
            I.shape(image, [(x, base - 24), (x + 20, base - 24), (x + 10, base - 6)], K.AQUA)


def _half(image, x0, x1, inn, their, overs):
    who, middle = inn["who"], (x0 + x1) / 2
    left = x0 + 22
    _seven(image, left, inn, overs)
    # The logo stands in the space beside the leg; the score lies across the foot.
    B.crest(image, who, tuple(I.px(v) for v in (left + 314, TOP + 170, x1 - 8, TOP + 384)))
    score = f"{inn['runs']}/{inn['wickets']}"
    I.figures(image, middle, 788, score, .66, room=x1 - x0 - 20)
    I.row(image, middle, 848, [(who.code, "figure", 54, B.WHITE), (inn["overs"], "name", 44, K.AQUA)] + ([("ALL OUT", "name", 44, K.WARM)] if inn["wickets"] >= 10 else []), anchor="m")
    y = 990
    if inn["batters"]:
        _people(image, x0, x1, y, "BATTING", [(p["name"], f"{p['runs']}{'' if p.get('out', True) else '*'}", str(p["balls"]), p.get("impact"), p["star"]) for p in inn["batters"]], who)
    y += 58 + 58 * SHOWN + K.GAP
    if their["bowlers"]:            # this side bowled in the other innings
        _people(image, x0, x1, y, "BOWLING", [(p["name"], f"{p['wickets']}/{p['runs']}", str(p["overs"]).removesuffix(".0"), p.get("impact"), p["star"]) for p in their["bowlers"]], who)


def _star(image, y, star):
    who = star["who"]
    I.glass(image, (K.SIDE, y, K.RIGHT, y + 146))
    if star["face"] is not None:
        B.place(image, star["face"], tuple(I.px(v) for v in (K.SIDE + 14, y - 34, K.SIDE + 214, y + 146)), foot=True)
    else:
        B.crest(image, who, tuple(I.px(v) for v in (K.SIDE + 20, y + 12, K.SIDE + 208, y + 134)))
    I.lean(image, 262, y + 50, "PLAYER OF THE MATCH", "figure", 36, K.AQUA)
    used = I.lean(image, K.RIGHT - 34, y + 96, star["stats"], "figure", 62, B.WHITE, anchor="r", width=430) if star["stats"] else 0
    I.lean(image, 250, y + 116, B.latin(star["name"], "Player").upper(), "figure", 70, B.WHITE, width=K.RIGHT - 34 - used - 290)


def draw(view):
    """``view`` holds two innings and plain values; see ``from_payload``."""
    a, b = view["innings"]
    star = view["star"]
    height = 990 + 2 * (58 + 58 * SHOWN) + K.GAP + (K.GAP + 146 if star["name"] else 0) + 62
    image = I.ground(height)
    B.mark(image, I.px(HALF), I.px(24), I.px(118), anchor="m")
    I.lean(image, 44, 76, view["title"], "figure", 58, B.WHITE, width=410)
    if view["note"]:
        used = I.write(image, 36, 118, view["note"], "text", 30, K.SHARP, width=300)
        I.flake(image, 36 + used + 28, 108, 11)
        I.write(image, 36 + used + 46, 118, "wicket", "text", 30, K.SHARP)
    if view["number"]:
        I.lean(image, I.W - 34, 76, f"MATCH {view['number']}", "figure", 58, B.WHITE, anchor="r", width=400)
    _half(image, K.SIDE, HALF - 9, a, b, view["length"])
    _half(image, HALF + 9, K.RIGHT, b, a, view["length"])
    K._foot(image, 872, view["result"], view["won"])
    if star["name"]:
        _star(image, height - 62 - 146, star)
    I.write(image, HALF, height - 22, view["where"], "text", 34, K.SHARP, anchor="ms", width=I.W - 90)
    return image


def from_payload(session, data):
    """The view for a stored summary payload."""
    from services.s7 import link
    tops = data.get("top_per_team") or {}
    hundred = bool(data.get("is_hundred"))
    sides, star = [], str(data.get("potm_name") or "").strip()
    for i in (1, 2):
        name = data.get(f"inn{i}_brand_team") or data.get(f"inn{i}_team") or f"Team {i}"
        who = link.side(session, name, colour=data.get(f"inn{i}_color"), logo=data.get(f"inn{i}_logo_png"))
        sides.append(who)
    sides = B.apart(*sides)
    innings, cut = [], data.get("over_by_over") or {}
    for i, who in enumerate(sides, 1):
        rows = tops.get(f"inn{i}") or {}
        mark = lambda people: [{**p, "star": bool(star) and str(p.get("name", "")).strip() == star} for p in people or []]
        innings.append({"who": who, "other": sides[2 - i], "runs": int(data.get(f"inn{i}_runs") or 0),
                        "wickets": int(data.get(f"inn{i}_wickets") or 0),
                        "or": [int(v or 0) for v in (cut.get(f"inn{i}") or [[]])[0]], "ow": [int(v or 0) for v in (cut.get(f"inn{i}") or [[], []])[1]],
                        "overs": _overs(data.get(f"inn{i}_overs") or 0, hundred),
                        "batters": mark(rows.get("batters")), "bowlers": mark(rows.get("bowlers"))})
    winner, margin = B.latin(data.get("winner_name")), B.latin(data.get("win_margin_text"))
    if margin and not margin.lower().startswith(("won", "match")) and winner.lower() != margin.lower():
        margin = f"won {margin}"
    result = winner if winner.lower() == margin.lower() else f"{winner} {margin}"
    team = B._plain(data.get("potm_team"))
    owner = next((s for s, i in zip(sides, (1, 2)) if team and team in {
        B._plain(s.name), B._plain(data.get(f"inn{i}_team")), B._plain(data.get(f"inn{i}_brand_team"))}), sides[0])
    where = [B.latin(data.get("tournament_name")), B.latin(data.get("stadium"))]
    if data.get("pitch_type"):
        where.append(f"{B.latin(data['pitch_type'])} pitch")
    title = " ".join(filter(None, (B.latin(data.get("header_left")), B.latin(data.get("header_right"))))) or "Match summary"
    won = next((s for s, i in zip(sides, (1, 2)) if B._plain(winner) and B._plain(winner) in {
        B._plain(s.name), B._plain(data.get(f"inn{i}_team")), B._plain(data.get(f"inn{i}_brand_team"))}), None)
    cuts = any(inn["or"] for inn in innings)
    return {"won": won, "length": int(data.get("overs_total") or 20) if not hundred else 20, "note": "Brighter over = more runs" if cuts else "",
            "title": title.upper(), "innings": innings, "result": (result or "Match complete").upper(),
            "number": B.latin(data.get("match_no")), "where": "  ·  ".join(filter(None, where)).upper(),
            "star": {"name": star, "who": owner, "stats": B.latin(data.get("potm_stats")).replace(" · ", "  ·  "),
                     "face": link.picture(data.get("potm_photo_png"), 900)}}


def generate(data):
    """JPEG bytes for ``match_summary_card.generate_match_summary``."""
    return B.jpeg(draw(from_payload(None, data)))
