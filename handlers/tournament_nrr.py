"""Read-only NRR audit and admin rebuild for existing league results."""
import asyncio
from database import get_session
from services import standings, tournament_service as ts, tournament_studio as studio


def _report(tid, name, rebuild=False):
    from models import Tournament
    session = get_session()
    try:
        tour = session.get(Tournament, tid) if tid is not None else ts.get_active_tournament(session)
        if not tour:
            return "Tournament not found. Use /tnrr #TournamentID Team."
        stage = studio.current_table_stage(session, tour.id)
        if rebuild:
            if stage is not None:
                if stage.final_table is not None:
                    return "Published final standings are locked; review qualification before changing them."
                return "Active Studio table recalculates from fixtures automatically; no stored rebuild needed."
            ts.recompute_standings(session, tour.id)
            session.commit()
            return f"Tournament #{tour.id}: standings rebuilt from completed fixtures. Scorecards unchanged."
        rows = ts.points_table(session, tour.id, stage=stage)
        if name:
            key = name.casefold()
            rows = [r for r in rows if key in (r.name.casefold(), (r.short_name or "").casefold())
                    or key in r.name.casefold().split()]
        if not rows:
            return "No matching team."
        lines = [f"NRR audit · {tour.name}" + (f" · {stage.name}" if stage else "")]
        if stage is not None and stage.final_table is not None:
            lines.append("Frozen published stage table; not automatically reseeded.")
        for row in rows:
            rf, bf, ra, ba = (getattr(row, k, 0) or 0 for k in standings.NRR_FIELDS)
            lines.extend([f"{row.name}: {standings.nrr(row):+.3f}",
                          f"Runs for {rf:g} / NRR balls {bf:g} ({bf/6:.3f} overs)",
                          f"Runs against {ra:g} / NRR balls {ba:g} ({ba/6:.3f} overs)"])
        lines.append("All-out innings use allocated quota; winning chases use actual legal balls.")
        return "\n".join(lines)
    finally:
        session.close()


async def tnrr_handler(update, context):
    from services.admin_ids import is_bot_admin
    msg, user = update.effective_message, update.effective_user
    if not msg or not user:
        return
    args = list(getattr(context, "args", []) or [])
    rebuild = bool(args and args[0].lower() == "rebuild")
    if rebuild:
        if not is_bot_admin(user.id):
            await msg.reply_text("Only bot admins can rebuild standings.")
            return
        args.pop(0)
    tid = None
    if args and args[0].lstrip("#").isdigit():
        tid = int(args.pop(0).lstrip("#"))
    if rebuild and (tid is None or args):
        await msg.reply_text("Usage: /tnrr rebuild 18")
        return
    try:
        report = await asyncio.to_thread(_report, tid, " ".join(args), rebuild)
        # Keep each Telegram message within its size limit.
        chunk = ""
        for line in report.splitlines():
            if len(chunk) + len(line) > 3700:
                await msg.reply_text(chunk)
                chunk = ""
            chunk += line + "\n"
        if chunk:
            await msg.reply_text(chunk)
    except Exception:
        import logging
        logging.getLogger(__name__).exception("NRR audit failed")
        await msg.reply_text("NRR audit failed; check server logs.")
