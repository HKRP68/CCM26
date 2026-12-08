"""Telegram view for the shared read-only qualification service."""
import asyncio
import logging
from html import escape

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from database import get_session
from services import qualification_race as race, cl_tournament_view as ctv
from services import rich_message as R, qualification_race_rich as rich

logger = logging.getLogger(__name__)
PREFIX = "ctq:"


def button(owner, tid):
    return InlineKeyboardButton("🏁 Qualification Race", callback_data=f"{PREFIX}{owner}:{tid}:0:0")


def _load(tid, team_id=0):
    from models import Tournament
    with get_session() as session:
        tour = session.get(Tournament, tid)
        if not tour or not tour.is_active:
            return None
        return race.payload(session, tour, team_id or None)


def _keyboard(data, owner, team_id=0, page=0, candidates=None):
    tid = data["tournament_id"]
    def btn(label, selected, p=page):
        return InlineKeyboardButton(label, callback_data=f"{PREFIX}{owner}:{tid}:{selected}:{p}")
    teams = candidates if candidates is not None else data["table"]
    page = max(0, min(page, (len(teams) - 1) // 12))
    team_buttons = [btn(("● " if r["id"] == team_id else "") + r["short_name"][:35], r["id"])
                    for r in teams[page * 12:(page + 1) * 12]]
    rows = [team_buttons[i:i+3] for i in range(0, len(team_buttons), 3)]
    nav = []
    if page:
        nav.append(btn("◀", team_id, page-1))
    if (page+1)*12 < len(teams):
        nav.append(btn("▶", team_id, page+1))
    if nav:
        rows.append(nav)
    rows.append([btn("⬅ Back", 0, 0), btn("↻ Refresh", team_id), btn("Close", -1)])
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


async def ctqual_handler(update, context):
    owner = update.effective_user.id
    query = " ".join(context.args or []).strip().casefold()
    with get_session() as session:
        tours = ctv.active_tournaments(session)
        ids = [(t.id, t.name) for t in tours]
    if not ids:
        await update.effective_message.reply_text("No active Challenge League tournament.")
        return
    if len(ids) > 1 and query:
        candidates = []
        for tid, tour_name in ids:
            candidate_data = await asyncio.to_thread(_load, tid)
            if not candidate_data or not candidate_data.get("available"):
                continue
            for row in candidate_data["table"]:
                exact = query in (row["name"].casefold(), row["short_name"].casefold())
                if exact or query in row["name"].casefold():
                    candidates.append((exact, tid, tour_name, row))
        exact = [x for x in candidates if x[0]]
        candidates = exact or candidates
        if not candidates:
            await update.effective_message.reply_text("No matching team in the active tournaments.")
            return
        if len(candidates) == 1:
            _, tid, _, row = candidates[0]
            data = await asyncio.to_thread(_load, tid, row["id"])
            await R.reply_rich(update.effective_message, rich.blocks(data), _render(data),
                               reply_markup=_keyboard(data, owner, row["id"]))
            return
        if len(candidates) > 30:
            await update.effective_message.reply_text("Several teams match. Enter a more specific name or code.")
            return
        keyboard = InlineKeyboardMarkup([[InlineKeyboardButton(
            f"{row['short_name']} · {tour_name}"[:50],
            callback_data=f"{PREFIX}{owner}:{tid}:{row['id']}:0")]
            for _, tid, tour_name, row in candidates])
        await R.reply_rich(update.effective_message,
                           rich.picker_blocks("Choose team", "Select the matching tournament team below."),
                           "Choose the matching tournament team.", reply_markup=keyboard)
        return
    if len(ids) > 1:
        keyboard = InlineKeyboardMarkup([[button(owner, tid)] if not name else [
            InlineKeyboardButton(name[:50], callback_data=f"{PREFIX}{owner}:{tid}:0:0")]
            for tid, name in ids])
        await R.reply_rich(update.effective_message,
                           rich.picker_blocks("Choose tournament", "Select an active tournament below."),
                           "Choose an active tournament.", reply_markup=keyboard)
        return
    tid = ids[0][0]
    data = await asyncio.to_thread(_load, tid)
    if not data or not data.get("available"):
        await update.effective_message.reply_text((data or {}).get("reason", "Tournament unavailable."))
        return
    candidates = None
    selected = 0
    if query:
        exact = [r for r in data["table"] if query in (r["name"].casefold(), r["short_name"].casefold())]
        candidates = exact or [r for r in data["table"] if query in r["name"].casefold()]
        if len(candidates) == 1:
            selected = candidates[0]["id"]
            data = await asyncio.to_thread(_load, tid, selected)
            candidates = None
        elif not candidates:
            await update.effective_message.reply_text("No matching team in the current stage.")
            return
    await R.reply_rich(update.effective_message, rich.blocks(data, candidates is not None),
                       _render(data, candidates is not None),
                       reply_markup=_keyboard(data, owner, selected, candidates=candidates))


async def ctqual_callback(update, context):
    q = update.callback_query
    try:
        _, owner, tid, selected, page = q.data.split(":")
        owner, tid, selected, page = map(int, (owner, tid, selected, page))
    except (ValueError, AttributeError):
        await q.answer("Invalid qualification button.", show_alert=True)
        return
    if q.from_user.id != owner:
        await q.answer("Only the requester can use these buttons.", show_alert=True)
        return
    if selected == -1:
        await q.answer()
        await R.edit_rich(q, rich.closed_blocks(), "Qualification Race closed.", reply_markup=None)
        return
    await q.answer()
    try:
        data = await asyncio.to_thread(_load, tid, selected)
        if not data or not data.get("available"):
            await R.edit_rich(q, None, escape((data or {}).get("reason", "Tournament unavailable.")))
            return
        await R.edit_rich(q, rich.blocks(data), _render(data), reply_markup=_keyboard(data, owner, selected, page))
    except ValueError:
        # Stage changed while a button was open.
        data = await asyncio.to_thread(_load, tid)
        if data and data.get("available"):
            await R.edit_rich(q, rich.blocks(data), _render(data), reply_markup=_keyboard(data, owner))
    except Exception:
        logger.exception("Qualification race callback failed")
