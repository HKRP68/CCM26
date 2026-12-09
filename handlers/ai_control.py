"""Private, explicitly configured bot-admin controls for paid AI."""
import asyncio
import logging
from datetime import datetime, timezone

from services import ai_control, commentary_ai as Q
from services.admin_ids import is_bot_admin, configured_owner_ids

logger = logging.getLogger(__name__)


def authorized(user_id):
    owners = configured_owner_ids()
    return user_id in owners if owners else is_bot_admin(user_id)


async def command(update, context):
    msg, user, chat = update.effective_message, update.effective_user, update.effective_chat
    if not msg or not user or not chat:
        return
    if chat.type != "private" or not authorized(user.id):
        await msg.reply_text("This command is restricted to the bot owner in private chat.")
        return
    name = msg.text.split()[0].split("@")[0].lstrip("/").lower()
    args = [x.lower() for x in context.args]
    action = {"aioff": "off", "aion": "on", "aistatus": "status", "aicommentary": "commentary"}.get(name)
    if name == "aicontrol":
        action = args[0] if len(args) == 1 else ("status" if not args else None)
    if action not in ("on", "off", "status", "commentary") or (name != "aicontrol" and args):
        await msg.reply_text("Usage: /aioff | /aion | /aicommentary | /aistatus")
        return
    try:
        retired = None
        if action != "status":
            retired = await asyncio.to_thread(ai_control.set_mode, Q._path(), action, user.id)
        state = await asyncio.to_thread(ai_control.status, Q._path())
        from engine import context_commentary as C
        configured = Q.configured() and C.enabled()
        from services import tournament_director as D
        effective = state["enabled"] and configured
        commentary = effective
        director = await asyncio.to_thread(D.enabled)
        mode = state["mode"]
        heading = ("🟢 ALL AI ENABLED" if mode == "on" and effective else
                   "🎙 COMMENTARY ONLY" if mode == "commentary" and effective else "🔴 AI DISABLED")
        lines = [heading, "", "Runtime mode: " + mode.upper(),
                 "Deployment flags: " + ("ON" if configured else "OFF"),
                 "AI ball-by-ball commentary: " + ("ON" if commentary else "OFF"),
                 "Paid window: " + ("last 2 overs per innings" if mode == "commentary" and commentary else
                                    "existing last 6 overs per innings" if commentary else "none"),
                 "CMU GPT / AI Coach / AI Studio / AI Press: " + ("ON" if director else "OFF"),
                 "AI previews / reviews / stats / news: " + ("ON" if director else "OFF")]
        if not configured:
            lines.append("Existing deployment settings must permit AI; this command cannot override them.")
        if retired is not None and action in ("off", "commentary"):
            lines += [f"Queued/running jobs retired: {retired}",
                      "Already dispatched API requests may finish or incur charges."]
        if state["changed_at"]:
            lines.append("Updated: " + datetime.fromtimestamp(state["changed_at"], timezone.utc).strftime("%Y-%m-%d %H:%M UTC"))
        lines += ["", "Normal matches, local commentary, scorecards and statistics are unchanged.",
                  "/aicommentary — commentary only\n/aion — all AI  |  /aioff — all off\n/aistatus — status"]
        await msg.reply_text("\n".join(lines))
    except Exception:
        logger.warning("AI control unavailable", exc_info=True)
        await msg.reply_text("AI control unavailable. Could not confirm the requested state. Check the shared AI queue and worker deployment.")
