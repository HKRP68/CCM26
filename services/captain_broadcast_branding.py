"""Franchise uploads and immutable asset references for Captain Broadcast."""

import base64
import hashlib
import io
import json
import logging
import os
import re
import unicodedata
from functools import lru_cache
from pathlib import Path
from tempfile import NamedTemporaryFile

from PIL import Image, ImageOps, UnidentifiedImageError

from models import ChallengePlayer, StoredAsset
from services import asset_store

logger = logging.getLogger(__name__)
VARIANT = 3
SEASON = 6
ROOT = "data/captain_broadcast"
ART = Path(__file__).resolve().parents[1] / "assets/captain_broadcast/s6"
MAX_UPLOAD = 5 * 1024 * 1024
MAX_DIMENSION = 4096
MAX_PIXELS = 12_000_000
IMAGE_TYPES = {"PNG": "image/png", "WEBP": "image/webp"}
SETTINGS = {"zoom": (70, 150, 100), "pan": (-60, 60, 0), "lift": (-100, 100, 0)}
HEADER_MODES = ("home", "alternate")


def eligible(tour):
    from services.tournament_service import KIND_CHALLENGE, tournament_kind

    return tour is not None and tournament_kind(tour) == KIND_CHALLENGE


def enabled(tour):
    return (tour is not None and tour.special_graphics_enabled
            and tour.special_graphics_type == VARIANT and eligible(tour))


def enabled_filter(tournament):
    from sqlalchemy import and_, or_
    from services.tournament_service import KIND_CHALLENGE

    return and_(or_(tournament.kind == KIND_CHALLENGE, tournament.kind.is_(None)),
                tournament.special_graphics_enabled.is_(True),
                tournament.special_graphics_type == VARIANT)


@lru_cache(maxsize=1)
def presets():
    return json.loads((ART / "teams.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def legacy_presets():
    """Unchanged catalogue for already captured match snapshots."""
    return json.loads((ART / "teams-v1.json").read_text(encoding="utf-8"))


def _name_key(value):
    value = unicodedata.normalize("NFKD", str(value or "")).upper()
    return "".join(c for c in value if c.isascii() and c.isalnum())


def resolve_preset(team, tt, data):
    """Only match the complete franchise name automatically; HYD is Hastinapur."""
    if "preset" in data:
        selected = data["preset"]
        if selected == "QTF":
            return "HYL"
        return selected if selected in presets() else None
    name = _name_key(getattr(team, "name", None) or getattr(tt, "name", None))
    for code, entry in presets().items():
        if name == _name_key(entry["name"]):
            return code
    if name in ("HYDERABADLIONS", "HYDERABADLION"):
        return "HYL"
    return None


def preset_colour(preset, field, actual, fallback):
    """Upgrade old bundled defaults, but respect genuinely custom Challenge colours."""
    current = presets().get(preset, {})
    previous = legacy_presets().get("QTF" if preset == "HYL" else preset, {})
    if actual and actual.lower() != str(previous.get(field, "")).lower():
        return actual
    return current.get(field) or actual or fallback


def season_artwork(preset, mode, primary, secondary):
    from services.captain_broadcast_artwork import render_artwork

    entry = presets()[preset]
    return _uri(render_artwork(preset, mode, primary, secondary, entry["accent"],
                               entry["highlight"]), "image/webp")


def settings(values):
    result = {}
    for key, (low, high, default) in SETTINGS.items():
        try:
            value = int(values.get(key, default))
        except (ValueError, TypeError):
            value = default
        result[key] = max(low, min(high, value))
    return result


def read_branding(team):
    try:
        data = json.loads(team.broadcast_branding_json or "{}")
    except (AttributeError, TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _trim_portrait(image):
    image.thumbnail((1800, 1800), Image.Resampling.LANCZOS)
    alpha = image.getchannel("A")
    bounds = alpha.point(lambda value: 255 if value > 32 else 0).getbbox()
    if not bounds:
        raise ValueError("The portrait is fully transparent.")
    left, top, right, bottom = bounds
    image = image.crop((max(0, left - 3), max(0, top - 3),
                        min(image.width, right + 3), min(image.height, bottom + 3)))
    # V5 centres the face area using the alpha centroid of the upper 32%.
    band = image.getchannel("A").crop((0, 0, image.width, max(1, int(image.height * .32))))
    width = image.width
    weighted, count = 0, 0
    for index, opacity in enumerate(band.tobytes()):
        if opacity > 64:
            weighted += index % width
            count += 1
    anchor = round(weighted / count, 2) if count else width / 2
    return image, {"width": image.width, "height": image.height, "anchor": anchor}


def process_upload(upload, *, portrait=False):
    """Validate decoded type and bounds, then strip metadata and normalize once."""
    raw = upload.stream.read(MAX_UPLOAD + 1)
    if not raw or len(raw) > MAX_UPLOAD:
        raise ValueError("Choose a PNG or WebP up to 5 MB.")
    try:
        with Image.open(io.BytesIO(raw)) as original:
            if original.format not in IMAGE_TYPES or getattr(original, "n_frames", 1) != 1:
                raise ValueError("Choose a single-frame PNG or WebP image.")
            width, height = original.size
            if (min(width, height) < 32 or max(width, height) > MAX_DIMENSION
                    or width * height > MAX_PIXELS):
                raise ValueError("Artwork must be at least 32 × 32, at most 4096 pixels per side, and under 12 megapixels.")
            image = ImageOps.exif_transpose(original).convert("RGBA")
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise ValueError("Could not read the PNG or WebP image.") from exc
    if portrait:
        image, metadata = _trim_portrait(image)
    else:
        image.thumbnail((2048, 1024), Image.Resampling.LANCZOS)
        metadata = {}
    output = io.BytesIO()
    image.save(output, format="WEBP", quality=94, method=4)
    return output.getvalue(), metadata


def store_upload(session, team_id, slot, upload, *, portrait=False, editor=None):
    """Stage bytes in StoredAsset in the same transaction as the team edit."""
    image, metadata = process_upload(upload, portrait=portrait)
    digest = hashlib.sha256(image).hexdigest()
    filename = f"{slot}-{digest}.webp"
    key = f"{ROOT}/{team_id}/{filename}"
    if not session.query(StoredAsset.id).filter_by(key=key).first():
        session.add(StoredAsset(key=key, filename=filename, data=image,
                                byte_size=len(image), content_type="image/webp",
                                sha256=digest, updated_by=editor))
    return {"key": key, **metadata}


def player_revision(player):
    return f"{player.source_player_id}:{player.created_at.isoformat() if player.created_at else ''}"


def designated_captain(session, team):
    """Read the Challenge Data captain, scoped to this exact franchise squad."""
    if team is None:
        return None
    data = read_branding(team)
    player_id = data.get("captain_id")
    if not isinstance(player_id, int) or isinstance(player_id, bool) or player_id <= 0:
        return None
    player = session.get(ChallengePlayer, player_id)
    if player is None or player.team_id != team.id:
        return None
    revision = data.get("captain_revision")
    if revision is not None and revision != player_revision(player):
        return None
    return player


def save_branding(session, team, form, files, *, editor=None):
    data = read_branding(team)
    action = form.get("action")
    if action == "save_broadcast_headers":
        preset = form.get("artwork_preset")
        if preset == "auto":
            data.pop("preset", None)
        elif preset is not None:
            if preset and preset not in presets():
                raise ValueError("Choose a Season 6 artwork preset.")
            # Empty selection explicitly opts out of bundled artwork.
            data["preset"] = preset
        for mode in HEADER_MODES:
            upload = files.get(mode)
            if upload and upload.filename:
                data[mode] = store_upload(session, team.id, mode, upload, editor=editor)
            elif form.get(f"remove_{mode}"):
                data.pop(mode, None)
    elif action == "save_broadcast_captain":
        player_id = form.get("broadcast_captain_id", type=int)
        if player_id:
            player = session.get(ChallengePlayer, player_id)
            if not player or player.team_id != team.id:
                raise ValueError("Choose a player on this franchise.")
            data["captain_id"] = player.id
            data["captain_revision"] = player_revision(player)
        else:
            data.pop("captain_id", None)
            data.pop("captain_revision", None)
    else:
        player_id = form.get("portrait_player_id", type=int)
        player = session.get(ChallengePlayer, player_id) if player_id else None
        if player is None or player.team_id != team.id:
            raise ValueError("Choose a player on this franchise.")
        portraits = data.setdefault("portraits", {})
        ident = str(player.id)
        upload = files.get("portrait")
        if action == "remove_broadcast_portrait":
            portraits.pop(ident, None)
        else:
            revision = player_revision(player)
            portrait = portraits.get(ident, {})
            if portrait.get("player_revision") != revision:
                portrait = {}
            if upload and upload.filename:
                portrait = store_upload(session, team.id, f"player-{ident}", upload,
                                        portrait=True, editor=editor)
            if not portrait:
                raise ValueError("Upload a portrait for this player.")
            portraits[ident] = {**portrait, **settings(form), "player_revision": revision}
    team.broadcast_branding_json = json.dumps(data, separators=(",", ":"), sort_keys=True)


@lru_cache(maxsize=48)
def _uri(blob, content_type):
    return f"data:{content_type};base64," + base64.b64encode(blob).decode("ascii")


@lru_cache(maxsize=40)
def bundled(filename):
    path = ART / filename
    return _uri(path.read_bytes(), IMAGE_TYPES[path.suffix[1:].upper()])


def read_asset(session, key):
    """Read immutable artwork through the local cache or StoredAsset, offline."""
    if not key or not re.fullmatch(r"data/captain_broadcast/\d+/[a-z0-9-]+\.webp", key):
        return None
    path = Path(asset_store.absolute_path(key))
    try:
        return path.read_bytes()
    except OSError:
        pass
    blob = session.query(StoredAsset.data).filter_by(key=key).scalar()
    if blob:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(dir=path.parent, delete=False) as handle:
                temporary = Path(handle.name)
                handle.write(blob)
            try:
                os.replace(temporary, path)
            finally:
                temporary.unlink(missing_ok=True)
        except OSError:
            logger.debug("Could not cache broadcast asset %s", key, exc_info=True)
    return blob


def artwork_uri(session, reference):
    key = (reference or {}).get("key")
    blob = read_asset(session, key)
    return _uri(blob, "image/webp") if blob else None
