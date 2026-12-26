"""Franchise draft cards: trades, retentions, the start, each round, each squad, the end.

Everything here draws from plain values, so it needs no database. ``who`` is a
``brand.Side``. The figures come from ``services/stats_hub/draft_posts.py``.
"""

from services.s7 import brand as B, flat as F

W, EDGE = F.W, F.EDGE
HEAD, FACTS, TITLES, FOOT = 200, 128, 56, 70
ROW, LIGHT = 78, (B.FROST, (218, 233, 250))
FAINT = (66, 92, 138)
ROLES = {"Batsman": "BAT", "Bowler": "BOWL", "All-rounder": "ALL", "Wicket Keeper": "WK"}


def _head(image, title, view, *, who=None):
    """The title on ice, or on a side's own colour with its crest."""
    cut, slip = 880, 60
    ice = B.coat(who, cut + slip, HEAD, 23) if who else B.ice(cut + slip, HEAD, (B.SKY, B.BLUE, B.BLUE, (0, 70, 180), B.DEEP), cell=150, seed=23, rough=.24)
    B.shape(image, [(0, 0), (W, 0), (W, HEAD), (0, HEAD)], B.NAVY)
    B.shape(image, [(0, 0), (cut + slip, 0), (cut, HEAD), (0, HEAD)], ice)
    B.bar(image, cut + 4, 0, cut + 13, HEAD, B.WHITE, slip=slip)
    ink, left = B.on(who.colour) if who else B.WHITE, 46
    if who:
        B.crest(image, who, (20, 14, 226, HEAD - 14))
        left = 262
    B.lean(image, left + 12, 116, title, "figure", 108, ink, width=860 - left, floor=.42)
    B.lean(image, left, 168, view["under"], "name", 42, ink, width=850 - left)
    if view.get("seven", True):
        B.mark(image, 1100, 18, 104, anchor="m")
    else:
        B.lean(image, 1100, 104, "CMU DRAFT", "figure", 74, B.WHITE, anchor="m", width=310)
    if view.get("right"):
        B.lean(image, 1082, 176, view["right"], "figure", 46, B.STRIP, anchor="m", width=330)


def _facts(image, y, facts):
    """Up to four ``(label, value, note)`` plates."""
    step = (W - 2 * EDGE + 4) / len(facts)
    for i, (label, value, note) in enumerate(facts):
        x, room = EDGE - 10 + i * step, step - 62
        B.bar(image, x, y + 12, x + step - 12, y + FACTS - 4, F.PLATE, slip=20)
        B.bar(image, x, y + 12, x + 8, y + FACTS - 4, B.STRIP, slip=20)
        B.lean(image, x + 38, y + 44, label, "name", 31, B.STRIP, width=room)
        B.lean(image, x + 30, y + (84 if note else 100), value, "figure", 46 if note else 58, B.WHITE, width=room, floor=.5)
        if note:
            B.write(image, x + 26, y + 112, note, "text", 25, B.SOFT, width=room)


def _titles(image, y, name, columns=()):
    B.strip(image, 14, y, W - 26, y + TITLES - 8, "")
    B.lean(image, 46, y + 36, name, "name", 34, B.NAVY)
    for x, words in columns:
        B.lean(image, x, y + 36, words, "name", 32, B.NAVY, anchor="r")


def _plate(image, y, n, who, *, tall=ROW, place=""):
    """One pale row with its number and the side's crest. Returns where words start."""
    bottom, slip = y + tall - 7, 16
    B.bar(image, 14, y, W - 32, bottom, LIGHT[n % 2], slip=slip)
    B.bar(image, 14, y, 92, bottom, B.NAVY, slip=slip)
    B.lean(image, 61, y + tall / 2 + 12, place, "figure", 42, B.WHITE, anchor="m", width=64)
    B.bar(image, 92, y, 206, bottom, B.coat(who, 130, tall, 77), slip=slip)
    B.crest(image, who, (106, y + 3, 208, bottom - 3), shade=False)
    return 232


def _chip(image, x, y, rating, colour=B.BLUE):
    B.bar(image, x - 31, y, x + 31, y + 44, colour, slip=9)
    B.lean(image, x + 3, y + 35, rating, "figure", 38, B.on(colour), anchor="m", width=54)


# ── After each round ─────────────────────────────────────────────────

def round_card(view):
    """``rows``: ``dict(no, who, name, rating, role, price, left)``."""
    rows = view["rows"]
    image = F.ground(HEAD + FACTS + 10 + TITLES + ROW * len(rows) + 4 + FOOT)
    _head(image, view["title"], view)
    _facts(image, HEAD, view["facts"])
    y = HEAD + FACTS + 10
    _titles(image, y, "SIGNED", ((816, "OVR"), (1036, "PRICE"), (1240, "PURSE LEFT")))
    y += TITLES
    for n, p in enumerate(rows):
        top, best = y + n * ROW, p.get("best")
        x = _plate(image, top, n, p["who"], place=p["no"])
        used = B.write(image, x, top + 41, p["name"].upper(), "name", 42, B.NAVY, width=386 if best else 500)
        if best:
            B.strip(image, x + used + 16, top + 10, x + used + 120, top + 43, "TOP BUY", fill=B.PINK, size=25, pad=6)
        B.write(image, x, top + 66, p["who"].name, "text", 25, FAINT, width=500)
        _chip(image, 786, top + 13, p["rating"])
        B.write(image, 700, top + 48, ROLES.get(p["role"], ""), "text", 27, FAINT, anchor="ms")
        B.lean(image, 1034, top + 54, p["price"], "figure", 48, B.BLUE, anchor="r", width=200)
        B.lean(image, 1238, top + 52, p["left"], "figure", 38, (40, 66, 116), anchor="r", width=184)
    B.media_foot(image, image.height - FOOT, FOOT)
    return image


# ── A finished squad ─────────────────────────────────────────────────

CELL, GROUP = 64, 52


def squad_card(view):
    """``groups``: ``(role, [dict(name, rating, price, kept)])``, in two columns."""
    groups = [(role, players) for role, players in view["groups"] if players]
    tall = sum(GROUP + -(-len(players) // 2) * CELL + 8 for _role, players in groups)
    image = F.ground(HEAD + FACTS + 12 + tall + FOOT)
    who = view["who"]
    _head(image, who.lines[1], view, who=who)
    _facts(image, HEAD, view["facts"])
    y, wide = HEAD + FACTS + 12, (W - 2 * EDGE + 4) / 2
    for role, players in groups:
        B.strip(image, 14, y, W - 26, y + GROUP - 8, "")
        B.lean(image, 46, y + 34, role.upper(), "name", 34, B.NAVY)
        B.lean(image, W - 60, y + 34, len(players), "figure", 36, B.NAVY, anchor="r")
        y += GROUP
        for n, p in enumerate(players):
            x, top = EDGE - 10 + n % 2 * wide, y + n // 2 * CELL
            B.bar(image, x, top, x + wide - 14, top + CELL - 7, LIGHT[(n // 2) % 2], slip=12)
            _chip(image, x + 52, top + 6, p["rating"], who.colour)
            end = x + wide - 24
            used = B.lean(image, end, top + 41, p["price"], "figure", 36, B.BLUE, anchor="r", width=150)
            room = wide - 134 - used - (96 if p["kept"] else 0)
            said = B.write(image, x + 100, top + 41, p["name"].upper(), "name", 38, B.NAVY, width=room)
            if p["kept"]:
                B.strip(image, x + 112 + said, top + 14, x + 188 + said, top + 43, "KEPT", fill=B.PINK, size=24, pad=5)
        y += -(-len(players) // 2) * CELL + 8
    B.media_foot(image, image.height - FOOT, FOOT)
    return image


# ── The end ──────────────────────────────────────────────────────────

def final_card(view):
    """``rows``: ``dict(who, players, rating, spent, left)`` for every side."""
    rows = view["rows"]
    image = F.ground(HEAD + FACTS + 10 + TITLES + ROW * len(rows) + 4 + FOOT)
    _head(image, "DRAFT COMPLETE", view)
    _facts(image, HEAD, view["facts"])
    y = HEAD + FACTS + 10
    _titles(image, y, "SQUADS", ((776, "PLAYERS"), (916, "AVG OVR"), (1080, "SPENT"), (1240, "LEFT")))
    y += TITLES
    for n, p in enumerate(rows):
        top = y + n * ROW
        x = _plate(image, top, n, p["who"], place=n + 1)
        B.write(image, x, top + 50, p["who"].name.upper(), "name", 42, B.NAVY, width=430)
        for at, key, size, ink, room in ((774, "players", 42, (40, 66, 116), 90), (914, "rating", 46, B.BLUE, 120),
                                         (1078, "spent", 38, (40, 66, 116), 150), (1238, "left", 38, (40, 66, 116), 146)):
            B.lean(image, at, top + 52, p[key], "figure", size, ink, anchor="r", width=room)
    B.media_foot(image, image.height - FOOT, FOOT)
    return image


# ── Before the first pick ────────────────────────────────────────────

def start_card(view):
    """The sides in the order they pick first."""
    sides, across, tall = view["sides"], 3, 128
    lines = -(-len(sides) // across)
    image = F.ground(HEAD + FACTS + 10 + TITLES + lines * tall + 8 + FOOT)
    _head(image, "THE DRAFT IS ON", view)
    _facts(image, HEAD, view["facts"])
    y, wide = HEAD + FACTS + 10, (W - 2 * EDGE + 4) / across
    _titles(image, y, "FIRST ROUND ORDER")
    y += TITLES
    for n, who in enumerate(sides):
        x, top = EDGE - 10 + n % across * wide, y + n // across * tall
        B.bar(image, x, top, x + wide - 14, top + tall - 10, B.coat(who, int(wide), tall, 41 + n), slip=22)
        B.bar(image, x, top, x + 58, top + tall - 10, B.NAVY, slip=22)
        B.lean(image, x + 42, top + 76, n + 1, "figure", 48, B.WHITE, anchor="m", width=54)
        B.crest(image, who, (x + 80, top + 6, x + 192, top + tall - 16))
        town, name = who.lines
        room, ink = wide - 232, B.on(who.colour)
        if town:
            B.lean(image, x + 208, top + 48, town, "name", 30, ink, width=room)
        B.lean(image, x + 200, top + (88 if town else 74), name, "figure", 42, ink, width=room, floor=.5)
    B.media_foot(image, image.height - FOOT, FOOT)
    return image


def _wrap(words, kind, size, width, most=3):
    """Whole entries on up to ``most`` lines."""
    face, lines = B.font(kind, size), [""]
    for word in words:
        longer = f"{lines[-1]}   {word}" if lines[-1] else word
        if lines[-1] and face.getlength(longer) > width and len(lines) < most:
            lines.append(word)
        else:
            lines[-1] = longer
    return lines


def retained_card(view):
    """``rows``: ``(who, ["V Kohli 95", ...], cost)``."""
    rows = [(who, _wrap([p.upper() for p in players] or ["NOBODY RETAINED"], "name", 32, 806), cost) for who, players, cost in view["rows"]]
    talls = [max(84, 24 + 40 * len(lines)) for _who, lines, _cost in rows]
    image = F.ground(HEAD + FACTS + 10 + TITLES + sum(talls) + 4 + FOOT)
    _head(image, "RETAINED PLAYERS", view)
    _facts(image, HEAD, view["facts"])
    y = HEAD + FACTS + 10
    _titles(image, y, "KEPT FROM LAST SEASON", ((1240, "COST"),))
    y += TITLES
    for n, ((who, lines, cost), tall) in enumerate(zip(rows, talls)):
        x = _plate(image, y, n, who, tall=tall, place=view["counts"][n])
        first = y + (tall - 7) / 2 - 20 * len(lines) + 32
        for i, line in enumerate(lines):
            B.write(image, x, first + i * 40, line, "name", 32, B.NAVY if view["counts"][n] else FAINT, width=806)
        B.lean(image, 1238, y + tall / 2 + 12, cost, "figure", 42, B.BLUE, anchor="r", width=170)
        y += tall
    B.media_foot(image, image.height - FOOT, FOOT)
    return image


# ── A trade ──────────────────────────────────────────────────────────

def trade_card(view):
    """``sides``: two of ``dict(who, name, rating, role, face)``, the player each side gets."""
    tall, half = 720, W // 2
    image = F.ground(tall)
    (a, b), slip = view["sides"], 130
    first, second = B.apart(a["who"], b["who"])
    B.shape(image, [(0, 0), (half + slip / 2, 0), (half - slip / 2, tall), (0, tall)], B.coat(first, half + slip, tall, 51))
    B.shape(image, [(half + slip / 2, 0), (W, 0), (W, tall), (half - slip / 2, tall)], B.coat(second, half + slip, tall, 53, turn=-1))
    B.bar(image, half - slip / 2 - 7, 0, half - slip / 2 + 7, tall, B.WHITE, slip=slip)
    for p, who, x0, x1 in ((a, first, 20, half - 40), (b, second, half + 40, W - 20)):
        middle = (x0 + x1) / 2
        if p["face"] is not None:
            B.place(image, p["face"], (x0 + 40, 116, x1 - 40, 470), foot=True)
            B.crest(image, who, (x0 + 4, 20, x0 + 144, 150) if p is a else (x1 - 144, 20, x1 - 4, 150))
        else:
            B.crest(image, who, (middle - 165, 124, middle + 165, 454))
        B.shape(image, [(x0 - 60 if p is a else x0 - 44, 470), (x1 + 6 if p is a else x1 + 60, 470), (x1 - 22 if p is a else x1 + 60, 624), (x0 - 60 if p is a else x0 - 72, 624)], B.NAVY, 232)
        B.lean(image, middle - 4, 508, f"{who.lines[1]} GET", "name", 34, B.STRIP, anchor="m", width=x1 - x0 - 60)
        B.lean(image, middle - 10, 570, p["name"].upper(), "figure", 62, B.WHITE, anchor="m", width=x1 - x0 - 60, floor=.45)
        B.lean(image, middle - 18, 610, f"{p['rating']} OVR  ·  {p['role'].upper()}", "name", 32, B.SOFT, anchor="m", width=x1 - x0 - 60)
    if view.get("seven", True):
        B.mark(image, half, 14, 92, anchor="m")
    B.strip(image, half - 150, 300, half + 130, 372, "TRADE", fill=B.PINK, size=62)
    B.media_foot(image, tall - FOOT, FOOT)
    return image
