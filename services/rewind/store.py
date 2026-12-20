"""Rewind admission, recovery and scoring. One short transaction per interaction."""
import json
from datetime import datetime, timezone

from sqlalchemy import case, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError

from database import get_session
from models import Match, Player, User
from models_rewind import RewindEntry as Entry, RewindGame as Game, RewindNote as Note
from services import match_outcome
from services.rewind import game as G
from services.rewind.game import RuleError

IDLE_SECONDS = 90
STALE = "That turn has already changed. Reopen /rewind to see the saved score."


def run(fn, *args, **kwargs):
    """Call on a worker thread. Never publish a result before commit succeeds."""
    try:
        with get_session() as db, db.begin():
            return fn(db, *args, **kwargs)
    except (StaleDataError, IntegrityError) as exc:
        raise RuleError(STALE) from exc


def _name(row):
    name = ("@" + row.username) if row.username else row.first_name or row.team_name or "Captain"
    return " ".join(name.split())[:40] or "Captain"


def player(db, tg):
    row = db.execute(select(User.id, User.telegram_id, User.username, User.first_name,
                            User.team_name).where(
        User.telegram_id == tg, User.is_banned.is_(False))).first()
    if not row or tg <= 0:
        raise RuleError("Use /debut to register before playing Rewind.")
    return {"tg": tg, "uid": row.id, "name": _name(row)}


def rival(db, uid, now):
    """Most completed human meetings in 2026, breaking ties by recency."""
    start = datetime(2026, 1, 1, tzinfo=G.IST).astimezone(timezone.utc).replace(tzinfo=None)
    stop = min(G.END, now).astimezone(timezone.utc).replace(tzinfo=None)
    other = case((Match.user1_id == uid, Match.user2_id), else_=Match.user1_id)
    non_human = [k for k, v in match_outcome.MATCH_TYPE_FAMILY.items() if v != "pvp"]
    meetings = (select(other.label("uid"), func.count().label("played"),
                       func.max(Match.completed_at).label("latest"))
                .where(or_(Match.user1_id == uid, Match.user2_id == uid),
                       Match.status == "completed", Match.completed_at >= start,
                       Match.completed_at < stop, Match.user1_id != Match.user2_id,
                       match_outcome.end_reason_filter(Match, match_outcome.END_COMPLETED),
                       or_(Match.match_type.is_(None), Match.match_type.notin_(non_human)),
                       or_(Match.margin_type.is_(None), Match.margin_type != "forfeit"),
                       # 3TC is pvp (so MATCH_TYPE_FAMILY keeps it out of
                       # ``non_human``) but it is not a MEETING: ``other``
                       # reads user2_id as the opponent, which in a
                       # three-captain match is simply the second captain, and
                       # the third is invisible. Counting it would inflate a
                       # rivalry those two never played.
                       match_outcome.two_sided_only(Match))
                .group_by(other).subquery())
    row = db.execute(select(User.telegram_id, User.username, User.first_name, User.team_name,
                            meetings.c.played).join(meetings, meetings.c.uid == User.id)
                     .where(User.telegram_id > 0, User.is_banned.is_(False))
                     .order_by(meetings.c.played.desc(), meetings.c.latest.desc(), User.id)
                     .limit(1)).first()
    if row:
        return dict(tg=row.telegram_id, name=_name(row), played=row.played)


def _draw(db, day, tg):
    q = select(Player.id, Player.parent_player_id, Player.name, Player.version,
               Player.rating, Player.category, Player.bat_hand, Player.bowl_hand,
               Player.bat_rating, Player.bowl_rating, Player.bowl_style).where(
        Player.is_active.is_(True), Player.is_career.is_(False), Player.rating > 0)
    if day == 2:
        q = q.where(Player.rating >= G.MIN_OVR)
    cards = [dict(p._mapping, base_id=p.parent_player_id or p.id,
                  pid=p.id, roster_id=p.id, player_id=p.id)
             for p in db.execute(q.order_by(Player.id))]
    return G.draw(day, cards, f"rewind26-{day}-{tg}")


def _record(db, tg, day):
    return db.scalar(select(Game).join(Entry).where(Entry.tg == tg, Entry.day == day))


def _snapshot(row, g, *, newly_revealed=False):
    return dict(id=row.id, revision=row.revision, chat=row.chat_id, status=row.status,
                day=row.day, game=g, newly_revealed=newly_revealed)


def _accessible(row, g, tg, chat):
    # A solo score can be resumed privately even after losing group access.
    return (row.chat_id == chat or
            (chat == tg == g["players"][0]["tg"] and not g["players"][1]["tg"]))


def resume(db, tg, chat, day):
    row = _record(db, tg, day)
    if row is None:
        return None
    g = json.loads(row.state_json)
    if row.status != "done" and not _accessible(row, g, tg, chat):
        raise RuleError(f"Open /rewind {day} in the original chat to continue.")
    return _snapshot(row, g)


def _begin(db, day, players, now):
    if day == 10:
        first = _record(db, players[0]["tg"], 1)
        if not first or first.status != "done":
            raise RuleError("Finish Day 1 first to set your target.")
        past = json.loads(first.state_json)
        return G.new_game(day, players, None, now, past)
    return G.new_game(day, players, _draw(db, day, players[0]["tg"]), now)


def _admit(db, p):
    from services.hitfest_lock import active_battle_for_user
    if active_battle_for_user(db, p["uid"]):
        raise RuleError("Finish your live HitFest battle first.")


def start(db, tg, chat, day, invite, now):
    G.check_day(day, now)
    p = player(db, tg)
    existing = resume(db, tg, chat, day)
    if existing:
        return existing
    _admit(db, p)
    if invite and (day not in G.SHARED or chat >= 0):
        raise RuleError("Start a shared chapter in a group.")
    opponent = rival(db, p["uid"], now) if day == 7 else None
    if day == 7 and invite and not opponent:
        raise RuleError("No 2026 rival yet. You can play against CMU AI.")
    stamp = int(now.timestamp())
    players = [p, G.AI]
    if invite:
        if opponent and db.get(Entry, (opponent["tg"], day)):
            raise RuleError("Your rival already has a Day 7 game. Choose CMU AI.")
        g = dict(players=players, invite=opponent, day=day)
    else:
        g = _begin(db, day, players, stamp)
    row = Game(day=day, chat_id=chat, status="waiting" if invite else "live",
               changed_at=stamp, state_json=json.dumps(g))
    db.add(row)
    db.flush()
    db.add(Entry(tg=tg, day=day, game_id=row.id, name=p["name"]))
    db.flush()
    return _snapshot(row, g)


def _accept(db, row, g, tg, action, stamp):
    host = g["players"][0]
    if action == "ai":
        if tg != host["tg"]:
            raise RuleError("Only the host can choose the AI substitute.")
        guest = G.AI
    elif action == "join":
        if tg == host["tg"]:
            raise RuleError("Another captain must join your game.")
        if g["invite"] and g["invite"]["tg"] != tg:
            raise RuleError("This invitation is for the named rival.")
        if db.get(Entry, (tg, row.day)):
            raise RuleError("You already have a game for this chapter. Use /rewind.")
        guest = player(db, tg)
        _admit(db, guest)
        db.add(Entry(tg=tg, day=row.day, game_id=row.id, name=guest["name"]))
    else:
        raise RuleError(STALE)
    row.status = "live"
    return _begin(db, row.day, [host, guest], stamp)


def act(db, tg, chat, game_id, revision, action, now):
    row = db.get(Game, game_id)
    if row is None or row.revision != revision or row.status == "done":
        raise RuleError(STALE)
    G.check_day(row.day, now)
    g = json.loads(row.state_json)
    if not _accessible(row, g, tg, chat):
        raise RuleError("Use the original chat to play this turn.")
    stamp = int(now.timestamp())
    before = row.status == "live" and G.reveal(g)
    if row.status == "waiting":
        g = _accept(db, row, g, tg, action, stamp)
    else:
        active = g["players"][G.turn(g)[0]]["tg"]
        if tg not in {p["tg"] for p in g["players"]} or tg <= 0:
            raise RuleError("You are not in this match. Open /rewind.")
        if action == "cover":
            if tg == active or stamp - row.changed_at < IDLE_SECONDS:
                raise RuleError("The other captain has 90 seconds to play first.")
            # A waiting captain may request ONE AI choice for the missing side.
            G.play(g, None)
        elif tg == active and action:
            G.play(g, action)
        else:
            raise RuleError("Wait for your turn.")
    if g["finished"]:
        row.status = "done"
        for index, p in enumerate(g["players"]):
            if p["tg"]:
                entry = db.get(Entry, (p["tg"], row.day))
                if not entry or entry.game_id != row.id or entry.outcome:
                    raise RuleError(STALE)
                for key, value in G.result(g, index).items():
                    setattr(entry, key, value)
    row.state_json = json.dumps(g)
    row.changed_at = stamp
    # The version check and all entries commit together, including both players.
    db.flush()
    return _snapshot(row, g, newly_revealed=not before and G.reveal(g))


def note(db, tg, chat, message, now):
    if chat != tg or tg <= 0:
        raise RuleError("Open the bot privately and use /rewind note there.")
    final = _record(db, tg, 10)
    if message:
        G.check_day(1, now)
        opening = db.get(Entry, (tg, 1))
        if not opening or not opening.outcome:
            raise RuleError("Complete Day 1 before sealing a message.")
        if final:
            raise RuleError("The time capsule closed when your final started.")
        if len(message) > 180:
            raise RuleError("Keep your message within 180 characters.")
        if db.get(Note, tg):
            raise RuleError("Your message is already sealed.")
        db.add(Note(tg=tg, message=message))
        return "💌 Sealed. Look in this private chat before your last over."
    if final and G.reveal(json.loads(final.state_json)):
        saved = db.get(Note, tg)
        if saved:
            return f"💌 A message from your past self\n\n{saved.message}"
        return "You did not leave a message on Day 1."
    if db.scalar(select(Note.tg).where(Note.tg == tg)):
        return "🔒 Your message is sealed until the last over."
    return "After Day 1, leave yourself one private line. Send /rewind note followed by your message (up to 180 characters)."
