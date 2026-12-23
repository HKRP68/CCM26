"""The Classic Test's cards as rich messages: one board, read from the top down.

A captain's card answers three questions in the same order every time: where the
match stands, who is out there, and what to do about it. The question comes last,
with the buttons right under it, and what is only sometimes wanted is folded away.
Each side keeps one colour, on the scoreboard and in the win, draw and loss bar
alike.

A card is a list of blocks for ``services.rich_message``. :func:`plain` turns the
same blocks into formatted text for a chat that can't show rich messages, so a
card is described once and can't disagree with itself.
"""

from services import cipl_match as cm
from services import fiveday_match as T
from services import fiveday_rules as D
from services import fiveday_story as story
from services import mtest_form as F
from services import mtest_forecast
from services import mtest_match as M
from services import mtest_rules as R
from services import rich_message as B
from services.mtest_scorecard import score_text
from services.player_name_display import compact_match_player_names
from services.rich_message_html import inline

#: Blue and orange, which nobody mixes up, with white for the draw between them.
SIDES, DRAW = ("🟦", "🟧"), "⬜"
#: Squares in the win, draw and loss bar.
BAR = 10
#: The most events a card lists. The biggest are kept.
SPELL_EVENTS, SESSION_EVENTS = 7, 6
#: An event this big puts its own mark on the spell's heading.
HEADLINE_FROM = 50
TAP = " — tap to expand"


# ════════════════════════════════════════════════════════════════════
# Words and marks
# ════════════════════════════════════════════════════════════════════

def names(view):
    """Short names of both sides by roster id, not escaped."""
    players = [*view["batting_order"], *view["bowl_xi"]]
    return dict(zip((T._id(p) for p in players),
                    compact_match_player_names(p["name"] for p in players)))


def side(state, idx):
    return f"{SIDES[idx]} {state['teams'][idx]['code']}"


def captain(state, idx):
    tg = state["teams"][idx]["user_tg"]
    name = (state.get("user_names") or {}).get(str(tg)) or "Player"
    return B.mention(B.bold("@" + str(name).lstrip("@")), tg)


def situation(state):
    """``(where the match stands, [what else counts right now])``"""
    text, view = M.situation(state), state["view"]
    if view is None:
        return text, []
    more, safe, left = [], T.follow_on_saved_at(state), T.overs_left(state)
    if safe and view["total_runs"] < safe:
        more.append(f"{safe - view['total_runs']} more save the follow-on")
    if state["innings_no"] == R.INNINGS or state["clock"]["day"] >= D.DAYS - 1:
        more.append(f"{story.count(left, 'over')} left in the match")
    if state["innings_no"] == R.INNINGS and left:
        need = max(0, M.target(state) - view["total_runs"])
        more.append(f"{need / left:.1f} an over")
    return text, more


def until_break(state):
    """``4 overs to Lunch``"""
    name = T.next_break(state)
    if " " in name:                                 # "The last hour", "Last drinks"
        name = name[0].lower() + name[1:]
    return f"{story.count(T.spell_left(state), 'over')} to {name}"


def kind(player):
    return "🌀" if T.is_spin(player) else "⚡"


def mood(view, rid):
    """A bowler in rhythm, or one who can't find it."""
    value = F.rhythm(view, rid)
    return "🔥" if value >= 65 else "❄️" if value < 35 else ""


def nerve(view, rid):
    """How a batter is feeling, as a face."""
    if R.batter_tiredness(view, rid) > 0:
        return "😓"
    return {"Nervy": "😰", "Finding feet": "😐", "In control": "😎"}.get(
        F.confidence_label(F.confidence(view, rid)), "🔥")


def ball(state, new_ball=False):
    view = state["view"]
    icon = "🩷" if state["night"] else "🔴"
    if new_ball:
        return f"{icon} New ball"
    old, due = T.ball_overs(view), " · new ball due" if T.new_ball_due(view) else ""
    return f"{icon} {T.ball_label(view)}" + (f", {story.count(old, 'over')} old" if old else "") + due


def squares(shares):
    """Percentages as ten squares, always ten: the biggest remainders round up."""
    exact = [s * BAR / 100 for s in shares]
    out = [int(x) for x in exact]
    for i in sorted(range(len(out)), key=lambda i: out[i] - exact[i])[:BAR - sum(out)]:
        out[i] += 1
    return out


def at_the_crease(view):
    return [T._id(view["batting_order"][i])
            for i in dict.fromkeys((view["striker_idx"], view["non_striker_idx"]))]


# ════════════════════════════════════════════════════════════════════
# Pieces of a card
# ════════════════════════════════════════════════════════════════════

def _head(first, *rest, align=("right",) * 4, span=None):
    """A header row. The first cell names the rows under it."""
    return [B.cell(B.bold(first) if first else "", header=True, align="left", colspan=span),
            *(B.cell(B.bold(text), header=True, align=at) for text, at in zip(rest, align))]


def title(state):
    return [B.heading(f"{story.sky_icon(state['weather'])} Day {state['clock']['day']} · "
                      f"{T.session_name(state)}", 3),
            B.paragraph([f"Over {state['view']['current_over']} · ", B.bold(until_break(state)),
                         f" · rain {round(state['weather']['rain_chance'])}%"])]


def scoreboard(state):
    """Both sides, both innings: what makes it a Test."""
    view, played = state["view"], M.innings_played(state)
    rows = [_head("", "1ST", "2ND")]
    for idx in range(2):
        scores = [score_text(i) for i in played if i["bat"] == idx]
        batting = view is not None and M.batting_idx(state) == idx
        if batting:
            scores.append([B.bold(f"{view['total_runs']}/{view['total_wickets']}"),
                           f" ({cm.format_overs(view)})"])
        rows.append([B.cell(B.bold(side(state, idx) + (" 🏏" if batting else ""))),
                     *(B.cell(s, align="right") for s in (scores + ["–", "–"])[:2])])
    return B.table(rows, bordered=True, compact=True)


def standing(state):
    text, more = situation(state)
    if state["innings_no"] == 1 and not more:
        return []
    return [B.pullquote(B.bold(text), " · ".join(more) or None)]


def odds(state):
    chances = mtest_forecast.forecast(state)
    if not chances:
        return []
    bat = M.batting_idx(state)
    pct = {bat: chances["bat"], 1 - bat: chances["bowl"]}
    shares = (pct[0], chances["draw"], pct[1])
    labels = (state["teams"][0]["code"], "Draw", state["teams"][1]["code"])
    marks = zip((SIDES[0], DRAW, SIDES[1]), squares(shares))
    return [B.table([
        [B.cell([f"{label} ", B.bold(f"{share}%")], align="center")
         for label, share in zip(labels, shares)],
        [B.cell("".join(mark * n for mark, n in marks), align="center", colspan=3)]],
        bordered=True, compact=True)]


def middle(state, bowlers, who, new_ball=False):
    """Everything out there on one grid: the pair, the bowlers, and the ball.

    No wider than the tables of a T20 card, or a small phone would fold its rows.
    """
    view, columns = state["view"], ("right", "left")
    rows = [_head(f"{side(state, M.batting_idx(state))} bat", "Runs", "Confidence", align=columns)]
    for rid in at_the_crease(view):
        stat = view["bat_stats"][rid]
        rows.append([B.cell([f"{nerve(view, rid)} ", B.bold(who[rid])]),
                     B.cell(f"{stat['runs']} ({stat['balls']})", align="right"),
                     B.cell(F.bar(F.confidence(view, rid)))])
    rows.append(_head(f"{side(state, M.bowling_idx(state))} bowl", "Figures", "Stamina",
                      align=columns))
    for p in bowlers:
        rid = T._id(p)
        stat = view["bowl_stats"][rid]
        figures = f"{mood(view, rid)} {stat['wickets']}/{stat['runs']}" if stat["balls"] else "–"
        rows.append([B.cell([f"{kind(p)} ", B.bold(who[rid])]),
                     B.cell(figures.strip(), align="right"), B.cell(F.bar(F.stamina(view, rid)))])
    moves = "  ".join(f"{name.capitalize()} {'●' * n + '○' * (3 - n)}"
                      for name, n in T.movement(state, new_ball).items())
    rows += [_head(f"{ball(state, new_ball)} · {T.pitch_label(state)} pitch", span=3),
             [B.cell(moves, align="center", colspan=3)]]
    return B.table(rows, bordered=True, compact=True)


def guide(state, heading, options, *notes):
    """What each answer does. Open for a captain's first go at the question."""
    first = state["innings_no"] <= 2 and state["view"]["current_over"] == 1
    return B.details(B.bold(f"💡 {heading}{'' if first else TAP}"), [
        *(B.paragraph([f"{o['emoji']} ", B.bold(o["label"]), f": {o['hint']}"])
          for o in options.values()),
        *(B.paragraph(B.italic(note)) for note in notes),
        B.footer("Batters: 😰 nervy · 😐 finding feet · 😎 in control · 🔥 on fire · 😓 tiring"),
        B.footer("Bowlers: ⚡ quick · 🌀 spinner · 🔥 in rhythm · ❄️ struggling")], is_open=first)


def numbers(state, who):
    """Full figures, the exact meters, and who has won each session."""
    view = state["view"]
    number = lambda text: B.cell(str(text), align="right")
    bat, bowl = [_head("Batting", "4s", "6s", "SR", "Conf.")], [
        _head("Bowling", "O-M-R-W", "Stamina")]
    for rid in at_the_crease(view):
        stat = view["bat_stats"][rid]
        rate = f"{100 * stat['runs'] / stat['balls']:.0f}" if stat["balls"] else "–"
        bat.append([B.cell(who[rid]), *map(number, (
            stat["fours"], stat["sixes"], rate,
            f"{F.confidence(view, rid):.0f}{F.moved(view, 'confidence', rid)}"))])
    for p in T.bowling_options(view):
        rid = T._id(p)
        stat = view["bowl_stats"][rid]
        full = "-".join(map(str, (stat["balls"] // 6, stat["maidens"], stat["runs"],
                                  stat["wickets"]))) if stat["balls"] else "–"
        bowl.append([B.cell(f"{who[rid]} {cm.display_rating(p, 'bowl_rating')}"), number(full),
                     number(f"{F.stamina(view, rid):.0f}%{F.moved(view, 'stamina', rid)}")])
    stand = (f"🤝 Stand {view['partnership_runs']} ({view['partnership_balls']})"
             if view["partnership_balls"] else None)
    return B.details(B.bold(f"📊 The numbers{TAP}"), [
        B.table(bat, compact=True, striped=True, caption=stand),
        B.table(bowl, compact=True, striped=True), *sessions(state)])


def sessions(state):
    """Who had the better of each session, in the sides' colours."""
    done = state["sessions"]
    if not done:
        return []
    parts = D.NIGHT_SESSIONS if state["night"] else D.DAY_SESSIONS
    mark = {(s["day"], s["name"]): "🌧️" if s["washed"] else DRAW if s["winner"] is None else
            SIDES[s["winner"]] for s in done}
    won = [s["winner"] for s in done if not s["washed"]]
    return [B.table([
        _head("Sessions", *parts, align=("center",) * 3),
        *([B.cell(f"Day {day}"), *(B.cell(mark.get((day, name), "–"), align="center")
                                   for name in parts)] for day in range(1, done[-1]["day"] + 1))],
        compact=True, striped=True,
        caption=f"{side(state, 0)} {won.count(0)} · {side(state, 1)} {won.count(1)} · "
                f"{DRAW} shared {won.count(None)}")]


def ask(icon, state, idx, before, question):
    return B.paragraph([f"{icon} ", captain(state, idx), before, B.bold(question)])


# ════════════════════════════════════════════════════════════════════
# The captains' cards
# ════════════════════════════════════════════════════════════════════

def field_card(state, new_ball):
    """For the captain in the field: which two bowl, and to what plan."""
    view = state["view"]
    who = names(view)
    return [*title(state), scoreboard(state), *standing(state), *odds(state),
            middle(state, T.bowling_options(view), who, new_ball),
            guide(state, "Plan guide", D.PLANS,
                  "Close catchers trouble a nervy batter. A settled one enjoys the gaps."),
            numbers(state, who), B.divider(),
            ask("🎳", state, M.bowling_idx(state), ", set your field: ",
                "tick two bowlers, then tap a plan.")]


def tempo_card(state):
    """For the captain at the crease: how to bat against these two."""
    view, field = state["view"], state["view"]["field"]
    who = names(view)
    pair = [next(p for p in view["bowl_xi"] if T._id(p) == rid) for rid in field["bowlers"]]
    return [*title(state), scoreboard(state), *standing(state), *odds(state),
            middle(state, pair, who, field["new_ball"]),
            guide(state, "Tempo guide", D.TEMPOS,
                  "Dig in while a batter is nervy, score when both are settled."),
            numbers(state, who), B.divider(),
            ask("🏏", state, M.batting_idx(state), ", ", "how will you bat?"),
            B.footer("🔒 Their plan is set. It comes out with the spell.")]


def innings_card(state):
    """Between innings: the scores, what they mean, and who starts the next one."""
    n, idx, last = state["innings_no"], M.batting_idx(state), state["archive"][-1]
    end = "declared" if last["declared"] else "all out" if last["all_out"] else "innings closed"
    left, note = T.overs_left(state), None
    more = [f"{story.count(left, 'over')} left in the match"]
    if n == R.INNINGS:
        more.append(f"{M.target(state) / max(1, left):.1f} an over")
        note = "Still batting at the end, and it's a draw."
    elif state["follow_on"] and n == 3:
        note = "Follow-on enforced."
    return [B.heading(f"🛑 End of innings {n - 1} of 4 · {end}", 3), scoreboard(state),
            B.pullquote(B.bold(M.situation(state)), " · ".join(more)),
            *([B.paragraph(note)] if note else []),
            B.paragraph(f"Day {state['clock']['day']} · {T.session_name(state)} · "
                        f"{T.pitch_label(state)} pitch"),
            B.paragraph(story.sky_line(state["weather"])), B.divider(),
            ask("🏏", state, idx, " to ", "start the innings.")]


def follow_on_card(state):
    leader = M.actor_idx(state)
    legs = (state.get("form") or [{}, {}])[leader].get("stamina") or {}
    xi = {T._id(p): p for p in state["teams"][leader]["xi"]}
    tired = sorted((value, rid) for rid, value in legs.items() if rid in xi)[:4]
    who = dict(zip(xi, compact_match_player_names(p["name"] for p in xi.values())))
    return [B.heading("🛑 Follow-on available", 3), scoreboard(state),
            B.pullquote(B.bold(f"{state['teams'][leader]['code']} lead by {M.lead(state, leader)}"),
                        f"{story.count(T.overs_left(state), 'over')} left in the match"),
            *([B.table([_head("Your attack", "Stamina"), *(
                [B.cell(f"{kind(xi[rid])} {who[rid]}"),
                 B.cell(f"{F.bar(value)} {value:.0f}%", align="right")] for value, rid in tired)],
                bordered=True, compact=True)] if tired else []),
            B.paragraph(["⚔️ ", B.bold("Enforce"), f": {state['teams'][1 - leader]['code']} bat "
                         "again now, and your bowlers go straight back out."]),
            B.paragraph(["🏏 ", B.bold("Bat again"), ": rest your bowlers and set a target. "
                         "It uses up time."]), B.divider(),
            ask("🤔", state, leader, ", ", "enforce it, or bat again?")]


# ════════════════════════════════════════════════════════════════════
# What happened
# ════════════════════════════════════════════════════════════════════

def over_by_over(report, caption=None):
    """Runs an over, with a ``W`` for each wicket and ``M`` for a maiden. A long
    spell takes two rows."""
    overs, rows = report["overs"], []
    wide = len(overs) if len(overs) <= 6 else (len(overs) + 1) // 2
    for i in range(0, len(overs), wide):
        part = overs[i:i + wide]
        gap = [B.cell("")] * (wide - len(part))
        rows += [[B.cell(B.bold(str(report["from_over"] + i + k)), header=True, align="center")
                  for k in range(len(part))] + gap,
                 [B.cell(B.bold(text) if "W" in text else text, align="center") for text in (
                     ("M" if maiden else str(runs)) + "W" * wickets
                     for runs, wickets, maiden in part)] + gap]
    return B.table(rows, bordered=True, compact=True, caption=caption)


def spell_card(state, view, report):
    """What happened. Where it leaves the match is on the next card down."""
    bat = report["bat"]
    code, where = state["teams"][bat]["code"], f"Day {report['day']} · {report['session']}"
    lost = [B.paragraph(story.lost_line(s)) for s in report["lost"]]
    if not report["overs"]:                         # a declaration
        return [B.heading(f"🏳️ {state['teams'][bat]['name']} declare at "
                          f"{view['total_runs']}/{view['total_wickets']}", 3),
                B.paragraph(where), *lost]
    n = len(report["overs"])
    span = (f"over {report['from_over']}" if n == 1 else
            f"overs {report['from_over']} to {report['to_over']}")
    plan, tempo = D.PLANS[report["plan"]], D.TEMPOS[report["tempo"]]
    top = max(report["events"], key=story.weight, default=None)
    icon = story.emoji(top["k"]) if top and story.weight(top) >= HEADLINE_FROM else "🏏"
    fired = [t for k in ("bat", "bowl") for t in (report.get("traits") or {}).get(k, ())]
    return [B.heading(f"{icon} {story.headline(state, view, report)}", 3),
            B.paragraph(f"{where} · {span}"),
            B.paragraph([f"{side(state, 1 - bat)} {plan['emoji']} ", B.bold(plan["label"]), "  v  ",
                         f"{side(state, bat)} {tempo['emoji']} ", B.bold(tempo["label"])]),
            over_by_over(report, [B.bold(f"{code} {report['runs']}/{report['wickets']}"),
                                  f" in {story.count(n, 'over')}"]),
            *(B.paragraph([B.code(e["at"]), f" {story.emoji(e['k'])} {e['text']}"])
              for e in story.biggest(report["events"], SPELL_EVENTS)),
            *([B.paragraph("✨ " + ", ".join(fired))] if fired else []), *lost]


BREAK_ICONS = {"Lunch": "🍽️", "Tea": "☕", "Dinner": "🍽️"}


def session_card(state, name, played, told):
    """Lunch or Tea. This one stays in the chat."""
    pair = story.not_out(state["view"]) if state["view"] else ""
    return [B.heading(f"{BREAK_ICONS[name]} {name.upper()} · DAY {played[-1]['day']}", 3),
            scoreboard(state), *standing(state),
            *([B.paragraph(f"🏏 {pair}")] if pair else []),
            *(B.paragraph(B.bold(story.session_line(state, s))) for s in played),
            *(B.paragraph(line) for line in story.highlights(told, SESSION_EVENTS))]


# ════════════════════════════════════════════════════════════════════
# The same card in ordinary text
# ════════════════════════════════════════════════════════════════════

def _text(node):
    if isinstance(node, dict):
        return _text(node.get("text"))
    return "".join(map(_text, node)) if isinstance(node, list) else str(node or "")


def _plain_table(block):
    """A line for each row. A header row is only worth one if it names its rows."""
    lines = [inline(block["caption"])] if block.get("caption") else []
    for row in block["cells"]:
        first = row[0]
        if first.get("is_header") and (first["align"] != "left" or not _text(first)):
            continue
        cells = [inline(c.get("text")) for c in row]
        while cells and cells[-1] in ("", "–"):
            cells.pop()
        if cells:
            lines.append(" · ".join(cells))
    return "\n".join(lines)


def plain(blocks):
    """HTML for an ordinary message. Lines of text follow each other; a table, a
    quote or something folded away stands apart."""
    out, was = "", None
    for block in blocks:
        what = block["type"]
        if what == "divider":
            was = was if was == "details" else what
            continue
        if what == "table":
            part = _plain_table(block)
        elif what == "details":
            part = (f"{inline(block['summary'])}\n<blockquote expandable>"
                    f"{plain(block['blocks'])}</blockquote>")
        elif what == "pullquote":
            part = "\n".join(inline(block[k]) for k in ("text", "credit") if block.get(k))
        else:
            part = inline(block["text"])
            part, what = f"<b>{part}</b>" if what == "heading" else part, "line"
        out += ("" if was is None else "\n" if was == "details" or was == what == "line" else
                "\n\n") + part
        was = what
    return out
