"""Stats HQ: the buttons to pick in the pitch draft."""
import logging

from telegram import InlineKeyboardButton as Button, InlineKeyboardMarkup
from telegram.ext import CallbackQueryHandler

from handlers import stats_bot as S
from services import home_ground as G, pitch_draft as P

logger = logging.getLogger(__name__)
#: ``pd:<what>:<tournament>:<draft and turn>``. ``p3``: ask, ``y3``: take the fourth type.
PRESS = r"^pd:(x|[py]\d):\d{1,9}:\d{13}-\d{1,4}$"


def turn_rows(w, act="x"):
    """The types that can be picked now, or one of them to confirm."""
    team_id = P.on_turn(w)
    if w.draft.status != "live" or team_id is None:
        return []
    every, can = list(G.every_type()), P.options(w, team_id)
    press = lambda words, what: Button(words, callback_data=f"pd:{what}:{w.draft.tournament_id}:{P.token(w)}")
    if act[0] == "p" and int(act[1:]) < len(every) and every[int(act[1:])] in can:
        return [[press(f"✅ Take {every[int(act[1:])]}", f"y{act[1:]}")], [press("‹ Back", "x")]]
    buttons = [press(f"{k} ({max(0, w.left[k])})", f"p{every.index(k)}") for k in can]
    return [buttons[n:n + 3] for n in range(0, len(buttons), 3)]


async def pressed(update, context):
    query = update.callback_query
    _, act, tour_id, turn = query.data.split(":")
    me = query.from_user.id

    def run(session):
        """``(answer, alert, rows)``. ``rows`` None: leave the message as it is."""
        from engine.pitch_registry import profile
        from services.stats_hub import book, club
        tour = book.visible(session, int(tour_id))
        w = P.world(session, tour.id) if tour else None
        if w is None or w.draft.status not in ("live", "paused") or P.token(w) != turn:
            return "Too late: that pick is over.", True, []
        team_id = P.on_turn(w)
        if team_id not in [t.id for t in club.run_by(session, tour, me)]:
            return f"It is {w.clubs[team_id].team.name}'s turn." if team_id else "Wait a moment.", True, None
        kind = G.every_type()[int(act[1:])] if act != "x" and int(act[1:]) < len(G.every_type()) else None
        if act[0] == "y":
            session.commit()    # the pick has its own transaction
            try:
                P.pick(tour, team_id, kind, only=me, turn=turn)
            except P.Refused as no:
                return str(no), True, None
            return f"{kind}: it's yours.", False, []
        return f"{kind}: good for {G.helps(kind, 0)}. {profile(kind).blurb}"[:200] if kind else None, False, turn_rows(w, act)
    try:
        said, alert, rows = await S._read(run)
    except Exception:
        logger.exception("a pitch could not be picked")
        said, alert, rows = S.SORRY, True, None
    await query.answer(said, show_alert=alert)
    if rows is not None:
        old = query.message.reply_markup.inline_keyboard if query.message and query.message.reply_markup else ()
        link = [row for row in old if not any(b.callback_data for b in row)]
        try:
            await query.edit_message_reply_markup(InlineKeyboardMarkup([*rows, *link]) if rows or link else None)
        except Exception as exc:        # the same buttons already, or an old message
            logger.info("pitch buttons stay as they are (%s)", type(exc).__name__)


def register(application):
    application.add_handler(CallbackQueryHandler(pressed, pattern=PRESS))
