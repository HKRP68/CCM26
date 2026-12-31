"""The World Tour screens. Each is one card that edits itself, with an HTML twin."""
from telegram import InlineKeyboardButton as Button

from engine.approach_modifiers import BATTING_APPROACHES, BOWLING_APPROACHES
from services import bot_captain, cipl_match as cm
from services import fiveday_match as fd, fiveday_rules as D, fiveday_story as story
from services import mtest_forecast, mtest_match as M, rich_message as R
from services.event_rich import photo
from services.rewind.views import Card, _rows
from services.world_tour import (badges, board, boss, champions, daily, duels, game as G, habits, heritage, moments,
                                 rewards as W, teams as T)

PACE_LABELS = {"b": "1 ball", "1": "1 over", "5": "5 overs", "w": "Next wicket"}
TEST_PACE_LABELS = {"1": "One spell", "d": "To stumps"}
SHORT = {"Rotate Strike": "Rotate", "Ultra Attack": "Ultra"}
COINS = "🪙"


def key(tg, text, *route):
    return Button(text, callback_data=":".join(map(str, ("wtr", tg, *route))))


def _stars(got):
    return "".join("★" if g else "☆" for g in got)


def _title(stage, level=0):
    return stage.name + (f" · Defence {level}" if level else "")


# ════════════════════════════════════════════════════════════════════
# The tour
# ════════════════════════════════════════════════════════════════════

def home(tg, data):
    p = data["progress"]
    c = Card("🌏 World Tour")
    rows = []
    for fmt, spec in T.FORMATS.items():
        side, level = T.ladder(fmt), W.top_level(p, fmt)
        rows.append([f"{spec['icon']} {spec['short']}" + (f" · D{level}" if level else ""),
                     f"{W.beaten(p, fmt, level)}/{len(side)}",
                     f"{W.star_count(p, fmt)}/{3 * len(side)}",
                     spec["badge"] if W.beaten(p, fmt) >= len(side) else "–"])
    c.table(["Tour", "Beaten", "Stars", "Cup"], rows)
    if not p["stars"] and not data["live"]:
        c.line("Take your own XI around the world and through history. Beat 25 great sides in "
               "three formats. Every side has three stars to win, and every match can be left "
               "and picked up later.")
    line = f"⭐ {W.star_count(p)} of {3 * len(T.STAGES)} stars"
    if data["rank"]:
        line += f" · World rank {data['rank']}"
    c.line(line, True)
    if p["owed"]:
        c.line("🎁 On its way: " + ", ".join(name for name, _ in p["owed"]) + ".")
    keys = []
    for fmt, spec in T.FORMATS.items():
        mark = "▶️" if fmt in data["live"] else spec["icon"]
        keys.append(key(tg, f"{mark} {spec['short']}", "lad", fmt, W.top_level(p, fmt)))
    c.keys.append(keys)
    if data["day"] >= 1:
        mark = {None: "🎯", "playing": "▶️"}.get(data["daily"], "✅")
        c.keys.append([key(tg, f"{mark} Daily chase", "day"),
                       key(tg, f"{'▶️' if 'boss' in data['live'] else '✅' if data['beaten'] else '👹'} "
                               "Weekly boss", "boss")])
        c.keys.append([key(tg, f"{'▶️' if 'moment' in data['live'] else '🎬'} Great moments", "mom"),
                       key(tg, "⚔️ Challenges" + (f" ({data['duels']})" if data["duels"] else ""), "du")])
        if data["streak"]:
            c.line(f"🔥 {_days(data['streak'])} in a row on the daily chase"
                   + ("" if data["daily"] not in (None, "playing") else ". Play today to keep it."))
    c.keys.append([key(tg, f"{'▶️' if 'heritage' in data['live'] else '🏛'} CMU Heritage", "her"),
                   key(tg, f"{'▶️' if 'throne' in data['live'] else '👑'} Champion XIs", "thr", 0)])
    if data["throne"] and data["throne"]["active"]:
        c.line("👑 Your champion XI: " + _reign(data["throne"]))
    c.keys.append([key(tg, "🏅 World table", "top", 0), key(tg, "📖 Records", "rec")])
    c.keys.append([key(tg, "👤 My tour", "me"), key(tg, "🎁 Rewards", "how")])
    return c


def _days(n):
    return story.count(n, "day")


def ladder(tg, fmt, level, progress, live):
    spec, side = T.FORMATS[fmt], T.ladder(fmt)
    level = min(level, W.top_level(progress, fmt))
    done = W.beaten(progress, fmt, level)
    c = Card(f"{spec['icon']} {spec['name']}" + (f" · Defence {level}" if level else ""))
    if level:
        c.line(f"Every side is {T.LEVEL_STEP * level} points stronger than the first time.")
    c.table(["", "Side", "Level", "Stars"], [
        ["✅" if i < done else "🏏" if i == done else "🔒",
         s.name + (" 👑" if s.boss else ""), T.strength(s, level),
         _stars(W.stars_of(progress, s.id))] for i, s in enumerate(side)])
    if done >= len(side):
        c.line(f"{spec['badge']} {'Title defended' if level else 'You won the ' + spec['cup']}!", True)
        if level < T.MAX_LEVEL:
            c.line(f"Now defend it: {len(side)} stronger sides are waiting.")
            c.keys.append([key(tg, f"🛡 Title defence {level + 1}", "lad", fmt, level + 1)])
    else:
        c.line(f"Next: {side[done].name}, for {W.first_win(side[done], level):,} coins "
               f"and up to three stars.", True)
    if live:
        c.keys.append([key(tg, f"▶️ Continue against {T.BY_ID[live[0]].name}", "g", fmt)])
    buttons = [key(tg, f"{'🏏' if i == done else '↻'} {s.name}", "st", s.id, level)
               for i, s in enumerate(side) if i <= done]
    if done < len(side):
        c.keys.append([buttons.pop()])
    c.keys.extend(_rows(buttons))
    nav = []
    if level:
        nav.append(key(tg, "‹ " + (f"Defence {level - 1}" if level > 1 else "First tour"),
                       "lad", fmt, level - 1))
    nav.append(key(tg, "🌏 World Tour", "home"))
    c.keys.append(nav)
    return c


def _conditions(pitch, cond):
    return " · ".join(filter(None, (f"{pitch} pitch", cond.get("weather"),
                                    f"{cond['temperature']}°C" if cond.get("temperature") else "")))


def preview(tg, stage, level, progress):
    c = Card(f"{T.FORMATS[stage.fmt]['icon']} {_title(stage, level)}")
    c.line(stage.story)
    c.line(f"📍 {stage.ground} · {stage.pitch} pitch")
    c.line(f"Level {T.strength(stage, level)} · Captain: "
           f"{bot_captain.PERSONAS[stage.persona]['label']}")
    got = W.stars_of(progress, stage.id)
    c.line("Stars", True)
    for have, text in zip(got, ["Win the match"] + [T.goal_text(g) for g in stage.stars]):
        c.line(f"{'★' if have else '☆'} {text}")
    if not all(got):
        c.line("Stars two and three only count in a win. You can take them in different matches.")
    c.details(f"{stage.name} XI", [
        f"{i}. {p['name']} · " + {"Bowler": f"{p['bowl_rating']} ball",
                                  "All-rounder": f"{p['bat_rating']} bat, {p['bowl_rating']} ball"}
        .get(p["category"], f"{p['bat_rating']} bat")
        + "".join(f" · {t['emoji']} {t['display_name']}" for t in p["traits"])
        for i, p in enumerate(T.build_xi(stage, level), 1)])
    c.keys.append([key(tg, "🪙 Go to the toss", "go", stage.id, level)])
    c.keys.append([key(tg, "‹ Ladder", "lad", stage.fmt, level)])
    return c


# ════════════════════════════════════════════════════════════════════
# A match
# ════════════════════════════════════════════════════════════════════

class MatchCard(Card):
    """A card a picture can lead. What is not said to be kept folds under it."""

    def __init__(self, title):
        super().__init__(title)
        self.kept = [self.blocks[0]]

    def line(self, text, strong=False, keep=False):
        super().line(text, strong)
        if keep:
            self.kept.append(self.blocks[-1])

    def lead(self, url):
        """Only the native card changes: its HTML twin has no picture and says everything."""
        kept = [id(b) for b in self.kept]
        folds = [b for b in self.blocks if b["type"] == "details"]
        words = [b for b in self.blocks if id(b) not in kept and b["type"] != "details"]
        self.blocks = [self.kept[0], photo(url), *self.kept[1:],
                       R.details("📋 The figures in words", words), *folds]


def _head(g):
    """The title of a match card, and the button that leads out of it."""
    kind = g["kind"]
    if kind == "tour":
        return (f"{T.FORMATS[g['fmt']]['icon']} {T.FORMATS[g['fmt']]['short']} World Tour · "
                f"{_title(T.BY_ID[g['stage']], g['level'])}", ("‹ Ladder", "lad", g["fmt"], g["level"]))
    if kind == "moment":
        m = moments.BY_ID[g["moment"]]
        return f"🎬 {m.title}" + (f" · {m.year}" if m.year else ""), ("‹ Great moments", "mom")
    if kind == "boss":
        return f"👹 Boss of the week · {boss.of(g['week']).name}", ("‹ Weekly boss", "boss")
    if kind == "heritage":
        ch = heritage.BY_ID[g["stage"]]
        return f"🏛 CMU Heritage · {ch.stage.name}", ("‹ The chapter", "hc", ch.stage.id)
    if kind == "throne":
        return f"👑 Champion XI · {g['names'][1]}", ("‹ The champion", "tc", g["owner"])
    if kind == "duel":
        return f"⚔️ Challenge · {T.BY_ID[g['stage']].name}", ("‹ The challenge", "d", g["duel"])
    return f"🎯 Daily chase · Day {g['day']} · {g['chase']['title']}", ("‹ Daily chase", "day")


def match(tg, view, note=""):
    g = view["game"]
    title, back = _head(g)
    if g["phase"] == "left":
        c = Card("🏳 Match given up")
        c.keys.append([key(tg, *back)])
        return c
    stage = G.stage_of(g)
    c = MatchCard(title)
    if note:
        c.line(f"ℹ️ {note}", keep=True)

    def move(text, what):
        return key(tg, text, "m", view["slot"], view["revision"], what)

    asked = G.turn(g)
    {"toss": _toss, "choose": _choose, "done": _done}.get(asked, _live)(c, g, asked, move, stage, tg)
    picture = board.url(g, view["uid"])
    if picture:
        c.lead(picture)
    if asked != "done":
        last = [key(tg, "🌏 Save and leave", "home")]
        if g["kind"] in ("tour", "moment", "boss", "throne", "heritage"):
            last.append(key(tg, "🏳 Give up", "q", view["slot"], view["revision"]))
        c.keys.append(last)
    return c


def _toss(c, g, asked, move, stage, tg):
    c.line(f"📍 {g['ground']}")
    c.line(_conditions(g["pitch"], g["conditions"]))
    c.line("The captains are in the middle. Call it.", True)
    c.keys.append([move("🪙 Heads", "toss.heads"), move("🪙 Tails", "toss.tails")])


def _choose(c, g, asked, move, stage, tg):
    c.line(f"It's {g['toss']['landed']}. You won the toss!", True)
    c.line(_conditions(g["pitch"], g["conditions"]))
    c.keys.append([move("🏏 Bat first", "elect.bat"), move("🎾 Bowl first", "elect.bowl")])


def _toss_line(g):
    who = "You" if g["toss"]["winner"] == "me" else g["names"][1]
    return f"{who} won the toss and chose to {g['toss']['call']}."


def _live(c, g, asked, move, stage, tg):
    if not g["last"] and not g["innings"] and stage:
        c.line(_toss_line(g), keep=True)
    (_test if g["fmt"] == "test" else _overs)(c, g, asked, move)
    if stage:
        seen = G.facts_now(g)
        c.line("Stars: " + " · ".join(" ".join(T.goal_now(goal, seen)) for goal in stage.stars))
    _pace_row(c, g, move)
    _scorecard(c, g)


def _pace_row(c, g, move):
    labels = TEST_PACE_LABELS if g["fmt"] == "test" else PACE_LABELS
    c.keys.append([move(("• " if g["pace"] == k else "") + t, f"pace.{k}") for k, t in labels.items()])


def _overs(c, g, asked, move):
    """Score, target, batters, the over: what decides the next tap comes first."""
    s = g["live"]
    if g["super"]:
        c.line("⚡ Super Over", True)
    balls = cm.balls_bowled(s)
    c.line(f"{s['bat_team_name']}  {cm.format_score(s)}  ({balls // 6}.{balls % 6}/{s['overs']})", True)
    left = cm.total_balls(s) - balls
    if s["target"]:
        need = s["target"] - s["total_runs"]
        c.line(f"🎯 Need {need} from {story.count(left, 'ball')}", True)
        chance = None if g["super"] else G.my_chance(s)
        c.line(f"Rate {cm.current_run_rate(s):.1f}, needed {6 * need / max(1, left):.1f}"
               + (f" · Your chance {round(chance)}%" if chance is not None else ""))
    elif balls:
        rate = cm.current_run_rate(s)
        c.line(f"Rate {rate:.1f}" + (f" · On course for {round(s['total_runs'] + rate * left / 6)}"
                                     if balls >= 12 else ""))
    _batters(c, s)
    if g["last"]:
        o = g["last"][-1]
        c.line(f"{'This over' if o.get('going') else 'Last over'}: {' '.join(o['balls'])}  =  "
               f"{o['runs']}" + (f", {story.count(o['wickets'], 'wicket')}" if o["wickets"] else "")
               + f" ({o['bowler'].split()[-1]})")
    _told(c, g)
    if len(g["last"]) > 1:
        c.details("The overs before", [
            f"{o['over']}. {o['bowler']}: {' '.join(o['balls'])}  =  {o['runs']}"
            + (f"/{o['wickets']}" if o["wickets"] else "") for o in reversed(g["last"][:-1])])
    bowler = s["current_bowler"]
    going = bool(s.get("over_in_progress"))
    if asked == "bat":
        c.line(f"🎾 {'Bowling' if going else 'Next over'}: {_bowler(s, bowler)}", keep=True)
        c.line("🔔 How do you bat?", True, keep=True)
        names, verb = BATTING_APPROACHES, "bat"
    else:
        c.line(f"🎾 Your bowler: {_bowler(s, bowler)}", keep=True)
        c.line("🔔 Pick a plan" if going else "🔔 Pick a bowler and a plan", True, keep=True)
        rid = str(bowler["roster_id"])
        if not going:
            c.keys.extend(_rows([
                move(("✅ " if str(p["roster_id"]) == rid else "") + _figures(s, p), f"bowler.{i}")
                for i, p in enumerate(G.bowlers(g))]))
        names, verb = BOWLING_APPROACHES, "bowl"
    c.keys.extend(_rows([move(f"{e} {SHORT.get(t, t)}", f"{verb}.{k}") for k, e, t in names]
                        + [move("🧢 Ask the coach", "coach")], 3))


def _batters(c, s):
    order = s["batting_order"]
    pair = [order[i] for i in dict.fromkeys((s["striker_idx"], s["non_striker_idx"]))
            if i < len(order)]
    rows = []
    for n, p in enumerate(pair):
        b = s["bat_stats"][str(p["roster_id"])]
        rows.append([p["name"] + (" *" if n == 0 else ""), b["runs"], b["balls"], b["fours"], b["sixes"]])
    c.table(["Batter", "R", "B", "4s", "6s"], rows)
    if s.get("partnership_balls"):
        c.line(f"Together: {s['partnership_runs']} runs off {s['partnership_balls']}")


def _spell(w):
    return f"{w['wickets']}/{w['runs']} ({w['balls'] // 6}{'.' + str(w['balls'] % 6) if w['balls'] % 6 else ''})"


def _bowler(s, p):
    w = s["bowl_stats"][str(p["roster_id"])]
    return f"{p['name']} · {p['bowl_rating']} · {p['bowl_style']}" + (f" · {_spell(w)}" if w["balls"] else "")


def _figures(s, p):
    w = s["bowl_stats"][str(p["roster_id"])]
    return f"{p['name'].split()[-1]} {p['bowl_rating']}" + (f" · {_spell(w)}" if w["balls"] else "")


def _told(c, g):
    for text in g["shouts"]:
        c.line(text, keep=True)
    if g.get("read") and g["fmt"] != "test":
        c.line(f"🧠 {g['read']}", keep=True)


def _test(c, g, asked, move):
    s = g["live"]
    v = s["view"]
    done = [f"{M.team(s, inn['bat'])['name']} {inn['runs']}"
            + ("" if inn["wickets"] >= 10 else f"/{inn['wickets']}") for inn in s["archive"]]
    if asked != "follow_on":
        c.line(f"{M.team(s, M.batting_idx(s))['name']}  {cm.format_score(v)}  "
               f"({cm.balls_bowled(v) // 6} overs)", True)
        if v["target"]:
            c.line(f"🎯 Need {v['target'] - v['total_runs']} more · {fd.overs_left(s)} overs left", True)
        elif s["innings_no"] > 1:
            lead = M.lead(s, g["me"])
            c.line("Scores level" if not lead else f"You {'lead' if lead > 0 else 'trail'} by {abs(lead)}", True)
    if done:
        c.line("Before: " + " · ".join(done))
    c.line(f"Day {s['clock']['day']} · {fd.session_name(s)} · {fd.next_break(s)} in "
           f"{story.count(fd.spell_left(s), 'over')} · {story.sky_line(s['weather'])}")
    if asked == "follow_on":
        c.line(f"You lead by {M.lead(s, g['me'])}. Send them in again?", True, keep=True)
        c.keys.append([move("🔁 Enforce the follow-on", "follow.yes"), move("🏏 Bat again", "follow.no")])
        _told(c, g)
        return
    odds = mtest_forecast.forecast(s)
    if odds:
        win, loss = (odds["bat"], odds["bowl"]) if asked == "bat" else (odds["bowl"], odds["bat"])
        c.line(f"Your chances: win {win}% · draw {odds['draw']}% · lose {loss}%")
    _batters(c, v)
    c.line(f"{fd.pitch_label(s)} pitch · {fd.ball_label(v)}")
    if g["last"]:
        o = g["last"][-1]
        c.line(f"Last spell: {o['runs']}/{o['wickets']} in {story.count(o['overs'], 'over')} ("
               + " & ".join(b.split()[-1] for b in o["bowlers"]) + ")")
    _told(c, g)
    if len(g["last"]) > 1:
        c.details("The spells before", [
            f"Day {o['day']} {o['session'].lower()}: {o['runs']}/{o['wickets']} in {o['overs']} ("
            + " & ".join(b.split()[-1] for b in o["bowlers"]) + ")" for o in reversed(g["last"][:-1])])
    if asked == "bat":
        pair = v["field"]["bowlers"]
        names = {str(p["roster_id"]): p for p in v["bowl_xi"]}
        c.line("🎾 Bowling next: " + " & ".join(names[str(r)]["name"] for r in pair), keep=True)
        c.line("🔔 How do you bat?", True, keep=True)
        plans, verb = D.TEMPOS, "bat"
    else:
        pair = [str(r) for r in G.suggested_pair(g)]
        c.line("🔔 Pick two bowlers and a plan", True, keep=True)
        c.keys.extend(_rows([
            move(("✅ " if str(p["roster_id"]) in pair else "") + _figures(v, p), f"bowler.{i}")
            for i, p in enumerate(G.bowlers(g))]))
        plans, verb = D.PLANS, "bowl"
    c.keys.extend(_rows([move(f"{x['emoji']} {x['label']}", f"{verb}.{k}") for k, x in plans.items()]
                        + [move("🧢 Ask the coach", "coach")], 3))
    extra = []
    if asked == "bat" and fd.can_declare(s):
        extra.append(move("✋ Declare", "declare"))
    if fd.can_shake(s):
        extra.append(move("🤝 Shake hands, draw", "draw"))
    if extra:
        c.keys.append(extra)


def _innings_lines(inn):
    out = [f"{inn['team']} {inn['runs']}" + ("" if inn["all_out"] else f"/{inn['wickets']}")
           + f" ({inn['overs']})"]
    for b in inn["batting"]:
        if b["balls"] or b["out"]:
            out.append(f"{b['name']} {b['runs']}{'' if b['out'] else '*'} ({b['balls']})")
    out.append("Bowling: " + ", ".join(f"{w['name']} {w['wkts']}/{w['runs']} ({w['overs']})"
                                       for w in inn["bowling"]))
    return out


def _scorecard(c, g):
    lines = [line for inn in g["innings"] for line in (_innings_lines(inn) + [""])]
    if lines:
        c.details("Scorecard", lines[:-1])


def _done(c, g, asked, move, stage, tg):
    res = g["result"]
    c.line({"won": "🏆 ", "drawn": "🤝 ", "lost": ""}[res["outcome"]] + res["text"], True)
    c.table(["Innings", "Score", "Overs"], [
        [i["team"] + (" · Super Over" if i["super"] else ""),
         f"{i['runs']}" + ("" if i["all_out"] else f"/{i['wickets']}"
                           + (" dec" if i["declared"] else "")), i["overs"]]
        for i in g["innings"]])
    if res["potm"]:
        c.line(f"🏅 Player of the match: {res['potm']}")
    if g.get("swing"):
        w = g["swing"]
        c.line(f"🔀 Turning point: {w['what']}. Your chance went from {w['was']}% to {w['now']}%.")
    if stage:
        for got, text in zip(G.stars(g), ["Win the match"] + [T.goal_text(x) for x in stage.stars]):
            c.line(f"{'★' if got else '☆'} {text}")
    prize = g.get("reward") or {}
    if prize.get("crown"):
        c.line("👑 TRIPLE CROWN! All three cups are yours.", True)
    elif prize.get("title"):
        c.line(f"{T.FORMATS[g['fmt']]['badge']} "
               + (f"Title defence {g['level']} complete!" if g["level"]
                  else f"You won the {T.FORMATS[g['fmt']]['cup']}!"), True)
    if prize.get("title") and not g["level"]:
        c.line("Now you can be the boss: put this XI on a throne and let the others try to beat it.")
        c.keys.append([key(tg, "👑 My champion XI", "tm")])
    if prize.get("heritage"):
        c.line("🏛 Every champion of the CMU Cup is beaten. Nobody can take that from you.", True)
    if g["kind"] == "heritage" and res["outcome"] == "won":
        ch = heritage.BY_ID[g["stage"]]
        c.line(f"📼 The real final: {ch.stage.name.rsplit(' ', 1)[0]} {ch.final[0].lower() + ch.final[1:]}.")
    if g["kind"] == "moment" and moments.BY_ID[g["moment"]].after:
        c.line("📼 What really happened: " + moments.BY_ID[g["moment"]].after)
    for bid in prize.get("badges") or ():
        c.line(f"🎖 New badge: {badges.BY_ID[bid].name}. {badges.BY_ID[bid].how}.", True)
    if prize.get("lines"):
        c.table(["Reward", ""], prize["lines"])
    elif g["kind"] == "moment" and res["outcome"] == "won":
        c.line("You have won this one before, so there are no coins for it.")
    elif g["kind"] == "throne" and res["outcome"] == "won":
        c.line("You have had your coins for a champion XI today. The win counts all the same.")
    elif res["outcome"] == "lost" and g["kind"] not in ("boss", "duel", "throne"):
        c.line("No coins for a defeat. Try them again whenever you like.")
    elif stage:
        c.line(f"You have had your {W.REPEATS_A_DAY} repeat rewards for today.")
    _scorecard(c, g)
    if g["kind"] == "daily":
        c.keys.append([key(tg, "🏅 Today's board", "dt", g["day"])])
        c.keys.append([key(tg, "🌏 World Tour", "home")])
        return
    if g["kind"] == "moment":
        c.keys.append([key(tg, "↻ Try it again", "ms", g["moment"]),
                       key(tg, "‹ Great moments", "mom")])
        return
    if g["kind"] == "duel":
        d = prize["duel"]
        _duel_state(c, d)
        c.keys.append([key(tg, "⚔️ The challenge", "d", d["token"]), key(tg, "🌏 World Tour", "home")])
        return
    if g["kind"] == "throne":
        t = prize["throne"]
        if res["outcome"] == "won":
            c.line(f"🗡 You beat the champion XI of {t['name']}"
                   + (f" and ended a run of {t['ended']} without defeat!" if t.get("ended") else "!"), True)
        else:
            c.line(("A tie keeps the champion on the throne. " if res["outcome"] == "drawn" else "")
                   + (f"{t['name']}: unbeaten in {t['streak']}. " if t["streak"] else "")
                   + "You can try again tomorrow.")
        c.keys.append([key(tg, "👑 Other champions", "thr", 0), key(tg, "🌏 World Tour", "home")])
        return
    if g["kind"] == "boss":
        c.line(f"Your best this week: {prize['best']}. "
               f"{story.count(prize['tries'], 'attempt')} left.", True)
        again = [key(tg, "↻ Another attempt", "bs")] if prize["tries"] else []
        c.keys.append(again + [key(tg, "🏅 Board", "bt", g["week"])])
        c.keys.append([key(tg, "🌏 World Tour", "home")])
        return
    if g["kind"] == "heritage":
        step = heritage.STAGES.index(stage)
        if res["outcome"] == "won" and step + 1 < len(heritage.STAGES):
            nxt = heritage.STAGES[step + 1]
            c.keys.append([key(tg, f"▶️ Next: {nxt.name}", "hc", nxt.id)])
        c.keys.append([key(tg, "↻ Play them again", "hc", stage.id), key(tg, "‹ CMU Heritage", "her")])
        return
    side = T.ladder(g["fmt"])
    step = side.index(stage)
    if res["outcome"] == "won" and step + 1 < len(side):
        nxt = side[step + 1]
        c.keys.append([key(tg, f"▶️ Next: {nxt.name}", "st", nxt.id, g["level"])])
    c.keys.append([key(tg, "↻ Play them again", "st", stage.id, g["level"]),
                   key(tg, "‹ Ladder", "lad", g["fmt"], g["level"])])


def give_up(tg, view):
    c = Card("🏳 Give up this match?")
    c.line({"moment": "You can start it again at any time.",
            "throne": "It goes down as a defeat, and the champion keeps the throne.",
            "boss": "This attempt is used up, and it does not count for the board."}
           .get(view["slot"], "It goes down as a defeat.")
           + " To pause instead, just leave: the match is saved.")
    c.keys.append([key(tg, "🏳 Yes, give up", "x", view["slot"], view["revision"]),
                   key(tg, "‹ Back to the match", "g", view["slot"])])
    return c


# ════════════════════════════════════════════════════════════════════
# The daily chase and the boards
# ════════════════════════════════════════════════════════════════════

def day(tg, data):
    number, state = data["day"], data["daily"]
    ch = daily.chase(number)
    bat, bowl = T.BY_ID[ch["bat"]], T.BY_ID[ch["bowl"]]
    c = Card(f"🎯 Daily chase · Day {number}")
    c.line(ch["title"], True)
    c.line(f"You are {bat.name}. {bowl.name} are bowling at {bowl.ground}, on a "
           f"{ch['pitch'].lower()} pitch.")
    c.line(f"Need {ch['target']} from {ch['overs']} overs with {ch['wickets']} wickets in hand.", True)
    c.line("The same for every captain, and one attempt each. You need no squad. The fastest "
           "winner leads the board.")
    c.line(f"{COINS} {W.DAILY_WIN:,} coins for a win, {W.DAILY_PLAY:,} for playing.")
    n, best = data["streak"], (data["progress"].get("streak") or {}).get("best", 0)
    goal, what = W.next_streak(n)
    c.line((f"🔥 {_days(n)} in a row" + (f" (your best: {best})" if best > n else "")
            if n else "🔥 Play every day to build a streak") + f". Day {goal} brings {what}.")
    if state is None:
        c.keys.append([key(tg, "🏏 Start the chase", "gd")])
    else:
        c.keys.append([key(tg, "▶️ Continue" if state == "playing" else "📋 My scorecard", "g", "daily")])
    c.keys.append([key(tg, "🔕 Stop the evening reminder" if data["remind"]
                       else "🔔 Remind me in the evening", "rem")])
    c.keys.append([key(tg, "🏅 Board", "dt", number), key(tg, "🌏 World Tour", "home")])
    return c


def daily_table(tg, data, today):
    n = data["number"]
    c = Card(f"🏅 Daily chase · Day {n}")
    ch = daily.chase(n)
    c.line(f"{ch['title']} · {T.BY_ID[ch['bat']].name}, {ch['target']} from {ch['overs']} overs")
    _board(c, tg, data, "dt", "Day", n, today, "Nobody has finished this chase yet.")
    return c


def _board(c, tg, data, route, word, n, last, empty):
    if data["rows"]:
        c.table(["#", "Captain", "Result"],
                [[i, name, detail] for i, (name, detail, _) in enumerate(data["rows"], 1)])
    else:
        c.line(empty)
    if data["place"]:
        c.line(f"You: {data['place']}. {data['mine']}", True)
    nav = []
    if n > 1:
        nav.append(key(tg, f"‹ {word} {n - 1}", route, n - 1))
    if n < last:
        nav.append(key(tg, f"{word} {n + 1} ›", route, n + 1))
    if nav:
        c.keys.append(nav)
    c.keys.append([key(tg, "🌏 World Tour", "home")])


# ════════════════════════════════════════════════════════════════════
# The weekly boss and the great moments
# ════════════════════════════════════════════════════════════════════

def boss_page(tg, data):
    week = data["week"]
    foe, tries = boss.of(week), data["tries"]
    c = Card(f"👹 Boss of the week · {foe.name}")
    c.line(foe.story)
    c.line(f"📍 {foe.ground} · {foe.pitch} pitch · Level {foe.level}")
    c.line(f"You bat first with your own XI. {boss.OVERS} overs each.", True)
    c.line(f"{boss.TRIES} attempts a week, and your best one counts. The biggest win leads "
           "the board. A new boss comes every Monday.")
    c.line(f"{COINS} {W.BOSS_WIN:,} coins for your first win of the week.")
    c.details(f"{foe.name}, the eleven", [
        f"{i}. {p['name']}" + "".join(f" · {t['emoji']} {t['display_name']}" for t in p["traits"])
        for i, p in enumerate(T.build_xi(foe), 1)])
    if data["boss"]:
        c.line(f"Your best: {data['boss']}", True)
    left = boss.days_left()
    c.line(f"{story.count(tries, 'attempt')} left · "
           + ("last day of this boss" if left == 1 else f"{_days(left)} to go"))
    if "boss" in data["live"]:
        c.keys.append([key(tg, "▶️ Continue", "g", "boss")])
    elif tries:
        c.keys.append([key(tg, "🏏 Face the boss", "bs")])
    c.keys.append([key(tg, "🏅 Board", "bt", week), key(tg, "🌏 World Tour", "home")])
    return c


def boss_table(tg, data, this_week):
    n = data["number"]
    c = Card(f"🏅 Weekly boss · Week {n}")
    c.line(f"{boss.of(n).name} · until {boss.ends(n):%d %b}".replace(" 0", " "))
    _board(c, tg, data, "bt", "Week", n, this_week, "Nobody has finished an attempt yet.")
    return c


def moments_page(tg, data):
    wins = data["progress"].get("moments") or {}
    c = Card("🎬 Great moments")
    c.line("The last overs of a famous match, and you are the captain. Two minutes each. "
           "You need no squad.")
    rows = []
    for m in moments.MOMENTS:
        rows.append(["✅" if m.id in wins else "", m.title + (f" ({m.year})" if m.year else ""),
                     f"{'Need' if m.chase else 'Defend'} {m.need if m.chase else m.need - 1} "
                     f"off {m.balls}", moments.GRADES[m.grade]])
    c.table(["", "Moment", "Task", "Odds"], rows)
    c.line(f"{COINS} {W.MOMENT_WIN:,} coins for the first win of each. You have won "
           f"{len(wins)} of {len(moments.MOMENTS)}.")
    if "moment" in data["live"]:
        c.keys.append([key(tg, "▶️ Continue", "g", "moment")])
    c.keys.extend(_rows([key(tg, f"{'✅' if m.id in wins else '🎬'} {m.title}", "mo", m.id)
                         for m in moments.MOMENTS]))
    c.keys.append([key(tg, "🌏 World Tour", "home")])
    return c


def moment_page(tg, m):
    you, them = T.BY_ID[m.you], T.BY_ID[m.them]
    c = Card(f"🎬 {m.title}" + (f" · {m.year}" if m.year else ""))
    c.line(m.story)
    bat = you if m.chase else them
    c.line(f"{bat.name} {m.score}/{m.wickets}, chasing {m.target}", True)
    task = (f"make {m.need}" if m.chase else f"keep them to {m.need - 1} or fewer")
    c.line(f"You are {you.name}: {task} off {m.balls} balls.", True)
    c.line(f"At the crease: {m.pair[0]} (on strike) and {m.pair[1]}")
    if m.note:
        c.line(f"The score and the target are the real ones. {m.note}")
    c.line(f"Odds: {moments.GRADES[m.grade].lower()}")
    c.keys.append([key(tg, "🏏 Take over", "ms", m.id)])
    c.keys.append([key(tg, "‹ Great moments", "mom")])
    return c


# ════════════════════════════════════════════════════════════════════
# Challenge a friend
# ════════════════════════════════════════════════════════════════════

def duel_link(bot, token):
    return f"https://t.me/{bot}?start=wtd_{token}"


def _result_word(d):
    if d["status"] == "won":
        return "You won!" if d["won"] else f"{d['them_name']} won"
    return {"tied": "A tie", "over": "Nobody played in time"}.get(d["status"], "")


def _duel_state(c, d):
    if d["status"] != "open":
        c.line(("🏆 " if d["won"] else "") + _result_word(d), True)
    elif d["them_name"] is None:
        c.line("Nobody has taken this challenge yet. Send it to a friend.")
    elif d["me"]["played"]:
        c.line(f"{d['them_name']} has not finished yet. Your score stays secret until then.")
    elif d["them"]["played"]:
        c.line(f"{d['them_name']} has played. You see the score when you have finished.")


def duel_page(tg, d, bot):
    foe = T.BY_ID[d["stage"]]
    c = Card(f"⚔️ {d['me_name']} v {d['them_name'] or '?'}")
    c.line(f"{duels.OVERS} overs each against {foe.name}, and you bat first. The same ground, "
           "pitch and weather for both. The better result wins.")
    c.line(f"Both of you play as {duels.lent_side(foe).name}." if d["lent"]
           else "Each of you brings your own XI.")

    def state(x):
        return x["detail"] or ("has played" if x["played"] else "at the crease" if x["started"]
                               else "to play")
    c.table(["Captain", "Result"], [[d["me_name"], state(d["me"])],
                                    [d["them_name"] or "Waiting for a friend", state(d["them"])
                                     if d["them_name"] else "–"]])
    _duel_state(c, d)
    if d["status"] == "open":
        c.line("Closes today." if not d["days"] else f"{_days(d['days'])} left. One attempt each.")
        if d["me"]["started"] and not d["me"]["played"]:
            c.keys.append([key(tg, "▶️ Continue", "g", "duel")])
        elif not d["me"]["played"]:
            c.keys.append([key(tg, "🏏 Play my ten overs", "ds", d["token"])])
        if d["them_name"] is None:
            from urllib.parse import quote
            text = f"{duels.OVERS} overs against {foe.name}. Can you do better than me?"
            c.keys.append([Button("📤 Send to a friend", url="https://t.me/share/url?url="
                                  + quote(duel_link(bot, d["token"]), safe="") + "&text=" + quote(text))])
    c.keys.append([key(tg, "‹ Challenges", "du"), key(tg, "🌏 World Tour", "home")])
    return c


def duel_invite(d):
    """The message a group sees. Everybody may press its button."""
    foe = T.BY_ID[d["stage"]]
    c = Card("⚔️ A World Tour challenge")
    c.line(f"{d['me_name']} plays {duels.OVERS} overs against {foe.name}. Who does better?", True)
    c.line(f"Both captains play as {duels.lent_side(foe).name}, so you need no squad." if d["lent"]
           else "Bring your own XI. One attempt each, and a week to play it.")
    c.keys.append([Button("⚔️ I take it", callback_data=f"wtd:{d['token']}")])
    return c


def duel_taken(d):
    c = Card("⚔️ A World Tour challenge")
    c.line(f"{d['me_name']} has taken the challenge of {d['them_name']}: {duels.OVERS} overs against "
           f"{T.BY_ID[d['stage']].name}.", True)
    return c


def duels_page(tg, data):
    c = Card("⚔️ Challenges")
    c.line("Play ten overs against a great side, then send the same match to a friend. "
           "The better result wins.")
    c.line(f"Won {data['won']} · Tied {data['tied']} · Lost {data['lost']}", True)
    if data["rows"]:
        c.table(["Friend", "Against", ""], [
            [d["them_name"] or "Not taken yet", T.BY_ID[d["stage"]].name,
             _result_word(d) or ("your turn" if not d["me"]["played"] else "waiting")]
            for d in data["rows"]])
    c.keys.append([key(tg, "➕ New challenge", "dn")])
    c.keys.extend(_rows([key(tg, f"⚔️ {d['them_name'] or T.BY_ID[d['stage']].name}"[:30], "d", d["token"])
                         for d in data["rows"] if d["status"] == "open"]))
    c.keys.append([key(tg, "🌏 World Tour", "home")])
    return c


def duel_new(tg):
    c = Card("⚔️ New challenge")
    c.line("Which side do you both play against?", True)
    c.keys.extend(_rows([key(tg, f"{s.name} · {s.level}", "dx", s.id) for s in T.ladder("t20")]))
    c.keys.append([key(tg, "‹ Challenges", "du")])
    return c


def duel_xi(tg, stage):
    c = Card(f"⚔️ Against {stage.name}")
    c.line("Which eleven do you both use?", True)
    c.line("Own XI: each captain brings their own team.")
    c.line(f"Same XI: you both play as {duels.lent_side(stage).name}, at the same strength as "
           f"{stage.name}. Only the captain makes the difference.")
    c.keys.append([key(tg, "👤 Own XI", "dc", stage.id, 0), key(tg, "⚖️ Same XI", "dc", stage.id, 1)])
    c.keys.append([key(tg, "‹ Back", "dn")])
    return c


# ════════════════════════════════════════════════════════════════════
# Champion XIs
# ════════════════════════════════════════════════════════════════════

def _reign(t):
    if not t["met"]:
        return "nobody has tried yet."
    return (f"{t['defended']} of {t['met']} defended"
            + (f" · unbeaten in {t['streak']}" if t["streak"] else "")
            + (f" (best {t['best']})" if t["best"] > t["streak"] else "") + ".")


def _style(c, known, whose):
    rows = habits.describe(known)
    if rows:
        c.table([f"How {whose}", "Bats", "Bowls", "Bowlers"], [list(r) for r in rows])
    return bool(rows)


def heritage_page(tg, p, live):
    done, last = heritage.beaten(p), heritage.CHAPTERS[-1].season
    c = Card("🏛 CMU Heritage")
    c.line("The champions of our own CMU Cup, with the eleven that played the final and the ratings they "
           "had that day. Start with Season 1.")
    c.table(["", "Season", "Champion", "Level", "Stars"], [
        ["✅" if i < done else "🏏" if i == done else "🔒", ch.season, ch.stage.name.rsplit(" ", 1)[0],
         ch.stage.level, _stars(heritage.stars_of(p, ch.stage.id))] for i, ch in enumerate(heritage.CHAPTERS)])
    c.line(f"⭐ {heritage.star_count(p)} of {3 * len(heritage.STAGES)} heritage stars", True)
    c.line("🏆 You have beaten every champion of the CMU Cup." if done >= len(heritage.STAGES) else
           f"{COINS} {W.HERITAGE_WIN:,} coins for each champion, {W.HERITAGE_STAR:,} for each star. Beat them all "
           f"for a {W.TROPHY_PACK} and {W.TROPHY_GEMS} gems.")
    c.line(f"Season {last + 1} joins when its champion is crowned.")
    if live:
        c.keys.append([key(tg, "▶️ Continue", "g", "heritage")])
    c.keys.extend(_rows([key(tg, f"{'✅' if i < done else '🏏'} S{ch.season} · {ch.title}", "hc", ch.stage.id)
                         for i, ch in enumerate(heritage.CHAPTERS) if i <= done]))
    c.keys.append([key(tg, "🌏 World Tour", "home")])
    return c


def chapter(tg, sid, p):
    ch = heritage.BY_ID[sid]
    stage, got = ch.stage, heritage.stars_of(p, sid)
    c = Card(f"🏛 Season {ch.season} · {ch.title}")
    c.line(stage.name.rsplit(" ", 1)[0], True)
    c.line(stage.story)
    c.line(f"🏆 The final: {ch.final[0].lower() + ch.final[1:]} at {ch.venue}")
    c.line(f"🌟 Star of the final: {ch.star}")
    c.line((f"Captain: {ch.captain} · " if ch.captain else "") + f"Winning manager: {ch.manager}")
    if ch.impact:
        c.line(f"Impact Player: {ch.impact}. Here the starting eleven plays.")
    c.line(f"📍 You play them over 20 overs at {stage.ground} · {stage.pitch} pitch · Level {stage.level}")
    c.line("Stars", True)
    for have, text in zip(got, ["Win the match"] + [T.goal_text(g) for g in stage.stars]):
        c.line(f"{'★' if have else '☆'} {text}")
    _eleven(c, "The eleven of the final", T.build_xi(stage))
    c.keys.append([key(tg, "🪙 Go to the toss", "hg", sid)])
    c.keys.append([key(tg, "‹ CMU Heritage", "her")])
    return c


def _eleven(c, title, xi):
    c.details(title, [
        f"{i}. {p['name']} · " + (f"{p['bowl_rating']} ball" if p["category"] == "Bowler" else
                                  f"{p['bat_rating']} bat, {p['bowl_rating']} ball" if p["category"] == "All-rounder"
                                  else f"{p['bat_rating']} bat")
        + "".join(f" · {t['emoji']} {t['display_name']}" for t in p.get("traits") or ())
        for i, p in enumerate(xi, 1)])


def champions_page(tg, page, rows, live=False):
    c = Card("👑 Champion XIs")
    c.line("These captains won a World Tour cup. Their XI plays on without them, and it plays "
           "the way they do. Can you beat it?")
    if rows:
        c.table(["#", "Champion", "Unbeaten", "Defended"], [
            [page * 10 + i, r["name"] + (" 👑" if page == 0 and i == 1 and r["streak"] else ""), r["streak"],
             f"{r['defended']} of {r['met']}" if r["met"] else "–"] for i, r in enumerate(rows[:10], 1)])
        c.line(f"{champions.OVERS} overs, your own XI, one attempt a day against each champion.")
        c.keys.extend(_rows([key(tg, f"⚔️ {r['name']}", "tc", r["uid"]) for r in rows[:10]]))
    else:
        c.line("The throne is empty. Win any World Tour cup, and it is yours.", True)
    if live:
        c.keys.append([key(tg, "▶️ Continue your match", "g", "throne")])
    _pages(c, tg, "thr", page, len(rows) > 10)
    c.keys.append([key(tg, "👑 My champion XI", "tm"), key(tg, "🌏 World Tour", "home")])
    return c


def champion(tg, d):
    c = Card(f"👑 {d['name']}")
    c.line("Champion XI · " + _reign(d), True)
    c.line(f"📍 {champions.HOMES[d['pitch']]} · {d['pitch']} pitch · Level {d['level']}")
    if not _style(c, d["habits"], "they play"):
        c.line("Nobody knows yet how this captain plays.")
    _eleven(c, "The eleven", d["xi"])
    if d["own"]:
        c.line("This is your own side. Others have to beat it.")
        c.keys.append([key(tg, "👑 My champion XI", "tm")])
    else:
        c.line(f"You bat first with your own XI. {champions.OVERS} overs each, and a tie keeps the throne.")
        c.line("You have had your coins for a champion XI today." if d["paid"] else
               f"{COINS} {W.CHAMPION_WIN:,} coins for your first win of the day.")
        if d["live"]:
            same = d["live"] == d["uid"]
            c.keys.append([key(tg, "▶️ Continue" if same else "▶️ Finish your other match first", "g", "throne")])
        elif d["tried"]:
            c.line({"won": "✅ You beat them today.", "drawn": "🤝 You tied with them today."}
                   .get(d["tried"], "You have faced them today.") + " Come back tomorrow.", True)
        else:
            c.keys.append([key(tg, "🏏 Take them on", "ts", d["uid"])])
    c.keys.append([key(tg, "‹ Champion XIs", "thr", 0), key(tg, "🌏 World Tour", "home")])
    return c


def my_champion(tg, d, note=""):
    c, t = Card("👑 My champion XI"), d["throne"]
    if note:
        c.line(note, True)
    if not d["champion"] and t is None:
        c.line("Win any World Tour cup and your XI can sit on a throne here. Others take it on while "
               "you are away, and it plays the way you do.", True)
        if not _style(c, d["habits"], "you play"):
            c.line("Every plan you choose in a T20 or ODI match teaches it.")
        c.keys.append([key(tg, "‹ Champion XIs", "thr", 0), key(tg, "🌏 World Tour", "home")])
        return c
    on = bool(t and t["active"])
    if on:
        c.line(_reign(t)[0].upper() + _reign(t)[1:], True)
        if t["rate"] is not None:
            c.table(["Challenged", "Defended", "Beaten", "Defence rate"],
                    [[t["met"], t["defended"], t["lost"], f"{t['rate']:.0f}%"]])
        c.line(f"📍 {champions.HOMES[t['pitch']]} · {t['pitch']} pitch · Level {t['level']}")
        if t["last"]:
            c.table(["Challenger", "", "Their match"], [[n, "🛡" if o != "won" else "💥", text]
                                                        for n, o, text in t["last"]])
    else:
        c.line("Your XI steps on the throne as it is now in /xi, with the ratings it has. Pick the "
               "pitch where the others have to beat it.")
        if t and t["met"]:
            c.line("Your record is kept: " + _reign(t))
    if not _style(c, d["habits"], "you play"):
        c.line("It does not know you well yet, so a bot captain makes its choices. Every plan you "
               "choose yourself in a T20 or ODI match teaches it.")
    if on:
        _eleven(c, "The eleven on the throne", t["xi"])
        c.line("Changed your team in /xi? Press Update. You can pick another home pitch at any time. "
               "A throne earns no coins, only a name.")
        c.keys.append([key(tg, "🔄 Update my XI", "tp", champions.PITCHES.index(t["pitch"]))])
    c.keys.extend(_rows([key(tg, ("✅ " if on and p == t["pitch"] else "🏟 ") + p, "tp", i)
                         for i, p in enumerate(champions.PITCHES)], 3))
    if on:
        c.keys.append([key(tg, "⏸ Leave the throne", "tq")])
    c.keys.append([key(tg, "‹ Champion XIs", "thr", 0), key(tg, "🌏 World Tour", "home")])
    return c


def _pages(c, tg, route, page, more):
    nav = []
    if page:
        nav.append(key(tg, "‹ Previous", route, page - 1))
    if more:
        nav.append(key(tg, "Next ›", route, page + 1))
    if nav:
        c.keys.append(nav)


def table(tg, page, rows):
    c = Card("🏅 World table")
    if rows:
        c.table(["#", "Captain", "Stars", "Titles"], [
            [page * 10 + i, r["name"] + (" 👑" if r["crown"] else ""), r["stars"], r["titles"] or "–"]
            for i, r in enumerate(rows[:10], 1)])
        c.line("By stars, then titles, then who got there first. 👑 has won all three cups.")
    else:
        c.line("No stars won yet. The first captain to beat a side leads the world.")
    _pages(c, tg, "top", page, len(rows) > 10)
    c.keys.append([key(tg, "🌏 World Tour", "home")])
    return c


def records(tg, data):
    c = Card("📖 World Tour records")
    empty = True
    for fmt, (bats, bowls) in data.items():
        if not (bats or bowls):
            continue
        empty = False
        c.line(f"{T.FORMATS[fmt]['icon']} {T.FORMATS[fmt]['name']}", True)
        c.table(["Player", "Record", "Captain"], [list(r) for r in (*bats, *bowls)])
    if empty:
        c.line("No match has been finished yet.")
    c.line("Players of a captain's own XI. Bowling in a Test is for the whole match.")
    c.keys.append([key(tg, "🌏 World Tour", "home")])
    return c


def mine(tg, data):
    p = data["progress"]
    c = Card(f"👤 {data['name']}{' 👑' if data['crown'] else ''}")
    c.line(f"⭐ {W.star_count(p)} stars · {W.titles(p)} titles"
           + (f" · World rank {data['rank']}" if data["rank"] else ""), True)
    rows = [[T.FORMATS[f]["short"], b["played"], b["won"], b["runs"], b["wickets"], b["sixes"],
             f"{b['hundreds']}/{b['fifties']}"] for f, b in p["book"].items()]
    if rows:
        c.table(["", "P", "W", "Runs", "Wkts", "6s", "100/50"], rows)
    totals = {}
    for b in p["book"].values():
        for name, (runs, wickets) in b["players"].items():
            t = totals.setdefault(name, [0, 0])
            t[0] += runs
            t[1] += wickets
    if totals:
        bat = max(totals.items(), key=lambda kv: kv[1][0])
        bowl = max(totals.items(), key=lambda kv: kv[1][1])
        c.line(f"🏏 Most runs: {bat[0]}, {bat[1][0]:,}")
        c.line(f"🎾 Most wickets: {bowl[0]}, {bowl[1][1]}")
    c.line(f"🎯 Daily chases: {data['days'][1]} won of {data['days'][0]}")
    c.line(f"{COINS} Earned on tour: {data['coins']:,} coins")
    d = data["duels"]
    c.line(f"👹 Bosses beaten: {p.get('bosses', 0)} · 🎬 Great moments: "
           f"{len(p.get('moments') or {})} of {len(moments.MOMENTS)}")
    c.line(f"🏛 CMU champions beaten: {heritage.beaten(p)} of {len(heritage.STAGES)} · "
           f"{heritage.star_count(p)} of {3 * len(heritage.STAGES)} stars")
    c.line(f"⚔️ Challenges: {d['won']} won, {d['tied']} tied, {d['lost']} lost")
    have = p.get("badges") or {}
    c.line(f"🎖 Badges: {len(have)} of {len(badges.BADGES)}")
    c.keys.append([key(tg, "🏆 Trophy cabinet", "cab"), key(tg, "🎖 Badges", "bad")])
    c.keys.append([key(tg, "📜 My matches", "his", 0), key(tg, "🌏 World Tour", "home")])
    return c


def badge_page(tg, p):
    have = p.get("badges") or {}
    c = Card(f"🎖 Badges · {len(have)} of {len(badges.BADGES)}")
    c.table(["", "Badge", "How"], [["✅" if b.id in have else b.icon, b.name, b.how]
                                   for b in badges.BADGES])
    c.keys.append([key(tg, "🏆 Trophy cabinet", "cab"), key(tg, "‹ My tour", "me")])
    return c


_MARK = {"won": "✅", "lost": "❌", "drawn": "🤝"}


def history(tg, page, rows):
    c = Card("📜 My matches")
    if rows:
        c.table(["", "Match", "Result"], [
            [_MARK[r.outcome],
             f"Daily · Day {r.day}" if r.day else
             f"Boss · {boss.of(r.week).name}" if r.week else
             f"Moment · {moments.BY_ID[r.stage].title if r.stage in moments.BY_ID else r.stage}"
             if r.fmt == "moment" else "Champion XI" if r.fmt == "throne" else
             f"CMU · {heritage.BY_ID[r.stage].stage.name}" if r.fmt == "heritage" else
             f"{T.FORMATS[r.fmt]['short']} · {T.BY_ID[r.stage].name}"
             + (f" · D{r.level}" if r.level else ""),
             r.detail + (f" {'★' * r.stars}" if r.stars else "")] for r in rows[:10]])
    else:
        c.line("No finished match yet.")
    _pages(c, tg, "his", page, len(rows) > 10)
    c.keys.append([key(tg, "‹ My tour", "me")])
    return c


def rewards(tg):
    c = Card("🎁 World Tour rewards")
    c.table(["", "T20", "ODI", "Test"], [
        ["First win", *(f"{W.first_win(T.ladder(f)[0], 0):,} to {W.first_win(T.ladder(f)[-1], 0):,}"
                        for f in T.FORMATS)],
        ["Each star", *(f"{W.STAR[f]:,}" for f in T.FORMATS)],
        ["Win again, or draw", *(f"{W.REPEAT[f]:,}" for f in T.FORMATS)]])
    c.line(f"Repeat rewards: {W.REPEATS_A_DAY} a day. Title defences pay half of a first win.")
    c.line(f"Halfway up a ladder: {W.HALFWAY_PACK}")
    c.line(f"A cup: {W.TROPHY_PACK} and {W.TROPHY_GEMS} gems")
    c.line(f"Every star of a ladder: {W.ALL_STARS_GEMS} gems")
    c.line(f"A title defended: {W.DEFENCE_PACK}")
    c.line(f"👑 Triple Crown, all three cups: {W.CROWN_PACK}", True)
    c.line(f"🎯 Daily chase: {W.DAILY_WIN:,} coins for a win, {W.DAILY_PLAY:,} for playing")
    c.line(f"🔥 Daily chase {W.STREAK_START[0]} days in a row: {W.STREAK_START[1]:,} coins. Every "
           f"{W.STREAK_WEEK[0]} days: {W.STREAK_WEEK[1]:,}. Every {W.STREAK_PACK[0]} days: "
           f"{W.STREAK_PACK[1]}")
    c.line(f"👹 Weekly boss: {W.BOSS_WIN:,} coins for your first win of the week")
    c.line(f"🎬 Great moments: {W.MOMENT_WIN:,} coins for the first win of each")
    c.line(f"🏛 CMU Heritage: {W.HERITAGE_WIN:,} coins for each champion, {W.HERITAGE_STAR:,} for each star. "
           f"All {len(heritage.STAGES)}: {W.TROPHY_PACK} and {W.TROPHY_GEMS} gems")
    c.line(f"👑 Another captain's champion XI: {W.CHAMPION_WIN:,} coins for your first win of the day")
    c.line("Packs go to your inventory. Open them with /openpack.")
    c.keys.append([key(tg, "🌏 World Tour", "home")])
    return c
