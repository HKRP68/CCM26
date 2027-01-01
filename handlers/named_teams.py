"""Around the toss of a tournament match: the pitch report before it, the named teams after it.

``services.team_sheet`` keeps the elevens and the five Impact options. This puts
them on the match, posts the Playing XI picture and leaves only Start Match.
Under it comes the whole squad of both sides with a number for everybody. Until
the host presses Start Match, /change with two of those numbers lets the two
change places. The list and the picture are then made again where they are, so
they always show the teams that really play.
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
        rest = [p for p in team_sheet.club(session, tour, team).fit if p.id not in named]
        out[side] = dict(found, team=team, rest=rest, spare=[cipl_match.cp_to_player_dict(p) for p in rest])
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
    taken = {side: dict(player_ids=[p.id for p in s["xi"]], impact_ids=[p.id for p in s["impact"]], spare=s["spare"], confirmed=True, rest_ids=[p.id for p in s["rest"]],
                        named=[p.id for p in s["xi"]], named_impact=[p.id for p in s["impact"]], how=s["how"], changes=s["changes"]) for side, s in sides.items()}
    return taken, *_shown_as(session, draft, tour, sides), _everybody(sides)


# ── Everybody with a number, for /change ─────────────────────────────

HOW_TO = ("number 12 comes in for number 2", "numbers 2 and 5 change places in the batting order")


def _list(side, *, alone=False):
    """One side as rich blocks and in words: the eleven, the Impact options and the rest of the squad."""
    from services import rich_message as R, xi_rules as X
    parts, start = [], 1
    for title, men in (("🏏 Playing XI", side["xi"]), ("⚡ Impact options", side["impact"]), ("🪑 Rest of the squad", side["rest"])):
        if men:
            parts.append((title, [(start + n, str(p.name) + (" ✈️" if X.challenge_is_overseas(p) else ""), X.challenge_player_category(p), X.challenge_rating_or_none(p)) for n, p in enumerate(men)]))
        start += len(men)
    head = lambda: [R.cell(R.bold("#"), header=True, align="center"), R.cell(R.bold("PLAYER"), header=True), R.cell(R.bold("ROLE"), header=True, align="right")]
    role = lambda role, rating: f"{role} · {rating}" if rating else role
    tables = [R.table([head(), *([R.cell(str(n), align="center"), R.cell(name), R.cell(role(what, rating), align="right")] for n, name, what, rating in men)],
                      bordered=True, striped=True, compact=True, caption=R.bold(title)) for title, men in parts]
    name = str(side["team"].name)
    lines = ["\n".join([f"<b>{title}</b>", *(f"{n}. {html.escape(who)} ({html.escape(role(what, rating))})" for n, who, what, rating in men)]) for title, men in parts]
    if alone:
        return [R.heading(f"✏️ {name}", size=3), *tables], "\n\n".join([f"✏️ <b>{html.escape(name)}</b>", *lines])
    return [R.details(R.bold(name), tables)], f"<b>{html.escape(name)}</b>\n<blockquote expandable>" + "\n\n".join(lines) + "</blockquote>"


def _everybody(sides, *, alone=False):
    """``(rich blocks, the same in words)``: both sides folded, or the only one open."""
    from services import rich_message as R
    made = [_list(side, alone=alone) for side in sides.values()]
    blocks, words = [b for more, _w in made for b in more], [w for _b, w in made]
    if not alone:
        said = "Tap a team to see every player and the number."
        blocks, words = [R.heading("✏️ Change your XI", size=3), R.paragraph(said), *blocks], [f"✏️ <b>Change your XI</b>\n{said}", *words]
    blocks.append(R.footer([R.code("/change 2 12"), f": {HOW_TO[0]}. ", R.code("/change 2 5"), f": {HOW_TO[1]}. Until Start Match."]))
    words.append(f"<code>/change 2 12</code>: {HOW_TO[0]}.\n<code>/change 2 5</code>: {HOW_TO[1]}.\nUntil Start Match.")
    return blocks, "\n\n".join(words)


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


async def _list_out(bot, draft, blocks, words):
    """The list of everybody: where it is, or as a new message."""
    from services import rich_message as R
    here = draft.get("xi_list")
    try:
        if here and await R.edit_rich_message(bot, draft.get("chat_id"), here, blocks, fallback_text=words):
            return
        if here:
            try:
                return await bot.edit_message_text(words, chat_id=draft.get("chat_id"), message_id=here, parse_mode="HTML")
            except Exception as exc:
                if "not modified" in str(exc).lower():
                    return
        draft["xi_list"] = (await R.send_rich_message(bot, draft.get("chat_id"), blocks, words)).message_id
    except Exception:       # /change alone shows it too
        logger.exception("the list of players could not be posted for draft %s", draft.get("draft_id"))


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
    taken, picture, caption, words, everybody = made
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
        await _list_out(context.bot, draft, *everybody)
    finally:
        _drawing.discard(key)
    if draft.get("xi_stale"):
        _aside(_refresh(context.bot, draft))
    await C._send_match_ready(draft, draft_id, message)
    return True


# ── /change, until Start Match ───────────────────────────────────────

def _edits(people, chosen):
    """What is different from the team posted first, in words."""
    was, now = chosen.get("named") or [], chosen["player_ids"]
    gone, new = [i for i in was if i not in now], [i for i in now if i not in was]
    safe = lambda i: html.escape(str(people[i].name)) if i in people else "a player"
    words = [f"{safe(a)} for {safe(b)}" for a, b in zip(new, gone)]
    if [i for i in was if i in now] != [i for i in now if i in was]:
        words.append("new batting order")
    options = [i for i in chosen.get("impact_ids") or [] if i not in was and i not in (chosen.get("named_impact") or [])]
    if options:
        words.append("new Impact option " + " and ".join(map(safe, options)))
    return ", ".join(words)


def _men(session, team, chosen):
    """``{xi, impact, rest}`` of players, as they stand on the draft."""
    from models import ChallengePlayer
    people = {p.id: p for p in session.query(ChallengePlayer).filter_by(team_id=team.challenge_team_id)}
    return people, {key: [people[i] for i in chosen.get(ids) or [] if i in people] for key, ids in (("xi", "player_ids"), ("impact", "impact_ids"), ("rest", "rest_ids"))}


def _changed(session, draft, side, numbers):
    """``(what the draft needs or None, words, the numbered list or None)`` for ``/change``. ``numbers``: two whole numbers, or None."""
    from handlers.challenge import _challenge_xi_selection
    from services import cipl_match, team_sheet as T
    tour, teams = _teams(session, draft)
    club = T.club(session, tour, teams[side]) if teams else None
    if club is None:
        return None, "❌ The team could not be read. Try again.", None
    chosen = _challenge_xi_selection(draft, side)
    # Everybody in one row: a change is two of them in each other's place.
    row = [int(i) for key in ("player_ids", "impact_ids", "rest_ids") for i in chosen.get(key) or []]
    options = len(chosen.get("impact_ids") or [])
    board = lambda: _everybody({side: dict(_men(session, teams[side], chosen)[1], team=teams[side])}, alone=True)
    if numbers is None:
        return None, "", board()
    a, b = sorted(numbers)
    if a == b or a < 1 or b > len(row) or a > 11 + options:
        return None, f"❌ Give two different numbers from 1 to {len(row)}." if a == b or a < 1 or b > len(row) else "❌ Neither of them is in your XI or an Impact option.", board()
    people = {p.id: p for p in club.squad}
    name = lambda i: html.escape(str(people[i].name)) if i in people else "A player who left"
    up, down = row[b - 1], row[a - 1]
    row[a - 1], row[b - 1] = up, down
    said = (f"{name(down)} and {name(up)} change places in the batting order" if b <= 11 else f"{name(up)} in, {name(down)} out" if a <= 11
            else f"{name(up)} is an Impact option now, {name(down)} is not" if b > 11 + options else f"{name(down)} and {name(up)} change places")
    xi, impact, rest = row[:11], row[11:11 + options], row[11 + options:]
    wrong = T.problem(club, xi, impact)
    if wrong:
        return None, f"❌ {html.escape(wrong)} Nothing was changed.", None
    spare = [cipl_match.cp_to_player_dict(people[i]) for i in rest if i in people and i not in club.hurt]
    return dict(player_ids=xi, impact_ids=impact, rest_ids=rest, spare=spare), f"✏️ <b>{html.escape(str(teams[side].name))}</b>: {said}.", None


def _again(session, draft):
    """The post for the teams as they are on the draft now."""
    tour, teams = _teams(session, draft)
    if not teams:
        return None
    first = draft["toss_winner_side"] if draft["toss_decision"] == "bat" else "target" if draft["toss_winner_side"] == "host" else "host"
    sides = {}
    for side in sorted(SIDES, key=lambda s: s != first):
        chosen = draft["xi_selections"][side]
        people, men = _men(session, teams[side], chosen)
        sides[side] = dict(men, team=teams[side], how=chosen.get("how"), changes=chosen.get("changes") or [], edits=_edits(people, chosen))
    return *_shown_as(session, draft, tour, sides), _everybody(sides)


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
                await _list_out(bot, draft, *made[3])
                await _replace(bot, draft, *made[:3])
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
    keys = ("player_ids", "impact_ids", "rest_ids")
    while True:
        before = [list(chosen.get(key) or []) for key in keys]
        taken, said, board = await asyncio.to_thread(_in_session, _changed, draft, side, numbers)
        if closed():
            return await message.reply_text("❌ The match has started, so your XI can't be changed now.")
        if before == [chosen.get(key) or [] for key in keys]:
            break           # else another /change was quicker: work it out again from there
    if board:
        from services import rich_message as R
        blocks, words = board
        return await R.reply_rich(message, [*([R.paragraph(said)] if said else ()), *blocks], f"{said}\n\n{words}" if said else words)
    if taken is None:
        return await message.reply_text(said, parse_mode="HTML")
    chosen.update(taken)
    await asyncio.to_thread(C._persist_last_xi, draft, side, draft.get(f"{side}_tg_id"), taken["player_ids"])
    _aside(_refresh(context.bot, draft))
    await message.reply_text(said + "\nThe Playing XI picture and the list change too.", parse_mode="HTML")
