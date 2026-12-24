"""The match-day card, posted when both captains have chosen their teams.

Where the two stand in the table, their last five results and what happened when
they met before. A playoff names its stage; the final has a drawing of its own.
"""

import asyncio
import html
import io
import logging

from services.s7 import brand as B, frozen as K, link, winter as I
from services.s7.season import ordinal

logger = logging.getLogger(__name__)
FORM = 5
PATIENCE = 4            # seconds
LEFT, RIGHT = 306, I.W - 306        # the middle of each side
WON, LOST, LEVEL = (92, 226, 170), (255, 110, 140), (150, 184, 222)


# ── Drawing ──────────────────────────────────────────────────────────

def _names(image, y, a, b):
    for x, who in ((LEFT, a), (RIGHT, b)):
        town, name = who.lines
        if town:
            I.lean(image, x + 8, y, town, "name", 42, K.AQUA, anchor="m", width=520)
        I.lean(image, x, y + 62, name, "figure", 70, B.WHITE, anchor="m", width=540, floor=.45)


def _label(image, y, text):
    I.lean(image, K.MIDDLE, y, text, "figure", 38, K.AQUA, anchor="m", width=300)


def _form(image, x, y, letters):
    """The last results as ice cubes, the newest last."""
    if not letters:
        I.lean(image, x, y + 46, "FIRST MATCH", "name", 40, K.LOW, anchor="m")
        return
    step = 74
    at = x - step * len(letters) / 2
    for letter in letters:
        fill = {"W": WON, "L": LOST}.get(letter, LEVEL)
        cube = [(at + 14, y), (at + step - 2, y), (at + step - 14, y + 66), (at + 2, y + 66)]
        I.shape(image, cube, B.mix(fill, B.WHITE, .5))
        I.shape(image, [(cx + dx, cy + dy) for (cx, cy), (dx, dy) in zip(cube, ((2, 3), (-3, 3), (-3, -3), (3, -3)))], fill)
        I.shape(image, [(at + 16, y + 3), (at + step * .55, y + 3), (at + step * .4, y + 28), (at + 11, y + 28)], B.WHITE, 60)
        I.lean(image, at + step / 2, y + 51, letter, "figure", 50, B.NAVY, anchor="m")
        at += step


def _table(image, y, a, b):
    """Two league positions with their figures."""
    I.glass(image, (K.SIDE, y, K.RIGHT, y + 158))
    _label(image, y + 74, "IN THE")
    _label(image, y + 112, "TABLE")
    for x, row in ((LEFT, a), (RIGHT, b)):
        if not row:
            I.lean(image, x, y + 98, "–", "figure", 60, K.LOW, anchor="m")
            continue
        words = row["place"]
        number, tail = words[:-2], words[-2:]
        whole = I.wide(number, "figure", 104) + I.wide(tail, "figure", 46) + 6
        at = x - whole / 2
        at += I.lean(image, at, y + 94, number, "figure", 104, B.WHITE) + 6
        I.lean(image, at + 6, y + 52, tail, "figure", 46, K.AQUA)
        I.write(image, x, y + 136, row["line"], "text", 34, K.SHARP, anchor="ms", width=420)


def _met(image, y, view, a, b):
    """Head to head: the wins of each, and one bar of ice shared between them."""
    I.glass(image, (K.SIDE, y, K.RIGHT, y + 134))
    first, second, level = view["met"]
    _label(image, y + 56, "HEAD TO HEAD")
    said = f"{level} UNDECIDED" if level else f"{first + second} PLAYED" if first + second else "FIRST MEETING"
    I.lean(image, K.MIDDLE, y + 100, said, "name", 36, K.SHARP, anchor="m", width=280)
    if not first + second:
        for x in (LEFT, RIGHT):
            I.flake(image, x, y + 67, 26)
        return
    x0, x1 = K.SIDE + 40, K.RIGHT - 40
    for value, x, anchor, who, inner in ((first, x0, "l", a, 470), (second, x1, "r", b, I.W - 470)):
        used = I.lean(image, x, y + 93, str(value), "figure", 96, B.WHITE, anchor=anchor)
        start = x + used + 34 if anchor == "l" else x - used - 34
        # The longer bar is the side that wins more.
        long = abs(inner - start) * value / max(first, second)
        if value:
            lit = B.bright(who.colour, 90)
            ice = (B.mix(lit, B.WHITE, .7), lit, B.mix(lit, B.NAVY, .3))
            I.block(image, start if anchor == "l" else start - long, y + 48, start + long if anchor == "l" else start, y + 90, ice)


def _foot(image, y, words):
    I.write(image, K.MIDDLE, y, words, "text", 36, K.SHARP, anchor="ms", width=I.W - 90)


def draw(view):
    if view["final"]:
        return draw_final(view)
    a, b = B.apart(view["a"], view["b"])
    image = I.ground(1216)
    B.mark(image, I.px(K.MIDDLE), I.px(26), I.px(118), anchor="m")
    I.lean(image, 44, 86, view["title"][0], "figure", 64, B.WHITE, width=400)
    I.lean(image, 32, 136, view["title"][1], "name", 42, K.AQUA, width=400)
    I.lean(image, I.W - 32, 86, view["right"][0], "figure", 64, B.WHITE, anchor="r", width=400)
    I.lean(image, I.W - 44, 136, view["right"][1], "name", 42, K.AQUA, anchor="r", width=400)
    I.stage(image, (52, 178, 560, 552), a)
    I.stage(image, (I.W - 560, 178, I.W - 52, 552), b)
    I.thing(image, "versus", K.MIDDLE + 4, 268, 200)
    _names(image, 616, a, b)
    _table(image, 712, *view["rows"])
    y = 712 + 158 + K.GAP
    I.glass(image, (K.SIDE, y, K.RIGHT, y + 110))
    _label(image, y + 56, "LAST FIVE")
    I.write(image, K.MIDDLE, y + 90, "newest on the right", "text", 30, K.SHARP, anchor="ms")
    for x, letters in ((LEFT, view["form"][0]), (RIGHT, view["form"][1])):
        _form(image, x, y + 22, letters)
    _met(image, y + 110 + K.GAP, view, a, b)
    _foot(image, 1188, view["foot"])
    return image


def draw_final(view):
    """The final: the cup between the last two sides."""
    a, b = B.apart(view["a"], view["b"])
    image = I.ground(1330)
    I.thing(image, "final", K.MIDDLE, 16, 232)
    B.mark(image, I.px(40), I.px(58), I.px(112))
    I.lean(image, I.W - 40, 104, view["right"][0], "figure", 58, B.WHITE, anchor="r", width=300)
    I.lean(image, I.W - 52, 152, view["right"][1], "name", 42, K.AQUA, anchor="r", width=300)
    I.stage(image, (40, 268, 452, 640), a)
    I.stage(image, (I.W - 452, 268, I.W - 40, 640), b)
    for x, who in ((246, a), (I.W - 246, b)):
        town, name = who.lines
        if town:
            I.lean(image, x + 8, 704, town, "name", 42, K.AQUA, anchor="m", width=400)
        I.lean(image, x, 768, name, "figure", 66, B.WHITE, anchor="m", width=430, floor=.4)
    I.thing(image, "trophy", K.MIDDLE, 226, 520)
    I.lean(image, K.MIDDLE, 790, "ONE MATCH FOR THE CUP", "name", 40, K.AQUA, anchor="m", width=340)
    _table(image, 822, *view["rows"])
    y = 822 + 158 + K.GAP
    I.glass(image, (K.SIDE, y, K.RIGHT, y + 110))
    _label(image, y + 56, "LAST FIVE")
    I.write(image, K.MIDDLE, y + 90, "newest on the right", "text", 30, K.SHARP, anchor="ms")
    for x, letters in ((LEFT, view["form"][0]), (RIGHT, view["form"][1])):
        _form(image, x, y + 22, letters)
    _met(image, y + 110 + K.GAP, view, a, b)
    _foot(image, 1302, view["foot"])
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


def view_of(session, tour, first, second, *, pitch=None, stadium=None):
    """The drawn values for two team names in ``tour``; None when either isn't in it."""
    from models import TournamentTeam
    from services import league_schedule_service as lss
    from services.bracket_image import STAGE_LABEL
    from services.cl_tournament_view import team_forms
    teams = {B._plain(t.name): t for t in session.query(TournamentTeam).filter_by(tournament_id=tour.id)}
    a, b = teams.get(B._plain(first)), teams.get(B._plain(second))
    if a is None or b is None or a is b:
        return None
    fixture = lss.fixture_for_pair(session, tour.id, a.name, b.name)
    stage = (fixture.stage if fixture is not None else None) or "league"
    playoff = stage not in ("league", "group")
    title = ("PLAYOFFS" if playoff else "MATCH DAY", STAGE_LABEL.get(stage, stage).upper() if playoff else
             f"ROUND {fixture.round_no}" if fixture is not None and fixture.round_no else "LEAGUE STAGE")
    number = f"MATCH {fixture.match_no}" if fixture is not None and fixture.match_no else ""
    forms = team_forms(session, tour.id, FORM)
    where = [B.latin(tour.name), B.latin(stadium or (fixture.venue if fixture is not None else "")), f"{B.latin(pitch)} pitch" if pitch else ""]
    # Oldest first, so the newest result is read last.
    return {"a": link.side(session, a.name, tournament_team_id=a.id, tournament_id=tour.id), "b": link.side(session, b.name, tournament_team_id=b.id, tournament_id=tour.id),
            "final": stage == "final", "title": title, "right": (number, f"{tour.overs or 20} OVERS"),
            "rows": (_place(session, tour, a), _place(session, tour, b)), "form": (forms.get(a.id, [])[::-1], forms.get(b.id, [])[::-1]),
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
                           pitch=draft.get("pitch_type") or draft.get("pitch"), stadium=draft.get("stadium"))
            return view and (B.jpeg(draw(view)), caption(view))
    finally:
        session.close()


def caption(view):
    safe = lambda text: html.escape(str(text))
    head = "🏆 <b>THE FINAL</b>" if view["final"] else f"❄️ <b>{safe(view['title'][1].title() if view['title'][0] == 'PLAYOFFS' else 'Match day')}</b>"
    return f"{head}\n<b>{safe(view['a'].name)}</b> v <b>{safe(view['b'].name)}</b>"


async def announce(bot, draft):
    """Post the card. Never raises."""
    from services.scorecard_delivery import send_photo_with_retry
    try:
        made = await asyncio.to_thread(_made, draft)
        if not made:
            return None
        sent = await send_photo_with_retry(bot, draft.get("chat_id"), lambda: io.BytesIO(made[0]), caption=made[1])
        if sent is not None:
            # Swept away with the setup when the match is called off, kept when it starts.
            draft["matchday_msg_id"] = sent.message_id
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
