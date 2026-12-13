"""Read-only, sample-aware competition-relative performance indicators.

Not permanent ratings, causal matchup effects, or forecasts. The reference
population is the selected competition/filter/format, excluding the subject's
own aggregate. Paired scorecard observations only; never treat missing fields
as zero. Positive values indicate more runs scored, fewer conceded, or more
wickets than the peer rate respectively.
"""
from collections import defaultdict

VERSION = "competition-residual-1"
METRICS = {
    "batting": ("bat_runs", "bat_balls", 30, 60, 1),
    "bowling_economy": ("bowl_runs", "bowl_balls", 24, 60, -1),
    "bowling_wickets": ("bowl_wickets", "bowl_balls", 24, 60, 1),
}
MIN_PEER_BALLS = 120


def add_observation(aggregate, line):
    pairs = aggregate.setdefault("_intelligence_pairs", {})
    for metric, (numerator, denominator, *_) in METRICS.items():
        runs, balls = line.get(numerator), line.get(denominator)
        if type(runs) is not int or type(balls) is not int or runs < 0 or balls <= 0:
            continue
        pair = pairs.setdefault(metric, [0, 0])
        pair[0] += runs
        pair[1] += balls


def profiles(rows):
    """Return one profile per input row; does not mutate any input."""
    totals = defaultdict(lambda: [0, 0])
    for row in rows:
        for metric, (observed, balls) in row.get("_intelligence_pairs", {}).items():
            total = totals[row["format"], metric]
            total[0] += observed
            total[1] += balls
    output = []
    for row in rows:
        profile = {"version": VERSION}
        for metric, (_, _, minimum, prior, direction) in METRICS.items():
            observed, balls = row.get("_intelligence_pairs", {}).get(metric, (0, 0))
            total, total_balls = totals[row["format"], metric]
            peers, peer_balls = total - observed, total_balls - balls
            available = (row["format"] != "Unknown" and balls >= minimum
                         and peer_balls >= MIN_PEER_BALLS)
            baseline = peers / peer_balls if available else None
            value = (direction * 100 * (observed - baseline * balls) / (balls + prior)
                     if available else None)
            profile[metric] = {
                "value": round(value, 2) if value is not None else None,
                "balls": balls,
                "peer_balls": peer_balls,
                "peer_rate_per_100": round(100 * baseline, 2) if baseline is not None else None,
            }
        output.append(profile)
    return output
