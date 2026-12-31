"""The trophy cabinet: one tall picture of everything a captain has won, to share."""
import io
import logging
import math

from PIL import Image, ImageDraw

from services import match_summary_card as C
from services.world_tour import badges as B, moments, rewards as W, teams as T

logger = logging.getLogger(__name__)
WIDTH, HEIGHT, K = 1080, 1350, 2        # drawn at twice the size, then brought down
NIGHT, DEEP, SHELF = (7, 16, 40), (12, 30, 74), (22, 45, 98)
GOLD, PALE, DARK, WHITE = (232, 184, 74), (255, 236, 178), (150, 100, 18), (255, 255, 255)
OFF, OFF_TEXT = (32, 50, 96), (112, 130, 172)


def _font(size, family):
    return C._cached_truetype(C._font(10, family).path, round(size * K))


class _Pen:
    def __init__(self, img):
        self.d = ImageDraw.Draw(img)

    def text(self, x, y, text, size, colour=WHITE, family="display", limit=None, anchor="mm"):
        text, face = str(text), _font(size, family)
        while limit and size > 13 and self.d.textlength(text, font=face) > limit * K:
            size -= 1
            face = _font(size, family)
        while limit and len(text) > 2 and self.d.textlength(text, font=face) > limit * K:
            text = text[:-2].rstrip("…") + "…"
        self.d.text((x * K, y * K), text, font=face, fill=colour, anchor=anchor)

    def _box(self, box):
        return [v * K for v in box]

    def round(self, box, r, fill, line=None, width=2):
        self.d.rounded_rectangle(self._box(box), r * K, fill=fill, outline=line, width=width * K)

    def oval(self, box, fill, line=None, width=2):
        self.d.ellipse(self._box(box), fill=fill, outline=line, width=width * K)

    def poly(self, points, fill):
        self.d.polygon([(x * K, y * K) for x, y in points], fill=fill)

    def star(self, x, y, r, fill):
        self.poly([(x + math.sin(i * math.pi / 5) * (r if i % 2 == 0 else r * .44),
                    y - math.cos(i * math.pi / 5) * (r if i % 2 == 0 else r * .44))
                   for i in range(10)], fill)

    def arc(self, box, a, b, fill, width):
        self.d.arc(self._box(box), a, b, fill=fill, width=width * K)


def _cup(p, fmt, x, y, won):
    """Three simple trophies: a cup, a globe on three pillars, a mace."""
    main, shade, light = (GOLD, DARK, PALE) if won else (OFF, (24, 40, 80), (44, 64, 114))
    if fmt == "t20":
        p.arc((x - 74, y - 78, x - 18, y - 8), 60, 300, main, 9)
        p.arc((x + 18, y - 78, x + 74, y - 8), 240, 120, main, 9)
        p.poly([(x - 48, y - 88), (x + 48, y - 88), (x + 34, y - 8), (x + 8, y + 18),
                (x + 8, y + 52), (x - 8, y + 52), (x - 8, y + 18), (x - 34, y - 8)], main)
        p.poly([(x - 34, y - 80), (x - 18, y - 80), (x - 12, y - 10), (x - 22, y - 14)], light)
    elif fmt == "odi":
        for dx in (-30, 0, 30):
            p.poly([(x + dx - 6, y + 52), (x + dx + 6, y + 52), (x + dx * 1.5 + 5, y - 40),
                    (x + dx * 1.5 - 5, y - 40)], main if dx else light)
        p.oval((x - 38, y - 98, x + 38, y - 22), main, shade, 3)
        p.arc((x - 16, y - 97, x + 16, y - 23), 90, 270, shade, 3)
        p.arc((x - 16, y - 97, x + 16, y - 23), 270, 90, shade, 3)
        p.arc((x - 38, y - 74, x + 38, y - 46), 0, 180, shade, 3)
    else:
        p.poly([(x - 7, y + 52), (x + 7, y + 52), (x + 5, y - 40), (x - 5, y - 40)], light)
        p.oval((x - 34, y - 98, x + 34, y - 30), main, shade, 3)
        p.arc((x - 34, y - 78, x + 34, y - 50), 0, 180, shade, 3)
        for dy in (-26, 8, 40):
            p.round((x - 15, y + dy, x + 15, y + dy + 8), 4, main)
    p.round((x - 44, y + 52, x + 44, y + 68), 5, shade)
    p.round((x - 58, y + 68, x + 58, y + 86), 5, main if won else shade)


def _logo(uid):
    from services import card_identity as I
    session = None
    try:
        session = I.open_session()
        png = I.summary_visuals(session, inn1_team="", inn1_user_id=uid).get("inn1_logo_png")
        return Image.open(io.BytesIO(png)).convert("RGBA") if png else None
    except Exception:
        logger.exception("World Tour cabinet: no crest, drawing it without")
        return None
    finally:
        if session is not None:
            session.close()


def render(data, uid=None):
    """PNG bytes. ``data`` is ``store.mine``."""
    prog = data["progress"]
    img = Image.new("RGB", (WIDTH * K, HEIGHT * K), NIGHT)
    p = _Pen(img)
    for y in range(0, HEIGHT * K, 2):
        t = abs(1 - 2 * y / (HEIGHT * K))
        p.d.line([(0, y), (WIDTH * K, y)], width=2,
                 fill=tuple(round(a + (b - a) * (1 - t)) for a, b in zip(NIGHT, DEEP)))
    p.d.rectangle([0, 0, WIDTH * K - 1, HEIGHT * K - 1], outline=GOLD, width=10 * K)

    left, crest = 60, uid and _logo(uid)
    if crest is not None:
        crest.thumbnail((130 * K, 130 * K), Image.LANCZOS)
        img.paste(crest, (56 * K, 48 * K), crest)
        left = 210
    p.text(left, 72, "WORLD TOUR · TROPHY CABINET", 27, GOLD, anchor="lm")
    p.text(left, 124, data["name"].upper(), 58, WHITE, "headline", 1020 - left - 250, "lm")
    p.text(left, 172, " · ".join(filter(None, (
        "TRIPLE CROWN" if data["crown"] else "",
        f"WORLD RANK {data['rank']}" if data["rank"] else "",
        f"{len(prog.get('badges') or {})} OF {len(B.BADGES)} BADGES"))), 25, PALE, anchor="lm")
    p.text(1020, 108, W.star_count(prog), 92, GOLD, "headline", anchor="rm")
    p.text(1020, 172, f"OF {3 * len(T.STAGES)} STARS", 25, PALE, anchor="rm")

    # The cups, on a shelf.
    for i, (fmt, spec) in enumerate(T.FORMATS.items()):
        x, side = 210 + i * 330, len(T.ladder(fmt))
        won = W.beaten(prog, fmt) >= side
        defended = sum(W.beaten(prog, fmt, n) >= side for n in range(1, T.MAX_LEVEL + 1))
        _cup(p, fmt, x, 326, won)
        p.text(x, 452, spec["cup"].upper(), 31, WHITE if won else OFF_TEXT, limit=300)
        p.text(x, 484, f"DEFENDED {defended} TIMES" if defended > 1 else "DEFENDED ONCE" if defended
               else "CHAMPIONS" if won else f"{W.beaten(prog, fmt)} OF {side} BEATEN", 23,
               GOLD if won else OFF_TEXT)
    p.round((50, 412, 1030, 424), 4, SHELF, GOLD, 1)

    # The best of the tour.
    p.text(60, 536, "BEST OF THE TOUR", 30, GOLD, anchor="lm")
    streak = (prog.get("streak") or {}).get("best", 0)
    bat, bowl = data["best_bat"], data["best_bowl"]
    duels = data["duels"]
    cells = [
        ("HIGHEST SCORE", f"{bat[1]} ({bat[2]})" if bat else "–", bat[0] if bat else ""),
        ("BEST BOWLING", f"{bowl[1]}/{bowl[2]}" if bowl else "–", bowl[0] if bowl else ""),
        ("MATCHES WON", sum(b["won"] for b in prog["book"].values()),
         f"of {sum(b['played'] for b in prog['book'].values())}"),
        ("DAILY STREAK", streak, f"{data['days'][1]} chases won"),
        ("BOSSES BEATEN", prog.get("bosses", 0), "one a week"),
        ("CHALLENGES WON", duels["won"], f"of {duels['won'] + duels['lost'] + duels['tied']} · "
         f"{len(prog.get('moments') or {})}/{len(moments.MOMENTS)} great moments"),
    ]
    for i, (what, value, small) in enumerate(cells):
        x, y = 60 + (i % 3) * 325, 562 + (i // 3) * 142
        p.round((x, y, x + 310, y + 128), 14, (10, 24, 60), SHELF)
        p.text(x + 20, y + 26, what, 22, PALE, anchor="lm")
        p.text(x + 20, y + 67, value, 41, WHITE, "headline", 270, "lm")
        p.text(x + 20, y + 106, small, 22, OFF_TEXT if not small else PALE, "label", 270, "lm")

    # The badges: a medal for each, dark until it is won.
    p.text(60, 880, "BADGES", 30, GOLD, anchor="lm")
    have = prog.get("badges") or {}
    for i, b in enumerate(B.BADGES):
        x, y, on = 110 + (i % 9) * 107.5, 952 + (i // 9) * 138, b.id in have
        p.oval((x - 40, y - 40, x + 40, y + 40), GOLD if on else OFF, PALE if on else SHELF, 3)
        p.oval((x - 31, y - 31, x + 31, y + 31), None, DARK if on else SHELF, 2)
        ink = (40, 26, 4) if on else OFF_TEXT
        if "★" in b.mark:               # the font has no star
            wide = 8 * len(b.mark)
            p.text(x + wide - 20, y, b.mark[:-1], 25, ink, "headline", anchor="rm")
            p.star(x + wide - 5, y, 12, ink)
        else:
            p.text(x, y, b.mark, 25, ink, "headline", 56)
        words, lines = b.name.upper().split(), [""]
        for word in words:
            if lines[-1] and len(lines[-1]) + len(word) > 13:
                lines.append("")
            lines[-1] = f"{lines[-1]} {word}".strip()
        for n, line in enumerate(lines[:2]):
            p.text(x, y + 56 + 19 * n, line, 18, WHITE if on else OFF_TEXT, limit=102)
    out = io.BytesIO()
    img.resize((WIDTH, HEIGHT), Image.LANCZOS).save(out, format="PNG", optimize=True)
    return out.getvalue()
