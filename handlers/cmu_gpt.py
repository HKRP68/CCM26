"""Telegram CMU GPT commands, using nonblocking shared queue and access checks."""
import asyncio
import logging
import re
from html import escape
from services import cmu_gpt as H
logger=logging.getLogger(__name__)

COMMANDS={"cmugpt":"gpt","aicoach":"coach","aixi":"xi","aiscout":"scout","aiopposition":"opposition",
    "aitactical":"tactical","aiteamweek":"teamweek","aifantasy":"fantasy","aitransfer":"transfer",
    "aipitch":"pitch","aihistory":"history","aifan":"fan","airules":"rules","aiaudit":"audit",
    "aiadmin":"admin","aideveloper":"developer","aistudio":"studio","aipress":"press"}
DEFAULTS={"coach":"Give a detailed franchise improvement plan.","xi":"Explain the best verified playing XI.",
    "teamweek":"Select and explain the weekly candidates.","studio":"Host a weekly cricket studio discussion.",
    "press":"Create a fictional interview about the latest recorded match.","admin":"Summarize tournament progress and priorities.",
    "audit":"Audit the recorded fixture consistency.","rules":"Explain the current tournament rules."}

def parse(text):
    text=text.strip()
    tid=team=None
    m=re.match(r"^#(\d+)\s*",text)
    if m: tid=int(m.group(1));text=text[m.end():]
    m=re.match(r"^team:(\d+)\s*",text,re.I)
    if m: team=int(m.group(1));text=text[m.end():]
    return tid,team,text.strip()

def prepare(mode,actor,chat,group,tid,team,question):
    from database import get_session
    from services import cmu_gpt_evidence as E,tournament_director as D
    if not D.enabled(): return None,"AI services are currently disabled or unavailable."
    with get_session() as db:
        choices=E.resolve(db,mode,actor,chat,group,tid,team)
        if not choices and mode=="gpt" and tid is None:
            return (0,None,H.submit(0,mode,question,[])),""
        if len(choices)>1 and mode=="press" and tid is None:
            latest=E.latest_press_choice(db,choices,question)
            if latest is not None:
                choices=[latest]
        if len(choices)!=1:
            if not choices:
                if mode in H.OWNER:
                    return None,"No active franchise is assigned to this Telegram account. Use the bot's private chat with the franchise owner/co-owner account."
                if mode in H.ADMIN:
                    return None,"No accessible active tournament. Administrator commands require a verified administrator in the bot's private chat."
                return None,"No accessible active tournament for this public command. Use the official tournament group or an active published league; franchise owners can also use their private bot chat. No owner/admin permission is required for public modes."
            return None,"Choose a tournament/team: "+"; ".join(f"#{t.id}"+(f" team:{x.id}" if x else "")+" "+t.name+(f" / {x.name}" if x else "") for t,x in choices[:10])
        tour,owned=choices[0]
        if not D.remember(tour.id,"active"): return None,"AI queue unavailable."
        facts=E.db_facts(db,tour,owned,mode,question)
        audience="owner" if mode in H.OWNER else "admin" if mode in H.ADMIN else "public"
        key=H.submit(tour.id,mode,question,facts,audience)
        return (tour.id,owned.id if owned else None,key),""

def still_allowed(mode,actor,chat,group,tid,team):
    if tid==0: return mode=="gpt"
    from database import get_session
    from services import cmu_gpt_evidence as E
    with get_session() as db:
        a,b=E.authorized(db,mode,tid,actor,chat,group,team)
        return a is not None

def chunks(text,limit=3000):
    while text:
        if len(text)<=limit:
            yield text;return
        n=text.rfind("\n",0,limit)
        if n<limit//2: n=text.rfind(" ",0,limit)
        if n<limit//2: n=limit
        yield text[:n]
        text=text[n:].lstrip()

async def command(update,context):
    msg=update.effective_message
    user=update.effective_user
    chat=update.effective_chat
    if not msg or not user or not chat: return
    name=msg.text.split()[0].split("@")[0].lstrip("/").lower()
    mode=COMMANDS.get(name)
    if not mode:return
    group=chat.type!="private"
    if group and mode in H.OWNER|H.ADMIN:
        await msg.reply_text("Use this command in the bot's private chat. Franchise and administrator reports are never posted in a group.")
        return
    tid,team,q=parse(" ".join(context.args))
    # A bare command displays notice first, including owner/admin commands.
    # Explicit question text is required to send information to the provider.
    if not q:
        example=DEFAULTS.get(mode,"Ask your question in any language.")
        await msg.reply_text(f"/{name} <question> — any language. Example: /{name} {example}\nOptional scope: #tournament_id team:team_id. Questions and selected evidence go to the configured AI provider; do not include private information or credentials.")
        return
    if len(q)>H.MAX_QUESTION:
        await msg.reply_text("Question exceeds 1000 characters.");return
    actor,chat_id=user.id,chat.id
    pending=f"cmu_ai_pending:{actor}"
    if context.bot_data.get(pending):
        await msg.reply_text("Your previous AI request is still processing.");return
    context.bot_data[pending]=True
    async def work():
        try:
            result,error=await asyncio.to_thread(prepare,mode,actor,chat_id,group,tid,team,q)
            if not result:
                await msg.reply_text(error);return
            tour_id,own_id,key=result
            if not key:
                await msg.reply_text("AI queue or token budget unavailable.");return
            sent=await msg.reply_text(H.MODES[mode][0]+" · analysing\nAI provider receives the question and selected evidence. No gameplay changes.")
            audience="owner" if mode in H.OWNER else "admin" if mode in H.ADMIN else "public"
            for _ in range(60):
                await asyncio.sleep(3)
                value=await asyncio.to_thread(H.poll,key,audience)
                if value["status"]=="pending":continue
                if not await asyncio.to_thread(still_allowed,mode,actor,chat_id,group,tour_id,own_id):
                    await sent.edit_text("AI report unavailable: scope or access changed.");return
                if value["status"]!="ready":
                    await sent.edit_text("AI response unavailable. No automatic retry.");return
                header=H.MODES[mode][0]+"\n"+("Fictional CMU simulation script." if mode in ("press","studio") else "AI interpretation · "+value["knowledge"])+"\n\n"
                parts=list(chunks(header+value["answer"]))
                await sent.edit_text(parts[0])
                for part in parts[1:]:
                    await context.bot.send_message(chat_id,part)
                if value["evidence"]:
                    source="\n".join(value["evidence"][:10])
                    await context.bot.send_message(chat_id,"<b>Referenced records</b>\n<blockquote expandable>"+escape(source[:2300])+"</blockquote>",parse_mode="HTML")
                return
            await sent.edit_text("AI response not ready within the delivery window. No automatic retry.")
        except Exception:
            logger.warning("CMU GPT Telegram request unavailable",exc_info=True)
            try: await msg.reply_text("AI request unavailable.")
            except Exception: pass
        finally:
            context.bot_data.pop(pending,None)
    try: context.application.create_task(work())
    except Exception: context.bot_data.pop(pending,None)

async def menu(update,context):
    msg=update.effective_message
    if not msg:return
    from services import tournament_director as D
    if not await asyncio.to_thread(D.enabled):
        await msg.reply_text("AI services are currently disabled or unavailable.")
        return
    lines=["CMU AI CENTRE","Ask in any language. AI suggestions are advisory; questions are sent to the configured provider.",""]
    for cmd,mode in COMMANDS.items():
        lines.append(f"/{cmd} — {H.MODES[mode][0]}"+(" (private owner)" if mode in H.OWNER else " (private admin)" if mode in H.ADMIN else ""))
    lines.append("\nOptional: #tournament_id team:team_id question. Do not submit passwords, API keys or personal information.")
    await msg.reply_text("\n".join(lines))

def register(app):
    from telegram.ext import CommandHandler
    from handlers.ai_control import command as ai_control_command
    app.add_handler(CommandHandler(["aioff", "aion", "aistatus", "aicontrol", "aicommentary"], ai_control_command))
    app.add_handler(CommandHandler("aicentre",menu))
    app.add_handler(CommandHandler(list(COMMANDS),command))
