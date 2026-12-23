"""Play whole Mini Tests and measure whether they behave like Test cricket.

    python -m tools.calibrate_mtest                    # every format
    python -m tools.calibrate_mtest --fmt mini --n 400
    python -m tools.calibrate_mtest --approaches       # is any one pick dominant?
    python -m tools.calibrate_mtest --meters           # does reading the meters pay?

The captains here attack with wickets in hand, declare on a safe lead and shut
up shop when a chase has gone. They are not clever, only plausible, which is
what the match rules have to be fair for.
"""

import argparse
import logging
import random
from collections import Counter
from concurrent.futures import ProcessPoolExecutor

PITCHES = ("Hard", "Flat", "Even", "Green", "Dry", "Dusty", "Bouncy")
STYLES = ("Fast", "Off Spinner", "Medium Pacer", "Leg Spinner", "Fast Medium")
BAT = ("defensive", "rotate", "balanced", "aggressive", "ultra")
BOWL = ("defensive", "balanced", "mixed", "aggressive", "variation")
#: Runs an over a side can expect, used only to decide a declaration.
RATE = {"mini": 9.0, "classic": 8.0, "grand": 7.0}


def make_xi(rng, base, level):
    xi = []
    for i in range(11):
        cat = ("Wicket Keeper" if i == 4 else "Batsman" if i < 5 else
               "All-rounder" if i < 7 else "Bowler")
        bat, bowl = ((level + 2, 30) if i < 5 else (level - 6, level - 5) if i < 7
                     else (45, level + 2))
        xi.append({"roster_id": base + i, "player_id": base + i, "name": f"P{base + i}",
                   "category": cat, "rating": level,
                   "bat_rating": bat + rng.randint(-4, 4), "bowl_rating": bowl + rng.randint(-4, 4),
                   "bat_hand": "Right", "bowl_hand": "Right",
                   "bowl_style": STYLES[i % 5], "country": "India"})
    return xi


def bat_plan(state, rng, *, reads=False):
    from services import mtest_form as F, mtest_match as M, mtest_rules as R
    view = state["view"]
    if view["mtest"]["draw"]:
        return rng.choice(("defensive", "defensive", "rotate"))
    left, hand = R.overs_left(view), view["wicket_limit"] - view["total_wickets"]
    if state["innings_no"] == R.INNINGS:
        need = (M.target(state) - view["total_runs"]) / max(1, left)
        mood = (need - 8) / 4 + (hand - 3) * 0.15
    else:
        # Spend the wickets over the overs: many in hand, little time, swing.
        mood = hand / max(1.0, left) * (1.0 if state["fmt"] == "mini" else 1.8) - 1.0
    mood += rng.uniform(-0.8, 0.8)
    if reads:
        # Play yourself in, then cash in.
        pair = [F.confidence(view, view["batting_order"][view[k]]["roster_id"])
                for k in ("striker_idx", "non_striker_idx")]
        mood += (sum(pair) / 2 - 45) / 30
    return ("defensive" if mood < -1.3 else "rotate" if mood < -0.3 else
            "balanced" if mood < 0.6 else "aggressive" if mood < 1.7 else "ultra")


def pick_bowler(state, rng, *, reads=False):
    from services import cipl_match as cm, mtest_form as F
    view = state["view"]
    five = cm.eligible_bowlers(view)[:5]
    if not reads:
        return rng.choice(five)
    return max(five, key=lambda p: min(60, F.stamina(view, p["roster_id"]))
               + 0.4 * F.rhythm(view, p["roster_id"]) + rng.random())


def bowl_plan(state, rng):
    view = state["view"]
    if view["mtest"]["draw"]:
        return "aggressive" if rng.random() < 0.75 else "mixed"
    return rng.choices(BOWL, weights=(1, 2, 2.5, 2.5, 2))[0]


def decide(state, rng):
    """Declarations, the draw and the new ball. True when the innings closed."""
    from services import mtest_match as M, mtest_rules as R
    view = state["view"]
    if M.can_play_for_draw(state):
        left = R.overs_left(view)
        need = (M.target(state) - view["total_runs"]) / left
        hand = view["wicket_limit"] - view["total_wickets"]
        if need > {"mini": 13.0, "classic": 11.0, "grand": 9.5}[state["fmt"]] + hand * 0.4:
            M.play_for_draw(state)
    elif state["innings_no"] == 3 and M.can_declare(state):
        final = R.match_overs(state["fmt"]) - M.match_overs_bowled(state)
        if M.lead(state) > RATE[state["fmt"]] * final * 1.25:
            M.declare(state)
            return True
    if state["view"] and M.can_take_new_ball(state):
        M.take_new_ball(state)
    return False


def play(fmt, seed, *, fixed=None, reader=None, trace=False):
    """One match. ``fixed`` pins ``{(side, team): approach}`` for the dominance
    test. ``reader`` is the team whose captain goes by the form meters: ``(team,
    "bat" | "bowl" | "both")``."""
    logging.disable(logging.CRITICAL)
    from services import mtest_match as M, mtest_rules as R
    rng = random.Random(f"{fmt}/{seed}")
    levels = [rng.randint(76, 90) for _ in range(2)] if not (fixed or reader) else [83, 83]
    pitch = PITCHES[seed % len(PITCHES)]
    teams = [M.build_team(i + 1, i + 1, i + 1, f"Team {i}", make_xi(rng, 100 * i + 1, lv))
             for i, lv in enumerate(levels)]
    state = M.build_state(1, fmt, teams, 1, pitch_type=pitch, rng_seed=seed)
    points = []
    while not M.is_completed(state):
        if state["next_action"] == M.A_FOLLOW_ON:
            M.choose_follow_on(state, rng.random() < 0.7)
            continue
        if state["view"] is None:
            M.start_innings(state)
        if decide(state, rng):
            continue
        if trace:
            points.append((M.batting_idx(state), snapshot(state)))
        view = state["view"]
        reads = {side: bool(reader) and reader[0] == idx and reader[1] in (side, "both")
                 for side, idx in (("bat", M.batting_idx(state)), ("bowl", M.bowling_idx(state)))}
        bowler = pick_bowler(state, rng, reads=reads["bowl"])
        bat = (fixed or {}).get(("bat", M.batting_idx(state))) or bat_plan(
            state, rng, reads=reads["bat"])
        if view["mtest"]["draw"] and bat not in R.DRAW_APPROACHES:
            bat = "defensive"
        bowl = (fixed or {}).get(("bowl", M.bowling_idx(state))) or bowl_plan(state, rng)
        M.play_over(state, bowler, bat, bowl)
    return {
        "kind": state["result"]["kind"], "winner": state["result"]["winner"],
        "gap": levels[0] - levels[1],
        "follow_on": state["follow_on"], "declared": len(state["declared"]),
        "draw_called": state["draw_called"] is not None,
        "overs": state["overs_used"], "points": points,
        "innings": [(i["runs"], i["wickets"], i["all_out"]) for i in state["archive"]],
        "runs": [s["runs"] for i in state["archive"] for s in i["bat_stats"].values() if s["balls"]],
        "wkts": [s["wickets"] for i in state["archive"] for s in i["bowl_stats"].values() if s["balls"]],
    }


def snapshot(state):
    from services import mtest_forecast
    return mtest_forecast.features(state)


def _play(args):
    fmt, seed, kw = args
    return play(fmt, seed, **kw)


def run(jobs, workers):
    with ProcessPoolExecutor(workers) as pool:
        return list(pool.map(_play, jobs, chunksize=8))


def report(fmt, games):
    from services import mtest_rules as R
    n = len(games)
    kinds = Counter(g["kind"] for g in games)
    decisive = [g for g in games if g["winner"] is not None]
    first = sum(g["winner"] == 0 for g in decisive) / max(1, len(decisive))
    called = [g for g in games if g["draw_called"]]
    saved = sum(g["kind"] == "drawn" for g in called) / max(1, len(called))
    scores = [i for g in games for i in g["innings"]]
    runs, wkts = [r for g in games for r in g["runs"]], [w for g in games for w in g["wkts"]]
    f = R.spec(fmt)
    better = [g for g in decisive if abs(g["gap"]) >= 5]
    print(f"\n{f['label']} · {n} matches")
    print("  results   " + "  ".join(f"{k} {v / n:.0%}" for k, v in kinds.most_common()))
    print(f"  first-batting side wins {first:.1%} of decisive matches")
    print(f"  stronger side wins      {sum((g['winner'] == 0) == (g['gap'] > 0) for g in better) / max(1, len(better)):.0%}"
          " when 5+ rating points better")
    print(f"  follow-on available     {sum(g['follow_on'] is not None for g in games) / n:.1%}")
    print(f"  declared                {sum(g['declared'] > 0 for g in games) / n:.1%}")
    print(f"  draw called             {len(called) / n:.1%}, saved {saved:.0%}")
    print(f"  all out                 {sum(s[2] for s in scores) / len(scores):.0%} of innings")
    for k in range(4):
        part = [g["innings"][k] for g in games if len(g["innings"]) > k]
        print(f"    innings {k + 1}: {sum(p[0] for p in part) / len(part):.0f}"
              f"/{sum(p[1] for p in part) / len(part):.1f}")
    print(f"  overs used              {sum(g['overs'] for g in games) / n:.1f} of {R.match_overs(fmt)}")
    print(f"  honours per match       {sum(r >= f['honour_runs'] for r in runs) / n:.2f} batting, "
          f"{sum(w >= f['honour_wickets'] for w in wkts) / n:.2f} bowling")


def approaches(fmt, n, workers):
    """Win share of each approach held all match against a sensible captain."""
    print(f"\n{fmt}: win share (draw = half) for an approach held all match")
    for side, keys in (("bat", BAT), ("bowl", BOWL)):
        for key in keys:
            games = run([(fmt, s, {"fixed": {(side, s % 2): key}}) for s in range(n)], workers)
            print(f"  {side:4} {key:10} {share(games):.0%}")


def share(games):
    """Share of the points taken by the side under test, team ``seed % 2``."""
    return sum(1.0 if g["winner"] == s % 2 else 0.5 if g["winner"] is None else 0
               for s, g in enumerate(games)) / len(games)


def meters(fmt, n, workers):
    """Win share of a captain who reads the form meters against one who doesn't."""
    print(f"\n{fmt}: win share (draw = half) for a captain who reads the meters")
    for side in ("bat", "bowl", "both"):
        print(f"  {side:5} {share(run([(fmt, s, {'reader': (s % 2, side)}) for s in range(n)], workers)):.0%}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fmt", choices=("mini", "classic", "grand"))
    ap.add_argument("--n", type=int, default=300)
    ap.add_argument("--start", type=int, default=0)
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--approaches", action="store_true")
    ap.add_argument("--meters", action="store_true")
    a = ap.parse_args()
    for fmt in [a.fmt] if a.fmt else ("mini", "classic", "grand"):
        if a.approaches:
            approaches(fmt, a.n, a.workers)
        elif a.meters:
            meters(fmt, a.n, a.workers)
        else:
            report(fmt, run([(fmt, a.start + s, {}) for s in range(a.n)], a.workers))


if __name__ == "__main__":
    main()
