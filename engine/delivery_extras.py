"""Conditional runs on illegal deliveries, excluding the mandatory penalty.

The legacy outcome contract uses runs for additional wide runs or no-ball bat
runs. Consumers add exactly one penalty; the ODI engine has its own detailed
extras model and does not use this sampler. Weights are provisional and can be
calibrated against ball-by-ball data without changing illegal-delivery rates.
"""

WIDE_RUNS = (0, 1, 2, 3, 4)
WIDE_WEIGHTS = (88, 7, 2, 0.5, 2.5)
NO_BALL_RUNS = (0, 1, 2, 3, 4, 6)
NO_BALL_WEIGHTS = (55, 25, 8, 2, 7, 3)


def additional_runs(extra_type, rng):
    """Sample additional runs using the caller's random stream."""
    if extra_type == "Wide":
        return rng.choices(WIDE_RUNS, weights=WIDE_WEIGHTS, k=1)[0]
    if extra_type == "No Ball":
        return rng.choices(NO_BALL_RUNS, weights=NO_BALL_WEIGHTS, k=1)[0]
    raise ValueError(f"Not an illegal delivery: {extra_type}")


def extra_marker(kind, total):
    """Display the total credited to the team, including the penalty."""
    if kind in ("Wide", "WD"):
        return f"[{total}↔️]"
    if kind in ("No Ball", "NB"):
        return f"[{total} 🅽🅱 ]"
    raise ValueError(f"Not an illegal delivery: {kind}")


def extra_kind(mark):
    """Recognize new markers and historical WD/NB tokens, even with +W."""
    mark = str(mark)
    if mark.endswith("+W"):
        mark = mark[:-2]
    if mark == "WD" or (mark.startswith("[") and mark.endswith("↔️]")):
        return "WD"
    if mark == "NB" or (mark.startswith("[") and mark.endswith(" 🅽🅱 ]")):
        return "NB"
    return None
