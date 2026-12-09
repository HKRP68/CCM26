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
    action = {"aioff": "off", "aion": "on", "aistatus": "status"}.get(name)
    if name == "aicontrol":
        action = args[0] if len(args) == 1 else ("status" if not args else None)
    if action not in ("on", "off", "status") or (name != "aicontrol" and args):
        await msg.reply_text("Usage: /aioff | /aion | /aistatus")
        return
    try:
        retired = None
        if action != "status":
            retired = await asyncio.to_thread(ai_control.set_enabled, Q._path(), action == "on", user.id)
        state = await asyncio.to_thread(ai_control.status, Q._path())
        from engine import context_commentary as C
        configured = Q.configured() and C.enabled()
        effective = state["enabled"] and configured
        heading = "🟢 AI ENABLED" if effective else "🔴 AI DISABLED"
        lines = [heading, "", "Scope: all paid AI services on the shared queue.",
                 "Runtime switch: " + ("ON" if state["enabled"] else "OFF"),
                 "Deployment flags: " + ("ON" if configured else "OFF")]
        if not configured:
            lines.append("Existing deployment settings must permit AI; this command cannot override them.")
        if retired is not None and action == "off":
            lines += [f"Queued/running jobs retired: {retired}",
                      "Already dispatched API requests may finish or incur charges."]
        if state["changed_at"]:
            lines.append("Updated: " + datetime.fromtimestamp(state["changed_at"], timezone.utc).strftime("%Y-%m-%d %H:%M UTC"))
        lines += ["", "Normal matches, local commentary, scorecards and statistics are unchanged.",
                  "/aion — enable  |  /aioff — disable  |  /aistatus — status"]
        await msg.reply_text("\n".join(lines))
    except Exception:
        logger.warning("AI control unavailable", exc_info=True)
        await msg.reply_text("AI control unavailable. Could not confirm the requested state. Check the shared AI queue and worker deployment.")
