"""The Season 7 match summary: both innings, the result and the star player."""

from services.s7 import brand as B

W, TOP, PANEL, GAP, RESULT, STAR = 1600, 150, 322, 16, 92, 150
HEIGHT = TOP + 2 * PANEL + GAP + 20 + RESULT + 18 + STAR
LEFT = 520


def _overs(value, hundred):
    return f"{value} BALLS" if hundred else f"{value} OVERS"


def _innings(image, y, who, inn, seed):
    """One innings: the side in its own ice, then batting and bowling."""
    x0, x1, end = 24, W - 24, y + PANEL
    slip = 74
    B.shape(image, [(x0 + LEFT + slip - 6, y), (x1, y), (x1, end - 30), (x1 - 30, end), (x0 + LEFT - 6, end)], B.FROST)
    B.shape(image, [(x0, y), (x0 + LEFT + slip, y), (x0 + LEFT, end), (x0, end)], B.coat(who, LEFT + slip, PANEL, seed))
    B.bar(image, x0 + LEFT + 8, y, x0 + LEFT + 17, end, B.WHITE, slip=slip)
    B.bar(image, x0 + LEFT + 22, y, x0 + LEFT + 26, end, B.PINK, slip=slip)
    # Dark under the lettering, so any team colour stays readable.
    B.shape(image, [(x0, end - 132), (x0 + LEFT + slip * 132 / PANEL, end - 132), (x0 + LEFT, end), (x0, end)], B.NAVY, 214)
    B.crest(image, who, (x0 + 14, y + 10, x0 + 252, y + 186))
    score = f"{inn['runs']}" if inn["wickets"] >= 10 else f"{inn['runs']}/{inn['wickets']}"
    B.lean(image, x0 + LEFT + 14, y + 124, score, "figure", 132, B.on(who.colour), anchor="r", width=290)
    B.lean(image, x0 + LEFT - 4, y + 172, inn["overs"], "name", 38, B.on(who.colour), anchor="r", width=270)
    B.named(image, who, x0 + 26, end - 24, LEFT - 56, B.WHITE)
    # The two tables.
    left, middle, right = x0 + LEFT + 122, x0 + LEFT + 592, x1 - 24
    for at, stop, label, heads in ((left, middle - 30, "BATTING", ("R", "B")), (middle + 14, right, "BOWLING", ("W/R", "O"))):
        B.lean(image, at + 26, y + 44, label, "name", 32, B.BLUE)
        B.write(image, stop - 74, y + 44, heads[0], "text", 27, B.DIM, anchor="rs")
        B.write(image, stop, y + 44, heads[1], "text", 27, B.DIM, anchor="rs")
    for i, p in enumerate(inn["batters"][:4]):
        _line(image, left, middle - 30, y + 54 + i * 64, i, p["name"], str(p["runs"]) + ("" if p.get("out", True) else "*"),
              str(p["balls"]), p.get("impact"), p["star"], who)
    for i, p in enumerate(inn["bowlers"][:4]):
        _line(image, middle + 14, right, y + 54 + i * 64, i, p["name"], f"{p['wickets']}/{p['runs']}",
              str(p["overs"]).removesuffix(".0"), p.get("impact"), p["star"], inn["other"])


def _line(image, x0, x1, y, place, name, figure, small, impact, star, who):
    if star:
        B.bar(image, x0 - 14, y + 4, x1 + 6, y + 60, B.STRIP, slip=10)
    elif place % 2 == 0:
        B.bar(image, x0 - 14, y + 4, x1 + 6, y + 60, (216, 233, 250), slip=10)
    lead = place == 0
    B.bar(image, x0 - 14, y + 4, x0 - 6, y + 60, who.colour, slip=10)
    room = x1 - 74 - B.font("figure", 46).getlength(figure) - x0 - 22 - (34 if impact else 0)
    used = B.write(image, x0 + 8, y + 47, B.latin(name, "Player").upper(), "name", 42, B.NAVY, width=room)
    if impact:
        B.shape(image, [(x0 + used + 18, y + 24), (x0 + used + 36, y + 24), (x0 + used + 27, y + 42)], B.BLUE)
    B.write(image, x1 - 74, y + 49, figure, "figure", 46, B.NAVY if lead or star else (20, 44, 92), anchor="rs")
    B.write(image, x1, y + 47, small, "text", 34, (72, 98, 140), anchor="rs")


def draw(view):
    """``view`` holds two sides and plain values; see ``from_payload``."""
    image = B.night(W, HEIGHT).copy()
    B.shape(image, [(W - 520, 0), (W, 0), (W, 128), (W - 600, 128)], B.ice(600, 128, (B.SKY, B.BLUE, (0, 66, 170), (4, 30, 110)), cell=110, seed=11, turn=-1))
    B.bar(image, W - 612, 0, W - 604, 128, B.PINK, slip=80)
    B.mark(image, 24, 10, 130)
    B.lean(image, 366, 74, view["title"], "figure", 66, B.WHITE, width=600)
    B.lean(image, 354, 122, view["where"], "name", 36, B.STRIP, width=640)
    if view["number"]:
        B.lean(image, W - 40, 60, "MATCH", "name", 36, B.WHITE, anchor="r")
        B.lean(image, W - 48, 118, view["number"], "figure", 64, B.WHITE, anchor="r", width=420)
    y = TOP
    for i, inn in enumerate(view["innings"]):
        _innings(image, y, inn["who"], inn, 5 + 8 * i)
        y += PANEL + GAP
    y += 4
    B.strip(image, 24, y, W - 54, y + RESULT, view["result"], size=66)
    y += RESULT + 18
    star = view["star"]
    if star["name"]:
        who = star["who"]
        B.shape(image, [(24, y), (W - 24, y), (W - 24, y + STAR - 44), (W - 54, y + STAR - 16), (24, y + STAR - 16)], B.DEEP)
        B.shape(image, [(24, y), (300, y), (262, y + STAR - 16), (24, y + STAR - 16)], B.coat(who, 276, STAR - 16, 21))
        B.bar(image, 268, y, 276, y + STAR - 16, B.PINK, slip=38)
        art, foot = (star["face"], True) if star["face"] is not None else (None, False)
        if art is not None:
            B.place(image, art, (40, y - 26, 256, y + STAR - 16), foot=foot)
        else:
            B.crest(image, who, (40, y + 6, 254, y + STAR - 24))
        B.lean(image, 330, y + 44, "PLAYER OF THE MATCH", "name", 34, B.STRIP)
        B.lean(image, 316, y + 112, B.latin(star["name"], "Player").upper(), "figure", 68, B.WHITE, width=660)
        B.lean(image, W - 66, y + 92, star["stats"], "figure", 62, B.PINK, anchor="r", width=520)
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
    innings = []
    for i, who in enumerate(sides, 1):
        rows = tops.get(f"inn{i}") or {}
        mark = lambda people: [{**p, "star": bool(star) and str(p.get("name", "")).strip() == star} for p in people or []]
        innings.append({"who": who, "other": sides[2 - i], "runs": int(data.get(f"inn{i}_runs") or 0),
                        "wickets": int(data.get(f"inn{i}_wickets") or 0),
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
    return {"title": title.upper(), "innings": innings, "result": (result or "Match complete").upper(),
            "number": B.latin(data.get("match_no")), "where": "  ·  ".join(filter(None, where)).upper(),
            "star": {"name": star, "who": owner, "stats": B.latin(data.get("potm_stats")).replace(" · ", "  ·  "),
                     "face": link.picture(data.get("potm_photo_png"), 900)}}


def generate(data):
    """PNG bytes for ``match_summary_card.generate_match_summary``."""
    return B.png(draw(from_payload(None, data)))
