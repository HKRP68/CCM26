"""Challenge League daily activity, squad fitness and admin discipline."""
from datetime import datetime
from html import escape
import asyncio
import logging

from database import get_session
from models import Tournament, ChallengePlayer
from services import cl_tournament_view as ctv, tournament_service as ts
from services.admin_ids import is_bot_admin
from services import rich_message as R, tournament_professionalism_rich as cards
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
        day = args[0] if args else daily.window_for(session, tour, now)[0]
        rows = daily.rows_for_day(session, tour, day)
        from services import match_days
        waits = None if args else match_days.waiting(session, tour, now)
        if waits:
            return f"{escape(tour.name)}: {waits}. Nothing to play before that, and nothing counts as missed."
        if not rows:
            return "No recorded matchday for this date. Late releases open on the next matchday."
        entries = []
        for row, team in rows:
            status = daily.decision(session, row, now).status if row.status == "pending" else row.status
            entries.append((team.name, status, row.card))
        from services.tournament_daily_notices import deadline_lines
        deadlines = deadline_lines(session, tour, rows[0][0], now,
                                   include_round=day == daily.window_for(session, tour, now)[0])
        return cards.activity_card(tour.name, day, entries, deadlines=deadlines)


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
        entries = []
        for p in players:
            if player_query and player_query not in p.name.casefold():
                continue
            entries.append((p.name, profiles.get(p.id, workload.Profile()),
                            p.id in injured, p.id in profiles))
        return cards.fitness_card(team.name, entries) if entries else "No matching player."


def _strict(args, actor):
    if not args or args[0] == "help":
        return cards.strict_help_card()
    action = args.pop(0)
    with get_session() as session:
        tour = _tour(session, args)
        if action == "teams":
            return cards.teams_card(tour.name, [(t.id, t.name) for t in ctv.teams(session, tour.id)])
        if action not in ("confirm", "excuse") or len(args) < (4 if action == "confirm" else 3):
            raise ValueError("See /ctstrict help.")
        day = args.pop(0)
        team_id = int(args.pop(0))
        offender = int(args.pop(0)) if action == "confirm" else None
        row = daily.adjudicate(session, tour, day, team_id, actor, action, " ".join(args), offender)
        result = cards.decision_card(tour.name, day, team_id, row.status, row.card)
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
    if isinstance(result, cards.Card):
        await R.reply_rich(message, result.blocks, result.html)
    else:
        await R.reply_rich(message, None, result)


async def ctactivity_handler(update, context):
    await _reply(update, _activity, list(context.args or []))


async def ctfitness_handler(update, context):
    await _reply(update, _fitness, list(context.args or []), update.effective_user.id)


async def ctstrict_handler(update, context):
    actor = update.effective_user
    if not actor or not is_bot_admin(actor.id):
        await R.reply_rich(update.effective_message, None, "Only bot admins can adjudicate obligations.")
        return
    args = list(context.args or [])
    if not args or (len(args) == 1 and args[0].startswith("#")):
        from handlers.tournament_strict_panel import open_panel
        await open_panel(update, context, args)
        return
    await _reply(update, _strict, args, actor.id)
