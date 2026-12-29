"""The match-day card, posted when both captains have chosen their teams.

Where the two stand in the table, their last five results and what happened when
they met before. A playoff names its stage; the final has a drawing of its own.
"""

import asyncio
import html
import io
import logging

from services.s7 import brand as B, flat as F, link
from services.s7.season import ordinal

logger = logging.getLogger(__name__)
FORM = 5
PATIENCE = 4            # seconds
W, ROW = F.W, 142
LEFT, RIGHT = 268, W - 268          # the middle of each side's figures


# ── Drawing ──────────────────────────────────────────────────────────

def _head(image, a, b, tall, slip):
    """Both sides in their own ice, the night between them for the middle."""
    inner = 484
    B.shape(image, [(0, 0), (inner, 0), (inner - slip, tall), (0, tall)], B.coat(a, inner, tall, 51))
    B.shape(image, [(W - inner + slip, 0), (W, 0), (W, tall), (W - inner, tall)], B.coat(b, inner, tall, 53, turn=-1))
    plate = 134
    part = slip * plate / tall
    B.shape(image, [(0, tall - plate), (inner - slip + part, tall - plate), (inner - slip, tall), (0, tall)], B.NAVY, 226)
    B.shape(image, [(W - inner + part, tall - plate), (W, tall - plate), (W, tall), (W - inner, tall)], B.NAVY, 226)
    B.bar(image, inner - slip, 0, inner - slip + 10, tall, B.WHITE, slip=slip)
    B.bar(image, W - inner - 10, 0, W - inner, tall, B.WHITE, slip=slip)
    B.crest(image, a, (22, 24, inner - slip - 4, tall - plate - 14))
    B.crest(image, b, (W - inner + slip + 4, 24, W - 22, tall - plate - 14))
    for who, x, anchor in ((a, 26, "l"), (b, W - 26, "r")):
        town, name = who.lines
        if town:
            B.lean(image, x + (11 if anchor == "l" else 0), tall - 81, town, "name", 42, B.STRIP, anchor=anchor, width=inner - slip - 38)
        B.lean(image, x, tall - 24, name, "figure", 66, B.WHITE, anchor=anchor, width=inner - slip - 38, floor=.4)


def _row(image, y, a, b, words, under=""):
    """A leaning plate: each side's figure at its end, what they are in the middle."""
    B.bar(image, F.EDGE - 4, y + 5, W - 46, y + ROW - 5, F.PLATE, slip=30)
    B.bar(image, F.EDGE - 4, y + 5, F.EDGE + 10, y + ROW - 5, B.bright(a.colour, 90), slip=30)
    B.bar(image, W - 60, y + 5, W - 46, y + ROW - 5, B.bright(b.colour, 90), slip=30)
    B.bar(image, W / 2 - 154, y + 5, W / 2 + 124, y + ROW - 5, B.FROST, slip=30)
    B.lean(image, W / 2, y + (72 if under else 87), words, "figure", 44, B.NAVY, anchor="m", width=236)
    if under:
        B.lean(image, W / 2 - 8, y + 112, under, "name", 32, B.BLUE, anchor="m", width=230)
    return y + ROW


def _table(image, y, a, b, rows):
    """Two league positions with their figures."""
    for x, row in ((LEFT, rows[0]), (RIGHT, rows[1])):
        if not row:
            B.lean(image, x, y + 88, "–", "figure", 60, B.DIM, anchor="m")
            continue
        number, tail = row["place"][:-2], row["place"][-2:]
        at = x - (B.font("figure", 92).getlength(number) + B.font("figure", 42).getlength(tail) + 8) / 2
        at += B.lean(image, at, y + 84, number, "figure", 92, B.WHITE) + 8
        B.lean(image, at + 6, y + 50, tail, "figure", 42, B.STRIP)
        B.write(image, x, y + 121, row["line"], "text", 29, B.SOFT, anchor="ms", width=404)


def _form(image, x, y, letters):
    """The last results as chips, the newest last."""
    if not letters:
        B.lean(image, x, y + 85, "FIRST MATCH", "name", 42, B.DIM, anchor="m")
        return
    step = 80
    at = x - step * len(letters) / 2 - 8
    for letter in letters:
        fill = {"W": B.GREEN, "L": B.RED}.get(letter, (150, 176, 214))
        B.bar(image, at, y + 33, at + step - 10, y + 109, B.NAVY, slip=16)
        B.bar(image, at + 4, y + 37, at + step - 14, y + 105, fill, slip=14)
        B.lean(image, at + step / 2 + 3, y + 90, letter, "figure", 54, B.NAVY, anchor="m")
        at += step


def _met(image, y, a, b, met):
    """Head to head: the wins of each; the longer bar is the side that wins more."""
    first, second, _ = met
    if not first + second:
        for x in (LEFT, RIGHT):
            B.snowflake(image, x, y + ROW / 2, 28, B.SKY)
        return
    for value, x, anchor, who, inner in ((first, 66, "l", a, 456), (second, W - 76, "r", b, W - 436)):
        used = B.lean(image, x, y + 104, str(value), "figure", 96, B.WHITE, anchor=anchor)
        start = x + used + 26 if anchor == "l" else x - used - 34
        long = abs(inner - start) * value / max(first, second)
        if value:
            x0, x1 = (start, start + long) if anchor == "l" else (start - long, start)
            B.bar(image, x0, y + 52, x1, y + 92, B.bright(who.colour, 90), slip=12)


def _spirit(image, y, view, a, b):
    """Morale and unity as two bars a side, full at 100."""
    for x0, who, figures in ((66, a, view["spirit"][0]), (W - 462, b, view["spirit"][1])):
        for at, label, value in ((y + 22, "MORALE", figures[0]), (y + 76, "UNITY", figures[1])):
            B.lean(image, x0 + 4, at + 36, label, "name", 32, B.STRIP, width=100)
            B.bar(image, x0 + 116, at + 8, x0 + 316, at + 40, B.NAVY, slip=10)
            B.bar(image, x0 + 116, at + 8, x0 + 126 + 1.9 * value, at + 40, B.bright(who.colour, 90), slip=10)
            B.lean(image, x0 + 384, at + 42, str(value), "figure", 44, B.WHITE, anchor="r")


def _rows(view):
    return 4 if view.get("spirit") else 3


def _body(image, y, view, a, b):
    first, second, level = view["met"]
    said = f"{level} UNDECIDED" if level else f"{first + second} PLAYED" if first + second else "FIRST MEETING"
    top, y = y, _row(image, y, a, b, "TABLE", "POSITION")
    _table(image, top, a, b, view["rows"])
    top, y = y, _row(image, y, a, b, "LAST FIVE", "NEWEST ON THE RIGHT")
    for x, letters in ((LEFT, view["form"][0]), (RIGHT, view["form"][1])):
        _form(image, x, top, letters)
    top, y = y, _row(image, y, a, b, "HEAD TO HEAD", said)
    _met(image, top, a, b, view["met"])
    if view.get("spirit"):
        top, y = y, _row(image, y, a, b, "TEAM SPIRIT", view["spirit_note"])
        _spirit(image, top, view, a, b)
    F.white(image, y + 8, 66, view["foot"])


def draw(view):
    if view["final"]:
        return draw_final(view)
    a, b = B.apart(view["a"], view["b"])
    tall = 470
    image = F.ground(tall + 10 + _rows(view) * ROW + 74)
    _head(image, a, b, tall, 96)
    middle = W / 2
    B.mark(image, middle + 38, 16, 92, anchor="m")
    B.lean(image, middle + 18, 178, view["title"][0], "figure", 62, B.WHITE, anchor="m", width=290)
    B.lean(image, middle + 10, 220, view["title"][1], "name", 40, B.STRIP, anchor="m", width=290)
    B.lean(image, middle - 14, 388, "V", "figure", 190, B.WHITE, anchor="m", texture=B.ice(200, 240, F.WHITE_ICE, cell=60, seed=4))
    B.row(image, middle - 36, 444, [(view["right"][0], "figure", 38, B.WHITE), (view["right"][1], "name", 36, B.STRIP)], anchor="m", slant=True)
    _body(image, tall + 6, view, a, b)
    return image


def draw_final(view):
    """The final: the cup between the last two sides."""
    a, b = B.apart(view["a"], view["b"])
    tall, bar = 590, 82
    image = F.ground(tall + bar + 10 + _rows(view) * ROW + 74)
    _head(image, a, b, tall, 96)
    middle = W / 2
    B.mark(image, middle + 40, 14, 86, anchor="m")
    B.lean(image, middle + 22, 218, "FINAL", "figure", 142, B.WHITE, anchor="m", width=330, texture=B.ice(330, 190, F.WHITE_ICE, cell=70, seed=4))
    F.cup(image, middle, 246, 324)
    B.strip(image, -40, tall, W + 40, tall + bar, "  ·  ".join(("ONE MATCH FOR THE CUP", *view["right"])), size=52)
    _body(image, tall + bar + 6, view, a, b)
    return image


# ── The figures ──────────────────────────────────────────────────────

def _place(session, tour, team):
    """Where a side stands, or None before the season's first result."""
    from services import tournament_service as TS
    from services.standings import nrr
    for group, rows in TS.standings_tables(session, tour):
        for at, row in enumerate(rows, 1):
            if row.id == team.id:
                if not any(r.played for r in rows):
                    return None
                where = f"{B.latin(group.name)}  ·  " if group is not None else ""
                return {"place": ordinal(at), "line": f"{where}{row.points} points  ·  {row.won} won, {row.lost} lost  ·  NRR {nrr(row):+.2f}"}
    return None


def meetings(session, a, b):
    """``(won by a, won by b, level)`` over every tournament these franchises met in."""
    from sqlalchemy import and_, or_
    from models import TournamentMatch as F, TournamentTeam as T
    def same(team):
        if not team.challenge_team_id:
            return {team.id}
        return {i for (i,) in session.query(T.id).filter(T.challenge_team_id == team.challenge_team_id)} | {team.id}
    ours, theirs = same(a), same(b)
    found = [0, 0, 0]
    for (winner,) in session.query(F.winner_team_id).filter(F.status == "completed", or_(
            and_(F.team1_id.in_(ours), F.team2_id.in_(theirs)), and_(F.team1_id.in_(theirs), F.team2_id.in_(ours)))):
        found[0 if winner in ours else 1 if winner in theirs else 2] += 1
    return tuple(found)


def view_of(session, tour, first, second, *, pitch=None, stadium=None, warmup=None):
    """The drawn values for two team names in ``tour``; None when either isn't in it."""
    from models import TournamentTeam
    from services import league_schedule_service as lss
    from services.bracket_image import STAGE_LABEL
    from services.cl_tournament_view import team_forms
    teams = {B._plain(t.name): t for t in session.query(TournamentTeam).filter_by(tournament_id=tour.id)}
    a, b = teams.get(B._plain(first)), teams.get(B._plain(second))
    if a is None or b is None or a is b:
        return None
    fixture = None if warmup else lss.fixture_for_pair(session, tour.id, a.name, b.name)
    stage = (fixture.stage if fixture is not None else None) or "league"
    playoff = stage not in ("league", "group")
    title = ("PLAYOFFS" if playoff else "RIVALRY" if fixture is not None and fixture.rivalry else "MATCH DAY", STAGE_LABEL.get(stage, stage).upper() if playoff else
             f"ROUND {fixture.round_no}" if fixture is not None and fixture.round_no else "LEAGUE STAGE")
    number = f"MATCH {fixture.match_no}" if fixture is not None and fixture.match_no else ""
    if warmup:
        title, number = ("WARM-UP", "COUNTS FOR NOTHING"), f"WARM-UP {warmup}"
    forms = team_forms(session, tour.id, FORM)
    where = [B.latin(tour.name), B.latin(stadium or (fixture.venue if fixture is not None else "")), f"{B.latin(pitch)} pitch" if pitch else ""]
    from services.tournament_dynamics import is_enabled
    spirit = ((a.morale, a.unity), (b.morale, b.unity)) if is_enabled(session, tour.id) else None
    # Oldest first, so the newest result is read last.
    return {"a": link.side(session, a.name, tournament_team_id=a.id, tournament_id=tour.id), "b": link.side(session, b.name, tournament_team_id=b.id, tournament_id=tour.id),
            "final": stage == "final", "title": title, "right": (number, f"{tour.overs or 20} OVERS"),
            "rows": (_place(session, tour, a), _place(session, tour, b)), "form": (forms.get(a.id, [])[::-1], forms.get(b.id, [])[::-1]),
            "spirit": spirit, "spirit_note": "DRESSING ROOM",
            "met": meetings(session, a, b), "foot": "  ·  ".join(filter(None, where))}


# ── Sending ──────────────────────────────────────────────────────────

def _made(draft):
    if not link.uses(draft.get("tournament_id"), read=True):
        return None
    from database import get_session
    from models import Tournament
    from services.tg_storage_service import local_assets_only
    session = get_session()
    try:
        tour = session.get(Tournament, int(draft["tournament_id"]))
        with local_assets_only():
            view = view_of(session, tour, draft.get("host_team"), draft.get("target_team"),
                           pitch=draft.get("pitch_type") or draft.get("pitch"), stadium=draft.get("stadium"), warmup=(draft.get("warmup") or {}).get("no"))
            return view and (B.jpeg(draw(view)), caption(view))
    finally:
        session.close()


def caption(view):
    safe = lambda text: html.escape(str(text))
    head = "🏆 <b>THE FINAL</b>" if view["final"] else f"❄️ <b>{safe(view['title'][1].title() if view['title'][0] == 'PLAYOFFS' else 'Warm-up match' if view['title'][0] == 'WARM-UP' else 'Rivalry match' if view['title'][0] == 'RIVALRY' else 'Match day')}</b>"
    return f"{head}\n<b>{safe(view['a'].name)}</b> v <b>{safe(view['b'].name)}</b>"


async def announce(bot, draft):
    """Post the card. Never raises."""
    from services.scorecard_delivery import send_photo_with_retry
    try:
        made = await asyncio.to_thread(_made, draft)
        if not made or draft.get("called_off"):
            return None
        sent = await send_photo_with_retry(bot, draft.get("chat_id"), lambda: io.BytesIO(made[0]), caption=made[1])
        if sent is not None:
            # Swept away with the setup when the match is called off, kept when it starts.
            draft["matchday_msg_id"] = sent.message_id
            if draft.get("called_off"):     # while it was on its way
                await bot.delete_message(draft.get("chat_id"), sent.message_id)
        return sent
    except Exception:
        logger.exception("S7 match-day card failed for %s v %s", draft.get("host_team"), draft.get("target_team"))
        return None


_running = set()


async def before_toss(context, draft):
    """Give the card a moment to arrive above the toss; the toss never waits longer."""
    if not draft.get("is_tournament") or not draft.get("tournament_id") or draft.get("standalone_super_over"):
        return
    task = asyncio.create_task(announce(context.bot, draft))
    _running.add(task)
    task.add_done_callback(_running.discard)
    await asyncio.wait({task}, timeout=PATIENCE)
