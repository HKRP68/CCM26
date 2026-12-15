"""Group-only tournament commands and hidden callback selections."""
import asyncio
import html
import logging
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import CommandHandler, CallbackQueryHandler, filters
from handlers.hitfest import registered
from services import hitsix_tournament as E, hitsix_tournament_service as S, rich_message as R

logger=logging.getLogger(__name__)


def name(s,tg):
    return E.player(s,tg)["name"] if tg is not None else "AI"


def team(s,t):
    if s["mode"]=="survival":
        return name(s,int(t))
    return s.get("origins",{}).get(str(t),{}).get("name") or s.get("team_names",{}).get(str(t)) or f'Team {t}'


def card(b):
    s=b["state"]
    title=f'🏆 HITSIX · {s.get("title",s["mode"].upper())} #{b["id"]}'
    lines=[]
    blocks=[R.heading(title,3)]
    def line(x,bold=False):
        lines.append(x)
        blocks.append(R.paragraph(R.bold(x) if bold else x))
    markup=None
    if s["status"]=="registration":
        line(f'{len(s["players"])}/{s["size"]*s["count"]} registered · /htlive to refresh')
        rows=[[R.cell("Manager",header=True),R.cell("Team",header=True)]]
        for p in s["players"]:
            t="Solo" if s["mode"]=="survival" else "Draft pool" if p["team"]==0 else team(s,p["team"])
            rows.append([R.cell(p["name"]),R.cell(t)])
            lines.append(p["name"]+" · "+t)
        blocks.append(R.details("▸ Registered managers",[R.table(rows,compact=True,striped=True)]))
        if s["mode"]=="franchise":
            line("/htjoin · consent to draft | /htcaptain <team>")
        elif s["mode"]=="worldcup":
            line(f'/htcupjoin {b["id"]} in your own group')
            line("First entrant for each group must be a group administrator.")
        else:
            line("/htjoin" if s["mode"]=="survival" else f'/htjoin <team 1–{s["count"]}>')
        line("/htleave · /htstart (host) · /htcancel (host)")
    elif s["status"]=="draft":
        t=s["draft_queue"][0]
        line(f'{team(s,t)} · Captain {name(s,s["captains"][str(t)])}',True)
        line("120s to pick a consenting manager")
        rows=[[R.cell("Manager",header=True),R.cell("Pick ID",header=True)]]
        for p in s["players"]:
            if p["team"]==0:
                rows.append([R.cell(p["name"]),R.cell(str(p["tg"]))])
                lines.append(f'{p["name"]} · {p["tg"]}')
        blocks.append(R.table(rows,compact=True,striped=True))
        line("/htpick <ID> or reply to a consenting manager with /htpick")
    elif s["status"]=="paused":
        line("⏸ Gameplay paused · awaiting organizer release",True)
        line(f'Fixture {s["fixture_no"]} · Saved ball {s["seq"]}')
        if s.get("resume_at"):
            from datetime import datetime, timezone
            line("Scheduled release: "+datetime.fromtimestamp(s["resume_at"],timezone.utc).strftime("%d %b %Y %H:%M UTC"))
    elif s["status"]=="active":
        line(f'Round {s["round"]} · Fixture {s["fixture_no"]}' if s["phase"]!="survival" else f'Round {s["round"]} · {len(s["survivors"])} survivors')
        if s.get("match") and s["phase"]!="survival":
            m=s["match"]
            rows=[[R.cell("Team",header=True),R.cell("Runs",header=True,align="right"),R.cell("W",header=True,align="right")]]
            current=str(E.player(s,s["batter"])["team"])
            for t,r in m["scores"].items():
                w=m["wickets"][t]
                if t==current:
                    r+=sum(int(x) for x in s["over"] if x!="W")
                    w+=s["over"].count("W")
                rows.append([R.cell(team(s,t)),R.cell(str(r),align="right"),R.cell(str(w),align="right")])
                lines.append(f'{team(s,t)}: {r}/{w}')
            blocks.append(R.table(rows,compact=True,striped=True))
        if s.get("last"):
            d=s["last"]
            line(f'Last: {name(s,d["batter"])} · {d["delivery"]} vs {d["shot"]} → {d["outcome"]}',True)
        over=s["over"]
        line(f'{name(s,s["batter"])} · {sum(int(x) for x in over if x!="W")}/{over.count("W")} ({len(over)//6}.{len(over)%6})',True)
        line(" · ".join(over+["○"]*(6-len(over))))
        blocks.append(R.divider())
        for role,emoji,who in (("bat","🏏",s["batter"]),("bowl","🎯",s["bowler"])):
            status="Prepared delivery" if who is None else "✓ Locked" if role in s["locked"] else "Choose shot" if role=="bat" else "Choose delivery"
            n=name(s,who)
            blocks.append(R.paragraph([emoji+" ",R.mention(n,who) if who is not None and not over else n," — "+status]))
            lines.append(f'{emoji} {n} — {status}')
        line("40s per ball · /htlive to reopen")
        def buttons(role,items):
            return [[InlineKeyboardButton(x,callback_data=f'hxt:{b["id"]}:{s["seq"]}:{role}:{i}') for i,x in enumerate(items) if i in group]
                    for group in [range(j,min(j+4,len(items))) for j in range(0,len(items),4)]]
        keys=[]
        if "bat" not in s["locked"]:
            keys+=buttons("bat",E.SHOTS)
        if s["bowler"] is not None and "bowl" not in s["locked"]:
            keys+=buttons("bowl",E.BOWLS)
        if keys:
            markup=InlineKeyboardMarkup(keys)
    else:
        line("FINAL RESULT" if s["status"]=="completed" else "EVENT CANCELLED",True)
        if s["winner"]:
            line("👑 "+", ".join(team(s,t) for t in s["winner"]),True)
        if s["note"]:
            line(s["note"])
        line(f'{len(s["fixtures"])} completed fixtures · {len(s["records"])} deliveries')
        line("/httable · /htrecord")
    fallback="<b>"+html.escape(title)+"</b>\n"+"\n".join(html.escape(x) for x in lines)
    # send_rich_message splits oversized HTML at line boundaries; keep every pick ID.
    return blocks,fallback,markup


async def show(bot,b):
    if b is None:
        return
    blocks,fallback,markup=card(b)
    await R.send_rich_message(bot,b["chat"],blocks,fallback,reply_markup=markup)


async def command(update,context):
    chat=update.effective_chat.id
    u=update.effective_user
    if not u or u.is_bot:
        return
    cmd=update.effective_message.text.split()[0].split("@")[0].lower()
    p=await asyncio.to_thread(registered,u)
    if p is None:
        await update.effective_message.reply_text("Register with /debut first.")
        return
    try:
        if cmd=="/hitleague":
            if not context.args:
                await update.effective_message.reply_text(
                    "Create: /hitleague survival 16\n"
                    "/hitleague pvp 3 2\n/hitleague relay 3 2\n"
                    "/hitleague king 3 4\n/hitleague triple 3 3\n"
                    "/hitleague swiss 3 8\n/hitleague league 3 4\n"
                    "/hitleague knockout 3 8\n/hitleague franchise 3 4\n/hitleague worldcup 3 4\nTeam formats: managers/team, teams.")
                return
            member=await context.bot.get_chat_member(chat,u.id)
            if member.status not in ("creator","administrator"):
                raise E.RuleError("A group administrator must create the tournament")
            mode=context.args[0].lower()
            if mode=="survival" and len(context.args)==2:
                size,count=1,int(context.args[1])
            elif len(context.args)==3:
                size,count=map(int,context.args[1:])
            else:
                raise E.RuleError("See /hitleague for syntax")
            b=await asyncio.to_thread(S.create,chat,u.id,mode,size,count)
        elif cmd in ("/htcupjoin","/htcupleave"):
            if len(context.args)!=1:
                raise E.RuleError("Use /htcupjoin or /htcupleave <World Cup ID>")
            cup=await asyncio.to_thread(S.load_by_id,int(context.args[0]))
            if not cup or cup["state"]["mode"]!="worldcup" or cup["status"]!="registration":
                raise E.RuleError("No open World Cup with that ID")
            if cmd=="/htcupleave":
                await asyncio.to_thread(S.change,cup["chat"],cup["id"],u.id,"cupleave")
                await update.effective_message.reply_text("Left the World Cup registration.")
                return
            # Verify administrator status for the first entrant; existing groups
            # can add their own members through a real update in that group.
            existing=any(v["chat"]==chat for v in cup["state"]["origins"].values())
            admin=False
            if not existing:
                member=await context.bot.get_chat_member(chat,u.id)
                admin=member.status in ("creator","administrator")
            b=await asyncio.to_thread(S.change,cup["chat"],cup["id"],u.id,"cupjoin",
                                      p,chat,update.effective_chat.title or "Group",admin)
            await update.effective_message.reply_text(f'Joined World Cup #{b["id"]}. Live fixtures take place in the host group; join it before the tournament starts.')
            return
        else:
            eid=int(context.args[0]) if cmd in ("/httable","/htrecord") and context.args else None
            b=await asyncio.to_thread(S.load,chat,eid)
            if b is None:
                raise E.RuleError("No tournament in this group")
            if cmd=="/httable":
                await table(context.bot,b)
                return
            if cmd=="/htrecord":
                await record(context.bot,b)
                return
            if cmd!="/htlive":
                action={"/htjoin":"join","/htcaptain":"join","/htleave":"leave","/htstart":"start","/htcancel":"cancel","/htpick":"pick"}[cmd]
                if cmd=="/htcaptain" and (b["state"]["mode"]!="franchise" or len(context.args)!=1 or int(context.args[0])<1):
                    raise E.RuleError("Use /htcaptain <franchise number> in a franchise lobby")
                if action=="join":
                    args=(p,int(context.args[0]) if context.args else 0)
                elif action=="pick":
                    reply=update.effective_message.reply_to_message
                    target=reply.from_user.id if reply and reply.from_user else int(context.args[0]) if context.args else None
                    if target is None:
                        raise E.RuleError("Use /htpick <ID> or reply to a manager")
                    args=(target,)
                else:
                    args=()
                if action=="start" and b["state"]["mode"]=="worldcup" and b["state"]["owner"]==u.id:
                    # All actual fixtures use one host chat. Fail closed if
                    # someone cannot receive and interact with host controls.
                    for entrant in b["state"]["players"]:
                        member=await context.bot.get_chat_member(chat,entrant["tg"])
                        if member.status in ("left","kicked") or (member.status=="restricted" and not member.is_member):
                            raise E.RuleError(f'{entrant["name"]} must join the host group before start')
                    args=(b["revision"],)
                b=await asyncio.to_thread(S.change,chat,b["id"],u.id,action,*args)
        await show(context.bot,b)
    except (E.RuleError,ValueError) as exc:
        await update.effective_message.reply_text(str(exc))
    except Exception:
        logger.exception("HitSix tournament command failed")
        await update.effective_message.reply_text("Tournament request unavailable. Use /htlive to check the saved state.")


async def callback(update,context):
    q=update.callback_query
    if not q.message or not update.effective_chat or update.effective_chat.type not in ("group","supergroup"):
        await q.answer("Group only",show_alert=True)
        return
    if q.data.startswith("hxt:invite:"):
        try:
            _,_,bid,tg,token=q.data.split(":")
            if int(tg)!=q.from_user.id:
                raise E.RuleError("This invitation belongs to another manager")
            p=await asyncio.to_thread(registered,q.from_user)
            if p is None:
                raise E.RuleError("Register with /debut first")
            b=await asyncio.to_thread(S.change,update.effective_chat.id,int(bid),q.from_user.id,
                                      "accept_invite",p,token)
        except (E.RuleError,ValueError) as exc:
            await q.answer(str(exc)[:180],show_alert=True)
            return
        except Exception:
            logger.exception("HitSix invitation acceptance failed")
            await q.answer("Could not accept; check current registration.",show_alert=True)
            return
        try:
            await q.answer("Joined tournament")
        except Exception:
            logger.debug("Committed invitation acknowledgement failed",exc_info=True)
        try:
            await q.edit_message_reply_markup(reply_markup=None)
        except Exception:
            logger.debug("Invitation keyboard could not be retired",exc_info=True)
        await show(context.bot,b)
        return
    try:
        _,bid,seq,role,index=q.data.split(":")
        b=await asyncio.to_thread(S.change,update.effective_chat.id,int(bid),q.from_user.id,
                                  "select",int(seq),role,int(index))
    except (E.RuleError,ValueError) as exc:
        await q.answer(str(exc)[:180],show_alert=True)
        return
    except Exception:
        logger.exception("HitSix tournament selection failed")
        await q.answer("Selection unavailable; use /htlive to check saved state.",show_alert=True)
        return
    try:
        await q.answer("Selection locked")
    except Exception:
        logger.debug("Committed selection acknowledgement failed",exc_info=True)
    if b["status"]!="active" or b["state"]["seq"]!=int(seq):
        try:
            await q.edit_message_reply_markup(reply_markup=None)
        except Exception:
            logger.debug("Old tournament keyboard could not be retired",exc_info=True)
        await show(context.bot,b)


async def table(bot,b):
    s=b["state"]
    if s["mode"]=="survival":
        scores=s.get("round_scores",{})
        if not scores and s["survival_history"]:
            scores=s["survival_history"][-1]["scores"]
        rows=[[R.cell("Manager",header=True),R.cell("Runs",header=True)]]
        lines=[]
        for t,r in sorted(scores.items(),key=lambda x:-x[1]):
            n=name(s,int(t))
            rows.append([R.cell(n),R.cell(str(r),align="right")])
            lines.append(f'{n}: {r}')
        await R.send_rich_message(bot,b["chat"],[R.heading("HITSIX · SURVIVAL SCORES",3),R.table(rows,compact=True,striped=True)],
                                  "<b>HITSIX · SURVIVAL SCORES</b>\n"+"\n".join(html.escape(x) for x in lines))
        return
    rows=[[R.cell("Team",header=True),R.cell("P",header=True),R.cell("W",header=True),
           R.cell("Pts",header=True),R.cell("Diff",header=True)]]
    lines=[]
    for t in E.rank_teams(s):
        x=s["table"][t]
        rows.append([R.cell(team(s,t))]+[R.cell(str(x[k]),align="right") for k in ("p","w","pts","diff")])
        lines.append(f'{team(s,t)}: {x["pts"]} pts · {x["diff"]:+} diff')
    if not lines:
        lines=["No league standings for this format."]
    await R.send_rich_message(bot,b["chat"],[R.heading("HITSIX · STANDINGS",3),R.table(rows,compact=True,striped=True)],
                              "<b>HITSIX · STANDINGS</b>\n"+"\n".join(html.escape(x) for x in lines))


async def record(bot,b):
    s=b["state"]
    rows=[[R.cell("#",header=True),R.cell("Teams",header=True),R.cell("Scores",header=True)]]
    lines=[]
    for f in s["fixtures"][-15:]:
        teams=" / ".join(team(s,t) for t in f["teams"])
        scores=" / ".join(str(f["scores"][t]) for t in f["teams"])
        rows.append([R.cell(str(f["no"])),R.cell(teams),R.cell(scores)])
        lines.append(f'{f["no"]}. {teams}: {scores}')
    if not lines:
        lines=["No completed team fixtures."]
    await R.send_rich_message(bot,b["chat"],[R.heading("HITSIX · FIXTURES",3),R.table(rows,compact=True,striped=True)],
                              "<b>HITSIX · FIXTURES</b>\n"+"\n".join(html.escape(x) for x in lines))


async def drain_website(context):
    from services import hitsix_tournament_admin as A
    for _ in range(5):
        a=await asyncio.to_thread(A.claim)
        if not a:
            break
        b=None
        try:
            p=a["params"]
            if a["action"]=="create":
                member=await context.bot.get_chat_member(a["chat"],p["owner"])
                if member.status not in ("creator","administrator"):
                    raise E.RuleError("Selected Telegram host must be a group administrator")
                b=await asyncio.to_thread(S.create,a["chat"],p["owner"],p["mode"],p["size"],p["count"],
                                          title=p["title"],registration_minutes=p["minutes"],
                                          manual_release=p["manual"])
            else:
                current=await asyncio.to_thread(S.load,a["chat"],a["event_id"])
                if not current or current["revision"]!=a["revision"]:
                    raise E.RuleError("Tournament changed; refresh the admin page")
                args=p.get("args",[])
                if a["action"]=="start" and current["state"]["mode"]=="worldcup":
                    for entrant in current["state"]["players"]:
                        member=await context.bot.get_chat_member(a["chat"],entrant["tg"])
                        if member.status in ("left","kicked") or (member.status=="restricted" and not member.is_member):
                            raise E.RuleError(f'{entrant["name"]} must join the host group')
                    args=[a["revision"]]
                b=await asyncio.to_thread(S.change,a["chat"],a["event_id"],0,a["action"],*args,
                                          admin=True,expected_revision=a["revision"])
        except (E.RuleError,ValueError) as exc:
            await asyncio.to_thread(A.finish,a["id"],"failed",str(exc))
            continue
        except Exception:
            logger.exception("HitSix website action failed")
            await asyncio.to_thread(A.finish,a["id"],"uncertain","Check saved event state before retrying")
            continue
        try:
            if a["action"]=="invite":
                tg=int(a["params"]["args"][0])
                invite=b["state"]["invites"][str(tg)]
                label=html.escape(invite["label"])
                message=f'<a href="tg://user?id={tg}">{label}</a>, you are invited to HitSix tournament #{b["id"]}. Accept voluntarily using the button below.'
                await context.bot.send_message(b["chat"],message,parse_mode="HTML",
                    reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Accept tournament invitation",
                        callback_data=f'hxt:invite:{b["id"]}:{tg}:{invite["token"]}')]]))
            else:
                await show(context.bot,b)
        except Exception:
            logger.exception("HitSix website action committed; Telegram render failed")
            await asyncio.to_thread(A.finish,a["id"],"done","State saved; Telegram render failed. Use refresh or /htlive.",b["id"])
        else:
            await asyncio.to_thread(A.finish,a["id"],"done","Saved and published",b["id"])


async def sweep(context):
    if S.READY_AT is None:
        return  # Application.start has not completed yet.
    try:
        await drain_website(context)
    except Exception:
        logger.exception("HitSix website queue unavailable")
    for chat,bid in await asyncio.to_thread(S.due):
        try:
            b=await asyncio.to_thread(S.change,chat,bid,None,"tick")
            if b:
                await show(context.bot,b)
        except Exception:
            logger.exception("HitSix tournament timeout processing failed")


def register(app):
    app.add_handler(CommandHandler(["hitleague","htjoin","htleave","htstart","htlive","htcancel","httable","htrecord","htcaptain","htpick","htcupjoin","htcupleave"],
                                   command,filters=filters.ChatType.GROUPS))
    app.add_handler(CallbackQueryHandler(callback,pattern=r"^hxt:"))
    if app.job_queue:
        app.job_queue.run_repeating(sweep,interval=5,first=5,name="hitsix_tournament_sweep")
