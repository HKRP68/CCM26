"""Telegram group-only HitFest. Public views; controls enforce actual Telegram IDs."""
import asyncio
import html
import json
import logging
import time
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import BadRequest, TelegramError
from telegram.ext import CommandHandler, CallbackQueryHandler
from services import hitfest_engine as E, hitfest_service as S, rich_message as R
from services import hitfest_modes as M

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

# Shown on the 📖 Rules button (Telegram callback alert, ≤200 chars).
RULES_SHORT = ("HitFest: one explosive innings per manager.\n"
               "• Six legal balls, two wickets per round.\n"
               "• Elite 92+ stars bat; an AI bowler attacks.\n"
               "• Pick a shot each ball — most runs wins.\n"
               "• Finish your battle before any other CMU match.")


def _busy_text(match):
    """Forward-protection notice: this manager is already in a CMU match."""
    ident = getattr(match, "id", None)
    label = ident if isinstance(ident, str) else (f"match #{ident}" if ident else "a CMU match")
    return ("🔒 You're already in " + label + ".\n"
            "Finish your current match before starting a HitFest battle.")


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


def _cfg(path, default):
    try:
        from services import community_config_service as C
        return C.get(path, default)
    except Exception:
        return default


def reg_seconds():
    try:
        return max(15, int(_cfg("hitfest.registration_seconds", 90)))
    except (TypeError, ValueError):
        return 90


def max_participants():
    try:
        return max(2, int(_cfg("hitfest.max_participants", E.MAX_PARTICIPANTS)))
    except (TypeError, ValueError):
        return E.MAX_PARTICIPANTS


def afk_misses():
    """Consecutive timeout misses before a manager is treated as AFK (Topic 14)."""
    try:
        return max(1, int(_cfg("hitfest.afk_misses", E.AFK_MISSES)))
    except (TypeError, ValueError):
        return E.AFK_MISSES


def afk_seconds():
    """Short shot clock used to fast-forward an AFK manager's remaining balls,
    one ball at a time — never a whole over on a single miss."""
    try:
        return max(1, int(_cfg("hitfest.afk_seconds", 2)))
    except (TypeError, ValueError):
        return 2


def _delivery_deadline(state, now):
    """Per-delivery committed deadline: a longer preparation window for the first
    ball of a manager's over, the shot clock for every subsequent delivery."""
    first = not (state.get("over") or [])
    return now + (E.PREP_SECONDS if first else E.SHOT_SECONDS)


def cmu_busy(user_db_id):
    """A live CMU match this manager is in (HitFest excluded), or ``None``.

    Global match protection: a manager already in any CMU gameplay mode cannot
    join or create a HitFest battle. Fails open — a lookup error must not block
    HitFest entry.
    """
    if not user_db_id:
        return None
    from database import get_session
    s = get_session()
    try:
        from handlers.match import _active_match_for_user
        return _active_match_for_user(s, user_db_id, include_events=True,
                                      include_hitfest=False)
    except Exception:
        logger.exception("HitFest forward lock lookup failed for %s", user_db_id)
        return None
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
        rows = [[btn(decl["menu"], f"fmt_{key}")] for key, decl in M.menu_modes()]
        ranked = state.get("ranked", False)
        rows.append([btn(("🏆 Ranked ✓" if ranked else "🏆 Ranked"), "ranked"),
                     btn(("🎮 Casual ✓" if not ranked else "🎮 Casual"), "casual")])
        rows.append([btn("📖 Rules", "rules"), btn("❌ Cancel", "cancel")])
    elif status == "registration":
        rows = [[btn("⚡ Join Battle","join",True),btn("Leave","leave",True)],
                [btn("▶ Start Battle","start",True)],
                [btn("📖 Rules","rules",True),btn("❌ Cancel","cancel",True)]]
    elif status in ("ready_check", "prediction"):
        # Before the first delivery each manager may reorder their own trio
        # (striker/non-striker/reserve) — a reorder, not a reroll — and mark ready.
        rows = [[btn("🔀 Batting Order","order",True),btn("✅ Ready","ready",True)],
                [btn("📖 Rules","rules",True)]]
    elif status == "active":
        rows = [[btn(shot, f"shot{i}") for i,shot in enumerate(E.SHOTS) if i in pair]
                for pair in ((0,1),(2,3),(4,5),(6,7))]
        if E.double_available(state):
            rows.append([btn("⚡ Double Trouble","double")])
        rows.append([btn("Auto play over","auto")])
    else:
        return None
    return InlineKeyboardMarkup(rows)


def _clock(secs):
    secs = max(0, int(secs))
    return f'{secs//60:02d}:{secs%60:02d}'


def _ovr(card):
    return int((card or {}).get("rating") or 0)


def _trio_label(p):
    """`Gayle 97 · de Villiers 98 · Devine 96` in the manager's batting order."""
    trio = p.get("trio")
    order = p.get("order") or [0, 1, 2]
    if not trio:
        star = (p.get("superstar") or {}).get("name")
        return f'🌟 {star}' if star else "trio pending"
    names = []
    for pos in order:
        if pos < len(trio):
            c = trio[pos]
            names.append(f'{c["name"]} {_ovr(c)}')
    return " · ".join(names)


def _bowler_label(s, rnd):
    """Real AI bowler name (+ style) prepared for a round, or ``''``."""
    sched = s.get("schedule") or []
    if sched:
        entry = sched[rnd % len(sched)]
        name, style = entry.get("name"), entry.get("style")
        return f'{name} ({style})' if style else (name or "")
    bowlers = s.get("bowlers") or []
    if bowlers:
        c = bowlers[rnd % len(bowlers)]
        return f'{c.get("name")} ({c.get("bowl_style")})'
    return ""


def _shot_hint(s, variation, length):
    """Suitability hint for the upcoming delivery (advisory, never a guarantee)."""
    try:
        from services import hitfest_tactics as T
        style = (E.round_bowler(s) or {}).get("bowl_style")
        return T.hint(variation, length, style)
    except Exception:
        return ""


def _striker_card_line(s, p, inn):
    """Compact striker/non-striker line: `🔴 Gayle* 24(12) · Devine 8(5)`."""
    trio = p.get("trio") or []
    def one(slot, mark):
        e = inn["bat"][slot]
        name = trio[e["i"]]["name"] if e["i"] < len(trio) else "—"
        return f'{name}{mark} {e["runs"]}({e["balls"]})'
    out = [f'🔴 {one(inn["strike"], "*")}']
    if inn["non_strike"] != inn["strike"] and not inn["bat"][inn["non_strike"]]["out"]:
        out[0] += f' · {one(inn["non_strike"], "")}'
    return out


def _ball_symbol(d):
    """Compact per-ball glyph for the over strip; an auto-played (timed-out or
    skipped) ball is tagged so manual and automatic play are distinguishable."""
    base = {"dot": "•", "wide": "WD", "noball": "NB", "wicket": "W",
            "lb": "LB"}.get(d["outcome"], d["outcome"])
    return base + ("ᵃ" if d.get("auto") else "")


def _scorecard_line(p):
    """`Alice 42 — Gayle 24(12), Devine 15(9)` from per-batsman round totals."""
    bats = E.batter_totals(p)
    if not bats:
        return ""
    detail = ", ".join(f'{t["name"]} {t["runs"]}({t["balls"]})'
                       for t in bats if t["balls"] or t["runs"])
    return f'   • {p["name"]} {E.total(p)} — {detail}' if detail else ""


def render(b):
    s, status = b["state"], b["status"]
    title = f'🏏 CMU HITFEST #{b["id"]}'
    lines = []
    if status == "setup":
        title = "🔥 CMU HITFEST"
        lines = ["One over. Maximum destruction.",
                 "Choose your battle format.",
                 f'Mode: {"🏆 Ranked" if s.get("ranked") else "🎮 Casual"}']
    elif status == "cancelled":
        lines = [s.get("blocked_reason") or "Battle cancelled."]
    elif status == "expired":
        lines = ["Battle expired."]
    else:
        mode_label = M.get(s.get("format", ""))
        banner = (mode_label["label"].upper() + " EDITION") if mode_label else f'{s["mode"].upper()} • {s["overs"]} overs'
        base = f'{s["mode"].upper()} • {s["overs"]} overs • AI bowling'
        if status == "registration":
            owner_name = next((p["name"] for p in s["players"] if p["tg"] == s.get("owner")), "Host")
            lines = [banner,
                     f'👑 Host: {owner_name}',
                     f'👥 Participants: {len(s["players"])}/{max_participants()}',
                     f'⏱ Registration: {_clock(b["deadline"]-int(time.time()))} remaining',
                     'JOINED MANAGERS']
            for i, p in enumerate(s["players"], 1):
                tag = ' — Host' if p["tg"] == s.get("owner") else ''
                lines.append(f'{i}. {p["name"]}{tag}')
            lines.append('Six balls · Two wickets · Elite players'
                         + (' · 🏆 Ranked' if s.get("ranked") else ''))
        elif status in _PRE_PLAY:
            lines = [base, _PHASE_HEADLINE[status]]
            if status in ("ready_check", "prediction", "batting_order") and b["deadline"]:
                secs = max(0, b["deadline"] - int(time.time()))
                if secs:
                    lines.append(f'Starts in ~{secs}s')
            opp = _bowler_label(s, 0)
            if opp:
                lines.append(f'🎯 Round 1 bowler: {opp}')
            # Each manager's real 92+ power trio (striker · non-striker · reserve).
            for p in s["players"]:
                lines.append(f'👤 {p["name"]} — {_trio_label(p)}')
        elif status == "active":
            lines = [base]
            p = E.active(s)
            inn = s.get("innings")
            variation, length = E.next_delivery(s)
            bowler = _bowler_label(s, s["round"])
            hint = _shot_hint(s, variation, length)
            lines.append(f'Round {s["round"]+1}/{s["overs"]} • {p["name"]} batting')
            lines.append(f'🎯 {bowler} • {variation}' + (f' · {length}' if length else '')
                         + (f'  ({hint})' if hint else ''))
            if inn is not None:
                sc = _striker_card_line(s, p, inn)
                lines.extend(sc)
                lines.append(f'Innings: {inn["runs"]}/{inn["wkts"]} '
                             f'({inn["legal"]}/6 balls · extras {inn["extras"]})')
            else:   # v1/v2 record fallback
                lines.append(f'{E.total(p)}/{p["wickets"]} ({p["balls"]//6}.{p["balls"]%6})')
            lines.append("This over: " + (" · ".join(
                _ball_symbol(d) for d in s["over"]) or "—"))
            lines.append(f'⏱ {max(0,b["deadline"]-int(time.time())) if b["deadline"] else E.SHOT_SECONDS}s remaining')
            if E.is_afk(p, afk_misses()):
                lines.append('⏳ Auto-playing — manager away (missed deliveries).')
            if s["double"]:
                raw = sum(d["runs"] for d in s["over"])
                lines.append(f'⚡ Double Trouble: {raw}/10 • projected {raw+E.double_adjustment(raw)}')
            if s.get("last"):
                lines.append("Last turn: " + s["last"])
            lines.append("PROVISIONAL STANDINGS")
        else:
            lines = [base, _POST_HEADLINE.get(status, "Finalizing rewards…")]
        if status in _STANDINGS_STATUSES:
            for rank,p in E.standings(s):
                reward = f' • +{s.get("rewards",{}).get(str(p["user"]),0)} CXP' if status == "completed" else ""
                lines.append(f'{rank}. {p["name"]} — {E.total(p)}/{p["wickets"]} ({p["balls"]//6}.{p["balls"]%6}){reward}')
            # Individual batter scorecards + AI bowling figures (Topic 13).
            if status in ("results", "completed"):
                for p in s["players"]:
                    card = _scorecard_line(p)
                    if card:
                        lines.append(card)
                figs = E.bowling_figures(s)
                if figs:
                    lines.append("🎯 AI bowling: " + " · ".join(
                        f'{f["name"]} {f["wkts"]}/{f["runs"]}' for f in figs))
    fallback = "<b>" + html.escape(title) + "</b>\n" + "\n".join(html.escape(line) for line in lines)
    try:
        blocks = [R.heading(title,3)] + [R.paragraph(line) for line in lines]
    except Exception:
        blocks = None
    return blocks, fallback


async def publish(bot, b):
    # One canonical battle message: the rich card carries the native inline
    # keyboard (buttons outside the text), edited in place — never re-posted
    # per update, so there is a single source of truth and no duplicate lobbies.
    blocks, fallback = render(b)
    chat = b["chat"]
    markup = keyboard(b)
    mid = b["score"]
    if mid:
        try:
            if not await R.edit_rich_message(bot, chat, mid, blocks,
                                             reply_markup=markup, fallback_text=fallback):
                await bot.edit_message_text(fallback, chat_id=chat, message_id=mid,
                                            parse_mode="HTML", reply_markup=markup,
                                            disable_web_page_preview=True)
        except BadRequest as exc:
            low = str(exc).lower()
            if "not modified" in low:
                pass
            elif "not found" in low or "can't be edited" in low:
                mid = None   # message gone — re-post below
            else:
                raise
    if not mid:
        msg = await R.send_rich_message(bot, chat, blocks, fallback, reply_markup=markup)
        if not S.message_ids(b, score_message=msg.message_id):
            return
    values = {"rendered_revision": b["revision"]}
    if b["status"] == "active" and not b["deadline"]:
        # Start the delivery timer only now that usable controls are published,
        # and commit the delivery's identity (battle/round/participant/sequence/
        # revision/deadline/authorized manager) alongside it (Topic 14).
        now = int(time.time())
        deadline = _delivery_deadline(b["state"], now)
        b["state"]["delivery"] = E.delivery_ticket(
            b["state"], b["id"], b["revision"], deadline)
        values["deadline"] = deadline
        values["state_json"] = json.dumps(b["state"])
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
            # A battle is already live in this group — reopen/link it, never
            # spawn a second lobby.
            await show(context.bot,b)
            return
        creator = registered(update.effective_user)
        if not creator or protected(chat):
            await update.effective_message.reply_text("Register first, and wait until the current protected game ends.")
            return
        busy = cmu_busy(creator["user"])
        if busy is not None:
            await update.effective_message.reply_text(_busy_text(busy))
            return
        b = S.create(chat,update.effective_user.id,creator)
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
        # The canonical message carries the buttons; accept a stale control
        # message too so battles mid-flight across a deploy keep working.
        valid = q.message and q.message.message_id in {b["score"], b.get("control")} if b else False
        if not b or b["chat"] != chat or not valid:
            await q.answer("This control is no longer valid.",show_alert=True)
            return
        state,status = b["state"],b["status"]
        if action == "rules":
            await q.answer(RULES_SHORT, show_alert=True)
            return
        if status == "active" and uid != E.active(state)["tg"]:
            await q.answer("🔒 These batting controls belong to "+E.active(state)["name"],show_alert=True)
            return
        if status in ("setup","registration") and action not in ("join","leave") and uid != state["owner"]:
            await q.answer("🔒 Only the battle creator can do this.",show_alert=True)
            return
        if status not in ("registration","ready_check","prediction") and revision != b["revision"]:
            await q.answer("Old control. Use the latest buttons.",show_alert=True)
            return
        now = int(time.time())
        if not b["deadline"] or now >= b["deadline"]:
            await q.answer("This turn or lobby has expired.",show_alert=True)
            return
        if status == "setup" and action.startswith("fmt_"):
            key = action[4:]
            if not M.is_enabled(key):
                await q.answer("That format isn't available.",show_alert=True)
                return
            if protected(chat):
                await q.answer("Another game is active.",show_alert=True)
                return
            mode, overs = M.params(key)
            state.update(format=key, mode=mode, overs=overs)
            # Open registration for the configured window (admin-editable, 90s default).
            ok=S.save(b,"registration",now+reg_seconds())
        elif status == "setup" and action in ("ranked","casual"):
            # Ranked/Casual is a config flag on the one battle, never a new lobby.
            state["ranked"] = (action == "ranked")
            ok=S.save(b)
        elif status in ("ready_check","prediction") and action=="order":
            # Reorder your OWN trio before the first delivery (cycle, not reroll).
            p = next((x for x in state["players"] if x["tg"]==uid), None)
            if not p or not p.get("trio"):
                await q.answer("You're not batting in this battle.",show_alert=True)
                return
            order = p.get("order") or [0,1,2]
            p["order"] = order[1:]+order[:1]
            p["superstar"] = p["trio"][p["order"][0]]
            ok=S.save(b)
        elif status in ("ready_check","prediction") and action=="ready":
            p = next((x for x in state["players"] if x["tg"]==uid), None)
            if not p:
                await q.answer("You're not in this battle.",show_alert=True)
                return
            p["ready_set"]=True
            ok=S.save(b)
        elif status in ("setup","registration") and action=="cancel":
            ok=S.save(b,"cancelled",0)
        elif status=="registration" and action=="join":
            p=registered(q.from_user)
            if not p:
                await q.answer("Register as a CMU manager first.",show_alert=True)
                return
            if any(x["tg"]==uid for x in state["players"]):
                await q.answer("You're already in this battle.",show_alert=True)
                return
            if len(state["players"])>=max_participants():
                await q.answer("This battle is full.",show_alert=True)
                return
            busy = cmu_busy(p["user"])
            if busy is not None:
                await q.answer(_busy_text(busy),show_alert=True)
                return
            p["joined_at"]=now
            state["players"].append(p)
            # Auto-start the moment the lobby fills, if play can run.
            if len(state["players"])>=max_participants() and not protected(chat):
                ok=S.begin(b,now)
            else:
                ok=S.save(b)
        elif status=="registration" and action=="leave":
            leaving = next((p for p in state["players"] if p["tg"]==uid), None)
            if not leaving:
                await q.answer("You're not in this battle.",show_alert=True)
                return
            state["players"]=[p for p in state["players"] if p["tg"]!=uid]
            if not state["players"]:
                # Host (and everyone) gone — close the lobby, free the slot.
                ok=S.save(b,"cancelled",0)
            else:
                if uid==state.get("owner"):
                    # Host left: hand the lobby to the next participant.
                    state["owner"]=state["players"][0]["tg"]
                ok=S.save(b)
        elif status=="registration" and action=="start":
            if uid != state.get("owner"):
                await q.answer("🔒 Only the host can start the battle.",show_alert=True)
                return
            if len(state["players"])<2 or protected(chat):
                await q.answer("Need two players and no protected game.",show_alert=True)
                return
            ok=S.begin(b,now)
        elif status=="active" and action=="double" and E.double_available(state):
            state["double"]=True
            E.active(state)["double_used"]=True
            ok=S.save(b)
        elif status=="active" and (action=="auto" or action in [f"shot{i}" for i in range(len(E.SHOTS))]):
            # Steps 1–3 (ownership, battle+revision, deadline) are validated
            # above. Spectators and admins are rejected by the ownership guard —
            # only the authorised manager reaches here. Resolve + persist exactly
            # this one delivery (steps 4–9); publish commits the next (step 10).
            if action=="auto":
                E.auto_over(state)              # the manager's own choice to skip ahead
            else:
                E.simulate(state,E.SHOTS[int(action[4:])], source="manual")
            # Over complete → next manager. Otherwise reset the clock to 0 so the
            # NEXT delivery gets a fresh per-ball timer stamped at publish — a
            # played ball never leaves a whole-over timer running.
            ok=S.advance(b,now) if E.over_done(state) else S.save(b,"active",0)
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
        # A missed delivery: auto-play ONLY this ball (marked auto-played) and
        # continue — never auto-play the rest of the over for one miss.
        state = b["state"]
        E.auto_delivery(state, source="timeout")
        if E.over_done(state):
            S.advance(b, now)
        else:
            # Configurable AFK handling: after repeated misses fast-forward the
            # manager's remaining balls on a short clock, still one at a time and
            # each marked auto-played; otherwise give a fresh full shot clock so a
            # returning manager keeps control of the next delivery.
            afk = E.is_afk(E.active(state), afk_misses())
            S.save(b, "active", (now + afk_seconds()) if afk else 0)
    elif st in ("results", "rewarding", "awards"):
        S.next_phase(b, now)                       # async reward/award tail
    elif st == "interrupted":
        S.transition(b, "recovery", 0)
    elif st == "recovery":
        # Resume live play if it had already started; otherwise close safely. A
        # fresh per-delivery timer is stamped at publish (deadline 0 → re-stamp).
        if b["state"].get("started"):
            S.transition(b, "active", 0)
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
