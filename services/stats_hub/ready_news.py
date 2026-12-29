"""Match Ready in private: before the day's matches, and once more to a team that still misses something.

The first message goes to every team with a match on the open day, in the
morning in India: its matches, a few words on each opponent, and the checklist.
The last one, six hours before the day closes, goes only where something is
still missing and a match is still to be played. ``match_ready.times`` has the
hours; who wants messages, and that none goes out twice, is as in ``owner_news``.
"""
import asyncio
from datetime import datetime
from html import escape
import logging
import time

from services import match_ready as R
from services.stats_hub import club, owner_news as N

logger = logging.getLogger(__name__)
EVERY = 60              # seconds between looks
AGAIN, SOON = 300, 60   # when to check a day again: people press Start, players get injured
SHOWN = 6               # matches named one by one
COMMANDS = {"xi": "/teamsheet", "captain": "/skipper", "ground": "/ground", "coaches": "/coaches"}
WHERE = {"home": "🏠 home", "away": "✈️ away", None: "neutral ground"}


# ── What it says ─────────────────────────────────────────────────────

def opponent_lines(game):
    """One or two short lines from ``match_ready.scouting``."""
    seen, out = game.get("scout"), []
    if not seen:
        return out
    if seen["form"]:
        out.append(f"Last {len(seen['form'])}, newest first: {' '.join(seen['form'])}" if len(seen["form"]) > 1 else f"Last match: {seen['form'][0]}")
    if seen.get("rival"):
        out.insert(0, f"🔥 Rivalry match. {seen['rival']}")
    if seen.get("against"):
        out += [f"Watch out for {who}" for who in seen["against"]]
    elif seen["man"]:
        out.append(f"Watch out for {seen['man']}")
    if game["pitch"] or seen["pitches"]:
        out.append(f"Pitch: {game['pitch']}" if game["pitch"] else f"Pitch: {' or '.join(filter(None, [', '.join(seen['pitches'][:-1]), seen['pitches'][-1]]))}")
    return out


def game_line(game):
    return f"v {game['vs']} · {WHERE[game['at']]}" + (f" · {game['venue']}" if game["venue"] else "")


def item_line(item):
    """``(mark, words)`` without markup."""
    if item["ok"]:
        return "✅", item["name"]
    if item["ok"] is None:
        return "▫️", item["name"]
    return "❌", f"{item['name']}: {item['words']}" if item["words"] else item["name"]


def _asks(items):
    out = []
    for item in items:
        mark, words = item_line(item)
        out.append(f"{mark} {escape(words)}" + (f" {COMMANDS[item['go']]}" if item["ok"] is False else ""))
    return out


def letter(tour, team, board, day, stage, now):
    from services.tournament_watch import fmt_left
    from utils.tournament_time import format_ist
    head = [f"🏏 <b>{escape(team.name)}</b> · {escape(tour.name)}"]
    if stage == "last":
        lack, many = R.missing(board), len(board["games"])
        return "\n\n".join(["\n".join([*head, f"⏰ <b>Day {day.day_no} ends in {fmt_left(day.closes_at - now)}</b> and you still have {'a match' if many == 1 else f'{many} matches'} to play."]),
                            "\n".join([f"<b>Still missing: {len(lack)}</b>", *_asks(lack)])])
    parts = ["\n".join([*head, f"📅 <b>Day {day.day_no}</b>, until {format_ist(day.closes_at)}"])]
    for game in board["games"][:SHOWN]:
        parts.append("\n".join([f"<b>{escape(game_line(game))}</b>", *map(escape, opponent_lines(game))]))
    if len(board["games"]) > SHOWN:
        parts.append(f"And {len(board['games']) - SHOWN} more.")
    parts.append("✅ <b>You are Match Ready.</b> Good luck!" if board["ready"] else
                 "\n".join([f"<b>Match Ready: {board['done']} of {board['of']}</b>", *_asks(board["items"])]))
    return "\n\n".join(parts)


# ── Sending ──────────────────────────────────────────────────────────

def key(day, stage, team_id):
    """One message a day and team. A calendar planned again has other opening times, and so new messages."""
    return f"ready:{day.day_no}:{day.opens_at:%y%m%d%H}:{stage}:{team_id}"


def due(session, now=None):
    """``{tournament id: (day number, stage)}`` with a message to send now."""
    from models import Tournament
    from services import match_days
    now, out = now or datetime.utcnow(), {}
    for tour in session.query(Tournament).filter_by(status="active"):
        if not match_days.enabled(tour):
            continue
        day = match_days.current(match_days.days(session, tour), now)
        stage = R.stage(day, now) if day is not None else None
        if stage:
            out[tour.id] = (day.day_no, stage)
    return out


class ReadyDesk(N.Letters):
    """Looks at the clock instead of at finished matches."""

    def __init__(self, clock=time.monotonic, now=datetime.utcnow):
        super().__init__(clock)
        self.now, self.next = now, {}

    def _due(self):
        from database import get_session
        session = get_session()
        try:
            return due(session, self.now())
        finally:
            session.rollback()
            session.close()

    async def look(self, context):
        """The job. Never raises: the next look tries again."""
        try:
            found, choices = await asyncio.to_thread(self._due), await asyncio.to_thread(N._choices)
        except Exception as exc:
            logger.warning("The match days could not be looked up (%s).", type(exc).__name__)
            return
        if choices != self.choices:         # someone pressed Start or switched messages on
            self.choices = choices
            self.next.clear()
        self.next = {k: at for k, at in self.next.items() if found.get(k[0]) == k[1:]}
        for tid, when in found.items():
            if self.clock() < self.next.get((tid, *when), 0):
                continue
            try:
                fine = await self.post(context, tid)
            except Exception:
                logger.exception("the Match Ready messages failed for tournament %s", tid)
                fine = False
            self.next[(tid, *when)] = self.clock() + (AGAIN if fine else SOON)

    def _todo(self, tournament_id):
        def view(session, tour):
            from models import TournamentTeam
            from services import match_days
            from services.stats_hub import after_match as A
            now = self.now()
            day = match_days.current(match_days.days(session, tour), now) if match_days.enabled(tour) and tour.status == "active" else None
            stage = R.stage(day, now) if day is not None else None
            if not stage or not N.tournament_on(tour.id):
                return []
            out, posted = [], {}
            for team in session.query(TournamentTeam).filter_by(tournament_id=tour.id).order_by(TournamentTeam.id):
                mark, who = key(day, stage, team.id), []
                for person in club.people(team):
                    if person not in posted:
                        posted[person] = A._posted(N._engine(), tour.id, str(person)) if N.wants(person) == N.ON else None
                    if posted[person] is not None and mark not in posted[person]:
                        who.append(person)
                if not who:
                    continue
                board = R.board(session, tour, team, now, scout=stage == "first")
                if board is None or board["day"] != day.day_no or stage == "last" and board["ready"]:
                    continue
                words = letter(tour, team, board, day, stage, now)
                out += [(person, (mark,), words, f"/t/{tour.id}/club/{team.id}", team.id) for person in who]
            return out
        return self._open(tournament_id, view) or []
