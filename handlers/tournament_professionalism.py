"""Challenge League daily activity, squad fitness and admin discipline."""
from datetime import datetime
from html import escape
import asyncio
import logging

from database import get_session
from models import Tournament, ChallengePlayer
from services import cl_tournament_view as ctv, tournament_service as ts
from services.admin_ids import is_bot_admin
from services import tournament_strict_days as daily, tournament_workload as workload

logger = logging.getLogger(__name__)


def _tour(session, args):
    if args and args[0].startswith("#"):
        try:
            tour = session.get(Tournament, int(args.pop(0)[1:]))
        except ValueError:
            raise ValueError("Use # followed by the tournament ID.")
        if tour is None or (tour.kind or "challenge") != "challenge":
            raise ValueError("Challenge League tournament not found.")
        return tour
    tours = ctv.active_tournaments(session)
    if len(tours) != 1:
        raise ValueError("Specify a tournament: /ctactivity #ID or /ctfitness #ID.")
    return tours[0]


def _activity(args):
    with get_session() as session:
        tour = _tour(session, args)
        if not daily.enabled(tour):
            return "Strict daily mode is disabled."
        now = datetime.utcnow()
        day = args[0] if args else daily.window(now)[0]
        rows = daily.rows_for_day(session, tour, day)
        if not rows:
            return "No recorded matchday for this date. Late releases open on the next matchday."
        labels = {"pending":"🕒", "completed":"✅", "review":"⚠️", "excused":"🛡",
                  "bye":"—", "missed":"❌", "protected":"🛡"}
        out = [f"🏏 <b>{escape(tour.name)} · DAILY ACTIVITY</b>", f"{escape(day)} · IST"]
        for row, team in rows:
            status = daily.decision(session, row, now).status if row.status == "pending" else row.status
            extra = " · " + row.card.replace("_", " ") if row.card != "none" else ""
            out.append(f"{labels.get(status, '•')} {escape(team.name)} · {escape(status + extra)}")
        return "\n".join(out)[:3900]


def _fitness(args, viewer):
    from services import injury_service
    with get_session() as session:
        tour = _tour(session, args)
        if not tour.workload_injuries_enabled:
            return "Workload fitness is disabled for this tournament."
        query = " ".join(args).strip()
        team, candidates = ctv.find_team(session, tour.id, query) if query else (None, [])
        if candidates:
            return "Specify a team: " + ", ".join(escape(t.name) for t in candidates[:10])
        player_query = ""
        if team is None:
            own = [t for t in ctv.teams(session, tour.id) if ts.is_team_member(t, viewer)]
            if len(own) != 1:
                return "Use /ctfitness [team name] or /ctfitness #ID [team name]."
            team, player_query = own[0], query.casefold()
        players = (session.query(ChallengePlayer).filter_by(team_id=team.challenge_team_id)
                   .order_by(ChallengePlayer.sort_order, ChallengePlayer.id).all())
        profiles = workload.team_profiles(session, tour, team, datetime.utcnow())
        injured = injury_service.injured_roster_ids(session, tour.id, team.id)
        out = [f"🩺 <b>{escape(team.name)} · FITNESS</b>", "Fitness / Energy / Sharpness · 7-day match evidence"]
        count = 0
        for p in players:
            if player_query and player_query not in p.name.casefold():
                continue
            count += 1
            f = profiles.get(p.id, workload.Profile())
            symbol = "🚑" if p.id in injured else "🔴" if f.fitness < 65 else "🟡" if f.fitness < 80 else "🟢"
            evidence = " · no recorded workload" if p.id not in profiles else f" · 24h load {f.load_24h}"
            out.append(f"{symbol} {escape(p.name)} · {f.fitness}/{f.energy}/{f.sharpness}{evidence}")
        return "\n".join(out)[:3900] if count else "No matching player."


def _strict(args, actor):
    if not args or args[0] == "help":
        return ("<b>Strict daily discipline</b>\n"
                "/ctstrict confirm #TOUR YYYY-MM-DD TEAM_ID TELEGRAM_ID evidence\n"
                "/ctstrict excuse #TOUR YYYY-MM-DD TEAM_ID reason\n"
                "Only verified responsibility, never silence alone. Team IDs: /ctstrict teams #TOUR")
    action = args.pop(0)
    with get_session() as session:
        tour = _tour(session, args)
        if action == "teams":
            return "\n".join(f"{t.id} · {escape(t.name)}" for t in ctv.teams(session, tour.id))
        if action not in ("confirm", "excuse") or len(args) < (4 if action == "confirm" else 3):
            raise ValueError("See /ctstrict help.")
        day = args.pop(0)
        team_id = int(args.pop(0))
        offender = int(args.pop(0)) if action == "confirm" else None
        row = daily.adjudicate(session, tour, day, team_id, actor, action, " ".join(args), offender)
        result = f"Recorded: {escape(row.status)} · {escape(row.card.replace('_',' '))}"
        session.commit()
        return result


async def _reply(update, fn, *args):
    message = update.effective_message
    if message is None:
        return
    try:
        result = await asyncio.to_thread(fn, *args)
    except ValueError as exc:
        result = "⚠️ " + escape(str(exc))
    except Exception:
        logger.exception("Tournament professionalism command failed")
        result = "⚠️ Could not load the tournament right now."
    await message.reply_text(result, parse_mode="HTML")


async def ctactivity_handler(update, context):
    await _reply(update, _activity, list(context.args or []))


async def ctfitness_handler(update, context):
    await _reply(update, _fitness, list(context.args or []), update.effective_user.id)


async def ctstrict_handler(update, context):
    actor = update.effective_user
    if not actor or not is_bot_admin(actor.id):
        await update.effective_message.reply_text("Only bot admins can adjudicate obligations.")
        return
    await _reply(update, _strict, list(context.args or []), actor.id)
