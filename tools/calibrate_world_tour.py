"""How hard is each stop of the World Tour?

    python -m tools.calibrate_world_tour                      # every stage, coach v them
    python -m tools.calibrate_world_tour --fmt odi --own 85 --n 60
    python -m tools.calibrate_world_tour --daily --n 200
    python -m tools.calibrate_world_tour --moments --n 200    # or --boss --own 88
    python -m tools.calibrate_world_tour --throne --own 88    # a champion XI of the same strength, or --heritage

Plays whole matches through ``services.world_tour.game``, the code the buttons
use, with the coach making every decision for an XI rated ``--own``. Prints how
often that XI wins, the average scores and how often each star is earned.
"""
import argparse
from concurrent.futures import ProcessPoolExecutor
import json
import random

from services.world_tour import boss, daily, game as G, habits, heritage, moments, teams as T


def own_xi(rating):
    """A plain club XI: no traits, six who bat and five who bowl."""
    side = T.Stage("own", "t20", "Club XI", "CLB", rating, "Even", "", "tactician", "normal", "",
                   (), T._side("""
                   Opener A; b; 80; 30; M;
                   Opener B*; b; 80; 30; O;
                   Number Three; b; 82; 30; M;
                   Number Four; b; 80; 30; O;
                   The Keeper; w; 78; 20; M;
                   All-rounder A; a; 78; 78; F;
                   All-rounder B*; a; 74; 76; -S;
                   Quick A; l; 48; 82; F;
                   Quick B; l; 45; 80; -F;
                   Spinner A; l; 45; 80; L;
                   Quick C; l; 40; 80; M;"""))
    return T.build_xi(side, base_id=1)


def _always(bat, bowl):
    return {what: {phase: {key: 40} for phase in habits.PHASES} for what, key in (("bat", bat), ("bowl", bowl))}


STYLES = {"unknown": {}, "attack": _always("aggressive", "aggressive"), "all out": _always("ultra", "variation"),
          "careful": _always("rotate", "defensive"), "balanced": _always("balanced", "mixed")}


def play(job):
    kind, key, level, own, seed = job
    rng = random.Random(seed)
    random.seed(seed)
    if kind == "daily":
        g = G.new_chase(daily.CHASES[key], f"cal-{seed}")
    elif kind == "moment":
        g = G.new_moment(moments.BY_ID[key], rng)
    elif kind == "boss":
        foe = boss.BOSSES[key]
        g = G.new_short("boss", "Club XI", own_xi(own), foe, T.build_xi(foe), boss.OVERS, f"cal-{key}")
    elif kind == "throne":              # two level sides, the champion with a style of its own
        from dataclasses import replace
        foe = replace(boss.BOSSES[4], name="Champion XI", persona=habits.persona(STYLES[key]))
        theirs = [dict(p, roster_id=900_000 + i) for i, p in enumerate(own_xi(level))]
        g = G.new_short("throne", "Club XI", own_xi(own), foe, theirs, 10, f"cal-{seed}")
        g.update(habits=STYLES[key], owner=0)
    else:
        stage = T.BY_ID.get(key) or heritage.BY_ID[key].stage
        g = G.new_match(stage, level, "Club XI", own_xi(own), rng)
    size = 0
    while G.turn(g) != "done":
        asked = G.turn(g)
        G.play(g, {"toss": "toss.heads", "choose": "elect.bat",
                   "follow_on": "follow.yes"}.get(asked, "coach"), rng)
        text = json.dumps(g)            # what the database does between two taps
        size, g = max(size, len(text)), json.loads(text)
    return key, g["result"]["outcome"], G.facts(g), G.stars(g), size


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fmt")
    ap.add_argument("--stage")
    ap.add_argument("--own", type=int, help="default: the level of each side")
    ap.add_argument("--level", type=int, default=0)
    ap.add_argument("--n", type=int, default=60)
    ap.add_argument("--daily", action="store_true")
    ap.add_argument("--moments", action="store_true")
    ap.add_argument("--boss", action="store_true")
    ap.add_argument("--throne", action="store_true")
    ap.add_argument("--heritage", action="store_true")
    ap.add_argument("--jobs", type=int, default=4)
    a = ap.parse_args()
    if a.daily:
        jobs = [("daily", i, 0, 0, s) for i in range(len(daily.CHASES)) for s in range(a.n)]
    elif a.moments:
        jobs = [("moment", m, 0, 0, s) for m in moments.BY_ID for s in range(a.n)]
    elif a.boss:
        jobs = [("boss", i, 0, a.own or 88, s) for i in range(len(boss.BOSSES)) for s in range(a.n)]
    elif a.heritage:
        jobs = [("tour", s.id, 0, a.own or 88, seed) for s in heritage.STAGES for seed in range(a.n)]
    elif a.throne:
        jobs = [("throne", k, a.own or 88, a.own or 88, s) for k in STYLES for s in range(a.n)]
    else:
        stages = [s for s in T.STAGES if (not a.fmt or s.fmt == a.fmt)
                  and (not a.stage or s.id == a.stage)]
        jobs = [("tour", s.id, a.level, a.own or T.strength(s, a.level), seed)
                for s in stages for seed in range(a.n)]
    with ProcessPoolExecutor(a.jobs) as pool:
        done = list(pool.map(play, jobs, chunksize=5))
    for key in dict.fromkeys(row[0] for row in done):
        rows = [r for r in done if r[0] == key]
        won = [r for r in rows if r[1] == "won"]
        share = lambda n, of: f"{100 * n / max(1, of):3.0f}%"
        mean = lambda k: sum(r[2][k] for r in rows) / len(rows)
        print(f"{key!s:11} won {share(len(won), len(rows))} "
              f"drawn {share(sum(r[1] == 'drawn' for r in rows), len(rows))}  "
              f"{mean('mine'):4.0f} v {mean('theirs'):4.0f}  "
              f"star2 {share(sum(r[3][1] for r in won), len(won))} "
              f"star3 {share(sum(r[3][2] for r in won), len(won))} of wins  "
              f"saved {max(r[4] for r in rows) // 1024} KB")


if __name__ == "__main__":
    main()
