"""Reads an answer's blocks as a board: a title, some context, rows and tiles.

Pure and free of drawing, so what a picture will say can be tested as data.
"""
from dataclasses import dataclass, field
import re

from services.rich_layout import plain

MEDALS = {"🥇": "1", "🥈": "2", "🥉": "3"}
HONOUR = {"🥈": "Runner-up", "🟠": "Orange Cap", "🟣": "Purple Cap"}  # only inside a list of honours
DOTS = {"🟢": "green", "🔴": "red", "🟡": "amber", "🟠": "orange", "⚪": "white", "⚫": "grey"}
EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\u23E9-\u23FF\u2300-\u2328\uFE0F\u200D\u20E3\U000E0020-\U000E007F]")
MAX_ROWS, MAX_TILES = 10, 15


@dataclass
class Row:
    name: str
    rank: str = ""
    sub: str = ""
    values: tuple = ()


@dataclass
class Section:
    kind: str                     # rows | tiles
    title: str = ""
    heads: tuple = ()
    rows: list = field(default_factory=list)   # Row, or (label, value, note)
    more: int = 0
    key: int = 0                  # which value is the one being ranked
    through: int = 0              # a points table's line: how many go through


@dataclass
class Board:
    title: str = ""
    subtitle: str = ""
    context: list = field(default_factory=list)
    match: str = ""               # the last match a points table counts
    sections: list = field(default_factory=list)


def clean(value, dots=False):
    """Text the painter's fonts can draw: medals become places, emoji go."""
    # "👈 your team" is for whoever asked; a picture is kept and shown to others.
    text = re.sub(r"\s*👈(\s*your team\b)?\s*", "", plain(value))
    text = re.sub(r"\s*\(👤\s*([^()]*)\)", r" · \1", text)
    if not dots:
        for sign, words in HONOUR.items():
            text = re.sub(rf"(?<=· ){sign}\s*", words + " ", text)
    for medal, place in MEDALS.items():
        text = text.replace(medal, place)
    text = re.sub(r"🎮(?=\s*\d)", "Matches", text)
    if not dots:
        text = "".join(c for c in text if c not in DOTS)
    kept = EMOJI.sub(lambda m: m[0] if dots and m[0] in DOTS else "", text)
    if plain(value).strip() in ("—", "–"):
        return "—"
    # Where an emoji stood between two facts, a dot keeps them apart.
    text = re.sub(r"\s+(vs?|at)\s+", r" \1 ", kept.replace("\u00a0", " "))
    text = re.sub(r"([:—–])\s+", r"\1 ", re.sub(r"\s+(?=\()", " ", text))
    text = re.sub(r"^(vs?|at)\s+", r"\1 ", text.strip())
    text = re.sub(r"\s{2,}", " · ", text)
    return re.sub(r"\s*·(\s*·)*\s*", " · ", text).strip(" ·\n—–|")


def _figure(text):
    """Short enough, and number enough, to stand in a column of its own."""
    return len(text) <= 12 and (not text or text in "—-" or bool(re.search(r"\d", text)) or len(text) <= 3)


def _rankish(texts):
    return all(re.fullmatch(r"(#|=|M|S|T)?\d{1,4}\.?|=|—|-|R?\d+|", t) for t in texts)


def _split_name(text):
    """``Babar Mehta · Kolkata Kings`` or ``Babar Mehta (Kolkata Kings)``."""
    found = re.fullmatch(r"(.+?)\s*\(([^()]{3,60})\)", text)
    if found and not re.search(r"^\d", found[2]):
        return found[1], found[2]
    name, _dot, sub = text.partition(" · ")
    return name.strip(), sub.strip()


def _table(block):
    grid = [[(clean(c.get("text")), c) for c in row] for row in block.get("cells") or ()]
    grid = [row for row in grid if any(text for text, _c in row)]
    if not grid:
        return None
    title = clean(block.get("caption"))
    if not any(c.get("is_header") for _t, c in grid[0]):
        return _facts(grid, title)
    heads, body = [t for t, _c in grid[0]], [[t for t, _c in row] for row in grid[1:]]
    width = len(heads)
    body = [row + [""] * (width - len(row)) for row in body if row]
    if not body:
        return None
    rank = 0 if width > 1 and _rankish([row[0] for row in body]) else None
    rest = [i for i in range(width) if i != rank]
    columns = [i for i in rest[1:] if all(_figure(row[i]) for row in body)]
    # A short word such as an award's category reads better beside the name.
    notes = [i for i in rest[1:] if i not in columns]
    rows = []
    for row in body:
        name, sub = _split_name(row[rest[0]])
        extra = [row[i] for i in notes if row[i] and row[i] != "—"]
        rows.append(Row(name, row[rank].rstrip(".") if rank is not None else "",
                        " · ".join(filter(None, [sub, *extra])), tuple(row[i] for i in columns)))
    if rank is None and all(re.match(r"\d{1,3}\. ", row.name) for row in rows):
        for row in rows:  # "1. Mumbai Masters"
            row.rank, _dot, row.name = row.name.partition(". ")
    names = [heads[i].upper() for i in columns]
    key = next((names.index(w) for w in ("PTS", "TITLES", "CHANCE") if w in names), 0)
    return Section("rows", title, tuple(names), rows, key=key)


def _facts(grid, title):
    """A table without headings: figures with their labels beside them."""
    facts = []
    for row in grid:
        nodes = [(t, c.get("text")) for t, c in row if t]
        joined = [n for _t, n in nodes if isinstance(n, list) and n and isinstance(n[0], dict)
                  and n[0].get("type") == "bold" and len(plain(n)) > len(plain(n[0])) + 1]
        if len(joined) == len(nodes):
            facts += [(clean(n[0]), clean(n[1:]) or "—", "") for n in joined]
        elif len(nodes) >= 2:
            facts.append((nodes[0][0], nodes[1][0], " · ".join(t for t, _n in nodes[2:])))
        elif nodes:
            return None
    return _figures(facts, title)


def _figures(facts, title=""):
    tidy = []
    for label, value, note in facts:
        if len(value) > 26:
            value, _dot, more = re.sub(r" — ", " · ", value, count=1).partition(" · ")
            note = " · ".join(filter(None, (more, note)))
        tidy.append((label, value, note))
    if len(facts) > 2 and all(len(value) <= 30 and len(label) <= 24 and len(note) <= 44 for label, value, note in tidy):
        return Section("tiles", title, rows=tidy)
    return Section("rows", title, (), [Row(label, sub=" · ".join(filter(None, (value, note)))) if len(value) > 26 else
                                       Row(label, sub=note, values=(value,)) for label, value, note in facts])


def _line(raw):
    """One written line as a row, or ``None`` when it is only a sentence."""
    text = clean(raw)
    if re.match(r"Ranks \d", text):  # the heading of a folded part
        return None
    if not text or text.startswith("/") or len(text) > 170:
        return None
    ranked = re.match(r"^(\d{1,3})[.)]?\s+(?=\D)", text) if any(m in plain(raw) for m in MEDALS) else re.match(r"^(\d{1,3})[.)]\s+", text)
    rank = ranked[1] if ranked else ""
    rest = text[ranked.end():] if ranked else text
    left, dash, right = rest.partition(" — ")
    if not dash:
        left, dash, right = rest.partition(": ")
        if dash and (len(left) > 44 or not right.strip() or right.rstrip().endswith((".", "!", "?")) and " " in right.strip()):
            return None
    if not dash:
        return (rank, *_split_name(rest), "") if rank else None
    name, sub = _split_name(left)
    value, _dot, note = right.partition(" · ")
    if not rank and len(value) > 40:
        return None
    if len(value) > 14:
        note, value = " · ".join(filter(None, (value, note))), ""
    return rank, name, " · ".join(filter(None, (sub, note))), value


def _lines_section(raws, title=""):
    """A run of written lines, when most of it is figures."""
    rows, held, dropped = [], None, 0
    for raw in raws:
        found = _line(raw)
        if found:
            held = Row(found[1], found[0], found[2], (found[3],) if found[3] else ())
            rows.append(held)
        elif held is not None and clean(raw) and re.search(r"\d", clean(raw)) and not clean(raw).startswith("/") and len(clean(raw)) < 130:
            if re.match(r"Ranks \d", clean(raw)):
                continue
            held.sub = " · ".join(filter(None, (held.sub, clean(raw))))
        elif clean(raw):
            dropped += 1
    if len(rows) < 2 or dropped > len(rows) + 2:
        return None
    if sum(bool(r.rank) for r in rows) * 2 < len(rows):
        # Loose medals mark a runner-up, not a ranking.
        for row in rows:
            row.rank = ""
        if rows[0].name == "A" and rows[1].name == "B":
            return _versus(rows, title)
        facts = [(r.name, *((r.values[0], r.sub) if r.values else (r.sub, ""))) for r in rows]
        if len({r.name for r in rows}) == len(rows) and all(len(v) <= 40 for _l, v, _n in facts) and not any(r.values and len(r.sub) > 44 for r in rows):
            return _figures(facts, title)
    return Section("rows", title, (), rows)


def _versus(rows, title):
    """``A: …`` and ``B: …`` lines as two columns, one for each side."""
    side = lambda row: row.values[0] if row.values else row.sub
    heads, out, n = (side(rows[0]), side(rows[1])), [], 2
    while n < len(rows):
        row = rows[n]
        if row.name == "A" and n + 1 < len(rows) and rows[n + 1].name == "B":
            out.append(Row("Highest total", values=(side(row).split(" · ")[0], side(rows[n + 1]).split(" · ")[0])))
            n += 2
            continue
        pair = re.split(r"\s+/\s+|(?<=\d)[–-](?=\d)", side(row).split(" · ")[0])
        if len(pair) == 2:
            out.append(Row(re.sub(r"\s*A / B$", "", row.name), values=tuple(pair)))
        elif pair[0].isdigit():
            out.append(Row(row.name, sub=row.sub if row.values else "", values=(pair[0], pair[0])))  # true of both
        n += 1
    return Section("rows", title, heads, out, key=-1)


def _list(block, title=""):
    raws = []
    for item in block.get("items") or ():
        text = "".join(plain(b.get("text")) for b in item.get("blocks") or ()) or plain(item.get("text"))
        value = item.get("value")
        raws.append(f"{value}. {text}" if value and not re.match(r"^\s*\d+[.)]", text) else text)
    return _lines_section(raws, title)


def _trim(section, table_rows=MAX_ROWS):
    most = table_rows if section and "PTS" in section.heads else MAX_ROWS
    if section and section.kind == "rows" and len(section.rows) > most:
        section.more = len(section.rows) - most
        section.rows = section.rows[:most]
    elif section and section.kind == "tiles":
        section.rows = section.rows[:MAX_TILES]
    return section


def _read(blocks, title="", folded=False):
    """The sections in a run of blocks, and the sentences left over."""
    sections, words, run, heading = [], [], [], title

    def flush():
        nonlocal run, heading
        if run:
            found = _lines_section(run, heading)
            if found:
                sections.append(found)
                heading = ""
            else:
                words.extend((len(sections), raw) for raw in run)
            run = []
    for block in blocks:
        kind = block.get("type")
        if kind == "paragraph":
            run.append(block.get("text"))
            continue
        if len(run) == 1 and (heading or folded) and kind == "table" and len(clean(run[0])) < 60:
            heading, run = " · ".join(filter(None, (heading, clean(run[0])))), []  # what this one table covers
        flush()
        if kind == "heading":
            heading = clean(block.get("text"))
        elif kind in ("table", "list"):
            found = _table(block) if kind == "table" else _list(block, heading)
            if found:
                found.title = found.title or heading
                sections.append(found)
                heading = ""
        elif kind in ("blockquote", "expandable_blockquote") and block.get("blocks"):
            inside, _words = _read(block["blocks"])
            sections.extend(inside)
    flush()
    return sections, words


def read(blocks, table_rows=MAX_ROWS):
    """The board in these blocks, or ``None`` when there is nothing to draw.

    ``table_rows`` is how many teams of a points table are shown.
    """
    trim = lambda section: _trim(section, table_rows)
    blocks = [b for b in blocks if b.get("type") not in ("footer", "buttons", "divider", "footnote")]
    # The first line or two name the card; they are never figures.
    lead = []
    while blocks and blocks[0].get("type") in ("heading", "paragraph") and len(lead) < 2:
        text = clean(blocks[0].get("text"))
        # One of several headings names a section, not the card.
        if lead and blocks[0]["type"] == "heading" and any(b.get("type") == "heading" for b in blocks[1:]):
            break
        found = _line(blocks[0].get("text"))
        if lead and (len(text) > 90 or found and (found[0] or not re.search(r"Top \d+|·", text))):
            break
        blocks = blocks[1:]
        if text:
            lead.append(text)
    if not lead:
        return None
    title, _dash, tail = lead[0].replace(" — ", " · ", 1).partition(" · ")
    board = Board(title, " · ".join(filter(None, [tail, *lead[1:]])))
    sections, words = _read([b for b in blocks if b.get("type") != "details"])
    if re.search(r"\sv\s", board.title):
        for section in sections:  # two people side by side: neither figure outranks the other
            section.key = -1 if len(section.heads) == 2 else section.key
    board.context = [clean(raw, dots=True) for at, raw in words
                     if at == 0 and clean(raw, dots=True) and len(clean(raw)) <= 84 and clean(raw) not in (title, *lead[1:])][:3]
    folded = [b for b in blocks if b.get("type") == "details"]
    if not sections:
        for block in folded[:2]:
            name = clean(block.get("summary"))
            inside, _words = _read(block.get("blocks") or (), folded=True)
            for n, section in enumerate(inside[:3]):
                section.title = " · ".join(filter(None, (name.split(" · ")[0].split(" (")[0], section.title))) if len(folded) > 1 else section.title or name
                sections.append(section)
        folded = []
    for block in folded:
        name = clean(block.get("summary"))
        if re.match(r"(Ranks|More)\b", name) or sum(_cost(trim(s)) for s in sections) > 7:
            continue
        inside, _words = _read(block.get("blocks") or (), folded=True)
        for n, section in enumerate(inside[:2]):
            section.title = section.title or name
            if sum(_cost(s) for s in sections) + _cost(trim(section)) <= 12:
                sections.append(section)
    # A fuller version of the same rows replaces the short one.
    for n, first in reversed(list(enumerate(sections))):
        same = [r.name for r in first.rows] if first.kind == "rows" else None
        if any(s.kind == "rows" and [r.name for r in s.rows] == same and not any(r.values or r.sub for r in first.rows) for s in sections[n + 1:]):
            sections.pop(n)
    board.sections, used = [], 0
    for section in map(trim, sections):
        if board.sections and used + _cost(section) > 17:
            break
        board.sections.append(section)
        used += _cost(section)
    return board if board.sections else None


def across(section):
    """How many tiles stand side by side."""
    n, longest = len(section.rows), max(len(value) for _l, value, _n in section.rows)
    if longest > 14:
        return 2 if longest > 16 or n in (2, 4) else 3
    return n if n <= 5 else 3 if n == 6 else 4 if n in (7, 8, 12) else 5


def _cost(section):
    """Roughly how many rows tall a section is."""
    return 1 + (len(section.rows) if section.kind == "rows" else -(-len(section.rows) // across(section)) * 1.6)
