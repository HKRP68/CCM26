"""Versioned CMU delivery emoji manifest, artwork, Telegram sync and fallback.

No gameplay or scoring mutations. Labels remain visible even if Telegram strips
custom emoji entities. Pack identity is its deterministic name and unique emoji
anchors, not the order of stickers returned by Telegram.
"""
from dataclasses import dataclass
from html import escape
from io import BytesIO
import re
from zipfile import ZipFile, BadZipFile

from PIL import Image, ImageDraw, ImageFont
from telegram import InputFile, InputSticker
from telegram.error import BadRequest

TITLE = "CMU Cricket Deliveries V2"
MAX_ARCHIVE = 2 * 1024 * 1024
MAX_PNG = 128 * 1024


@dataclass(frozen=True)
class Delivery:
    key: str
    label: str
    anchor: str
    color: str
    group: str = "01_core"

    @property
    def path(self):
        return f"{self.group}/{self.key}.png"


BLUE, ORANGE, RED, TEAL = "#255CA7", "#AB5010", "#AF263D", "#0D777A"
ODI = "02_extended_odi"
DELIVERIES = (
    Delivery("dot", "0", "0️⃣", "#505764"),
    Delivery("run_1", "1", "1️⃣", BLUE),
    Delivery("run_2", "2", "2️⃣", BLUE),
    Delivery("run_3", "3", "3️⃣", BLUE),
    Delivery("four", "4", "4️⃣", "#157C47"),
    Delivery("six", "6", "6️⃣", "#7837B9"),
    Delivery("wide", "WD", "↔️", ORANGE),
    Delivery("wide_2", "2WD", "⚠️", ORANGE),
    Delivery("wide_3", "3WD", "🟠", ORANGE),
    Delivery("wide_4", "4WD", "🟡", ORANGE),
    Delivery("wide_5", "5WD", "🔶", ORANGE),
    Delivery("no_ball", "NB", "🚫", ORANGE),
    Delivery("no_ball_bat_1", "1+NB", "⛔", ORANGE),
    Delivery("no_ball_bat_2", "2+NB", "❗", ORANGE),
    Delivery("no_ball_bat_3", "3+NB", "❕", ORANGE),
    Delivery("no_ball_bat_4", "4+NB", "🔥", ORANGE),
    Delivery("no_ball_bat_6", "6+NB", "💥", ORANGE),
    Delivery("wicket", "W", "🟥", RED),
    Delivery("wicket_run_1", "1+W", "☝️", RED),
    Delivery("wicket_run_2", "2+W", "🪦", RED),
    Delivery("bye_1", "1B", "🏃", TEAL),
    Delivery("bye_2", "2B", "👟", TEAL),
    Delivery("bye_4", "4B", "🟢", TEAL),
    Delivery("leg_bye_1", "1LB", "🦵", TEAL),
    Delivery("leg_bye_2", "2LB", "🦶", TEAL),
    Delivery("bye_3", "3B", "🟩", TEAL, ODI),
    Delivery("leg_bye_3", "3LB", "🔵", TEAL, ODI),
    Delivery("leg_bye_4", "4LB", "🟦", TEAL, ODI),
    Delivery("leg_bye_5", "5LB", "🔷", TEAL, ODI),
    Delivery("no_ball_bye_1", "1B+NB", "🟣", ORANGE, ODI),
    Delivery("no_ball_bye_4", "4B+NB", "🟪", ORANGE, ODI),
    Delivery("wicket_wide", "W+WD", "🚨", RED, ODI),
    Delivery("wicket_no_ball", "W+NB", "🛑", RED, ODI),
)
BY_KEY = {d.key: d for d in DELIVERIES}


def _anchor(value):
    return str(value or "").replace("\ufe0f", "").replace("\ufe0e", "")


BY_ANCHOR = {_anchor(d.anchor): d for d in DELIVERIES}


def pack_name(username):
    name = f"cmu_delivery_v2_by_{username}"
    if not username or len(name) > 64 or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", name) or "__" in name:
        raise ValueError("Invalid bot username for a sticker set.")
    return name


def artwork(delivery):
    """Built-in readable 100px static design; original ZIP is optional."""
    scale = 3
    image = Image.new("RGBA", (300, 300))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((12, 12, 287, 287), radius=60, fill=delivery.color,
                           outline="#D5DFEF", width=6)
    draw.rounded_rectangle((27, 27, 272, 272), radius=48, outline="#FFFFFF55", width=3)
    for size in range(52 * scale, 10 * scale, -3):
        font = ImageFont.load_default(size=size)
        bounds = draw.textbbox((0, 0), delivery.label, font=font)
        if bounds[2] - bounds[0] <= 238 and bounds[3] - bounds[1] <= 210:
            break
    draw.text((150 - (bounds[0] + bounds[2]) / 2,
               150 - (bounds[1] + bounds[3]) / 2), delivery.label,
              font=font, fill="white", stroke_width=2, stroke_fill="#172438")
    output = BytesIO()
    image.resize((100, 100), Image.Resampling.LANCZOS).save(output, "PNG")
    return output.getvalue()


def _validated_png(data):
    if len(data) > MAX_PNG:
        raise ValueError("An emoji PNG exceeds the allowed size.")
    try:
        with Image.open(BytesIO(data)) as image:
            if image.format != "PNG" or image.size != (100, 100) or getattr(image, "n_frames", 1) != 1:
                raise ValueError("Each emoji must be a static 100 × 100 PNG.")
            image.load()
            alpha = image.convert("RGBA").getchannel("A")
            lo, hi = alpha.getextrema()
            if lo == 255 or hi == 0:
                raise ValueError("Each emoji must have visible artwork and transparency.")
    except (OSError, SyntaxError, RuntimeError) as exc:
        raise ValueError("Invalid PNG in emoji archive.") from exc
    return data


def archive_artwork(blob):
    """Read only fixed manifest paths. Never extract files to the filesystem."""
    if len(blob) > MAX_ARCHIVE:
        raise ValueError("Emoji ZIP exceeds 2 MB.")
    try:
        with ZipFile(BytesIO(blob)) as archive:
            entries = archive.infolist()
            if len(entries) > 100 or len({i.filename for i in entries}) != len(entries):
                raise ValueError("Emoji ZIP has duplicate or excessive entries.")
            result = {}
            for delivery in DELIVERIES:
                entry = archive.getinfo(delivery.path)
                if entry.file_size > MAX_PNG or entry.flag_bits & 1:
                    raise ValueError("Emoji ZIP contains an oversized or encrypted PNG.")
                result[delivery.key] = _validated_png(archive.read(entry))
            return result
    except (BadZipFile, KeyError, OSError, RuntimeError, NotImplementedError) as exc:
        raise ValueError("Use the original CCM26 33-emoji ZIP, with its folder structure intact.") from exc


def preview_image(images=None):
    """Contact sheet of all 33 assets before publication."""
    images = images if images is not None else {d.key: artwork(d) for d in DELIVERIES}
    sheet = Image.new("RGB", (660, 660), "#142034")
    for idx, delivery in enumerate(DELIVERIES):
        with Image.open(BytesIO(images[delivery.key])) as icon:
            icon = icon.convert("RGBA")
            x, y = (idx % 6) * 110 + 5, (idx // 6) * 110 + 5
            sheet.paste(icon, (x, y), icon)
    out = BytesIO()
    sheet.save(out, "PNG")
    out.seek(0)
    out.name = "cmu_delivery_preview.png"
    return out


def registry_from_set(sticker_set, name):
    """Refuse partial, foreign, ambiguous or duplicate-ID sets."""
    if (sticker_set.name.lower() != name.lower() or sticker_set.title != TITLE
            or sticker_set.sticker_type != "custom_emoji"
            or len(sticker_set.stickers) != len(DELIVERIES)):
        raise ValueError("Existing pack does not match the CMU V2 manifest; no IDs changed.")
    registry = {}
    seen = set()
    for sticker in sticker_set.stickers:
        delivery = BY_ANCHOR.get(_anchor(sticker.emoji))
        emoji_id = str(sticker.custom_emoji_id or "")
        if (delivery is None or delivery.key in registry
                or not re.fullmatch(r"[0-9]{1,24}", emoji_id) or emoji_id in seen):
            raise ValueError("Pack contains missing or ambiguous emoji IDs; no IDs changed.")
        seen.add(emoji_id)
        registry[delivery.key] = emoji_id
    if set(registry) != set(BY_KEY):
        raise ValueError("Pack is incomplete; no IDs changed.")
    return registry


def render_delivery(key, registry=None, *, custom=True):
    """HTML-safe display primitive; text survives missing or rejected emoji IDs."""
    delivery = BY_KEY.get(key)
    if delivery is None:
        return escape(str(key))
    label = escape(delivery.label)
    emoji_id = str((registry or {}).get(key) or "")
    if custom and re.fullmatch(r"[0-9]{1,24}", emoji_id):
        return f'<tg-emoji emoji-id="{emoji_id}">{delivery.anchor}</tg-emoji> {label}'
    return label


def preview_text(registry=None, *, custom=True):
    rows = []
    for offset in range(0, len(DELIVERIES), 4):
        rows.append("   ".join(render_delivery(d.key, registry, custom=custom)
                               for d in DELIVERIES[offset:offset + 4]))
    return "<b>CMU Cricket Deliveries · 33</b>\n\n" + "\n".join(rows)


async def fetch_pack(bot, name):
    try:
        return await bot.get_sticker_set(name)
    except BadRequest as exc:
        if str(exc).strip().lower() in {"stickerset_invalid", "sticker set invalid", "sticker set not found", "stickerset not found"}:
            return None
        raise


async def publish_or_sync(bot, owner_id, *, publish=False, images=None):
    """Create only on confirmed publish; sync by unique anchors, never by order."""
    name = pack_name(bot.username)
    sticker_set = await fetch_pack(bot, name)
    created = False
    if sticker_set is None:
        if not publish:
            raise ValueError("Pack not published. Use Publish all 33 first.")
        images = images if images is not None else {d.key: artwork(d) for d in DELIVERIES}
        if set(images) != set(BY_KEY):
            raise ValueError("Artwork does not cover the complete manifest.")
        stickers = [
            InputSticker(sticker=InputFile(images[d.key], filename=d.key + ".png", attach=True),
                         emoji_list=[d.anchor], format="static",
                         keywords=[d.key.replace("_", " ")])
            for d in DELIVERIES
        ]
        ok = await bot.create_new_sticker_set(
            user_id=owner_id, name=name, title=TITLE, stickers=stickers,
            sticker_type="custom_emoji", write_timeout=120, read_timeout=120,
        )
        if not ok:
            raise ValueError("Telegram did not confirm pack creation. Sync before retrying.")
        created = True
        sticker_set = await fetch_pack(bot, name)
        if sticker_set is None:
            raise ValueError("Pack created but not readable yet. Sync before retrying.")
    return name, registry_from_set(sticker_set, name), created


def load_registry(bot_id):
    from database import get_session
    from models_cmu_emoji import CMUEmojiPack
    with get_session() as session:
        row = session.get(CMUEmojiPack, bot_id)
        return (row.name, dict(row.ids)) if row else (None, {})


def store_registry(bot_id, name, ids):
    """Commit a complete map only; keep registries separate for each bot."""
    if (set(ids) != set(BY_KEY) or len(set(ids.values())) != len(DELIVERIES)
            or any(not re.fullmatch(r"[0-9]{1,24}", str(v)) for v in ids.values())):
        raise ValueError("Refusing to persist an incomplete or invalid registry.")
    from database import get_session
    from models_cmu_emoji import CMUEmojiPack
    from sqlalchemy.exc import IntegrityError
    for attempt in range(2):
        try:
            with get_session() as session:
                session.merge(CMUEmojiPack(bot_id=bot_id, name=name, ids=dict(ids)))
                session.commit()
            _REGISTRY_CACHE.pop(bot_id, None)
            return
        except IntegrityError:
            if attempt:
                raise


# Presentation only: never invent a run amount not recorded in the timeline.
_TIMELINE_KEYS = {
    "0": "dot", "1": "run_1", "2": "run_2", "3": "run_3",
    "4": "four", "6": "six", "W": "wicket", "WD": "wide", "NB": "no_ball",
    "1+W": "wicket_run_1", "2+W": "wicket_run_2",
}


def timeline_delivery_key(marker):
    value = str(marker)
    if value in _TIMELINE_KEYS:
        return _TIMELINE_KEYS[value]
    if value in ("WD+W", "[1↔️]+W"):
        return "wicket_wide"
    if value in ("NB+W", "[1 🅽🅱 ]+W"):
        return "wicket_no_ball"
    wide = re.fullmatch(r"\[([1-5])↔️\]", value)
    if wide:
        total = int(wide.group(1))
        return "wide" if total == 1 else f"wide_{total}"
    no_ball = re.fullmatch(r"\[([1-57]) 🅽🅱 \]", value)
    if no_ball:
        total = int(no_ball.group(1))
        return "no_ball" if total == 1 else f"no_ball_bat_{total - 1}"
    return None


def delivery_rich_node(marker, registry, fallback):
    key = timeline_delivery_key(marker)
    delivery = BY_KEY.get(key)
    emoji_id = str((registry or {}).get(key) or "")
    if delivery and re.fullmatch(r"[0-9]{1,24}", emoji_id):
        return {"type": "custom_emoji", "custom_emoji_id": emoji_id,
                "alternative_text": (registry or {}).get("__anchor__:"+key,delivery.anchor)}
    return fallback


_REGISTRY_CACHE = {}
_REGISTRY_CACHE_SECONDS = 30


def cached_registry(bot_id):
    """Short-lived per-bot cache, including empty registries."""
    from time import monotonic
    now = monotonic()
    cached = _REGISTRY_CACHE.get(bot_id)
    if cached and now < cached[0]:
        return dict(cached[1])
    _, ids = load_registry(bot_id)
    _REGISTRY_CACHE[bot_id] = (now + _REGISTRY_CACHE_SECONDS, dict(ids))
    return ids
