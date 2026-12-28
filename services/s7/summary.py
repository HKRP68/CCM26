"""The Season 7 match summary: both sides and their scores, the result, the best
players of each side, the runs of each over and the Player of the Match."""

from services.s7 import brand as B, flat as F

W, HALF = F.W, F.W / 2
HEAD, PLATE, STAR, CHART = 344, 118, 144, 196
SHOWN = 3                               # batters and bowlers of each side


def _overs(value, hundred):
    value = str(value).removesuffix(".0")
    return f"{value} BALLS" if hundred else f"{value} OVERS"


# ── The two sides ────────────────────────────────────────────────────

def _head(image, view, a, b):
    """Each side in its own ice with its logo and score, the season between them."""
    inner, slip = 548, 86
    part = slip * PLATE / HEAD
    B.shape(image, [(0, 0), (inner, 0), (inner - slip, HEAD), (0, HEAD)], B.coat(a["who"], inner, HEAD, 51))
    B.shape(image, [(W - inner + slip, 0), (W, 0), (W, HEAD), (W - inner, HEAD)], B.coat(b["who"], inner, HEAD, 53, turn=-1))
    B.shape(image, [(0, HEAD - PLATE), (inner - slip + part, HEAD - PLATE), (inner - slip, HEAD), (0, HEAD)], B.NAVY, 226)
    B.shape(image, [(W - inner + part, HEAD - PLATE), (W, HEAD - PLATE), (W, HEAD), (W - inner, HEAD)], B.NAVY, 226)
    B.bar(image, inner - slip, 0, inner - slip + 9, HEAD, B.WHITE, slip=slip)
    B.bar(image, W - inner - 9, 0, W - inner, HEAD, B.WHITE, slip=slip)
    for inn, box, score, x, anchor in ((a, (20, 18, 222, HEAD - PLATE - 16), 366, 26, "l"), (b, (W - 222, 18, W - 20, HEAD - PLATE - 16), W - 358, W - 26, "r")):
        who = inn["who"]
        B.crest(image, who, box)
        B.lean(image, score, 158, f"{inn['runs']}/{inn['wickets']}", "figure", 116, B.on(who.colour), anchor="m", width=226)
        town, name = who.lines
        # Overs at the inner end of the plate, the name at the outer one.
        said = inn["overs"] + (", ALL OUT" if inn["wickets"] >= 10 else "")
        if anchor == "l":
            B.lean(image, inner - slip - 8, HEAD - 74, said, "name", 36, B.STRIP, anchor="r", width=230)
        else:
            B.lean(image, W - inner + 34, HEAD - 74, said, "name", 36, B.STRIP, width=230)
        if town:
            B.lean(image, x + (10 if anchor == "l" else 0), HEAD - 74, town, "name", 36, B.WHITE, anchor=anchor, width=200)
        B.lean(image, x, HEAD - 20, name, "figure", 58, B.WHITE, anchor=anchor, width=inner - slip - 44, floor=.4)
    B.mark(image, HALF + 26, 24, 98, anchor="m")
    B.lean(image, HALF + 6, 192, view["title"], "figure", 44, B.WHITE, anchor="m", width=214)
    if view["number"]:
        B.lean(image, HALF - 6, 242, view["number"], "name", 42, B.STRIP, anchor="m", width=220)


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


def _chart(image, y, a, b, length):
    """Runs each over, the two sides next to each other. A diamond is a wicket."""
    B.shape(image, [(0, y), (W, y), (W, y + CHART), (0, y + CHART)], B.NAVY)
    x = 36 + B.lean(image, 36, y + 38, "RUNS EACH OVER", "name", 34, B.STRIP) + 34
    colours = [B.bright(inn["who"].colour, 74) for inn in (a, b)]
    for inn, colour in zip((a, b), colours):
        B.bar(image, x, y + 15, x + 22, y + 37, colour, slip=5)
        x += 36
        x += B.write(image, x, y + 38, inn["who"].code, "text", 32, B.SOFT) + 26
    B.shape(image, [(x + 9, y + 17), (x + 18, y + 26), (x + 9, y + 35), (x, y + 26)], B.RED)
    B.write(image, x + 30, y + 38, "WICKET", "text", 32, B.SOFT)
    n, base = max(length, len(a["or"]), len(b["or"])), y + 160
    peak, step = max([12, *a["or"], *b["or"]]), (W - 60) / n
    wide = min(step * .38, 60)
    for i in range(n):
        left = 30 + i * step + (step - 2 * wide - 3) / 2
        for at, inn, colour in ((left, a, colours[0]), (left + wide + 3, b, colours[1])):
            if i >= len(inn["or"]):
                B.bar(image, at, base - 3, at + wide, base, (30, 48, 104), slip=0)
                continue
            tall = max(4, 78 * inn["or"][i] / peak)
            B.bar(image, at, base - tall, at + wide, base, colour, slip=tall * .1)
            for w in range(min(3, inn["ow"][i] if i < len(inn["ow"]) else 0)):
                cx, cy = at + wide / 2 + tall * .1, base - tall - 10 - w * 15
                B.shape(image, [(cx, cy - 8), (cx + 8, cy), (cx, cy + 8), (cx - 8, cy)], B.RED)
        if (i + 1) % 5 == 0 or n <= 10:
            B.write(image, 30 + (i + .5) * step, base + 28, i + 1, "text", 27, B.SOFT, anchor="ms")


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
    chart = CHART if a["or"] or b["or"] else 0
    table = 46 + ROW * SHOWN
    image = F.ground(HEAD + F.TURN + 2 * table + 20 + chart + (STAR if star["name"] else 0) + 62)
    _head(image, view, a, b)
    F.banner(image, HEAD, view["result"], view["won"], marks=False)
    y = HEAD + F.TURN + 4
    for (x0, x1), inn, their in (((20, HALF - 12), a, b), ((HALF + 8, W - 20), b, a)):
        if inn["batters"]:
            _people(image, x0, x1, y, "BATTING", [(p["name"], f"{p['runs']}{'' if p.get('out', True) else '*'}", str(p["balls"]), p.get("impact"), p["star"]) for p in inn["batters"]], inn["who"])
        if their["bowlers"]:            # this side bowled in the other innings
            _people(image, x0, x1, y + table + 4, "BOWLING", [(p["name"], f"{p['wickets']}/{p['runs']}", str(p["overs"]).removesuffix(".0"), p.get("impact"), p["star"]) for p in their["bowlers"]], inn["who"])
    y += 2 * table + 16
    if chart:
        _chart(image, y, a, b, view["length"])
        y += chart
    if star["name"]:
        _star(image, y, star)
    F.white(image, image.height - 62, 62, view["where"])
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
    return {"won": won, "length": int(data.get("overs_total") or 20) if not hundred else 20, "title": title.upper(), "innings": innings, "result": (result or "Match complete").upper(),
            "number": B.latin(data.get("match_label")).upper() or (f"MATCH {number}" if (number := B.latin(data.get("match_no"))) else ""), "where": "  ·  ".join(filter(None, where)).upper(),
            "star": {"name": star, "who": owner, "stats": B.latin(data.get("potm_stats")).replace(" · ", "  ·  "),
                     "face": link.picture(data.get("potm_photo_png"), 900)}}


def generate(data):
    """JPEG bytes for ``match_summary_card.generate_match_summary``."""
    return B.jpeg(draw(from_payload(None, data)))
