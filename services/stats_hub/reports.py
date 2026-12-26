"""The named statistics: a list of questions, each answered from ``facts``.

Most are a saved Statsguru question (``asked``), so a figure has one
calculation wherever it is shown. The rest are written out as functions
(``told``) in ``reports_play``, ``reports_teams``, ``reports_people`` and
``reports_awards``.

A report is ``dict(key, section, title, how, parts, notes)``. A part is a
table, a heat map, a scatter plot or a line chart; a cell is a plain value or
``dict(v=shown, p=player | team=id | m=fixture, t=tournament)`` to open.
Nothing here writes, and nothing is written about a match that wasn't recorded.
"""
from collections import OrderedDict, defaultdict

from services.stats_hub import facts as F, guru as G
from services.stats_hub.book import num, rate
from services.stats_hub.chances import CLOSE

SECTIONS = OrderedDict([
    ("batting", "Batting"), ("bowling", "Bowling"), ("fielding", "Fielding"), ("teams", "Teams"), ("selection", "Selection and toss"),
    ("managers", "Managers"), ("money", "Auction and draft"), ("rating", "Player ratings"), ("impact", "Impact Players"),
    ("gender", "Men and women"), ("injuries", "Injuries and workload"), ("fairplay", "Fair play"), ("race", "Qualification race"),
    ("clutch", "Pressure and clutch"), ("awards", "Awards"), ("rivals", "Head to head"), ("hall", "Hall of Fame")])
ROWS = 15
ESTIMATE = "Win chances are this page's own estimate from the pitch, balls and wickets left. They are not a recorded statistic."
CATALOGUE = OrderedDict()


class Ctx:
    """What a report reads: the matches the page's own filters leave."""

    def __init__(self, session, tour, span="this", stage="", team=None):
        self.session, self.tour, self.span, self.stage, self.team = session, tour, span, stage, team
        self.tours = G.seasons_of(session, tour, span)
        self.many = len(self.tours) > 1
        self.data = [F.read(session, t) for t in self.tours]
        # Every season has its own row for a franchise, so it is followed by name.
        self.squad = next((d.book.teams[team]["name"] for d in self.data if team in d.book.teams), "") if team is not None else None
        self.squads = {i for d in self.data for i, t in d.book.teams.items() if self.squad and F.norm(t["name"]) == F.norm(self.squad)}
        self.sides = [s for d in self.data for s in d.sides if self._keeps(s)]
        self.lines = [l for s in self.sides for l in s.lines]
        self.finished = sum(d.total for d in self.data)

    def _keeps(self, side):
        late = F.KNOCKOUT(side.match.stage)
        return ((not self.stage or late == (self.stage == "knockouts")) and (self.team is None or side.team["id"] in self.squads))

    @property
    def whole(self):
        """The same matches for every team: what one team is measured against."""
        if self.team is None:
            return self
        kept = getattr(self, "_whole", None)
        if kept is None:
            kept = self._whole = type(self)(self.session, self.tour, self.span, self.stage)
        return kept

    def mine(self, name):
        """Whether a team's name is the chosen one; every name is when none is chosen."""
        return self.team is None or F.norm(name) == F.norm(self.squad)

    @property
    def balls(self):
        return (b for s in self.sides for b in s.balls)

    @property
    def bowled(self):
        """Deliveries sent down by the chosen side (all of them without a team)."""
        return (b for s in self.sides for b in s.against)

    def who(self, line):
        return F.norm(line.name) if self.many else line.key

    def ordered(self, sides=None):
        return sorted(self.sides if sides is None else sides, key=lambda s: (s.match.date or "", s.match.id))

    def ask(self, **given):
        """One Statsguru question, asked inside the page's filters."""
        given = {k: str(v) for k, v in given.items()}
        if self.many:
            given["span"] = "all"
        stage = {"": None, "knockouts": "knockouts"}.get(self.stage, "leaguestage")
        clash = stage and given.get("stage", stage) != stage
        if stage and not clash:
            given["stage"] = stage
        if self.team is not None and "team" not in given and self.squad:
            given["team"] = F.slug(self.squad)
        question = G.parse(given)
        if clash:  # knockout figures inside the league stage: there are none
            question["want"]["stage"] = set()
        return given, G.ask(self.session, self.tour, question)


# ── Cells and parts ──────────────────────────────────────────────────

def player(line):
    return dict(v=line.name, p=line.key, t=line.side.book.id)


def team(side):
    return dict(v=side.team["name"], team=side.team["id"], t=side.book.id)


def manager(side):
    """The person who played this side; their page is found by the name shown."""
    return dict(v=side.manager, u=F.slug(side.manager), t=side.book.id) if side.manager else None


def rival(side):
    return dict(v=side.opp["name"], team=side.opp["id"], t=side.book.id)


def game(side):
    m = side.match
    label = f"M{m.no}" if m.no else "Match"
    return dict(v=label, m=m.id, t=side.book.id, g=m.match_id)


def score(side):
    return None if side.r is None else f"{side.r}/{side.w}" if num(side.w) < 10 else f"{side.r}"


RES = dict(W="Won", L="Lost", T="Tied")


def table(title, columns, rows, note="", **more):
    rows = [list(r) for r in rows]
    return dict(type="table", title=title, columns=columns, rows=rows, note=note, **more)


def heat(title, x, y, cells, note="", unit="", low=False):
    return dict(type="heat", title=title, x=list(x), y=list(y), cells=cells, note=note, unit=unit, low=low)


def scatter(title, x, y, points, note=""):
    return dict(type="scatter", title=title, x=x, y=y, points=points, note=note)


def lines(title, x, series, note="", unit=""):
    return dict(type="line", title=title, x=list(x), series=series, note=note, unit=unit)


def top(rows, key, *, down=True, most=ROWS):
    return sorted(rows, key=key, reverse=down)[:most]


def pct(value):
    return None if value is None else f"{100 * value:.0f}%" if 0.01 <= value <= 0.99 or value in (0, 1) else f"{100 * value:.1f}%"


def mean(values):
    values = [v for v in values if v is not None]
    return sum(values) / len(values) if values else None


# ── The list ─────────────────────────────────────────────────────────

def told(section, key, title, how):
    """Register a function that returns a report's parts."""
    def add(fn):
        CATALOGUE[key] = dict(key=key, section=section, title=title, how=how, fn=fn)
        return fn
    return add


def asked(section, key, title, how, *questions):
    """Register saved Statsguru questions: ``(heading, dict(question))``."""
    CATALOGUE[key] = dict(key=key, section=section, title=title, how=how,
                          fn=lambda c: [answered(c, heading, question) for heading, question in questions])


def answered(c, heading, question):
    question = dict(question)
    rows, note = question.pop("rows", ROWS), question.pop("note", "")
    given, found = c.ask(**question)
    single = found["single"]
    per = bool(question.get("per"))
    columns = [label for _k, label in found["by"]] + [label for _k, label in found["columns"]] + (["Match", "Against", "Result"] if single else [])
    out = []
    for row in found["all"][:240 if per else rows]:
        cells = [dict(v=n, **link) if link else n for n, link in zip(row["names"], row["links"])]
        cells += [row["value"].get(k) for k, _l in found["columns"]]
        if single:
            m = row["match"]
            cells += [dict(v=f"M{m['no']}" if m["no"] else "Match", m=m["id"], t=m["t"], g=m["game"]), m["against"], RES.get(m["res"])]
        out.append(cells)
    sort = columns.index(found["sorted_by"], len(found["by"])) if found["sorted_by"] in columns[len(found["by"]):] else None
    return table(heading, columns, out, " ".join(x for x in (note, *G.notes(found)) if x), ask=given, total=found["total"], sort=sort)


def _load():
    # Each module fills CATALOGUE as it is imported; the order is the menu's.
    from services.stats_hub import reports_play, reports_teams, reports_people, reports_awards  # noqa: F401


def catalogue():
    _load()
    held = defaultdict(list)
    for item in CATALOGUE.values():
        held[item["section"]].append(dict(key=item["key"], title=item["title"], how=item["how"]))
    return [dict(key=key, title=title, reports=held[key]) for key, title in SECTIONS.items() if held[key]]


def run(session, tour, key, *, span="this", stage="", team=None):
    """One report, or ``None`` when there is no such report."""
    _load()
    item = CATALOGUE.get(key)
    if item is None:
        return None
    if stage not in ("", "league", "knockouts") or span not in ("this", "all"):
        raise G.Wrong("Choose one of the filters on the page.")
    c = Ctx(session, tour, span, stage, team)
    parts = [p for p in item["fn"](c) if p]
    used = len({(s.book.id, s.match.id) for s in c.sides})
    notes = []
    if used < c.finished and not stage and team is None:
        notes.append(f"{c.finished - used} of {c.finished} finished matches had no result, no scorecard or a game counted twice, so they are left out.")
    return dict(key=key, section=item["section"], section_title=SECTIONS[item["section"]], title=item["title"], how=item["how"], parts=parts, notes=notes,
                matches=used, seasons=[t.name for t in c.tours], span=span, stage=stage, team=team)


def rows_of(report):
    """A report's tables as CSV rows."""
    plain = lambda cell: cell.get("v") if isinstance(cell, dict) else cell
    out = [[report["title"]], [report["how"]]]
    for part in report["parts"]:
        if part["type"] == "table":
            games = {i for row in part["rows"] for i, cell in enumerate(row) if isinstance(cell, dict) and "m" in cell}
            out += [[], [part["title"]], [x for i, name in enumerate(part["columns"]) for x in ([name, "Game ID"] if i in games else [name])]]
            out += [[x for i, cell in enumerate(row) for x in ([plain(cell), cell.get("g") if isinstance(cell, dict) else None] if i in games else [plain(cell)])]
                    for row in part["rows"]]
        elif part["type"] == "heat":
            out += [[], [part["title"]], ["", *part["x"]], *([name, *row] for name, row in zip(part["y"], part["cells"]))]
        elif part["type"] == "scatter":
            out += [[], [part["title"]], ["Name", part["x"], part["y"]], *([p["name"], p["x"], p["y"]] for p in part["points"])]
        elif part["type"] == "line":
            out += [[], [part["title"]], ["", *part["x"]], *([s["name"], *s["values"]] for s in part["series"])]
    return out


def csv_bytes(rows):
    """CSV that a spreadsheet opens as text, never as a formula."""
    import csv
    import io
    out = io.StringIO()
    safe = lambda v: "" if v is None else "'" + v if isinstance(v, str) and v.lstrip()[:1] in ("=", "+", "-", "@") else v
    csv.writer(out).writerows([safe(v) for v in row] for row in rows)
    return b"\xef\xbb\xbf" + out.getvalue().encode("utf-8")
