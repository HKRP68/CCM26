"""Pure HitFest state transitions. Never writes official match data."""
import math
import random

FORMATS = (1, 2, 3, 5)
SHOTS = ("Defend", "Drive", "Pull", "Loft", "Sweep", "Slog", "Cut")
TURN_SECONDS = 30
MAX_PARTICIPANTS = 10
WICKET_LIMIT = 3
MAX_EXTRA_DELIVERIES = 12


def participant(tg_id, user_id, name):
    return dict(tg=tg_id, user=user_id, name=name, runs=0, bonus=0,
                balls=0, wickets=0, fours=0, sixes=0, nines=0, manual=0,
                deliveries=[], double_used=False, best_over=0)


def total(p):
    return p["runs"] + p["bonus"]


def ranking_key(p):
    return (-total(p), p["wickets"], -p["sixes"])


def standings(state):
    result = []
    previous = None
    rank = 0
    for i, p in enumerate(sorted(state["players"], key=ranking_key), 1):
        key = ranking_key(p)
        if key != previous:
            rank = i
        result.append((rank, p))
        previous = key
    return result


def active(state):
    return state["players"][state["index"]]


def over_kind(state):
    if state["mode"] != "street":
        return "Normal"
    if state["overs"] == 5 and state["round"] == 0:
        return "Powerplay"
    if state["overs"] >= 3 and state["round"] == 1:
        return "Swing Ball"
    return "Normal"


def double_available(state):
    p = active(state)
    return (state["mode"] == "street" and not p["double_used"]
            and not state["over"] and over_kind(state) == "Normal")


def double_adjustment(runs):
    return runs if runs >= 10 else runs // 2 - runs


def start(state, now):
    random.shuffle(state["players"])
    state.update(round=0, index=0, over=[], double=False, started=now)
    # Same prepared bowling variation/length for each participant, independent outcomes.
    from cricket_simulation_engine import Bowler, BowlingType
    schedule = []
    for i in range(state["overs"]):
        kind = BowlingType.FAST_RIGHT if i % 2 == 0 or i == 1 else BowlingType.LEG_SPIN
        bowler = Bowler("AI Pace" if kind == BowlingType.FAST_RIGHT else "AI Spin", 90, "Bowler", bowling_type=kind)
        schedule.append(dict(kind=kind.name, name=bowler.name, balls=[
            [bowler.get_random_variation(), random.choice(("Good Length", "Full Length", "Yorker", "Bouncer", "Hard Length")) if kind == BowlingType.FAST_RIGHT else None]
            for _ in range(6 + MAX_EXTRA_DELIVERIES)]))
    state["schedule"] = schedule


def next_delivery(state):
    schedule = state["schedule"][state["round"]]
    return schedule["balls"][min(len(state["over"]), len(schedule["balls"])-1)]


def simulate(state, shot, manual=True):
    from cricket_simulation_engine import (Batsman, Bowler, BowlingType, CricketSimulationEngine,
                                           MatchState, PitchType, ShotType)
    p = active(state)
    schedule = state["schedule"][state["round"]]
    kind = over_kind(state)
    bowler = Bowler(schedule["name"], 94 if kind == "Swing Ball" else 86 if kind == "Powerplay" else 90,
                    "Bowler", bowling_type=BowlingType[schedule["kind"]])
    recent = [d for d in p["deliveries"] if d["batter"] == p["wickets"] and d["legal"]]
    bat = Batsman("Batter " + str(p["wickets"] + 1), 90, "Batsman",
                  balls_faced=len(recent), runs_scored=sum(d["runs"] for d in recent),
                  recent_balls=[d["runs"] for d in recent][-10:])
    free_hit = False
    for d in p["deliveries"]:
        if d["outcome"] == "noball":
            free_hit = True
        elif d["legal"]:
            free_hit = False
    match = MatchState(total_overs=state["overs"], current_over=state["round"],
                       current_ball=sum(d["legal"] for d in state["over"]),
                       runs_scored=p["runs"], wickets_lost=p["wickets"], free_hit=free_hit)
    variation, length = next_delivery(state)
    result = CricketSimulationEngine(PitchType.FLAT).simulate_ball(
        bowler, bat, ShotType(shot), variation=variation, length=length,
        match_state=match, on_free_hit=free_hit)
    outcome = result["outcome"]
    # Bound pathological extra streaks without fabricating a scoring ball:
    # after twelve extras, resolve the next delivery as a legal dot.
    if len(state["over"]) - sum(d["legal"] for d in state["over"]) >= MAX_EXTRA_DELIVERIES and result["is_extra"]:
        outcome = "dot"
    runs = 0 if outcome in ("dot", "wicket") else int(result["runs"])
    if outcome == "6" and state["mode"] == "street":
        chance = max(0.10, min(0.15, 0.125 + 0.025 * result.get("delta", 0)))
        if random.random() < chance:
            outcome, runs = "9", 9
    legal = outcome not in ("wide", "noball")
    delivery = dict(outcome=outcome, runs=runs, legal=legal, manual=manual, shot=shot,
                    batter=p["wickets"], round=state["round"])
    p["deliveries"].append(delivery)
    state["over"].append(delivery)
    p["runs"] += runs
    p["balls"] += int(legal)
    p["manual"] += int(manual and legal)
    p["wickets"] += int(outcome == "wicket")
    p["fours"] += int(outcome == "4")
    p["sixes"] += int(outcome == "6")
    p["nines"] += int(outcome == "9")
    return delivery


def over_done(state):
    return sum(d["legal"] for d in state["over"]) >= 6 or active(state)["wickets"] >= WICKET_LIMIT


def finish_turn(state):
    p = active(state)
    runs = sum(d["runs"] for d in state["over"])
    p["best_over"] = max(p["best_over"], runs)
    if state["double"]:
        p["bonus"] += double_adjustment(runs)
    state["last"] = f'{p["name"]}: {runs} runs' + (f' ({double_adjustment(runs):+d} Double Trouble)' if state["double"] else "")
    state["over"] = []
    state["double"] = False
    while True:
        state["index"] += 1
        if state["index"] >= len(state["players"]):
            state["index"] = 0
            state["round"] += 1
        if state["round"] >= state["overs"] or all(p["wickets"] >= WICKET_LIMIT for p in state["players"]):
            return False
        if active(state)["wickets"] < WICKET_LIMIT:
            return True


def auto_over(state):
    while not over_done(state):
        simulate(state, random.choice(("Drive", "Cut", "Pull")), manual=False)


def reward_plan(state):
    # Shared ranks split occupied podium slots. Participation is >= half of legal balls.
    ordered = standings(state)
    result = {}
    awards = {1: 100, 2: 60, 3: 30}
    for rank in sorted({r for r, _ in ordered}):
        group = [p for r, p in ordered if r == rank]
        amount = sum(awards.get(i, 0) for i in range(rank, rank + len(group))) // len(group)
        for p in group:
            if amount and p["balls"] and p["manual"] * 2 >= p["balls"]:
                result[p["user"]] = amount
    return result
