"""Group-only daily career commands, separate from the HitFest battle lifecycle."""
import asyncio
import html
import logging
import os

from telegram.ext import CommandHandler, filters

from database import get_session
from handlers.hitfest import registered
from services import hitsix_daily as D, rich_message as R

logger = logging.getLogger(__name__)


def _enabled():
    return os.getenv("HITSIX_DAILY_ENABLED", "1") == "1"


async def _check(update):
    if not _enabled():
        await update.effective_message.reply_text("HitSix daily career is temporarily disabled.")
        return None
    u = update.effective_user
    if u is None or u.is_bot:
        return None
    p = await asyncio.to_thread(registered, u)
    if p is None:
        await update.effective_message.reply_text("Register with /debut before playing HitSix.")
    return p


def _db(fn, *args):
    with get_session() as session:
        return fn(session, *args)


async def _send(update, context, title, lines, blocks):
    fallback = "<b>" + html.escape(title) + "</b>\n" + "\n".join(html.escape(x) for x in lines)
    await R.send_rich_message(context.bot, update.effective_chat.id,
                              [R.heading(title, 3)] + blocks, fallback)


def _stat_rows(items):
    return R.table([[R.cell(k), R.cell(R.bold(str(v)), align="right")] for k, v in items],
                   compact=True, striped=True)


def _approach(context):
    return context.args[0].casefold() if len(context.args) == 1 else "balanced" if not context.args else ""


async def daily(update, context):
    p = await _check(update)
    if p is None:
        return
    approach = _approach(context)
    if approach not in D.APPROACHES:
        await update.effective_message.reply_text("Use /hitsix [anchor | balanced | aggressive | destruction]. Default: balanced.")
        return
    try:
        result, fresh = await asyncio.to_thread(_db, D.official_attempt, p["tg"],
                                                 update.effective_chat.id, p["name"], approach)
        stats = await asyncio.to_thread(_db, D.career, p["tg"])
    except Exception:
        logger.exception("HitSix daily result unavailable")
        await update.effective_message.reply_text("Could not display the daily result. Retry /hitsix; a saved result is never rerolled.")
        return
    title = "⚡ HITSIX · DAILY BATTING"
    label = "Today's official result" if fresh else "Already played today · saved result"
    score = f'{result["runs"]}/{result["wickets"]} ({result["balls"] // 6}.{result["balls"] % 6})'
    strip = " · ".join(result["deliveries"])
    items = [("Career runs", stats["runs"]), ("Best over", stats["best"]),
             ("Daily streak", stats["streak"]), ("Career XP", stats["xp"])]
    challenge = result["challenge"]
    xp_line = f'+{result["xp"]} career XP' if fresh else f'{result["xp"]} career XP already recorded'
    condition_line = f'{challenge["label"]} · {result["approach"].title()}'
    origin = "" if result["chat_id"] == update.effective_chat.id else "Score credited to your original group."
    lines = [p["name"], label, condition_line, score, strip, xp_line] + [f"{k}: {v}" for k,v in items]
    blocks = [R.paragraph(R.bold(p["name"])), R.paragraph(R.italic(label)),
              R.paragraph(condition_line), R.heading(score, 2), R.paragraph(R.code(strip)),
              R.paragraph(R.bold(xp_line)), _stat_rows(items)]
    if origin:
        lines.append(origin)
        blocks.append(R.footer(origin))
    footer = "Resets at 00:00 UTC · /hitpitch · /hitcareer · /hittrain"
    await _send(update, context, title, lines + [footer], blocks + [R.footer(footer)])


async def career(update, context):
    p = await _check(update)
    if p is None:
        return
    stats = await asyncio.to_thread(_db, D.career, p["tg"])
    items = [("Official days", stats["days"]), ("Career runs", stats["runs"]),
             ("Best over", stats["best"]), ("Sixes", stats["sixes"]),
             ("Fours", stats["fours"]), ("Balls", stats["balls"]),
             ("Wickets", stats["wickets"]), ("Daily streak", stats["streak"]),
             ("Career XP", stats["xp"])]
    await _send(update, context, "🏏 HITSIX · CAREER", [p["name"]] + [f"{k}: {v}" for k,v in items],
                [R.paragraph(R.bold(p["name"])), _stat_rows(items)])


async def top(update, context):
    if await _check(update) is None:
        return
    daily_view = update.effective_message.text.split()[0].split("@")[0].lower() == "/hitday"
    rows = await asyncio.to_thread(_db, D.daily_top if daily_view else D.career_top, update.effective_chat.id)
    title = "🏆 HITSIX · TODAY" if daily_view else "🏆 HITSIX · GROUP CAREER"
    cells = [[R.cell("#", header=True), R.cell("Manager", header=True),
              R.cell("Runs", header=True, align="right")]]
    lines = []
    rank, prev = 0, None
    for i, row in enumerate(rows, 1):
        if row["runs"] != prev:
            rank = i
        prev = row["runs"]
        cells.append([R.cell(str(rank)), R.cell(row["name"]), R.cell(str(prev), align="right")])
        lines.append(f'{rank}. {row["name"]} — {prev}')
    await _send(update, context, title, lines or ["No official scores yet."],
                [R.table(cells, compact=True, striped=True)] if rows else [R.paragraph("No official scores yet.")])


async def pitch(update, context):
    if await _check(update) is None:
        return
    challenge = await asyncio.to_thread(_db, D.daily_challenge)
    options = D.tactical_preview(challenge)
    header = [R.cell("Approach", header=True), R.cell("Avg runs", header=True, align="right"),
              R.cell("4/6 %", header=True, align="right"), R.cell("W %", header=True, align="right")]
    cells = [header]
    lines = [challenge["day"] + " UTC", challenge["label"], challenge["description"]]
    for row in options:
        name = row["approach"].title()
        avg = f'{row["expected"]:.1f}'
        boundary, wicket = str(row["boundary_pct"]) + "%", str(row["wicket_pct"]) + "%"
        cells.append([R.cell(name), R.cell(avg, align="right"),
                      R.cell(boundary, align="right"), R.cell(wicket, align="right")])
        lines.append(f'{name}: {avg} expected runs · {boundary} boundary · {wicket} wicket')
    note = "Averages include early all-out; percentages are per delivery. No guaranteed scores."
    actions = "/hitsix anchor · /hitsix balanced · /hitsix aggressive · /hitsix destruction"
    blocks = [R.paragraph(R.bold(challenge["label"])), R.paragraph(challenge["description"]),
              R.table(cells, compact=True, striped=True), R.footer(note),
              R.paragraph(actions)]
    await _send(update, context, "🌦 HITSIX · DAILY CHALLENGE", lines + [note, actions], blocks)


async def train(update, context):
    if await _check(update) is None:
        return
    approach = _approach(context)
    if approach not in D.APPROACHES:
        await update.effective_message.reply_text("Use /hittrain [anchor | balanced | aggressive | destruction].")
        return
    challenge = await asyncio.to_thread(_db, D.daily_challenge)
    result = D.simulate(approach, challenge=challenge)
    feedback = D.training_feedback(result, approach, challenge)
    condition = challenge["label"] + " · " + approach.title()
    score = f'{result["runs"]}/{result["wickets"]}'
    strip = " · ".join(result["deliveries"])
    note = "Practice only · no career runs, rank, XP or HT."
    await _send(update, context, "🎯 HITSIX · PRACTICE", [condition, score, strip, feedback, note],
                [R.paragraph(condition), R.heading(score, 2), R.paragraph(R.code(strip)),
                 R.paragraph(R.italic(feedback)), R.footer(note)])


def register(app):
    for cmd, fn in (("hitsix", daily), ("hitcareer", career), ("hitday", top),
                    ("hitcareertop", top), ("hittrain", train), ("hitpitch", pitch)):
        app.add_handler(CommandHandler(cmd, fn, filters=filters.ChatType.GROUPS))
