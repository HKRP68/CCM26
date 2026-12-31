"""How a captain plays, counted over by over, and a side that plays the same way.

``habits`` is ``{"bat": {phase: {approach: overs}}, "bowl": {phase: {plan: overs}},
"hand": {phase: {bowler: overs}}}``. Only plans and bowlers the captain tapped count,
never the coach's. When their champion XI plays without them, each of its choices is one of
theirs as often as enough is known, and otherwise the choice of the bot captain.

Nothing here touches a rating: it only picks between moves everybody has.
"""
from engine import match_random as random
from engine.approach_modifiers import BATTING_APPROACHES, BOWLING_APPROACHES
from services import cipl_match as cm

PHASES = {"powerplay": "Powerplay", "middle": "Middle overs", "death": "Death overs"}
LADDER = ("defensive", "rotate", "balanced", "aggressive", "ultra")
#: How often a side does what its captain would, once that is well known. The same bowling
#: plan again and again is read by anybody: at .8 a level challenger won 81%, at .4 51%.
TRUST = {"bat": .75, "bowl": .4, "hand": .6}
PRIOR = 6                               # the overs that make it half of that
KEEP, NAMES = 120, 14                   # overs a phase; older ones fade
KNOWN = 12                              # overs before we say how somebody plays
_LENT = ("daily", "moment")
_WORDS = {"bat": {k: f"{e} {t}" for k, e, t in BATTING_APPROACHES},
          "bowl": {k: f"{e} {t}" for k, e, t in BOWLING_APPROACHES}}


def _add(book, what, phase, key, n=1):
    line = book.setdefault(what, {}).setdefault(phase, {})
    line[key] = line.get(key, 0) + n


def note(g, s, asked, pick):
    """Write down one over of a match in progress, before it is bowled."""
    if g["super"]:
        return
    book, phase = g.setdefault("mine", {}), cm.approach_phase(s)
    if pick:
        _add(book, asked, phase, pick)
    if asked == "bowl" and g.get("chose") and not g.get("lent") and g["kind"] not in _LENT:
        _add(book, "hand", phase, s["current_bowler"]["name"])


def learn(p, g):
    """Add a finished match to the captain's habits."""
    book = p.setdefault("habits", {})
    for what, phases in (g.get("mine") or {}).items():
        for phase, line in phases.items():
            for key, n in line.items():
                _add(book, what, phase, key, n)
            kept = book[what][phase]
            if sum(kept.values()) > KEEP:
                kept = {k: round(n * .6, 1) for k, n in kept.items() if n > 1}
            book[what][phase] = dict(sorted(kept.items(), key=lambda kv: -kv[1])[:NAMES])


def _draw(line):
    return random.choices(list(line), list(line.values()))[0]


def _follow(what, line):
    """Whether this choice is the captain's own way, by how much of it is known."""
    n = sum(line.values())
    return n > 0 and random.random() < TRUST[what] * n / (n + PRIOR)


def plan(habits, what, s, answer):
    """The champion side's plan for this over. ``answer`` is what the bot captain would do."""
    line = ((habits or {}).get(what) or {}).get(cm.approach_phase(s)) or {}
    line = {k: n for k, n in line.items() if k in _WORDS[what]}
    if not _follow(what, line):
        return answer
    mine = _draw(line)
    if what == "bat" and s.get("target"):
        # No captain blocks when twelve an over are needed, or slogs for the last few.
        left = cm.total_balls(s) - cm.balls_bowled(s)
        rate = 6 * (s["target"] - s["total_runs"]) / max(1, left)
        if (rate > 11 and LADDER.index(mine) < 3) or (rate < 5 and mine == "ultra"):
            return answer
    return mine


def bowler(habits, s, answer):
    """Who bowls next: the captain's favourite for this phase, when the overs still work out."""
    line = ((habits or {}).get("hand") or {}).get(cm.approach_phase(s)) or {}
    options = {p["name"]: p for p in cm.eligible_bowlers(s) if p["category"] in ("Bowler", "All-rounder")}
    line = {name: n for name, n in line.items() if name in options}
    if len(options) < 2 or not _follow("hand", line):
        return answer
    pick = options[_draw(line)]
    # Nobody bowls two in a row, so what is left has to fit into the overs to come.
    rest = s["overs"] - s["current_over"]
    room = sum(min(cm.overs_left(s, p) - (p is pick), rest // 2 if p is pick else (rest + 1) // 2)
               for p in s["bowl_xi"] if p["category"] in ("Bowler", "All-rounder"))
    return pick if room >= rest else answer


def overs(habits):
    return round(sum(n for what in ("bat", "bowl") for line in ((habits or {}).get(what) or {}).values()
                     for n in line.values()))


def persona(habits):
    """The bot captain nearest to them, for the choices nobody knows yet."""
    count = {}
    for line in ((habits or {}).get("bat") or {}).values():
        for key, n in line.items():
            if key in LADDER:
                count[LADDER.index(key)] = count.get(LADDER.index(key), 0) + n
    n = sum(count.values())
    if n < KNOWN:
        return "tactician"
    mean = sum(k * v for k, v in count.items()) / n
    wide = sum(v * (k - mean) ** 2 for k, v in count.items()) / n
    return "aggressor" if mean >= 2.7 else "grinder" if mean <= 1.4 else "maverick" if wide > 1.8 else "tactician"


def describe(habits):
    """``[(phase, how they bat, how they bowl, who bowls)]``, or nothing while little is known."""
    if overs(habits) < KNOWN:
        return []
    out = []
    for phase, title in PHASES.items():
        cells = []
        for what in ("bat", "bowl"):
            line = (habits.get(what) or {}).get(phase) or {}
            best = max(line, key=line.get, default=None)
            cells.append(f"{_WORDS[what][best]} {100 * line[best] / sum(line.values()):.0f}%"
                         if best in _WORDS[what] else "–")
        line = (habits.get("hand") or {}).get(phase) or {}
        cells.append(", ".join(n.split()[-1] for n in sorted(line, key=line.get, reverse=True)[:2]) or "–")
        out.append((title, *cells))
    return out
