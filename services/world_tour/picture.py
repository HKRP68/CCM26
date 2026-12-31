"""The drawn scorecard of a finished World Tour match.

The card is the one every other match uses, with the tour's own words, the badge and
colours of the historic side, and the captain's own crest and colours. Under it goes a
band with the stars, the coins and what was won. A cup turns the band and frame gold.
"""
from functools import lru_cache
import io
import logging
import math

from PIL import Image, ImageDraw

from services import match_summary_card as C
from services.world_tour import boss, game as G, moments, teams as T

logger = logging.getLogger(__name__)
BAND_H = 176
GOLD, PALE, NIGHT, INK = (232, 184, 74), (255, 236, 178), (7, 16, 40), (24, 18, 6)


@lru_cache(maxsize=32)
def badge_png(top, bottom):
    """A see-through badge: the country in large letters, the year under it."""
    img = Image.new("RGBA", (420, 420), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    for text, y, height in ((top, 150, 170), (bottom, 318, 112)):
        size = 200
        while size > 20:
            font = C._cached_truetype(C._font(10, "headline").path, size)
            box = d.textbbox((0, 0), text, font=font)
            if box[2] - box[0] <= 400 and box[3] - box[1] <= height:
                break
            size -= 6
        d.text((210, y), text, font=font, fill=(255, 255, 255, 255) if text == top else (*PALE, 255),
               anchor="mm")
    d.rectangle((90, 236, 330, 243), fill=(*GOLD, 255))
    out = io.BytesIO()
    img.save(out, format="PNG")
    return out.getvalue()


def _looks(g, uid, first, second, potm):
    """Crests, colours and portrait, with the historic side in its own shirt."""
    from services import card_identity as I, scorecard_delivery
    mine = g["names"][0]
    lent = g["kind"] in ("daily", "moment") or g.get("lent")
    looks = {}
    session = None
    try:
        session = I.open_session()
        who = lambda name: uid if name == mine and not lent else None
        player = next((p for xi in g["xis"] for p in xi if p["name"] == potm), {})
        looks = I.summary_visuals(
            session, inn1_team=first, inn2_team=second, inn1_user_id=who(first),
            inn2_user_id=who(second), potm_player_id=player.get("player_id"), potm_name=potm,
            potm_card=scorecard_delivery.potm_card_inline())
    except Exception:
        logger.exception("World Tour card: branding lookup failed, drawing it plain")
    finally:
        if session is not None:
            session.close()
    sides = {s.name: s for s in T.STAGES + boss.BOSSES}
    for key, name, other in (("inn1", first, "inn2"), ("inn2", second, "inn1")):
        side = sides.get(name)
        if side is None:
            continue
        looks[f"{key}_logo_png"] = badge_png(*T.badge(side))
        colour = I.hex_to_rgb(T.COLOURS[side.code])
        rival = I.hex_to_rgb(looks.get(f"{other}_color"))
        if rival and I._distance(colour, rival) < I.COLOUR_MIN_DISTANCE:
            # The captain chose their colour, so the historic side is the one that moves.
            colour = I.separate_colours(rival, colour) or colour
        looks[f"{key}_color"] = I.rgb_to_hex(colour)
    return looks


def _ribbon(g):
    """``(small line, big line)`` for the left of the band."""
    if g["kind"] == "daily":
        return f"DAILY CHASE · DAY {g['day']}", g["chase"]["title"]
    if g["kind"] == "moment":
        m = moments.BY_ID[g["moment"]]
        return "GREAT MOMENTS" + (f" · {m.year}" if m.year else ""), m.title
    if g["kind"] == "duel":
        return "CHALLENGE A FRIEND", f"10 overs v {T.BY_ID[g['stage']].name}"
    if g["kind"] == "boss":
        name = boss.of(g["week"]).name
        return f"BOSS OF THE WEEK · WEEK {g['week']}", {
            "won": f"{name} beaten", "lost": f"Lost to {name}", "drawn": f"Tied with {name}"
        }[g["result"]["outcome"]]
    spec = T.FORMATS[g["fmt"]]
    stage = T.BY_ID[g["stage"]]
    side = T.ladder(g["fmt"])
    place = f"{spec['short']} WORLD TOUR · SIDE {side.index(stage) + 1} OF {len(side)}"
    if g["level"]:
        place += f" · DEFENCE {g['level']}"
    prize = g.get("reward") or {}
    if prize.get("crown"):
        return place, "Triple Crown winners"
    if prize.get("title"):
        return place, "Title defended" if g["level"] else f"{spec['cup']} winners"
    return place, {"won": f"{stage.name} beaten", "lost": f"Lost to {stage.name}",
                   "drawn": f"Drew with {stage.name}"}[g["result"]["outcome"]]


def _star(d, x, y, r, fill, line):
    points = [(x + math.sin(i * math.pi / 5) * (r if i % 2 == 0 else r * .44),
               y - math.cos(i * math.pi / 5) * (r if i % 2 == 0 else r * .44)) for i in range(10)]
    d.polygon(points, fill=fill, outline=line, width=4)


def _band(g, width):
    """The strip under the card, drawn at twice its size and brought down."""
    prize = g.get("reward") or {}
    gold = bool(prize.get("title"))
    k = 2
    w, h = width * k, BAND_H * k
    img = Image.new("RGB", (w, h), NIGHT)
    d = ImageDraw.Draw(img)
    for x in range(0, w, 2):
        t = x / w
        a, b = (((249, 211, 105), (199, 134, 24)) if gold else ((12, 30, 74), NIGHT))
        d.line([(x, 0), (x, h)], fill=tuple(int(p + (q - p) * t) for p, q in zip(a, b)), width=2)
    d.rectangle((0, 0, w, 5 * k), fill=GOLD)
    main, soft = (INK, (84, 60, 10)) if gold else ((255, 255, 255), PALE)

    def font(size, family="display"):
        return C._cached_truetype(C._font(10, family).path, size * k)

    def write(x, y, text, size, colour, family="display", limit=None, anchor="lm"):
        face = font(size, family)
        while limit and size > 14 and d.textlength(text, font=face) > limit * k:
            size -= 1
            face = font(size, family)
        d.text((x * k, y * k), text, font=face, fill=colour, anchor=anchor)

    small, big = _ribbon(g)
    write(56, 52, small.upper(), 25, soft, limit=600)
    write(56, 102, big.upper(), 40, main, "headline", limit=600)
    extra = [i for i in g["innings"] if i["super"]]
    note = ("SUPER OVER  " + "   ".join(f"{i['team']} {i['runs']}/{i['wickets']}" for i in extra[-2:])
            if extra else g["result"]["text"])
    write(56, 146, note.upper(), 21, soft, limit=600)
    if g["kind"] == "tour":
        words = ["Win"] + [T.goal_text(goal) for goal in T.BY_ID[g["stage"]].stars]
        for i, (won, text) in enumerate(zip(G.stars(g), words)):
            x = 760 + i * 190
            on = (INK, INK) if gold else (GOLD, PALE)
            _star(d, x * k, 66 * k, 36 * k, on[0] if won else None, on[1] if won else soft)
            for n, line in enumerate(_wrap(text, 20)):
                write(x, 122 + n * 22, line.upper(), 18, main if won else soft, anchor="mm", limit=182)
    coins = prize.get("coins") or 0
    if coins:
        write(width - 56, 66, f"+{coins:,}", 50, main, "headline", anchor="rm", limit=330)
        extra = [f"{prize['gems']} gems"] if prize.get("gems") else []
        write(width - 56, 118, " + ".join(["coins"] + extra).upper(), 26, soft, anchor="rm")
    return img.resize((width, BAND_H), Image.LANCZOS), gold


def _wrap(text, limit):
    lines = [""]
    for word in text.split():
        if lines[-1] and len(lines[-1]) + 1 + len(word) > limit:
            lines.append("")
        lines[-1] = f"{lines[-1]} {word}".strip()
    return lines[:2]


def _finish(png, g):
    card = Image.open(io.BytesIO(png)).convert("RGB")
    band, gold = _band(g, card.width)
    edge = 14 if gold else 0
    out = Image.new("RGB", (card.width + 2 * edge, card.height + band.height + 2 * edge), GOLD)
    out.paste(card, (edge, edge))
    out.paste(band, (edge, edge + card.height))
    data = io.BytesIO()
    out.save(data, format="PNG", optimize=True)
    return data.getvalue()


def _over_rail(g, card):
    """The five overs of a chase, as the rail a Test uses for its days."""
    runs = wickets = skip = 0
    nodes = []
    if g["kind"] == "moment":           # the overs before you took over are not known
        m = moments.BY_ID[g["moment"]]
        skip = T.FORMATS[g["fmt"]]["overs"] - m.balls // 6
        nodes.append({"label": "You take over", "line": f"{m.score}/{m.wickets}"})
    for i, (r, w) in enumerate(zip(card["innings"][0]["over_runs"], card["innings"][0]["over_wkts"]), 1):
        runs, wickets = runs + r, wickets + w
        if i > skip:
            nodes.append({"label": f"Over {i}", "line": f"{runs}/{wickets}"})
    if nodes:
        nodes[-1]["final"] = True
    return nodes[-6:]


def render(g, uid=None):
    """PNG bytes, or ``None`` when there is no card to draw."""
    from services import sim_long as L
    card = G.result_card(g)
    if card is None or not card["innings"]:
        return None
    first = card["innings"][0]["team"]
    second = next(n for n in g["names"] if n != first)
    looks = _looks(g, uid, first, second, card["potm"])
    words = dict(stadium=(card.get("stadium") or {}).get("name") or g["ground"],
                 tagline="25 SIDES|THREE CUPS|WORLD TOUR")
    if g["fmt"] == "test" or len(card["innings"]) == 1:
        from services.test_summary_card import generate_test_summary
        kwargs = L.test_image_kwargs(dict(card, format="Test"))
        if g["fmt"] != "test":
            inn = card["innings"][0]
            kwargs.update(days=_over_rail(g, card), timeline_tab=("OVER BY", "OVER"),
                          header_left="DAILY CHASE" if g["kind"] == "daily" else "GREAT MOMENT", win_margin_text=card["result"]["text"]
                          if not card["result"]["winner"] else kwargs["win_margin_text"])
            kwargs["innings"][0]["meta_text"] = f"Target {inn['target']} · {inn['overs']} overs"
        else:
            kwargs["header_left"] = "TEST TOUR"
        png = generate_test_summary(**{**looks, **kwargs, **words})
    else:
        kwargs = L.summary_image_kwargs(dict(card, format="ODI"))
        kwargs.update(overs_total=g.get("overs") or T.FORMATS[g["fmt"]]["overs"], pitch_type=g["pitch"],
                      header_left={"boss": "WEEKLY BOSS", "duel": "CHALLENGE"}.get(g["kind"])
                      or f"{T.FORMATS[g['fmt']]['short']} TOUR")
        png = C.generate_match_summary(**{**looks, **kwargs, **words})
    return png and _finish(png, g)
