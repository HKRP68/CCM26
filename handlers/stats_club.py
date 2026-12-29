"""Stats HQ for the people who run a team: /myclub, /ready, /teamsheet, /skipper, /ground, /spirit and /teamnews."""
import asyncio
import logging

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import CallbackQueryHandler, CommandHandler

from handlers import stats_bot as S
from services.rich_message import edit_rich

logger = logging.getLogger(__name__)
TOLD = {
    "on": "🔔 On. On match days I write to you here in the morning: who you play and whether your team is ready. After each match: the result, your place, what you still need, and what moved in the dressing room.",
    "off": "🔕 Off. I won't write to you about your team. The figures stay in /myclub.",
}
NO_TEAM = "You don't run a team in {}. The admin of the tournament sets who owns a team."


def _signed(value):
    return f"{value:+.1f}".replace("-", "−")


def club_card(session, tour, team):
    from services.stats_hub import club, owner_news
    state, room = club.progress(session, tour, team), club.room(session, tour, team)
    card = S.Card(team.name, f"/t/{tour.id}/club/{team.id}", button="Open the club").text(tour.name)
    rows = [["Place", owner_news.club_place(state)]] if state["place"] else []
    rows += [["Points", state["points"]], ["Won, lost", f"{state['won']}, {state['lost']}"]]
    if state["form"]:
        rows.append(["Last five", " ".join(state["form"])])
    card.table(None, rows)
    if room:
        rows = [["Morale", f"{room['morale']}, {room['morale_word']}"], ["Unity", f"{room['unity']}, {room['unity_word']}"], ["Captain form", room["cpi"]]]
        if room["fans"] is not None:
            rows.append(["Fans", f"{room['fans']:,}"])
        if room["reputation"] is not None:
            rows.append(["Reputation", ", ".join(filter(None, [str(room["reputation"]), room["tier"]]))])
        if room["counts"]:
            rows.append(["Every player gets", _signed(room["spirit"])])
        card.table(None, rows, "Dressing room")
        card.text(f"Captain {room['captain']}" + (f": {room['captain_bonus']}" if room["captain_bonus"] else ", injured" if room["captain_hurt"] else "") if room["captain"] else
                  "No captain is set, so the players get no captain bonus.")
        if room["path"]:
            last = room["path"][-1]
            card.text(f"Last match: morale {last['morale_was']} → {last['morale']}, unity {last['unity_was']} → {last['unity']}. Why: {', '.join(last['why'])}.")
    if state["hurt"]:
        card.text("Injured: " + ", ".join(f"{name or 'Player'} ({n})" for name, _what, n in state["hurt"][:6]))
    if state["next"]:
        card.text("Next: " + club.next_line(session, state["next"][0], team.id))
    card.note = f"{state['need']}." if state["need"] and tour.status != "completed" else None
    return card


def spirit_card(session, tour):
    from models import TournamentTeam
    from services.stats_hub import club
    card = S.Card(f"{tour.name}: dressing rooms", f"/t/{tour.id}/table/spirit")
    rows = club.rooms(session, tour, session.query(TournamentTeam).filter_by(tournament_id=tour.id).all())
    if not rows:
        return card.text("Morale, unity and fans are not used in this tournament.")
    card.table(["Team", "Morale", "Unity", "Captain"], [[f"{n}. {r['name']}", r["morale"], r["unity"], r["cpi"]] for n, r in enumerate(rows, 1)])
    without = [r["name"] for r in rows if not r["captain"]]
    if without:
        card.text("No captain set: " + ", ".join(without))
    card.note = "Morale and unity lift or lower every player a little. Captain is the captain's form."
    return card


async def myclub(update, context):
    if update.effective_message is None or update.effective_user is None:
        return
    person, text, held = update.effective_user.id, " ".join(context.args or [])[:100], context.chat_data.get("tournament")
    private = update.effective_chat.type == "private"

    def build(session):
        from models import TournamentTeam
        from services.stats_hub import book as B, club, owner_news
        if private:
            owner_news.reached(person)
        tour, rest = S.choose(session, text, held)
        if tour is None:
            return None
        if rest:
            named = [t for t in session.query(TournamentTeam).filter_by(tournament_id=tour.id) if B.norm(rest) in B.norm(t.name) or B.norm(rest) == B.norm(t.short_name)]
            return (club_card(session, tour, named[0]), ()) if named else (S.team_card(session, tour, rest), ())
        own = club.mine(session, person)
        here = [row for row in own if row[0].id == tour.id] or ([row for row in own if row[0].status == "active"] if not text and not held else [])
        if not here:
            return S.Card("Your team", f"/t/{tour.id}", button="Open Stats HQ").text(NO_TEAM.format(tour.name)), ()
        card = club_card(session, *here[0])
        card.extra = [(team.name[:40], f"/t/{t.id}/club/{team.id}") for t, team in here[1:5]]
        return card, ()
    await S._answer(update, context, build)


def sheet_card(session, tour, team):
    """The saved team of one side, for its owner only."""
    from services import team_sheet as T
    card = S.Card(f"{team.name}: Playing XI", f"/t/{tour.id}/xi/{team.id}", button="Set my team").text(tour.name)
    board = T.board(session, tour, team) if tour.status != "completed" else None
    if board is None:
        return card.text("In this tournament the captains pick their Playing XI in the chat, after the toss."), ()
    state, words = T.standing(session, tour, team)
    names, sheet = {p["id"]: p["name"] for p in board["players"]}, board["saved"].get(T.MAIN)
    said = lambda ids: [names.get(i, "left your squad") for i in ids]
    if sheet:
        card.text("Bat First XI:\n" + "\n".join(f"{n}. {name}" for n, name in enumerate(said(sheet["xi"]), 1)))
        if sheet["impact"]:
            card.text("Impact options: " + ", ".join(said(sheet["impact"])))
    other = board["saved"].get(T.BOWL)
    if other:
        in_, out = [i for i in other["xi"] if i not in sheet["xi"]] if sheet else [], [i for i in sheet["xi"] if i not in other["xi"]] if sheet else []
        card.text("Bowl First XI: " + (f"{', '.join(said(in_))} for {', '.join(said(out))}." if in_ else "the same eleven in another order."))
    elif sheet:
        card.text("Bowl First XI: the same team. You can name another one in the Mini App.")
    card.text({"ready": "✅ Ready. After the toss this team plays by itself.", "none": "⚠️ No team is saved. After the toss nobody picks: your last Playing XI would play, or your best one."}.get(state, f"⚠️ {words}"))
    card.note = "Only you see this before the toss. Your Impact Player can only be one of the five options." if board["options"] else "Only you see this before the toss."
    if state == "ready":
        return card, ()
    return card, ((InlineKeyboardButton("Use my best team" if state == "none" else "Put it right for me", callback_data=f"xi:best:{tour.id}:{team.id}"),),)


def ready_card(session, tour, team):
    """What the team still needs before its next matches, for its owner only."""
    from services import match_ready as R
    from services.stats_hub import ready_news as T
    from utils.tournament_time import format_ist
    card = S.Card(f"{team.name}: Match Ready", f"/t/{tour.id}/club/{team.id}", button="Open my club").text(tour.name)
    board = R.board(session, tour, team, scout=True)
    if board is None:
        return card.text("There is nothing to prepare now: your team has no match left to play." if tour.status == "completed" or not R.matches(session, tour, team)[1] else
                         "This tournament asks nothing of you before a match.")
    when = f"Day {board['day']}" + ("" if board["open"] else f", opens {format_ist(board['opens'])}") if board["day"] else "Next match"
    card.text("\n\n".join([when, *("\n".join([T.game_line(g), *T.opponent_lines(g)]) for g in board["games"][:T.SHOWN])]))
    card.text(("✅ You are Match Ready." if board["ready"] else f"Match Ready: {board['done']} of {board['of']}") + "\n" + "\n".join(
        " ".join(T.item_line(i)) + (f" {T.COMMANDS[i['go']]}" if i["ok"] is False else "") for i in board["items"]))
    card.note = "Only you see this. The ticks change by themselves."
    return card


async def ready(update, context):
    """/ready: is the team ready for its next matches, and what is missing."""
    if update.effective_message is None or update.effective_user is None:
        return
    person, text, held = update.effective_user.id, " ".join(context.args or [])[:100], context.chat_data.get("tournament")
    if update.effective_chat.type != "private":
        name = getattr(context.bot, "username", None)
        button = InlineKeyboardButton("✅ Am I ready?", url=f"https://t.me/{name}?start=ready") if name else None
        await update.effective_message.reply_text("What your team still misses is for you only. See it in our private chat.",
                                                  reply_markup=InlineKeyboardMarkup([[button]]) if button else None)
        return

    def build(session):
        from services.stats_hub import club, owner_news
        owner_news.reached(person)
        tour, _rest = S.choose(session, text, held)
        if tour is None:
            return None
        own = club.mine(session, person)
        here = [row for row in own if row[0].id == tour.id] or ([row for row in own if row[0].status == "active"] if not text else [])
        if not here:
            return S.Card("Your team", f"/t/{tour.id}", button="Open Stats HQ").text(NO_TEAM.format(tour.name)), ()
        card = ready_card(session, *here[0])
        card.extra = [(team.name[:40], f"/t/{t.id}/club/{team.id}") for t, team in here[1:5]]
        return card, ()
    await S._answer(update, context, build)


async def teamsheet(update, context):
    """/teamsheet: the Playing XI and Impact options saved for the next match."""
    if update.effective_message is None or update.effective_user is None:
        return
    person, text, held = update.effective_user.id, " ".join(context.args or [])[:100], context.chat_data.get("tournament")
    if update.effective_chat.type != "private":
        name = getattr(context.bot, "username", None)
        button = InlineKeyboardButton("📋 Set my team", url=f"https://t.me/{name}?start=teamsheet") if name else None
        await update.effective_message.reply_text("Your team is a secret until the toss, so set it in our private chat.",
                                                  reply_markup=InlineKeyboardMarkup([[button]]) if button else None)
        return

    def build(session):
        from services.stats_hub import club, owner_news
        owner_news.reached(person)
        tour, _rest = S.choose(session, text, held)
        if tour is None:
            return None
        own = club.mine(session, person)
        here = [row for row in own if row[0].id == tour.id] or ([row for row in own if row[0].status == "active"] if not text else [])
        if not here:
            return S.Card("Your team", f"/t/{tour.id}", button="Open Stats HQ").text(NO_TEAM.format(tour.name)), ()
        card, rows = sheet_card(session, *here[0])
        card.extra = [(team.name[:40], f"/t/{t.id}/xi/{team.id}") for t, team in here[1:5]]
        return card, rows
    await S._answer(update, context, build)


async def set_right(update, context):
    """The button under /teamsheet that saves a legal team in one tap."""
    query = update.callback_query
    _, _, tour_id, team_id = query.data.split(":")

    def run(session):
        from services import team_sheet as T
        from services.stats_hub import book, club
        tour = book.visible(session, int(tour_id))
        team = next((t for t in club.run_by(session, tour, query.from_user.id) if t.id == int(team_id)), None) if tour else None
        if team is None:
            return "Only the owner and co-owners of a team can set it.", None
        try:
            T.set_right(session, tour, team, by=query.from_user.id, only=query.from_user.id)
        except T.Refused as no:
            return str(no), None
        return "Saved. You can still change it any time before the toss.", sheet_card(session, tour, team)
    try:
        said, made = await S._read(run)
    except Exception:
        logger.exception("the team could not be saved")
        await query.answer(S.SORRY, show_alert=True)
        return
    await query.answer(said, show_alert=made is None)
    if made:
        await S._send(update, context, *made)


def ground_card(session, tour, team, more=False):
    """The three pitches of one side, with buttons for its owner. ``more``: the groundstaff's jobs."""
    from services import home_ground as G
    card = S.Card(f"{team.name}: home ground", f"/t/{tour.id}/ground/{team.id}", button="Open the ground").text(" · ".join(filter(None, (tour.name, team.home_stadium))))
    board = G.board(session, tour, team) if tour.status != "completed" else None
    if board is None:
        return card.text("This tournament doesn't use home grounds: the pitches come with the schedule or from the host."), ()
    card.table(["Pitch", "Condition", "Good for"], [[f"{p['slot'] + 1}. {p['type']}", f"{p['level']}, {p['wear']}%" + (", damp" if p["damp"] else "") + (", resting" if p["resting"] else ""), p["helps"]] for p in board["pitches"]])
    press = lambda words, act: InlineKeyboardButton(words, callback_data=f"gr:{act}:{tour.id}:{team.id}")
    game, rows = next((m for m in board["matches"] if not m["fixed"] and not m["locked"]), None), []
    for m in board["matches"][:3]:
        on = m["slot"] if m["slot"] is not None else m["auto"]
        where = f"{m['fixed']} pitch, set by the admin" if m["fixed"] else "not chosen, the freshest then" if on is None else f"pitch {on + 1}" + (", told to both captains" if m["locked"] else "" if m["slot"] is not None else ", the freshest (you chose none)")
        card.text(f"v {m['vs']}: {where}")
    if board["draft"] in ("live", "paused"):
        card.text("The pitch draft is on. Until it is over you see the pitches you had.")
        card.path, card.button = f"/t/{tour.id}/pitches", "Open the draft"
    if board["open"] and not board["chosen"]:
        card.text("⚠️ You haven't chosen your pitches. Open the ground and pick three types before your first home match.")
    job = board["job"]
    if more and job["ready"]:
        rows = [tuple(press(f"{j['name']} {p['slot'] + 1}", f"j{MARK[j['key']]}{p['slot']}-{job['after']}") for p in board["pitches"]) for j in board["jobs"]] + [(press("‹ Back", "x"),)]
        card.note = " ".join(f"{j['name']}: {j['about']}" for j in board["jobs"])
        return card, tuple(rows)
    if game:
        card.text(f"Which pitch for the match v {game['vs']}?")
        rows.append(tuple(press(f"{'✅ ' if game['slot'] == p['slot'] else ''}{p['slot'] + 1}. {p['type']}", f"m{game['id']}-{p['slot']}") for p in board["pitches"]))
    if job["ready"]:
        rows.append((press("🚜 One groundstaff job", "jobs"),))
    elif job["done"]:
        card.text(f"Groundstaff: {next(j['name'] for j in board['jobs'] if j['key'] == job['done']['job']).lower()} on pitch {job['done']['slot'] + 1}, done. The next job comes after your next match.")
    card.note = "Every match wears its pitch. A worn one helps spinners and makes runs harder, for both teams. Your opponent sees your choice."
    return card, tuple(rows)


async def ground(update, context):
    """/ground: the owner's three home pitches."""
    if update.effective_message is None or update.effective_user is None:
        return
    person, text, held = update.effective_user.id, " ".join(context.args or [])[:100], context.chat_data.get("tournament")
    if update.effective_chat.type != "private":
        name = getattr(context.bot, "username", None)
        button = InlineKeyboardButton("🏟 My ground", url=f"https://t.me/{name}?start=ground") if name else None
        await update.effective_message.reply_text("Look after your pitches in our private chat.", reply_markup=InlineKeyboardMarkup([[button]]) if button else None)
        return

    def build(session):
        from services import home_ground
        from services.stats_hub import club, owner_news
        owner_news.reached(person)
        tour, _rest = S.choose(session, text, held)
        if tour is None:
            return None
        own = club.mine(session, person)
        here = [row for row in own if row[0].id == tour.id] or ([row for row in own if row[0].status == "active"] if not text else [])
        if not here:
            return S.Card("Your team", f"/t/{tour.id}", button="Open Stats HQ").text(NO_TEAM.format(tour.name)), ()
        if not text and not any(home_ground.on(row[0]) for row in here):        # another of theirs may have pitches to look after
            here = [row for row in own if row[0].status == "active" and home_ground.on(row[0])] or here
        card, rows = ground_card(session, *here[0])
        card.extra = [(team.name[:40], f"/t/{t.id}/ground/{team.id}") for t, team in here[1:5] if home_ground.on(t)]
        return card, rows
    await S._answer(update, context, build)


def _captain_line(p):
    return f"{p['name']} ({p['rating']})" if p["rating"] is not None else p["name"]


def skipper_card(session, tour, team, only=None):
    """The captain now, and the strongest players as buttons. ``only``: ids of the ones a typed name can mean."""
    from services import team_captain
    card = S.Card(f"{team.name}: captain", f"/t/{tour.id}/captain/{team.id}", button="See the whole squad").text(tour.name)
    board = team_captain.board(session, tour, team) if tour.status != "completed" else None
    if board is None:
        card.path, card.button = f"/t/{tour.id}", "Open Stats HQ"
        return card.text("A captain can't be named in this tournament."), ()
    now, wrong = next((p for p in board["players"] if p["id"] == board["captain"]), None), team_captain.words(board)
    if now:
        card.text(f"👑 {now['name']}" + (f": {now['bonus']}" if now["bonus"] and not now["hurt"] else ""))
    if wrong:
        card.text(f"⚠️ {wrong}")
    fit = [p for p in board["players"] if p["id"] != board["captain"] and (p["id"] in only if only else not p["hurt"] and p["playing"] is not False)][:8]
    gives = list(dict.fromkeys((p["role"], p["bonus"]) for p in fit if p["bonus"]))
    if gives:
        card.text("\n".join(f"{role}: {bonus}" for role, bonus in gives))
    if board["cost"]:
        card.text(f"Changing the captain costs your team {board['cost']:g} unity, once." + (f" {board['last_name']} led the last match." if board["last_name"] else ""))
    card.note = "It counts from your next match, and only when the captain is in the starting eleven. You can also send a name: /skipper Kohli"
    buttons = [InlineKeyboardButton(_captain_line(p)[:40], callback_data=f"cap:{p['id']}:{tour.id}:{team.id}") for p in fit]
    return card, tuple(tuple(buttons[i:i + 2]) for i in range(0, len(buttons), 2))


async def skipper(update, context):
    """/skipper: who leads your team. /skipper Kohli names him."""
    if update.effective_message is None or update.effective_user is None:
        return
    person, text, held = update.effective_user.id, " ".join(context.args or [])[:100], context.chat_data.get("tournament")
    private = update.effective_chat.type == "private"

    def build(session):
        from services import team_captain
        from services.stats_hub import club, owner_news
        if private:
            owner_news.reached(person)
        tour, name = S.choose(session, text, held)
        if tour is None:
            return None
        own = club.mine(session, person)
        here = [row for row in own if row[0].id == tour.id] or ([row for row in own if row[0].status == "active"] if text == name else [])
        if not here:
            return S.Card("Your team", f"/t/{tour.id}", button="Open Stats HQ").text(NO_TEAM.format(tour.name)), ()
        said, only = None, None
        if name:
            found = [(t, team, team_captain.find(session, t, team, name)) for t, team in here]
            here = [(t, team) for t, team, men in found if men] or here
            men = next((men for _t, _team, men in found if men), [])
            if len(men) == 1:
                try:
                    said = f"✅ {team_captain.choose(session, *here[0], men[0].id, only=person)} is your captain."
                except team_captain.Refused as no:
                    said = f"⚠️ {no}"
                session.expire_all()
            else:
                only, said = {p.id for p in men}, "Which one?" if men else f"Nobody in your squad is called {name[:40]}."
        card, rows = skipper_card(session, *here[0], only)
        if said:
            card.parts.insert(0, ("text", said))
        card.extra = [(team.name[:40], f"/t/{t.id}/captain/{team.id}") for t, team in here[1:5]]
        return card, rows
    await S._answer(update, context, build)


async def skipper_pressed(update, context):
    """A name under /skipper."""
    query = update.callback_query
    _, player_id, tour_id, team_id = query.data.split(":")

    def run(session):
        from services import team_captain
        from services.stats_hub import book, club
        tour, me = book.visible(session, int(tour_id)), query.from_user.id
        team = next((t for t in club.run_by(session, tour, me) if t.id == int(team_id)), None) if tour else None
        if team is None:
            return "Only the owner and co-owners of a team can name its captain.", None
        try:
            name = team_captain.choose(session, tour, team, player_id, only=me)
        except team_captain.Refused as no:
            return str(no), None
        session.expire_all()
        return f"{name} is your captain.", skipper_card(session, tour, team)
    try:
        said, made = await S._read(run)
    except Exception:
        logger.exception("the captain could not be saved")
        await query.answer(S.SORRY, show_alert=True)
        return
    await query.answer(said, show_alert=made is None)
    if made:
        card, rows = made
        await edit_rich(query, card.blocks(), card.html(), reply_markup=S.keyboard(context, update.effective_chat, card, rows))


MARK = {"roll": "r", "water": "w", "rest": "e"}
GROUND = r"^gr:(jobs|x|m\d{1,9}-[012]|j[rwe][012]-\d{1,9}):\d{1,9}:\d{1,9}$"


async def ground_pressed(update, context):
    """The buttons under /ground."""
    query = update.callback_query
    _, act, tour_id, team_id = query.data.split(":")

    def run(session):
        from services import home_ground as G
        from services.stats_hub import book, club
        tour = book.visible(session, int(tour_id))
        me = query.from_user.id
        team = next((t for t in club.run_by(session, tour, me) if t.id == int(team_id)), None) if tour else None
        if team is None:
            return "Only the owner and co-owners of a team can look after its ground.", None
        said = None
        try:
            if act[0] == "m":
                match, slot = act[1:].split("-")
                G.choose(session, tour, team, match, slot, only=me)
                said = f"That match is on pitch {int(slot) + 1}."
            elif act[0] == "j" and act != "jobs":
                job = next(k for k, mark in MARK.items() if mark == act[1])
                G.work(session, tour, team, act[2], job, by=me, only=me, after=act.split("-")[1])
                said = f"{G.JOBS[job][0]}: pitch {int(act[2]) + 1} is done."
        except G.Refused as no:
            return str(no), None
        session.expire_all()
        return said, ground_card(session, tour, team, more=act == "jobs")
    try:
        said, made = await S._read(run)
    except Exception:
        logger.exception("the ground could not be changed")
        await query.answer(S.SORRY, show_alert=True)
        return
    await query.answer(said, show_alert=made is None)
    if made:        # the same message, brought up to date
        card, rows = made
        await edit_rich(query, card.blocks(), card.html(), reply_markup=S.keyboard(context, update.effective_chat, card, rows))


async def spirit(update, context):
    if update.effective_message is None:
        return
    text, held = " ".join(context.args or [])[:100], context.chat_data.get("tournament")

    def build(session):
        tour, _rest = S.choose(session, text, held)
        return (spirit_card(session, tour), ()) if tour else None
    await S._answer(update, context, build)


def _switch(value):
    return InlineKeyboardMarkup([[InlineKeyboardButton("🔔 Turn on" if value == "off" else "🔕 Turn off", callback_data=f"news:{'on' if value == 'off' else 'off'}")]])


async def teamnews(update, context):
    """/teamnews, /teamnews on, /teamnews off."""
    message, chat = update.effective_message, update.effective_chat
    if message is None or update.effective_user is None:
        return
    if chat.type != "private":
        button = news_button(context)
        await message.reply_text("Messages about your team come in our private chat. Open it to turn them on or off.",
                                 reply_markup=InlineKeyboardMarkup([[button]]) if button else None)
        return
    asked, person = (context.args or [""])[0].lower(), update.effective_user.id

    def run(session):
        from services.stats_hub import club, owner_news
        owner_news.reached(person)
        if asked in ("on", "off"):
            owner_news.choose(person, asked)
        return owner_news.wants(person), [f"{team.name} ({tour.name})" for tour, team in club.mine(session, person) if tour.status == "active"]
    try:
        value, teams = await S._read(run)
    except Exception:
        logger.exception("team news could not be read")
        await message.reply_text(S.SORRY)
        return
    about = "\n\nYour teams: " + ", ".join(teams[:6]) if teams else "\n\nYou don't run a team in a running tournament yet. When you do, the messages start by themselves."
    await message.reply_text(TOLD[value] + about, reply_markup=_switch(value))


async def pressed(update, context):
    query = update.callback_query
    value = query.data.split(":")[1]
    from services.stats_hub import owner_news
    try:
        await asyncio.to_thread(owner_news.choose, query.from_user.id, value)
    except Exception:
        logger.exception("team news could not be changed")
        await query.answer(S.SORRY, show_alert=True)
        return
    await query.answer("Messages about your team are off. /teamnews turns them on again." if value == "off" else "Messages about your team are on.", show_alert=value == "off")
    # Under a letter the club button stays; only the switch changes.
    rows = [list(r) for r in getattr(query.message.reply_markup, "inline_keyboard", ())] if query.message else []
    kept = [r for r in rows if not str(r[0].callback_data or "").startswith("news:")]
    try:
        if str(query.message.text or "").startswith(("🔔", "🔕")):
            await query.edit_message_text(TOLD[value], reply_markup=_switch(value))
        else:
            await query.edit_message_reply_markup(InlineKeyboardMarkup([*kept, *_switch(value).inline_keyboard]))
    except Exception as exc:
        logger.info("The switch under a message was not redrawn (%s).", type(exc).__name__)


def news_button(context):
    """From a group into the private chat, where the messages come."""
    name = getattr(context.bot, "username", None)
    return InlineKeyboardButton("🔔 News about my team", url=f"https://t.me/{name}?start=teamnews") if name else None


def register(application):
    application.add_handler(CommandHandler("myclub", myclub))
    application.add_handler(CommandHandler("ready", ready))
    application.add_handler(CommandHandler("teamsheet", teamsheet))
    application.add_handler(CommandHandler("skipper", skipper))
    application.add_handler(CommandHandler("ground", ground))
    application.add_handler(CommandHandler("spirit", spirit))
    application.add_handler(CommandHandler("teamnews", teamnews))
    application.add_handler(CallbackQueryHandler(pressed, pattern=r"^news:(on|off)$"))
    application.add_handler(CallbackQueryHandler(set_right, pattern=r"^xi:best:\d{1,9}:\d{1,9}$"))
    application.add_handler(CallbackQueryHandler(ground_pressed, pattern=GROUND))
    application.add_handler(CallbackQueryHandler(skipper_pressed, pattern=r"^cap:\d{1,9}:\d{1,9}:\d{1,9}$"))
