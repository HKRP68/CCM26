"""Stats HQ's report commands: one named report, a Statsguru question, a comparison or "what happens when".

The figures come from ``services/stats_hub`` exactly as the Mini App gets them.
A card shows the top of the answer; its button opens the same report there with
the same tournament and filters. These commands belong to Stats HQ alone.
"""
import re

from telegram.ext import CommandHandler

#: command -> (what the menu says, sections it can search, report shown when none is named)
REPORTS = dict(
    battingstats=("Batting reports, such as /battingstats ducks", ("batting",), "runs"),
    bowlingstats=("Bowling reports, such as /bowlingstats final over", ("bowling",), "wickets"),
    managerstats=("Managers' records, or one manager", ("managers",), "managers"),
    investment=("Steals and poor returns for the price", ("money",), "value"),
    auctionstats=("Prices, best buys and where the money went", ("money",), "prices"),
    draftstats=("Draft picks against their place in the order", ("money",), "draft"),
    impactstats=("Impact Players", ("impact",), "impactbat"),
    awards=("Award leaders, or /awards fun", ("awards",), "awards"),
    fairplay=("Fair Play table, attendance and exchanges", ("fairplay",), "fairplay"),
    injurystats=("Injuries and workload", ("injuries",), "injuries"),
    clutch=("Performances under pressure", ("clutch",), "pressure"),
)
OTHERS = (("stats", "Every report, or find one by name"), ("statsguru", "Ask your own question, with filters"), ("teamstats", "A team's season"),
          ("playerstats", "A player's stats"), ("matchup", "A batter against a bowler"), ("dependency", "How a team does when something happens"),
          ("records", "Records across every season"))
COMMANDS = (*((name, spec[0]) for name, spec in REPORTS.items()), *OTHERS)
#: The main bot has these names too, so here they answer only in private or when addressed.
SHARED = frozenset(("stats", "records"))
ROWS, WIDE = 6, 5
LESS = frozenset(("How", "Rating", "Round", "Tied"))  # dropped first when a table is too wide for a chat


def _plain(cell):
    if isinstance(cell, dict):
        return f"{cell.get('v') if cell.get('v') is not None else '–'}" + (f" #{cell['g']}" if cell.get("g") else "")
    return "–" if cell is None or cell == "" else f"{cell:g}" if isinstance(cell, float) else str(cell)


def _table(card, part, rows=ROWS):
    """The top of one table, with as many columns as a phone shows."""
    if part["type"] != "table" or not part["rows"]:
        return False
    keep = list(range(len(part["columns"])))
    if len(keep) > WIDE:
        keep = [i for i in keep if part["columns"][i] not in LESS]
    if part.get("sort") is None:
        keep = keep[:WIDE + 1]
    elif part["sort"] in keep[:WIDE]:
        keep = keep[:WIDE]
    else:
        keep = [*keep[:WIDE - 1], part["sort"]]
    card.table([part["columns"][i] or " " for i in keep], [[_plain(row[i]) for i in keep] for row in part["rows"][:rows]], part["title"])
    return True


def _token(path):
    """Telegram links hold 64 characters; a longer question opens Statsguru's front page."""
    from handlers.stats_bot import TOKEN, token_for
    return path if TOKEN.fullmatch(token_for(path)) else re.sub(r"(/stats/[a-z]+)/.*$", r"\1", path)


def _split(session, tour, text):
    """Season, stage and team words taken out of a report's name."""
    from services.stats_hub import book as B
    words, span, stage, team = text.strip(), "this", "", None
    for pattern, found in ((r"\ball seasons\b", "all"), (r"\bknock ?outs?\b", "knockouts"), (r"\bleague stage\b", "league")):
        if re.search(pattern, words, re.I):
            words = re.sub(pattern, " ", words, flags=re.I)
            if found == "all":
                span = "all"
            else:
                stage = found
    for one in sorted(B.read(session, tour).teams.values(), key=lambda t: -len(t["name"])):
        hit = re.search(rf"(?:^|\s){re.escape(one['name'])}(?=\s|$)", words, re.I)
        if hit:
            words, team = words[:hit.start()] + " " + words[hit.end():], one
            break
    return " ".join(words.split()), span, stage, team


def _find(text, sections=None):
    """Reports whose name has every word asked for."""
    from services.stats_hub import reports
    words = re.findall(r"[a-z0-9]+", text.casefold())
    rows = [r for s in reports.catalogue() if sections is None or s["key"] in sections for r in s["reports"]]
    score = lambda r: (sum(w in r["title"].casefold() for w in words), sum(w in f"{r['title']} {r['how']} {r['key']}".casefold() for w in words))
    hits = [r for r in rows if words and score(r)[1] == len(words)]
    return sorted(hits, key=lambda r: score(r)[0], reverse=True), rows


def report_card(session, tour, key, span="this", stage="", team=None):
    from handlers.stats_bot import Card
    from services.stats_hub import reports
    found = reports.run(session, tour, key, span=span, stage=stage, team=team and team["id"])
    if found is None:
        return None
    path = f"/t/{tour.id}/stats/r/{key}"
    if span != "this" or stage or team:
        path += f"/{span}/{stage or 'any'}/{team['id'] if team else 0}"
    where = ", ".join(filter(None, ("All seasons" if span == "all" else tour.name, {"knockouts": "knockouts", "league": "league stage"}.get(stage), team and team["name"])))
    card = Card(found["title"], path, button="Full report").text(where)
    shown = [p for p in found["parts"] if p["type"] == "table" and p["rows"]][:2]  # the page has them all
    for part in shown:
        _table(card, part)
    if not shown:
        card.text(next((p["note"] for p in found["parts"] if p.get("note")), None) or "Nothing has been recorded for this yet.")
    notes = [p["note"] for p in shown if p.get("note")] + found["notes"]
    card.note = " ".join(dict.fromkeys(notes))[:600] or None
    return card


def _section_card(session, tour, name, text):
    from handlers.stats_bot import Card
    _what, sections, first = REPORTS[name]
    words, span, stage, team = _split(session, tour, text)
    if name == "managerstats" and words:
        from services.stats_hub import versus
        who = _named(versus.people(session, tour, "all")["manager"], words)
        if who:
            return manager_card(session, tour, who)
    hits, rows = _find(words, sections)
    if words and not hits:
        return Card("No report by that name", f"/t/{tour.id}/stats/r", button="See every report").text("You can ask for: " + ", ".join(r["title"] for r in rows) + ".")
    card = report_card(session, tour, hits[0]["key"] if hits else first, span, stage, team)
    others = [r for r in rows if not card.path.split("/r/")[1].split("/")[0] == r["key"]]
    if others and not words:
        card.text("Also: " + ", ".join(r["title"] for r in others[:12]) + ".")
    return card


def stats_card(session, tour, text):
    from handlers.stats_bot import Card
    from services.stats_hub import reports
    words, span, stage, team = _split(session, tour, text)
    if words:
        hits, _rows = _find(words)
        if hits:
            return report_card(session, tour, hits[0]["key"], span, stage, team)
        return Card("No report by that name", f"/t/{tour.id}/stats/r", button="See every report").text("Try one or two words, like /stats ducks or /stats death overs.")
    card = Card("Reports", f"/t/{tour.id}/stats/r", button="See every report").text(tour.name)
    card.text("\n".join(f"{s['title']}: {len(s['reports'])}" for s in reports.catalogue()))
    card.text("Name one to see it here, like /stats ducks, /stats costly drops or /stats death overs knockouts.")
    card.extra = [("Statsguru", f"/t/{tour.id}/stats/guru"), ("What happens when", f"/t/{tour.id}/stats/whatif")]
    return card


def _named(options, text):
    """The one ``(slug, name)`` meant by some text, or ``None``."""
    from services.stats_hub.facts import slug
    want = slug(text)
    if not want:
        return None
    for fits in (lambda k: k == want, lambda k: k.startswith(want), lambda k: want in k):
        hits = [k for k, _name in options if fits(k)]
        if hits:
            return hits[0] if len(hits) == 1 else None
    return None


def manager_card(session, tour, slug):
    from handlers.stats_bot import Card
    from services.stats_hub import versus
    found = versus.manager(session, tour, slug)
    card = Card(found["name"], f"/t/{tour.id}/stats/manager/{slug}", button="Full record").text("All seasons, matches this person played themselves")
    card.table(None, [[label, _plain(value)] for label, value in found["tiles"]])
    for part in found["parts"]:
        if part["title"] == "Against each manager":
            _table(card, part, 5)
    card.note = found["notes"][0]
    return card


# ── Statsguru ────────────────────────────────────────────────────────

KIND = dict(batting="bat", bat="bat", bowling="bowl", bowl="bowl", fielding="field", field="field", teams="team", results="team")
FIGURE = dict(bat=dict(runs="r", sixes="s6", fours="s4", average="avg", strikerate="sr", fifties="f50", hundreds="f100", centuries="f100", ducks="dk", highest="hs", dots="dots", boundaries="bnd"),
              bowl=dict(wickets="w", economy="econ", average="avg", strikerate="sr", dots="dots", maidens="mdn", best="bf"),
              field=dict(catches="ct", drops="drop", stumpings="st", runouts="ro"), team=dict(wins="won", losses="lost", runrate="rr"))
EXTRA = dict(chasing=("innings", "chasing"), won=("result", "won"), lost=("result", "lost"), pressure=("pressure", "underpressure"), death=("phase", "deathovers"),
             middle=("phase", "middleovers"), powerplay=("phase", "powerplay"))
FILLER = frozenset("in the and of for with who has most best top against v vs by to at on overs runs wickets".split())


def question(session, tour, text):
    """What some words ask for: ``(question, words not understood)``.

    ``name=value`` always works. Other words are matched against the values
    this tournament's matches really have, longest name first.
    """
    from services.stats_hub import guru
    from services.stats_hub.facts import slug
    ask, left = {}, []
    if re.search(r"\ball seasons\b", text, re.I):
        text, ask["span"] = re.sub(r"\ball seasons\b", " ", text, flags=re.I), "all"
    for name, value in re.findall(r"\b([a-z]+)\s*=\s*([^\s=]+)", text, re.I):
        ask[name.lower()] = value
    text = re.sub(r"\b[a-z]+\s*=\s*[^\s=]+", " ", text, flags=re.I)
    known = guru.choices(session, tour, ask.get("span", "this"))
    words = re.findall(r"[^\s,|]+", text)
    if "kind" not in ask:
        ask["kind"] = next((KIND[w.lower()] for w in words if w.lower() in KIND), None) or next(
            (k for k in ("bowl", "field", "team") if any(w.lower() in FIGURE[k] and w.lower() not in FIGURE["bat"] for w in words)), "bat")
    kind = ask["kind"]
    dims = [d for d in known["dims"] if kind in d["kinds"] and d["key"] not in ("rival", "price", "batter", "bowler")]
    if " by " in f" {text.lower()} ":
        after = re.split(r"\bby\b", text, flags=re.I)[1].split()
        hit = next((d["key"] for d in dims for w in after[:1] if slug(w) in (d["key"], slug(d["label"]))), None)
        if hit:
            ask.setdefault("by", hit)
            words = [w for w in words if slug(w) not in (hit, slug(after[0]))]
    values = {}
    for d in sorted(dims, key=lambda d: d["key"] not in ("player", "team", "phase", "stage", "stadium", "pitch")):
        for key, _label in d["values"]:
            values.setdefault(key, d["key"])
    last, rival = {slug(label.split()[-1]): (d["key"], key) for d in dims if d["key"] == "player" for key, label in d["values"]}, False
    i = 0
    while i < len(words):
        plain = words[i].lower()
        if plain in ("against", "v", "vs"):
            rival = True
        for size in range(min(5, len(words) - i), 0, -1):
            key = slug("".join(words[i:i + size]))
            name = values.get(key)
            if name:
                name = "opponent" if rival and name == "team" else name
                ask[name] = ",".join(filter(None, (ask.get(name), key)))
                i += size
                break
        else:
            if plain in FIGURE[kind] and "sort" not in ask:
                ask["sort"] = FIGURE[kind][plain]
            elif plain in EXTRA and kind in dict((d["key"], d["kinds"]) for d in known["dims"]).get(EXTRA[plain][0], ()):
                ask.setdefault(*EXTRA[plain])
            elif slug(plain) in last:
                ask.setdefault(*last[slug(plain)])
            elif plain not in KIND and plain not in FILLER:
                left.append(words[i])
            i += 1
    return ask, left


def pack(ask):
    """The Mini App's address for a question; the same rule as ``pack`` in platform.js."""
    return "_".join(f"{k}_{re.sub(r'[^A-Za-z0-9]', '', x)}" for k, v in ask.items() for x in str(v).split(",") if x)


def guru_card(session, tour, text):
    from handlers.stats_bot import Card
    from services.stats_hub import guru
    if not text.strip():
        return Card("Statsguru", f"/t/{tour.id}/stats/guru", button="Build a question").text(
            "Say what you want and add filters from this tournament, like these:").text(
            "/statsguru sixes powerplay\n/statsguru bowling economy death overs\n/statsguru runs chasing by team\n/statsguru all seasons wickets knockouts\n/statsguru kind=bat by=bowling minb=12")
    ask, left = question(session, tour, text)
    try:
        found = guru.answer(session, tour, ask)
    except guru.Wrong as exc:
        return Card("That question can't be asked", f"/t/{tour.id}/stats/guru", button="Build a question").text(str(exc))
    labels = {d["key"]: (d["label"], dict(d["values"])) for d in guru.choices(session, tour, ask.get("span", "this"))["dims"]}
    said = [f"{labels[k][0]}: {', '.join(labels[k][1].get(x, x) for x in v.split(','))}" for k, v in ask.items() if k in labels]
    card = Card(f"{guru.KINDS[ask['kind']]}: {found['sorted_by']}", _token(f"/t/{tour.id}/stats/guru/{pack(ask)}"), button="Open in Statsguru")
    card.text(" · ".join(["All seasons" if ask.get("span") == "all" else tour.name, *said]))
    if found["rows"]:
        cols = found["columns"][:5 - len(found["by"])]
        card.table([*(b[1] for b in found["by"]), *(c[1] for c in cols)], [[*(n or "–" for n in r["names"]), *(_plain(r["value"].get(c[0])) for c in cols)] for r in found["rows"][:8]])
    else:
        card.text("No match fits all of that.")
    cover = f"From {found['coverage']['used']} of {found['coverage']['matches']} finished matches."
    card.note = " ".join([*([f"Not understood: {', '.join(left)[:80]}."] if left else []), cover, *found["notes"]])[:600]
    return card


# ── Side by side ─────────────────────────────────────────────────────

def _pair(text):
    return [n.strip() for n in re.split(r"\s+(?:v|vs|and)\.?\s+|\s*[,/|]\s*", text, maxsplit=1, flags=re.I) if n.strip()]


def versus_card(session, tour, text):
    """Two teams or two managers; ``None`` leaves the names to the player comparison."""
    from handlers.stats_bot import Card
    from services.stats_hub import versus
    names = _pair(text)
    if len(names) < 2:
        return None
    people = versus.people(session, tour)
    for what in ("team", "manager"):
        a, b = (_named(people[what], n) for n in names)
        if a and b and a != b:
            found = versus.report(session, tour, what, a, b)
            card = Card(" v ".join(found["names"]), _token(f"/t/{tour.id}/stats/versus/{what}/{a}/{b}"), button="Full comparison").text(tour.name)
            main = found["parts"][0]
            card.table(["", *found["names"]], [[_plain(x) for x in row] for row in main["rows"][:9]])
            met = found["parts"][-1]
            card.note = f"Against each other: {met['note']}" if met["rows"] else met["note"]
            return card
    return None


def matchup_card(session, tour, text):
    from handlers.stats_bot import Card
    from services.stats_hub import guru, versus
    names = _pair(text)
    if len(names) < 2:
        return report_card(session, tour, "duels") if not names else Card("Batter against bowler", f"/t/{tour.id}/stats/r/duels", button="Every match-up").text("Give two names, like this: /matchup Kohli v Bumrah")
    people = versus.people(session, tour, "all")["player"]
    picked = [_named(people, n) for n in names]
    if None in picked or picked[0] == picked[1]:
        bad = names[picked.index(None)] if None in picked else names[1]
        return Card("Batter against bowler", f"/t/{tour.id}/stats/r/duels", button="Every match-up").text(f"“{bad[:40]}” doesn't match one player. Use the full name.")
    named = dict(people)
    card = Card(f"{named[picked[0]]} v {named[picked[1]]}", _token(f"/t/{tour.id}/stats/versus/player/{picked[0]}/{picked[1]}/all"), button="Full comparison").text("All seasons, ball by ball")
    notes = []
    for one, two in (picked, picked[::-1]):
        found = guru.ask(session, tour, guru.parse(dict(by="player,bowler", player=one, bowler=two, span="all")))
        for r in found["all"][:1]:
            card.table(["Runs", "Balls", "SR", "Outs", "6s"], [[_plain(r["value"][k]) for k in ("r", "b", "sr", "out", "s6")]], f"{r['names'][0]} facing {r['names'][1]}")
            notes = guru.notes(found)
    if not any(p[0] == "table" for p in card.parts):
        card.text("They have not faced each other in a match recorded ball by ball.")
    card.note = " ".join(notes) or None
    return card


# ── What happens when ────────────────────────────────────────────────

PLAIN = ((r"(?:bat(?:s|ting)? first|defending)", "first"), (r"(?:chas(?:es|ing|e)|bats? second)", "chases"), (r"w(?:o|i)ns?(?: the)? toss", "toss"),
         (r"knock ?outs?|playoffs?", "knockout"), (r"captain (\d+)\+?", "captain"), (r"(?:opener (?:out|missing)|no opener)", "noopener"),
         (r"(?:loses? )?(\d+)\+? powerplay wickets?(?: lost)?", "early"), (r"(?:total|scores?) (?:over )?(\d+)\+?", "total"), (r"(?:total |scores? )?under (\d+)", "under"),
         (r"concedes? (?:under |at most )?(\d+)", "concedes"))
WHO = ((r"without (.+)", "without"), (r"with (.+)", "plays"), (r"(.+) (?:does not|doesn't|did not|didn't) bat", "notbat"), (r"(.+?) (?:under|below|at most) (\d+)", "fails"),
       (r"(.+?) (?:over |at least )?(\d+) wickets?", "takes"), (r"(.+?) (?:over |at least |scores? )?(\d+)\+?", "scores"))


def condition(text, players):
    """``key:player:number`` for some words, or ``None``."""
    said = " ".join(text.split())
    for pattern, key in PLAIN:
        hit = re.fullmatch(pattern, said, re.I)
        if hit:
            return ":".join([key, *(g for g in hit.groups() if g)])
    from services.stats_hub.facts import slug
    slugs = [(slug(name), key) for key, name in players]
    for pattern, key in WHO:
        hit = re.fullmatch(pattern, said, re.I)
        who = hit and _named(slugs, hit[1])
        if who:
            return ":".join([key, dict(slugs)[who], *hit.groups()[1:]])
    return None


def dependency_card(session, tour, text):
    from handlers.stats_bot import Card
    from services.stats_hub import guru, whatif
    from services.stats_hub.facts import slug
    known = whatif.options(session, tour)
    parts = [p.strip() for p in text.split("|") if p.strip()]
    card = Card("What happens when…", f"/t/{tour.id}/stats/whatif", button="Pick the conditions")
    how = "Name a team, then one or more conditions, like these:\n" + "\n".join(f"/dependency {known['teams'][0]['name'] if known['teams'] else 'Mumbai'} | {x}" for x in ("chasing", "Kohli under 20", "without Bumrah | knockouts"))
    if not parts:
        return card.text(how)
    team = _named([(slug(t["name"]), t["name"]) for t in known["teams"]], parts[0])
    one = next((t for t in known["teams"] if slug(t["name"]) == team), None)
    if one is None:
        return card.text("No team by that name has played here. Teams: " + ", ".join(t["name"] for t in known["teams"]) + ".")
    if len(parts) == 1:
        card.path += f"/{one['id']}"
        return card.text(how)
    asked = [condition(p, one["players"]) for p in parts[1:]]
    if None in asked:
        return card.text(f"“{parts[1 + asked.index(None)][:60]}” isn't a condition I know.").text(how)
    try:
        found = whatif.report(session, tour, one["id"], asked)
    except guru.Wrong as exc:
        return card.text(str(exc))
    card = Card(f"{found['team']}: what happens when", _token(f"/t/{tour.id}/stats/whatif/{one['id']}/" + "/".join(a.replace(":", "_") for a in asked)), button="Every match").text(f"{tour.name}\n" + "\n".join(found["conditions"]))
    _table(card, found["parts"][0])
    if found["parts"][1]["rows"]:
        _table(card, found["parts"][1])
    card.note = " ".join(found["notes"]) or None
    return card


def _build(name):
    if name in REPORTS:
        return lambda session, tour, text: _section_card(session, tour, name, text)
    return dict(stats=stats_card, statsguru=guru_card, matchup=matchup_card, dependency=dependency_card)[name]


def _handler(name):
    async def handler(update, context):
        from handlers import stats_bot as H
        if update.effective_message is None or name in SHARED and not H._meant_for_me(update, context):
            return
        text, held = " ".join(context.args or [])[:200], context.chat_data.get("tournament")

        def build(session):
            tour, rest = H.choose(session, text, held)
            return None if tour is None else (_build(name)(session, tour, rest), ())
        await H._answer(update, context, build)
    return handler


def _same(name, target):
    async def handler(update, context):
        from handlers import stats_bot as H
        if name in SHARED and (update.effective_message is None or not H._meant_for_me(update, context)):
            return
        await H._command(target)(update, context)
    return handler


SAME = dict(teamstats="team", playerstats="player", records="alltime")


def register(application):
    for name, _what in COMMANDS:
        application.add_handler(CommandHandler(name, _same(name, SAME[name]) if name in SAME else _handler(name)))
