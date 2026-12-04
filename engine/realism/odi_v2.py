"""Pure ODI V2 probability, conditions and outcome mechanics."""

from functools import lru_cache
from hashlib import sha256
import json
from math import exp, isfinite, log, tanh
from pathlib import Path
import re

from engine.realism.context import chase_bucket, wickets_bucket
from engine.realism.styles import matchup_key

VERSION = "odi-approach-2"
ROOT = Path(__file__).resolve().parents[2]
OUTCOMES = ("Dot", "Single", "Double", "Three", "Four", "Six", "Wicket", "Extras")
RUNS = (0, 1, 2, 3, 4, 6, 0, 0)
EXTRAS = {"wides": "Wide", "noballs": "No Ball", "byes": "Byes",
          "legbyes": "Leg Bye", "penalty": "Penalty"}
FREE_HIT_OUTS = ("", "run out", "obstructing the field", "hit the ball twice")
BAT = ("defensive", "rotate", "balanced", "aggressive", "ultra")
BOWL = ("defensive", "balanced", "mixed", "variation", "aggressive")


def clamp(value, lo, hi):
    return max(lo, min(hi, value))


def window(balls_bowled, innings_balls):
    return min(9, max(0, 10 * balls_bowled // max(1, innings_balls)))


def ball_age(over, scheduled_overs, rules):
    if rules == "one_ball_finish":
        if scheduled_overs <= 25:
            return float(over)
        if over >= 34:
            return float(over - 17)
    return float(over // 2)


def configuration():
    cfg = json.loads((ROOT / "config/odi_v2.json").read_bytes())
    directory = reference_dir(cfg["reference_version"])
    cfg["reference_sha256"] = json.loads((directory / "manifest.json").read_bytes())["reference_sha256"]
    if cfg["forecast_version"] == "odi-xgb-1":
        cfg["forecast_sha256"] = sha256((directory / "forecast.json").read_bytes()).hexdigest()
    cfg["config_sha256"] = config_hash(cfg)
    validate(cfg)
    return cfg


def config_hash(cfg):
    return sha256(json.dumps({k: v for k, v in cfg.items() if k != "config_sha256"},
                             sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def reference_dir(version):
    # Only published versions can be read from saved state.
    if not re.fullmatch(r"odi_modern_[1-9][0-9]*", version):
        raise ValueError(f"Unknown ODI V2 reference version {version!r}")
    return ROOT / "data/simulation_reference" / version


def is_v2(cfg):
    return bool(cfg and cfg.get("version") == VERSION)


def validate(cfg):
    if (not is_v2(cfg) or config_hash(cfg) != cfg.get("config_sha256")
            or cfg["forecast_version"] not in {"odi-resource-1", "odi-xgb-1"}
            or cfg["ball_rules"] not in {"two_balls", "one_ball_finish"}):
        raise ValueError("Invalid ODI V2 configuration pin")
    for key, names, size in (("batting", BAT, 4), ("bowling", BOWL, 4),
                             ("pitch", ("Green", "Dry", "Hard", "Flat", "Dead"), 2)):
        rows = cfg[key]
        if set(rows) != set(names) or any(len(row) != size or any(not isfinite(x) or abs(x) > 2 for x in row)
                                          for row in rows.values()):
            raise ValueError(f"Invalid ODI V2 {key} tuning")
    if cfg["forecast_version"] == "odi-xgb-1":
        from engine.realism import odi_forecast
        odi_forecast.load(cfg["forecast_version"], cfg["forecast_sha256"],
                          cfg["reference_version"], cfg["reference_sha256"])
    return reference(cfg["reference_version"], cfg["reference_sha256"])


@lru_cache(maxsize=8)
def reference(version, checksum):
    raw = (reference_dir(version) / "reference.json").read_bytes()
    if sha256(raw).hexdigest() != checksum:
        raise ValueError("ODI V2 reference hash differs")
    ref = json.loads(raw)
    nodes = ref["nodes"]
    extras = ref["extras"]
    if (ref["schema"] != 2 or not all(str(i) in nodes for i in range(10))
            or not extras.get("all") or not extras.get("wickets")):
        raise ValueError("ODI V2 observed distributions are incomplete")
    for counts in nodes.values():
        if set(counts) - set(OUTCOMES) or any(type(n) is not int or n < 0 for n in counts.values()):
            raise ValueError("ODI V2 reference requires observed counts")
    ref["rates"] = [6 * sum(r * p for r, p in zip(RUNS, _counts(nodes[str(i)])))
                    for i in range(10)]
    return ref


def _counts(row):
    n = sum(row.values())
    return tuple(row.get(k, 0) / n for k in OUTCOMES)


@lru_cache(maxsize=4096)
def observed(version, checksum, unit, innings, wickets, chase, ball_rules):
    nodes = reference(version, checksum)["nodes"]
    parts = (str(unit), str(innings), wickets, chase)
    probabilities = _counts(nodes["all"])
    prefix = []
    chosen = "all"
    count = sum(nodes[chosen].values())
    for term, alpha in zip(parts, (140, 180, 400, 1800)):
        if term is None:
            break
        prefix.append(term)
        path = "/".join(prefix)
        row = nodes.get(path)
        if row:
            count = sum(row.values())
            probabilities = tuple((row.get(k, 0) + alpha * p) / (count + alpha)
                                  for k, p in zip(OUTCOMES, probabilities))
            chosen = path
    if ball_rules == "one_ball_finish":
        modern = nodes.get(f"one_ball_finish/{chosen}")
        if modern:
            n = sum(modern.values())
            probabilities = tuple((modern.get(k, 0) + 3600 * p) / (n + 3600)
                                  for k, p in zip(OUTCOMES, probabilities))
    return probabilities, chosen, count


def confidence(ctx):
    # Penalize stagnation, then saturate as an innings develops. A hundred
    # remains dismissible, even if its scoring pace enables more aggression.
    settling = 1 - exp(-ctx.balls_faced / 27)
    tempo = tanh((ctx.batter_runs - 0.83 * ctx.balls_faced) / (11 + 0.15 * ctx.balls_faced))
    return 0.68 * settling + 0.32 * tempo


def condition_effects(cond, scheduled_overs, bowler, rules, sim_cfg):
    """Use the Conditions Engine once and centre ball age against the old regime."""
    from engine.sim import ball_aging, factors
    from engine.sim.time_of_day import dew_intensity

    age = ball_age(cond.over, scheduled_overs, rules)
    dew = dew_intensity(cond, sim_cfg)
    fs = factors.compose(cond, ball_aging.ball_at(age, cond.pitch, sim_cfg, dew=dew),
                         sim_cfg, bowler=bowler, include_pitch=False)
    normal_age = cond.over // 2
    new = sim_cfg["ballAging"]["new"]
    typical_swing = new["swing"] if normal_age < new["untilOver"] else 1.0
    typical_seam = new["seam"] if normal_age < new["untilOver"] else 1.0
    if bowler.is_spin:
        bite = 0.26 * log(fs["spin"]) + 0.16 * log(fs["spin_wkt"])
    else:
        bite = (0.18 * log(fs["swing"] / typical_swing) + 0.17 * log(fs["seam"] / typical_seam)
                + 0.14 * log(fs["pace_wkt"]) + 0.05 * log(max(1, fs.reverse)))
    boundary = 0.12 * log(fs["six"]) + 0.15 * log(fs["four_carry"]) + (fs.outfield - 65) * 0.002
    return bite, boundary, 0.11 * log(fs["bat_ease"]) + 0.08 * log(fs["bat_speed"]), dew, fs["stamina_drain"]


def baseline(ctx, cfg):
    unit = window(ctx.balls_bowled, ctx.innings_balls)
    base, node, count = observed(cfg["reference_version"], cfg["reference_sha256"], unit, ctx.innings,
                                 wickets_bucket(ctx.wickets), chase_bucket(ctx.required_rate, "ODI"),
                                 cfg["ball_rules"])
    rating = cfg["rating"]
    edge = tanh(((ctx.bat_rating - rating["bat_anchor"]) -
                 (ctx.bowl_rating - rating["bowl_anchor"])) / rating["edge_scale"])
    quality = tanh((ctx.bat_rating - rating["bat_anchor"]) / 25)
    settled = confidence(ctx) - 0.40
    x = ctx.extra
    pitch_runs, pitch_wickets = cfg["pitch"].get(ctx.pitch, (0, 0))
    bite, boundary, ease, dew, heat = x.get("environment", (0, 0, 0, ctx.dew, 1))
    spin = ctx.bowling_family == "spin"
    wear = ctx.pitch_wear
    fresh = max(0.0, 1 - ctx.over / 9)
    bite += (0.14 * fresh if ctx.pitch == "Green" and not spin else 0.0)
    bite += (0.12 * wear if ctx.pitch == "Dry" and spin else 0.0)
    bite += (-0.065 if ctx.pitch == "Dead" and not spin else 0.0)
    matchup = {"pace_same": -0.01, "pace_cross": 0.025, "spin_into": -0.027, "spin_away": 0.047}
    bite += matchup[matchup_key(ctx.bat_style, ctx.bowl_hand, ctx.bowling_type)]
    fatigue = clamp(x["workload"].penalty * heat, 0, 1)
    depth = x.get("bat_depth", 65.0)
    partnership = 0.68 * tanh(x.get("stand_balls", 0) / 55) + 0.32 * x.get("chemistry", 0) - 0.28
    pressure = 0.07 * min(5, x.get("dots", 0)) + 0.14 * min(2, x.get("recent_wickets", 0))
    motion = clamp(x.get("momentum", 0) / 100, -1, 1)
    bowling_pressure = x.get("bowling_pressure", 0)
    fielding = clamp((x.get("fielding", 65) - 65) / 35, -1, 1)
    death_skill = (0.08 + 0.08 * max(0, -edge)) if x.get("death_skill") and unit >= 8 else 0
    part_time = 0.16 if x.get("part_time") else 0
    workload_gap = clamp((70 - x.get("bowling_depth", 70)) / 25, -1, 1)
    calibration = cfg["calibration"]
    chasing = ctx.innings == 2
    scoring = (calibration["scoring"] + chasing * calibration["chase_scoring"]
               + pitch_runs + ease + rating["scoring"] * edge + 0.16 * quality + 0.13 * settled
               + 0.06 * partnership + 0.08 * fatigue - 0.36 * bite + 0.18 * part_time
               - 0.028 * fielding + 0.035 * motion - 0.045 * bowling_pressure)
    late_risk = calibration["late_dismissals"] * min(1, max(0, unit - 7) / 2)
    wicket = (calibration["dismissals"] + chasing * calibration["chase_dismissals"] + late_risk
              + pitch_wickets + bite - rating["dismissal"] * edge - 0.17 * quality - 0.37 * settled
              - 0.08 * partnership + 0.29 * pressure - 0.14 * fatigue + 0.065 * fielding
              + 0.10 * bowling_pressure + death_skill - part_time)
    extra = 0.14 * fatigue + 0.12 * dew - 0.27 * tanh((ctx.bowl_rating - 75) / 21) + part_time
    rotation = 0.62 * scoring + 0.10 * partnership - 0.11 * pressure
    boundary = scoring + boundary + 0.12 * quality - 0.13 * pressure - death_skill + part_time
    xscore = (scoring, settled, pressure, (depth - 65) / 35, workload_gap)
    bound = cfg["bounds"]["context_log"]
    logs = tuple(clamp(v, -bound, bound) for v in (
        -0.40 * scoring + 0.18 * pressure, rotation, 1.14 * rotation, rotation,
        boundary, 1.18 * boundary, wicket, extra))
    return (base, logs, xscore), node, {"n": count, "count_kind": "observed"}


def distribution(core, ctx, cfg, bat="balanced", bowl="balanced", trait_hook=None):
    base, context, (edge, settled, pressure, depth, bowl_depth) = core
    unit = window(ctx.balls_bowled, ctx.innings_balls)
    wickets = 10 - ctx.wickets
    dot, rot, hit, risk = cfg["batting"][bat]
    bd, br, bh, bw = cfg["bowling"][bowl]
    batting_push = {"aggressive": 0.53, "ultra": 1.0}.get(bat, 0)
    match_rate = ctx.current_rate
    urgency = tanh(((ctx.required_rate or match_rate) - max(4.6, match_rate)) / 3.2)
    room = clamp((wickets - 5) / 5 + 0.25 * depth, -1, 1)
    opening = max(0, 1 - ctx.balls_faced / 15)
    pay_off = clamp(0.51 + 0.78 * edge + 0.45 * settled + 0.22 * room + 0.22 * urgency
                    + 0.21 * (unit >= 8) + 0.11 * bowl_depth - 0.26 * opening - 0.27 * pressure,
                    0.18, 1.22)
    hit = hit * pay_off if batting_push else hit
    risk += batting_push * (0.24 * opening + 0.20 * pressure - 0.14 * room - 0.18 * edge)
    from engine.realism.approaches import COUNTERS
    counter = COUNTERS.get((bat, bowl), {})
    hit += 0.25 * log(counter.get("boundary_share", 1))
    risk += 0.30 * log(counter.get("wicket", 1))
    rotation = rot + br + 0.23 * log(counter.get("runs", 1))
    # Variation works best when pitch assistance or the soft ball gives the
    # bowler tools. A predictable attack gives established batters a release.
    if bowl == "variation":
        equipped = (unit >= 7 and ctx.extra.get("death_skill")) or (ctx.bowling_family == "spin" and ctx.pitch == "Dry")
        bh += 0.13 * max(0, -ctx.extra["environment"][0]) + 0.10 * max(0, edge) + 0.10 * max(0, settled)
        bh -= 0.13 if equipped else 0.0
        bw += 0.06 if equipped else 0.0
    elif bowl == "mixed":
        bh += 0.09 * batting_push * max(0, settled + 0.35)
        bw -= 0.04 * max(0, edge)
    repeats = ctx.extra
    bat_read = clamp((repeats.get("bat_repeat", 0) - cfg["repeat_grace"]) / 5, 0, 1)
    bowl_read = clamp((repeats.get("bowl_repeat", 0) - cfg["repeat_grace"]) / 5, 0, 1)
    if repeats.get("last_bat") == bat:
        hit -= 0.065 * bat_read
        risk += 0.095 * bat_read
    if repeats.get("last_bowl") == bowl:
        bh += 0.075 * bowl_read
        bw -= 0.075 * bowl_read
    tactic = (dot + bd, rotation, rotation, rotation, hit + bh, 1.20 * (hit + bh), risk + bw, 0.03 * bw)
    bound = cfg["bounds"]["approach_log"]
    combined = cfg["bounds"]["combined_log"]
    weights = {k: p * exp(clamp(c + clamp(t, -bound, bound), -combined, combined))
               for k, p, c, t in zip(OUTCOMES, base, context, tactic)}
    if trait_hook is not None:
        modified = trait_hook(weights.copy()) or weights
        weights = {k: clamp(modified[k], value * 0.7, value * 1.3) for k, value in weights.items()}
    if ctx.free_hit:
        weights["Wicket"] *= 0.06
        weights["Four"] *= 1.10
        weights["Six"] *= 1.13
    total = sum(weights.values())
    return {k: p / total for k, p in weights.items()}


@lru_cache(maxsize=128)
def extra_profile(version, checksum, unit, free_hit):
    extras = reference(version, checksum)["extras"]
    rows = extras.get(str(unit), extras["all"])
    if free_hit:
        rows = tuple(r for r in rows if r[4] in FREE_HIT_OUTS)
    total = sum(r[-1] for r in rows)
    mean_runs = sum((r[1] + r[2]) * r[-1] for r in rows) / total
    illegal = sum(r[-1] for r in rows if r[0] in ("wides", "noballs")) / total
    wickets = sum(r[-1] for r in rows if r[4]) / total
    return rows, tuple(r[-1] for r in rows), mean_runs, illegal, wickets


def expectations(dist, ctx, cfg):
    unit = window(ctx.balls_bowled, ctx.innings_balls)
    _, _, mean_runs, illegal, extras_wickets = extra_profile(
        cfg["reference_version"], cfg["reference_sha256"], unit, ctx.free_hit)
    extras = dist["Extras"]
    wickets = dist["Wicket"]
    legal = 1 - extras * illegal
    return ((sum(value * dist[k] for k, value in zip(OUTCOMES, RUNS)) + extras * mean_runs + 0.05 * wickets) / legal,
            (wickets + extras * extras_wickets) / legal)


def sample(dist, ctx, cfg, rng, node, meta):
    unit = window(ctx.balls_bowled, ctx.innings_balls)
    chosen = rng.choices(OUTCOMES, [dist[k] for k in OUTCOMES])[0]
    result = {"type": "run", "runs": RUNS[OUTCOMES.index(chosen)], "batter_out": False,
              "is_extra": False, "odi_outcome": chosen,
              "realism": {"node": node, "window": unit + 1, "phase": ctx.phase,
                          "count_kind": "observed", "n": meta["n"], "version": VERSION}}
    if chosen in {"Four", "Six"}:
        opts, weights = _run_variants(cfg["reference_version"], cfg["reference_sha256"], chosen)
        scored, non_boundary = rng.choices(opts, weights)[0]
        result.update(runs=scored, non_boundary=bool(non_boundary))
    if chosen == "Extras":
        rows, weights, *_ = extra_profile(cfg["reference_version"], cfg["reference_sha256"], unit, ctx.free_hit)
        kind, penalty, bat_runs, byes, dismissal, non_striker, _ = rng.choices(rows, weights)[0]
        result.update(type="extra", is_extra=True, extra_type=EXTRAS[kind],
                      runs=bat_runs if kind == "noballs" else penalty,
                      odi_extras=penalty, odi_bat_runs=bat_runs, odi_byes=byes)
        if dismissal:
            result.update(batter_out=True, wicket_type=dismissal.title(),
                          run_out_non_striker=bool(non_striker), run_out_crossed=False)
    elif chosen == "Wicket":
        from engine.ball_outcome import _get_wicket_type_by_bowling

        kinds, weights = _get_wicket_type_by_bowling(ctx.bowling_type, ctx.phase, None, run_out_scale=0.75)
        dismissal = "Run Out" if ctx.free_hit else rng.choices(kinds, weights)[0]
        result.update(type="wicket", batter_out=True, wicket_type=dismissal)
        if dismissal == "Run Out":
            table = reference(cfg["reference_version"], cfg["reference_sha256"])["extras"]["wickets"]
            outs, masses = _run_out_rows(tuple(tuple(row) for row in table))
            runs, other = rng.choices(outs, masses)[0]
            result.update(runs=runs, run_out_non_striker=bool(other), run_out_crossed=False)
    return result


@lru_cache(maxsize=16)
def _run_variants(version, checksum, bucket):
    fallback = [[RUNS[OUTCOMES.index(bucket)], 0, 1]]
    rows = (reference(version, checksum).get("run_variants") or {}).get(bucket, fallback)
    return tuple((runs, non_boundary) for runs, non_boundary, _ in rows), tuple(row[2] for row in rows)


@lru_cache(maxsize=8)
def _run_out_rows(table):
    rows = [(r, other, n) for kind, r, other, n in table if kind == "run out"]
    if not rows:
        return ((0, 0), (0, 1)), (65, 35)
    return tuple((r, other) for r, other, _ in rows), tuple(n for _, _, n in rows)
