"""What a World Tour match earns. The one place with the numbers, and no database.

``progress`` is one captain's tour as JSON:

``won``    {fmt: {level: sides beaten in a row}}, which is what opens the next side
``stars``  {stage id: [won, second goal, third goal]}, each kept from any win
``paid``   once-only rewards already given (a set, as a list)
``repeat`` {"day": IST date, "n": paid repeats that day}
``owed``   packs still to be handed over (a pack name, and why)
``book``   {fmt: totals}, for My tour
"""
from services.world_tour import teams as T

#: First win over the side on step n (n counts from 0): base + n * step.
FIRST = {"t20": (3000, 500), "odi": (6000, 1000), "test": (8000, 1500)}
REPEAT = {"t20": 1500, "odi": 2500, "test": 3500}
REPEATS_A_DAY = 3
STAR = {"t20": 1000, "odi": 1500, "test": 2000}
TROPHY_GEMS, ALL_STARS_GEMS = 20, 50
HALFWAY_PACK, TROPHY_PACK = "Bronze Pack", "Silver Pack"
DEFENCE_PACK, CROWN_PACK = "Bronze Pack", "Star Pack"
DAILY_PLAY, DAILY_WIN = 500, 2000


def blank():
    return {"won": {}, "stars": {}, "paid": [], "repeat": {}, "owed": [], "book": {}}


def beaten(progress, fmt, level=0):
    return progress["won"].get(fmt, {}).get(str(level), 0)


def level_open(progress, fmt, level):
    return level == 0 or (level <= T.MAX_LEVEL
                          and beaten(progress, fmt, level - 1) >= len(T.ladder(fmt)))


def stage_open(progress, stage, level):
    return (level_open(progress, stage.fmt, level)
            and beaten(progress, stage.fmt, level) >= T.ladder(stage.fmt).index(stage))


def top_level(progress, fmt):
    """The highest level this captain may play."""
    return max(n for n in range(T.MAX_LEVEL + 1) if level_open(progress, fmt, n))


def stars_of(progress, stage_id):
    return progress["stars"].get(stage_id, [False, False, False])


def star_count(progress, fmt=None):
    return sum(sum(got) for sid, got in progress["stars"].items()
               if fmt is None or T.BY_ID[sid].fmt == fmt)


def titles(progress):
    return sum(beaten(progress, fmt, level) >= len(T.ladder(fmt))
               for fmt in T.FORMATS for level in range(T.MAX_LEVEL + 1))


def first_win(stage, level):
    base, step = FIRST[stage.fmt]
    coins = base + step * T.ladder(stage.fmt).index(stage)
    return coins if level == 0 else coins // 2


def settle(progress, stage, level, outcome, stars, today):
    """Write a finished match into ``progress``. Returns ``{coins, gems, lines, new_stars}``.

    ``lines`` is ``[(what for, what)]`` for the result card. Packs go on ``owed``.
    """
    out = dict(coins=0, gems=0, lines=[], new_stars=0, title=False, crown=False)
    if outcome == "lost":
        return out

    def give(why, coins=0, gems=0, pack=None):
        out["coins"] += coins
        out["gems"] += gems
        parts = [f"{coins:,} coins"] * bool(coins) + [f"{gems} gems"] * bool(gems)
        if pack:
            progress["owed"].append([pack, why])
            parts.append(pack)
        out["lines"].append((why, " + ".join(parts)))

    def repeat(why):
        if progress["repeat"].get("day") != today:
            progress["repeat"] = {"day": today, "n": 0}
        if progress["repeat"]["n"] < REPEATS_A_DAY:
            progress["repeat"]["n"] += 1
            give(f"{why} ({progress['repeat']['n']} of {REPEATS_A_DAY} today)",
                 REPEAT[stage.fmt])

    if outcome == "drawn":
        repeat("Draw")
        return out

    fmt, side = stage.fmt, T.ladder(stage.fmt)
    step, before = side.index(stage), beaten(progress, stage.fmt, level)
    if before == step:
        progress["won"].setdefault(fmt, {})[str(level)] = step + 1
        give("First win", first_win(stage, level))
        if level == 0 and step + 1 == len(side) // 2:
            give("Halfway", pack=HALFWAY_PACK)
        if step + 1 == len(side):
            out["title"] = True
            if level == 0:
                give(T.FORMATS[fmt]["cup"], gems=TROPHY_GEMS, pack=TROPHY_PACK)
            else:
                give(f"Title defence {level}", pack=DEFENCE_PACK)
            if level == 0 and all(beaten(progress, f) >= len(T.ladder(f)) for f in T.FORMATS):
                out["crown"] = True
                give("Triple Crown", pack=CROWN_PACK)
    else:
        repeat("Win")

    had = stars_of(progress, stage.id)
    now = [a or b for a, b in zip(had, stars)]
    out["new_stars"] = sum(now) - sum(had)
    progress["stars"][stage.id] = now
    if out["new_stars"]:
        n = out["new_stars"]
        give(f"{n} new star{'s' if n > 1 else ''}", n * STAR[fmt])
        key = f"stars-{fmt}"
        if star_count(progress, fmt) == 3 * len(side) and key not in progress["paid"]:
            progress["paid"].append(key)
            give(f"Every {T.FORMATS[fmt]['short']} star", gems=ALL_STARS_GEMS)
    return out


_NAMES = 60


def keep_book(progress, fmt, outcome, facts):
    """Career totals for My tour. The players of your own XI are kept by name."""
    b = progress["book"].setdefault(fmt, dict(played=0, won=0, drawn=0, runs=0, wickets=0,
                                              sixes=0, fifties=0, hundreds=0, players={}))
    b["played"] += 1
    b["won"] += outcome == "won"
    b["drawn"] += outcome == "drawn"
    b["runs"] += facts["mine"]
    b["sixes"] += facts["sixes"]
    b["wickets"] += sum(w["wickets"] for w in facts["bowl"])
    for bat in facts["bat"]:
        b["hundreds"] += bat["best"] >= 100
        b["fifties"] += 50 <= bat["best"] < 100
        b["players"].setdefault(bat["name"], [0, 0])[0] += bat["runs"]
    for bowl in facts["bowl"]:
        b["players"].setdefault(bowl["name"], [0, 0])[1] += bowl["wickets"]
    if len(b["players"]) > _NAMES:
        best = sorted(b["players"].items(), key=lambda kv: -(kv[1][0] + 25 * kv[1][1]))
        b["players"] = dict(best[:_NAMES])
