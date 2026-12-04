"""Read-only ODI score ranges and chase probabilities."""

from functools import lru_cache
from hashlib import sha256
import json
from math import erfc, exp, sqrt, tanh
import struct

from engine.realism import odi_v2


@lru_cache(maxsize=32)
def _pace_curve(version, digest, length):
    rates = odi_v2.reference(version, digest)["rates"]
    curve = [0.0]
    for ball in range(length):
        curve.append(curve[-1] + rates[odi_v2.window(ball, length)] / 6 + 0.045)
    return tuple(curve)


def remaining(ctx, cfg, *, balls=None, hand=None, edge=None):
    length = max(1, ctx.innings_balls)
    balls = ctx.balls_remaining if balls is None else min(length, balls)
    hand = 10 - ctx.wickets if hand is None else hand
    if balls <= 0 or hand <= 0:
        return 0.0
    curve = _pace_curve(cfg["reference_version"], cfg["reference_sha256"], length)
    expected = curve[-1] - curve[length - balls]
    if edge is None:
        depth = ctx.extra.get("bat_depth", 65)
        edge = tanh(((0.65 * ctx.bat_rating + 0.35 * depth - 66)
                     - (ctx.bowl_rating - 75)) / 28)
    pitch, _ = cfg["pitch"].get(ctx.pitch, (0, 0))
    severity = 1 - exp(-hand * (28 + 1.65 * hand) / max(1, balls))
    ceiling = 1 - exp(-10 * 44.5 / max(1, balls))
    availability = min(1.0, severity / ceiling)
    environment = ctx.extra.get("environment", (0, 0, 0, 0, 1))
    recent = ctx.extra.get("recent_rate", expected * 6 / balls)
    progress = min(1, ctx.balls_bowled / 30)
    trend = odi_v2.clamp((recent - expected * 6 / balls) / 6, -0.5, 0.5)
    gain = (pitch + 0.14 * edge - 0.18 * environment[0] + 0.08 * environment[3]
            + cfg["forecast"]["recent_blend"] * progress * trend)
    return expected * availability * exp(gain)


def resource_range(ctx, cfg):
    """Point estimate and central 80% interval for a first innings."""
    if ctx.balls_remaining <= 0 or ctx.wickets >= 10:
        return ctx.runs, ctx.runs, ctx.runs
    calibration = cfg["forecast"]
    left = ctx.balls_remaining
    expected = ctx.runs + remaining(ctx, cfg) + calibration["bias"] * left / ctx.innings_balls
    spread = 1.28155 * calibration["scale"] * sqrt(left)
    centre = max(ctx.runs, round(expected))
    return centre, max(ctx.runs, min(centre, round(expected - spread))), max(centre, round(expected + spread))


def resource_win(ctx, cfg, *, need=None, balls=None, hand=None, edge=None):
    need = ctx.target - ctx.runs if need is None else need
    balls = ctx.balls_remaining if balls is None else balls
    hand = 10 - ctx.wickets if hand is None else hand
    if need <= 0:
        return 1.0
    if balls <= 0 or hand <= 0:
        return 0.0
    calibration = cfg["forecast"]
    expected = remaining(ctx, cfg, balls=balls, hand=hand, edge=edge)
    expected += calibration["chase_bias"] * balls / ctx.innings_balls
    sigma = max(1.2, calibration["chase_scale"] * sqrt(balls))
    return odi_v2.clamp(0.5 * erfc((need - 0.5 - expected) / (sqrt(2) * sigma)), 0.0, 1.0)


def features(ctx, cfg):
    return (ctx.balls_remaining, ctx.runs, ctx.wickets, ctx.extra.get("recent_rate", ctx.current_rate),
            ctx.current_rate, ctx.extra.get("bat_depth", 65.0), remaining(ctx, cfg), ctx.target or 0,
            ctx.required_rate or 0, ctx.bat_rating, ctx.bowl_rating)


@lru_cache(maxsize=8)
def load(version, digest, reference_version, reference_hash):
    raw = (odi_v2.reference_dir(reference_version) / "forecast.json").read_bytes()
    model = json.loads(raw)
    if (model.get("version") != version or sha256(raw).hexdigest() != digest
            or model.get("reference_sha256") != reference_hash):
        raise ValueError("The ODI forecast checksum or version differs")
    if set(model["models"]) != {"centre", "low", "high", "win"}:
        raise ValueError("ODI forecast models are incomplete")
    return model["models"]


def tree_predict(model, data):
    total, trees = model
    data = struct.unpack(f"{len(data)}f", struct.pack(f"{len(data)}f", *data))
    for left, right, feature, split in trees:
        node = 0
        while left[node] >= 0:
            index = node
            node = left[index] if data[feature[index]] < split[index] else right[index]
        total += split[node]
    return total


def logistic(value):
    return 1 / (1 + exp(-odi_v2.clamp(value, -35, 35)))


def _forecast_model(cfg):
    return load(cfg["forecast_version"], cfg["forecast_sha256"], cfg["reference_version"], cfg["reference_sha256"])


def score_range(ctx, cfg):
    if (cfg["forecast_version"] != "odi-xgb-1" or ctx.innings_balls != 300
            or ctx.balls_bowled < 30 or ctx.balls_remaining < 30 or ctx.wickets >= 10):
        return resource_range(ctx, cfg)
    model = _forecast_model(cfg)
    data = features(ctx, cfg)
    centre, low, high = (round(ctx.runs + max(0, tree_predict(model[k], data)))
                         for k in ("centre", "low", "high"))
    return centre, min(centre, low), max(centre, high)


def chase_win(ctx, cfg):
    if (cfg["forecast_version"] != "odi-xgb-1" or ctx.innings_balls != 300
            or ctx.balls_bowled < 30 or ctx.balls_remaining < 30 or ctx.wickets >= 10
            or ctx.target <= ctx.runs):
        return resource_win(ctx, cfg)
    model = _forecast_model(cfg)
    return logistic(tree_predict(model["win"], features(ctx, cfg)))
