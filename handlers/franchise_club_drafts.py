"""Draft-auction bot: the coach draft and the pitch draft of a tournament.

``/coachdraft`` and ``/pitchdraft`` show how a draft stands, with the buttons to
pick. Draft Admins start, pause and end it there, and set the time for a pick.
``/sold`` sells the coach on the table at once, ``/aicoach`` lets the AI pick for
every club until the draft is over.
Owners pick with those buttons, or with ``/sign`` and ``/counter``. The rules
are in ``club_coaches`` and ``pitch_draft``, the posts in ``coach_desk`` and
``pitch_desk``. Turning clubs and coaches on, and the purses, are on the website.
"""
import asyncio
from html import escape
import logging
from types import SimpleNamespace

from telegram import InlineKeyboardButton as Button, InlineKeyboardMarkup
from telegram.ext import CallbackQueryHandler, CommandHandler

from handlers import stats_bot as S, stats_coaches as coach_buttons, stats_pitches as pitch_buttons
from services import club_coaches as C, coach_ai, draft_bot, home_ground as G, pitch_draft as P
from services.stats_hub import coach_desk, pitch_desk

logger = logging.getLogger(__name__)
COACH, PITCH = "c", "p"
PAGES = {"coachdraft": COACH, "pitchdraft": PITCH}
RULES = {COACH: C, PITCH: P}
NAMES = {COACH: "coach draft", PITCH: "pitch draft"}
MARKS = {COACH: "🧢", PITCH: "🏟"}
#: ``cd:<draft>:<tournament, 0: choose>:<what>-<seconds>``
PRESS = r"^cd:[cp]:\d{1,9}:[a-z]{2,7}(?:-\d{1,5})?$"
TIMES = (60, 90, 300, 900, 1800, 3600, 7200, 14400, 28800)
OFFERS = (0, 20, 60, 300, 900, 1800, 3600, 7200, 14400)
AI = "🤖 AI picks for every club"
SORRY = "That didn't work. Try again in a minute."


# ── Which tournament ─────────────────────────────────────────────────

def _held(session, chat_id, what=COACH):
    """The tournaments whose drafts are told in this group, the one being drafted first."""
    from models import Tournament
    rows = [t for t in session.query(Tournament).filter(Tournament.status.in_(("active", "paused"))).order_by(Tournament.id.desc()) if draft_bot.group_of(session, t) == str(chat_id)]
    return sorted((t for t in rows if _has(session, t, what)), key=lambda t: _rank(session, t, what))


def _has(session, tour, what):
    return C.draft_of(session, tour.id) is not None if what == COACH else G.on(tour)


def _rank(session, tour, what):
    w = RULES[what].world(session, tour.id)
    status = w.draft.status if w else "setup"
    return ("live", "paused", "setup", "done").index(status), -tour.id


def _choices(session, what, person, chat_id):
    """The tournaments this person can mean here."""
    from models import Tournament
    from services.franchise_draft import is_draft_admin
    from services.stats_hub import club
    if chat_id < 0 and (here := _held(session, chat_id, what)):
        return here
    if is_draft_admin(session, person):
        rows = session.query(Tournament).filter(Tournament.status.in_(("active", "paused"))).all()
    else:
        rows = {t.id: t for t, _team in club.mine(session, person) if t.status in ("active", "paused")}.values()
    return sorted((t for t in rows if _has(session, t, what)), key=lambda t: _rank(session, t, what))


# ── The page ─────────────────────────────────────────────────────────

def _press(words, what, tour_id, act):
    return Button(words, callback_data=f"cd:{what}:{tour_id}:{act}")


def _grid(buttons, wide=3):
    return [buttons[n:n + wide] for n in range(0, len(buttons), wide)]


def _state(w, what):
    d = w.draft if w else None
    if d is None or d.status == "setup":
        return "It hasn't started yet."
    if d.status == "done":
        return "🏁 It is over. " + ("Coaches who are left can still be signed in Stats HQ." if what == COACH else "Owners choose a pitch for each home match in Stats HQ: /ground")
    if d.status == "paused":
        up = RULES[what].on_turn(w)
        return "⏸ It is paused." + (f" <b>{escape(w.clubs[up].team.name)}</b> pick next." if up in w.clubs else "")
    if RULES[what].on_turn(w) is None:
        return "The next team is being called."
    words = (coach_desk if what == COACH else pitch_desk).clock(w)
    if getattr(w, "bid", None):
        names = [escape(w.clubs[i].team.name) for i in C.waiting(w)]
        words += f"\nHe is sold when the time is up, or when these clubs say <b>Not for us</b>: {', '.join(names)}."
    return words


def _timing(w, what):
    words = f"Time for a pick: <b>{C.span(w.draft.seconds)}</b>."
    if what == COACH:
        words += f" Then others have <b>{C.span(w.draft.counter_seconds)}</b> to offer more for him." if w.draft.counter_seconds else " Nobody can counter a pick."
    return words


def _mine(w, what, own):
    out = []
    for team in own:
        club = w.clubs.get(team.id) if w else None
        if club is None:
            continue
        if what == COACH:
            staff = ", ".join(f"{escape(s.name)} {C.stars(s.stars)}" for s in C._sorted(club.staff)) or "no coaches yet"
            out.append(f"👤 <b>{escape(team.name)}</b>: {C.money(club.purse)} left, {staff}")
        elif club.kinds:
            out.append(f"👤 <b>{escape(team.name)}</b>: {', '.join(club.kinds)}")
    return out


def _admin(w, what, tour_id):
    """The buttons of a Draft Admin."""
    status = w.draft.status if w else "setup"
    put = lambda words, act: _press(words, what, tour_id, act)
    times = [put("⏱ Time for a pick", "time"), *([put("⏱ Time to counter", "offer")] if what == COACH else [])]
    if status == "setup":
        return [[put(f"▶️ Start the {NAMES[what]}", "start")], *([times, [put(AI, "ai")]] if w else [])] if what == COACH else [[put(f"▶️ Start the {NAMES[what]}", "start")], *([times] if w else [])]
    if status == "done":
        if what != COACH:
            return []
        return [*([[put(AI, "ai")]] if coach_ai.missing(w) else []), *([[put("↩️ Take back what the AI picked", "undo")]] if coach_ai.last(w) else [])]
    first = put("⏸ Pause", "pause") if status == "live" else put("▶️ Go on", "resume")
    return [[first, put("↩️ Take back last pick", "undo")], times, *([[put(AI, "ai")]] if what == COACH else []), [put("🏁 End the draft", "end")]]


def page(session, what, tour, person, private, extra=None):
    """``(words, rows)``. ``extra``: buttons that ask something first, in place of the usual ones."""
    from services.franchise_draft import is_draft_admin
    from services.stats_hub import club
    w = RULES[what].world(session, tour.id)
    own = club.run_by(session, tour, person)
    lines = [f"{MARKS[what]} <b>{NAMES[what].capitalize()}</b> · {escape(tour.name)}", _state(w, what)]
    if w and w.draft.status != "done":
        lines.append(_timing(w, what))
    lines += _mine(w, what, own)
    rows = []
    if extra:
        rows = extra
    else:
        if w and w.draft.status == "live" and (getattr(w, "bid", None) or not private or RULES[what].on_turn(w) in {t.id for t in own}):
            rows += (coach_buttons if what == COACH else pitch_buttons).turn_rows(w)
        if private and is_draft_admin(session, person):
            rows += _admin(w, what, tour.id)
        rows.append([_press("🔄 Refresh", what, tour.id, "show")])
        desk = coach_desk.CoachDesk if what == COACH else pitch_desk.PitchDesk
        app = desk.link(None, None, desk.button, f"/t/{tour.id}/{desk.page}") if w else None
        if app:
            rows.append([app])
    return "\n\n".join(lines), rows


def _find(session, what, person, chat_id):
    """The page to show for a command: the only tournament, or the one that is being drafted, else a choice."""
    rows = _choices(session, what, person, chat_id)
    if not rows:
        return (f"{MARKS[what]} No {NAMES[what]} here yet. " + (
            "An admin turns on <b>Clubs and coaches</b> on the tournament's page of the website first." if what == COACH else
            "An admin sets the tournament's Pitch to <b>Home grounds</b> on the website first.")), []
    busy = [t for t in rows if _rank(session, t, what)[0] < 2]
    if len(rows) == 1 or len(busy) == 1:
        return page(session, what, (busy or rows)[0], person, chat_id > 0)
    return f"{MARKS[what]} <b>{NAMES[what].capitalize()}</b>: which tournament?", [[_press(t.name[:50], what, t.id, "show")] for t in rows[:10]]


# ── Commands ─────────────────────────────────────────────────────────

def _command(what):
    async def handler(update, context):
        if update.effective_message is None or update.effective_user is None:
            return
        try:
            words, rows = await S._read(lambda session: _find(session, what, update.effective_user.id, update.effective_chat.id))
        except Exception:
            logger.exception("a draft page failed")
            words, rows = SORRY, []
        await update.effective_message.reply_text(words[:4000], parse_mode="HTML", reply_markup=InlineKeyboardMarkup(rows) if rows else None)
    return handler


coachdraft, pitchdraft = _command(COACH), _command(PITCH)


def _in_this_group(run):
    """In a group, /sign and /counter are about the tournament that is told there."""
    async def handler(update, context):
        if update.effective_message is None or update.effective_user is None:
            return
        chat = update.effective_chat.id
        held = await S._read(lambda session: next((t.id for t in _held(session, chat)), None)) if chat < 0 else None
        await run(update, SimpleNamespace(args=context.args, chat_data=dict(tournament=held)))
    return handler


sign, counter = _in_this_group(coach_buttons.sign), _in_this_group(coach_buttons.counter)


def _sell(session, person, chat_id):
    """/sold: the coach on the table goes to the highest offer now. Returns what to say."""
    from services.franchise_draft import is_draft_admin
    if not is_draft_admin(session, person):
        return "Only Draft Admins can do that. If your club doesn't want him, press Not for us under the coach."
    rows = _held(session, chat_id) if chat_id < 0 else _choices(session, COACH, person, chat_id)
    on = [t for t in rows if (w := C.world(session, t.id)) and w.draft.status == "live" and w.bid]
    if len(on) > 1:
        return f"More than one coach is on the table: {', '.join(t.name for t in on)}. Send /sold in the group of the tournament you mean."
    if not on:
        return "No coach is on the table now. /sold works in the coach draft, after a club has picked a coach. For the player auction use /asold."
    session.commit()        # what follows has its own transaction
    coach, club, price = C.sell(on[0])
    return f"🔨 {coach.name} is sold to {club} for {C.money(price)}."


def _ask_ai(session, person, chat_id):
    """/aicoach: ``(words, rows)``, the question with its button."""
    from services.franchise_draft import is_draft_admin
    if not is_draft_admin(session, person):
        return "Only Draft Admins can do that.", []
    rows = _held(session, chat_id) if chat_id < 0 else _choices(session, COACH, person, chat_id)
    on = [t for t in rows if (w := C.world(session, t.id)) and coach_ai.missing(w)]
    if not on:
        return "No club misses a coach." if rows else _find(session, COACH, person, chat_id)[0], []
    if len(on) > 1:
        return "🤖 The AI picks the coaches: for which tournament?", [[_press(t.name[:50], COACH, t.id, "ai")] for t in on[:10]]
    said, extra = _act(session, COACH, on[0], "ai", None, chat_id > 0)
    words, rows = page(session, COACH, on[0], person, chat_id > 0, extra)
    return f"{words}\n\n❓ {said}", rows


async def aicoach(update, context):
    if update.effective_message is None or update.effective_user is None:
        return
    try:
        words, rows = await S._read(lambda session: _ask_ai(session, update.effective_user.id, update.effective_chat.id))
    except Exception:
        logger.exception("/aicoach failed")
        words, rows = SORRY, []
    await update.effective_message.reply_text(words[:4000], parse_mode="HTML", reply_markup=InlineKeyboardMarkup(rows) if rows else None)


async def sold(update, context):
    if update.effective_message is None or update.effective_user is None:
        return
    try:
        words = await S._read(lambda session: _sell(session, update.effective_user.id, update.effective_chat.id))
    except C.Refused as no:
        words = str(no)
    except Exception:
        logger.exception("/sold failed")
        words = SORRY
    await update.effective_message.reply_text(words)


# ── Buttons ──────────────────────────────────────────────────────────

def _act(session, what, tour, act, seconds, private):
    """What a Draft Admin's button does: ``(what to say, buttons that ask first or None)``."""
    rules = RULES[what]
    back = [_press("‹ Back", what, tour.id, "show")]
    ask = lambda words, do: [[_press(words, what, tour.id, do)], back]
    if act == "start":
        if what == PITCH:
            return "How long for each pick? The first team is on the clock at once.", [*_grid([_press(C.span(s), what, tour.id, f"go-{s}") for s in TIMES]), back]
        w = C.world(session, tour.id)
        return f"The first club is on the clock at once. With these times the draft takes about {C.span(C.longest(w))} if everyone uses all their time." if w else None, ask("✅ Start now", "go")
    if act == "ai":
        w = C.world(session, tour.id)
        return (f"The AI signs {coach_ai.missing(w)} coaches now, so that every club has all six kinds. It looks at each squad, the owner's own list, the purse and the match fees. "
                "Nobody can counter, and the draft is over." + (" The coach on the table goes to the highest offer first." if w.bid else "") + " You can take it back.") if w else None, ask("✅ Let the AI pick now", "aiok")
    if act in ("undo", "end"):
        w = C.world(session, tour.id) if what == COACH else None
        if act == "undo" and w and coach_ai.last(w):
            return "Everything the AI picked goes back.", ask("✅ Take it back", "undook")
        words = "The draft stops there until you press Go on." if act == "undo" else "Picks that are left are made for the teams." if what == PITCH else "No more picks. Free coaches can still be signed in Stats HQ."
        return words, ask("✅ Take back the last pick" if act == "undo" else "✅ End the draft now", f"{act}ok")
    if act in ("time", "offer") and seconds is None:
        choices = TIMES if act == "time" else OFFERS
        return ("How long for each pick?" if act == "time" else "How long can others offer more?") + " It counts from the next one on.", [
            *_grid([_press(C.span(s) if s else "No counters", what, tour.id, f"{act}-{s}") for s in choices]), back]
    session.commit()        # what follows has its own transaction
    if act == "go":
        C.start(tour) if what == COACH else P.start(tour, seconds=seconds or P.SECONDS)
        return f"The {NAMES[what]} has started.", None
    if act == "aiok" and what == COACH:
        return coach_ai.said(coach_ai.run(tour)), None
    if act == "time":
        rules.times(tour, seconds=seconds)
        return f"Time for a pick: {C.span(seconds)}.", None
    if act == "offer" and what == COACH:
        C.times(tour, counter=seconds)
        return f"Time to counter: {C.span(seconds)}." if seconds else "Nobody can counter a pick now.", None
    does = dict(pause=(rules.pause, "Paused."), resume=(rules.resume, "The draft goes on."), undook=(rules.undo, "It was taken back." if what == COACH else "The last pick was taken back. Press Go on when you are ready."), endok=(rules.finish, "The draft is over."))
    if act not in does:
        return "This button is too old. Send the command again.", None
    does[act][0](tour)
    return does[act][1], None


async def pressed(update, context):
    query, me = update.callback_query, update.callback_query.from_user.id
    _, what, tour_id, asked = query.data.split(":")
    act, _, seconds = asked.partition("-")
    seconds = int(seconds) if seconds else None
    chat = query.message.chat.id if query.message else me

    def run(session):
        """``(what the tap says, loudly, words, rows)``. Words None: the message stays."""
        from services.franchise_draft import is_draft_admin
        from services.stats_hub import book
        if int(tour_id) == 0:
            return None, False, *_find(session, what, me, chat)
        tour = book.visible(session, int(tour_id))
        if tour is None:
            return "That tournament isn't available.", True, None, None
        if act == "show":
            return None, False, *page(session, what, tour, me, chat > 0)
        if not is_draft_admin(session, me):
            return "Only Draft Admins can do that.", True, None, None
        try:
            said, extra = _act(session, what, tour, act, seconds, chat > 0)
        except C.Refused as no:
            return str(no)[:200], True, None, None
        session.expire_all()
        words, rows = page(session, what, tour, me, chat > 0, extra)
        if act == "aiok":       # too long for the tap's own answer
            words, said = f"{words}\n\n🤖 {escape(said)}", said.split(". ")[0] + "."
        return (None, False, f"{words}\n\n❓ {said}", rows) if extra else (said, False, words, rows)
    try:
        said, loud, words, rows = await S._read(run)
    except Exception:
        logger.exception("a draft button failed")
        said, loud, words, rows = SORRY, True, None, None
    await query.answer(said, show_alert=loud)
    if words is None:
        return
    try:
        await query.edit_message_text(words[:4000], parse_mode="HTML", reply_markup=InlineKeyboardMarkup(rows) if rows else None)
    except Exception as exc:        # the same words already, or an old message
        logger.info("a draft page stays as it is (%s)", type(exc).__name__)


# ── The clock ────────────────────────────────────────────────────────

async def _beat(context):
    try:
        await asyncio.to_thread(draft_bot.beat, context.bot.username)
    except Exception as exc:
        logger.warning("It could not be noted that this bot is running (%s).", type(exc).__name__)


def start_clock(application):
    """Watch both drafts: whose time is up, and what to tell. Safe with a second copy running, as in a deploy."""
    once = dict(max_instances=1, coalesce=True, misfire_grace_time=30)
    application.job_queue.run_repeating(_beat, interval=draft_bot.BEAT, first=2, name="draft_bot_beat", job_kwargs=once)
    application.job_queue.run_repeating(coach_desk.CoachDesk(("group",)).look, interval=coach_desk.EVERY, first=5, name="coach_draft", job_kwargs=once)
    application.job_queue.run_repeating(pitch_desk.PitchDesk(("group",)).look, interval=coach_desk.EVERY, first=6, name="pitch_draft", job_kwargs=once)


def home_rows():
    """For the bot's first menu."""
    return [[_press("🧢 Coach draft", COACH, 0, "show"), _press("🏟 Pitch draft", PITCH, 0, "show")]]


def register(application):
    for name, run in (("coachdraft", coachdraft), ("pitchdraft", pitchdraft), ("sign", sign), ("counter", counter), ("sold", sold), ("aicoach", aicoach)):
        application.add_handler(CommandHandler(name, run))
    application.add_handler(CallbackQueryHandler(pressed, pattern=PRESS))
    application.add_handler(CallbackQueryHandler(coach_buttons.pressed, pattern=coach_buttons.PRESS))
    application.add_handler(CallbackQueryHandler(pitch_buttons.pressed, pattern=pitch_buttons.PRESS))
