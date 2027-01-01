"""Around the toss of a tournament match: the pitch report before it, the named teams after it.

``services.team_sheet`` keeps the elevens and the five Impact options. This puts
them on the match, posts the Playing XI picture and leaves only Start Match.
Until the host presses it, a captain can still use /change: another batting order,
or one of the Impact options for someone of the eleven. The picture is then drawn
again in its place, so it always shows the teams that really play.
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
_drawing = set()        # matches whose picture is being drawn again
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


def _options(impact):
    """With the numbers /change takes."""
    return ", ".join(f"{n}. {html.escape(str(p.name))}" for n, p in enumerate(impact, 12))


def _under(caption, sides):
    """The caption with both teams in it, folded until someone taps. What doesn't fit stays only on the picture."""
    safe = lambda text: html.escape(str(text))
    for options in (True, False):
        folded = []
        for side in sides.values():
            lines = [f"<b>{safe(side['team'].name)}</b>", *(f"{n}. {safe(p.name)}" for n, p in enumerate(side["xi"], 1))]
            if options and side["impact"]:
                lines.append("<i>Impact options: " + _options(side["impact"]) + "</i>")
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
        if side.get("edits"):
            notes.append(f"✏️ {name} changed after the toss: {side['edits']}")
    caption = "\n".join(filter(None, [*head, *notes]))
    full = [caption]
    for side in sides.values():
        full.append(f"<b>{safe(side['team'].name)}</b>\n" + "\n".join(f"{n}. {safe(p.name)}" for n, p in enumerate(side["xi"], 1))
                    + ("\n<i>Impact options: " + _options(side["impact"]) + "</i>" if side["impact"] else ""))
    return _under(caption, sides), "\n\n".join(full)


def _prepared(session, draft):
    """``(what the draft needs, picture or None, caption, words)``."""
    found = _named(session, draft)
    if not found:
        return None
    tour, sides = found
    taken = {side: dict(player_ids=[p.id for p in s["xi"]], impact_ids=[p.id for p in s["impact"]], spare=s["spare"], confirmed=True,
                        named=[p.id for p in s["xi"]], how=s["how"], changes=s["changes"]) for side, s in sides.items()}
    return taken, *_shown_as(session, draft, tour, sides)


def _shown_as(session, draft, tour, sides):
    """``(picture or None, caption, words)``."""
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
    return picture, caption, words


def _aside(work):
    """Run it beside the match, and keep hold of it until it is done."""
    task = asyncio.create_task(work)
    _waiting.add(task)
    task.add_done_callback(_waiting.discard)


async def _say(bot, draft, words):
    try:
        draft["xi_post"] = dict(id=(await bot.send_message(draft.get("chat_id"), words, parse_mode="HTML")).message_id, photo=False)
        return True
    except Exception:
        logger.exception("the Playing XIs could not be posted for draft %s", draft.get("draft_id"))
        return False


async def _say_later(bot, draft, words):
    for pause in AGAIN:
        await asyncio.sleep(pause)
        if draft.get("called_off") or draft.get("xi_post") or await _say(bot, draft, words):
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
    key = (draft.get("chat_id"), draft.get("draft_id"))
    _drawing.add(key)           # a /change while this is being sent waits for it
    try:
        sent = await send_photo_with_retry(context.bot, draft.get("chat_id"), lambda: io.BytesIO(picture), caption=caption) if picture else None
        if sent is not None:
            draft["xi_post"] = dict(id=sent.message_id, photo=True)
        elif not await _say(context.bot, draft, words):
            # The match goes on, but both teams must still be seen.
            _aside(_say_later(context.bot, draft, words))
    finally:
        _drawing.discard(key)
    if draft.get("xi_stale"):
        _aside(_refresh(context.bot, draft))
    await C._send_match_ready(draft, draft_id, message)
    return True


# ── /change, until Start Match ───────────────────────────────────────

def _edits(people, was, now):
    """What is different from the team posted first, in words."""
    gone, new = [i for i in was if i not in now], [i for i in now if i not in was]
    safe = lambda i: html.escape(str(people[i].name)) if i in people else "a player"
    words = [f"{safe(a)} for {safe(b)}" for a, b in zip(new, gone)]
    if [i for i in was if i in now] != [i for i in now if i in was]:
        words.append("new batting order")
    return ", ".join(words)


def _changed(session, draft, side, numbers):
    """``(what the draft needs or None, words)`` for ``/change``. ``numbers``: two whole numbers, or None."""
    from handlers.challenge import _challenge_xi_selection
    from services import cipl_match, team_sheet as T
    tour, teams = _teams(session, draft)
    club = T.club(session, tour, teams[side]) if teams else None
    if club is None:
        return None, "❌ The team could not be read. Try again."
    chosen = _challenge_xi_selection(draft, side)
    xi, impact = [int(i) for i in chosen["player_ids"]], [int(i) for i in chosen.get("impact_ids") or []]
    # One-day matches have no Impact options: then anyone fit can come in.
    bench = impact or [p.id for p in club.fit if p.id not in xi]
    people = {p.id: p for p in club.squad}
    line = lambda n, i: f"{n}. {html.escape(str(people[i].name)) if i in people else 'A player who left'}"
    board = (f"<b>{html.escape(str(teams[side].name))}</b>\n" + "\n".join(line(n, i) for n, i in enumerate(xi, 1))
             + (f"\n\n<b>{'Impact options' if impact else 'Bench'}</b>\n" + "\n".join(line(n, i) for n, i in enumerate(bench, 12)) if bench else ""))
    how = ("\n\n<code>/change 2 12</code>: number 12 comes in for number 2.\n<code>/change 2 5</code>: numbers 2 and 5 change places in the batting order.")
    if numbers is None:
        return None, "✏️ " + board + how
    out, into = numbers
    if out == into or not 1 <= out <= 11 or not 1 <= into <= 11 + len(bench):
        return None, f"❌ First a number from 1 to 11, then another one from 1 to {11 + len(bench)}.\n\n" + board + how
    if into <= 11:
        xi[out - 1], xi[into - 1] = xi[into - 1], xi[out - 1]
        said = f"{html.escape(str(people[xi[into - 1]].name))} and {html.escape(str(people[xi[out - 1]].name))} change places in the batting order"
    else:
        left, xi[out - 1] = xi[out - 1], bench[into - 12]
        if impact:
            impact[into - 12] = left
        said = f"{html.escape(str(people[xi[out - 1]].name))} in, {html.escape(str(people[left].name))} out"
    wrong = T.problem(club, xi, impact)
    if wrong:
        return None, f"❌ {html.escape(wrong)} Nothing was changed."
    spare = [cipl_match.cp_to_player_dict(p) for p in club.fit if p.id not in {*xi, *impact}]
    return dict(player_ids=xi, impact_ids=impact, spare=spare), f"✏️ <b>{html.escape(str(teams[side].name))}</b>: {said}."


def _again(session, draft):
    """The post for the teams as they are on the draft now."""
    tour, teams = _teams(session, draft)
    if not teams:
        return None
    from models import ChallengePlayer
    first = draft["toss_winner_side"] if draft["toss_decision"] == "bat" else "target" if draft["toss_winner_side"] == "host" else "host"
    sides = {}
    for side in sorted(SIDES, key=lambda s: s != first):
        chosen = draft["xi_selections"][side]
        people = {p.id: p for p in session.query(ChallengePlayer).filter_by(team_id=teams[side].challenge_team_id)}
        men = lambda key: [people[i] for i in chosen.get(key) or [] if i in people]
        sides[side] = dict(team=teams[side], xi=men("player_ids"), impact=men("impact_ids"), how=chosen.get("how"), changes=chosen.get("changes") or [],
                           edits=_edits(people, chosen.get("named") or [], chosen["player_ids"]))
    return _shown_as(session, draft, tour, sides)


async def _replace(bot, draft, picture, caption, words):
    """The new post in the place of the old one; a new message when the old one can't be changed."""
    from telegram import InputMediaPhoto
    from telegram.error import BadRequest, Forbidden
    from services.scorecard_delivery import send_photo_with_retry
    post, chat = draft.get("xi_post"), draft.get("chat_id")
    for pause in (*AGAIN[:2], None) if post else ():
        try:
            if picture:
                return await bot.edit_message_media(InputMediaPhoto(io.BytesIO(picture), caption=caption, parse_mode="HTML"), chat_id=chat, message_id=post["id"])
            if not post["photo"]:
                return await bot.edit_message_text(words, chat_id=chat, message_id=post["id"], parse_mode="HTML")
            break           # words can't take the place of a picture
        except BadRequest as exc:
            if "not modified" in str(exc).lower():
                return
            break
        except Forbidden:
            return
        except Exception as exc:
            wait = getattr(exc, "retry_after", None) or pause
            if pause is None:
                break
            await asyncio.sleep(min(60, wait.total_seconds() if hasattr(wait, "total_seconds") else wait))
    sent = await send_photo_with_retry(bot, chat, lambda: io.BytesIO(picture), caption=caption) if picture else None
    if sent is not None:
        draft["xi_post"] = dict(id=sent.message_id, photo=True)
    else:
        await _say(bot, draft, words)


async def _refresh(bot, draft):
    """Draw the Playing XIs again. Changes made meanwhile are in the next round, so the last one always wins."""
    key = (draft.get("chat_id"), draft.get("draft_id"))
    draft["xi_stale"] = True
    if key in _drawing:
        return
    _drawing.add(key)
    try:
        while draft.pop("xi_stale", None) and not draft.get("called_off"):
            made = await asyncio.to_thread(_in_session, _again, draft)
            if made and not draft.get("xi_stale"):
                await _replace(bot, draft, *made)
    except Exception:
        logger.exception("the Playing XIs could not be drawn again for draft %s", draft.get("draft_id"))
    finally:
        _drawing.discard(key)


async def change(context, draft, side, args, message):
    """``/change`` of a captain whose team was named before the toss."""
    from handlers import challenge as C
    closed = lambda: draft.get("match_started") or draft.get("match_launched") or draft.get("called_off")
    chosen = C._challenge_xi_selection(draft, side)
    if len(chosen.get("player_ids") or []) != 11:
        return await message.reply_text("📋 Your saved team comes right after the toss, and then you can use /change. Until then, change it in Stats HQ (/teamsheet).")
    numbers = [int(a) for a in args if re.fullmatch(r"\d{1,3}", str(a))]
    numbers = numbers if len(numbers) == 2 == len(args) else None
    while True:
        before = (list(chosen["player_ids"]), list(chosen.get("impact_ids") or []))
        taken, said = await asyncio.to_thread(_in_session, _changed, draft, side, numbers)
        if closed():
            return await message.reply_text("❌ The match has started, so your XI can't be changed now.")
        if before == (chosen["player_ids"], chosen.get("impact_ids") or []):
            break           # else another /change was quicker: work it out again from there
    if taken is None:
        return await message.reply_text(said, parse_mode="HTML")
    chosen.update(taken)
    await asyncio.to_thread(C._persist_last_xi, draft, side, draft.get(f"{side}_tg_id"), taken["player_ids"])
    _aside(_refresh(context.bot, draft))
    await message.reply_text(said + "\nThe Playing XI picture changes too.", parse_mode="HTML")
