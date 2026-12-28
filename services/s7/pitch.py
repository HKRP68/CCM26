"""The pitch report before the toss: the home pitch from above, how worn it is and whom it helps.

``services.home_ground`` says what a pitch is like; this draws it. Every
tournament with home grounds gets it; the season's mark is only on the ones that
wear the season's design.
"""
from functools import lru_cache
import random

from PIL import Image, ImageDraw, ImageFilter

from services.s7 import brand as B, flat as F, link
from services.s7.matchday import _head

W, EDGE = F.W, F.EDGE
HEAD, STRIP, BODY, FOOT = 408, 78, 620, 66
SOIL = {"Dusty": (192, 143, 79), "Dry": (207, 168, 115), "Green": (95, 159, 75), "Hard": (185, 157, 98), "Even": (169, 169, 104),
        "Bouncy": (168, 139, 85), "Flat": (214, 195, 140), "Dead": (201, 189, 161)}
GRASS = (38, 112, 64)
TONES = {"Fresh": (92, 230, 168), "Used": B.STRIP, "Worn": B.PINK, "Crumbling": (255, 110, 128)}


@lru_cache(maxsize=16)
def turf(kind, wear, damp, wide=330, high=540):
    """The strip itself. More wear: more cracks, darker footmarks at both ends."""
    dice, over = random.Random(f"{kind}{wear // 5}"), 2
    w, h = wide * over, high * over
    image = Image.new("RGB", (w, h), GRASS)
    d = ImageDraw.Draw(image)
    for n in range(0, h, h // 9):       # mown
        if (n // (h // 9)) % 2:
            d.rectangle((0, n, w, n + h // 9), fill=B.mix(GRASS, B.WHITE, .07))
    soil = SOIL.get(kind, SOIL["Even"])
    soil = B.mix(soil, (52, 40, 26), .3) if damp else soil
    x0, x1 = int(w * .2), int(w * .8)
    strip = Image.new("RGB", (x1 - x0, h), soil)
    s = ImageDraw.Draw(strip)
    for _ in range(900):                # its grain
        x, y, long = dice.randrange(strip.width), dice.randrange(h), dice.randrange(6, 40)
        s.line((x, y, x + dice.randrange(-2, 3), y + long), fill=B.mix(soil, dice.choice(((255, 255, 255), (70, 50, 25))), dice.uniform(.05, .2)), width=2)
    worn = Image.new("L", strip.size, 0)
    m = ImageDraw.Draw(worn)
    for end in (.15, .85):              # where bowlers land
        for _ in range(wear // 2):
            x, y, r = dice.gauss(.5, .17) * strip.width, dice.gauss(end, .05) * h, dice.uniform(6, 26)
            m.ellipse((x - r, y - r * 1.6, x + r, y + r * 1.6), fill=dice.randrange(60, 150))
    strip.paste((96, 66, 34), (0, 0), worn.filter(ImageFilter.GaussianBlur(6)))
    for _ in range(wear * 2 // 5):      # cracks
        x, y = dice.uniform(.05, .95) * strip.width, dice.uniform(.06, .94) * h
        line = [(x, y)]
        for _step in range(dice.randrange(3, 7)):
            x, y = x + dice.uniform(-26, 26), y + dice.uniform(-20, 34)
            line.append((x, y))
        s.line(line, fill=(66, 44, 22), width=dice.choice((2, 3, 4)), joint="curve")
    image.paste(strip, (x0, 0))
    for y in (int(h * .13), int(h * .87)):
        d.line((x0 - 16, y, x1 + 16, y), fill=B.WHITE, width=5)
        for x in (.38, .5, .62):
            d.ellipse((w * x - 6, y - 26 * (1 if y < h / 2 else -1) - 6, w * x + 6, y - 26 * (1 if y < h / 2 else -1) + 6), fill=B.WHITE)
    return image.resize((wide, high), Image.Resampling.LANCZOS)


def draw(view):
    a, b = B.apart(view["a"], view["b"])
    ground, tone = view["ground"], TONES[view["ground"]["level"]]
    image = F.ground(HEAD + STRIP + BODY + FOOT)
    _head(image, a, b, HEAD, 84)
    middle = W / 2
    if view["mark"]:
        B.mark(image, middle + 34, 14, 84, anchor="m")
    else:
        B.lean(image, middle + 30, 74, view["tournament"], "name", 40, B.STRIP, anchor="m", width=290, floor=.4)
    B.lean(image, middle + 16, 196, "PITCH", "figure", 104, B.WHITE, anchor="m", width=300)
    B.lean(image, middle - 4, 312, "REPORT", "figure", 116, B.WHITE, anchor="m", width=330, texture=B.ice(330, 160, F.WHITE_ICE, cell=60, seed=4))
    B.lean(image, middle - 24, 382, view["match"], "name", 40, B.STRIP, anchor="m", width=280)
    B.strip(image, -40, HEAD, W + 40, HEAD + STRIP, "", fill=B.STRIP)
    B.lean(image, middle, HEAD + 56, view["home"], "figure", 48, B.NAVY, anchor="m", width=W - 80)
    top = HEAD + STRIP + 40
    B.bar(image, 62, top - 9, 410, top + 549, B.WHITE, slip=0)
    image.paste(turf(ground["type"], ground["wear"], ground["damp"]), (71, top))
    x, right = 470, W - 60
    B.lean(image, x + 20, top + 40, f"PITCH {ground['slot'] + 1}", "name", 46, B.STRIP)
    B.lean(image, x, top + 156, ground["type"].upper(), "figure", 148, B.WHITE, width=430)
    B.lean(image, right, top + 60, ground["level"].upper(), "figure", 66, tone, anchor="r", width=330)
    B.lean(image, right - 8, top + 156, f"{ground['wear']}%", "figure", 108, tone, anchor="r")
    B.bar(image, x, top + 186, right - 16, top + 222, F.PLATE, slip=10)
    if ground["wear"]:
        B.bar(image, x, top + 186, x + max(16, (right - 16 - x) * ground["wear"] / 100), top + 222, tone, slip=10)
    y = top + 250
    for title, words in view["facts"]:
        B.bar(image, x - 6, y, right - 14, y + 84, F.PLATE, slip=16)
        B.bar(image, x - 6, y, x + 6, y + 84, tone, slip=16)
        B.lean(image, x + 34, y + 32, title, "name", 28, B.STRIP)
        B.lean(image, x + 28, y + 70, words, "figure", 40, B.WHITE, width=right - x - 90, floor=.5)
        y += 96
    F.white(image, HEAD + STRIP + BODY, FOOT, view["foot"])
    return image


def view_of(session, tour, fixture, ground, *, match="", conditions=None):
    """``ground``: what ``home_ground.take`` settled for this match."""
    from models import TournamentTeam
    from services import home_ground
    sides = [session.get(TournamentTeam, i) for i in (fixture.team1_id, fixture.team2_id)]
    if sides[1] is not None and fixture.home_team_id == sides[1].id:
        sides.reverse()
    a, b = (link.side(session, t.name, tournament_team_id=t.id, tournament_id=tour.id) for t in sides)
    said = conditions or {}
    sky = "  ·  ".join(str(v) for v in (said.get("weather"), f"{said['temperature']}°C" if said.get("temperature") is not None else None, said.get("day_night") and f"{said['day_night']} match") if v)
    helps = home_ground.helps(ground["type"], ground["wear"], ground["damp"])
    facts = [("GOOD FOR", helps.upper()), ("WHAT TO EXPECT", {"Fresh": "PLAYS LIKE A NEW PITCH", "Used": "A LITTLE MORE TURN", "Worn": "MORE TURN, FEWER BOUNDARIES, HARDER CHASE", "Crumbling": "BIG TURN, LOW SCORES, A HARD CHASE"}[ground["level"]]
              + (", DAMP EARLY" if ground["damp"] else ""))]
    if sky:
        facts.append(("CONDITIONS", sky.upper()))
    where = [B.latin(tour.name), B.latin(getattr(fixture, "venue", None) or sides[0].home_stadium or ""), "same pitch for both teams"]
    return dict(a=a, b=b, mark=link.enabled(tour), tournament=B.latin(tour.name, "Tournament").upper(), match=match, ground=ground,
                home=f"{B.latin(sides[0].name)} at home".upper(), facts=facts, foot="  ·  ".join(filter(None, where)))
