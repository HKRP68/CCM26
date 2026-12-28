"""Around the toss of a tournament match: the pitch report before it, the named teams after it.

``services.team_sheet`` keeps the elevens and the five Impact options. This puts
them on the match, posts the Playing XI picture and leaves only Start Match.
When a side can't be named (Stats HQ isn't running and nothing was saved, or no
legal eleven is left) it steps back and the captains pick in the chat as before.
"""
import asyncio
import html
import io
import logging
import re

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

logger = logging.getLogger(__name__)
PATIENCE = 12           # seconds for the names and the picture
AGAIN = (5, 20, 60)     # seconds between tries when Telegram takes neither picture nor words
_waiting = set()
SIDES = ("host", "target")
CAPTION = 1000          # Telegram takes 1024 characters under a picture, tags not counted
HOW = {"last": "saved no team, so their last Playing XI plays.", "best": "saved no team that can play, so their best Playing XI plays."}


def meant_for(draft):
    from handlers.challenge import INLINE_SQUAD_MODES
    return bool(draft.get("is_tournament") and draft.get("tournament_id") and not draft.get("vs_bot")
                and not draft.get("standalone_super_over") and not draft.get("mtest") and draft.get("mode") not in INLINE_SQUAD_MODES)


def _fixture(session, tour, draft):
    """The match these two are about to play."""
    if draft.get("warmup"):
        from models import TournamentWarmup
        return session.get(TournamentWarmup, draft["warmup"]["id"])
    from services import league_schedule_service as lss
    return lss.fixture_for_pair(session, tour.id, draft.get("host_team"), draft.get("target_team"))


def _teams(session, draft):
    """``(tournament, {side: its entry in the tournament})``."""
    from handlers.challenge import _resolve_team_id
    from models import Tournament, TournamentTeam
    from services import team_sheet
    tour = session.get(Tournament, int(draft["tournament_id"]))
    if not team_sheet.enabled(tour):
        return tour, None
    found = {}
    for side in SIDES:
        franchise = _resolve_team_id(session, draft, side)
        found[side] = session.query(TournamentTeam).filter_by(tournament_id=tour.id, challenge_team_id=franchise).first() if franchise else None
    return tour, found if all(found.values()) else None


def _in_session(work, *args, **more):
    from database import get_session
    session = get_session()
    try:
        return work(session, *args, **more)
    finally:
        session.rollback()
        session.close()


# ── Before the toss ──────────────────────────────────────────────────

def _notice(session, draft):
    from services import team_sheet
    from services.stats_hub import shared_commands
    tour, teams = _teams(session, draft)
    if not teams:
        return None
    states = {side: team_sheet.standing(session, tour, team) for side, team in teams.items()}
    hub = shared_commands.running()
    if not all(states.values()) or not hub and any(state == "none" for state, _ in states.values()):
        return None
    said = {"ready": "✅ {}: team saved", "none": "⚠️ {}: no team saved. The last Playing XI will play", "fix": "⚠️ {}: the saved team needs a change, or a stand-in plays"}
    return [said[states[side][0]].format(html.escape(teams[side].name)) for side in SIDES], hub and hub["name"], [s for s, _ in states.values()]


async def before_toss(draft):
    """``(words, keyboard rows)`` for the toss message, or None when captains pick in the chat."""
    draft.pop("named_teams", None)
    if not meant_for(draft):
        return None
    try:
        found = await asyncio.wait_for(asyncio.to_thread(_in_session, _notice, draft), PATIENCE)
    except Exception:
        logger.exception("team sheets could not be read for draft %s", draft.get("draft_id"))
        return None
    if not found:
        return None
    lines, hub, states = found
    draft["named_teams"] = True
    rows = [[InlineKeyboardButton("📋 Set my team", url=f"https://t.me/{hub}?start=teamsheet")]] if hub else []
    words = "\n".join(lines) + "\n\n<i>Both Playing XIs are posted right after the toss."
    if any(s != "ready" for s in states) and hub:
        words += " There is still time to save yours before the winner chooses."
    return words + "</i>", rows


# ── The pitch, on home grounds ───────────────────────────────────────

def _report(session, draft):
    from models import Tournament
    from services import home_ground
    from services.s7 import brand, pitch
    from services.tg_storage_service import local_assets_only
    tour, ground = session.get(Tournament, int(draft["tournament_id"])), draft["home_ground"]
    fixture = _fixture(session, tour, draft)
    if fixture is None:
        return None
    match, _venue = _match_name(session, tour, draft)
    with local_assets_only():
        picture = brand.jpeg(pitch.draw(pitch.view_of(session, tour, fixture, ground, match=match, conditions=draft.get("conditions"))))
    return picture, f"🏟 <b>{html.escape(home_ground.words(ground))}</b>\n{html.escape(home_ground.meaning(ground))}"


async def pitch_report(bot, draft):
    """The picture of the pitch both captains were just told about. The match never waits for it or needs it."""
    if not draft.get("home_ground") or not draft.get("tournament_id"):
        return
    from services.scorecard_delivery import send_photo_with_retry
    try:
        made = await asyncio.wait_for(asyncio.to_thread(_in_session, _report, draft), PATIENCE)
        if made and not draft.get("called_off"):
            await send_photo_with_retry(bot, draft.get("chat_id"), lambda: io.BytesIO(made[0]), caption=made[1])
    except Exception:
        logger.exception("the pitch report failed for draft %s", draft.get("draft_id"))


# ── After the toss ───────────────────────────────────────────────────

def _named(session, draft):
    """Both sides, the one batting first in front, or None."""
    from services import cipl_match, team_sheet
    from services.xi_memory_service import load_last_xi
    tour, teams = _teams(session, draft)
    if not teams:
        return None
    winner = draft["toss_winner_side"]
    other = "target" if winner == "host" else "host"
    first, second = (winner, other) if draft["toss_decision"] == "bat" else (other, winner)
    out = {}
    for side in (first, second):
        team = teams[side]
        last = load_last_xi(draft.get(f"{side}_tg_id"), team.challenge_team_id)
        found = team_sheet.named(session, tour, team, bowling_first=side == second, last=last)
        if not found:
            return None
        named = {p.id for p in [*found["xi"], *found["impact"]]}
        spare = [cipl_match.cp_to_player_dict(p) for p in team_sheet.club(session, tour, team).fit if p.id not in named]
        out[side] = dict(found, team=team, spare=spare)
    return tour, out


def _match_name(session, tour, draft):
    from services.bracket_image import STAGE_LABEL
    fixture = _fixture(session, tour, draft)
    if fixture is None:
        return "", ""
    if draft.get("warmup"):
        return f"WARM-UP {fixture.no}", draft["warmup"]["stadium"] or ""
    playoff = (fixture.stage or "league") not in ("league", "group")
    return STAGE_LABEL.get(fixture.stage, fixture.stage).upper() if playoff else f"MATCH {fixture.match_no}" if fixture.match_no else "", fixture.venue or ""


def _shown(text):
    """How long Telegram counts it: without the tags, an emoji as two."""
    return len(html.unescape(re.sub(r"<[^>]+>", "", text)).encode("utf-16-le")) // 2


def _under(caption, sides):
    """The caption with both teams in it, folded until someone taps. What doesn't fit stays only on the picture."""
    safe = lambda text: html.escape(str(text))
    for options in (True, False):
        folded = []
        for side in sides.values():
            lines = [f"<b>{safe(side['team'].name)}</b>", *(f"{n}. {safe(p.name)}" for n, p in enumerate(side["xi"], 1))]
            if options and side["impact"]:
                lines.append("<i>Impact options: " + ", ".join(safe(p.name) for p in side["impact"]) + "</i>")
            folded.append("<blockquote expandable>" + "\n".join(lines) + "</blockquote>")
        whole = "\n".join([caption, *folded])
        if _shown(whole) <= CAPTION:
            return whole
    return caption


def _words(draft, sides):
    """What goes under the picture, and all of it in words for when there is none."""
    from handlers.challenge import _toss_summary_html
    safe = lambda text: html.escape(str(text))
    head = ["📋 <b>Playing XIs</b>", _toss_summary_html(draft)]
    notes = []
    for side in sides.values():
        name = f"<b>{safe(side['team'].name)}</b>"
        if side["how"] in HOW:
            notes.append(f"ℹ️ {name} {HOW[side['how']]}")
        if side["changes"]:
            notes.append(f"🔁 {name}: " + ", ".join(f"{safe(new)} for {safe(old)}" for old, new in side["changes"]))
    caption = "\n".join(filter(None, [*head, *notes]))
    full = [caption]
    for side in sides.values():
        full.append(f"<b>{safe(side['team'].name)}</b>\n" + "\n".join(f"{n}. {safe(p.name)}" for n, p in enumerate(side["xi"], 1))
                    + ("\n<i>Impact options: " + ", ".join(safe(p.name) for p in side["impact"]) + "</i>" if side["impact"] else ""))
    return _under(caption, sides), "\n\n".join(full)


def _prepared(session, draft):
    """``(what the draft needs, picture or None, caption, words)``."""
    found = _named(session, draft)
    if not found:
        return None
    tour, sides = found
    taken = {side: dict(player_ids=[p.id for p in s["xi"]], impact_ids=[p.id for p in s["impact"]], spare=s["spare"], confirmed=True) for side, s in sides.items()}
    caption, words = _words(draft, sides)
    picture = None
    try:
        from services.s7 import brand, lineups
        from services.tg_storage_service import local_assets_only
        match, venue = _match_name(session, tour, draft)
        won = sides[draft["toss_winner_side"]]["team"].name
        with local_assets_only():
            view = lineups.view_of(session, tour, [(s["team"], s["xi"], s["impact"]) for s in sides.values()], match=match, pitch=draft.get("pitch_type") or "",
                                   toss=f"{won} won the toss and chose to {draft['toss_decision']}", venue=draft.get("stadium") or venue)
            picture = brand.jpeg(lineups.draw(view))
    except Exception:
        logger.exception("the Playing XI picture failed for draft %s", draft.get("draft_id"))
    return taken, picture, caption, words


async def _say(bot, draft, words):
    try:
        await bot.send_message(draft.get("chat_id"), words, parse_mode="HTML")
        return True
    except Exception:
        logger.exception("the Playing XIs could not be posted for draft %s", draft.get("draft_id"))
        return False


async def _say_later(bot, draft, words):
    for pause in AGAIN:
        await asyncio.sleep(pause)
        if draft.get("called_off") or await _say(bot, draft, words):
            return


async def after_toss(context, draft, draft_id, message):
    """Put both named teams on the match. False when the captains must pick themselves."""
    if not draft.get("named_teams"):
        return False
    from handlers import challenge as C
    from services.scorecard_delivery import send_photo_with_retry
    try:
        made = await asyncio.wait_for(asyncio.to_thread(_in_session, _prepared, draft), PATIENCE)
    except Exception:
        logger.exception("the teams could not be named for draft %s", draft_id)
        made = None
    if not made:
        draft.pop("named_teams", None)
        return False
    if draft.get("called_off"):
        return True
    taken, picture, caption, words = made
    for side, selection in taken.items():
        C._challenge_xi_selection(draft, side).update(selection)
        # The team that plays is also the one remembered for the next match.
        await asyncio.to_thread(C._persist_last_xi, draft, side, draft.get(f"{side}_tg_id"), selection["player_ids"])
    await C._disarm_selection_timer(context, draft)
    sent = await send_photo_with_retry(context.bot, draft.get("chat_id"), lambda: io.BytesIO(picture), caption=caption) if picture else None
    if sent is None and not await _say(context.bot, draft, words):
        # The match goes on, but both teams must still be seen.
        task = asyncio.create_task(_say_later(context.bot, draft, words))
        _waiting.add(task)
        task.add_done_callback(_waiting.discard)
    await C._send_match_ready(draft, draft_id, message)
    return True
