"""Drawn heads of the players, uploaded on the website and kept only in the database.

They belong to whoever drew them, so they are never part of the code. The admin
uploads a ZIP with one transparent picture for each player, ``p<player id>.webp``
or ``.png`` in any folder. A ``players.json`` in it, when there is one, says who
each picture shows, and a picture whose name doesn't match is not used.
``services.s7.kit`` puts a team's jersey under them.
"""
import hashlib
import io
import json
import logging
import re
import threading
import time
import unicodedata
import zipfile
from collections import defaultdict

from PIL import Image

logger = logging.getLogger(__name__)

PREFIX, KIND = "data/player_art/", "image/webp"
CREDIT, CREDIT_KEY = "Artwork by CREX", PREFIX + "credit.txt"
MOST, MOST_BYTES, MOST_SIDE, LEAST_SIDE = 2000, 2 * 1024 * 1024, 1600, 120
KEEP = 60                           # seconds an answer is remembered
FILE = re.compile(r"(?:^|/)p(\d{1,9})(?:_[^/]*)?\.(webp|png)$", re.I)

_lock, _held = threading.Lock(), {}


def plain(name):
    text = unicodedata.normalize("NFKD", str(name or "")).lower()
    return "".join(ch for ch in text if ch.isalnum())


class Index:
    """Who has a drawn head: ``ids`` maps a player to the picture's own mark."""

    def __init__(self, rows=(), credit=CREDIT, own=None):
        self.ids, names, self.credit = {}, defaultdict(set), credit
        #: ``{(tournament id, plain team name): {player id or plain name: picture}}``, chosen by the owners.
        self.own = own or {}
        self.own_ids = {key for side in self.own.values() for key in side}
        for pid, digest, name in rows:
            self.ids[pid] = digest
            names[plain(name)].add(pid)
        self.mark = hash((frozenset(self.ids.items()), frozenset((side, key, p.id, p.kind) for side, kept in self.own.items() for key, p in kept.items())))
        # Two people of one name: nobody can say whose picture it is.
        self.names = {name: next(iter(pids)) for name, pids in names.items() if name and len(pids) == 1}

    def __bool__(self):
        return bool(self.ids)

    def find(self, player_id=None, name=None):
        """The id the picture is kept under. Another card of the same person counts too."""
        return player_id if player_id in self.ids else self.names.get(plain(name)) if name else None

    def own_of(self, tournament_id, team, player_id=None, name=None):
        """The picture this team's owner chose for the player: ``id``, ``kind`` and ``digest``, or None."""
        kept = self.own.get((tournament_id, plain(team)))
        return (kept.get(player_id) or kept.get(plain(name))) if kept else None


def forget():
    with _lock:
        _held.clear()


def index(session):
    from models import Player, StoredAsset as A
    where, now = str(session.get_bind().url), time.monotonic()
    held = _held.get(where)
    if held and held[0] > now:
        return held[1]
    found = {}
    for key, digest in session.query(A.key, A.sha256).filter(A.key.like(PREFIX + "%.webp")):
        found[int(key[len(PREFIX):].split(".")[0])] = digest
    rows = []
    if found:
        ids = list(found)
        for i in range(0, len(ids), 400):
            rows += [(pid, found[pid], name) for pid, name in session.query(Player.id, Player.name).filter(Player.id.in_(ids[i:i + 400]))]
    said = session.query(A.data).filter(A.key == CREDIT_KEY).scalar()
    from services import own_pictures
    made = Index(rows, CREDIT if said is None else said.decode("utf-8").strip(), own_pictures.on_cards(session))
    with _lock:
        if len(_held) > 8:
            _held.clear()
        _held[where] = (now + KEEP, made)
    return made


def with_face(session):
    """A test for "is there a picture of this player": a drawn head, a photo, or one their team's owner chose."""
    art = index(session)
    return lambda player_id, name, photo=None: bool((photo or "").strip()) or art.find(player_id, name) is not None or player_id in art.own_ids


def head(session, player_id):
    """The picture kept for this player, or None."""
    from models import StoredAsset as A
    data = session.query(A.data).filter(A.key == f"{PREFIX}{int(player_id)}.webp").scalar()
    if not data:
        return None
    with Image.open(io.BytesIO(data)) as art:
        return art.convert("RGBA")


# ── From the website ─────────────────────────────────────────────────

def _picture(data):
    """The bytes to keep, or a ``ValueError`` in words."""
    try:
        with Image.open(io.BytesIO(data)) as art:
            kind, (wide, tall) = art.format, art.size
            if kind not in ("WEBP", "PNG"):
                raise ValueError("is not a PNG or WebP picture")
            if not (LEAST_SIDE <= min(wide, tall) and max(wide, tall) <= MOST_SIDE):
                raise ValueError(f"is {wide}×{tall}. Each side must be {LEAST_SIDE} to {MOST_SIDE}")
            art = art.convert("RGBA")
    except ValueError:
        raise
    except Exception:
        raise ValueError("can't be read") from None
    if art.getchannel("A").getextrema()[0] > 8:
        raise ValueError("has no transparent background")
    if kind == "WEBP":
        return data
    out = io.BytesIO()
    art.save(out, "WEBP", lossless=True)
    return out.getvalue()


def _files(name, stream):
    """``({player id: (file name, bytes)}, {player id: name})`` of an upload."""
    if not name.lower().endswith(".zip"):
        one = FILE.search(name)
        if not one:
            raise ValueError("Send a ZIP, or one picture called p and the player's ID, like p1340.png.")
        return {int(one[1]): (name, stream.read(MOST_BYTES + 1))}, {}
    try:
        box = zipfile.ZipFile(stream)
    except zipfile.BadZipFile:
        raise ValueError("That ZIP can't be opened.") from None
    with box:
        chosen, people = {}, {}
        for info in box.infolist():
            one = FILE.search(info.filename)
            if one and not info.is_dir():
                pid, webp = int(one[1]), one[2].lower() == "webp"
                # The same head as PNG and WebP: the smaller one is enough.
                if pid not in chosen or webp and not chosen[pid].filename.lower().endswith("webp"):
                    chosen[pid] = info
            elif info.filename.rsplit("/", 1)[-1].lower() == "players.json" and info.file_size <= MOST_BYTES:
                try:
                    said = json.loads(box.read(info))
                    people = {int(k): str(v["name"]) for k, v in said.items() if isinstance(v, dict) and v.get("name")}
                except Exception:
                    raise ValueError("players.json in the ZIP can't be read.") from None
        if not chosen:
            raise ValueError("No pictures were found. Each one must be called p and the player's ID, like p1340.webp.")
        if len(chosen) > MOST:
            raise ValueError(f"The ZIP has {len(chosen)} pictures. The most is {MOST}.")
        found = {}
        for pid, info in chosen.items():
            with box.open(info) as file:
                # Read, not trusted: a ZIP can lie about how large a file is.
                found[pid] = (info.filename, file.read(MOST_BYTES + 1))
        return found, people


def save(session, name, stream, *, by=None):
    """Keep an upload. Returns ``dict(saved, same, refused=[words])``; the caller commits."""
    from models import Player, StoredAsset as A
    files, people = _files(name or "", stream)
    players = {}
    for i in range(0, len(files), 400):
        players.update(session.query(Player.id, Player.name).filter(Player.id.in_(list(files)[i:i + 400])).all())
    out = dict(saved=0, same=0, refused=[])
    for pid, (path, data) in files.items():
        who = people.get(pid)
        if len(data) > MOST_BYTES:
            out["refused"].append(f"{path}: larger than {MOST_BYTES // 1024 // 1024} MB")
            continue
        target = pid if pid in players and (who is None or plain(players[pid]) == plain(who)) else None
        if target is None and who:
            # The ids of another database: go by the name, when only one player has it.
            same = [p for p, in session.query(Player.id).filter(Player.name.ilike(who)).limit(2)]
            target = same[0] if len(same) == 1 else None
        if target is None:
            out["refused"].append(f"{who or path}: no such player here" if pid not in players else f"{who}: player {pid} is {players[pid]} here")
            continue
        try:
            data = _picture(data)
        except ValueError as no:
            out["refused"].append(f"{players.get(target) or who}: the picture {no}")
            continue
        key, digest = f"{PREFIX}{target}.webp", hashlib.sha256(data).hexdigest()
        row = session.query(A).filter(A.key == key).first()
        if row is not None and row.sha256 == digest:
            out["same"] += 1
            continue
        if row is None:
            row = A(key=key)
            session.add(row)
        row.filename, row.content_type, row.data = f"{target}.webp", KIND, data
        row.byte_size, row.sha256, row.updated_by = len(data), digest, str(by or "")[:100] or None
        session.flush()
        out["saved"] += 1
    return out


def remove(session, player_id=None):
    """Forget one picture, or all of them. Returns how many; the caller commits."""
    from models import StoredAsset as A
    keys = A.key == f"{PREFIX}{int(player_id)}.webp" if player_id else A.key.like(PREFIX + "%.webp")
    return session.query(A).filter(keys).delete(synchronize_session=False)


def set_credit(session, text):
    """The line under every picture with a drawn head. Empty: no line."""
    from models import StoredAsset as A
    text = " ".join(str(text or "").split())[:80]
    row = session.query(A).filter(A.key == CREDIT_KEY).first()
    if row is None:
        row = A(key=CREDIT_KEY, filename="credit.txt", content_type="text/plain")
        session.add(row)
    # One space stands for "no line": an empty file counts as none at all.
    row.data = (text or " ").encode("utf-8")
    row.byte_size, row.sha256 = len(row.data), hashlib.sha256(row.data).hexdigest()
    return text
