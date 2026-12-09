"""Telegram view for the shared read-only qualification service."""
import asyncio
import logging
import re
from html import escape

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from database import get_session
from services import qualification_race as race, cl_tournament_view as ctv
from services import rich_message as R, qualification_race_rich as rich, qualification_forecast_rich as forecast_rich

logger = logging.getLogger(__name__)
PREFIX = "ctq:"


def button(owner, tid):
    return InlineKeyboardButton("🏁 Qualification Race", callback_data=f"{PREFIX}{owner}:{tid}:0:0")


def _load(tid, team_id=0, model="neutral"):
    from models import Tournament
    with get_session() as session:
        tour = session.get(Tournament, tid)
        if not tour or not tour.is_active:
            return None
        return race.payload(session, tour, team_id or None, model)


def _keyboard(data, owner, team_id=0, page=0, candidates=None, model="neutral", view="overview"):
    tid = data["tournament_id"]
    def btn(label, selected, p=page, target_view="overview", target_model=model):
        return InlineKeyboardButton(label, callback_data=_callback_data(owner,tid,selected,p,target_model,target_view))
    teams = candidates if candidates is not None else data["table"]
    page = max(0, min(page, (len(teams) - 1) // 12))
    team_buttons = [btn(("● " if r["id"] == team_id else "") + r["short_name"][:35], r["id"])
                    for r in teams[page * 12:(page + 1) * 12]]
    rows = [team_buttons[i:i+3] for i in range(0, len(team_buttons), 3)]
    nav = []
    if page:
        nav.append(btn("◀", team_id, page-1, view))
    if (page+1)*12 < len(teams):
        nav.append(btn("▶", team_id, page+1, view))
    if nav:
        rows.append(nav)
    rows.append([btn("🔴 Live",0,0,"live"),btn("🎯 Cutoff",0,0,"cutoff"),
                 btn("📈 Trends",0,0,"trends")])
    other="strength" if model=="neutral" else "neutral"
    rows.append([btn(f"Model: {model.title()} ↔",team_id,page,view,other)])
    rows.append([btn("⬅ Back", 0, 0), btn("↻ Refresh", team_id,page,view), btn("Close", -1)])
    return InlineKeyboardMarkup(rows)


def _render(data, picker=False):
    lines = [f"<b>🏁 QUALIFICATION RACE</b>",
             f"{escape(data['name'])} · {escape(data['stage'])}",
             " · ".join(f"Top {n} → {escape(label)}" for label, n in data["cutoffs"]) or
             "Configured qualification path unavailable.", "",
             "<pre> # TEAM       P  W  L T N PTS MAX    NRR"]
    for row in data["table"][:20]:
        code = escape(row["short_name"][:9].ljust(9))
        maximum = "?" if row["max_points"] is None else f"{row['max_points']:g}"
        lines.append(f"{row['rank']:2} {code} {row['played']:2} {row['won']:2} {row['lost']:2} "
                     f"{row['tied']:1} {row['no_result']:1} {row['points']:3g} {maximum:>3} {row['nrr']:+6.3f}")
    lines.append("</pre>")
    if len(data["table"]) > 20:
        lines.append("First 20 ranked teams shown; all teams are selectable below.")
    lines.append("PTS = official points · MAX = highest attainable points")
    if data.get("reason"):
        lines.append(escape(data["reason"]))
    d = data.get("detail")
    if d:
        team = d["team"]
        lines += ["", f"<b>{escape(team['name'])}</b> · {team['remaining']} left"]
        for c in d["cutoffs"]:
            lines.append(f"Top {c['cutoff']} · <b>{escape(c['status'])}</b>")
            if c.get("best") is not None:
                lines.append(f"Possible rank bounds: {c['best']}–{c['worst']}")
            if c.get("wins") is not None and c["wins"] > 0:
                lines.append(f"{c['wins']} more wins guarantee this cutoff, regardless of other results.")
        names = {r["id"]: r["short_name"] for r in data["table"]}
        if d["fixtures"]:
            lines.append("<b>Remaining</b> · " + ", ".join(
                escape(names.get(f["team2"] if f["team1"] == team["id"] else f["team1"], "TBD"))
                for f in d["fixtures"][:12]))
        if len(d["fixtures"]) > 12:
            lines.append(f"… {len(d['fixtures'])-12} more")
        fixture_map = {f["id"]: f for f in data["fixture_rows"]}
        def result_name(fid, outcome):
            f = fixture_map[fid]
            if outcome in ("team1", "team2"):
                return names.get(f[outcome], "TBD") + " win"
            return "Tie" if outcome == "tie" else "No result"
        for c in d["cutoffs"]:
            paths = [p for p in c.get("paths", []) if p]
            if paths:
                lines.append(f"<b>Top {c['cutoff']} · verified paths</b>")
                for i, path in enumerate(paths[:2]):
                    line = " AND ".join(result_name(x["fixture_id"], x["outcome"]) +
                                        f" (M{fixture_map[x['fixture_id']]['match_no']})" for x in path)
                    if len(line) <= 220:
                        lines.append(("OR " if i else "") + escape(line))
                    else:
                        lines.append("Longer verified path available in the Mini App.")
        own_ids = {f["id"] for f in d["fixtures"]}
        for r in ([x for x in d["rivals"] if x["fixture_id"] in own_ids][:2] +
                  [x for x in d["rivals"] if x["fixture_id"] not in own_ids][:3]):
            lines.append(f"<b>{escape(r['fixture'])}</b> · {escape(r['cutoff'])}")
            lines.append(" · ".join(f"{escape(result_name(r['fixture_id'], c['outcome']))}: {c['best']}–{c['worst']}" for c in r["cases"]))
            if len(r["helpful"]) < len(r["cases"]):
                lines.append("Better bounds: " + escape(" OR ".join(result_name(r["fixture_id"], o) for o in r["helpful"])))
        lines.append("Equal points may need the configured tiebreakers, including unrounded NRR. "
                     "Unknown scorecards are not treated as confirmed results.")
    elif picker:
        lines.append("Select the matching team below.")
    else:
        lines.append("Tap any team below to expand its qualification paths.")
    for live in data.get("live", [])[:2]:
        remaining = live.get("legal_balls_remaining")
        lines.append(f"● LIVE · {escape(str(live.get('batting') or ''))} "
                     f"{live.get('runs')}/{live.get('wickets')} · {escape(live['overs'])}"
                     + (f" · {remaining} legal balls left" if remaining is not None else ""))
    lines.append(f"<i>Official snapshot · {escape(data['updated'][:19])} UTC</i>")
    html = "\n".join(lines)
    if len(R.html_parts(html)) == 1:
        return html
    # The generic rich helper can split long HTML edits into new messages.
    # This surface must never do so. Retain the compact table and takeaway,
    # and direct readers to the Mini App for omitted detail.
    compact = [f"<b>🏁 QUALIFICATION RACE</b>",
               f"{escape(data['name'][:120])} · {escape(data['stage'][:120])}"]
    if d:
        team = d["team"]
        compact.append(f"<b>{escape(team['name'][:120])}</b> · {team['remaining']} left")
        for c in d["cutoffs"][:4]:
            compact.append(f"Top {c['cutoff']} · <b>{escape(c['status'])}</b>")
            if c.get("best") is not None:
                compact.append(f"Final rank bounds: {c['best']}–{c['worst']}")
            if c.get("wins") is not None and c["wins"] > 0:
                compact.append(f"{c['wins']} more wins guarantee this cutoff.")
    compact.append("<pre> # TEAM       P PTS MAX    NRR")
    for row in data["table"][:20]:
        code = escape(row["short_name"][:9].ljust(9))
        maximum = "?" if row["max_points"] is None else f"{row['max_points']:g}"
        compact.append(f"{row['rank']:2} {code} {row['played']:2} {row['points']:3g} "
                       f"{maximum:>3} {row['nrr']:+6.3f}")
    compact.extend(["</pre>", "PTS = official · MAX = highest attainable.",
                    "Unknown NRR ties stay unresolved. Full paths and scorecards in the Mini App.",
                    f"<i>Official snapshot · {escape(data['updated'][:19])} UTC</i>"])
    return "\n".join(compact)


def _callback_data(owner,tid,selected,page,model="neutral",view="overview"):
    stem=f"{PREFIX}{owner}:{tid}:{selected}:{page}"
    if model=="neutral" and view=="overview":
        return stem
    return stem+":"+("s" if model=="strength" else "n")+"."+view


def _parse_query(query):
    query=query.strip().casefold()
    model="neutral"
    if query=="strength" or query.endswith(" strength"):
        model="strength"
        query=query[:-8].strip()
    if query in ("live","cutoff","trends"):
        return "",model,query,None
    wins=re.fullmatch(r"(.+?)\s+(\d{1,2})\s*wins?",query)
    if wins:
        return wins[1],model,"w"+wins[2],None
    pair=re.fullmatch(r"(.+?)\s+vs\.?\s+(.+)",query)
    if pair:
        return pair[1],model,"overview",pair[2]
    return query,model,"overview",None


def _matches(data, query):
    exact=[r for r in data["table"] if query in (r["name"].casefold(),r["short_name"].casefold())]
    return exact or [r for r in data["table"] if query in r["name"].casefold()]


async def _async_load(tid, selected=0, model="neutral"):
    # Preserve the old two-argument loader contract for the neutral view.
    if model=="neutral":
        return await asyncio.to_thread(_load,tid,selected)
    return await asyncio.to_thread(_load,tid,selected,model)


def _presentation(data,picker=False,view="overview"):
    try:
        if data.get("forecast",{}).get("available"):
            blocks, text = forecast_rich.blocks(data,picker,view),forecast_rich.html(data,picker,view)
        else:
            blocks, text = rich.blocks(data,picker),_render(data,picker)
    except Exception:
        logger.exception("Forecast presentation failed; preserving existing race")
        blocks, text = rich.blocks(data,picker),_render(data,picker)
    # The current mathematical solver remains authoritative. This optional
    # cached digest is dated to its checkpoint and never recalculates odds.
    if not picker and data.get("available") and view == "overview":
        from services.tournament_director_sources import latest_qualification
        facts = latest_qualification(data.get("tournament_id"))
        if facts:
            from html import escape
            title = "AI qualification insight · last newsroom checkpoint"
            blocks = list(blocks or []) + [R.details(R.bold(title), [R.paragraph(x) for x in facts])]
            text += "\n\n<b>" + title + "</b>\n<blockquote expandable>" + "\n".join(escape(x) for x in facts) + "</blockquote>"
    return blocks, text


async def _reply(message,data,owner,selected=0,model="neutral",view="overview"):
    blocks,html=_presentation(data,False,view)
    await R.reply_rich(message,blocks,html,reply_markup=_keyboard(
        data,owner,selected,model=model,view=view))


async def ctqual_handler(update, context):
    owner=update.effective_user.id
    query,model,view,opponent=_parse_query(" ".join(context.args or []))
    message=update.effective_message
    with get_session() as session:
        ids=[(t.id,t.name) for t in ctv.active_tournaments(session)]
    if not ids:
        await message.reply_text("No active Challenge League tournament.")
        return
    if not query and len(ids)>1:
        keyboard=InlineKeyboardMarkup([[InlineKeyboardButton(name[:50],
            callback_data=_callback_data(owner,tid,0,0,model,view))] for tid,name in ids])
        await R.reply_rich(message,rich.picker_blocks("Choose tournament","Select an active tournament."),
                           "Choose an active tournament.",reply_markup=keyboard)
        return
    if not query:
        data=await _async_load(ids[0][0],0,model)
        if not data or not data.get("available"):
            await message.reply_text((data or {}).get("reason","Tournament unavailable."))
            return
        await _reply(message,data,owner,model=model,view=view)
        return
    candidates=[]
    for tid,tour_name in ids:
        data=await _async_load(tid,0,model)
        if not data or not data.get("available"):
            continue
        for row in _matches(data,query):
            exact=query in (row["name"].casefold(),row["short_name"].casefold())
            if opponent:
                for other in _matches(data,opponent):
                    if other["id"]!=row["id"]:
                        candidates.append((exact,tid,row,"v"+str(other["id"]),tour_name,
                                           f"{row['short_name']} v {other['short_name']}"))
            else:
                candidates.append((exact,tid,row,view,tour_name,row["short_name"]))
    candidates=[c for c in candidates if c[0]] or candidates
    if not candidates:
        await message.reply_text("No matching team or opponent in the active tournament stages.")
        return
    if len(candidates)==1:
        _,tid,row,target_view,_,_=candidates[0]
        data=await _async_load(tid,row["id"],model)
        if not data or not data.get("available"):
            await message.reply_text("Tournament stage changed. Retry /ctqual.")
            return
        await _reply(message,data,owner,row["id"],model,target_view)
        return
    if len(candidates)>30:
        await message.reply_text("Several teams match. Enter a more specific team name or code.")
        return
    keyboard=InlineKeyboardMarkup([[InlineKeyboardButton(f"{label} · {tour}"[:50],
        callback_data=_callback_data(owner,tid,row["id"],0,model,target_view))]
        for _,tid,row,target_view,tour,label in candidates])
    await R.reply_rich(message,rich.picker_blocks("Choose team","Select the matching tournament team."),
                       "Choose the matching tournament team.",reply_markup=keyboard)


async def ctqual_callback(update, context):
    q=update.callback_query
    try:
        parts=q.data.split(":")
        if len(parts) not in (5,6):
            raise ValueError
        owner,tid,selected,page=map(int,parts[1:5])
        model,view="neutral","overview"
        if len(parts)==6:
            code,view=parts[5].split(".",1)
            if code not in ("n","s") or not re.fullmatch(r"overview|live|cutoff|trends|w\d{1,2}|v\d+",view):
                raise ValueError
            model="strength" if code=="s" else "neutral"
    except (ValueError,AttributeError):
        await q.answer("Invalid qualification button.",show_alert=True)
        return
    if q.from_user.id!=owner:
        await q.answer("Only the requester can use these buttons.",show_alert=True)
        return
    if selected==-1:
        await q.answer()
        await R.edit_rich(q,rich.closed_blocks(),"Qualification Race closed.",reply_markup=None)
        return
    await q.answer()
    try:
        data=await _async_load(tid,selected,model)
        if not data or not data.get("available"):
            await R.edit_rich(q,None,escape((data or {}).get("reason","Tournament unavailable.")))
            return
        blocks,html=_presentation(data,False,view)
        await R.edit_rich(q,blocks,html,reply_markup=_keyboard(data,owner,selected,page,model=model,view=view))
    except ValueError:
        data=await _async_load(tid,0,model)
        if data and data.get("available"):
            blocks,html=_presentation(data)
            await R.edit_rich(q,blocks,html,reply_markup=_keyboard(data,owner,model=model))
    except Exception:
        logger.exception("Qualification race callback failed")
