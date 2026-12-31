"""/worldtour: one captain, three ladders, one card that edits itself."""
import asyncio
import logging
import re

from telegram import InlineKeyboardMarkup
from telegram.error import TelegramError
from telegram.ext import CallbackQueryHandler, CommandHandler

from services import rich_message as R
from services.world_tour import (boss, champions, daily, duels, heritage, moments, rewards as W, store as S,
                                 teams as T, views as V)
from services.world_tour.game import RuleError

logger = logging.getLogger(__name__)
COMMANDS = ("worldtour", "wtour", "clubtour")
_TOKEN = re.compile(r"[a-f0-9]{12}")
OLD = "That button is too old. Send /worldtour."


async def _db(fn, *args):
    return await asyncio.to_thread(S.run, fn, *args)


def _number(text, top):
    if not (text.isascii() and text.isdecimal() and len(text) <= 9 and int(text) <= top):
        raise RuleError(OLD)
    return int(text)


def parse(data, tg):
    """``wtr:<owner>:<route>:<args>`` as ``(route, args)``, for its owner only."""
    parts = data.split(":")
    if len(parts) < 3 or parts[1] != str(tg):
        raise RuleError("This is another captain's tour. Send /worldtour for your own.")
    route, args = parts[2], parts[3:]
    if route in ("home", "day", "gd", "rec", "me", "how", "boss", "bs", "mom", "rem", "du",
                 "dn", "cab", "bad", "tm", "tq", "her") and not args:
        return route, ()
    if route == "lad" and len(args) == 2 and args[0] in T.FORMATS:
        return route, (args[0], _number(args[1], T.MAX_LEVEL))
    if route in ("st", "go") and len(args) == 2 and args[0] in T.BY_ID:
        return route, (args[0], _number(args[1], T.MAX_LEVEL))
    if route == "g" and len(args) == 1 and args[0] in S.SLOTS:
        return route, tuple(args)
    if route in ("q", "x") and len(args) == 2 and args[0] in S.SLOTS:
        return route, (args[0], _number(args[1], 10**9))
    if route == "m" and len(args) == 3 and args[0] in S.SLOTS:
        return route, (args[0], _number(args[1], 10**9), args[2])
    if route in ("d", "ds") and len(args) == 1 and _TOKEN.fullmatch(args[0]):
        return route, tuple(args)
    if (route, len(args)) in (("dx", 1), ("dc", 2)) and args[0] in {s.id for s in T.ladder("t20")}:
        return route, (args[0], *(_number(n, 1) for n in args[1:]))
    if route in ("mo", "ms") and len(args) == 1 and args[0] in moments.BY_ID:
        return route, tuple(args)
    if route in ("hc", "hg") and len(args) == 1 and args[0] in heritage.BY_ID:
        return route, tuple(args)
    if route in ("tc", "ts") and len(args) == 1:
        return route, (_number(args[0], 10**9),)
    if route == "tp" and len(args) == 1:
        return route, (champions.PITCHES[_number(args[0], len(champions.PITCHES) - 1)],)
    if route in ("top", "his", "dt", "bt", "thr") and len(args) == 1:
        return route, (_number(args[0], 10**6),)
    raise RuleError(OLD)


def _command(args):
    word = args[0].lower() if args else ""
    if word in T.FORMATS:
        return "lad", (word, 0)
    routes = {"": ("home", ()), "daily": ("day", ()), "top": ("top", (0,)),
              "records": ("rec", ()), "me": ("me", ()), "rewards": ("how", ()),
              "history": ("his", (0,)), "boss": ("boss", ()), "moments": ("mom", ()),
              "duel": ("du", ()), "duels": ("du", ()), "challenge": ("du", ()),
              "heritage": ("her", ()), "cmu": ("her", ()), "champions": ("thr", (0,)), "champion": ("tm", ()), "throne": ("tm", ()),
              "cabinet": ("cab", ()), "badges": ("bad", ())}
    if word not in routes:
        raise RuleError("Try /worldtour, or /worldtour with t20, odi, test, daily, boss, "
                        "moments, duel, heritage, champions, top, records, me, cabinet, badges, history or "
                        "rewards.")
    return routes[word]


def screen(db, tg, route, args, bot=""):
    """Every page that needs one transaction."""
    if route == "lad":
        progress, live = S.ladder(db, tg, args[0])
        return V.ladder(tg, *args, progress, live)
    if route == "st":
        stage, level = T.BY_ID[args[0]], args[1]
        progress = S.progress(db, S.user(db, tg).id)
        if not W.stage_open(progress, stage, level):
            raise RuleError("Beat the side before this one first.")
        return V.preview(tg, stage, level, progress)
    if route == "go":
        view = S.start(db, tg, *args)
        g = view["game"]
        other = (g["stage"], g["level"]) != args
        return V.match(tg, view, "You are still in this match. Finish it first." if other else "")
    if route == "g":
        return V.match(tg, S.resume(db, tg, *args))
    if route == "q":
        return V.give_up(tg, dict(slot=args[0], revision=args[1]))
    if route == "x":
        left = S.give_up(db, tg, *args)
        if left["kind"] == "tour":
            return V.preview(tg, T.BY_ID[left["stage"]], left["level"],
                             S.progress(db, S.user(db, tg).id))
        if left["kind"] == "heritage":
            return V.chapter(tg, left["stage"], S.progress(db, S.user(db, tg).id))
        if left["kind"] == "throne":
            return V.champions_page(tg, 0, champions.board(db))
        route = {"moment": "mom", "boss": "boss"}[left["kind"]]
    if route == "rem":
        S.remind(db, tg)
        db.flush()
        route = "day"
    if route in ("day", "boss", "mom"):
        data = S.home(db, tg)
        if data["day"] < 1:
            raise RuleError("The daily chase has not started yet.")
        return {"day": V.day, "boss": V.boss_page, "mom": V.moments_page}[route](tg, data)
    if route == "her":
        data = S.home(db, tg)
        return V.heritage_page(tg, data["progress"], "heritage" in data["live"])
    if route == "hc":
        progress = S.progress(db, S.user(db, tg).id)
        if not heritage.is_open(progress, args[0]):
            raise RuleError("Beat the champions of the season before first.")
        return V.chapter(tg, args[0], progress)
    if route == "hg":
        view = S.start_heritage(db, tg, args[0])
        other = view["game"]["stage"] != args[0]
        return V.match(tg, view, "You are still in this one. Finish it first." if other else "")
    if route == "thr":
        return V.champions_page(tg, args[0], champions.board(db, args[0]), champions.waiting(db, tg))
    if route == "tc":
        return V.champion(tg, champions.show(db, tg, args[0]))
    if route == "ts":
        view = champions.start(db, tg, args[0])
        other = view["game"]["owner"] != args[0]
        return V.match(tg, view, "You are still in this one. Finish it first." if other else "")
    if route in ("tm", "tp", "tq"):
        note = ""
        if route == "tp":
            champions.put(db, tg, args[0])
            note = "👑 Your XI is on the throne."
        elif route == "tq":
            champions.leave(db, tg)
            note = "Your XI has left the throne. Its record is kept."
        return V.my_champion(tg, champions.mine(db, tg), note)
    if route == "du":
        return V.duels_page(tg, duels.mine(db, tg))
    if route == "dn":
        return V.duel_new(tg)
    if route == "dx":
        return V.duel_xi(tg, T.BY_ID[args[0]])
    if route == "d":
        return V.duel_page(tg, duels.show(db, tg, args[0]), bot)
    if route == "ds":
        view = duels.start(db, tg, args[0])
        other = view["game"]["duel"] != args[0]
        return V.match(tg, view, "You are still in this one. Finish it first." if other else "")
    if route == "mo":
        return V.moment_page(tg, moments.BY_ID[args[0]])
    if route == "ms":
        view = S.start_moment(db, tg, args[0])
        other = view["game"]["moment"] != args[0]
        return V.match(tg, view, "You are still in this one. Finish it first." if other else "")
    if route == "bs":
        return V.match(tg, S.start_boss(db, tg))
    if route == "gd":
        return V.match(tg, S.start_daily(db, tg))
    if route in ("dt", "bt"):
        last = daily.number() if route == "dt" else boss.number()
        if not 1 <= args[0] <= last:
            raise RuleError(OLD)
        data = S.board(db, tg, "day" if route == "dt" else "week", args[0])
        return (V.daily_table if route == "dt" else V.boss_table)(tg, data, last)
    if route == "top":
        return V.table(tg, args[0], S.table(db, args[0]))
    if route == "rec":
        return V.records(tg, S.records(db))
    if route == "bad":
        return V.badge_page(tg, S.progress(db, S.user(db, tg).id))
    if route == "me":
        return V.mine(tg, S.mine(db, tg))
    if route == "his":
        return V.history(tg, args[0], S.history(db, tg, args[0]))
    if route == "how":
        return V.rewards(tg)
    return V.home(tg, S.home(db, tg))


async def _show(update, card, fresh=False):
    if update.callback_query and not fresh:
        if await R.edit_rich(update.callback_query, card.blocks, card.html, reply_markup=card.markup):
            return
    await R.reply_rich(update.effective_message, card.blocks, card.html, reply_markup=card.markup)


async def _picture(update, g, uid):
    """The drawn scorecard of a finished match. The card above already has the result."""
    from services.world_tour.picture import render
    try:
        png = await asyncio.to_thread(render, g, uid)
        if png:
            await update.effective_message.reply_photo(png, caption=g["result"]["text"],
                                                       parse_mode=None)
    except Exception as exc:
        logger.warning("World Tour picture not sent (%s)", type(exc).__name__)


async def _cabinet(update, data):
    from services.world_tour.cabinet import render
    try:
        png = await asyncio.to_thread(render, data, data["uid"])
        await update.effective_message.reply_photo(
            png, caption=f"🏆 {data['name']} on World Tour", parse_mode=None)
    except Exception as exc:
        logger.warning("World Tour cabinet not sent (%s)", type(exc).__name__)


async def handle(update, context):
    user, query = update.effective_user, update.callback_query
    if not user or user.is_bot or not update.effective_message or not update.effective_chat:
        return
    tg, finished, made, cabinet, note = user.id, None, None, None, ""
    try:
        route, args = parse(query.data, tg) if query else _command(context.args)
        if route == "m":
            try:
                view = await asyncio.to_thread(S.act, tg, *args)
                if view["status"] == "done":
                    finished = view["game"], view["uid"]
            except S.Moved as exc:
                # A double tap or an old card: show where the match really is.
                note = str(exc)
                view = await _db(S.resume, tg, args[0])
            card = await asyncio.to_thread(V.match, tg, view)
        elif route == "cab":
            cabinet = await _db(S.mine, tg)
            card = V.mine(tg, cabinet)
        elif route == "dc":
            made = await _db(duels.make, tg, *args)
            card = V.duel_page(tg, made, context.bot.username)
        else:
            card = await _db(screen, tg, route, args, context.bot.username)
    except RuleError as exc:
        error = str(exc)
    except Exception:
        logger.exception("World Tour screen failed")
        error = "Something went wrong. Your match is saved: send /worldtour."
    else:
        if query:
            try:
                await query.answer(note or None)
            except TelegramError:
                pass                    # an expired spinner must not hide a saved move
        await _show(update, card)
        if made and update.effective_chat.type in ("group", "supergroup"):
            await _post(update, V.duel_invite(made))
        if cabinet:
            await _cabinet(update, cabinet)
        if finished:
            await _picture(update, *finished)
            duel = (finished[0].get("reward") or {}).get("duel")
            if duel and duel["tell"]:
                await _tell(context, duel["tell"], duel["token"])
            throne = (finished[0].get("reward") or {}).get("throne")
            if throne and throne["tell"]:
                await _fallen(context, throne, finished[0])
        return
    if query:
        try:
            await query.answer(error[:200], show_alert=True)
        except TelegramError:
            pass
    else:
        await update.effective_message.reply_text(error, do_quote=False)


async def _post(update, card):
    await R.reply_rich(update.effective_message, card.blocks, card.html, reply_markup=card.markup)


async def _tell(context, tg, token, text=None):
    """A private message to the other captain. That it can not arrive is no error here."""
    try:
        if text is None:
            d = await _db(duels.show, tg, token)
            text = (f"⚔️ {d['them_name']} has played the ten overs of your challenge. Your turn!"
                    if d["status"] == "open" else
                    f"⚔️ Your challenge with {d['them_name']} is over. {V._result_word(d)}!".replace("!!", "!")
                    + f"\nYou: {d['me']['detail'] or 'not finished'}"
                    + f"\n{d['them_name']}: {d['them']['detail'] or 'not finished'}")
        await context.bot.send_message(chat_id=tg, text=text, parse_mode=None, reply_markup=(
            InlineKeyboardMarkup([[V.key(tg, "⚔️ Open the challenge", "d", token)]])))
    except (TelegramError, RuleError) as exc:
        logger.debug("Challenge message (%s)", type(exc).__name__)


async def _fallen(context, throne, g):
    """Tell a champion that their XI was beaten: at most once a day (``champions.close``)."""
    tg, who = throne["tell"], g["names"][0]
    run = (f"Its unbeaten run of {throne['ended']} was ended by {who}." if throne["ended"] > 1
           else f"{who} did it.")
    try:
        await context.bot.send_message(
            chat_id=tg, parse_mode=None,
            text=f"👑 Your champion XI was beaten! {run}\n{g['result']['text']}.",
            reply_markup=InlineKeyboardMarkup([
                [V.key(tg, "👑 My champion XI", "tm")],
                # Back at their own champion XI, if they have one on a throne.
                *([[V.key(tg, "⚔️ Challenge back", "tc", throne["back"])]] if throne["back"] else [])]))
    except TelegramError as exc:
        logger.debug("Champion message (%s)", type(exc).__name__)


async def accept(update, context, token=None):
    """``wtd:<token>`` under a group message, or ``/start wtd_<token>``."""
    user, query = update.effective_user, update.callback_query
    token = token or (query.data.split(":", 1)[1] if query else "")
    try:
        if not _TOKEN.fullmatch(token):
            raise RuleError("This challenge does not exist any more.")
        duel, host = await _db(duels.accept, user.id, token)
    except RuleError as exc:
        if query:
            await query.answer(str(exc)[:200], show_alert=True)
        else:
            await update.effective_message.reply_text(str(exc))
        return
    if query:
        await query.answer("This is your own challenge. Wait for a friend."
                           if duel["host"] and duel["them_name"] is None else None)
        if duel["host"]:
            return
        if host:
            await _show(update, V.duel_taken(duel))
    await _post(update, V.duel_page(user.id, duel, context.bot.username))
    if host:
        await _tell(context, host, token, f"⚔️ {duel['me_name']} has taken your challenge against "
                                          f"{T.BY_ID[duel['stage']].name}.")


def register(app):
    app.add_handler(CallbackQueryHandler(accept, pattern=r"^wtd:"))
    from services.world_tour import reminders
    if app.job_queue:
        app.job_queue.run_repeating(reminders.tick, interval=reminders.INTERVAL, first=90,
                                    name="world_tour_reminders")
    app.add_handler(CommandHandler(list(COMMANDS), handle))
    app.add_handler(CallbackQueryHandler(handle, pattern=r"^wtr:"))
