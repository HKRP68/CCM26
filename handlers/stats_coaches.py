"""/coaches and /coachstats in Stats HQ; /sign, /counter and the buttons to pick in the coach draft.

The draft is in the Draft-auction bot, which registers what belongs to it
(``franchise_club_drafts``). Stats HQ says so to whoever asks for it there.
"""
import logging

from telegram import InlineKeyboardButton as Button, InlineKeyboardMarkup
from telegram.ext import CallbackQueryHandler, CommandHandler, filters

from handlers import stats_bot as S
from services import club_coaches as C, draft_bot

logger = logging.getLogger(__name__)
#: ``co:<what>:<tournament>:<turn, team, or pick on the table>``. A button of an earlier pick is told so.
#: ``y<coach>-<lakh>``: at the club's own price, ``c<lakh>``: a counter,
#: ``o``: this club doesn't want him, ``z``: an admin sells him now.
PRESS = r"^co:(x|q|Q|o|z|k(?:head|bat|pace|spin|field|mental)|[pf]\d{1,9}|y\d{1,9}(?:-\d{1,6})?|c\d{1,6}):\d{1,9}:\d{1,9}$"


def _short(name):
    first, _, rest = name.partition(" ")
    return f"{first[0]}. {rest}" if rest and "." not in first else name


def turn_rows(w, act="x"):
    """The buttons under "it's your turn": coaches or kinds, then the coach, then sure or not."""
    team_id = C.on_turn(w)
    if team_id is None or w.draft.status != "live":
        return []
    press = lambda words, what: Button(words, callback_data=f"co:{what}:{w.draft.tournament_id}:{w.draft.turn}")
    if w.bid:
        least = C.least(w.bid)
        buttons = [Button(f"Counter: {C.money(price)}", callback_data=f"co:c{price // C.LAKH}:{w.draft.tournament_id}:{w.bid.n}") for price in (least, *C.raises(least))]
        table = lambda words, what: Button(words, callback_data=f"co:{what}:{w.draft.tournament_id}:{w.bid.n}")
        return [buttons[:2], buttons[2:], [table("🙅 Not for us", "o"), table("🔨 Sold now (admin)", "z")]]
    can, back = C.options(w, team_id), press("‹ Back", "x")
    if act[0] == "p":
        coach = next((c for c in can if str(c.id) == act[1:]), None)
        if coach:
            higher = [press(f"for {C.money(price)}", f"y{coach.id}-{price // C.LAKH}") for price in C.raises(coach.price) if C.contested(w, coach) and price <= w.clubs[team_id].purse]
            return [[press(f"✅ Sign {coach.name} for {C.money(coach.price)}", f"y{coach.id}")], *([higher] if higher else []), [back]]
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


def _to_the_draft(w):
    """While the draft is on: a button to the bot it is in. When that bot isn't known, the buttons to pick."""
    if w.draft.status not in ("live", "paused"):
        return []
    link = draft_bot.link("coachdraft")
    return [[Button("Pick in the Draft-auction bot", url=link)]] if link else turn_rows(w)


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
        return card, _to_the_draft(w)
    club = w.clubs[team.id]
    money = [["Purse", C.money(club.purse)], ["Coaches cost a home match", C.money(sum(s.fee for s in club.staff))], ["Ticket", str(club.ticket)], ["Shirt sponsor", club.sponsor["name"] if club.sponsor else "none yet"]]
    if d.status == "done":
        money.insert(1, ["Fans", f"{club.fans:,}"])
        money.append(["Shop and stadium", f"+{C.money(sum(i.earned for i in club.shop.values()))} so far" if club.shop else "nothing yet"])
        if tour.injuries_enabled:
            money.append(["Physio", f"{club.physio.name} {C.stars(club.physio.stars)}" if club.physio else "none yet"])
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
    else:
        rows = _to_the_draft(w)
    card.note = "In Stats HQ you make your list of coaches for the draft, set the ticket price, open your club shop, hire a physio and see every rupee."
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


def _record(r):
    return f"{r['w']}-{r['l']}" + (f"-{r['t']}" if r["t"] else "")


def _percent(r):
    return "–" if r["pct"] is None else f"{r['pct']:.0f}%"


def coach_stats_card(session, tour, name=""):
    """Every coach by wins, or the one a name means."""
    from models import TournamentTeam
    from services.stats_hub import coach_stats
    card, d = S.Card(f"{tour.name}: coach stats", f"/t/{tour.id}/stats/coaches", button="Every coach"), coach_stats.table(session, tour)
    if d is None:
        card.path = f"/t/{tour.id}"
        return card.text("Clubs have no coaches in this tournament.")
    clubs = {t.id: t.name for t in session.query(TournamentTeam).filter_by(tournament_id=tour.id)}
    rows = d["coaches"]
    if name:
        wanted = name.casefold().replace(".", " ").split()
        parts = lambda r: r["name"].casefold().replace(".", " ").split()
        rows = [r for r in rows if all(any(part.startswith(x) for part in parts(r)) for x in wanted)]
        if not rows:
            return card.text(f"No coach called {name[:40]} has had a club here.")
        if len(rows) == 1:
            r = rows[0]
            card = S.Card(f"{r['name']} {C.stars(r['stars'])}", f"/t/{tour.id}/coachstats/{r['id']}", button="The whole story").text(f"{r['about']}, {clubs.get(r['team'], 'no club now')}")
            table = [["Matches", r["m"]], ["Won, lost" + (", tied" if r["t"] else ""), _record(r).replace("-", ", ")], ["Win rate", _percent(r)], ["At home", f"{r['home_w']} of {r['home_m']}"]]
            if r["titles"]:
                table.append(["Titles", r["titles"]])
            table += [["Signed for", C.money(r["price"])], ["Fees so far", C.money(r["fees"])]] + ([["Each win cost", C.money(r["a_win"])]] if r["a_win"] is not None else [])
            card.table(None, table)
            return card.text(r["did"]["line"] + ".") if r["did"] else card
    if not rows:
        return card.text("No coach has a club yet. Their figures start with the first signing.")
    card.table(["Coach", "Mat", "W-L", "Win"], [[f"{n}. {_short(r['name'])}", r["m"], _record(r), _percent(r)] for n, r in enumerate(rows[:15], 1)])
    best = [(k["name"], max((r for r in d["coaches"] if r["kind"] == k["key"] and r["did"] and r["did"]["sort"] > 0), key=lambda r: r["did"]["sort"], default=None)) for k in d["kinds"]]
    if not name and any(r for _k, r in best):
        card.text("Best of each kind\n" + "\n".join(f"{kind}: {r['name']}, {r['did']['line'][:1].lower() + r['did']['line'][1:]}" for kind, r in best if r))
    card.note = "A match counts for a coach who was in the staff when it was played. One coach: /coachstats Fleming"
    return card


async def coachstats(update, context):
    """/coachstats: every coach's record. /coachstats Fleming: one coach."""
    if update.effective_message is None:
        return
    text, held = " ".join(context.args or [])[:100], context.chat_data.get("tournament")

    def build(session):
        tour, name = S.choose(session, text, held)
        return (coach_stats_card(session, tour, name), ()) if tour else None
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
            if act == "z":
                from services.franchise_draft import is_draft_admin
                if not is_draft_admin(session, me):
                    return "Only Draft Admins can do that. If your club doesn't want him, press Not for us.", True, None
                coach, club_name, price = C.sell(tour, n=given)
                return f"{coach.name} is sold to {club_name} for {C.money(price)}.", False, []
            if act[0] in "co":
                if w is None or w.bid is None or w.bid.n != int(given):
                    return "Too late: that pick is over.", True, []
                mine = [i for i in own if i in w.clubs]
                if not mine:
                    return "Only the owner and co-owners of a team can do that.", True, None
                if act == "o":
                    for team_id in [i for i in mine if i in C.waiting(w)] or mine[:1]:
                        left = C.decline(tour, team_id, only=me, n=int(given))
                    return (f"OK. {len(left)} other club{'' if len(left) == 1 else 's'} can still offer more." if left else "Nobody else wants him, so he is sold."), False, None if left else []
                team_id, price = next((i for i in mine if C.no_counter(w, i, int(act[1:]) * C.LAKH) is None), mine[0]), int(act[1:]) * C.LAKH
                coach = C.counter(tour, team_id, price, by=me, only=me, n=int(given))
                return f"You offer {C.money(price)} for {coach.name}.", False, []
            if w is None or w.draft.status != "live" or w.draft.turn != int(given):
                return "That pick is over." if w is None or w.draft.status != "paused" else "The draft is paused.", True, []
            team_id = C.on_turn(w)
            if team_id is None:
                return "The next club is being called. Try again in a moment.", True, None
            if team_id not in own:
                return f"It's {w.clubs[team_id].team.name}'s turn. Only its owner can pick.", True, None
            if act[0] == "y":
                coach_id, _, lakh = act[1:].partition("-")
                coach = C.pick(tour, team_id, coach_id, price=int(lakh) * C.LAKH if lakh else None, by=me, only=me, turn=int(given))
                return outcome(_now(tour), coach), False, []
            if act == "Q":
                C.skip(tour, team_id, only=me, turn=int(given))
                return "You passed.", False, []
        except C.Refused as no:
            return str(no), True, None
        about = next((c for c in C.options(w, team_id) if act[0] == "p" and str(c.id) == act[1:]), None)
        words = f"{about.name}: {C.KINDS[about.kind][1]} {C.money(about.fee)} a home match." if about else None
        if about and C.contested(w, about):
            words += f" Others can counter, so you can offer more. Your own price: /sign {_short(about.name)} 5.5"[:190 - len(words)]
        return words, False, turn_rows(w, act)
    try:
        said, loud, rows = await S._read(run)
    except Exception:
        logger.exception("a coach button failed")
        await query.answer(S.SORRY, show_alert=True)
        return
    await query.answer(said, show_alert=loud)
    if rows is None:
        return
    links = [r for r in getattr(query.message.reply_markup, "inline_keyboard", ()) if not (r[0].callback_data or "").startswith("co:")] if query.message else []
    try:
        await query.edit_message_reply_markup(InlineKeyboardMarkup([*rows, *links]))
    except Exception as exc:
        logger.info("The draft's buttons were not redrawn (%s).", type(exc).__name__)


def outcome(w, coach):
    """What a pick did: is he on the table, or signed?"""
    return f"{coach.name}: other clubs have {C.span(w.draft.counter_seconds)} to offer more." if w and w.bid and w.bid.c == coach.id else f"{coach.name} signed!"


def _drafting(session, person, held=None):
    """``[(tournament, their teams, w)]`` of this person where the coach draft is on. Only of the
    tournament this chat has chosen (``held``) when its draft is on, also when they have no club there."""
    from models import Tournament
    from services.stats_hub import club
    found = {}
    for tour, team in club.mine(session, person):
        if tour.status == "active":
            found.setdefault(tour.id, (tour, []))[1].append(team)
    on = [(tour, teams, w) for tour, teams in found.values() if (w := _now(tour)) and w.draft.status == "live"]
    here = [row for row in on if row[0].id == held]
    if on and not here and held and (tour := session.get(Tournament, held)) and (w := _now(tour)) and w.draft.status == "live":
        raise C.Refused(f"This chat is on {tour.name}, and you have no club there. Send me the command in our private chat instead.")
    return here or on


async def _say(update, run):
    if update.effective_message is None or update.effective_user is None:
        return
    try:
        words = await S._read(run)
    except C.Refused as no:
        words = str(no)
    except Exception:
        logger.exception("a coach command failed")
        words = S.SORRY
    await update.effective_message.reply_text(words)


async def counter(update, context):
    """/counter 5.25: offer more for the coach on the table."""
    text, me, held = " ".join(context.args or []), update.effective_user.id if update.effective_user else None, context.chat_data.get("tournament")

    def run(session):
        price = C.rupees(text)
        for tour, teams, w in _drafting(session, me, held):
            if w.bid is None:
                continue
            if price is None:
                return f"Give the price in crore, for example /counter {C.least(w.bid) / C.CRORE:g}"
            team = next((t for t in teams if C.no_counter(w, t.id, price) is None), teams[0])
            coach = C.counter(tour, team.id, price, by=me, only=me, n=w.bid.n)
            return f"{team.name} offer {C.money(price)} for {coach.name}."
        return "There is no pick to counter now. /counter works for owners and co-owners, while a coach draft is on and a coach is on the table."
    await _say(update, run)


async def sign(update, context):
    """/sign Fleming 5.5: pick a coach on your turn, at your own price."""
    words, me, held = list(context.args or []), update.effective_user.id if update.effective_user else None, context.chat_data.get("tournament")

    def run(session):
        name, price = " ".join(words), None
        for n in (2, 1):        # "5.5 cr" or "5.5"
            if len(words) > n and (price := C.rupees(" ".join(words[-n:]))) is not None:
                name = " ".join(words[:-n])
                break
        if not name:
            return "Name the coach and your price in crore, for example /sign Fleming 5.5"
        on = _drafting(session, me, held)
        for tour, teams, w in on:
            team = next((t for t in teams if t.id == C.on_turn(w)), None)
            if team is None:
                continue
            wanted = name.casefold().replace(".", " ").split()
            found = [c for c in C.free(w) if all(any(part.startswith(x) for part in c.name.casefold().replace(".", " ").split()) for x in wanted)]
            if len(found) != 1:
                return f"No free coach is called {name[:40]}." if not found else "Which one? " + ", ".join(c.name for c in found[:6])
            coach = C.pick(tour, team.id, found[0].id, price=price, by=me, only=me, turn=w.draft.turn)
            return outcome(_now(tour), coach)
        return "It isn't your turn." if on else "No coach draft of yours is on now."
    await _say(update, run)


def _now(tour):
    import database
    with database.engine.connect() as db:
        return C.world(db, tour.id)


async def moved(update, context):
    """Stats HQ, in private: the drafts are in the Draft-auction bot. In a group that bot answers itself."""
    page = "pitchdraft" if (update.effective_message.text or "").lower().startswith("/pitch") else "coachdraft"
    link = await S._read(lambda session: draft_bot.link(page))
    await update.effective_message.reply_text(f"The {'pitch' if page == 'pitchdraft' else 'coach'} draft is in the Draft-auction bot. Send /{page} there.",
                                              reply_markup=InlineKeyboardMarkup([[Button("Open the draft", url=link)]]) if link else None)


def register(application):
    application.add_handler(CommandHandler("coaches", coaches))
    application.add_handler(CommandHandler("coachstats", coachstats))
    application.add_handler(CommandHandler(["coachdraft", "pitchdraft", "sign", "counter", "sold", "aicoach"], moved, filters=filters.ChatType.PRIVATE))
    application.add_handler(CallbackQueryHandler(pressed, pattern=PRESS))      # "Pay", and the buttons of a draft told before it moved
