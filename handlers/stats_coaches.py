"""Stats HQ: /coaches, and the buttons to pick in the coach draft."""
import logging

from telegram import InlineKeyboardButton as Button, InlineKeyboardMarkup
from telegram.ext import CallbackQueryHandler, CommandHandler

from handlers import stats_bot as S
from services import club_coaches as C

logger = logging.getLogger(__name__)
#: ``co:<what>:<tournament>:<turn or team>``. A button of an earlier pick is told so.
PRESS = r"^co:(x|q|Q|k(?:head|bat|pace|spin|field|mental)|[pyf]\d{1,9}):\d{1,9}:\d{1,9}$"


def _short(name):
    first, _, rest = name.partition(" ")
    return f"{first[0]}. {rest}" if rest and "." not in first else name


def turn_rows(w, act="x"):
    """The buttons under "it's your turn": coaches or kinds, then the coach, then sure or not."""
    team_id = C.on_turn(w)
    if team_id is None or w.draft.status != "live":
        return []
    press = lambda words, what: Button(words, callback_data=f"co:{what}:{w.draft.tournament_id}:{w.draft.turn}")
    can, back = C.options(w, team_id), press("‹ Back", "x")
    if act[0] == "p":
        coach = next((c for c in can if str(c.id) == act[1:]), None)
        if coach:
            return [[press(f"✅ Sign {coach.name} for {C.money(coach.price)}", f"y{coach.id}")], [back]]
    if act == "q":
        return [[press("Pass this round: sure?", "Q")], [back]]
    kinds = [k for k in C.KINDS if any(c.kind == k for c in can)]
    kind = act[1:] if act[0] == "k" and act[1:] in kinds else kinds[0] if len(kinds) == 1 else None
    if kind is None:
        buttons, tail = [press(f"{C.KINDS[k][0]} ({sum(c.kind == k for c in can)})", f"k{k}") for k in kinds], [press("Pass", "q")]
    else:
        buttons = [press(f"{'⭐' * c.stars} {_short(c.name)} · {C.money(c.price)}", f"p{c.id}") for c in sorted((c for c in can if c.kind == kind), key=lambda c: (-c.price, c.name))][:24]
        tail = [press("Pass", "q")] if len(kinds) == 1 else [back]
    return [buttons[i:i + 2] for i in range(0, len(buttons), 2)] + [tail]


def _staff(club):
    return [[f"{s.name} {C.stars(s.stars)}", C.KINDS[s.kind][0], f"😡 owed {C.money(s.owed)}" if s.owed else C.money(s.fee)] for s in C._sorted(club.staff)]


def pay_rows(w, team_id):
    """A button for each angry coach the club can pay now."""
    club = w.clubs[team_id]
    return [[Button(f"Pay {s.name} {C.money(s.owed)}", callback_data=f"co:f{s.id}:{w.draft.tournament_id}:{team_id}")] for s in club.staff if s.owed and s.owed <= club.purse]


def coaches_card(session, tour, team=None):
    """The draft and the clubs; with ``team``, that club's money as its owner sees it."""
    w = C.world(session, tour.id)
    card = S.Card(f"{team.name}: club and coaches" if team and w else f"{tour.name}: coaches", f"/t/{tour.id}/coaches" + (f"/{team.id}" if team and w else ""), button="Open club and coaches")
    if w is None:
        return card.text("Coaches and club money are not used in this tournament."), ()
    d, up, rows = w.draft, C.on_turn(w), []
    if d.status in ("live", "paused") and up:
        card.text(f"The coach draft is {'on' if d.status == 'live' else 'paused'}: round {d.turn // len(w.order) + 1} of {C.ROUNDS}, {w.clubs[up].team.name} to pick.")
    if team is None:
        card.table(["Club", "Coaches", "Purse"], [[c.team.name, f"{len(c.staff)}" + (" 😡" if any(s.owed for s in c.staff) else ""), C.money(c.purse)] for c in sorted(w.clubs.values(), key=lambda c: (-c.purse, c.team.name))])
        card.note = "Every club pays its coaches after each home match. An unpaid coach gets angry, then leaves."
        return card, turn_rows(w)
    club = w.clubs[team.id]
    money = [["Purse", C.money(club.purse)], ["Coaches cost a home match", C.money(sum(s.fee for s in club.staff))], ["Ticket", str(club.ticket)], ["Shirt sponsor", club.sponsor["name"] if club.sponsor else "none yet"]]
    if club.gate:
        money.append(["Last home crowd", f"{club.gate['crowd']:,} fans, +{C.money(club.gate['income'])}"])
    card.table(None, money)
    if club.staff:
        card.table(["Coach", "", "A home match"], _staff(club), "Coaches")
    said = C.standing(session, tour, team)
    if said and said[0] != "ok":
        card.text(("⚠️ " if said[0] in ("unpaid", "pick") else "") + said[1])
    if tour.status == "completed":
        rows = []
    elif d.status in ("setup", "done"):        # also when it was ended early, with a club still on the clock
        rows = pay_rows(w, team.id)
    elif up == team.id:
        rows = turn_rows(w)
    card.note = "In Stats HQ you make your list of coaches for the draft, set the ticket price and see every rupee."
    return card, rows


async def coaches(update, context):
    """/coaches: your club's coaches and purse in private, every club's in a group."""
    if update.effective_message is None or update.effective_user is None:
        return
    person, text, held = update.effective_user.id, " ".join(context.args or [])[:100], context.chat_data.get("tournament")
    private = update.effective_chat.type == "private"

    def build(session):
        from services.stats_hub import club, owner_news
        if private:
            owner_news.reached(person)
        tour, _rest = S.choose(session, text, held)
        if tour is None:
            return None
        own = club.mine(session, person) if private else []
        here = [row for row in own if row[0].id == tour.id]
        if not text and not C.on(session, tour):        # another of theirs may have coaches
            here = [row for row in own if row[0].status == "active" and C.on(session, row[0])] or here
        if not here:
            return coaches_card(session, tour)
        card, rows = coaches_card(session, *here[0])
        card.extra = [(team.name[:40], f"/t/{t.id}/coaches/{team.id}") for t, team in here[1:5]]
        return card, rows
    await S._answer(update, context, build)


async def pressed(update, context):
    """A button of the draft, or "Pay" under /coaches."""
    query, me = update.callback_query, update.callback_query.from_user.id
    _, act, tour_id, given = query.data.split(":")

    def run(session):
        """``(what the tap says, whether loudly, the new buttons or None)``."""
        from services.stats_hub import book, club
        tour = book.visible(session, int(tour_id))
        if tour is None:
            return "That tournament isn't available.", True, None
        own = {t.id for t in club.run_by(session, tour, me)}
        try:
            if act[0] == "f":
                if int(given) not in own:
                    return "Only the owner and co-owners of a team can do that.", True, None
                C.pay(tour, int(given), act[1:], by=me, only=me)
                return "Paid. Your coach is happy again.", True, pay_rows(_now(tour), int(given))
            w = _now(tour)
            if w is None or w.draft.status != "live" or w.draft.turn != int(given):
                return "That pick is over." if w is None or w.draft.status != "paused" else "The draft is paused.", True, []
            team_id = C.on_turn(w)
            if team_id is None:
                return "The next club is being called. Try again in a moment.", True, None
            if team_id not in own:
                return f"It's {w.clubs[team_id].team.name}'s turn. Only its owner can pick.", True, None
            if act[0] == "y":
                coach = C.pick(tour, team_id, act[1:], by=me, only=me, turn=int(given))
                return f"{coach.name} signed!", False, []
            if act == "Q":
                C.skip(tour, team_id, only=me, turn=int(given))
                return "You passed.", False, []
        except C.Refused as no:
            return str(no), True, None
        about = next((c for c in C.options(w, team_id) if act[0] == "p" and str(c.id) == act[1:]), None)
        return f"{about.name}: {C.KINDS[about.kind][1]} {C.money(about.fee)} a home match." if about else None, False, turn_rows(w, act)
    try:
        said, loud, rows = await S._read(run)
    except Exception:
        logger.exception("a coach button failed")
        await query.answer(S.SORRY, show_alert=True)
        return
    await query.answer(said, show_alert=loud)
    if rows is None:
        return
    links = [r for r in getattr(query.message.reply_markup, "inline_keyboard", ()) if not r[0].callback_data] if query.message else []
    try:
        await query.edit_message_reply_markup(InlineKeyboardMarkup([*rows, *links]))
    except Exception as exc:
        logger.info("The draft's buttons were not redrawn (%s).", type(exc).__name__)


def _now(tour):
    import database
    with database.engine.connect() as db:
        return C.world(db, tour.id)


def register(application):
    application.add_handler(CommandHandler("coaches", coaches))
    application.add_handler(CallbackQueryHandler(pressed, pattern=PRESS))
