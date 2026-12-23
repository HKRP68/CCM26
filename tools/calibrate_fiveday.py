"""Play whole five-day Tests and measure whether they feel like Test cricket.

    python -m tools.calibrate_fiveday                   # every day length
    python -m tools.calibrate_fiveday --days 40 --n 600
    python -m tools.calibrate_fiveday --tempos          # is one tempo always right?
    python -m tools.calibrate_fiveday --plans           # is one plan always right?

Both sides are played by ``services.fiveday_captain`` with real cards from
``data/players.json``, on every ground and pitch.
"""

import argparse
import json
import logging
import random
import statistics as st
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache
from pathlib import Path

PITCHES = ("Hard", "Flat", "Even", "Green", "Dry", "Dusty", "Bouncy")
LEVELS = (74, 90)
_CARDS = Path(__file__).resolve().parent.parent / "data" / "players.json"


def _number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


@lru_cache(maxsize=1)
def _cards():
    out = {}
    for p in json.loads(_CARDS.read_text()):
        out.setdefault(p["Category"].strip().lower(), []).append({
            "name": p["Player Name"].strip(), "category": p["Category"].strip(),
            "rating": _number(p["overall all"]), "bat_rating": _number(p["Batting Rating"]),
            "bowl_rating": _number(p["Bowling Rating"]), "bowl_style": p["Bowling Style"].strip(),
            "bat_hand": p["Batting Style"]})
    return out


def make_xi(rng, base, level):
    """Five batters, a keeper, two all-rounders and three bowlers near ``level``."""
    team = []
    for kind, count in (("batsman", 5), ("wicketkeeper", 1), ("all-rounder", 2), ("bowler", 3)):
        near = sorted(_cards()[kind], key=lambda p: abs(p["rating"] - level) + rng.random() * 4)
        team += near[:count]
    return [dict(p, roster_id=base + i) for i, p in enumerate(team)]


def play(per_day, seed, *, levels=None, fixed=None, trace=False):
    """One match. ``fixed`` pins ``{("bat" | "bowl", team): choice}``. ``trace`` keeps
    what the forecast sees at every spell."""
    logging.disable(logging.CRITICAL)
    from engine.sim import stadium
    from services import (fiveday_captain as C, fiveday_match as T, fiveday_rules as D,
                          fiveday_story as S, mtest_forecast as F, mtest_match as M)
    rng = random.Random(f"{per_day}/{seed}")
    levels = levels or [rng.randint(*LEVELS) for _ in range(2)]
    teams = [M.build_team(i + 1, i + 1, i + 1, f"Team {i}", make_xi(rng, 100 * (i + 1), lv))
             for i, lv in enumerate(levels)]
    ground = rng.choice(stadium.all_stadiums()).name
    state = T.build_state(1, D.key_for(per_day), teams, 1, pitch_type=PITCHES[seed % len(PITCHES)],
                          stadium=ground, rng_seed=seed)
    kinds, spells, points, legs = Counter(), 0, [], []
    while not M.is_completed(state):
        if trace and state["view"] is not None:
            points.append((M.batting_idx(state), F.features(state)))
        if state["view"] is None or C.should_declare(state):
            report = C.step(state)
        else:
            bowlers, plan, new_ball = C.field(state)
            plan = (fixed or {}).get(("bowl", M.bowling_idx(state))) or plan
            tempo = (fixed or {}).get(("bat", M.batting_idx(state))) or C.tempo(state)
            legs += [T.F.stamina(state["view"], rid) for rid in bowlers]
            T.set_field(state, bowlers, plan, new_ball)
            report = T.play_spell(state, tempo, night_watch=C.night_watch(state))
        if report:
            spells += bool(report["overs"])
            kinds.update(e["k"] for e in report["events"])
    bat = [s for i in state["archive"] for s in i["bat_stats"].values()]
    bowl = [s for i in state["archive"] for s in i["bowl_stats"].values()]
    return {
        "kind": state["result"]["kind"], "winner": state["result"]["winner"],
        "gap": levels[0] - levels[1], "follow_on": state["follow_on"],
        "declared": list(state["declared"]), "day": state["clock"]["day"], "spells": spells,
        "lost": state["lost"], "events": dict(kinds), "legs": legs, "points": points,
        "sessions": [s["winner"] for s in state["sessions"]],
        "hundreds": sum(s["runs"] >= 100 for s in bat),
        "fifties": sum(50 <= s["runs"] < 100 for s in bat),
        "fives": sum(s["wickets"] >= 5 for s in bowl),
        "innings": [(i["runs"], i["wickets"], i["balls"], i["all_out"], i["n"]) for i in state["archive"]],
    }


def _play(args):
    per_day, seed, options = args
    return play(per_day, seed, **options)


def run(per_day, n, workers=4, first=0, **options):
    with ProcessPoolExecutor(workers) as pool:
        return list(pool.map(_play, ((per_day, first + s, options) for s in range(n)), chunksize=8))


def _share(rows, test):
    return 100 * sum(map(bool, map(test, rows))) / max(1, len(rows))


def report(per_day, rows):
    kinds = Counter(r["kind"] for r in rows)
    n, decisive = len(rows), [r for r in rows if r["winner"] is not None]
    print(f"\n{per_day} overs a day, {n} matches")
    print("  results      " + "  ".join(f"{k} {100 * v / n:.0f}%" for k, v in kinds.most_common()))
    print(f"  batting 1st  wins {_share(decisive, lambda r: r['winner'] == 0):.0f}% of decided matches")
    better = [r for r in decisive if abs(r["gap"]) >= 5]
    print(f"  better side  wins {_share(better, lambda r: (r['gap'] > 0) == (r['winner'] == 0)):.0f}%"
          f" when 5+ points stronger ({len(better)} matches)")
    for k in range(1, 5):
        inn = [i for r in rows for i in r["innings"] if i[4] == k]
        balls, wickets = sum(i[2] for i in inn), sum(i[1] for i in inn)
        print(f"  innings {k}    {st.mean(i[0] for i in inn):.0f}/{st.mean(i[1] for i in inn):.1f}"
              f" in {balls / 6 / len(inn):.0f} overs, {sum(i[0] for i in inn) / balls * 6:.2f} an over,"
              f" {balls / max(1, wickets):.0f} balls a wicket, all out {_share(inn, lambda i: i[3]):.0f}%")
    chances = sum(r["events"].get("drop", 0) for r in rows)
    print(f"  per match    {st.mean(r['hundreds'] for r in rows):.2f} hundreds,"
          f" {st.mean(r['fifties'] for r in rows):.2f} fifties, {st.mean(r['fives'] for r in rows):.2f} five-fors,"
          f" {chances / n:.1f} drops, {st.mean(r['spells'] for r in rows):.0f} spells")
    print(f"  follow-on    offered {_share(rows, lambda r: r['follow_on'] is not None):.0f}%,"
          f" enforced {_share(rows, lambda r: r['follow_on']):.0f}%; declared"
          f" {_share(rows, lambda r: r['declared']):.0f}% (innings"
          f" {dict(Counter(d for r in rows for d in r['declared']))})")
    legs = sorted(x for r in rows for x in r["legs"])
    print(f"  weather      {_share(rows, lambda r: r['lost']):.0f}% of matches lose play,"
          f" {st.mean(r['lost'] for r in rows) / per_day:.2f} days on average")
    print(f"  legs         bowlers start spells at {legs[len(legs) // 10]:.0f} / {st.median(legs):.0f} /"
          f" {legs[9 * len(legs) // 10]:.0f} stamina (10th, middle, 90th)")
    print(f"  finishes     day " + ", ".join(
        f"{d}: {_share(rows, lambda r: r['day'] == d):.0f}%" for d in range(2, 6)))


def dominance(per_day, n, side, choices):
    """Every fixed choice against the same captains, sides level."""
    print(f"\n{per_day} overs a day: team 0 always picks the same {side} choice")
    for choice in (None, *choices):
        fixed = {(side, 0): choice} if choice else None
        rows = run(per_day, n, levels=[82, 82], fixed=fixed)
        won, lost = _share(rows, lambda r: r["winner"] == 0), _share(rows, lambda r: r["winner"] == 1)
        print(f"  {choice or 'captain':9} won {won:.0f}%  lost {lost:.0f}%  drawn {100 - won - lost:.0f}%")


def main():
    from services import fiveday_rules as D
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--days", type=int, nargs="*", default=[*D.PER_DAY, D.FULL_DAY])
    ap.add_argument("--n", type=int, default=300)
    ap.add_argument("--tempos", action="store_true")
    ap.add_argument("--plans", action="store_true")
    args = ap.parse_args()
    for per_day in args.days:
        if args.tempos:
            dominance(per_day, args.n, "bat", D.TEMPOS)
        elif args.plans:
            dominance(per_day, args.n, "bowl", D.PLANS)
        else:
            report(per_day, run(per_day, args.n))


if __name__ == "__main__":
    main()
