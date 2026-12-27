"""The card after the pitch draft: every team with its three pitches. Plain values in, a picture out."""
from services.s7 import brand as B, flat as F
from services.s7.draft import EDGE, FOOT, HEAD, TITLES, W, _head, _plate, _titles

ROW = 92
SOIL = {"Dusty": (192, 143, 79), "Dry": (207, 168, 115), "Green": (95, 159, 75), "Hard": (185, 157, 98), "Even": (169, 169, 104), "Bouncy": (168, 139, 85), "Flat": (214, 195, 140), "Dead": (201, 189, 161)}


def grounds_card(view):
    """``rows``: ``[(who, [three types])]``, ``under``, ``seven``, ``right``."""
    rows = view["rows"]
    image = F.ground(HEAD + TITLES + ROW * len(rows) + 4 + FOOT)
    _head(image, "HOME PITCHES", view)
    y, first, step = HEAD, 440, 266
    _titles(image, y, "TEAM", [(first + step * (n + .5) + 50, f"PITCH {n + 1}") for n in range(3)])
    y += TITLES
    for n, (who, kinds) in enumerate(rows):
        top = y + n * ROW
        x = _plate(image, top, n, who, tall=ROW, place=n + 1)
        town, name = who.lines
        if town:
            B.lean(image, x + 8, top + 34, town, "name", 27, B.NAVY, width=first - x - 14)
        B.lean(image, x, top + (70 if town else 58), name, "figure", 38, B.NAVY, width=first - x - 14, floor=.45)
        for k, kind in enumerate(kinds):
            left = first + step * k
            B.bar(image, left, top + 12, left + step - 16, top + ROW - 19, SOIL.get(kind, SOIL["Even"]), slip=14)
            B.lean(image, left + step / 2, top + 57, kind.upper(), "figure", 40, B.NAVY, anchor="m", width=step - 60)
    B.media_foot(image, image.height - FOOT, FOOT)
    return image
