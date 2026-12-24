"""The Season 7 match summary: both innings as the season's 7, side by side.

Each 7 is cut into the overs of the innings, from the start of its bar to its
foot. A brighter piece is a bigger over; a red diamond marks a wicket.
"""

from PIL import Image, ImageChops, ImageDraw

from services.s7 import brand as B, flat as F

W, HALF = F.W, F.W / 2
TABLES, STAR = 956, 144
SEVEN, TOP = 1.06, 166                  # its scale and where it starts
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


def _diamond(image, x, y, r=9):
    B.shape(image, [(x, y - r), (x + r, y), (x, y + r), (x - r, y)], B.RED)


def _seven(image, left, inn, overs):
    """One innings. Without its overs the 7 is whole."""
    outline = _outline(left)
    colour = B.bright(inn["who"].colour, 74)
    runs, wickets = inn["or"], inn["ow"]
    if not runs:
        B.shape(image, outline, B.ice(460, 462, (B.WHITE, B.mix(colour, B.WHITE, .5), colour, B.mix(colour, B.NAVY, .3)), cell=90, seed=9))
        return
    ramp = (B.mix(colour, B.NAVY, .62), B.mix(colour, B.NAVY, .18), B.mix(colour, B.WHITE, .32), (244, 252, 255))
    # The same facets run through all the pieces, so they are one 7.
    xs, ys = [int(x) for x, _ in outline], [int(y) for _, y in outline]
    x0, y0, x1, y1 = min(xs), min(ys), max(xs) + 1, max(ys) + 1
    marks = []
    for i, piece in enumerate(pieces(max(overs, len(runs)), left)):
        if i >= len(runs):
            B.shape(image, piece, (18, 34, 92))
            continue
        lit = B._ramp(ramp, runs[i] / BIG_OVER)
        B.shape(image, piece, lit)
        if i < len(wickets) and wickets[i]:
            marks.append((sum(c[0] for c in piece) / 4, sum(c[1] for c in piece) / 4, wickets[i]))
    inside = Image.new("L", (x1 - x0, y1 - y0), 0)
    ImageDraw.Draw(inside).polygon([(x - x0, y - y0) for x, y in outline], fill=255)
    facets = B.ice(x1 - x0, y1 - y0, ((255,) * 3, (238,) * 3, (218,) * 3, (198,) * 3), cell=96, seed=9, rough=.5)
    image.paste(ImageChops.multiply(image.crop((x0, y0, x1, y1)), facets), (x0, y0), inside)
    for x, y, fell in marks:
        for n in range(min(3, fell)):
            at = x + (n - (min(3, fell) - 1) / 2) * 24
            B.shape(image, [(at, y - 12), (at + 12, y), (at, y + 12), (at - 12, y)], B.NAVY)
            _diamond(image, at, y)


# ── The rest of a half ───────────────────────────────────────────────

ROW = 58


def _people(image, x0, x1, y, title, rows, who):
    """Three players on leaning plates, the best of them on white."""
    B.lean(image, x0 + 12, y + 36, title, "name", 34, B.STRIP)
    for i, (name, figure, small, impact, star) in enumerate(rows[:SHOWN]):
        top, slip = y + 46 + ROW * i, 12
        lit = i == 0
        B.bar(image, x0, top, x1 - slip, top + ROW - 6, B.FROST if lit else F.PLATE, slip=slip)
        B.bar(image, x0, top, x0 + 10, top + ROW - 6, B.bright(who.colour, 90), slip=slip)
        ink, faint = (B.NAVY, (62, 90, 138)) if lit else (B.WHITE, B.SOFT)
        base = top + 41
        B.write(image, x1 - 26, base, small, "text", 32, faint, anchor="rs")
        used = 60 + B.lean(image, x1 - 86, base + 2, figure, "figure", 46, ink, anchor="r")
        left = x0 + 32
        room = x1 - 26 - used - left - (64 if impact and star else 40 if impact or star else 16)
        left += B.write(image, left, base, B.latin(name, "Player").upper(), "name", 43, ink, width=room) + 12
        if star:
            B.snowflake(image, left + 12, base - 14, 13, B.BLUE if lit else B.STRIP)
            left += 32
        if impact:
            B.shape(image, [(left, base - 24), (left + 20, base - 24), (left + 10, base - 6)], B.BLUE if lit else B.STRIP)


def _half(image, x0, x1, inn, their, overs):
    who, middle = inn["who"], (x0 + x1) / 2
    left = x0 + 26
    _seven(image, left, inn, overs)
    # The logo stands in the space beside the leg.
    B.crest(image, who, (left + 318, TOP + 176, x1 - 4, TOP + 392))
    B.lean(image, middle, 772, f"{inn['runs']}/{inn['wickets']}", "figure", 142, B.WHITE, anchor="m", width=x1 - x0 - 30)
    B.row(image, middle - 16, 828, [(who.code, "figure", 50, B.WHITE), (inn["overs"], "name", 42, B.STRIP)] + ([("ALL OUT", "figure", 40, B.PINK)] if inn["wickets"] >= 10 else []), anchor="m", slant=True)
    y = TABLES
    if inn["batters"]:
        _people(image, x0, x1, y, "BATTING", [(p["name"], f"{p['runs']}{'' if p.get('out', True) else '*'}", str(p["balls"]), p.get("impact"), p["star"]) for p in inn["batters"]], who)
    y += 46 + ROW * SHOWN + 4
    if their["bowlers"]:            # this side bowled in the other innings
        _people(image, x0, x1, y, "BOWLING", [(p["name"], f"{p['wickets']}/{p['runs']}", str(p["overs"]).removesuffix(".0"), p.get("impact"), p["star"]) for p in their["bowlers"]], who)


def _star(image, y, star):
    who = star["who"]
    B.shape(image, [(0, y), (W, y), (W, y + STAR), (0, y + STAR)], B.DEEP)
    B.shape(image, [(0, y), (300, y), (262, y + STAR), (0, y + STAR)], B.coat(who, 300, STAR, 21))
    B.bar(image, 266, y, 274, y + STAR, B.PINK, slip=38)
    if star["face"] is not None:
        B.place(image, star["face"], (24, y - 30, 256, y + STAR), foot=True)
    else:
        B.crest(image, who, (18, y + 8, 262, y + STAR - 8))
    B.lean(image, 324, y + 44, "PLAYER OF THE MATCH", "name", 36, B.STRIP)
    used = B.lean(image, W - 34, y + 94, star["stats"], "figure", 62, B.PINK, anchor="r", width=430) if star["stats"] else 0
    B.lean(image, 312, y + 114, B.latin(star["name"], "Player").upper(), "figure", 70, B.WHITE, width=W - 34 - used - 350)


def draw(view):
    """``view`` holds two innings and plain values; see ``from_payload``."""
    a, b = view["innings"]
    star = view["star"]
    height = TABLES + 2 * (50 + ROW * SHOWN) + 14 + (STAR if star["name"] else 0) + 62
    image = F.ground(height)
    B.shape(image, [(0, 0), (478, 0), (446, 136), (0, 136)], B.DEEP)
    B.shape(image, [(834, 0), (W, 0), (W, 136), (802, 136)], B.DEEP)
    B.bar(image, 446, 0, 454, 136, B.WHITE, slip=32)
    B.bar(image, 794, 0, 802, 136, B.WHITE, slip=32)
    B.mark(image, W / 2, 14, 108, anchor="m")
    B.lean(image, 34, 76, view["title"], "figure", 58, B.WHITE, width=390)
    if view["note"]:
        used = B.write(image, 28, 116, view["note"], "text", 30, B.SOFT, width=300)
        _diamond(image, 28 + used + 30, 106)
        B.write(image, 28 + used + 48, 116, "wicket", "text", 30, B.SOFT)
    if view["number"]:
        B.lean(image, W - 30, 88, f"MATCH {view['number']}", "figure", 58, B.WHITE, anchor="r", width=390)
    _half(image, F.EDGE - 4, HALF - 12, a, b, view["length"])
    _half(image, HALF + 8, W - 20, b, a, view["length"])
    F.banner(image, 850, view["result"], view["won"], marks=False)
    if star["name"]:
        _star(image, height - 62 - STAR, star)
    F.white(image, height - 62, 62, view["where"])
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
