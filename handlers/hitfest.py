"""Telegram group-only HitFest. Public views; controls enforce actual Telegram IDs."""
import asyncio
import html
import logging
import time
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import BadRequest, TelegramError
from telegram.ext import CommandHandler, CallbackQueryHandler
from services import hitfest_engine as E, hitfest_service as S, rich_message as R

logger = logging.getLogger(__name__)
_locks = {}

# Lifecycle phases the compact scorecard renders between registration and play.
_PRE_PLAY = ("reg_closed", "allocation", "ready_check", "prediction", "batting_order")
_PHASE_HEADLINE = {
    "reg_closed": "Registration closed — preparing the arena…",
    "allocation": "🌟 Allocating superstar batters and elite AI bowlers…",
    "ready_check": "✅ Ready check — battle starts shortly.",
    "prediction": "🔮 Spectator predictions open — closing soon.",
    "batting_order": "📋 Locking the batting order…",
}
_POST_HEADLINE = {
    "round_done": "Round complete…",
    "results": "🏁 FINAL RESULTS",
    "rewarding": "Finalizing rewards…",
    "awards": "🎖 Community awards…",
    "completed": "🏆 FINAL STANDINGS",
    "interrupted": "⚠️ Battle interrupted — recovering…",
    "recovery": "⚠️ Recovering battle…",
}
# Standings are meaningful once play has begun and through the async tail.
_STANDINGS_STATUSES = ("active", "round_done", "results", "rewarding", "awards",
                       "completed", "interrupted", "recovery")


def lock(chat):
    return _locks.setdefault(chat, asyncio.Lock())


def registered(user):
    from database import get_session
    from models import User
    s = get_session()
    try:
        row = s.query(User).filter_by(telegram_id=user.id).first()
        return E.participant(user.id, row.id, ("@" + user.username) if user.username else user.full_name[:60]) if row else None
    finally:
        s.close()


def allowed(chat):
    from services.gc_gate import official_group_id
    from services.community_config_service import is_enabled
    import os
    return (os.getenv("HITFEST_ENABLED", "0") == "1" and chat == official_group_id() and is_enabled())


def protected(chat):
    from database import get_session
    from services.community_scheduler import _protected_match_live
    from services.community_game_service import active_game_for_chat
    s = get_session()
    try:
        return _protected_match_live(s, chat) or active_game_for_chat(s, chat) is not None
    finally:
        s.close()


def button(b, label, action, stable=False):
    version = 0 if stable else b["revision"]
    return InlineKeyboardButton(label, callback_data=f'hf:{b["id"]}:{version}:{action}')


def keyboard(b):
    state = b["state"]
    status = b["status"]
    def btn(label, action, stable=False):
        return button(b,label,action,stable)
    if status == "setup":
        rows = [[btn(f"Classic · {n} ov", f"c{n}"), btn(f"Street · {n} ov", f"s{n}")] for n in E.FORMATS]
        rows.append([btn("Cancel","cancel")])
    elif status == "registration":
        rows = [[btn("Join","join",True),btn("Leave","leave",True)],
                [btn("Start","start",True),btn("Cancel","cancel",True)]]
    elif status == "active":
        rows = [[btn(shot, f"shot{i}") for i,shot in enumerate(E.SHOTS) if i in pair]
                for pair in ((0,1),(2,3),(4,5),(6,))]
        if E.double_available(state):
            rows.append([btn("⚡ Double Trouble","double")])
        rows.append([btn("Auto play over","auto")])
    else:
        return None
    return InlineKeyboardMarkup(rows)


def render(b):
    s, status = b["state"], b["status"]
    title = f'🏏 CMU HITFEST #{b["id"]}'
    lines = []
    if status == "setup":
        lines = ["Choose Classic or ISPL-inspired Street Cricket.", "1, 2, 3 or 5 overs • 30 seconds per turn"]
    elif status == "cancelled":
        lines = ["Battle cancelled."]
    elif status == "expired":
        lines = ["Battle expired."]
    else:
        lines = [f'{s["mode"].upper()} • {s["overs"]} overs • AI bowling']
        if status == "registration":
            lines += [f'Registration closes in {max(0,b["deadline"]-int(time.time()))}s',
                      f'Joined: {len(s["players"])}/10']
            lines += [p["name"] for p in s["players"]]
        elif status in _PRE_PLAY:
            lines.append(_PHASE_HEADLINE[status])
            if status in ("ready_check", "prediction", "batting_order") and b["deadline"]:
                secs = max(0, b["deadline"] - int(time.time()))
                if secs:
                    lines.append(f'Starts in ~{secs}s')
            for p in s["players"]:
                star = (p.get("superstar") or {}).get("name")
                lines.append(f'{p["name"]}' + (f' — 🌟 {star}' if star else ''))
        elif status == "active":
            p = E.active(s)
            legal = sum(d["legal"] for d in s["over"])
            variation, length = E.next_delivery(s)
            lines += [f'Round {s["round"]+1}/{s["overs"]} • Turn {s["index"]+1}/{len(s["players"])}',
                      f'🔴 {p["name"]} IS BATTING',
                      f'{E.total(p)}/{p["wickets"]} ({p["balls"]//6}.{p["balls"]%6})',
                      f'{E.over_kind(s)} • {variation} • {length or "Spin"}',
                      "This over: " + " · ".join({"dot":"•","wide":"WD","noball":"NB","wicket":"W"}.get(d["outcome"],d["outcome"]) for d in s["over"]),
                      f'Legal balls: {legal}/6 • Raw runs: {p["runs"]} • Adjustments: {p["bonus"]:+d}',
                      f'Fours {p["fours"]} | Sixes {p["sixes"]} | Nines {p["nines"]}',
                      f'⏱ {max(0,b["deadline"]-int(time.time())) if b["deadline"] else E.TURN_SECONDS}s remaining']
            if s["double"]:
                raw = sum(d["runs"] for d in s["over"])
                lines.append(f'⚡ Double Trouble: {raw}/10 • projected {raw+E.double_adjustment(raw)}')
            if s.get("last"):
                lines.append("Last turn: " + s["last"])
            lines.append("PROVISIONAL STANDINGS")
        else:
            lines.append(_POST_HEADLINE.get(status, "Finalizing rewards…"))
        if status in _STANDINGS_STATUSES:
            for rank,p in E.standings(s):
                reward = f' • +{s.get("rewards",{}).get(str(p["user"]),0)} CXP' if status == "completed" else ""
                lines.append(f'{rank}. {p["name"]} — {E.total(p)}/{p["wickets"]} ({p["balls"]//6}.{p["balls"]%6}){reward}')
    fallback = "<b>" + html.escape(title) + "</b>\n" + "\n".join(html.escape(line) for line in lines)
    try:
        blocks = [R.heading(title,3)] + [R.paragraph(line) for line in lines]
    except Exception:
        blocks = None
    return blocks, fallback


async def publish(bot, b):
    blocks, fallback = render(b)
    chat = b["chat"]
    if b["score"]:
        try:
            if not await R.edit_rich_message(bot,chat,b["score"],blocks,fallback_text=fallback):
                await bot.edit_message_text(fallback,chat_id=chat,message_id=b["score"],parse_mode="HTML")
        except BadRequest as exc:
            if "not modified" not in str(exc).lower():
                if "not found" not in str(exc).lower() and "can't be edited" not in str(exc).lower():
                    raise
                msg = await R.send_rich_message(bot,chat,blocks,fallback)
                if not S.message_ids(b,score_message=msg.message_id):
                    return
    else:
        msg = await R.send_rich_message(bot,chat,blocks,fallback)
        if not S.message_ids(b,score_message=msg.message_id):
            return
    markup = keyboard(b)
    label = "🎮 Controls"
    if b["status"] == "active":
        label += "\nOwner: " + E.active(b["state"])["name"]
    elif b["status"] == "registration":
        label += " • Join / leave open to everyone"
    elif markup is None:
        label = "Battle controls closed."
    if b["control"]:
        try:
            await bot.edit_message_text(label,chat_id=chat,message_id=b["control"],reply_markup=markup)
        except BadRequest as exc:
            if "not modified" not in str(exc).lower():
                if "not found" not in str(exc).lower() and "can't be edited" not in str(exc).lower():
                    raise
                if markup is not None:
                    msg = await bot.send_message(chat,label,reply_markup=markup)
                    if not S.message_ids(b,control_message=msg.message_id):
                        return
    elif markup:
        msg = await bot.send_message(chat,label,reply_markup=markup)
        if not S.message_ids(b,control_message=msg.message_id):
            return
    values = {"rendered_revision": b["revision"]}
    if b["status"] == "active" and not b["deadline"]:
        values["deadline"] = int(time.time()) + E.TURN_SECONDS
    S.message_ids(b, **values)


async def show(bot,b):
    if b:
        try:
            await publish(bot,b)
        except TelegramError:
            logger.warning("HitFest display failed; sweeper will retry",exc_info=True)


async def command(update,context):
    chat = update.effective_chat.id
    if not allowed(chat):
        await update.effective_message.reply_text("HitFest is available only in the enabled official group.")
        return
    async with lock(chat):
        b = S.load(chat=chat)
        if b:
            await show(context.bot,b)
            return
        if not registered(update.effective_user) or protected(chat):
            await update.effective_message.reply_text("Register first, and wait until the current protected game ends.")
            return
        b = S.create(chat,update.effective_user.id)
        await show(context.bot,b or S.load(chat=chat))


async def callback(update,context):
    q = update.callback_query
    try:
        _,bid,revision,action = q.data.split(":")
        bid,revision = int(bid),int(revision)
    except (ValueError,AttributeError):
        await q.answer("Invalid control",show_alert=True)
        return
    chat = update.effective_chat.id
    uid = q.from_user.id
    if not allowed(chat):
        await q.answer("HitFest disabled.",show_alert=True)
        return
    async with lock(chat):
        b = S.load(battle_id=bid)
        if not b or b["chat"] != chat or not q.message or q.message.message_id != b["control"]:
            await q.answer("This control is no longer valid.",show_alert=True)
            return
        state,status = b["state"],b["status"]
        if status == "active" and uid != E.active(state)["tg"]:
            await q.answer("🔒 These batting controls belong to "+E.active(state)["name"],show_alert=True)
            return
        if status in ("setup","registration") and action not in ("join","leave") and uid != state["owner"]:
            await q.answer("🔒 Only the battle creator can do this.",show_alert=True)
            return
        if status != "registration" and revision != b["revision"]:
            await q.answer("Old control. Use the latest buttons.",show_alert=True)
            return
        now = int(time.time())
        if not b["deadline"] or now >= b["deadline"]:
            await q.answer("This turn or lobby has expired.",show_alert=True)
            return
        if status == "setup" and action in [f"{m}{n}" for m in "cs" for n in E.FORMATS]:
            if protected(chat):
                await q.answer("Another game is active.",show_alert=True)
                return
            state.update(mode="street" if action[0]=="s" else "classic",overs=int(action[1:]))
            ok=S.save(b,"registration",now+30)
        elif status in ("setup","registration") and action=="cancel":
            ok=S.save(b,"cancelled",0)
        elif status=="registration" and action=="join":
            p=registered(q.from_user)
            if not p or len(state["players"])>=E.MAX_PARTICIPANTS or any(x["tg"]==uid for x in state["players"]):
                await q.answer("Already joined, full, or not registered.",show_alert=True)
                return
            state["players"].append(p)
            ok=S.save(b)
        elif status=="registration" and action=="leave":
            state["players"]=[p for p in state["players"] if p["tg"]!=uid]
            ok=S.save(b)
        elif status=="registration" and action=="start":
            if len(state["players"])<2 or protected(chat):
                await q.answer("Need two players and no protected game.",show_alert=True)
                return
            ok=S.begin(b,now)
        elif status=="active" and action=="double" and E.double_available(state):
            state["double"]=True
            E.active(state)["double_used"]=True
            ok=S.save(b)
        elif status=="active" and (action=="auto" or action in [f"shot{i}" for i in range(len(E.SHOTS))]):
            if action=="auto":
                E.auto_over(state)
            else:
                E.simulate(state,E.SHOTS[int(action[4:])])
            ok=S.advance(b,now) if E.over_done(state) else S.save(b)
        else:
            await q.answer("Control no longer available.",show_alert=True)
            return
        await q.answer("Updated" if ok else "State changed; use latest controls.")
        await show(context.bot,S.load(battle_id=bid))


# Phases the sweeper owns while the group still hosts a live battle.
_LIVE = ("setup", "registration", "reg_closed", "allocation", "ready_check",
         "prediction", "batting_order", "active", "round_done",
         "interrupted", "recovery")


def _sweep_one(bid):
    b = S.load(battle_id=bid)
    if not b:
        return None
    now = int(time.time())
    st = b["status"]
    if st in _LIVE and not allowed(b["chat"]):
        S.save(b, "cancelled", 0)
    elif st in ("setup", "registration") and now >= b["deadline"]:
        # Registration timed out: auto-start into the lifecycle if it can, else close.
        if st == "registration" and len(b["state"]["players"]) >= 2 and not protected(b["chat"]):
            S.begin(b, now)
        else:
            S.save(b, "cancelled", 0)
    elif st in ("reg_closed", "allocation"):
        S.next_phase(b, now)                       # instant preparation phases
    elif st == "batting_order":
        if not protected(b["chat"]):               # hold live play off a protected game
            S.next_phase(b, now)
    elif st in ("ready_check", "prediction") and now >= b["deadline"]:
        S.next_phase(b, now)                       # timed holding windows elapsed
    elif st == "active" and b["deadline"] and now >= b["deadline"]:
        E.auto_over(b["state"])                    # turn timed out — auto-play the over
        S.advance(b, now)
    elif st in ("results", "rewarding", "awards"):
        S.next_phase(b, now)                       # async reward/award tail
    elif st == "interrupted":
        S.transition(b, "recovery", 0)
    elif st == "recovery":
        # Resume live play if it had already started; otherwise close safely.
        if b["state"].get("started"):
            S.transition(b, "active", now + E.TURN_SECONDS)
        else:
            S.save(b, "cancelled", 0)
    return S.load(battle_id=bid)


async def sweep(context):
    # All database calls run off the Telegram event loop. Keep the per-chat
    # asyncio lock across the transaction and display to serialize callbacks.
    now = time.monotonic()
    if now < context.bot_data.get('hitfest_idle_until', 0):
        return
    due = await asyncio.to_thread(S.due)
    if not due:
        context.bot_data['hitfest_idle_until'] = now + 8
        return
    for bid in due:
        try:
            b = await asyncio.to_thread(S.load, battle_id=bid)
            if not b:
                continue
            async with lock(b["chat"]):
                b = await asyncio.to_thread(_sweep_one, bid)
                if b and b["rendered"] != b["revision"]:
                    await show(context.bot, b)
        except Exception:
            logger.exception("HitFest recovery failed for %s", bid)


async def cancel(update,context):
    chat=update.effective_chat.id
    async with lock(chat):
        b=S.load(chat=chat)
        if not b or b["status"] in E.COMPETITIVE_DONE or b["status"] in ("cancelled","expired"):
            await update.effective_message.reply_text("No cancellable HitFest battle.")
            return
        uid=update.effective_user.id
        member=await context.bot.get_chat_member(chat,uid)
        if uid!=b["state"]["owner"] and member.status not in ("administrator","creator"):
            await update.effective_message.reply_text("Only the creator or a group admin can cancel.")
            return
        S.save(b,"cancelled",0)
        await show(context.bot,S.load(battle_id=b["id"]))


async def rules(update,context):
    await update.effective_message.reply_text("HitFest: 1/2/3/5 overs, one manager at a time, 30s per over, two wickets per round, six legal balls. Highest credited runs wins. Real 92+ OVR cricketers with minimal rating advantage; tactical Super Over V4 mechanics with a high (≈70%) attacking-shot boundary reference. Street: nine-run hits, one Double Trouble (10+ doubles, below 10 halves), Swing Ball in round 2 for 3/5 overs, Powerplay in round 1 for 5 overs. Top three CXP subject to caps and at least half the legal balls played manually.")


async def stats(update,context):
    chat=update.effective_chat.id
    if not allowed(chat):
        return
    uid=update.effective_user.id
    totals={}
    for b in S.history(chat):
        for rank,p in E.standings(b["state"]):
            t=totals.setdefault(p["tg"],dict(name=p["name"],played=0,wins=0,runs=0,sixes=0,nines=0,best=0))
            t["played"]+=1
            t["wins"]+=int(rank==1)
            t["runs"]+=E.total(p)
            t["sixes"]+=p["sixes"]
            t["nines"]+=p["nines"]
            t["best"]=max(t["best"],E.total(p))
    if update.effective_message.text.split()[0].split("@")[0].lower()=="/hitstats":
        t=totals.get(uid)
        lines=[f'{t["name"]}: {t["played"]} played • {t["wins"]} wins • {t["runs"]} runs • {t["sixes"]} sixes • {t["nines"]} nines'] if t else ["No completed battles yet."]
    else:
        lines=[f'{i}. {t["name"]} — {t["wins"]} wins / {t["played"]} played' for i,t in enumerate(sorted(totals.values(),key=lambda x:(-x["wins"],-x["runs"]))[:10],1)] or ["No completed battles yet."]
    await update.effective_message.reply_text("🏏 HITFEST STATS\n"+"\n".join(lines))


def register(app):
    app.add_handler(CommandHandler(["hitfest","batbattle"],command))
    app.add_handler(CommandHandler("hitcancel",cancel))
    app.add_handler(CommandHandler("hitrules",rules))
    app.add_handler(CommandHandler(["hitstats","hittop"],stats))
    app.add_handler(CallbackQueryHandler(callback,pattern=r"^hf:"))
    if app.job_queue:
        app.job_queue.run_repeating(sweep,interval=2,first=2,name="hitfest_sweep")
