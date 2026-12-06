"""Adapter from the standalone scorecard's state to the shared ODI V2 model."""
from engine.realism import odi, odi_v2
from engine.realism.context import BallContext
from engine.realism.styles import bowling_family
from engine.sim import outcome, weather as weather_mod
from engine.sim.time_of_day import dew_intensity

_BATTING = ("defensive", "rotate", "balanced", "aggressive", "ultra")
_BOWLING = ("defensive", "balanced", "mixed", "variation", "aggressive")


def context(match, inn, bowler):
    batter = inn.batters[inn.striker]
    card = inn.raw_bat[batter.id]
    opponent = inn.raw_bowl[bowler.id]
    stat = inn.bat[batter.id]
    over, ball = divmod(inn.legal_balls, 6)
    total = inn.max_overs * 6
    weather = match.weather
    cond = match.conditions(inn, over, "A" if over % 2 == 0 else "B")
    name = ("Light Rain Earlier" if match.rained else "Hot and Dry"
            if weather_mod.is_hot(weather, match.cfg) else "Overcast" if weather.cloud_cover >= 68
            else "Partly Cloudy" if weather.cloud_cover >= 40 else "Clear and Sunny")
    spin = bowling_family(bowler.style) == "spin"
    future = inn.batters[inn.next_in:]
    depth = sum(float(inn.raw_bat[p.id].get("bat_rating") or 50) for p in future) / (100 * len(future)) if future else 0
    work = odi.workload(inn.odi_history, inn.number, over + 1, bowler.id,
                        inn.bowl[bowler.id]["balls"], spin, match.odi_settings)
    return BallContext(
        format_name="ODI", over=over, ball_in_over=ball, innings=inn.number,
        innings_balls=total, balls_bowled=inn.legal_balls, runs=inn.runs, wickets=inn.wkts,
        target=inn.target, bat_rating=float(card.get("bat_rating") or card.get("rating") or 50),
        bowl_rating=float(opponent.get("bowl_rating") or 40), bat_style=batter.bat_hand,
        bowl_hand=opponent.get("bowl_hand") or "Right", bowl_style=bowler.style,
        bowling_type=bowler.style or "Medium-fast", batter_runs=stat["runs"], balls_faced=stat["balls"],
        batting_position=stat["position"], pitch=match.pitch,
        pitch_wear=min(1.0, (inn.legal_balls + (match.innings[0].legal_balls if inn.number == 2 else 0)) / 600),
        dew=dew_intensity(cond, match.cfg), free_hit=inn.free_hit,
        extra={"workload": work, "weather": name, "humidity": odi_v2.bounded((weather.humidity - 40) / 55),
               "wind": odi_v2.bounded(weather.wind_kph / 35), "stand": inn.odi_stand_balls, "depth": depth,
               "recent_wickets": sum(0 <= inn.legal_balls - mark <= 18 for mark in inn.odi_wickets[-3:]),
               "dots": inn.odi_dots, "chemistry": 0.0, "fielding": inn.odi_fielding,
               "bat_repeat": inn.odi_bat_repeat, "bowl_repeat": inn.odi_bowl_repeat,
               "last_bat": inn.odi_bat, "last_bowl": inn.odi_bowl, "carry": 0,
               "batter_name": batter.name, "bowler_name": bowler.name},
    )


def plans(match, inn, over_idx):
    """Choose simultaneous intents from public expectations and reserve future overs."""
    from services.odi_approach import _reserve_score

    cfg = match.odi_settings
    remaining = inn.max_overs - over_idx - 1
    quotas = tuple(max(0, match._quota_left(inn, b)) for b in inn.bowlers)
    qualities = [float(inn.raw_bowl[b.id].get("bowl_rating") or 40) for b in inn.bowlers]
    preferred = tuple(sorted(range(len(qualities)), key=lambda i: -qualities[i])[:3])
    reserve_need = round(inn.max_overs * 0.2) if over_idx < inn.max_overs * 0.8 else 0
    best = None
    for i, bowler in enumerate(inn.bowlers):
        if bowler.id == inn.prev_bowler or not quotas[i] or not match._feasible(inn, bowler, remaining):
            continue
        ctx = context(match, inn, bowler)
        base, _, meta = odi.baseline(ctx, cfg)
        rate_pressure = max(0.0, (ctx.required_rate or 0) - 6)
        price = (3.4 + 0.32 * ctx.balls_remaining / 6 + 2.5 * (1 - ctx.extra["depth"]))
        price *= (1 + max(0, ctx.wickets - 4) * 0.12) / (1 + 0.14 * rate_pressure)

        def utility(bat, bowl):
            p = odi.approach_distribution(base, ctx, cfg, bat, bowl, meta=meta)
            runs, wickets = odi.expectations(p, ctx, cfg)
            return 6 * (runs - price * wickets)

        # Bowling makes its pick against a neutral batting prior. The batting
        # captain evaluates its own prior, independent of the actual bowling plan.
        bowl = min(_BOWLING, key=lambda pick: utility("balanced", pick))
        score = -utility("balanced", bowl) + _reserve_score(
            quotas, i, remaining, preferred, reserve_need, max(1, match._bowler_quota() // 2)) * 0.18
        if best is None or score > best[0]:
            bat = max(_BATTING, key=lambda pick: utility(pick, "balanced"))
            best = (score, bowler, bat, bowl)
    if best is None:
        raise odi.ODIUnavailable("The ODI innings lacks a legal bowling allocation.")
    return best[1:]


def delivery(match, inn, bowler, bat, bowl, rng):
    cfg = match.odi_settings
    ctx = context(match, inn, bowler)
    base, node, meta = odi.baseline(ctx, cfg)
    dist = odi.approach_distribution(base, ctx, cfg, bat, bowl, meta=meta)
    data = odi.sample(dist, ctx, cfg, rng, node, meta, bat)
    extra = data.get("extra_type")
    extras = data.get("odi_extras", 0)
    bat_runs = data.get("odi_bat_runs", data["runs"])
    byes = data.get("odi_byes", 0)
    kind = data.get("wicket_type")
    if extra == "Byes":
        extra = "Bye"
    if kind and ctx.target is not None and ctx.runs + bat_runs + extras >= ctx.target:
        kind = None
        if not extra:
            bat_runs = ctx.target - ctx.runs
    crossed = ((bat_runs + byes + (max(0, extras - 1) if extra == "Wide" else 0))
               if extra else bat_runs)
    return outcome.BallResult(
        data["odi_outcome"], runs=bat_runs, extra_type=extra, extra_runs=extras,
        legal=extra not in ("Wide", "No Ball"), wicket_type=kind, crossed_runs=crossed,
        non_striker_out=bool(data.get("run_out_non_striker")) if kind else None,
        crossed_on_wicket=bool(data.get("run_out_crossed")),
        uncharged_extras=byes if extra in ("Wide", "No Ball") else extras,
    )
