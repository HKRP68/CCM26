"""Private admin Telegram control centre; the recorder remains send-only."""
import asyncio
import logging
from services import recorder_control as C

logger = logging.getLogger(__name__)


def _id(token):
    token = token.lstrip("#")
    value = int(token)
    if not -2147483648 <= value <= 2147483647 or not value:
        raise ValueError("Invalid archive ID")
    return value


async def command(update, context):
    from services.admin_ids import is_bot_admin
    msg, user, chat = update.effective_message, update.effective_user, update.effective_chat
    if not msg or not user or not chat or chat.type != "private" or not is_bot_admin(user.id):
        return
    cmd = msg.text.split()[0].split("@")[0].lower().lstrip("/")
    args = context.args or []
    try:
        if cmd in ("recorderlive", "recorderstuck"):
            before = _id(args[0]) if args else None
            rows = await asyncio.to_thread(C.registry, 100, before=before)
            shown = [r for r in rows if cmd == "recorderlive" or r["status"] in
                ("quarantined","review_stale","missing_checkpoint","invalid_checkpoint","delivery_unconfirmed")]
            lines = ["CMU MATCH REGISTRY", "Stale means review required, not confirmed stuck."]
            lines += [f"#{r['id']} • {r['status']} • {r['team']} {r['runs'] if r['runs'] is not None else '?'}/{r['wickets'] if r['wickets'] is not None else '?'}" for r in shown[:30]]
            if rows:
                lines += [f"Next page: /{cmd} {shown[29]['id'] if len(shown)>30 else rows[-1]['id']}"]
            if not shown:
                lines += ["No matching records on this page."]
        elif cmd == "recorderfailed":
            rows = await asyncio.to_thread(C.failed)
            lines = ["RECORDER FAILED JOBS"] + [f"#{r['id']} {r['key']} • {r['error']} • attempts {r['attempts']}" for r in rows]
            if not rows:
                lines.append("No failed jobs.")
        elif cmd in ("recorderstats","recorderbackup"):
            health = await asyncio.to_thread(C.worker_health)
            lines = ["CMU RECORDER CONTROL", f"Worker heartbeat online: {health['online']}",
                     f"Verified external backup receipts: {health['backup_receipts'] if health['backup_receipts'] is not None else 'unavailable'}"]
            lines += [f"Worker {r['worker_id'][:8]} • {r['status']} • heartbeat {r['age_seconds']}s ago • backup {r['backup_status']}" for r in health["workers"][:10]]
            if cmd == "recorderstats":
                lines += [f"{r['kind']} / {r['status']}: {r['count']}" for r in await asyncio.to_thread(C.queue_stats)]
        elif cmd in ("recorderfind", "recorderaudit"):
            if len(args)!=1:
                raise ValueError(f"Usage: /{cmd} <MatchID>")
            result = await asyncio.to_thread(C.audit, _id(args[0]))
            lines = [f"ARCHIVE #{result['id']}", f"Status: {result['status']}",
                     f"Final evidence verified: {result['final_valid']}",
                     f"Official scorecard present: {result['card_present']}"]
            if not result["exists"]:
                lines.append("No matching database or recorder records.")
            lines += result["issues"][:15]
            jobs = sorted(result["jobs"], key=lambda j: (not j["key"].startswith("FINAL-"), j["key"]))
            for j in jobs[:20]:
                lines.append(f"{j['key']} • {j['status']} • {j['error'] or '—'}")
                if j["status"] == "sent" and j["chat_id"] and j["message_id"]:
                    raw = str(j["chat_id"])
                    if raw.startswith("-100"):
                        lines.append(f"https://t.me/c/{raw[4:]}/{j['message_id']}")
            lines += [f"Total recorded jobs: {len(jobs)}"]
        elif cmd in ("recorderretry","recorderrecover"):
            if not args:
                raise ValueError(f"Usage: /{cmd} <MatchID> [CONFIRM]")
            mid = _id(args[0])
            if len(args)!=2 or args[1]!="CONFIRM":
                evidence = await asyncio.to_thread(C.audit, mid)
                await msg.reply_text(f"Match #{mid}: {evidence['status']}. "
                    + ("Retry failed archive jobs only. " if cmd=="recorderretry" else
                       "Official tournament recovery may repair accounting if evidence passes validation. ")
                    + f"To authorize: /{cmd} {mid} CONFIRM")
                return
            if cmd=="recorderretry":
                count = await asyncio.to_thread(C.retry_failed, mid, user.id)
                lines = [f"#{mid}: {count} failed artifact jobs requeued. No accounting replay."]
            else:
                if mid <= 0:
                    raise ValueError("Event archive IDs cannot use tournament recovery.")
                from handlers.tournament_recovery import recovermatch_handler
                await recovermatch_handler(update, context, resolved_mid=mid)
                return
        else:
            return
        await msg.reply_text("\n".join(lines)[:3900], disable_web_page_preview=True)
    except ValueError as exc:
        await msg.reply_text(str(exc)[:200])
    except Exception as exc:
        logger.warning("Recorder admin command failed: %s",type(exc).__name__)
        await msg.reply_text("Recorder control query failed. Check service logs.")


def register(app):
    from telegram.ext import CommandHandler
    app.add_handler(CommandHandler(["recorderlive","recorderstuck","recorderfailed",
        "recorderfind","recorderaudit","recorderretry","recorderrecover","recorderbackup",
        "recorderstats"], command))
