"""Confidence, rhythm and stamina: how a Mini Test's players are feeling.

Three meters, 0 to 100, that belong to one player in one Test:

* **Confidence** (batters). Starts low, because everybody is nervous on nought.
  Runs build it, dots drain it, and how fast depends on the approach: a blocked
  ball is a win for a defensive batter and a failure for one who is swinging.
* **Rhythm** (bowlers). Dots and wickets build it, boundaries break it.
* **Stamina** (bowlers). Spent by bowling, faster for quicks and for attacking
  plans. It comes back with rest: a little each over off, more overnight, and
  most while the side bats. A follow-on allows no such rest, which is its price.

Every meter moves the odds of a ball within the bounded tables below and never
touches a rating. The numbers live in ``view["mtest"]`` for the innings being
played and in ``state["form"]`` between innings, so both survive a restart. A
match saved before meters existed reads as fresh and neutral.

The five-day Classic Test (``services.fiveday_match``) uses the same meters, with
their speed set by how many overs make a day.

Tunables are here. Re-run ``python -m tools.calibrate_mtest`` and
``python -m tools.calibrate_fiveday`` after any change.
"""

from services import fiveday_rules

FULL = 100.0

# ── batters ──────────────────────────────────────────────────────────

#: Where a rating of 80 walks in, and how much each rating point adds.
START, START_PER_POINT = 36.0, 0.5
#: Share of a first-innings score's confidence that comes out for the second.
CARRY = 0.2

GAIN = {1: 2.0, 2: 3.0, 3: 4.0, 4: 7.0, 6: 10.0}
#: A ball that brought nothing, by what the batter was trying to do.
#: The last four are the tempos of a five-day Test, where a dot is no failure.
DOT = {"defensive": 1.0, "rotate": -0.5, "balanced": -1.5, "aggressive": -2.5, "ultra": -3.5,
       "dig": 0.9, "steady": 0.4, "positive": -0.8, "attack": -2.0}
BEATEN, DROPPED, PARTNER_OUT = -2.0, -6.0, -7.0
#: How much is lost when play stops for the night: you start again.
OVERNIGHT = 0.25

LOW, HIGH = 32.0, 48.0
NERVY = {"Wicket": 1.22, "Four": 0.86, "Six": 0.80, "Dot": 1.05}
IN_CONTROL = {"Wicket": 0.74, "Four": 1.20, "Six": 1.22, "Dot": 0.93}

# ── bowlers ──────────────────────────────────────────────────────────

NEUTRAL = 50.0
RHYTHM = {0: 3.0, 1: -0.5, 2: -2.0, 3: -3.0, 4: -8.0, 6: -12.0}
STRIKE = 20.0
RHYTHM_PACE = {"mini": 1.6, "classic": 1.0, "grand": 0.6}
IN_RHYTHM = {"Wicket": 1.20, "Four": 0.90, "Six": 0.92, "Dot": 1.05}
OFF_RHYTHM = {"Wicket": 0.85, "Four": 1.12, "Six": 1.10, "Single": 1.03}

#: What an over costs, against a medium pacer's.
STYLE_COST = {"Fast": 1.25, "Fast-medium": 1.15, "Medium-fast": 1.0, "Medium": 1.0}
SPIN_COST = 0.65
PLAN_COST = {"defensive": 0.8, "balanced": 0.95, "mixed": 1.0, "variation": 1.05,
             "aggressive": 1.25}
#: Shares of the missing stamina that a night and an innings off give back.
NIGHT_REST, INNINGS_REST = 0.2, 0.5

#: Stamina where it starts to tell, and where a bowler has nothing left.
TIRES_BELOW, SPENT_AT = 65.0, 15.0
TIRED = {"Wicket": 0.74, "Four": 1.16, "Six": 1.16, "Dot": 0.95}
#: Over five days a bowler can be bowled into the ground. Below ``SPENT_FROM``
#: every over is worse than the last, so nobody bowls one end for two days.
SPENT_FROM = 40.0
SPENT = {"Wicket": 0.60, "Four": 1.22, "Six": 1.25, "Single": 1.06, "Dot": 0.95}

#: Meter speed by format, so an innings of any length has the same arc.
#: ``over`` is a medium pacer's stamina for one over, ``rest`` an over off.
PACE = {
    "mini": {"form": 2.5, "over": 34.0, "rest": 4.0},
    "classic": {"form": 1.5, "over": 23.0, "rest": 2.0},
    "grand": {"form": 0.9, "over": 14.0, "rest": 1.0},
}
# A day of any length wears people out and plays them in at the same rate.
# ``dot`` is a bowler's rhythm from one: dots are ordinary over five days.
# ``spent`` turns on the second, steeper stage of tiredness.
for _fmt, _f in fiveday_rules.FORMATS.items():
    _real = fiveday_rules.real_overs(_f["per_day"])
    PACE[_fmt] = {"form": 0.30 * _real, "over": 3.4 * _real, "rest": 0.6 * _real, "dot": 1.5,
                  "spent": True}
    RHYTHM_PACE[_fmt] = 0.45 * _real ** 0.5


def _clamp(value):
    return max(0.0, min(FULL, float(value)))


def _read(view, meter, rid, default):
    return float((view["mtest"].get(meter) or {}).get(str(rid), default))


def _write(view, meter, rid, value):
    view["mtest"].setdefault(meter, {})[str(rid)] = round(_clamp(value), 3)


def _player(view, side, rid):
    return next((p for p in view.get(side) or () if str(p["roster_id"]) == str(rid)), {})


# ── reading the meters ───────────────────────────────────────────────

def opening_confidence(player):
    return _clamp(START + START_PER_POINT * (float((player or {}).get("bat_rating") or 80) - 80))


def confidence(view, rid):
    return _read(view, "confidence", rid,
                 opening_confidence(_player(view, "batting_order", rid)))


def rhythm(view, rid):
    return _read(view, "rhythm", rid, NEUTRAL)


def stamina(view, rid):
    return _read(view, "stamina", rid, FULL)


def confidence_label(value):
    return ("Nervy" if value < LOW else "Finding feet" if value < HIGH else
            "In control" if value < 75 else "On fire")


def rhythm_label(value):
    return ("Struggling" if value < 35 else "Steady" if value < 65 else
            "In rhythm" if value < 85 else "Unplayable")


def stamina_label(value):
    return ("Fresh" if value >= 80 else "Warm" if value >= TIRES_BELOW else
            "Tiring" if value >= 30 else "Spent")


def bar(value):
    """Five blocks. A player with anything left never shows an empty bar."""
    full = max(1 if value > 0 else 0, min(5, int(value / 20 + 0.5)))
    return "▰" * full + "▱" * (5 - full)


# ── what they do to a ball ───────────────────────────────────────────

def tired_tables(fmt, value):
    """What this much stamina does to a bowler, as :func:`tables` gives it."""
    out = [(TIRED, min(1.0, max(0.0, (TIRES_BELOW - value) / (TIRES_BELOW - SPENT_AT))))]
    if PACE[fmt].get("spent"):
        out.append((SPENT, max(0.0, (SPENT_FROM - value) / SPENT_FROM)))
    return out


def tables(view, striker_rid, bowler_rid):
    """``[(multipliers, strength 0..1), ...]`` for one ball."""
    c, r = confidence(view, striker_rid), rhythm(view, bowler_rid)
    return [
        (NERVY, max(0.0, (LOW - c) / LOW)),
        (IN_CONTROL, max(0.0, (c - HIGH) / (FULL - HIGH))),
        (OFF_RHYTHM, max(0.0, (NEUTRAL - r) / NEUTRAL)),
        (IN_RHYTHM, max(0.0, (r - NEUTRAL) / NEUTRAL)),
        *tired_tables(view["mtest"]["fmt"], stamina(view, bowler_rid)),
    ]


# ── moving them ──────────────────────────────────────────────────────

def over_cost(view, bowling_type, is_spin, plan):
    style = SPIN_COST if is_spin else STYLE_COST.get(bowling_type, 1.0)
    return PACE[view["mtest"]["fmt"]]["over"] * style * PLAN_COST.get(plan, 1.0)


def after_ball(view, striker_rid, partner_rid, bowler_rid, *, runs, out_rid=None,
               bowlers_wicket=False, off_bat=True, beaten=False, dropped=False,
               approach=None, cost=0.0):
    """One legal ball has been bowled. ``out_rid`` is whoever was dismissed."""
    pace = PACE[view["mtest"]["fmt"]]["form"]
    if out_rid is not None:
        stays = partner_rid if str(out_rid) == str(striker_rid) else striker_rid
        _write(view, "confidence", stays, confidence(view, stays) + PARTNER_OUT)
    elif off_bat:
        now = confidence(view, striker_rid)
        if runs:
            # The nearer the top, the harder it is to feel any better.
            step = GAIN.get(runs, GAIN[6] if runs > 6 else GAIN[4]) * (1.3 - now / FULL)
        else:
            step = DOT.get(approach, DOT["balanced"])
        step += BEATEN * bool(beaten) + DROPPED * bool(dropped)
        if step < 0:                       # and the nearer the floor, the less to lose
            step *= 0.3 + 0.7 * min(1.0, now / START)
        _write(view, "confidence", striker_rid, now + step * pace)
    if bowlers_wicket:
        step = STRIKE
    elif out_rid is not None or not off_bat:
        step = 0.0
    else:
        step = RHYTHM.get(runs, RHYTHM[6] if runs > 6 else RHYTHM[4])
        if not runs:
            step = PACE[view["mtest"]["fmt"]].get("dot", step)
        step *= RHYTHM_PACE.get(view["mtest"]["fmt"], 1.0)
    _write(view, "rhythm", bowler_rid, rhythm(view, bowler_rid) + step)
    _write(view, "stamina", bowler_rid, stamina(view, bowler_rid) - cost / 6)


def before_over(view):
    """Remember the meters, so the next card can say which way they moved."""
    mt = view["mtest"]
    mt["form_was"] = {k: dict(mt.get(k) or {}) for k in ("confidence", "rhythm", "stamina")}


def change(view, meter, rid):
    """Whole points a meter moved in the last over, 0 when it was not in play."""
    now = (view["mtest"].get(meter) or {}).get(str(rid))
    was = ((view["mtest"].get("form_was") or {}).get(meter) or {}).get(str(rid))
    return round(now) - round(was) if now is not None and was is not None else 0


def moved(view, meter, rid):
    """That change as `` ▲3``, or an empty string when there was none."""
    step = change(view, meter, rid)
    return f" ▲{step}" if step > 0 else f" ▼{-step}" if step < 0 else ""


def _rest(meters, share=0.0, points=0.0, skip=None):
    for rid, value in meters.items():
        if rid != str(skip):
            meters[rid] = round(_clamp(value + points + (FULL - value) * share), 3)


def after_over(view, bowler_rid):
    """Everyone but the bowler gets an over off."""
    _rest(view["mtest"].setdefault("stamina", {}),
          points=PACE[view["mtest"]["fmt"]]["rest"], skip=bowler_rid)


def overnight(view, rest=NIGHT_REST, lost=OVERNIGHT):
    """Stumps: bowlers sleep it off, batters have to play themselves in again."""
    mt = view["mtest"]
    _rest(mt.setdefault("stamina", {}), share=rest)
    for rid, value in (mt.get("confidence") or {}).items():
        start = opening_confidence(_player(view, "batting_order", rid))
        if value > start:
            mt["confidence"][rid] = round(value - (value - start) * lost, 3)


# ── between innings ──────────────────────────────────────────────────

def open_innings(state, view, bat_idx, bowl_idx):
    """Hand each side what it brought from its earlier innings."""
    form = state.get("form") or [{}, {}]
    bat, bowl = form[bat_idx], form[bowl_idx]
    start = {}
    for p in view["batting_order"]:
        base, before = opening_confidence(p), (bat.get("confidence") or {}).get(str(p["roster_id"]))
        start[str(p["roster_id"])] = round(
            base + max(0.0, before - base) * CARRY if before is not None else base, 3)
    view["mtest"].update(
        confidence=start, stamina=dict(bowl.get("stamina") or {}),
        rhythm={rid: round((v + NEUTRAL) / 2, 3) for rid, v in (bowl.get("rhythm") or {}).items()})


def rest_side(state, idx, share):
    """Give the bowlers of a side that is not in the field ``share`` of it back."""
    _rest(state.setdefault("form", [{}, {}])[idx].setdefault("stamina", {}), share=share)


def close_innings(state, view, bat_idx, bowl_idx, rest=INNINGS_REST):
    """Keep the meters, and rest the attack that has been batting."""
    form = state.setdefault("form", [{}, {}])
    mt = view["mtest"]
    form[bat_idx]["confidence"] = dict(mt.get("confidence") or {})
    form[bowl_idx].update(stamina=dict(mt.get("stamina") or {}),
                          rhythm=dict(mt.get("rhythm") or {}))
    rest_side(state, bat_idx, rest)
