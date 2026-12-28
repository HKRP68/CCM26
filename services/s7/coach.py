"""Coach draft cards: one signing, and every club's staff at the end.

Plain values in, a picture out; ``services/stats_hub/coach_desk.py`` has the
figures. Coaches have a name and stars, never a photo. The start of the draft is
``draft.start_card``.
"""
import math

from services.s7 import brand as B, flat as F
from services.s7.draft import EDGE, FACTS, FOOT, HEAD, W, _facts, _head, _plate, _titles

GOLD, DULL = (255, 206, 84), (120, 146, 190)
ROW = 92


def stars(image, x, y, number, size=26, gap=8, *, dull=None):
    """``number`` stars out of three, the first one's middle at ``x``."""
    from PIL import ImageDraw
    over = 4
    for n in range(3 if dull else number):
        side = size * 2 * over
        art = B.Image.new("L", (side, side), 0)
        points = [(side / 2 + math.sin(k * math.pi / 5) * side / 2 * (1 if k % 2 == 0 else .42), side / 2 - math.cos(k * math.pi / 5) * side / 2 * (1 if k % 2 == 0 else .42)) for k in range(10)]
        ImageDraw.Draw(art).polygon(points, fill=255)
        art = art.resize((size * 2, size * 2), B.Image.Resampling.LANCZOS)
        image.paste(GOLD if n < number else dull, (round(x + n * (size * 2 + gap) - size), round(y - size)), art)


def signed_card(view):
    """``who`` signs ``name``: ``kind``, ``stars``, ``facts``, ``under``, ``right``."""
    who, body = view["who"], 470
    image = F.ground(HEAD + body + FACTS + 14 + FOOT)
    _head(image, "COACH SIGNED", view)
    cut, slip = 470, 90
    top = HEAD
    B.shape(image, [(0, top), (cut + slip, top), (cut, top + body), (0, top + body)], B.coat(who, cut + slip, body, 31))
    B.bar(image, cut + 6, top, cut + 18, top + body, B.WHITE, slip=slip)
    B.crest(image, who, (58, top + 40, 452, top + body - 96))
    B.lean(image, 238, top + body - 36, who.name.upper(), "figure", 46, B.on(who.colour), anchor="m", width=410, floor=.45)
    left, right = cut + slip + 24, W - 50
    B.lean(image, left + 12, top + 88, view["kind"].upper(), "name", 58, B.STRIP, width=right - left)
    first, _, last = view["name"].upper().rpartition(" ") if view["name"].count(" ") < 2 else view["name"].upper().partition(" ")
    if first:
        B.lean(image, left - 6, top + 166, first, "figure", 74, B.WHITE, width=right - left)
    B.lean(image, left - 28, top + 296, last, "figure", 138, B.WHITE, width=right - left + 10, floor=.4, texture=B.ice(right - left + 10, 180, F.WHITE_ICE, cell=60, seed=4))
    stars(image, left + 6, top + 376, view["stars"], 34, 12, dull=(38, 58, 112))
    _facts(image, top + body + 4, view["facts"])
    B.media_foot(image, image.height - FOOT, FOOT)
    return image


def staff_card(view):
    """``rows``: ``dict(who, staff={kind: (name, stars)}, left)``; ``last``: what ``left`` is; ``kinds``: ``[(key, title)]``."""
    rows = view["rows"]
    image = F.ground(HEAD + FACTS + 10 + 56 + ROW * len(rows) + 4 + FOOT)
    _head(image, "COACHES SIGNED", view)
    _facts(image, HEAD, view["facts"])
    y = HEAD + FACTS + 10
    first, step = 226, 146
    _titles(image, y, "CLUB", ((1240, view.get("last", "LEFT")),))
    for n, (_key, title) in enumerate(view["kinds"]):
        B.lean(image, first + step * (n + .5), y + 36, title, "name", 32, B.NAVY, anchor="m", width=step - 12)
    y += 56
    for n, row in enumerate(rows):
        top = y + n * ROW
        _plate(image, top, n, row["who"], tall=ROW, place=n + 1)
        for k, (key, _title) in enumerate(view["kinds"]):
            middle, found = first + step * (k + .5), row["staff"].get(key)
            if found is None:
                B.write(image, middle, top + 54, "–", "name", 34, DULL, anchor="ms")
                continue
            B.write(image, middle, top + 42, found[0].upper().split(" ", 1)[-1], "name", 34, B.NAVY, anchor="ms", width=step - 14, floor=.5)
            stars(image, middle - (found[1] - 1) * 13, top + 64, found[1], 11, 4)
        B.lean(image, 1238, top + 58, row["left"], "figure", 34, (40, 66, 116), anchor="r", width=124)
    B.media_foot(image, image.height - FOOT, FOOT)
    return image
