"""Telegram captain decisions for ISPL. The existing match lock and clock own each turn."""
import asyncio
import logging

from telegram import InlineKeyboardButton

from services import ispl

log = logging.getLogger(__name__)


def button(s, label, action, value=1):
    token = f'cipl_isp_{s["match_id"]}_{s["innings"]}_{s["current_over"]}_{action}_{value}'
    return InlineKeyboardButton(label, callback_data=token)


def status(s):
    data = ispl.innings(s)
    n = s["current_over"]
    outside = 2 if n <= 2 else 3 if n == data["powerplay"] else 5
    lines = [f'ISPL · O{n} · {outside} outside · Bat PP O{data["powerplay"]}']
    lines.append(("Tape ball ON" if n in data["tape"] else "Regular ball")
                 + f' · Tape used {len(data["tape"])}/2 · 9s × {data["nines"]}')
    c = data["challenge"]
    if c and "actual" not in c:
        lines.append(f'50/50 · O{c["over"]} · Make {c["target"]}+')
    return lines


def challenge_card(s):
    from handlers import cipl_play as cp
    draft = ispl.innings(s).get("draft", {})
    n = draft.get("over")
    rows = []
    text = (f'🏏 <b>ISPL · Strategic timeout</b> · {s["total_runs"]}/{s["total_wickets"]}\n'
            f'{cp._mention_tg(s, s["bat_user_tg"])}, call your 50/50 over.\n'
            "Reach the target to gain half the over’s runs. Miss it and lose half.\n")
    if n is None:
        text += "Choose an over. The default is over 8, target 16, defence picks the bowler."
        rows.append([button(s, f"Over {i}", "over", i) for i in (6, 7, 8)
                     if ispl.candidates(s, i)])
    elif "rid" not in draft:
        text += f"Over {n} · Pick the bowler to face."
        for p in ispl.candidates(s, n):
            rows.append([button(s, p["name"], "bowler", p["roster_id"])])
    else:
        text += f"Over {n} · Choose your target (minimum 16)."
        for start in range(16, 55, 5):
            rows.append([button(s, str(i), "target", i)
                         for i in range(start, min(start + 5, 55))])
    rows.append([button(s, "Use default", "default")])
    return text, rows


async def before_bowler(context, mid, s):
    from handlers import cipl_play as cp
    ispl.prepare(s)
    if ispl.needs_call(s):
        if not cp._bot_bats(s):
            text, rows = challenge_card(s)
            try:
                await cp._edit_action_message(context, s, text, rows, extras=False)
                delivered = True
            except Exception as exc:
                cp._flag_chat_unreachable(s, exc)
                log.exception("ISPL challenge prompt failed for %s", mid)
                delivered = False
            await cp._mark_prompt_delivered(context, mid, s, delivered, cp.A_PICK_CIPL_BOWLER)
            return True
        pool = ispl.candidates(s, 7)
        if pool:
            ispl.call(s, 7, 16, min(pool, key=lambda p: p.get("bowl_rating", 0))["roster_id"])
        else:
            ispl.call(s)
    n = s["current_over"]
    if cp._bot_bowls(s) and n in (2, 10) and ispl.available(s, False):
        ispl.activate(s, False)
    if cp._bot_bats(s) and n == 7 and ispl.available(s, True):
        ispl.activate(s, True)
    return False


def decide(s, action, value):
    if action in ("pp", "tape"):
        ispl.activate(s, action == "pp")
        return
    if not ispl.needs_call(s):
        raise ValueError("This challenge is already set.")
    d = ispl.innings(s).setdefault("draft", {})
    if action == "default":
        ispl.call(s)
    elif action == "over" and not d and value in (6, 7, 8) and ispl.candidates(s, value):
        d["over"] = value
    elif (action == "bowler" and "over" in d and "rid" not in d
          and value in {p["roster_id"] for p in ispl.candidates(s, d["over"])}):
        d["rid"] = value
    elif action == "target" and "rid" in d and 16 <= value <= 54:
        ispl.call(s, d["over"], value, d["rid"])
    else:
        raise ValueError("Use the latest challenge card.")


async def captain_callback(update, context):
    from handlers import cipl_play as cp
    q = update.callback_query
    try:
        _, _, mid, inn, over, action, value = q.data.split("_")
        mid, inn, over, value = map(int, (mid, inn, over, value))
    except ValueError:
        await q.answer("Invalid choice.")
        return
    async with cp.get_match_lock(mid):
        s = await cp._gs(context, mid)
        expected = {"pp": cp.A_PICK_BAT_APPROACH, "tape": cp.A_PICK_BOWL_APPROACH}.get(
            action, cp.A_PICK_CIPL_BOWLER)
        if (not s or not s.get("ispl") or s.get("recovery_quarantine")
                or (inn, over) != (s["innings"], s["current_over"])
                or (q.message.chat.id, q.message.message_id) != (s["chat_id"], s.get("action_msg_id"))
                or cp._super_over_active(context, mid) or cp.medical.pending(s)
                or await cp._get_next_action(context, mid) != expected
                or await asyncio.to_thread(cp._match_row_status, mid) not in ("active", "playing", "in_progress")):
            await q.answer("This turn is over.")
            return
        if q.from_user.id != s["bowl_user_tg" if action == "tape" else "bat_user_tg"]:
            await q.answer("Only the acting captain can choose.")
            return
        try:
            decide(s, action, value)
        except ValueError as exc:
            await q.answer(str(exc))
            return
        try:
            await q.answer()
        except Exception:
            log.debug("Expired ISPL callback acknowledgement", exc_info=True)
        try:
            cp._cancel_timer(context, mid)
            await cp._ss(context, mid, s, next_action=expected)
            if action == "pp":
                await cp._prompt_bat_approach(context, mid, s)
            elif action == "tape":
                await cp._prompt_bowl_approach(context, mid, s)
            else:
                await cp._prompt_bowler(context, mid, s, first=True)
        except Exception:
            await cp._recover_from_error(context, mid, "ISPL captain choice")
