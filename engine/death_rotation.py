"""Conservative strike rotation for full-length T20 overs 16–20."""

DOT_SHARE = 0.40
SINGLE_SHARE = 0.80


def active(over_index, format_name, innings_balls, *, protected=False):
    """Use zero-based overs; do not override a calibrated drama delivery."""
    return (not protected and format_name == "T20"
            and innings_balls == 120 and 15 <= over_index <= 19)


def redistribute(weights, *, dot="Dot", single="Single", double="Double"):
    """Move only dot weight, preserving all other buckets and total mass."""
    out = dict(weights)
    moved = max(0.0, out.get(dot, 0.0)) * DOT_SHARE
    if not moved:
        return out
    singles = moved * SINGLE_SHARE
    out[dot] -= moved
    out[single] = out.get(single, 0.0) + singles
    out[double] = out.get(double, 0.0) + (moved - singles)
    return out
