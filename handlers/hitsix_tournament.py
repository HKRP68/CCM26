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
    return name(s,int(t)) if s["mode"]=="survival" else f'Team {t}'


def card(b):
    s=b["state"]
    title=f'🏆 HITSIX · {s["mode"].upper()} #{b["id"]}'
    lines=[]
    blocks=[R.heading(title,3)]
    def line(x,bold=False):
        lines.append(x)
        blocks.append(R.paragraph(R.bold(x) if bold else x))
    markup=None
    if s["status"]=="registration":
        line(f'{len(s["players"])}/{s["size"]*s["count"]} registered · 15-minute lobby')
        rows=[[R.cell("Manager",header=True),R.cell("Team",header=True)]]
        for p in s["players"]:
            t="Solo" if s["mode"]=="survival" else str(p["team"])
            rows.append([R.cell(p["name"]),R.cell(t)])
            lines.append(p["name"]+" · "+t)
        blocks.append(R.details("▸ Registered managers",[R.table(rows,compact=True,striped=True)]))
        line("/htjoin" if s["mode"]=="survival" else f'/htjoin <team 1–{s["count"]}>')
        line("/htleave · /htstart (host) · /htcancel (host)")
    elif s["status"]=="active":
        line(f'Round {s["round"]} · Fixture {s["fixture_no"]}' if s["phase"]!="survival" else f'Round {s["round"]} · {len(s["survivors"])} survivors')
        if s.get("match") and s["phase"]!="survival":
            m=s["match"]
            rows=[[R.cell("Team",header=True),R.cell("Runs",header=True,align="right"),R.cell("W",header=True,align="right")]]
            for t,r in m["scores"].items():
                rows.append([R.cell(team(s,t)),R.cell(str(r),align="right"),R.cell(str(m["wickets"][t]),align="right")])
                lines.append(f'{team(s,t)}: {r}/{m["wickets"][t]}')
            blocks.append(R.table(rows,compact=True,striped=True))
        if s.get("last"):
            d=s["last"]
            line(f'Last: {name(s,d["batter"])} · {d["delivery"]} vs {d["shot"]} → {d["outcome"]}',True)
        over=s["over"]
        line(f'{name(s,s["batter"])} · {sum(int(x) for x in over if x!="W")}/{over.count("W")} ({len(over)//6}.{len(over)%6})',True)
        line(" · ".join(over+["○"]*(6-len(over))))
        blocks.append(R.divider())
        line(f'🏏 {name(s,s["batter"])} — '+("✓ Locked" if "bat" in s["locked"] else "Choose shot"))
        line(f'🎯 {name(s,s["bowler"])} — '+("Prepared delivery" if s["bowler"] is None else "✓ Locked" if "bowl" in s["locked"] else "Choose delivery"))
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
    # Large lobbies must remain within the HTML fallback's text budget.
    if len(fallback)>3900:
        fallback="<b>"+html.escape(title)+"</b>\n"+html.escape("\n".join(lines[:8]))+"\n… /htlive"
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
                    "/hitleague knockout 3 8\nTeam formats: managers/team, teams.")
                return
            mode=context.args[0].lower()
            if mode=="survival" and len(context.args)==2:
                size,count=1,int(context.args[1])
            elif len(context.args)==3:
                size,count=map(int,context.args[1:])
            else:
                raise E.RuleError("See /hitleague for syntax")
            b=await asyncio.to_thread(S.create,chat,u.id,mode,size,count)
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
                action={"/htjoin":"join","/htleave":"leave","/htstart":"start","/htcancel":"cancel"}[cmd]
                args=(p,int(context.args[0]) if context.args else 0) if action=="join" else ()
                b=await asyncio.to_thread(S.change,chat,b["id"],u.id,action,*args)
        await show(context.bot,b)
    except (E.RuleError,ValueError) as exc:
        await update.effective_message.reply_text(str(exc))


async def callback(update,context):
    q=update.callback_query
    if not q.message or not update.effective_chat or update.effective_chat.type not in ("group","supergroup"):
        await q.answer("Group only",show_alert=True)
        return
    try:
        _,bid,seq,role,index=q.data.split(":")
        b=await asyncio.to_thread(S.change,update.effective_chat.id,int(bid),q.from_user.id,
                                  "select",int(seq),role,int(index))
    except (E.RuleError,ValueError) as exc:
        await q.answer(str(exc)[:180],show_alert=True)
        return
    await q.answer("Selection locked")
    if b["status"]!="active" or b["state"]["seq"]!=int(seq):
        try:
            await q.edit_message_reply_markup(reply_markup=None)
        except Exception:
            logger.debug("Old tournament keyboard could not be retired",exc_info=True)
        await show(context.bot,b)


async def table(bot,b):
    s=b["state"]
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


async def sweep(context):
    for chat,bid in await asyncio.to_thread(S.due):
        try:
            b=await asyncio.to_thread(S.change,chat,bid,None,"tick")
            if b:
                await show(context.bot,b)
        except Exception:
            logger.exception("HitSix tournament timeout processing failed")


def register(app):
    app.add_handler(CommandHandler(["hitleague","htjoin","htleave","htstart","htlive","htcancel","httable","htrecord"],
                                   command,filters=filters.ChatType.GROUPS))
    app.add_handler(CallbackQueryHandler(callback,pattern=r"^hxt:"))
    if app.job_queue:
        app.job_queue.run_repeating(sweep,interval=5,first=5,name="hitsix_tournament_sweep")
