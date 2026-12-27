"""A club's season report, and the table of what every club is worth.

Plain values in, a picture out; ``services/stats_hub/season_report.py`` has the figures.
"""
from services.s7 import brand as B, flat as F
from services.s7.draft import FACTS, FOOT, HEAD, LIGHT, ROW, TITLES, W, _facts, _head, _plate, _titles

LINE, INK = 84, (40, 66, 116)


def report_card(view):
    """``facts`` and ``money``: four plates each. ``people``: ``(what, name, figure, note)``. ``done``: targets reached."""
    people, done = view["people"], view["done"]
    image = F.ground(HEAD + FACTS + 14 + TITLES + LINE * len(people) + 10 + TITLES + FACTS + (74 if done else 8) + FOOT)
    _head(image, "SEASON REPORT", view, who=view["who"])
    _facts(image, HEAD, view["facts"])
    y = HEAD + FACTS + 14
    _titles(image, y, "THE BEST OF THE SEASON")
    y += TITLES
    for n, (what, name, figure, note) in enumerate(people):
        top = y + n * LINE
        B.bar(image, 14, top, W - 32, top + LINE - 7, LIGHT[n % 2], slip=16)
        B.bar(image, 14, top, 316, top + LINE - 7, view["who"].colour, slip=16)
        B.lean(image, 46, top + 52, what, "name", 38, B.on(view["who"].colour), width=240)
        B.write(image, 346, top + 53, name.upper(), "name", 44, B.NAVY, width=440)
        B.lean(image, 996, top + 57, figure, "figure", 50, B.BLUE, anchor="r", width=190)
        B.lean(image, 1232, top + 53, note, "name", 32, INK, anchor="r", width=222)
    y += LINE * len(people) + 10
    _titles(image, y, "THE CLUB")
    _facts(image, y + TITLES - 8, view["money"])
    if done:
        B.lean(image, 46, y + TITLES + FACTS + 38, "TARGETS REACHED:  " + "  ·  ".join(done), "name", 34, B.STRIP, width=W - 100, floor=.5)
    B.media_foot(image, image.height - FOOT, FOOT)
    return image


def value_card(view):
    """``rows``: ``dict(who, won, fans, purse, value)``, the richest first."""
    rows = view["rows"]
    image = F.ground(HEAD + FACTS + 10 + TITLES + ROW * len(rows) + 4 + FOOT)
    _head(image, "CLUB VALUES", view)
    _facts(image, HEAD, view["facts"])
    y = HEAD + FACTS + 10
    _titles(image, y, "CLUB", ((760, "WON"), (912, "FANS"), (1072, "PURSE"), (1240, "VALUE")))
    y += TITLES
    for n, p in enumerate(rows):
        top = y + n * ROW
        x = _plate(image, top, n, p["who"], place=n + 1)
        B.write(image, x, top + 50, p["who"].name.upper(), "name", 42, B.NAVY, width=450)
        for at, key, size, ink, room in ((758, "won", 42, INK, 70), (910, "fans", 36, INK, 130), (1070, "purse", 36, INK, 144), (1238, "value", 42, B.BLUE, 156)):
            B.lean(image, at, top + 52, p[key], "figure", size, ink, anchor="r", width=room)
    B.media_foot(image, image.height - FOOT, FOOT)
    return image
