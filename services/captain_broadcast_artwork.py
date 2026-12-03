"""S6 V4 franchise artwork: original abstract motifs, not replacement crests.

Render locally using Pillow, already required by Captain Broadcast. The same
artwork is used in the innings strip and the captain portrait panel.
"""
import io
from functools import lru_cache

from PIL import Image, ImageColor, ImageDraw

# Each motif is a deliberate set of line shapes in a 100 x 100 design space.
# These echo the approved logo stories without imitating the full wordmarks.
MOTIFS = {
    # Lightning and thunderbird wings
    "AKT": ("4,14 37,33 43,48 12,33 31,53", "96,14 63,33 57,48 88,33 69,53",
            "56,7 34,55 52,55 43,93 77,42 57,42 56,7"),
    # Three tapered claw slashes
    "GJS": ("17,12 27,8 49,16 22,82 10,96 17,68 36,20 17,12",
            "43,7 55,5 71,13 44,84 32,98 41,64 59,16 43,7",
            "68,8 79,8 96,16 68,81 55,95 65,61 83,19 68,8"),
    # Converging rivers and drawn bow
    "PRA": ("8,10 23,16 33,33 31,48 23,65 8,84", "5,23 15,28 22,44 23,50",
            "5,72 14,65 23,50", "8,10 23,50 8,84", "23,50 92,50",
            "77,35 93,50 77,65"),
    # Coiling dragon
    "TDR": ("79,13 62,5 47,14 37,31 42,46 63,48 79,57 81,72 68,88 47,90 24,77 16,56 21,35",
            "62,5 74,0 72,13 88,18 77,28 64,27 60,38", "21,35 9,46 13,61",
            "48,50 34,61 37,74 52,79"),
    # Turban folds and feather
    "LKN": ("12,66 23,42 48,33 76,36 91,53 85,74 62,86 29,83 12,66",
            "16,60 40,51 67,63 86,54", "21,76 46,65 75,78",
            "60,46 62,27 78,8 94,3 91,24 77,40 60,46", "62,27 85,12"),
    # Sunrise and field furrows
    "BBA": ("22,54 28,35 39,25 50,22 63,26 74,37 78,54", "50,5 50,15",
            "19,15 28,24", "81,15 72,24", "3,42 14,46", "97,42 86,46",
            "4,57 28,62 53,74 74,96", "4,73 28,77 53,91",
            "96,56 76,60 53,74", "96,72 77,78 66,87"),
    # Mineral facets and controlled fracture
    "ROB": ("50,3 91,25 97,62 72,95 23,89 3,52 13,20 50,3",
            "50,3 37,34 13,20", "37,34 72,30 91,25", "72,30 97,62 66,69",
            "66,69 72,95", "3,52 37,34 24,65 23,89", "37,34 56,50 46,62 66,69 54,88"),
    # Rhino forehead, horn and natural shoulder plates
    "GGL": ("7,70 13,40 33,23 59,29 72,40 97,14 87,52 94,68 78,83 56,82 37,92 7,70",
            "33,23 45,43 42,70 37,92", "13,40 27,54 25,77",
            "59,29 54,48 72,62 78,83", "72,52 78,49"),
    # Jharokha windows and crown
    "LRJ": ("8,84 8,42 23,22 38,42 38,84", "38,84 38,32 50,7 62,32 62,84",
            "62,84 62,42 77,22 92,42 92,84", "6,84 94,84 94,94 6,94 6,84",
            "16,74 16,47 23,37 30,47 30,74", "46,74 46,35 50,25 54,35 54,74",
            "70,74 70,47 77,37 84,47 84,74"),
    # Rockfort T and gripping fingers
    "TRT": ("14,37 86,37 86,53 60,53 60,89 40,89 40,53 14,53 14,37",
            "24,37 24,18 35,10 42,17 42,43", "42,17 49,7 58,15 58,43",
            "58,15 66,11 75,21 75,42", "7,95 18,85 33,85 40,77",
            "93,95 81,85 68,85 60,77"),
    # Mountain ridgeline and upward flame
    "DHB": ("3,85 29,46 41,58 58,28 95,85", "20,71 29,46 37,68",
            "41,58 58,28 74,66", "58,28 72,7 74,29 84,38 86,57 73,78",
            "58,28 53,10 45,26 45,43"),
    # Elephant trunk, tusks and backwater wave
    "KTK": ("6,45 13,20 34,10 57,16 75,32 77,52 65,66 65,81 78,88 95,73",
            "34,10 22,34 30,58 49,69", "47,35 59,43 62,52",
            "58,55 55,72 39,84 57,81 67,68",
            "4,88 23,81 40,88 58,96 77,89 96,91"),
    # Upright sword with the Y-like guard and armour
    "HYD": ("50,4 59,23 55,60 45,60 41,23 50,4", "23,44 36,55 50,64 64,55 77,44",
            "50,64 50,94", "44,80 56,80", "5,38 17,23 33,19 39,31",
            "5,38 15,72 31,87 39,70", "95,38 83,23 67,19 61,31",
            "95,38 85,72 69,87 61,70"),
    # V-shaped wings with mountain-inspired peaks
    "VIM": ("5,7 19,19 29,13 50,61 71,13 81,19 95,7 83,48 70,70 50,96 30,70 17,48 5,7",
            "13,29 37,62 50,82 63,62 87,29", "20,45 35,71 50,96",
            "80,45 65,71 50,96", "45,33 50,22 57,32 52,45"),
    # Left-facing crowned profile, mane and a sweeping S-like tail
    "HYL": ("11,25 8,9 20,16 29,3 38,16 50,9 46,25 11,25",
            "13,29 36,27 48,40 44,54 57,72 43,88 25,87 29,64 13,60 3,49 7,40 13,29",
            "15,42 27,39", "6,52 19,54", "39,32 31,55 44,72",
            "52,71 70,72 83,63 82,50 69,46 64,36 72,24 87,26 93,19",
            "93,19 96,8 84,12 87,26"),
}


def _mix(a, b, weight):
    return tuple(round(x * (1 - weight) + y * weight) for x, y in zip(a, b))


@lru_cache(maxsize=96)
def render_artwork(code, mode, primary, secondary, accent, highlight):
    """Two deterministic colourways per franchise, cacheable and offline."""
    if code not in MOTIFS or mode not in ("home", "alternate"):
        raise ValueError("Unknown Season 6 artwork")
    base, back = map(ImageColor.getrgb, (primary, secondary) if mode == "home"
                     else (secondary, primary))
    accent, light = map(ImageColor.getrgb, (accent, highlight))
    w, h = 1200, 480
    img = Image.new("RGB", (w, h))
    draw = ImageDraw.Draw(img)
    # Low-contrast horizontal enamel grading keeps header text legible.
    for x in range(w):
        t = 0.06 + 0.16 * abs(2 * x / (w - 1) - 1)
        draw.line((x, 0, x, h), fill=_mix(base, back, t))
    # Layered directional panels unify the season without hiding the motifs.
    for x in range(-300, w, 300):
        draw.polygon([(x, h), (x + 170, 0), (x + 230, 0), (x + 60, h)],
                     fill=_mix(base, back, .15))
        draw.line((x + 64, h, x + 234, 0), fill=_mix(base, light, .18), width=3)
    # Large central watermark for portrait crop; smaller repeats for headers.
    for cx, cy, size, weight in ((600, 240, 430, .34), (175, 235, 190, .23),
                                  (1025, 245, 190, .23)):
        for i, shape in enumerate(MOTIFS[code]):
            points = [tuple(map(int, point.split(","))) for point in shape.split()]
            coords = [(round(cx + (x - 50) * size / 100),
                       round(cy + (y - 50) * size / 100)) for x, y in points]
            color = _mix(base, light if i % 3 == 0 else accent if i % 3 == 1 else back, weight)
            draw.line(coords, fill=color, width=max(3, size // 55), joint="curve")
    draw.line((0, 4, w, 4), fill=_mix(base, light, .38), width=4)
    draw.line((0, h - 5, w, h - 5), fill=_mix(base, back, .38), width=5)
    buf = io.BytesIO()
    img.save(buf, format="WEBP", quality=86, method=4)
    return buf.getvalue()
