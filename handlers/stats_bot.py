"""Chat commands of Stats HQ, the separate tournament stats bot.

Each answer is short, reads well in a group, and has a button to the same
screen in the Mini App. Nothing here writes to the database. Run by
``stats_bot.py``; the main bot does not register any of it.
"""
import asyncio
from html import escape
import logging
from contextlib import asynccontextmanager, nullcontext, suppress
import re

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
from telegram.ext import CallbackQueryHandler, CommandHandler

from services.rich_message import cell, footer, heading, paragraph, reply_rich, table

logger = logging.getLogger(__name__)

BOT_COMMANDS = [
    ("hub", "Open Stats HQ"), ("table", "Points table"), ("live", "Matches being played now"),
    ("fixtures", "Matches still to play"), ("results", "Latest results"), ("leaders", "Top players, or one stat"),
    ("myclub", "Your team: place, dressing room, next match"), ("spirit", "Morale, unity and captains of every team"),
    ("ready", "Is your team ready for its next matches"),
    ("teamsheet", "Your Playing XI and Impact options for the next match"), ("skipper", "Name your team's captain"), ("playerphoto", "Your own picture for one of your players"), ("ground", "Your three home pitches: wear, next match, groundstaff"),
    ("coaches", "Your club's coaches, purse, sponsor and tickets"), ("coachstats", "Every coach's record, or one coach"),
    ("teamnews", "Private messages about your team: on or off"),
    ("player", "A player's stats"), ("team", "A team's season"), ("compare", "Two players, teams or managers side by side"),
    ("form", "Who is in form, last five matches"), ("poster", "The season on one picture"), ("alltime", "Records across every season"),
    ("phases", "Best in the powerplay, middle and death"), ("scout", "Best players under a rating"),
    ("grounds", "Scoring at each ground, or one ground"), ("trades", "Trades between teams"), ("download", "Every player's figures in Excel or CSV"),
    ("media", "Scorecards, cards and news"), ("tournaments", "Every tournament"), ("rules", "How this tournament works"),
    ("help", "What this bot can do")]
SORRY = "The figures couldn't be loaded. Try again in a minute."
WORKING = "Adding up the figures. This can take a minute when I have just started."
TOO_LONG = "That is taking too long. I'm still working on it, so ask again in a minute."
WORKING_AFTER, GIVE_UP_AFTER = 8, 120  # seconds
NONE = "No tournament has started yet. Tables and stats appear here when one does."
TOKEN = re.compile(r"t(\d{1,12})(?:-([A-Za-z0-9_-]{1,60}))?|news-(\d{1,12})|l-((?:[sl]\d{1,9}|challenge|letsplay)(?:-[A-Za-z0-9-]{1,50})?)")
KEY = re.compile(r"[rpn][0-9a-f]{1,24}")

# What people type after /leaders, and the stat it means.
STATS = {
    "r": "runs run batting orange", "w": "wickets wicket wkts bowling purple", "mvp": "mvp impact", "s6": "sixes six 6s",
    "s4": "fours four 4s", "f50": "fifties fifty 50s", "f100": "hundreds hundred centuries 100s", "hs": "highest high score hs",
    "sr": "sr strike strikerate", "avg": "average avg", "econ": "economy econ eco", "bavg": "bowlingaverage",
    "bf": "best figures bestfigures", "ct": "catches catch", "potm": "potm awards", "sr_pp": "powerplay", "sr_dth": "death finisher",
    "ec_dth": "deathbowling", "wdp": "dots dotballs"}
PAIRS = re.compile(r"\b(partnerships?|stands?|pairs?)\b", re.I)
ALIASES = {word: key for key, words in STATS.items() for word in words.split()}


class Card:
    """One answer: a title, tables, a closing line, and where its button leads."""

    def __init__(self, title, path, *, note=None, button="Open in Stats HQ"):
        self.title, self.path, self.note, self.button = title, path, note, button
        self.parts, self.extra, self.drawn = [], [], None

    def draw(self, heads, rows, title=None):
        """What its picture shows, when that isn't the same as the text."""
        self.drawn = (self.drawn or []) + ([heading(title, 4)] if title else []) + [
            table([[cell(h, header=True) for h in heads]] + [[cell(str(v)) for v in row] for row in rows])]
        return self

    def picture(self):
        """The blocks its picture is drawn from, or ``None`` for a plain answer."""
        parts = self.drawn or self.blocks()[1:]
        return [heading(self.title.replace(": ", " · ", 1), 3), *parts] if any(b["type"] == "table" for b in parts) else None

    def text(self, value):
        self.parts.append(("text", value))
        return self

    def table(self, heads, rows, title=None):
        self.parts.append(("table", title, heads, [[str(v) for v in row] for row in rows]))
        return self

    def blocks(self):
        out = [heading(self.title, 3)]
        for part in self.parts:
            if part[0] == "text":
                out.append(paragraph(part[1]))
                continue
            _, title, heads, rows = part
            if title:
                out.append(heading(title, 4))
            top = [[cell(h, header=True, align="left" if not i else "right") for i, h in enumerate(heads)]] if heads else []
            out.append(table(top + [[cell(v, align="left" if not i else "right") for i, v in enumerate(row)] for row in rows], striped=True))
        if self.note:
            out.append(footer(self.note))
        return out

    def html(self):
        out = [f"<b>{escape(self.title)}</b>"]
        for part in self.parts:
            if part[0] == "text":
                out.append(escape(part[1]))
                continue
            _, title, heads, rows = part
            lines = ([heads] if heads else []) + rows
            wide = [min(22, max(len(line[i]) for line in lines)) for i in range(len(lines[0]))]
            draw = lambda line: "  ".join(v[:22].ljust(w) if not i else v[:22].rjust(w) for i, (v, w) in enumerate(zip(line, wide))).rstrip()
            out.append((f"<b>{escape(title)}</b>\n" if title else "") + "<pre>" + escape("\n".join(map(draw, lines))) + "</pre>")
        if self.note:
            out.append(f"<i>{escape(self.note)}</i>")
        return "\n\n".join(out)


# ── The answers ──────────────────────────────────────────────────────

def _signed(value):
    return f"{float(value or 0):+.2f}".replace("-", "−")


def _show(player, key):
    value = player.get(key)
    if key == "hs":
        return f"{value or 0}{'*' if player.get('hsn') else ''}"
    if value is None:
        return "–"
    if isinstance(value, float):
        return f"{value:.0f}" if key.startswith("mvp") else f"{value:.1f}" if key in ("bdp", "dtp", "wdp") else f"{value:.2f}"
    return str(value)


def _side(fixture, n):
    side = fixture.get(f"team{n}")
    return (side or {}).get("name") or fixture.get(f"slot{n}_label") or "To be decided"


def table_card(session, tour, _arg=""):
    from services.stats_hub import views
    data = views.overview(session, tour)
    card = Card(f"{tour.name}: points table", f"/t/{tour.id}/table")
    groups = data["group_tables"] or [dict(name=None, rows=data["table"])]
    if not any(g["rows"] for g in groups):
        return card.text("The table fills in as league matches are played.")
    for group in groups:
        card.table(["Team", "P", "W", "L", "NRR", "Pts"],
                   [[f"{r['pos']}. {r['short'] if len(r['name']) > 18 else r['name']}", r["played"], r["won"], r["lost"], _signed(r["nrr"]),
                     f"{r['points']}{'*' if r['points_adjust'] else ''}"] for r in group["rows"]], group["name"])
    spots = data["tournament"]["qualify"]
    card.note = " ".join(filter(None, [f"The top {spots} go through." if spots and not data["group_tables"] else None,
                                       f"* {'; '.join(data['points_footnote'])}." if data["points_footnote"] else None])) or None
    return card


def _opens(f):
    from datetime import datetime
    from utils.tournament_time import format_ist
    return "opens " + format_ist(datetime.fromisoformat(f["opens_at"][:-1]), "%d %b, %H:%M") if f["opens_at"] else "not open yet"


def fixtures_card(session, tour, _arg=""):
    from services.stats_hub import views
    left = [f for f in views.overview(session, tour)["fixtures"] if f["status"] != "completed"]
    left.sort(key=lambda f: f["locked"])            # what can be played now comes first
    card = Card(f"{tour.name}: still to play", f"/t/{tour.id}/matches/upcoming")
    if not left:
        return card.text("Every scheduled match has a result.")
    card.draw(["#", "MATCH", "STATE"], [[f"M{f['match_no'] or n}", f"{_side(f, 1)} vs {_side(f, 2)}", "Live now" if f["status"] == "live" else "🔒 " + _opens(f) if f["locked"] else " · ".join(filter(None, [
        f["match_id"] and f"Game #{f['match_id']}", f["stage_label"] if f["stage"] != "league" else None, f["venue"], f["pitch_type"] and f"{f['pitch_type']} pitch"])) or "To be played"] for n, f in enumerate(left[:10], 1)])
    for f in left[:8]:
        where = ", ".join(filter(None, [f["locked"] and "🔒 " + _opens(f), f["venue"], f["pitch_type"] and f"{f['pitch_type']} pitch", f["day_night"]]))
        name = f"Match {f['match_no']}" if f["stage"] == "league" else f["stage_label"]
        card.text(f"{name}{', Game #' + str(f['match_id']) if f['match_id'] else ''}{' (live now)' if f['status'] == 'live' else ''}: {_side(f, 1)} v {_side(f, 2)}" + (f"\n{where}" if where else ""))
    if len(left) > 8:
        card.note = f"{len(left) - 8} more in the full list."
    return card


def results_card(session, tour, _arg=""):
    from services.stats_hub import views
    done = [f for f in views.overview(session, tour)["fixtures"] if f["status"] == "completed"]
    done.sort(key=lambda f: f["completed_at"] or "", reverse=True)
    card = Card(f"{tour.name}: latest results", f"/t/{tour.id}/matches/results")
    if not done:
        return card.text("No match has finished yet.")
    card.draw(["#", "MATCH", "RESULT"], [[f"M{f['match_no'] or n}", f"{_side(f, 1)} vs {_side(f, 2)}", " · ".join(filter(None, [
        f"{f['score1']} v {f['score2']}" if f["score1"] and f["score2"] else None, f["result_text"] or "Completed"]))] for n, f in enumerate(done[:8], 1)])
    for f in done[:6]:
        card.text((f"Game #{f['match_id']}{' (simulated)' if f.get('simulated') else ''}\n" if f["match_id"] else "") + f"{_side(f, 1)} {f['score1'] or ''}\n{_side(f, 2)} {f['score2'] or ''}\n{f['result_text'] or 'Completed'}")
    return card


def live_card(session, tour, _arg=""):
    from services.stats_hub import views
    playing = views.live(session)["matches"]
    playing.sort(key=lambda m: m["tournament_id"] != tour.id)
    if not playing:
        return Card("No match is being played right now", f"/t/{tour.id}/matches").text("Live scores show here and in Stats HQ, ball by ball.")
    first = playing[0]
    card = Card("Live now", f"/t/{first['tournament_id']}/m/{first['fixture']}" if first["fixture"] else f"/t/{tour.id}", button="Follow the match")
    for m in playing[:5]:
        per = m["balls_per_over"] or 6
        chase = (f"Need {max(0, m['target'] - m['runs'])} from {max(0, m['overs'] * per - m['balls'])} balls" if m["target"]
                 else f"Run rate {m['run_rate']:.2f}" if m["run_rate"] is not None else "")
        at = ", ".join(f"{b['name']} {b['runs']} ({b['balls']})" for b in m["batting"] if not b["out"])
        card.text("\n".join(filter(None, [f"Game #{m['id']}" if m.get("id") else None, f"{m['batting_team']} {m['runs']}/{m['wickets']} ({m['balls'] // per}.{m['balls'] % per}) v {m['bowling_team']}", chase, at])))
    return card


def _ranked(book, key):
    """The same players, limits and order as the Mini App's list."""
    from services.stats_hub import book as B
    metric = next(m for m in B.metric_list() if m["key"] == key)
    need = metric["needs"]
    limits = dict(bat=("b", book.min_bat), bowl=("bb", book.min_bowl), out=("out", 1), wkt=("w", 1))
    field, floor = limits.get(need, (need, 12)) if need else (None, 0)
    sort = "bfv" if key == "bf" else key
    pool = [p for p in book.players.values() if p.get(sort) not in (None, "") and
            ((p.get(field) or 0) >= floor if need else p[sort] != 0) and (key != "bf" or p["w"])]
    second = {"r": lambda p: -p["s6"], "w": lambda p: p["rc"]}.get(key, lambda p: 0)
    way = 1 if metric["better"] < 0 else -1
    return metric, sorted(pool, key=lambda p: (way * p[sort], second(p), -p["mvp"]))


def leaders_card(session, tour, arg=""):
    from services.stats_hub import book as B
    book = B.read(session, tour)
    if PAIRS.search(arg):
        from services.stats_hub import views
        board = next((b for b in views.innings_boards(book, 10) if b["key"] == "stands"), None)
        card = Card(f"{tour.name}: highest partnerships", f"/t/{tour.id}/stats/records", button="All records")
        if board is None:
            return card.text("No partnership is on record yet.")
        card.draw(["#", "PAIR", "TEAM", "RUNS", "BALLS"], [[i, r["name"], r["team"], r["v"], r["b"]] for i, r in enumerate(board["rows"], 1)])
        return card.table(["Pair", "Runs"], [[f"{i}. {r['name']}", f"{r['v']} ({r['b']})"] for i, r in enumerate(board["rows"], 1)])
    key = ALIASES.get(re.sub(r"[^a-z0-9]", "", arg.lower())) or next((ALIASES[w] for w in arg.lower().split() if w in ALIASES), None)
    if key:
        metric, rows = _ranked(book, key)
        card = Card(f"{tour.name}: {metric['label'].lower()}", f"/t/{tour.id}/stats/board/{key}")
        if not rows:
            return card.text("Nobody qualifies for this list yet.")
        least = {"bat": f"Minimum {book.min_bat} balls faced.", "bowl": f"Minimum {book.min_bowl} balls bowled."}.get(metric["needs"])
        card.note = least
        card.draw(["#", "PLAYER", "TEAM", (metric["unit"] or "Best").upper(), "M"], [[i, p["name"], p["team"], _show(p, key), p["m"]] for i, p in enumerate(rows[:10], 1)])
        return card.table(["Player", metric["unit"] or "Best"], [[f"{i}. {p['name']}", _show(p, key)] for i, p in enumerate(rows[:10], 1)])
    card = Card(f"{tour.name}: leaders", f"/t/{tour.id}/stats", note="For one list, add a stat: /leaders sixes, /leaders economy, /leaders partnership.")
    for key in ("r", "w", "mvp", "s6"):
        metric, rows = _ranked(book, key)
        if rows:
            card.draw(["#", "PLAYER", "TEAM", (metric["unit"] or "Best").upper()], [[i, p["name"], p["team"], _show(p, key)] for i, p in enumerate(rows[:3], 1)], metric["label"])
            card.table(None, [[f"{i}. {p['name']}", _show(p, key)] for i, p in enumerate(rows[:3], 1)], metric["label"])
    return card if card.parts else card.text("Leaders appear after the first finished match.")


def form_card(session, tour, _arg=""):
    """Who is hot: MVP-style points for bat and ball over the last five matches."""
    from services.stats_hub import book as B
    book, people = B.read(session, tour), []
    for key, player in book.players.items():
        bat, bowl = {x["match"].id: x for x in book.bat_log[key]}, {x["match"].id: x for x in book.bowl_log[key]}
        order = [m.id for m in book.matches if m.id in bat or m.id in bowl][-5:]
        runs, balls = sum(bat[m]["r"] for m in order if m in bat), sum(bat[m]["b"] for m in order if m in bat)
        wickets, conceded = sum(bowl[m]["w"] for m in order if m in bowl), sum(bowl[m]["rc"] for m in order if m in bowl)
        if len(order) > 1:
            people.append((runs + 25 * wickets, player, len(order), runs, balls, wickets, conceded))
    people.sort(key=lambda x: (-x[0], x[1]["name"]))
    card = Card(f"{tour.name}: players in form", f"/t/{tour.id}/stats", note="Last five matches played. A run is one point and a wicket is 25.")
    if not people:
        return card.text("Form shows once players have two matches behind them.")
    rows = [(i, p, [f"{r} runs off {b}" if b else None, f"{w} for {c}" if w or c else None], points, m) for i, (points, p, m, r, b, w, c) in enumerate(people[:10], 1)]
    card.draw(["#", "PLAYER", "LAST FIVE", "POINTS", "M"], [[i, p["name"], " · ".join(filter(None, [p["team"], *did])), points, m] for i, p, did, points, m in rows])
    return card.table(["Player", "Last five", "Points"], [[f"{i}. {p['name']}", ", ".join(filter(None, did)), points] for i, p, did, points, _m in rows])


def phases_card(session, tour, _arg=""):
    """Runs and wickets in each part of an innings, where balls were recorded."""
    from services.stats_hub import book as B
    book = B.read(session, tour)
    card = Card(f"{tour.name}: phase by phase", f"/t/{tour.id}/stats/lab")
    for suffix, label in (("pp", "Powerplay"), ("mid", "Middle overs"), ("dth", "Death overs")):
        bat = sorted((p for p in book.players.values() if p.get(f"r_{suffix}")), key=lambda p: -p[f"r_{suffix}"])[:2]
        bowl = sorted((p for p in book.players.values() if p.get(f"wk_{suffix}")), key=lambda p: -p[f"wk_{suffix}"])[:2]
        rows = [(p, f"{p[f'r_{suffix}']} runs") for p in bat] + [(p, f"{p[f'wk_{suffix}']} wkts") for p in bowl]
        if rows:
            card.draw(["PLAYER", "TEAM", " "], [[p["name"], p["team"], figure] for p, figure in rows], label)
            card.table(["Player", ""], [[p["name"], figure] for p, figure in rows], label)
    return card if card.parts else card.text("Phase figures need matches recorded ball by ball. None has finished yet.")


def scout_card(session, tour, arg=""):
    """The highest-rated players under a rating, from those who have played."""
    from services.stats_hub import book as B
    found = re.search(r"\d{2,3}", arg)
    limit = int(found[0]) if found else 85
    rows = sorted((p for p in B.read(session, tour).players.values() if p.get("ovr") and p["ovr"] < limit), key=lambda p: (-p["ovr"], -p["mvp"]))[:10]
    card = Card(f"{tour.name}: best under {limit} OVR", f"/t/{tour.id}/stats/players", note="Add a number for another limit, like /scout 80.")
    if not rows:
        return card.text("Nobody who has played is rated below that.")
    card.draw(["#", "PLAYER", "TEAM", "OVR", "MVP"], [[i, p["name"], p["team"], p["ovr"], _show(p, "mvp")] for i, p in enumerate(rows, 1)])
    return card.table(["Player", "OVR", "MVP pts"], [[f"{i}. {p['name']}", p["ovr"], _show(p, "mvp")] for i, p in enumerate(rows, 1)])


def poster_card(session, tour, _arg=""):
    """The season on one picture: the champion, or who leads while it is on."""
    from services.stats_hub import book as B, views
    book, data = B.read(session, tour), views.overview(session, tour)
    over, rows = tour.status == "completed", []
    champion = data["tournament"].get("champion")
    champion = champion.get("name") if isinstance(champion, dict) else champion
    if over and champion:
        rows.append([champion, "Champions", ""])
    elif data["table"]:
        rows.append([data["table"][0]["name"], "Top of the table", f"{data['table'][0]['points']} pts"])
    for key, label in (("r", "Orange Cap"), ("w", "Purple Cap"), ("mvp", "Most Valuable Player"), ("s6", "Most sixes"), ("sr", "Best strike rate"), ("econ", "Best economy")):
        metric, best = _ranked(book, key)
        if best:
            rows.append([best[0]["name"], f"{label} · {best[0]['team']}", f"{_show(best[0], key)} {dict(s6='sixes', sr='', econ='').get(key, metric['unit'])}".strip()])
    card = Card(f"{tour.name}: {'season review' if over else 'season so far'}", f"/t/{tour.id}")
    if len(rows) < 2:
        return card.text("The poster is ready after the first finished match.")
    card.draw(["WHO", "FOR", " "], rows)
    return card.table(["", "Who", "Figure"], [[why.split(" · ")[0], who, figure] for who, why, figure in rows])


def alltime_card(session, tour, arg=""):
    """The record book across every season, saved ones included."""
    from services.stats_hub import archive, records
    scope = records.scope_for(session, tour)
    if PAIRS.search(arg):
        found = archive.record_book(session, scope, "all", dict(key="partnership"))
        rows = found["rows"][:10] if found and found.get("key") == "partnership" else []
        card = Card("Highest partnerships, all time", f"/l/{scope}/all/records/key.partnership", button="All records")
        if not rows:
            return card.text("No partnership is on record yet.")
        card.draw(["#", "PAIR", "TEAM", "RUNS", "SEASON"], [[r["rank"], r["name"], r["team"], r["v"], r["ref"]] for r in rows])
        return card.table(["Pair", "Runs"], [[f"{r['rank']}. {r['name']}", r["v"]] for r in rows])
    data = records.all_time(session, scope, 10)
    label = next((s["label"] for s in data["scopes"] if s["key"] == data["scope"]), "All time")
    path = f"/l/{data['scope']}/all/stats"
    key = ALIASES.get(re.sub(r"[^a-z0-9]", "", arg.lower()))
    boards = {b["key"]: b for b in data["boards"]}
    board = boards.get("bfv" if key == "bf" else key) if key else None
    if key and board is None:
        return Card(f"{label}: all time", path).text("There is no all-time list for that yet. Try /alltime runs, wickets, sixes, highest, average, economy, partnership or awards.")
    show = lambda v: f"{v:.2f}" if isinstance(v, float) else str(v)
    if board:
        card = Card(f"{label}: {board['label'].lower()}, all time", path, note=f"Minimum {data['min_balls']} balls." if board["needs"] else None)
        card.draw(["#", "PLAYER", "TEAM", (board["unit"] or "Best").upper(), "M"], [[i, r["name"], r["team"], show(r["v"]), r["m"]] for i, r in enumerate(board["rows"], 1)])
        return card.table(["Player", board["unit"] or "Best"], [[f"{i}. {r['name']}", show(r["v"])] for i, r in enumerate(board["rows"], 1)])
    card = Card(f"{label}: all-time records", path, note="For one list, add a stat: /alltime sixes. /seasons has every season's champion and awards.")
    rows = [(b["label"], b["rows"][0], b["unit"]) for b in data["boards"][:10]]
    if not rows:
        return card.text("Records build up as tournaments are played.")
    card.draw(["WHO", "FOR", " "], [[r["name"], f"{what} · {r['team']}", show(r["v"])] for what, r, _unit in rows])
    return card.table(["Record", "Holder", ""], [[what, r["name"], show(r["v"])] for what, r, _unit in rows])


def _figures(p):
    rows = [["Matches", p["m"]]]
    if p["bi"]:
        rows += [["Runs", p["r"]], ["Highest score", _show(p, "hs")], ["Average", _show(p, "avg")], ["Strike rate", _show(p, "sr")],
                 ["50s, 100s", f"{p['f50']}, {p['f100']}"], ["Fours, sixes", f"{p['s4']}, {p['s6']}"]]
    if p["wi"]:
        rows += [["Wickets", p["w"]], ["Best bowling", _show(p, "bf")], ["Economy", _show(p, "econ")], ["Bowling average", _show(p, "bavg")]]
    return rows + [["MVP points", _show(p, "mvp")]]


def player_card(session, tour, key):
    from services.stats_hub import book as B
    p = B.read(session, tour).players.get(key)
    if p is None:
        return None
    return Card(p["name"], f"/t/{tour.id}/p/{key}", button="Full profile").text(", ".join(filter(None, [p["team"], tour.name]))).table(None, _figures(p))


def find_player(session, tour, text):
    """``(card, choices)``: the player asked for, or the names to pick from."""
    from services.stats_hub import book as B, views
    if not text.strip():
        return Card("Which player?", f"/t/{tour.id}/stats/players", button="See every player").text("Add a name, like this: /player Kohli"), []
    needle = B.norm(text)
    here = [p for p in B.read(session, tour).players.values() if needle in B.norm(p["name"])]
    here.sort(key=lambda p: (B.norm(p["name"]) != needle, not B.norm(p["name"]).startswith(needle), -p["mvp"]))
    if here and (len(here) == 1 or B.norm(here[0]["name"]) == needle != B.norm(here[1]["name"])):
        return player_card(session, tour, here[0]["key"]), []
    found = [(tour.id, p["key"], f"{p['name']}, {p['team']}") for p in here] or [
        (p["t"], p["key"], f"{p['name']}, {p['tournament']}") for p in views.search(session, text)["players"]]
    if not found:
        return Card("No player by that name", f"/t/{tour.id}/stats/players", button="See every player").text(f"Nobody called “{text[:40]}” has played in a tournament. Check the spelling or try part of the name."), []
    if len(found) == 1 and not here:
        from models import Tournament
        return player_card(session, session.get(Tournament, found[0][0]), found[0][1]), []
    return Card("Which one?", f"/t/{tour.id}/stats/players", button="See every player").text(f"{len(found)} players match “{text[:40]}”."), found[:8]


def team_card(session, tour, text):
    from services.stats_hub import book as B, views
    data = views.overview(session, tour)
    if str(text).isdigit():
        team = next((t for t in data["teams"] if t["id"] == int(text)), None)
    else:
        needle = B.norm(text)
        team = next((t for t in data["teams"] if needle and needle in (B.norm(t["name"]), B.norm(t["short"]))), None) or next(
            (t for t in data["teams"] if needle and needle in B.norm(t["name"])), None)
    if team is None:
        card = Card("Which team?" if not text else "No team by that name", f"/t/{tour.id}/stats/teams", button="See every team")
        return card.text("Add a team from this tournament, like /team " + (data["teams"][0]["name"] if data["teams"] else "Mumbai")).text(", ".join(t["name"] for t in data["teams"]))
    one = views.team(session, tour, team["id"])
    row = next((r for r in data["table"] if r["team_id"] == team["id"]), None)
    rec, score = one["record"], one["scoring"]
    rows = [["Place", row["pos"]], ["Points", row["points"]], ["Net run rate", _signed(row["nrr"])]] if row else []
    rows += [["Won, lost", f"{rec['w']}, {rec['l']}"]]
    if rec["m"]:
        rows += [["Average score", _show(dict(a=score["avg"] and round(score["avg"])), "a")], ["Highest score", score["high"] if score["high"] is not None else "–"]]
    card = Card(team["name"], f"/t/{tour.id}/team/{team['id']}", button="Team page").text(tour.name).table(None, rows)
    best = [f"{label}: {pool[0]['name']}, {pool[0]['v']}" for label, pool in (("Most runs", one["batters"]), ("Most wickets", one["bowlers"])) if pool]
    if best:
        card.text("\n".join(best))
    card.note = row["qual_note"] if row and tour.status != "completed" else None
    return card


def compare_card(session, tour, text):
    from services.stats_hub import book as B
    from handlers.stats_reports import versus_card
    others = versus_card(session, tour, text)  # two teams or two managers
    if others is not None:
        return others
    names = [n.strip() for n in re.split(r"\s+(?:v|vs|and)\.?\s+|\s*[,/|]\s*", text, maxsplit=1, flags=re.I) if n.strip()]
    card = Card("Compare two players", f"/t/{tour.id}/stats/compare", button="Pick two players")
    if len(names) < 2:
        return card.text("Give two names, like this: /compare Kohli v Rohit")
    people, picked = sorted(B.read(session, tour).players.values(), key=lambda p: -p["mvp"]), []
    for name in names:
        needle = B.norm(name)
        hit = next((p for p in people if B.norm(p["name"]) == needle), None) or next((p for p in people if needle in B.norm(p["name"])), None)
        if hit is None:
            return card.text(f"Nobody called “{name[:40]}” has played in {tour.name}.")
        picked.append(hit)
    a, b = picked
    if a is b:
        return card.text(f"Both names match {a['name']}. Use fuller names.")
    from services.stats_hub import feats
    on = feats.compared(*(feats.craft(p.get("role"), p["b"], p["bb"]) for p in (a, b)))      # two bowlers: bowling only
    bat = (("Runs", "r"), ("Average", "avg"), ("Strike rate", "sr"), ("Highest", "hs"), ("50s", "f50"), ("100s", "f100"), ("Sixes", "s6"))
    bowl = (("Wickets", "w"), ("Economy", "econ"), ("Best", "bf"), ("Bowling average", "bavg"), ("3 wickets or more", "w3"))
    rows = [[label, _show(a, key), _show(b, key)] for label, key in (("Matches", "m"), *(bat if on != "bowl" else ()), *(bowl if on != "bat" else ()), ("MVP points", "mvp")) if a.get(key) or b.get(key)]
    return Card(f"{a['name']} v {b['name']}", f"/t/{tour.id}/stats/compare/{a['key']}/{b['key']}", button="Full comparison").text(tour.name).table(
        ["", a["name"].split()[-1], b["name"].split()[-1]], rows)


def match_card(session, tour, fixture_id):
    from services.stats_hub import views
    data = views.match(session, tour, int(fixture_id))
    if data is None:
        return None
    head = data["head"]
    card = Card(f"{head['t1']['name']} v {head['t2']['name']}", f"/t/{tour.id}/m/{fixture_id}", button="Full scorecard" if data["innings"] else "Match page")
    if head["status"] == "completed":
        card.text("\n".join(f"{side['name']} {score['r']}/{score['w']}" + (f" ({score['o']})" if score["o"] else "")
                            for side, score in ((head["t1"], head["s1"]), (head["t2"], head["s2"])) if score) or tour.name)
        card.text(head["result"] or "Completed")
        if data["potm"]:
            card.note = f"Player of the Match: {data['potm']['name']}"
    else:
        card.text("Being played now." if data["live"] else "Not played yet.")
    return card


def media_card(session, tour, _arg=""):
    from services.stats_hub import media
    data = media.gallery(session, tour)
    card = Card(f"{tour.name}: media", f"/t/{tour.id}/media", button="Open the gallery")
    counts = [(len(data["matches"]), "scorecard", "matches", "Scorecards"), (len(data["cards"]), "player card", "cards", "Player cards"),
              (len(data["posts"]), "channel post", "posts", "Channel posts"), (len(data["news"]), "news story", "news", "News")]
    card.extra = [(label, f"/t/{tour.id}/media/{path}") for n, _word, path, label in counts if n]
    if not card.extra:
        return card.text("Scorecards, player cards and news collect here once matches are played.")
    card.text("\n".join(f"{n} {'news stories' if word == 'news story' and n != 1 else word + ('' if n == 1 else 's')}" for n, word, _path, _label in counts if n))
    if data["news"]:
        card.text("Latest: " + data["news"][0]["title"])
    return card


def rules_card(session, tour, _arg=""):
    from services.stats_hub import views
    g = views.guide(session, tour)
    card = Card(f"{tour.name}: how it works", f"/t/{tour.id}/guide", button="Full guide")
    pts = g["points"]
    card.text(" ".join(filter(None, [g["layout"], f"Matches are {g['overs']} overs a side."])))
    card.text(f"Win {pts['win']}, tie {pts['tie']}, no result {pts['nr']}, loss {pts['loss']}." + (f" Order: {g['tiebreak']}." if g["tiebreak"] else ""))
    for line in filter(None, [g["knockout"], *g["squad"]]):
        card.text(line)
    return card


def tournaments_card(session, tour, _arg=""):
    from services.stats_hub import views
    rows = views.tournaments(session)
    card = Card("Tournaments", f"/t/{tour.id}")
    for label, pool in (("On now", [t for t in rows if t["status"] != "completed"]), ("Finished", [t for t in rows if t["status"] == "completed"])):
        if pool:
            card.text(label + "\n" + "\n".join(f"• {t['name']}" + (f", won by {t['champion']['name']}" if t["champion"] else f", {t['played']} of {t['total']} played" if t["total"] else "") for t in pool[:12]))
    card.note = "Tap one to see its figures in this chat."
    return card


def _league(session, tour, whole=True):
    """Where a tournament's archive is: its league, all of it or that season, or itself."""
    from services.stats_hub import records
    scope = records.series_for(session, tour.id)
    if not scope:
        return "t", str(tour.id), f"/t/{tour.id}/stats/grounds"
    ref = "all" if whole else next((str(m["no"]) for m in records.members(session, int(scope[1:])) if m["tour"] is not None and m["tour"].id == tour.id), "all")
    return scope, ref, f"/l/{scope}/{ref}/"


def grounds_card(session, tour, arg="", whole=True):
    """What teams score at each ground, or who does well at one of them."""
    from services.stats_hub import archive, book as B
    scope, ref, path = _league(session, tour, whole)
    league = scope != "t"
    label = tour.name if not league or ref != "all" else archive._open(session, scope)[0].name
    card = Card(f"{label}: grounds", path + "grounds" if league else path)
    found = (archive.grounds(session, scope, ref) or {}).get("venues") or []
    if not found:
        return card.text("Grounds show here after the first finished match.")
    needle = B.norm(arg)
    one = next((g for g in found if B.norm(g["name"]) == needle), None) or next((g for g in found if needle and needle in B.norm(g["name"])), None)
    show = lambda v: "–" if v is None else str(round(v))
    if needle and one is None:
        return card.text(f"No match on record at “{arg[:40]}”. Grounds: " + ", ".join(g["name"] for g in found[:15]))
    if one is None:
        card.note = "First and second are average innings. For one ground, add its name: /grounds " + found[0]["name"].split()[0]
        card.draw(["GROUND", "MATCHES", "1ST INNS", "2ND INNS", "CHASES WON"], [[g["name"], g["m"], show(g["first"]), show(g["second"]), f"{g['chased']} of {g['decided']}"] for g in found[:12]])
        return card.table(["Ground", "M", "1st", "2nd"], [[g["name"], g["m"], show(g["first"]), show(g["second"])] for g in found[:12]])
    data = archive.ground(session, scope, ref, one["name"])
    if league:
        from urllib.parse import quote
        card.path = f"{path}ground/{quote(one['name'])}"
    card.title = f"{one['name']}: {label}"
    card.table(None, [["Matches", data["m"]], ["Average first innings", show(data["first"])], ["Average second innings", show(data["second"])], ["Highest total", show(data["high"])], ["Won by chasing", f"{one['chased']} of {one['decided']}"]])
    for title, rows, key, unit in (("Most runs here", data["bat"], "r", "Runs"), ("Most wickets here", data["bowl"], "w", "Wkts")):
        if rows:
            card.table(["Player", unit], [[f"{i}. {p['name']}", p[key]] for i, p in enumerate(rows, 1)], title)
    return card


def trades_card(session, tour, _arg="", whole=True):
    from services.stats_hub import archive
    scope, ref, path = _league(session, tour, whole)
    card = Card("Trades", path + "trades" if scope != "t" else f"/t/{tour.id}")
    rows = (archive.trades(session, scope, ref) or {}).get("trades") or []
    for row in rows[:6]:
        card.text(f"{row['title']}\n{row['body']}")
    if len(rows) > 6:
        card.note = f"{len(rows) - 6} more in the full list."
    return card if rows else card.text("No trade between teams is on record yet.")


def player_file(session, tour, text, whole):
    """``(bytes, file name, caption)`` of the download the website has too."""
    from services.stats_hub import archive
    scope, ref, _path = _league(session, tour, whole)
    kind = "csv" if "csv" in text.lower().split() else "xlsx"
    found = archive.download(session, scope, ref, kind)
    if found is None:
        return None
    what = tour.name if scope == "t" or ref != "all" else f"{archive._open(session, scope)[0].name}, all seasons"
    return *found, f"{what}: every player's batting, bowling, fielding and awards. A blank means it isn't known." + (" For one season add it, like /download S5." if ref == "all" else "")


CARDS = dict(grounds=grounds_card, trades=trades_card, table=table_card, fixtures=fixtures_card, results=results_card, live=live_card, leaders=leaders_card, team=team_card,
             compare=compare_card, media=media_card, rules=rules_card, tournaments=tournaments_card,
             phases=phases_card, scout=scout_card, form=form_card, poster=poster_card, alltime=alltime_card)


# ── Choosing the tournament ──────────────────────────────────────────

def choose(session, text, held=None):
    """``(tournament, what is left of the text)``.

    ``/table s5`` names a tournament at the end; otherwise it is the one this
    chat picked last, or the one being played.
    """
    from services.stats_hub import book as B, views
    rows = views.tournaments(session)
    if not rows:
        return None, text
    number = re.search(r"(?:^|\s)#(\d{1,9})(?=\s|$)", text)
    if number:
        return B.visible(session, int(number[1])), (text[:number.start()] + text[number.end():]).strip()
    words = text.split()
    for size in range(len(words), 0, -1):
        tail = B.norm(" ".join(words[-size:]))
        # A bare number is never a tournament: names end in them.
        if tail.isdigit() or len(tail) < 2:
            continue
        hit = next((t for t in rows if B.norm(t["name"]) == tail or (re.fullmatch(r"(?:s|season ?)\d+", tail) and
                    re.search(rf"\b(?:s|season ){re.sub(r'[^0-9]', '', tail)}$", B.norm(t["name"])))), None)
        if hit:
            return B.visible(session, hit["id"]), " ".join(words[:-size])
    pick = next((t for t in rows if t["id"] == held), rows[0])
    return B.visible(session, pick["id"]), text


def _read(view):
    """Run ``view(session)`` in a worker thread; the session is never written."""
    def run():
        from database import get_session
        session = get_session()
        try:
            return view(session)
        finally:
            session.rollback()
            session.close()
    return asyncio.to_thread(run)


# ── Buttons ──────────────────────────────────────────────────────────

def token_for(path):
    """``/t/12/p/r55`` as a Telegram start parameter, ``t12-p-r55``."""
    return re.sub(r"^/t/", "t", path).strip("/").replace("/", "-")


def path_for(token):
    """The reverse, or ``None`` for anything that isn't one of ours."""
    found = TOKEN.fullmatch(token or "")
    if not found:
        return None
    if found[3]:
        return f"/news/{found[3]}"
    if found[4]:
        return f"/l/{found[4].replace('-', '/')}"
    return f"/t/{found[1]}" + (f"/{found[2].replace('-', '/')}" if found[2] else "")


def link_button(context, chat, text, path):
    """Telegram only allows Mini App buttons in private chats; elsewhere a link."""
    from urllib.parse import quote
    site = context.application.bot_data.get("stats_site")
    if not site:
        return None
    if chat.type == "private":
        return InlineKeyboardButton(text, web_app=WebAppInfo(f"{site}/?p={quote(path)}"))
    if not TOKEN.fullmatch(token_for(path)):  # a ground's name can't be part of a Telegram link
        path = re.sub(r"/ground/.*$", "/grounds", path)
    way = "startapp" if context.application.bot_data.get("stats_main_app") else "start"
    return InlineKeyboardButton(text, url=f"https://t.me/{context.bot.username}?{way}={token_for(path)}")


def keyboard(context, chat, card, rows=()):
    first = link_button(context, chat, card.button, card.path)
    extra = [b for b in (link_button(context, chat, label, path) for label, path in card.extra) if b]
    lines = [[first]] if first else []
    lines += [extra[i:i + 2] for i in range(0, len(extra), 2)] + [list(r) for r in rows]
    return InlineKeyboardMarkup(lines) if lines else None


# ── Handlers ─────────────────────────────────────────────────────────

def _meant_for_me(update, context):
    """/start and /help are shared by every bot in a group; answer only our own."""
    chat, text = update.effective_chat, (update.effective_message.text or "").split()
    return chat.type == "private" or (text and text[0].lower().endswith(f"@{(context.bot.username or '').lower()}"))


async def _company(message, said):
    """"typing…" while an answer is being made, and a word when it takes long."""
    with suppress(Exception):  # a courtesy; the answer matters
        await asyncio.sleep(1)
        waited = 1
        while waited < GIVE_UP_AFTER:
            await message.reply_chat_action("typing")
            await asyncio.sleep(4)
            waited += 4
            if waited > WORKING_AFTER and not said:
                said.append(await message.reply_text(WORKING))


@asynccontextmanager
async def patiently(update):
    """Whatever happens inside, the person asking isn't left without a word.

    An error goes on to ``stats_bot._error_handler``, which answers it.
    """
    message = update.effective_message
    if getattr(update, "callback_query", None) is not None or message is None:
        yield
        return
    said = []
    task = asyncio.create_task(_company(message, said))
    late = False
    try:
        async with asyncio.timeout(GIVE_UP_AFTER) as limit:
            yield
    except TimeoutError:
        if not limit.expired():
            raise
        late = True
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        for note in said:
            with suppress(Exception):
                await note.delete()
    if late:
        logger.warning("an answer took more than %s seconds", GIVE_UP_AFTER)
        await message.reply_text(TOO_LONG)


async def _send(update, context, card, rows=()):
    from services.stats_hub import delivery
    found, drawn = re.match(r"/t/(\d+)", card.path), card.picture()
    with delivery.pictures(int(found[1]) if found else None, drawn=drawn) if drawn else nullcontext():
        await reply_rich(update.effective_message, card.blocks(), card.html(), reply_markup=keyboard(context, update.effective_chat, card, rows))


async def _answer(update, context, build):
    async with patiently(update):
        await _answer_now(update, context, build)


async def _answer_now(update, context, build):
    """Build a card off the event loop and send it, or say plainly what went wrong."""
    try:
        made = await _read(build)
    except Exception:
        logger.exception("stats answer failed")
        await update.effective_message.reply_text(SORRY)
        return
    if made is None:
        await update.effective_message.reply_text(NONE)
        return
    card, rows = made
    if card is None:
        await update.effective_message.reply_text("That page isn't available any more. Try /tournaments.")
        return
    await _send(update, context, card, rows)


def _command(name):
    async def handler(update, context):
        if update.effective_message is None:
            return
        text, held = " ".join(context.args or [])[:100], context.chat_data.get("tournament")

        def build(session):
            tour, rest = choose(session, text, held)
            if tour is None:
                return None
            if name == "player":
                card, found = find_player(session, tour, rest)
                return card, [[InlineKeyboardButton(label[:60], callback_data=f"hq:p:{tid}:{key}")] for tid, key, label in found]
            rows = []
            if name == "tournaments":
                from services.stats_hub import views
                rows = [[InlineKeyboardButton(t["name"][:60], callback_data=f"hq:t:{t['id']}")] for t in views.tournaments(session)[:8]]
            elif name == "leaders" and not rest:
                rows = [[InlineKeyboardButton(label, callback_data=f"hq:l:{tour.id}:{key}") for label, key in line] for line in (
                    (("Strike rate", "sr"), ("Average", "avg"), ("Economy", "econ")), (("Fifties", "f50"), ("Catches", "ct"), ("Awards", "potm")))]
            if name in ("grounds", "trades"):  # about the whole league, unless a season is named
                return CARDS[name](session, tour, rest, rest == text), rows
            return CARDS[name](session, tour, rest), rows
        await _answer(update, context, build)
    return handler


async def download(update, context):
    """/download, /download S5, /download csv S5: the file itself, in the chat."""
    if update.effective_message is None:
        return
    text, held = " ".join(context.args or [])[:100], context.chat_data.get("tournament")
    asked = " ".join(w for w in text.split() if w.lower() not in ("csv", "excel", "xlsx", "all", "seasons"))

    def build(session):
        tour, rest = choose(session, asked, held)
        if tour is None:
            return NONE
        if rest:
            return f"No season called “{rest[:40]}”. Try /download for every season, or /download S5."
        return player_file(session, tour, text, not asked) or "Downloads are for league tournaments, and this isn't one."
    try:
        await update.effective_message.reply_chat_action("upload_document")
        made = await _read(build)
    except Exception:
        logger.exception("stats download failed")
        made = SORRY
    if isinstance(made, str):
        await update.effective_message.reply_text(made)
        return
    body, name, caption = made
    await update.effective_message.reply_document(document=body, filename=name, caption=caption)


async def pressed(update, context):
    """The bot's own buttons: ``hq:t:12``, ``hq:p:12:r55``, ``hq:l:12:sr``."""
    query = update.callback_query
    await query.answer()
    parts = (query.data or "").split(":")
    if query.message is None or len(parts) < 3 or not parts[2].isdigit():
        return
    kind, tid, value = parts[1], int(parts[2]), parts[3] if len(parts) > 3 else ""

    def build(session):
        from services.stats_hub import book as B
        tour = B.visible(session, tid)
        if tour is None:
            return None, ()
        if kind == "p":
            return (player_card(session, tour, value) if KEY.fullmatch(value) else None), ()
        if kind == "l":
            return (leaders_card(session, tour, next(iter(STATS[value].split()))) if value in STATS else None), ()
        return table_card(session, tour), ()
    if kind == "t":
        context.chat_data["tournament"] = tid
    await _answer(update, context, build)


async def start(update, context):
    if not _meant_for_me(update, context):
        return
    from services.dm_only import parse_start_payload
    asked, words = parse_start_payload((context.args or [""])[0], allowed=None)
    if asked:  # the main bot sent them here with their question
        from handlers.stats_commands import ask
        await ask(update, context, asked.lower(), words)
        return
    if (context.args or [""])[0] in ("teamnews", "ready", "teamsheet", "ground", "coaches"):  # buttons in a group: under a table, and at the toss
        from handlers import stats_club, stats_coaches
        asked, context.args = context.args[0], []
        await getattr(stats_coaches if asked == "coaches" else stats_club, asked)(update, context)
        return
    path = path_for((context.args or [""])[0])
    if path:
        await _answer(update, context, lambda session: (opened(session, path), ()))
        return
    if context.args:
        await update.effective_message.reply_text("That link isn't one of ours. Try /hub or /help.")
        return
    held, person = context.chat_data.get("tournament"), update.effective_user.id if update.effective_chat.type == "private" and update.effective_user else None
    card = Card("Stats HQ", "/", button="Open Stats HQ")
    card.text("CricMaster Ultra tournaments in one place: your team's progress and dressing room, points tables, scorecards, stats, records and pictures.")
    card.text("Tap the button for the full thing, or ask here: /table, /live, /leaders, /player, /team. /help lists the rest.")

    def build(session):
        tour, _rest = choose(session, "", held)
        if tour:
            card.extra = [("League Seasons", league_path(session, tour))]
        if person:
            from services.stats_hub import club, owner_news
            choice = owner_news.reached(person)
            own = [(t, team) for t, team in club.mine(session, person) if t.status == "active"]
            if own:
                card.text(f"You run {', '.join(team.name for _t, team in own[:4])}. " + (
                    "I write to you here after each match. /teamnews turns that off." if choice != owner_news.OFF else "Messages about it are off. /teamnews turns them on."))
                card.extra = [("My club", f"/t/{own[0][0].id}/club/{own[0][1].id}"), *card.extra]
        return card, ()
    await _answer(update, context, build)


def league_path(session, tour):
    """The page with every season of the league a tournament belongs to."""
    from services.stats_hub import seasons
    return f"/l/{seasons.home_scope(session, tour)}"


def opened(session, path):
    """The card behind a shared link, so the chat shows something at once."""
    from services.stats_hub import book as B
    parts = path.strip("/").split("/")
    if parts[0] == "news":
        from services.stats_hub import views
        story = views.article(session, int(parts[1]))
        return Card(story["title"], path, button="Read the story").text((story["body"] or "")[:280]) if story else None
    if parts[0] == "l":
        from services.stats_hub import records
        label = next((s["label"] for s in records.scopes(session) if s["key"] == parts[1]), None)
        return Card(label, path).text("All-time stats, every season, its champions and its players.") if label else None
    tour = B.visible(session, int(parts[1]))
    if tour is None:
        return None
    name, value = (parts + ["", ""])[2:4]
    if name == "p" and KEY.fullmatch(value):
        card = player_card(session, tour, value)
    elif name in ("m", "team", "club") and value.isdigit():
        card = (match_card if name == "m" else team_card)(session, tour, value)
    elif name == "table":
        card = table_card(session, tour)
    elif name == "coaches":
        from handlers.stats_coaches import coaches_card
        card = coaches_card(session, tour)[0]
    else:
        card = Card(tour.name, path).text("Your page is ready.")
    if card is not None:
        card.path = path
    return card


async def hub(update, context):
    held = context.chat_data.get("tournament")

    def build(session):
        from services.stats_hub import records
        tour, _rest = choose(session, "", held)
        if not tour:  # a league can hold only hand-recorded or saved seasons
            leagues = [s["label"] for s in records.scopes(session) if s.get("series")]
            return (Card("Stats HQ", "/", button="Open Stats HQ").text(f"Every season of {', '.join(leagues)[:200]}."), ()) if leagues else None
        card = Card("Stats HQ", f"/t/{tour.id}", button="Open Stats HQ").text(f"{tour.name}: table, matches, stats, League Seasons and media.")
        card.extra = [("League Seasons", league_path(session, tour))]
        return card, ()
    await _answer(update, context, build)


async def help_command(update, context):
    if not _meant_for_me(update, context):
        return
    card = Card("What you can ask", "/", button="Open Stats HQ",
                note="Add a season to look back, like /table S5. In a group, everyone sees the answer.")
    from handlers.stats_commands import MENU
    card.text("\n".join(f"/{name}: {what}" for name, what in BOT_COMMANDS if name != "help"))
    from handlers.stats_reports import COMMANDS
    card.text("Reports\n" + "\n".join(f"/{name}: {what}" for name, what in COMMANDS))
    card.text("Every tournament command from the main bot\n" + "\n".join(f"/{name}: {what}" for name, what in MENU))
    card.text("Examples\n/player Kohli\n/statstour Kohli | Win | Powerplay\n/statstour Kohli | S5 vs S6\n/leaders sixes\n/alltime wickets\n/seasons Kohli\n/statsguru sixes powerplay\n/dependency Mumbai | chasing")
    await _send(update, context, card)


def register(application):
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("help", help_command))
    application.add_handler(CommandHandler("hub", hub))
    application.add_handler(CommandHandler("download", download))
    for name in (*CARDS, "player"):
        application.add_handler(CommandHandler(name, _command(name)))
    application.add_handler(CallbackQueryHandler(pressed, pattern=r"^hq:[tpl]:\d+(:[a-z0-9_]+)?$"))
    from handlers import stats_club, stats_coaches, stats_commands, stats_pictures, stats_pitches, stats_reports
    stats_club.register(application)
    stats_coaches.register(application)
    stats_pictures.register(application)
    stats_pitches.register(application)
    stats_reports.register(application)
    stats_commands.register(application)
