"""One Telegram card per screen, with a matching HTML fallback."""
from html import escape

from telegram import InlineKeyboardButton as Button, InlineKeyboardMarkup

from engine.approach_modifiers import BATTING_APPROACHES, BOWLING_APPROACHES
from services import cipl_match as cm, hitfest_engine as hf, hitfest_tactics, rich_message as R
from services.rewind import game as G


def personal(tg, label, route, number=0):
    return Button(label, callback_data=f"rw26:{route}:{tg}:{number}")


def _rows(items, n=2):
    return [items[i:i + n] for i in range(0, len(items), n)]


class Card:
    def __init__(self, title):
        self.blocks = [R.heading(title, 3)]
        self.lines = [f"<b>{escape(title)}</b>"]
        self.keys = []

    def line(self, text, strong=False):
        self.blocks.append(R.paragraph(R.bold(text) if strong else text))
        self.lines.append(f"<b>{escape(text)}</b>" if strong else escape(text))

    def table(self, headers, rows):
        cells = [[R.cell(h, header=True) for h in headers]]
        self.lines.append("<b>" + "  ·  ".join(map(escape, headers)) + "</b>")
        for row in rows:
            cells.append([R.cell(str(v)) for v in row])
            self.lines.append("  ·  ".join(escape(str(v)) for v in row))
        self.blocks.append(R.table(cells, striped=True, compact=True))

    def details(self, title, lines):
        text = "\n".join(lines)
        self.blocks.append(R.details(title, [R.paragraph(text)]))
        self.lines.append(f"<blockquote expandable>{escape(title)}\n{escape(text)}</blockquote>")

    def back(self, tg):
        self.keys.append([personal(tg, "‹ My Rewind", "home")])
        return self

    @property
    def html(self):
        return "\n".join(self.lines)

    @property
    def markup(self):
        return InlineKeyboardMarkup(self.keys) if self.keys else None


def home(tg, days, now):
    current = G.unlocked(now)
    count = sum(status != "Playing" for status in days.values())
    end = now >= G.END
    c = Card("🕛 CMU REWIND 2026")
    c.line("One Last Chase  ·  22–31 December IST")
    if not current:
        c.line("Your first innings opens on 22 December at midnight IST. Preview any chapter below.")
    elif end:
        c.line("Happy New Year! Your scorecards and medals are here to stay.")
    else:
        c.line(f"Today  ·  {G.DAYS[current].name}", True)
        c.line("One match per chapter. Catch up through 31 December, 11:59 pm IST.")
    c.line(f"{count}/10 memories  ·  {sum(s == 'Won' for s in days.values())} wins", True)
    buttons = []
    for day, chapter in G.DAYS.items():
        state = days.get(day)
        if state and state != "Playing":
            mark = chapter.medal.split()[0]
        elif end:
            mark = "–"
        elif state:
            mark = "▶"
        else:
            mark = "🔒" if day > current else "○"
        buttons.append(personal(tg, f"{mark} {day} {chapter.name}", "day", day))
    c.keys.extend(_rows(buttons))
    c.keys += [[personal(tg, "🎄 Tree", "tree"), personal(tg, "🏛 Hall of Memories", "hall")],
               [personal(tg, "📊 Daily top", "top", current or 1), personal(tg, "🎨 Wrapped", "wrapped")]]
    c.line("Finish all 10 chapters to qualify for top-ten pack prizes.", True)
    c.keys.append([personal(tg, "🎁 Rewind prizes & standings", "prizes")])
    if count == 10:
        c.keys.append([personal(tg, "🏅 2026 Legacy Edition", "legacy")])
    if current == 10 and not end:
        c.line("Use /rewind midnight for a live countdown in this chat.")
    return c


def chapter(tg, chat, day, now, rival=None):
    spec = G.DAYS[day]
    c = Card(f"{21 + day} DEC  ·  {spec.name}")
    c.line(spec.brief)
    c.line(f"Memory  ·  {spec.medal}")
    if now >= G.END:
        c.line("This chapter closed without a result.")
    elif day > G.unlocked(now):
        c.line(f"🔒 Opens on {21 + day} December at midnight IST.")
    else:
        if day == 7:
            c.line(f"Your rival  ·  {rival['name']}  ·  {rival['played']} meetings" if rival
                   else "No eligible rival found. The AI captain is ready.")
        if day in G.SHARED:
            if chat < 0 and (day != 7 or rival):
                label = {2: "Open HitFest duel", 7: "Invite rival", 9: "Invite partner"}[day]
                c.keys.append([personal(tg, label, "invite", day)])
            elif chat > 0:
                c.line("Open this chapter in a group to play together.")
            c.keys.append([personal(tg, "Play with CMU AI", "play", day)])
        else:
            c.keys.append([personal(tg, "🏏 Start chapter", "play", day)])
        c.line("Your result is final. A win or a loss earns the memory.")
    c.keys.append([personal(tg, "Daily leaderboard", "top", day)])
    return c.back(tg)


def _compare(c, g):
    live = g.get("live")
    present = G.over_scores(live) if live else g["innings"][0]["overs"]

    def score(scores, idx):
        if idx >= len(scores):
            return "—"
        r, w = scores[idx]
        return f"{r}/{w}"

    c.table(["Over", "Past you", "Today"],
            [[idx + 1, score(g["ghost"], idx), score(present, idx)] for idx in range(5)])
    if G.reveal(g):
        c.line("💌 Left a message? Find it in your private chat with /rewind note.")


def _scores(c, g):
    rows = []
    for n, innings in enumerate(g["innings"]):
        name = g["players"][innings["side"]]["name"]
        if g["day"] == 9:
            name = "Partners"
        if g["day"] == 5:
            name += f" · {n // 2 + 1}"
        rows.append([name, f'{innings["runs"]}/{innings["wickets"]}', innings["balls"]])
    if rows:
        c.table(["Innings", "Score", "Balls"], rows)
    if g["day"] == 5 and rows:
        c.line(f"Aggregate  ·  {G.aggregate(g, 0)} to {G.aggregate(g, 1)}")


def _hit_card(c, g, button):
    h = g["hit"]
    p = hf.active(h)
    bowler = hf.round_bowler(h)
    variation, length = hf.next_delivery(h)
    c.line(f'{p["runs"]}/{p["wickets"]}  ·  {p["balls"]}/6 legal balls', True)
    strip = " · ".join(d["outcome"] for d in h["over"])
    if strip:
        c.line(strip)
    c.line(f'{bowler["name"]} to {hf.striker_card(h)["name"]}')
    c.line(" · ".join(filter(None, (variation, length))) or bowler["bowl_style"], True)
    c.line(hitfest_tactics.hint(variation, length, bowler["bowl_style"]))
    c.keys.extend(_rows([button(shot, shot) for shot in hf.SHOTS], 4))


def _approach_card(c, g, role, button):
    s = g["live"]
    day = g["day"]
    balls = cm.balls_bowled(s)
    remaining = G.DAYS[day].balls - balls
    name = "Partners" if day == 9 else g["players"][s["bat_team_id"]]["name"]
    c.line(f'{name}   {cm.format_score(s)}  ·  {balls}/{G.DAYS[day].balls} balls', True)
    if s["target"]:
        c.line(f'Need {s["target"] - s["total_runs"]} from {remaining} balls'
               f'  ·  {s["wicket_limit"] - s["total_wickets"]} wkts left', True)
    if day == 9:
        c.line("Opening partnership • hand over at 12 balls" if balls < 12 else "Partner’s turn to finish")
    bat = s["batting_order"][s["striker_idx"]]
    bowler = s["current_bowler"]
    c.line(f'{bowler["name"]}  →  {bat["name"]}  ·  {s["pitch_type"]} pitch')
    if s.get("free_hit"):
        c.line("🆓 Free hit", True)
    if day == 10:
        _compare(c, g)
    if day == 6:
        c.line("Choose your approach for this delivery.")
    choices = BOWLING_APPROACHES if role == "bowl" else BATTING_APPROACHES
    c.keys.extend(_rows([button(f"{emoji} {label}", key) for key, emoji, label in choices]))
    xi = [f'{i}. {p["name"][:36]} · {p["rating"]}' for i, p in enumerate(g["teams"][0], 1)]
    attack = [p["name"][:36] for p in g["teams"][1][6:6 + G.DAYS[day].overs]]
    c.details("Opening XI and opposition attack", xi + ["Bowling order", " · ".join(attack)])


def match(view, tg, now, bot_name=""):
    day, g = view["day"], view["game"]
    c = Card(f"🏏 REWIND  ·  {day}/10  ·  {G.DAYS[day].name}")
    a, b = g["players"]

    def button(label, move):
        return Button(label, callback_data=f'rw26:g:{view["id"]}:{view["revision"]}:{move}')

    if view["status"] != "done" and now >= G.END:
        c.line("This unfinished chapter closed at midnight IST.")
        return c.back(tg)
    if view["status"] == "waiting":
        c.line(G.DAYS[day].brief)
        opponent = g["invite"]["name"] if g["invite"] else "a partner" if day == 9 else "a challenger"
        c.line(f'{a["name"]} is waiting for {opponent}.', True)
        c.line("Joining uses your chapter for today. Both captains earn a memory.")
        c.keys = [[button("🤝 Join match", "join")], [button("Host · play with AI", "ai")]]
        return c
    if day in G.SHARED:
        divider = "+" if day == 9 else "vs"
        c.line(f'{a["name"]} {divider} {b["name"]}')
    if day == 4:
        star = g["teams"][0][0]
        c.line(f'🎁 Your guest opener  ·  {star["name"]}  ·  {star["rating"]} OVR')
    if day == 10:
        c.line(f'Your old score was {g["target"] - 1}. Beat it in five overs.')
    _scores(c, g)
    if g["last"]:
        c.line(f'Last spell  ·  {g["last"]}')
    if view["status"] == "done":
        if day == 10:
            _compare(c, g)
        if day == 1:
            c.line("📸 Opening innings saved. Leave one line for your future self in private with /rewind note.")
        elif day == 9:
            title = "You did it together!" if G.result(g, 0)["outcome"] == "Won" else "The chase fell short."
            c.line(f'{a["name"]} + {b["name"]}  ·  {title}', True)
        elif g["target"]:
            c.line("Target reached!" if G.result(g, 0)["outcome"] == "Won" else "The chase fell short.", True)
        else:
            result = G.result(g, 0)["outcome"]
            winner = a if result == "Won" else b
            c.line("Scores level" if result == "Tied" else f'{winner["name"]} wins!', True)
        c.line(f"Memory unlocked  ·  {G.DAYS[day].medal}")
        if day == 1 and bot_name:
            c.keys.append([Button("💌 Private time capsule", url=f"https://t.me/{bot_name}?start=rewindnote")])
        c.keys.append([Button("🗓 My Rewind", callback_data="rw26:mine")])
        return c
    idx, role = G.turn(g)
    if role == "shot":
        _hit_card(c, g, button)
    else:
        _approach_card(c, g, role, button)
    prompt = {"shot": "pick a shot", "bat": "choose batting intent", "bowl": "lock a bowling plan"}[role]
    c.line(f'🔔 {g["players"][idx]["name"]}  ·  {prompt}', True)
    if b["tg"]:
        c.keys.append([button("Cover an idle turn after 90s", "cover")])
    return c


def top(tg, day, rows):
    spec = G.DAYS[day]
    c = Card(f"🏆 DAY {day}  ·  {spec.name}")
    if rows:
        c.table(["#", "Captain", spec.metric], [[i, r.name, r.metric] for i, r in enumerate(rows, 1)])
    else:
        c.line("No qualifying results yet.")
    if spec.target or day == 10:
        c.line("Successful chases only.")
    c.keys.append([personal(tg, "‹ Previous", "top", day - 1 or 10),
                   personal(tg, "Next ›", "top", day % 10 + 1)])
    return c.back(tg)


def hall(tg, page, rows):
    c = Card("🏛 Hall of Memories  ·  2026")
    if rows:
        c.table(["Captain", "Days", "Wins"], [[r.name, r.days, r.wins] for r in rows[:10]])
    else:
        c.line("The first completed match opens the Hall.")
    keys = []
    if page:
        keys.append(personal(tg, "‹ Previous", "hall", page - 1))
    if len(rows) > 10:
        keys.append(personal(tg, "Next ›", "hall", page + 1))
    if keys:
        c.keys.append(keys)
    return c.back(tg)


def tree(tg, stats, now):
    c = Card("🎄 The CMU community tree")
    c.line(f'{stats["lights"]:,} lights  ·  {stats["captains"]:,} captains', True)
    c.line("Every finished match lights the tree. Partners share one light.")
    c.line(f'Best opening  ·  {stats["opening"]}')
    c.line(f'Final chases won  ·  {stats["finals"]}')
    if now >= G.END:
        c.line("Happy 2027, CMU!", True)
    elif G.unlocked(now) == 10:
        c.line("Open /rewind midnight for a live countdown.")
    c.keys.append([personal(tg, "✨ See the lights", "lights")])
    c.keys.append([personal(tg, "Refresh", "tree"), personal(tg, "Hall of Memories", "hall")])
    return c.back(tg)


def prizes(tg, frozen, rows, now):
    c = Card("🎁 CMU REWIND 2026 · Prize standings")
    c.line("1–3 · Ultimate Legend Pack")
    c.line("4–8 · Legend Pack")
    c.line("9–10 · Mixed Pack")
    c.line("Complete 10/10 chapters to qualify.")
    c.line("Order: wins, highest successful final target, earliest 10/10 completion.", True)
    if not frozen:
        c.line("Provisional until the event closes and results settle.")
    if rows:
        c.table(["#", "Captain", "Wins / final target", "Prize"], [
            [rank, name, f"{wins} / {target or '—'}", label + (" ✓" if paid else " (pending)" if frozen else "")]
            for rank, name, wins, target, label, paid in rows])
    else:
        c.line("No eligible finishers yet.")
    if frozen:
        if any(not row[-1] for row in rows):
            c.line("Some prizes are still pending.")
            if any(row[-1] for row in rows):
                c.line("✓ Paid prizes are in pack inventory. Open paid prizes using /openpack.")
        elif rows:
            c.line("✓ Awarded to pack inventory. Open paid prizes using /openpack.")
    else:
        c.line("Final awards start after 00:05 IST on 1 January 2027.")
    return c.back(tg)
