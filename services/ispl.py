"""Street T10 rules. Only JSON values live in a saved match."""
from services import impact_player

# CMU simulation tuning. The engine cannot measure a shot's landing distance.
CROWD_SHARE = 0.20


def enable(state):
    if state["overs"] != 10 or state.get("ball_format") != "T20":
        raise ValueError("ISPL requires ten six-ball overs.")
    state.update(ispl=True, street={}, bat_bench=[], bowl_bench=[])
    innings(state)


def innings(state):
    return state["street"].setdefault(str(state["innings"]), {
        "tape": [], "powerplay": 9, "nines": 0, "challenge": {},
    })


def phase(state):
    over = state["current_over"]
    if over <= 2 or over == innings(state)["powerplay"]:
        return "powerplay"
    return "death" if over >= 9 else "middle"


def candidates(state, over):
    from services.cipl_match import overs_left
    return [p for p in impact_player.active_players(state["bowl_xi"])
            if not p.get("is_u19") and not p.get("u19")
            and p["category"] in ("Bowler", "All-rounder")
            and overs_left(state, p) > 0
            and (over != state["current_over"] or p["roster_id"] != state.get("prev_bowler_rid"))]


def needs_call(state):
    return (state.get("ispl") and state["current_over"] == 6
            and not innings(state)["challenge"])


def call(state, over=8, target=16, bowler=None):
    if not needs_call(state) or over not in (6, 7, 8) or target < 16:
        raise ValueError("Choose over 6–8 and at least 16 runs.")
    if bowler is None:
        if (over, target) != (8, 16):
            raise ValueError("Only the default challenge can omit the bowler.")
    elif bowler not in {p["roster_id"] for p in candidates(state, over)}:
        raise ValueError("Choose an available bowler.")
    data = innings(state)
    data.pop("draft", None)
    data["challenge"] = dict(over=over, target=target, bowler=bowler)


def pending(state):
    if not state.get("ispl"):
        return False
    c = innings(state)["challenge"]
    return c.get("over") == state["current_over"] and "actual" not in c


def restrict(state, legal):
    c = innings(state)["challenge"]
    rid = c.get("bowler")
    if rid is None or state["current_over"] > c["over"]:
        return legal
    if pending(state):
        return [p for p in legal if p["roster_id"] == rid]
    return [p for p in legal if p["roster_id"] != rid]


def available(state, batting):
    data = innings(state)
    n = state["current_over"]
    if batting:
        return 3 <= n <= 8 and data["powerplay"] == 9
    return n not in data["tape"] and len(data["tape"]) < 2 and not pending(state)


def activate(state, batting):
    if not available(state, batting):
        raise ValueError("Unavailable this over.")
    data = innings(state)
    if batting:
        data["powerplay"] = state["current_over"]
    else:
        data["tape"].append(state["current_over"])


def prepare(state):
    if state["current_over"] == 10 and not innings(state)["tape"]:
        activate(state, False)


def modifiers(state):
    n = state["current_over"]
    data = innings(state)
    # Smaller boundary boost for three fielders outside than for two.
    boost = 1.14 if n <= 2 else 1.09 if n == data["powerplay"] else 1.0
    factors = {"Four": boost, "Six": boost}
    if n in data["tape"]:
        factors.update(Wicket=1.18, Dot=1.12)
    return factors


def delivery(state, outcome, rng):
    if (outcome.get("runs") == 6 and not outcome.get("is_extra")
            and not outcome.get("batter_out") and not outcome.get("dropped_catch")
            and rng.random() < CROWD_SHARE):
        innings(state)["nines"] += 1
        return dict(outcome, runs=9)
    return outcome


def settle(state, actual):
    """Apply once after a complete over or all-out, never at a mid-over save."""
    if pending(state):
        c = innings(state)["challenge"]
        change = actual // 2 if actual >= c["target"] else -(actual // 2)
        if actual == 1:
            change = -1
        c.update(actual=actual, adjustment=change)
        state["extras_total"] += change
        state["total_runs"] += change


def recap(data):
    c = data["challenge"]
    line = f'9s × {data["nines"]} · Tape {", ".join(map(str, data["tape"])) or "—"}'
    if "actual" in c:
        line += (f' · 50/50 O{c["over"]} · {c["actual"]}/{c["target"]}'
                 f' ({c["adjustment"]:+d}) → {c["actual"] + c["adjustment"]}')
    return line


def report(street):
    return "ISPL · Street T10\n" + "\n".join(
        f'Innings {i} · {recap(street[i])}' for i in ("1", "2") if i in street)
