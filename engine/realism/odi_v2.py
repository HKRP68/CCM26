"""Deterministic ODI delivery probabilities. Match code owns RNG and law accounting."""
from functools import lru_cache
import hashlib
import json
import math
from pathlib import Path
import unicodedata

from engine.realism import baselines
from engine.realism.styles import matchup_key

VERSION = "odi-approach-2"
ROOT = Path(__file__).resolve().parents[2]
SETTINGS = ROOT / "config/odi_v2.json"
OUTCOMES = baselines.OUTCOMES
PHASES = ("powerplay", "middle", "death")
_BOWLING_DIFFICULTY = {"defensive": 0.0, "balanced": 0.0, "mixed": 0.28,
                       "variation": 0.85, "aggressive": 0.60}


def repeat_can_be_read(cfg, batting, plan):
    """Say whether repeated use of this plan can affect V2 execution."""
    if not cfg["features"]["tactics"]:
        return False
    if batting:
        weights = cfg["batting"].get(plan)
        return bool(weights and weights[2] > 0)
    return _BOWLING_DIFFICULTY.get(plan, 0) > 0


def bounded(value, lo=0.0, hi=1.0):
    return min(hi, max(lo, value))


def active(config):
    return config.get("version") == VERSION


def validate(config):
    pitches = {"Dusty", "Green", "Dry", "Bouncy", "Even", "Hard", "Flat", "Dead"}
    if (not active(config) or set(config["pitch"]) != pitches
            or set(config["pitch_envelope"]) != pitches
            or set(config["phase_rates"]) != set(PHASES)
            or set(config["batting"]) != {"defensive", "rotate", "balanced", "aggressive", "ultra"}
            or set(config["bowling"]) != {"defensive", "balanced", "mixed", "variation", "aggressive"}
            or config["ball_rules"] not in {"one", "two", "two_then_one"}):
        raise ValueError("Invalid ODI V2 configuration.")
    if not 0 <= config.get("lower_order_wicket_relief", 0) <= 1:
        raise ValueError("Invalid ODI V2 lower-order wicket relief.")
    if config.get("batting_survival_model", 0) not in (0, 1):
        raise ValueError("Invalid ODI batting survival model.")
    for key, width in (("pitch", 6), ("pitch_envelope", 5), ("batting", 3), ("bowling", 3)):
        if any(len(row) != width or not all(math.isfinite(value) for value in row)
               for row in config[key].values()):
            raise ValueError(f"Invalid ODI V2 {key} coefficients.")


def window(balls, total):
    """Zero-based measured scoring window, proportionally mapped after rain."""
    return min(9, max(0, 10 * balls // max(1, total)))


def phase_window(index):
    return PHASES[0 if index < 2 else 1 if index < 8 else 2]


def ball_age(over, ball_in_over, rules):
    """Overs bowled with the actual ball. A single ball is retained after 34."""
    if rules == "one":
        age = over
    elif rules == "two_then_one" and over >= 34:
        age = 17 + over - 34
    else:
        age = over // 2
    return age + ball_in_over / 6


def _smooth(counts, parent, alpha):
    total = sum(counts.values()) + alpha
    return {key: (counts.get(key, 0) + alpha * parent[key]) / total for key in OUTCOMES}


@lru_cache(maxsize=384)
def _historical(version, digest, path, index):
    from engine.realism.odi import _reference

    doc = _reference(version, digest)
    base, node, meta = baselines.lookup(doc, path)
    innings = path[3][-1]
    phase = phase_window(index)
    rows = doc["windows"]
    phase_counts = {k: sum(rows.get(f"{innings}/{w}", {}).get(k, 0) for w in range(10)
                           if phase_window(w) == phase) for k in OUTCOMES}
    phase_mean = _smooth(phase_counts, base, 800)
    precise = _smooth(rows.get(f"{innings}/{index}", {}), phase_mean, 650)
    # Use the within-phase change, keeping the innings, wickets and chase hierarchy intact.
    shaped = {k: base[k] * bounded(precise[k] / max(phase_mean[k], 1e-8), 0.65, 1.45)
              for k in OUTCOMES}
    total = sum(shaped.values())
    return {k: v / total for k, v in shaped.items()}, node, meta


@lru_cache(maxsize=1)
def intelligence(version, digest):
    path = Path(baselines.manifest_path(version)).with_name("intelligence.json")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("ODI intelligence profile hash differs.")
    return json.loads(raw)


def _identity(profile, name):
    key = "".join(c for c in unicodedata.normalize("NFKD", str(name).casefold()) if c.isalnum())
    return profile["identities"].get(key)


def observed_matchup(config, batter, bowler):
    profile = intelligence(config["reference_version"], config["intelligence_sha256"])
    return profile["matchups"].get(f"{_identity(profile, batter)}/{_identity(profile, bowler)}")


def _form(config, batter, bowler, phase):
    profile = intelligence(config["reference_version"], config["intelligence_sha256"])
    bat = profile["form"].get(f"bat/{_identity(profile, batter)}/{phase}", {})
    bowl = profile["form"].get(f"bowl/{_identity(profile, bowler)}/{phase}", {})
    return bounded(bat.get("recent_run_residual", 0) + bowl.get("recent_run_residual", 0), -0.05, 0.05)


def combination(bat, bowl, pitch, phase):
    if bat == "defensive" and bowl == "aggressive":
        return "Survival Battle", "The batter is defending against an attacking field."
    if bowl == "variation" and bat == "rotate":
        return "Tactical Chess", "The batting side is looking for singles against changes of pace."
    if bowl == "aggressive" and pitch == "Green" and phase == "powerplay":
        return "Seam Assault", "The attack is looking for wickets while the ball is new."
    if bowl == "defensive" and pitch in ("Dusty", "Dry") and phase == "middle":
        return "Spin Squeeze", "The fielding side is trying to cut off rotation."
    if phase == "death" and bat == "ultra" and bowl == "aggressive":
        return "Death Shootout", "Both sides have committed to attacking plans."
    if phase == "death" and bat == "ultra":
        return "Final Assault", "The batting side is looking for boundaries."
    return None, None


@lru_cache(maxsize=768)
def _rotation_profile(version, digest, innings, phase, position, faced, stand):
    """Residual rotation and boundary shape for sparse batter-state buckets."""
    from engine.realism.odi import _reference

    doc = _reference(version, digest)
    comp = doc["default_competition"]
    parent, _, _ = baselines.lookup(doc, ("ODI", comp, phase, f"inn{innings}"))
    rows = doc.get("contexts", {})
    shapes = []
    for key, bucket in (("position", position), ("faced", faced), ("stand", stand)):
        row = rows.get(f"{innings}/{phase}/{key}/{bucket}")
        if row:
            dist = _smooth(row, parent, 1400)
            shapes.append((dist["Single"] + dist["Double"]) /
                          max(1e-8, parent["Single"] + parent["Double"]))
    return bounded(sum(shapes) / len(shapes), 0.85, 1.15) if shapes else 1.0


def _environment(ctx, cfg, profile):
    _, _, _, seam, spin_help, degradation = profile
    age = ball_age(ctx.over, ctx.ball_in_over, cfg["ball_rules"])
    new_ball = math.exp(-age / 5.0)
    wear = bounded(ctx.pitch_wear, 0, 1.4)
    spin = ctx.bowling_family == "spin"
    extra = ctx.extra
    weather = extra.get("weather") if cfg["features"]["weather"] else None
    humidity = extra.get("humidity", 0.0) if weather else 0.0
    wind = extra.get("wind", 0.0) if weather else 0.0
    dew = ctx.dew if cfg["features"]["weather"] else 0.0
    damp = weather == "Light Rain Earlier"
    cloud = weather in ("Overcast", "Partly Cloudy", "Humid")
    heat = weather == "Hot" or weather == "Hot and Dry"
    style = (ctx.bowl_style or ctx.bowling_type).lower()
    matchup = matchup_key(ctx.bat_style, ctx.bowl_hand, ctx.bowling_type)
    if spin:
        wrist = "wrist" in style or "leg" in style
        danger = spin_help * (0.50 + 0.55 * wear) + degradation * wear * 0.28
        danger += 0.026 * (matchup == "spin_away") + 0.023 * wrist * wear
        danger += 0.025 * heat * wear - dew * (0.10 + 0.035 * wrist)
    else:
        swing = "swing" in style or "seam" in style or "medium" in style
        fast = "fast" in style and "medium" not in style
        danger = (seam + 0.04 * cloud + 0.05 * humidity + 0.05 * damp
                  + 0.02 * wind * swing) * new_ball * (1.12 if swing else 1.0)
        danger += (0.05 * fast if ctx.pitch == "Bouncy" else 0.0) * (0.5 + 0.5 * new_ball)
        danger += 0.025 * (matchup == "pace_cross") * new_ball - 0.028 * dew
    return bounded(danger, -0.13, 0.34), dew, wind, heat, degradation * wear


def batting_ability_deficit(rating, cfg):
    """Continuous batting weakness, independent of lineup position.

    Opt in via pinned match settings: existing saved matches keep the exact
    previous probability model. The correction saturates below rating 40.
    """
    if cfg.get("batting_survival_model", 0) != 1:
        return 0.0
    return bounded((78.0 - rating) / 38.0)


def baseline(ctx, cfg):
    from engine.realism.odi import _rate_shape, run_expectancy, boundary_expectancy, _reference

    version, digest = cfg["reference_version"], cfg["reference_sha256"]
    comp = _reference(version, digest)["default_competition"]
    index = window(ctx.balls_bowled, ctx.innings_balls)
    path = tuple(ctx.node_path(comp))
    base, node, meta = _historical(version, digest, path, index)
    profile = cfg["pitch"].get(ctx.pitch, cfg["pitch"]["Even"])
    pitch_runs, pitch_wickets, pitch_boundary = profile[:3]
    danger, dew, wind, heat, degradation = _environment(ctx, cfg, profile)
    batter = bounded(ctx.bat_rating, 0, 120)
    bowler = bounded(ctx.bowl_rating, 0, 120)
    edge = math.tanh((batter - bowler + 4) / 28)
    quality = math.tanh((batter - 72) / 28)
    x = ctx.extra
    faced = max(0, ctx.balls_faced)
    weakness = batting_ability_deficit(batter, cfg)
    # A long stay can improve familiarity but cannot replace technique.
    settled = min(1.0, faced / 45) * (1 - 0.45 * weakness)
    fatigue = x["workload"].penalty
    stand = min(1.0, x.get("stand", 0) / 66)
    confidence = bounded((ctx.batter_runs - 0.73 * faced) / 25, -0.65, 0.65) * settled
    recent_wickets = min(3, x.get("recent_wickets", 0))
    fielding = bounded((x["fielding"] - 65) / 35, -1, 1)
    dots = min(6, x.get("dots", 0))
    tail = bounded((ctx.batting_position - 7) / 4)
    evidence = 0.0
    if cfg["features"]["historical_matchups"]:
        pair = observed_matchup(cfg, x.get("batter_name"), x.get("bowler_name"))
        if pair:
            evidence = bounded((pair["runs"] - 0.82 * pair["balls"]) /
                               (pair["balls"] + 180), -0.07, 0.07)
    if cfg["features"].get("historical_form"):
        evidence += _form(cfg, x.get("batter_name"), x.get("bowler_name"), ctx.phase)
    runs_log = (0.18 * edge + 0.075 * quality - 0.38 * danger
                + 0.052 * (settled - 0.43) + 0.035 * confidence
                + 0.055 * fatigue - 0.025 * heat * settled + 0.020 * stand
                + 0.014 * stand * x["chemistry"] + 0.026 * dew - 0.054 * tail
                - 0.028 * fielding - 0.10 * degradation + evidence)
    # Historical wicket state, ratings and batting position already penalize
    # weak tails. New match settings pin the correction to their combined risk.
    tail_relief = cfg.get("lower_order_wicket_relief", 0) * tail
    wicket_log = (-0.55 * edge + danger + 0.13 * (0.43 - settled)
                  - 0.051 * confidence + 0.028 * recent_wickets * (1 - settled)
                  - 0.068 * stand - 0.09 * fatigue + 0.045 * fielding
                  + 0.07 * tail - tail_relief - 0.03 * dew + 0.011 * dots)
    # Keep the existing environmental bounds; apply a separate skill term so
    # a specialist bowler opening the batting cannot escape ability risk.
    mismatch = bounded((bowler - batter) / 45)
    skill_risk = weakness * (1.0 + 0.35 * mismatch)
    runs = (run_expectancy(base) * pitch_runs * cfg["phase_scoring"][ctx.phase]
            * math.exp(bounded(runs_log, -0.53, 0.43) - 0.35 * weakness))
    wicket = base["Wicket"] * pitch_wickets * math.exp(bounded(wicket_log, -0.72, 0.82) + skill_risk)
    extras = bounded(base["Extras"] * (1 + (74 - bowler) * 0.004 + 0.19 * dew + 0.12 * wind),
                     0.006, 0.13)
    historical_rotation = _rotation_profile(version, digest, ctx.innings, ctx.phase,
                                             min(3, (max(1, ctx.batting_position) - 1) // 3),
                                             min(3, faced // 15), min(3, x.get("stand", 0) // 24))
    share = bounded(boundary_expectancy(base) / run_expectancy(base) + pitch_boundary
                    - 0.16 * (historical_rotation - 1)
                    + 0.05 * edge - 0.22 * danger - 0.023 * stand, 0.15, 0.78)
    dist = _rate_shape(base, runs, runs * share, bounded(wicket, 0.004, 0.15), extras)
    # Pass derived environmental state to the 25 tactical evaluations without mutating BallContext.
    return dist, node, dict(meta, window=index, danger=danger, dew=dew, edge=edge,
                            ability_deficit=weakness)


def execution(ctx, meta, attack, difficulty):
    """Marginal delivery execution states, integrated into the outcome weights."""
    settle = min(1.0, ctx.balls_faced / 40) * (1 - 0.45 * meta.get("ability_deficit", 0))
    fatigue = ctx.extra["workload"].penalty
    edge = meta["edge"]
    danger = meta["danger"]
    quality = math.tanh((ctx.bowl_rating - 72) / 24)
    bowler = 0.33 * quality + 0.36 * danger - 0.29 * fatigue - 0.22 * meta["dew"]
    bowler += 0.035 * ctx.extra.get("rhythm", 0)
    batter = 0.32 * edge + 0.31 * (settle - 0.48) - 0.90 * danger
    beaten = bounded(0.13 + 0.25 * danger - 0.16 * batter + 0.07 * attack, 0.035, 0.37)
    punished = bounded(0.16 + 0.16 * batter - 0.16 * bowler * difficulty
                        + attack * (0.09 + 0.095 * settle), 0.05, 0.47)
    scrappy = bounded(0.17 + 0.10 * attack + 0.08 * difficulty - 0.09 * settle
                       + 0.09 * fatigue, 0.06, 0.27)
    contained = 1 - beaten - punished - scrappy
    if contained < 0.10:
        scale = 0.90 / (1 - contained)
        beaten, punished, scrappy, contained = beaten * scale, punished * scale, scrappy * scale, 0.10
    return (beaten, contained, punished, scrappy), batter, bowler


def tactical_weights(base, ctx, cfg, bat, bowl, meta, trait_hook):
    from engine.realism.odi import _rate_shape, boundary_expectancy, run_expectancy

    bat, bowl = bat or "balanced", bowl or "balanced"
    x = ctx.extra
    if not cfg["features"]["tactics"]:
        bat = bowl = "balanced"
    bat_run, bat_boundary, bat_risk = cfg["batting"][bat]
    bowl_run, bowl_boundary, bowl_risk = cfg["bowling"][bowl]
    # Defensive intent reduces attacking risk, not the risk of being beaten.
    # Preserve the full tactical benefit for skilled batters.
    if bat_risk < 0:
        bat_risk *= 1 - 0.60 * meta.get("ability_deficit", 0)
    attack = max(0.0, bat_risk)
    protection = max(0.0, -bat_risk)
    control = max(0.0, -bowl_risk)
    difficulty = _BOWLING_DIFFICULTY[bowl]
    pressure = bounded((ctx.required_rate - cfg["phase_rates"][ctx.phase]) / 6, 0, 1) if ctx.target else 0.0
    danger = meta["danger"]
    delivery, bat_execution, bowl_execution = execution(ctx, meta, attack, difficulty)
    beaten, contained, punished, scrappy = delivery
    acceleration = meta["window"] / 9
    freedom = bounded((6 - ctx.wickets) / 6)
    late_attack = acceleration ** 2 * freedom
    middle_mix = (2 <= meta["window"] <= 7) * (ctx.bowling_family == "spin") * (bowl == "mixed")
    squeeze = bounded((ctx.wickets - 3) / 7) * (1 - pressure)
    depth = x.get("depth", 0.55)
    grace = cfg["repeat_grace"]
    bat_read = bounded((x["bat_repeat"] + 1 - grace) / 5) if x["last_bat"] == bat and attack else 0
    bowl_read = bounded((x["bowl_repeat"] + 1 - grace) / 5) if x["last_bowl"] == bowl and difficulty else 0

    run_log = (bat_run + bowl_run + attack * (0.18 * bat_execution + 0.078 * pressure
               - 0.28 * danger - 0.075 * control - 0.040 * bat_read)
               - 0.17 * difficulty * bowl_execution + 0.026 * bowl_read
               + 0.032 * protection * (danger + squeeze)
               + 0.025 * (bat == "rotate") * (1 - danger + control)
               + attack * (0.23 * (punished - 0.25) + 0.12 * late_attack)
               - 0.055 * middle_mix * (1 - pressure) + 0.025 * (bowl == "balanced") * pressure)
    wkt_log = (bat_risk + bowl_risk + attack * (0.74 * danger - 0.45 * bat_execution
               + 0.18 * squeeze * (1.25 - depth) + 0.10 * bat_read - 0.13 * pressure)
               + difficulty * (0.56 * bowl_execution - 0.10 * bowl_read)
               - protection * (0.26 * danger + 0.10 * squeeze)
               - control * attack * 0.12 + attack * (0.17 * beaten + 0.12 * scrappy)
               - 0.31 * attack * late_attack + 0.10 * middle_mix)
    if x.get("carry") and x["last_bowl"] == "variation" and bat == "rotate":
        run_log += 0.018
    runs = run_expectancy(base) * math.exp(bounded(run_log, -0.34, 0.33))
    share = bounded(boundary_expectancy(base) / run_expectancy(base) + bat_boundary + bowl_boundary
                    + 0.08 * attack * bat_execution - 0.07 * control * attack
                    + 0.065 * attack * (punished - contained), 0.12, 0.83)
    wicket = bounded(base["Wicket"] * math.exp(bounded(wkt_log, -0.99, 1.20)), 0.0025, 0.17)
    extras = bounded(base["Extras"] * (1 + difficulty * (0.14 - 0.30 * bowl_execution)),
                     0.004, 0.16)
    return safeguards(_rate_shape(base, runs, runs * share, wicket, extras), ctx.free_hit, trait_hook)


def safeguards(weights, free_hit, trait_hook):
    if trait_hook is not None:
        amended = trait_hook(dict(weights)) or weights
        weights = {k: bounded(amended.get(k, weights[k]), weights[k] * 0.58, weights[k] * 1.65)
                   if math.isfinite(amended.get(k, weights[k])) else weights[k] for k in OUTCOMES}
    if free_hit:
        allowed = weights["Wicket"] * 0.10
        weights["Dot"] += weights["Wicket"] - allowed
        weights["Wicket"] = allowed
    total = sum(weights.values())
    return {k: weights[k] / total for k in OUTCOMES}
