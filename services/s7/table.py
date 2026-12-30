"""Stats HQ boards in the Season 7 look: points table, leaderboards, players.

Takes the same ``Board`` the other looks are painted from
(``services/stats_hub/graphics.py``), so the figures cannot differ.
"""

import re

from services.s7 import brand as B
from services.stats_hub import boards

W, EDGE, HEAD, FOOT = 1280, 22, 200, 70
HEADING, TILE, LINE = 58, 126, 52
MEDALS = {"1": (255, 206, 84), "2": (210, 222, 238), "3": (232, 160, 104)}


def _tall(section):
    """Rows close up when there are many, and open for two lines of detail."""
    if any(len(r.sub) > 58 for r in section.rows):
        return 108
    return 86 if len(section.rows) <= 8 else 76 if len(section.rows) <= 11 else 66


def _height(section):
    top = HEADING if section.title or any(section.heads) else 0
    if section.kind == "tiles":
        return top + -(-len(section.rows) // boards.across(section)) * TILE + 18
    return top + len(section.rows) * _tall(section) + (LINE if section.through else 0) + (40 if section.more else 0) + 18


def _columns(section):
    """``(right edges, headings, size)``, dropping the last that can't fit."""
    count = max((len(r.values) for r in section.rows), default=0)
    heads = list(section.heads) + [""] * (count - len(section.heads))
    widths, size = [], 42
    for size in (42, 38, 34):
        widths = []
        for n in range(count):
            texts = [r.values[n] for r in section.rows if n < len(r.values)]
            widths.append(max([B.font("figure", size + 8).getlength(t) for t in texts]
                              + [B.font("name", 32).getlength(heads[n].upper()), 34]) + 26)
        if sum(widths) <= 700:
            break
    while sum(widths) > 700:
        widths.pop()
    edges, x = [], W - EDGE - 30
    for width in reversed(widths):
        edges.insert(0, x)
        x -= width
    return edges, heads, size, x


def _credit(image, cast):
    if getattr(cast, "credit", ""):
        image.info["credit"] = cast.credit


def _side(session, cast, team):
    """A team of the tournament as a drawing side."""
    from services.s7 import link
    from services.stats_hub import graphics, media
    found = B.franchise(team[1])
    if found:
        return found
    if team[0] not in cast.logos:
        try:
            art = media.team_logo(session, team[0])
        except media.Busy:
            art = None
        cast.logos[team[0]] = art[0] if isinstance(art, tuple) else art
    return B.side(team[1], code=team[2], colour=graphics._rgb(team[3]), logo=link.picture(cast.logos[team[0]]))


def _what(cast, name, sub):
    """What a list without a title of its own is a list of."""
    from services.stats_hub.book import norm
    if re.search(r"\S\s+vs?\s", name):
        return "Match"
    return "Team" if cast.team(name) else "Player" if norm(name) in cast.faces or cast.team(sub) else ""


def _heading(image, section, y, edges=(), heads=(), room=W - 2 * EDGE, untitled=""):
    B.strip(image, EDGE, y, W - EDGE - 14, y + 50, "", fill=B.STRIP)
    if section.title or untitled:
        B.lean(image, EDGE + 34, y + 38, (section.title or untitled).upper(), "figure" if section.title else "name", 38 if section.title else 32, B.NAVY, width=room)
    for edge, head in zip(edges, heads):
        B.lean(image, edge, y + 37, head.upper(), "name", 32, B.NAVY, anchor="r")


def _tiles(image, section, y):
    if section.title:
        _heading(image, section, y)
        y += HEADING
    across, count = boards.across(section), len(section.rows)
    for n, (label, value, note) in enumerate(section.rows):
        shown = min(across, count - n // across * across)
        wide = (W - 2 * EDGE - 14) / shown
        x, top = EDGE + n % across * wide, y + n // across * TILE
        B.bar(image, x, top, x + wide - 12, top + TILE - 10, B.mix(B.DEEP, B.BLUE, .14), slip=18)
        B.bar(image, x, top, x + 8, top + TILE - 10, B.STRIP, slip=18)
        room = wide - 62
        B.lean(image, x + 36, top + 36, label.upper(), "name", 31, B.STRIP, width=room)
        B.lean(image, x + 30, top + (80 if note else 94), value, "figure", 50 if note else 58, B.WHITE, width=room, floor=.5)
        if note:
            B.write(image, x + 26, top + 108, note, "text", 25, B.SOFT, width=room)


def _line(image, y, through):
    """The dashes under the last team that goes through."""
    words = f"TOP {through} QUALIFY"
    half = B.font("figure", 36).getlength(words) / 2 + 34
    for x in range(EDGE + 4, W - EDGE - 50, 44):
        if x + 32 < W / 2 - half or x > W / 2 + half:
            B.bar(image, x, y - 4, x + 28, y + 4, B.PINK, slip=3)
    B.lean(image, W / 2, y + 13, words, "figure", 36, B.PINK, anchor="m")


def _rows(session, image, cast, section, y):
    from services.stats_hub import graphics
    from services.stats_hub.book import norm
    edges, heads, size, stop = _columns(section)
    if section.title or any(heads):
        _heading(image, section, y, edges, heads, stop - EDGE - 60, _what(cast, section.rows[0].name, section.rows[0].sub))
        y += HEADING
    tall, ranked = _tall(section), any(r.rank for r in section.rows)
    first = section.rows[0].values
    medals = bool(first) and bool(re.match(r"[+-]?\d", first[section.key]))
    points = "PTS" in [h.upper() for h in heads]
    start = y
    for n, row in enumerate(section.rows):
        y = start + (LINE if section.through and n >= section.through else 0)
        if section.through and n == section.through:
            _line(image, start + n * tall - 3 + LINE // 2, section.through)
        top, bottom = y + n * tall, y + (n + 1) * tall - 6
        middle, high = (top + bottom) // 2, bottom - top
        lead = medals and row.rank == "1"
        slip = high * .2
        B.bar(image, EDGE, top, W - EDGE - 16, bottom, B.PALE if lead else B.FROST if n % 2 == 0 else (218, 233, 250), slip=slip)
        team = cast.team(row.name, row.sub)
        x = EDGE
        if ranked:
            place = row.rank or "–"
            fill = MEDALS.get(place) if medals and not points else None
            B.bar(image, x, top, x + 66, bottom, fill or (B.BLUE if n < section.through else B.NAVY), slip=slip)
            B.lean(image, x + 33 + slip / 2, middle + 15, place, "figure", 42, B.NAVY if fill else B.WHITE, anchor="m", width=52)
            x += 66
        pair = re.split(r"\s+vs?\s+", row.name) if re.search(r"\S\s+vs?\s", row.name) else None
        sides = [cast.team(part) for part in pair] if pair else [team]
        # Only so many faces: each may have to be fetched.
        face = graphics._portrait(session, cast.faces.get(norm(row.name)), team) if len(section.rows) <= 7 else None
        wide = round(high * 1.5)
        if face and team:
            side = _side(session, cast, team)
            B.bar(image, x, top, x + wide, bottom, B.coat(side, wide + 20, high, 77), slip=slip)
            from services.s7 import link
            B.place(image, link.picture(face), (x + 12, top, x + wide, bottom), foot=True, shade=False)
            _credit(image, cast)
            x += wide
        else:
            for found in filter(None, sides):
                side = _side(session, cast, found)
                B.bar(image, x, top, x + wide, bottom, B.coat(side, wide + 20, high, 77), slip=slip)
                B.crest(image, side, (x + 12, top + 2, x + wide + 2, bottom - 2), shade=False)
                x += wide
        x += 26
        room = stop - x - 4
        name = team[1] if team and row.name == team[2] else row.name
        under = graphics._two_lines(row.sub, "body", 25, room) if row.sub and tall > 86 else [row.sub] if row.sub else []
        big = 44 if tall > 66 else 38
        if under:
            base = middle + (4 if tall > 76 else 0 if tall > 66 else -2) - 17 * (len(under) - 1)
            B.write(image, x, base, name, "name", big, B.NAVY, width=room)
            for m, line in enumerate(under):
                B.write(image, x, base + (28 if tall > 76 else 26 if tall > 66 else 25) + 28 * m, line, "text", 25, (66, 92, 138), width=room, floor=.84)
        else:
            B.write(image, x, middle + big * .34, name, "name", big, B.NAVY, width=room)
        for k, edge in enumerate(edges):
            if k < len(row.values) and row.values[k]:
                key = k == section.key or section.key < 0
                grown = size + (8 if key else 0)
                B.write(image, edge, middle + grown * .35, row.values[k], "figure", grown, B.BLUE if key and lead else B.NAVY if key else (40, 66, 116), anchor="rs")
    if section.more:
        B.write(image, W / 2, y + len(section.rows) * tall + 28, f"+{section.more} more in the text below", "text", 28, B.SOFT, anchor="ms")


def _titles(board, cast):
    """``(headline, parts of the line under it)``.

    The season's logo already names the tournament, so a board about the whole
    tournament is headed by what it shows.
    """
    from services.stats_hub.book import norm
    parts = [p for p in re.split(r"\s+·\s+", board.subtitle or "") if p]
    if parts and cast.tour and norm(board.title) == norm(cast.tour):
        return parts[0], [board.title, *parts[1:]]
    return board.title, parts


def paint(session, board, cast):
    """The finished picture as JPEG bytes."""
    from services.s7 import link
    from services.stats_hub import graphics
    from services.stats_hub.book import norm
    context = 44 * len(board.context)
    height = HEAD + (context + 14 if context else 0) + sum(_height(s) for s in board.sections) + FOOT
    image = B.night(W, height, 19).copy()
    team = cast.team(board.title, board.subtitle) if len(board.title) < 60 else None
    lead = next((r for s in board.sections[:1] for r in s.rows if s.kind == "rows" and r.rank == "1"), None)
    about = cast.faces.get(norm(board.title)) or cast.faces.get(norm(lead.name) if lead else "")
    if about and not team:
        team = cast.team(lead.sub) if lead else None
    face = graphics._portrait(session, about, team)
    side = _side(session, cast, team) if team else None
    # The right corner: who the board is about, else plain ice.
    span = 330 if side or face else 250
    art = B.coat(side, span, HEAD - 14, 83) if side else B.ice(span, HEAD - 14, (B.PALE, B.CYAN, B.SKY, B.BLUE), cell=90, seed=29)
    B.shape(image, [(W - span + 56, 0), (W, 0), (W, HEAD - 14), (W - span, HEAD - 14)], art)
    B.bar(image, W - span - 16, 0, W - span - 8, HEAD - 14, B.PINK, slip=56)
    if face:
        B.place(image, link.picture(face), (W - span + 50, 0, W - 10, HEAD - 14), foot=True)
        _credit(image, cast)
    elif side:
        B.crest(image, side, (W - span + 46, 8, W - 12, HEAD - 20))
    elif board.match:
        # The last match this table counts.
        B.lean(image, W - 106, 60, "AFTER MATCH", "name", 36, B.NAVY, anchor="m", width=160)
        B.lean(image, W - 114, 162, board.match, "figure", 122, B.NAVY, anchor="m", width=170)
    else:
        B.snowflake(image, W - 104, 92, 62)
    title, parts = _titles(board, cast)
    x = 40 + B.mark(image, 20, 24, 136)
    room = W - span - 24 - x
    B.lean(image, x + 26, 104, title.upper(), "figure", 84, B.WHITE, width=room - 24, floor=.42)
    if parts:
        # Too long for one line: the last remark goes, not half a word.
        while len(parts) > 1 and B.font("figure", 28).getlength(" · ".join(parts).upper()) > room - 84:
            parts.pop()
        text, font = B.fit(" · ".join(parts).upper(), "figure", 36, room - 84)
        B.strip(image, x, 124, x + font.getlength(text) + 60, 172, text, size=font.size, pad=20)
    y = HEAD
    if board.context:
        B.shape(image, [(EDGE, y), (W - EDGE, y), (W - EDGE, y + context), (EDGE, y + context)], B.DEEP)
        for line in board.context:
            _sentence(image, EDGE + 22, y + 32, line, W - 2 * EDGE - 44)
            y += 44
        y += 14
    for section in board.sections:
        (_tiles(image, section, y) if section.kind == "tiles" else _rows(session, image, cast, section, y))
        y += _height(section)
    B.media_foot(image, height - FOOT + 4, FOOT - 4)
    return B.jpeg(image)


def _sentence(image, x, y, text, width):
    """A line of context whose coloured circles are drawn, not written."""
    from services.stats_hub.graphics import DOT
    end = x + width
    for part in re.split("([" + "".join(boards.DOTS) + "])", text):
        if part in boards.DOTS:
            B.shape(image, [(x + 9, y - 22), (x + 18, y - 11), (x + 9, y), (x, y - 11)], DOT[boards.DOTS[part]])
            x += 26
        elif part.strip():
            x += B.write(image, x, y, part.strip(), "text", 31, B.WHITE, width=max(40, end - x)) + 12
