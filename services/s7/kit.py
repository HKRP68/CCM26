"""Players in their team's jersey.

The jerseys are ours (``tools/build_s7_kits.cjs`` draws them), the heads are the
artwork an admin uploaded (``services.player_art``). A player without a head
gets the back of the shirt, with the name and the number.
"""
from functools import lru_cache

from PIL import Image, ImageDraw

from services.s7 import brand as B

WIDE, GRID = 640, 640 / 600
TOP = 26                            # where the front drawings begin on their grid
NECK, MIDDLE, CHIN = 112, 300, 424  # a neck's width on the grid, its middle, and where it ends
#: Head and collar in a square, for a small round picture.
CLOSE = (96, 14, 544, 462)
#: The jerseys whose numbers read better in the team's deep colour.
DARK = ("BBA", "HYL")


@lru_cache(maxsize=8)
def _layer(key, part):
    with Image.open(B.ART / "kits" / f"{key.lower()}{part}.webp") as art:
        return art.convert("RGBA")


def _at(x, y):
    return x * GRID, (y - TOP) * GRID


@lru_cache(maxsize=1)
def _open_neck():
    """Where a head shows: above the jersey, inside the collar, and hair that falls outside it."""
    tall = round((600 - TOP) * GRID)
    mask = Image.new("L", (WIDE * 2, tall * 2), 255)
    double = lambda points: [(a * 2, b * 2) for a, b in (_at(*p) for p in points)]
    d = ImageDraw.Draw(mask)
    d.polygon(double([(180, 380), (216, 344), (384, 344), (420, 380), (420, 640), (180, 640)]), fill=0)
    d.polygon(double([(216, 343), (384, 343), (300, 452)]), fill=255)
    return mask.resize((WIDE, tall), Image.Resampling.BOX)


def _measure(head):
    """``(width of the neck, its middle, where it ends)`` in the picture's own pixels."""
    solid = head.getchannel("A").point(lambda v: 255 if v > 60 else 0)
    wide, box = head.width, solid.getbbox()
    usual = wide * 85 / 310, wide * 156 / 310, wide * 288 / 310
    if not box:
        return usual
    y = max(0, int(box[3] - wide * 26 / 310))
    line = solid.crop((0, y, wide, y + 1)).tobytes()
    left = right = wide // 2
    if not line[left]:
        return usual
    while left > 0 and line[left - 1]:
        left -= 1
    while right < wide - 1 and line[right + 1]:
        right += 1
    neck = right - left
    # Shoulders or long hair: take the usual shape.
    return (neck, (left + right) / 2, box[3]) if wide * .16 < neck < wide * .4 else usual


def _run(solid, y):
    """The longest solid stretch of one line, as ``(from, to)``."""
    best, start = (0, 0), None
    for x, on in enumerate(solid.crop((0, y, solid.width, y + 1)).tobytes() + b"\0"):
        if on and start is None:
            start = x
        elif not on and start is not None:
            best, start = max(best, (start, x), key=lambda r: r[1] - r[0]), None
    return best


def measure_any(art):
    """The same for a drawing of any make, cropped to what is drawn. With shoulders: where to cut them off."""
    small = art.getchannel("A").resize((160, max(20, round(art.height * 160 / art.width))), Image.Resampling.BOX).point(lambda v: 255 if v > 60 else 0)
    k, tall = art.width / 160, small.height
    runs = [_run(small, y) for y in range(tall)]
    wide = lambda run: run[1] - run[0]
    head = max(map(wide, runs[:round(tall * .6)])) or 160
    low = max(runs[round(tall * .88):], key=wide)
    chin = tall
    if wide(low) > head * .8:
        y = min(range(round(tall * .45), tall), key=lambda n: wide(runs[n]) or 999)
        if wide(runs[y]) <= head * .75:
            # A neck of the usual length: from the chin down, but never into the shoulders.
            thin = [n for n in range(round(tall * .45), tall) if 0 < wide(runs[n]) <= wide(runs[y]) * 1.1]
            low, chin = runs[y], min(thin[-1] + 1, thin[0] + wide(runs[y]) * .75)
    neck = min(max(wide(low), head * .4), head * .68)
    return neck * k, sum(low) / 2 * k, chin * k


def _skin(head, middle, chin, neck):
    x, y, r = int(middle), int(chin - neck * .306), max(2, round(neck * .06))
    spot = head.crop((x - r, y - r, x + r, y + r)).convert("RGB").resize((1, 1), Image.Resampling.BOX)
    return spot.getpixel((0, 0))


def _number(image, x, y, size, number, who, anchor="ms", edge=6):
    ink = who.deep if who.key in DARK else B.WHITE
    line = B.WHITE if who.key in DARK else who.deep
    ImageDraw.Draw(image).text((x, y), str(number), font=B.font("name", round(size)), fill=ink, anchor=anchor, stroke_width=round(edge / 2), stroke_fill=line)


def head_only(head, at=None):
    """The head at the size and place it has on a jersey."""
    canvas = Image.new("RGBA", (WIDE, round((600 - TOP) * GRID)), (0, 0, 0, 0))
    neck, middle, chin = at or _measure(head)
    k = NECK / neck * GRID
    if at:      # a drawing from anywhere: high hair or a helmet must fit too
        k = min(k, (CHIN - TOP - 4) * GRID / chin)
    art = head.resize((round(head.width * k), round(head.height * k)), Image.Resampling.LANCZOS)
    canvas.paste(art, (round(MIDDLE * GRID - middle * k), round((CHIN - TOP) * GRID - chin * k)))
    return canvas


def wear(who, head, number=None, at=None):
    """A drawn head in the jersey of ``who``, one of the 15 franchises. ``at``: its measures, when known."""
    image = _layer(who.key, "").copy()
    neck, middle, chin = at or _measure(head)
    skin = _skin(head, middle, chin, neck)
    # The skin in the open collar, darker under the chin.
    d, (_x, low), (_x, high) = ImageDraw.Draw(image), _at(0, 454), _at(0, 350)
    for y in range(round(high), round(low)):
        part = (y - high) / (low - high)
        half = (1 - part) * 78 * GRID
        d.line((MIDDLE * GRID - half, y, MIDDLE * GRID + half, y), fill=(*B.mix(B.mix(skin, (40, 14, 10), .34), skin, min(1, part * 1.7)), 255))
    art = head_only(head, at)
    art.putalpha(Image.composite(art.getchannel("A"), Image.new("L", art.size, 0), _open_neck()))
    image.alpha_composite(art)
    image.alpha_composite(_layer(who.key, "-collar"))
    if number is not None:
        _number(image, *_at(220, 528), 64 * GRID, number, who)
    return image


def closer(art):
    near = art.crop(CLOSE)
    near.info["credit"] = art.info.get("credit")
    return near


def shirt(who, name, number=None):
    """The back of the shirt, for a player nobody has drawn yet."""
    image = _layer(who.key, "-shirt").copy()
    word = B.latin(name, "Player").upper().split()[-1]
    text, face = B.fit(word, "name", 62 * GRID, 236 * GRID, .45)
    ink = who.deep if who.key in DARK else B.WHITE
    ImageDraw.Draw(image).text((300 * GRID, 162 * GRID), text, font=face, fill=ink, anchor="ms")
    if number is not None:
        _number(image, 300 * GRID, 372 * GRID, 232 * GRID, number, who, edge=12)
    return image


def own(session, *, name=None, player_id=None, who=None, tournament_id=None, close=False):
    """The picture the team's owner chose, once an admin approved it: a drawing in the jersey, a photo as it is."""
    from services import own_pictures, player_art, shirts
    if who is None or not who.key or not tournament_id:
        return None
    mine = player_art.index(session).own_of(tournament_id, who.name, player_id, name)
    data = own_pictures.stored(session, mine.id) if mine else None
    if not data:
        return None
    return own_pictures.dressed(data, mine.kind, who, shirts.number(session, tournament_id, who.name, player_id, name), close=close)


def picture(session, *, name=None, player_id=None, who=None, tournament_id=None):
    """The player in the jersey of ``who``, or None: no artwork is used here, or the side is no franchise.

    A player without a drawn head gives None too, so the caller can look for a
    photo first and then ask for ``back``.
    """
    from services import player_art, shirts
    if who is None or not who.key:
        return None
    art = player_art.index(session)
    pid = art.find(player_id, name)
    head = player_art.head(session, pid) if pid else None
    if head is None:
        return None
    image = wear(who, head, shirts.number(session, tournament_id, who.name, player_id, name))
    image.info["credit"] = art.credit
    return image


def side_of(session, tournament_id, *, name=None, player_id=None):
    """The franchise whose squad this player is in, when the caller doesn't know it."""
    from models import ChallengePlayer as P, TournamentTeam as T
    from sqlalchemy import func, or_
    same = [P.source_player_id == player_id] if player_id else []
    if name:
        same.append(func.lower(P.name) == str(name).strip().lower())
    if not (tournament_id and same):
        return None
    found = session.query(T.name).join(P, P.team_id == T.challenge_team_id).filter(T.tournament_id == int(tournament_id), or_(*same)).distinct().limit(2).all()
    return B.franchise(found[0][0]) if len(found) == 1 else None


def back(session, *, name=None, player_id=None, who=None, tournament_id=None):
    from services import player_art, shirts
    if who is None or not who.key or not name or not player_art.index(session):
        return None
    return shirt(who, name, shirts.number(session, tournament_id, who.name, player_id, name))
