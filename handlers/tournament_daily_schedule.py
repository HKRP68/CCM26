"""Public read-only matchday schedule, native rich tables with HTML fallback."""
import asyncio
import logging
from datetime import datetime
from html import escape

from database import get_session
from services import rich_message as R, tournament_daily_notices as notices
from services import tournament_strict_days as daily
from handlers.tournament_professionalism import _tour
from services.tournament_professionalism_rich import STATUS

logger = logging.getLogger(__name__)


def _load(args):
    with get_session() as session:
        tour = _tour(session, args)
        if not daily.enabled(tour):
            raise ValueError("Strict daily mode is disabled.")
        now = datetime.utcnow()
        entries = notices.snapshot(session, tour, now)
        title = f"📅 {tour.name} · DAILY MATCHDAY SCHEDULE"
        lines = [daily.window_for(session, tour, now)[0]+" · IST", *notices.current_deadline_lines(session,tour,now)]
        if not entries:
            from services import match_days
            lines.append("Nothing to play before that, and nothing counts as missed." if match_days.waiting(session, tour, now) else "No recorded matchday yet.")
        blocks = [R.heading(title,size=2), *[R.paragraph(line) for line in lines]]
        html = [f"<b>{escape(title)}</b>", *[escape(line) for line in lines]]
        if entries:
            header = [R.cell(R.bold(h),header=True) for h in ("TEAM","DAILY","STATUS")]
            cells = [header]
            for _, _, data in entries:
                progress = f"{data['done']}/{data['target']}" if data["target"] else "—"
                status = STATUS.get(data["status"],data["status"])
                cells.append([R.cell(data["team"]), R.cell(progress), R.cell(status)])
                html.append(f"<b>{escape(data['team'])}</b> · {progress} · {escape(status)}")
            blocks.append(R.table(cells,bordered=True,compact=True))
            seen = set()
            fixtures = []
            for _, _, data in entries:
                for f in data["fixtures"]:
                    if f["id"] in seen or f["status"] not in ("open","live"):
                        continue
                    seen.add(f["id"])
                    fixtures.append((f["round"] or 0, f["match"], data["team"], f["rival"], f["status"]))
            fixtures.sort()
            for offset in range(0,len(fixtures),20):
                group = fixtures[offset:offset+20]
                rows = [[R.cell(R.bold(h),header=True) for h in ("MATCH","FIXTURE","STATUS")]]
                for rnd, match, team, rival, status in group:
                    label = f"M{match}" + (f" R{rnd}" if rnd else "")
                    rows.append([R.cell(label), R.cell(f"{team} vs {rival}"), R.cell(status)])
                    html.append(f"{escape(label)} · {escape(team)} vs {escape(rival)} · {escape(status)}")
                table = R.table(rows,bordered=True,compact=True)
                blocks.append(R.details(f"Eligible fixtures {offset+1}–{offset+len(group)}",[table],is_open=offset==0))
        many = any(data.get("by_day") for _, _, data in entries)
        footer = ("Each team must play every match its target counts." if many else "Any one eligible match fulfils the daily target.") + f" /cttoday #{tour.id} for your team."
        blocks.append(R.footer(footer))
        html.append(escape(footer))
        return blocks,"\n".join(html)


async def ctschedule_handler(update,context):
    msg = update.effective_message
    if msg is None:
        return
    try:
        blocks, html = await asyncio.to_thread(_load,list(context.args or []))
        await R.reply_rich(msg,blocks,html)
    except ValueError as exc:
        await R.reply_rich(msg,None,escape(str(exc)))
    except Exception:
        logger.exception("/ctschedule failed")
        await R.reply_rich(msg,None,"Could not load the daily schedule.")
