"""Pictures that team owners choose for their own players.

An owner sends a picture in Stats HQ, sees it on a card and presses Use it. An
admin then says yes or no, in the main bot or on the website; until that moment
the cards stay as they are. A drawn head gets the team's jersey. A photo is
shown just as it was sent: no jersey is ever put on a real photo.

Every change is one transaction of its own, so two people pressing at the same
moment can't both decide.
"""
import hashlib
import io
import logging
from datetime import datetime, timedelta
from types import SimpleNamespace

from PIL import Image

from services.team_sheet import Refused, _still_theirs

logger = logging.getLogger(__name__)

DRAFT, WAITING, LIVE, REFUSED, ENDED = "draft", "waiting", "live", "refused", "ended"
DRAWING, PHOTO = "drawing", "photo"
KINDS = {DRAWING: "Drawing", PHOTO: "Photo"}
MOST_BYTES, MOST_SIDE, LEAST_SIDE, MOST_PIXELS, KEPT_SIDE = 8 * 1024 * 1024, 4500, 200, 14_000_000, 1000
A_DAY, OLD_DRAFT = 25, timedelta(days=1)       # pictures one person may send to the admins in a day
#: What an admin can answer with one press.
REASONS = {
    "photo": ("A real photo", "It is a real photo, but it was sent as a drawing. Send it again and choose Photo."),
    "who": ("Wrong player", "It doesn't show this player."),
    "cut": ("Bad cut-out", "The background isn't removed cleanly."),
    "small": ("Not sharp", "The picture isn't sharp enough. Send a larger one."),
    "own": ("Not allowed to use", "It looks like a picture you may not use."),
    "bad": ("Not suitable", "The picture isn't suitable for the channel."),
}
HOW = ("Remove the background first, for example with remove.bg or photoroom.com, and save it as a PNG. "
       "Then send it as a File: a normal photo loses its clear background in Telegram.")


# ── The picture itself ───────────────────────────────────────────────

def read(data):
    """The WebP to keep, cropped to what is drawn. ``Refused`` says in words what is wrong."""
    if len(data) > MOST_BYTES:
        raise Refused(f"The file is too large. The most is {MOST_BYTES // 1024 // 1024} MB.")
    try:
        with Image.open(io.BytesIO(data)) as art:
            kind, (wide, tall) = art.format, art.size
            if kind not in ("PNG", "WEBP"):
                raise Refused(f"That is not a PNG picture. {HOW}")
            if min(wide, tall) < LEAST_SIDE:
                raise Refused(f"The picture is only {wide}×{tall}. Each side must be at least {LEAST_SIDE}.")
            if max(wide, tall) > MOST_SIDE or wide * tall > MOST_PIXELS:
                raise Refused(f"The picture is {wide}×{tall}. That is too large; make it about 1000 pixels high.")
            art = art.convert("RGBA")
    except Refused:
        raise
    except Exception:
        raise Refused("That picture can't be opened. Send it again as a PNG file.") from None
    solid = art.getchannel("A").point(lambda v: 255 if v > 24 else 0)
    share, box = solid.histogram()[255] / (wide * tall), solid.getbbox()
    corners = [solid.getpixel(at) for at in ((1, 1), (wide - 2, 1))]
    if share > .93 or any(corners):
        raise Refused(f"The picture has no clear background. {HOW}")
    if not box or min(box[2] - box[0], box[3] - box[1]) < LEAST_SIDE // 2:
        raise Refused("The player is too small in the picture. Crop it closer and send it again.")
    if not .4 < (box[3] - box[1]) / (box[2] - box[0]) < 3.2:
        raise Refused("The picture is too long or too wide. Send the head, or the player down to the waist.")
    art = art.crop(box)
    art.thumbnail((KEPT_SIDE, KEPT_SIDE), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    art.save(out, "WEBP", quality=92, method=4)
    return out.getvalue()


def dressed(data, kind, who, number=None, close=False):
    """As a card shows it: a drawing in the jersey of ``who``, a photo as it is."""
    from services.s7 import kit
    with Image.open(io.BytesIO(data)) as art:
        art = art.convert("RGBA")
    if kind == DRAWING:
        at = kit.measure_any(art)
        made = kit.wear(who, art.crop((0, 0, art.width, max(1, round(at[2])))), number, at=at)      # shoulders and an old shirt go
        return made.crop(kit.CLOSE) if close else made
    if close and art.height > art.width:       # the head is at the top
        return art.crop((0, 0, art.width, art.width))
    return art


# ── Reading ──────────────────────────────────────────────────────────

_there = set()


def _ready(session):
    """The main bot makes the table; another service may start before that."""
    from sqlalchemy import inspect
    where = str(session.get_bind().url)
    if where not in _there and inspect(session.connection()).has_table("team_player_pictures"):
        _there.add(where)
    return where in _there


def on_cards(session):
    """``{(tournament id, plain team name): {player id and plain name: picture}}`` of what is live."""
    from models import TeamPlayerPicture as P, TournamentTeam as T
    from services.player_art import plain
    if not _ready(session):
        return {}
    out = {}
    for tid, team, id, player_id, name, kind, digest in (session.query(T.tournament_id, T.name, P.id, P.player_id, P.player_name, P.kind, P.digest)
                                                         .join(P, P.challenge_team_id == T.challenge_team_id).filter(P.status == LIVE).order_by(P.id)):
        kept, mine = out.setdefault((tid, plain(team)), {}), SimpleNamespace(id=id, kind=kind, digest=digest)
        kept[plain(name)] = mine
        if player_id:
            kept[player_id] = mine
    return out


def stored(session, picture_id):
    from models import TeamPlayerPicture as P
    return session.query(P.data).filter(P.id == picture_id).scalar()


def states(session, side_id, squad):
    """``{squad row: "live" or "waiting"}`` for the owner's page."""
    from models import TeamPlayerPicture as P
    if not _ready(session):
        return {}
    out = {}
    for roster_id, status in session.query(P.roster_id, P.status).filter(P.challenge_team_id == side_id, P.status.in_((LIVE, WAITING))):
        if status == WAITING or roster_id not in out:
            out[roster_id] = status
    return out


def listed(session, status, tournament_id=None, *, untold=False, unasked=False):
    """Pictures of one status, oldest first, without their bytes."""
    from models import TeamPlayerPicture as P, TournamentTeam as T
    if not _ready(session):
        return []
    found = (session.query(P.id, P.tournament_id, P.roster_id, P.player_name, P.kind, P.status, P.sent_by, P.sent_name, P.reason, P.sent_at, T.name.label("team"))
             .outerjoin(T, T.id == P.tournament_team_id).filter(P.status == status))
    if tournament_id:
        found = found.filter(P.tournament_id == tournament_id)
    if untold:
        found = found.filter(P.told_at.is_(None))
    if unasked:
        found = found.filter(P.asked_at.is_(None))
    return found.order_by(P.id).all()


def preview(session, picture_id, kind=None):
    """The picture on a card, as JPEG bytes. ``kind``: as if it were that kind."""
    from models import ChallengePlayer, TeamPlayerPicture as P, Tournament, TournamentTeam
    from services.s7 import brand, players
    from services import shirts
    row = session.get(P, picture_id)
    if row is None or not row.data:
        return None
    tour, team, man = session.get(Tournament, row.tournament_id), session.get(TournamentTeam, row.tournament_team_id), session.get(ChallengePlayer, row.roster_id)
    if tour is None or team is None or man is None:
        return None
    who = brand.franchise(team.name)
    if who is None:
        return None
    face = dressed(row.data, kind or row.kind, who, shirts.number(session, tour.id, who.name, man.source_player_id, man.name))
    made = players.card(session, tour, team, man, "preview", face=face)
    return made and made[0]


# ── What an owner does ───────────────────────────────────────────────

def _table():
    from models import TeamPlayerPicture
    return TeamPlayerPicture.__table__


def _begin():
    import database
    return database.engine.begin()


def _man(session, tour, team, roster_id):
    from services.s7 import brand, link
    from services.team_captain import _squad
    if tour.status == "completed":
        raise Refused("This tournament is over.")
    if not link.enabled(tour) or not brand.franchise(team.name):
        raise Refused("Own pictures work only for the teams of a tournament with the Season 7 graphics.")
    if not _ready(session):
        raise Refused("Pictures can't be sent yet. Try again after the main bot was updated.")
    man = next((p for p in _squad(session, tour, team)[1] if str(p.id) == str(roster_id)), None)
    if man is None:
        raise Refused("That player is not in your squad.")
    return man


def start(session, tour, team, roster_id, data, *, by, name=None, kind=None):
    """Keep a picture as this person's draft; nobody else sees it. Returns its id."""
    man, kept, t = _man(session, tour, team, roster_id), read(data), _table()
    if kind is not None and kind not in KINDS:
        raise Refused("Choose Drawing or Photo.")
    now = datetime.utcnow()
    with _begin() as db:
        _still_theirs(db, team.id, by)
        db.execute(t.delete().where((t.c.status == DRAFT) & ((t.c.sent_by == by) | (t.c.created_at < now - OLD_DRAFT))))
        return db.execute(t.insert().values(
            challenge_team_id=team.challenge_team_id, tournament_id=tour.id, tournament_team_id=team.id, roster_id=man.id, player_id=man.source_player_id,
            player_name=man.name[:120], kind=kind, status=DRAFT, data=kept, digest=hashlib.sha256(kept).hexdigest(), sent_by=by, sent_name=(name or "")[:80] or None,
            created_at=now)).inserted_primary_key[0]


def turn(picture_id, kind, *, by):
    """Say whether the draft is a drawing or a photo."""
    t = _table()
    if kind not in KINDS:
        raise Refused("Choose Drawing or Photo.")
    with _begin() as db:
        if not db.execute(t.update().where((t.c.id == picture_id) & (t.c.status == DRAFT) & (t.c.sent_by == by)).values(kind=kind)).rowcount:
            raise Refused("That picture isn't here any more. Send it again.")


def cancel(picture_id, *, by):
    t = _table()
    with _begin() as db:
        return bool(db.execute(t.delete().where((t.c.id == picture_id) & (t.c.status == DRAFT) & (t.c.sent_by == by))).rowcount)


def _same(t, row):
    return (t.c.challenge_team_id == row.challenge_team_id) & (t.c.roster_id == row.roster_id)


def send(picture_id, *, by):
    """The draft goes to the admins, in place of one still waiting for the same player. Returns the player's name."""
    from sqlalchemy import func, select
    t, now = _table(), datetime.utcnow()
    with _begin() as db:
        row = db.execute(t.select().where((t.c.id == picture_id) & (t.c.sent_by == by)).with_for_update()).first()
        if row is None or row.status not in (DRAFT, WAITING):
            raise Refused("That picture isn't here any more. Send it again.")
        if row.status == WAITING:
            return row.player_name
        if row.kind not in KINDS:
            raise Refused("Choose Drawing or Photo first.")
        _still_theirs(db, row.tournament_team_id, by)
        if db.execute(select(func.count()).select_from(t).where((t.c.sent_by == by) & (t.c.sent_at > now - timedelta(days=1)))).scalar() >= A_DAY:
            raise Refused(f"You sent {A_DAY} pictures today. Send the next ones tomorrow.")
        db.execute(t.update().where(_same(t, row) & (t.c.status == WAITING)).values(status=ENDED, data=None))
        db.execute(t.update().where(t.c.id == row.id).values(status=WAITING, sent_at=now))
        return row.player_name


def take_off(session, tour, team, roster_id, *, by=None):
    """Back to the usual picture, at once. Returns the player's name."""
    from services import player_art
    man, t = _man(session, tour, team, roster_id), _table()
    with _begin() as db:
        _still_theirs(db, team.id, by)
        gone = db.execute(t.update().where((t.c.challenge_team_id == team.challenge_team_id) & (t.c.roster_id == man.id) & t.c.status.in_((WAITING, LIVE)))
                          .values(status=ENDED, data=None)).rowcount
    player_art.forget()
    if not gone:
        raise Refused(f"{man.name} has no picture of your own.")
    return man.name


# ── What an admin does ───────────────────────────────────────────────

def decide(picture_id, yes, *, by, kind=None, reason=None, tournament_id=None):
    """Yes puts the picture on the cards, no gives the owner ``reason``. Returns the row as it was, or None when it was decided already."""
    from services import player_art
    t, now = _table(), datetime.utcnow()
    with _begin() as db:
        row = db.execute(t.select().where(t.c.id == picture_id).with_for_update()).first()
        if row is None or tournament_id and row.tournament_id != tournament_id:
            return None
        said = dict(status=LIVE, kind=kind if kind in KINDS else row.kind) if yes else dict(status=REFUSED, reason=" ".join((reason or "").split())[:300] or None, data=None)
        if not db.execute(t.update().where((t.c.id == row.id) & (t.c.status == WAITING)).values(decided_at=now, decided_by=str(by)[:80], **said)).rowcount:
            return None
        if yes:
            db.execute(t.update().where(_same(t, row) & (t.c.status == LIVE) & (t.c.id != row.id)).values(status=ENDED, data=None))
    player_art.forget()
    return row


def end(picture_id, tournament_id):
    """An admin takes a live picture off the cards."""
    from services import player_art
    t = _table()
    with _begin() as db:
        done = db.execute(t.update().where((t.c.id == picture_id) & (t.c.tournament_id == tournament_id) & (t.c.status == LIVE)).values(status=ENDED, data=None)).rowcount
    player_art.forget()
    return bool(done)


def mark(picture_id, what):
    """``what``: asked (the admins have it) or told (the owner knows)."""
    t = _table()
    with _begin() as db:
        db.execute(t.update().where(t.c.id == picture_id).values(**{f"{what}_at": datetime.utcnow()}))
