"""The AI captain's *brain*: a game-theoretic model of one over of Approach cricket.

``services.bot_captain`` used to decide with hand-written weight tables — "it is
the death, so bowl Mixed more often". Tables like that are strong-ish on average
and hopeless in the specific: they never look at what an approach actually *does*
to the ball-outcome odds, and once a human works out the table the bot is solved
for good. That is exactly the complaint this module answers.

What happens here instead, every time the bot has to pick an approach:

1. **Model the next over for real.** :func:`ball_probabilities` rebuilds the
   per-ball outcome odds the way ``engine.ball_outcome`` does — the pitch's
   scoring matrix, the batter-vs-bowler rating gap, the powerplay/death boosts,
   how set the striker is — and then applies the *actual*
   ``engine.approach_modifiers`` multipliers. So the model of "what does Ultra
   Attack into Variation do" is the engine's own arithmetic, not a guess.

2. **Score the resulting over properly.** :func:`over_distribution` convolves
   those per-ball odds into the joint distribution of (runs, wickets) for the
   whole over, and :func:`over_value` turns that into one number:

     • chasing → the *win probability* of the position the over leaves behind
       (:func:`chase_win_prob`), so the endgame is played on win%, not on vibes;
     • batting first → runs minus the true price of the wickets it risks, where
       that price comes from how many balls the remaining wickets can actually
       survive (:func:`wicket_cost`) rather than a fixed penalty.

3. **Treat the over as what it is — a simultaneous, hidden-information game.**
   Both captains lock their approach in without seeing the other's, which makes
   each over a 5×5 zero-sum matrix game. :func:`solve_zero_sum` solves it with
   regret matching, giving the Nash mixed strategy. Playing that mix is what
   makes the bot *unexploitable*: there is no fixed counter to it, and it never
   picks one approach "most of the time" unless the situation genuinely has a
   dominant answer.

4. **Punish a readable opponent.** When the human's own picks show a pattern,
   :func:`best_response` computes the maximum-exploitation reply and
   ``bot_captain`` blends it in — capped, so the bot gains from reading you
   without ever becoming readable itself.

Everything is pure: state dict in, numbers out. No Telegram, no DB, no globals
beyond a small memo cache, so it is all directly unit-testable.
"""

import logging
import math

from engine.approach_modifiers import (
    BATTING_APPROACHES, BOWLING_APPROACHES, apply_approach_modifiers, batting_matchup_delta,
)
from engine.ball_outcome import (DEFAULT_SCORING_MATRIX, PITCH_SCORING_MATRIX,
                                 get_pitch_run_multiplier,
                                 get_pitch_wicket_multiplier)
from engine import ground_config, pitch_registry
from engine import batter_confidence
from engine import field_settings
from engine.realism import win_probability
from engine.realism import odi, odi_v2
from services import odi_approach
from services import cipl_match
from services import ispl_engine

logger = logging.getLogger(__name__)

BAT_KEYS = [k for k, _e, _l in BATTING_APPROACHES]
BOWL_KEYS = [k for k, _e, _l in BOWLING_APPROACHES]

# Runs each outcome puts on the board. Extras is scored as a single (the engine
# samples wides/no-balls/byes around that mean) and a Wicket scores nothing.
RUN_VALUE = {"Dot": 0, "Single": 1, "Double": 2, "Three": 3,
             "Four": 4, "Six": 6, "Wicket": 0, "Extras": 1}

# Phase windows, scaled for short formats so a 5-over game still has all three.
# The windows themselves live in ``cipl_match`` — the bot has to reason about
# the same powerplay the engine bowls — and are re-exported here because
# ``bot_captain`` and the tests read them off this module.
POWERPLAY_UNITS = cipl_match.FORMAT_SPECS["T20"]["powerplay_units"]
DEATH_UNITS = cipl_match.DEATH_UNITS

# Par scoring rate for a T20 innings, in runs per ball — the yardstick the
# value model measures a projected over against.
PAR_RPB = 8.0 / 6.0

# Balls each remaining wicket is worth, from the last recognised batter down to
# the number eleven. Read from the *end*: two wickets in hand is 7 + 5 = 12
# balls of survival, ten wickets is a full innings' worth. This is what makes a
# wicket cheap at 20/0 and ruinous at 150/8.
_WICKET_SURVIVAL = (22, 20, 18, 17, 15, 13, 11, 9, 7, 5)

# A wicket always costs something even with the shed full: a new batter starts
# again, and the engine's own "fresh batter" penalties bite for a few balls.
NEW_BATTER_COST = 5.0

# Standard deviation of runs per ball in T20 — drives how much a chase can
# swing over the balls that are left.
SIGMA_BALL = 1.75

# ── Ball-model coefficients, fitted against the engine ────────────────
# Not invented: these were least-squares fitted to ~170 situations sampled
# straight out of ``cipl_match.simulate_over`` (four pitches × seven rating
# match-ups × three phases × fresh/settled striker, 500 overs each), which is
# why the model tracks the real thing to about 14% RMS across a run-rate range
# from 2.9 to 20 an over. Re-fit them if the engine's scoring is retuned.
#
# The rating gap that drives everything. Batting and bowling ratings turn out to
# matter almost equally, which is not what the old hand-written tables assumed.
EDGE_BAT_WEIGHT = 0.768
EDGE_BOWL_WEIGHT = 0.712

# How hard each outcome responds to that gap. Sixes are wildly rating-sensitive
# (a mismatch is worth more than 7 e-folds of six probability), boundaries less
# so, and wickets swing the other way.
EDGE_FOUR = 3.91
EDGE_SIX = 7.76
EDGE_RUNNING = 2.03      # singles / twos / threes
EDGE_DOT = -2.54
EDGE_WICKET = -2.40

# Phase effects, as the engine actually produces them. The powerplay one is the
# surprise: net of everything the engine does, boundaries are *harder* in the
# first six than in the middle, so a captain who attacks on principle in the
# powerplay is wrong.
PP_BOUNDARY, PP_WICKET = 0.753, 0.672
DEATH_BOUNDARY, DEATH_WICKET = 2.02, 1.48

# A batter who has not got their eye in: boundaries roughly halve, but they are
# barely more likely to get out than a settled one — also not what the old
# tables assumed.
FRESH_BOUNDARY, FRESH_WICKET = 0.556, 1.06
FRESH_BALLS = 6

# A settled batter who is timing it.
SET_BOUNDARY, SET_WICKET = 1.12, 0.90
SET_BALLS, SET_STRIKE_RATE = 15, 130

# Regret-matching iterations for the 5×5 solve. 400 is comfortably enough for a
# matrix this small and costs well under a millisecond.
RM_ITERS = 400

# ════════════════════════════════════════════════════════════════════
# Match-reading helpers (shared with services.bot_captain)
# ════════════════════════════════════════════════════════════════════

def total_units(state):
    """Overs (or 5-ball sets) in this innings — 20 unless the format says else."""
    try:
        return max(1, int((state or {}).get("overs") or 20))
    except (TypeError, ValueError):
        return 20


def current_unit(state):
    """The over about to be bowled, 1-based."""
    try:
        return max(1, int((state or {}).get("current_over") or 1))
    except (TypeError, ValueError):
        return 1


def phase(state):
    """``"powerplay"`` / ``"middle"`` / ``"death"`` for the upcoming over.

    Delegates to ``cipl_match.approach_phase`` so the phase the bot plans for is
    always the phase the over is actually bowled in — including The Hundred,
    whose powerplay is five sets rather than six.
    """
    return cipl_match.approach_phase(state)


def units_left(state):
    """Overs still to be bowled this innings, counting the upcoming one."""
    return max(0, total_units(state) - current_unit(state) + 1)


def death_units_left(state):
    """How many of the remaining overs fall in the death phase."""
    total = total_units(state)
    death = DEATH_UNITS if total >= 20 else max(1, round(total * 0.2))
    first_death_over = total - death + 1
    return max(0, total - max(current_unit(state), first_death_over) + 1)


def rating(player, *keys, default=50.0):
    """First usable numeric rating on ``player``, else ``default``."""
    for key in keys:
        try:
            value = (player or {}).get(key)
        except AttributeError:
            return default
        if value in (None, ""):
            continue
        try:
            return float(value)
        except (TypeError, ValueError):
            continue
    return default


def striker(state):
    """The batter on strike, or ``{}`` when the order cannot be read."""
    order = (state or {}).get("batting_order") or []
    idx = (state or {}).get("striker_idx", 0) or 0
    if 0 <= idx < len(order):
        return order[idx]
    return {}


def striker_form(state):
    """``(balls_faced, strike_rate)`` for the batter on strike."""
    bat = striker(state)
    stats = ((state or {}).get("bat_stats") or {}).get(str(bat.get("roster_id")), {})
    balls = int(stats.get("balls", 0) or 0)
    runs = int(stats.get("runs", 0) or 0)
    return balls, (runs / balls * 100.0) if balls else 0.0


def _striker_stats(state):
    rid = striker(state).get("roster_id")
    stats = (state or {}).get("bat_stats") or {}
    return stats.get(str(rid), stats.get(rid, {}))


def wickets_lost(state):
    """Wickets the batting side has already lost this innings."""
    try:
        return int((state or {}).get("total_wickets") or 0)
    except (TypeError, ValueError):
        return 0


def wickets_in_hand(state):
    """Wickets the batting side has left — the scarce resource the value model
    prices every aggressive approach against."""
    try:
        limit = int((state or {}).get("wicket_limit") or 10)
    except (TypeError, ValueError):
        limit = 10
    return max(0, limit - wickets_lost(state))


def _balls_left(state):
    """Legal balls remaining in the innings, falling back to whole overs."""
    try:
        return max(0, cipl_match.total_balls(state) - cipl_match.balls_bowled(state))
    except Exception:
        return max(0, units_left(state) * 6)


def _innings_balls(state):
    """Legal balls in a full innings of this format."""
    try:
        return max(1, int(cipl_match.total_balls(state)))
    except Exception:
        return max(1, total_units(state) * _balls_per_unit(state))


def _realism_objective(state):
    """Should the first-innings objective be win probability?

    Only when the realism ball model is actually deciding the deliveries, so
    the captain is never optimising against a different engine than the one
    bowling at it. Any failure resolves to the legacy objective.
    """
    try:
        fmt = cipl_match._fmt_to_engine_fmt(None, total_units(state))
        return cipl_match.uses_t20_realism(state or {}, fmt)
    except Exception:
        return False


def _balls_per_unit(state):
    """6 for T20, 5 for The Hundred — how long the over being modelled is."""
    try:
        return max(1, int(cipl_match.balls_per_unit(state)))
    except Exception:
        return 6


# ════════════════════════════════════════════════════════════════════
# The ball model — what one delivery actually looks like
# ════════════════════════════════════════════════════════════════════

def match_up_edge(state, bowler=None):
    """The batter-vs-bowler rating gap that drives the whole ball model.

    Positive means the batter is on top. Both ratings carry almost the same
    weight, which is the fitted answer rather than an assumed one.
    """
    bat = striker(state)
    bowl = bowler if bowler is not None else ((state or {}).get("current_bowler") or {})
    bat_rating = rating(bat, "bat_rating", "rating", default=50.0)
    if bowl:
        bat_rating = max(1.0, min(100.0, bat_rating + batting_matchup_delta(bat, _bowling_type(bowl))))
    bat_rating += batter_confidence.experience_bonus(
        bat_rating, _striker_stats(state).get("balls", 0))
    bowl_rating = rating(bowl, "bowl_rating", default=60.0) if bowl else 60.0
    raw = (EDGE_BAT_WEIGHT * bat_rating - EDGE_BOWL_WEIGHT * bowl_rating) / 100.0
    return max(-1.4, min(1.4, raw))


def _bowling_type(bowler):
    """The engine's bowling-type name for *bowler* (defaults to medium pace)."""
    return cipl_match.approach_bowling_type(bowler)


def _pitch_matrix(pitch, bowler=None, reference=None):
    """The surface's per-ball odds as this bowler will find them.

    The scoring matrix alone is only a third of the pitch model. ``ball_outcome``
    also multiplies every non-wicket bucket by the surface's run factor and the
    Wicket bucket by what the surface pays *this kind of bowler*, then
    renormalises — and between them those two decide how often a wicket falls.
    Reading the matrix on its own left the solver judging every surface as if it
    took wickets at one rate from everybody, so it could not tell that a seamer
    on a green top is a different proposition from a spinner on the same pitch,
    and priced a wicket-buying plan identically on a green top and on a road.
    """
    pinned = ground_config.get_scoring_matrix(pitch, config=reference) if reference else None
    base = dict(pinned or PITCH_SCORING_MATRIX.get(pitch) or DEFAULT_SCORING_MATRIX)
    run_factor = get_pitch_run_multiplier(pitch, config=reference) or 1.0
    wicket_factor = get_pitch_wicket_multiplier(pitch, _bowling_type(bowler), config=reference) or 1.0
    scaled = {k: (v * wicket_factor if k == "Wicket" else v * run_factor)
              for k, v in base.items()}
    total = sum(scaled.values()) or 1.0
    return {k: v / total for k, v in scaled.items()}


def _realism_context(state, bowler=None):
    """A realism BallContext built from live match state, or None.

    Returns None unless the realism model is actually driving this match, so
    the legacy estimator below stays the default. When it is, the bot reasons
    over the SAME distribution the engine samples (Fairness fix 9), rather than
    a rating-gap fit that was tuned to the legacy engine.
    """
    if odi_approach.is_odi(state):
        return odi_approach.context(state, bowler)
    try:
        fmt = cipl_match._fmt_to_engine_fmt(None, total_units(state))
        if not cipl_match.uses_t20_realism(state or {}, fmt):
            return None
        from engine.realism.context import BallContext
        from services.cipl_match import approach_bowling_type
        bowl = bowler if bowler is not None else ((state or {}).get("current_bowler") or {})
        strik = striker(state) or {}
        balls_faced, _sr = striker_form(state)
        innings = int(state.get("innings") or 1)
        bpu = _balls_per_unit(state)
        innings_balls = _innings_balls(state)
        bowled = innings_balls - _balls_left(state)
        return BallContext(
            format_name=getattr(fmt, "name", "T20") or "T20",
            over=max(0, bowled // bpu), innings=innings,
            balls_per_over=bpu, innings_balls=innings_balls,
            runs=int(state.get("total_runs") or 0),
            wickets=int(state.get("total_wickets") or 0),
            balls_bowled=max(0, bowled),
            target=int(state["target"]) if state.get("target") else None,
            bat_rating=rating(strik, "bat_rating", "rating", default=60.0),
            bowl_rating=rating(bowl, "bowl_rating", default=60.0),
            bat_style=str(strik.get("bat_hand") or strik.get("bat_style") or "Right"),
            bowl_style=str(bowl.get("bowl_style") or ""),
            bowl_hand=str(bowl.get("bowl_hand") or "Right"),
            bowling_type=approach_bowling_type(bowl),
            balls_faced=int(balls_faced or 0),
            pitch=str(state.get("pitch_type") or "Even"),
            competition=(state.get("event_realism_profile") or {}).get("competition"))
    except Exception:
        return None


def ball_probabilities(state, bowler=None):
    """Per-ball outcome probabilities *before* either captain's approach.

    In realism mode this is the realism engine's own baseline-plus-conditions
    distribution for the live context, so the solver ranks the 25 match-ups
    over exactly the probabilities the engine will sample. Otherwise it is the
    legacy compact stand-in: the pitch's scoring matrix tilted by the fitted
    rating gap, the phase effects the engine produces, and how set the
    striker is — close enough that the match-ups rank the way they play out.
    """
    if odi_approach.is_odi(state):
        return odi_approach.probabilities(odi_approach.delivery_model(state, bowler))
    _rctx = _realism_context(state, bowler)
    if _rctx is not None:
        try:
            from engine.realism.outcome_distribution import build as _rbuild
            # No approach here — approach_probabilities adds it, mirroring the
            # live split between the baseline/conditions and the approach layer.
            profile = (state or {}).get("event_realism_profile")
            return _normalized(_rbuild(_rctx, cfg=profile["tuning"] if profile else None,
                                       reference=profile["reference"] if profile else None, apply_tactics=False))
        except Exception:
            pass  # fall through to the legacy estimate

    pitch = pitch_registry.normalise((state or {}).get("pitch_type"))
    bowl = bowler if bowler is not None else ((state or {}).get("current_bowler") or {})
    base = _pitch_matrix(pitch, bowl, (state or {}).get("ground_reference"))

    edge = match_up_edge(state, bowler)
    mult = {
        "Four": math.exp(EDGE_FOUR * edge),
        "Six": math.exp(EDGE_SIX * edge),
        "Single": math.exp(EDGE_RUNNING * edge),
        "Double": math.exp(EDGE_RUNNING * edge),
        "Three": math.exp(EDGE_RUNNING * edge),
        "Dot": math.exp(EDGE_DOT * edge),
        "Wicket": math.exp(EDGE_WICKET * edge),
    }

    ph = phase(state)
    if ph == "powerplay":
        mult["Four"] *= PP_BOUNDARY
        mult["Six"] *= PP_BOUNDARY
        mult["Wicket"] *= PP_WICKET
    elif ph == "death":
        mult["Four"] *= DEATH_BOUNDARY
        mult["Six"] *= DEATH_BOUNDARY
        mult["Wicket"] *= DEATH_WICKET

    balls_faced, sr = striker_form(state)
    if balls_faced < FRESH_BALLS:
        mult["Four"] *= FRESH_BOUNDARY
        mult["Six"] *= FRESH_BOUNDARY
        mult["Wicket"] *= FRESH_WICKET
    elif balls_faced >= SET_BALLS and sr >= SET_STRIKE_RATE:
        mult["Four"] *= SET_BOUNDARY
        mult["Six"] *= SET_BOUNDARY
        mult["Wicket"] *= SET_WICKET

    bowl = bowler if bowler is not None else ((state or {}).get("current_bowler") or {})
    if bowl and cipl_match.is_part_time_bowler(bowl):
        mult["Wicket"] *= 0.80
        mult["Four"] *= 1.15
        mult["Six"] *= 1.15

    probs = {k: max(0.0, v * mult.get(k, 1.0)) for k, v in base.items()}
    # Use the same recent-execution signal the live over consumes, so the
    # captain's projected over does not ignore a batter being tied down.
    probs = batter_confidence.apply(probs, _striker_stats(state))
    chase = _chase(state) or {}
    probs = batter_confidence.rotate_after_long_innings(probs, balls_faced, chase.get("rrr", 0.0))
    return _normalized(probs)


def _normalized(probs):
    """Scale weights to sum to 1, falling back to uniform on a degenerate set."""
    total = sum(probs.values())
    if total <= 0:
        return {k: 1.0 / len(probs) for k in probs}
    return {k: v / total for k, v in probs.items()}


def approach_probabilities(base_probs, bat_approach, bowl_approach, bowler_rating,
                           context=None, realism_baseline=None, realism_tuning=None):
    """``base_probs`` with both captains' approaches applied, renormalised.

    In realism mode the approach shaping comes from
    ``engine.realism.approaches`` — the same priced trade-off the engine
    applies — so the solver sees the real approach effect. ``realism_baseline``
    is the per-outcome baseline to tilt (the engine tilts the smoothed node,
    which ``base_probs`` already approximates). Otherwise the legacy approach
    tables run, exactly as the over will when realism is off.
    """
    if realism_baseline is not None:
        try:
            from engine.realism import approaches as _ra
            mult = _ra.multipliers(bat_approach, bowl_approach, realism_baseline,
                                   bowler_rating=bowler_rating, cfg=realism_tuning)
            return _normalized({k: max(0.0, base_probs.get(k, 0.0) * mult.get(k, 1.0))
                                for k in base_probs})
        except Exception:
            pass
    return _normalized(apply_approach_modifiers(
        base_probs, batting_approach=bat_approach, bowling_approach=bowl_approach,
        bowler_rating=bowler_rating, context=context))


def over_distribution(probs, balls, wkts_available, run_cap=40, floor=1e-7):
    """Joint distribution of ``(runs, wickets)`` for a whole over.

    A straight convolution of ``balls`` independent deliveries, with the innings
    ending — an absorbing state — once ``wkts_available`` wickets have gone, so
    the model never scores runs off a side that is already all out. Branches
    below ``floor`` are dropped: they cannot move the ranking and pruning them
    keeps the whole 5×5 solve comfortably inside a tenth of a second.
    """
    cap_w = max(0, int(wkts_available))
    items = [(k, p) for k, p in probs.items() if p > 0.0]
    dist = {(0, 0): 1.0}
    for _ in range(max(0, int(balls))):
        nxt = {}
        for (runs, wkts), weight in dist.items():
            if wkts >= cap_w:
                nxt[(runs, wkts)] = nxt.get((runs, wkts), 0.0) + weight
                continue
            for outcome, p in items:
                share = weight * p
                if share < floor:
                    continue
                if outcome == "Wicket":
                    key = (runs, wkts + 1)
                else:
                    key = (min(run_cap, runs + RUN_VALUE.get(outcome, 0)), wkts)
                nxt[key] = nxt.get(key, 0.0) + share
        total = sum(nxt.values())
        dist = {k: v / total for k, v in nxt.items()} if total > 0 else dist
    return dist


# ════════════════════════════════════════════════════════════════════
# The value model — what an over is worth
# ════════════════════════════════════════════════════════════════════

def survivable_balls(wkts):
    """Balls the last ``wkts`` wickets can realistically survive.

    Read off the tail of :data:`_WICKET_SURVIVAL`, so the answer shrinks fast as
    a side runs out of recognised batters — which is the whole reason a wicket
    is worth 5 runs at 20/0 and 25 at 150/6.
    """
    w = max(0, min(len(_WICKET_SURVIVAL), int(wkts)))
    if w <= 0:
        return 0
    return sum(_WICKET_SURVIVAL[len(_WICKET_SURVIVAL) - w:])


def _projected_runs(balls, wkts):
    """Runs a side with ``wkts`` in hand can expect from ``balls`` at par tempo."""
    return PAR_RPB * min(max(0, balls), survivable_balls(wkts))


def wicket_cost(state, wkts_hand=None):
    """What the *next* wicket is worth, in runs, right now.

    The marginal loss of batting resource (how many more balls the side could
    have survived with that wicket) plus a flat charge for sending a new batter
    in. Batting first, this is the price the value model makes every aggressive
    approach pay.
    """
    balls = _balls_left(state)
    w = wickets_in_hand(state) if wkts_hand is None else max(0, int(wkts_hand))
    if w <= 0:
        return 0.0
    lost = _projected_runs(balls, w) - _projected_runs(balls, w - 1)
    return NEW_BATTER_COST + max(0.0, lost)


def chase_win_prob(runs_req, balls_left, wkts_hand, edge=0.0):
    """Probability the chasing side gets there from ``runs_req`` off ``balls_left``.

    A normal approximation on the run rate: compare the rate the batting side
    can sustain — capped by how many balls their remaining wickets can actually
    last — against the rate the chase demands, with the spread of a T20 innings
    narrowing as balls run out. That last part is what makes the model play the
    endgame properly: 60 off 60 with wickets in hand is close to a formality,
    while 10 off 6 is still a real contest.
    """
    if runs_req <= 0:
        return 1.0
    if balls_left <= 0 or wkts_hand <= 0:
        return 0.0

    usable = min(balls_left, survivable_balls(wkts_hand))
    if usable <= 0:
        return 0.0

    # Rate a side pushing for a win can hold, scaled by the wickets backing it
    # and by how good this batting line-up is against this attack.
    sustain = 1.55 * min(1.0, 0.72 + 0.028 * wkts_hand) * math.exp(0.45 * edge)
    # Balls the wickets cannot cover are balls that score nothing.
    effective = sustain * (usable / float(balls_left))
    required = runs_req / float(balls_left)

    sigma = SIGMA_BALL / math.sqrt(balls_left)
    z = (effective - required) / max(1e-6, sigma)
    return 1.0 / (1.0 + math.exp(-1.7 * max(-40.0, min(40.0, z))))


def over_value(state, dist, *, chase=None, edge=0.0):
    """Value of an over, from the *batting* side's point of view.

    Chasing, that is the win probability of the position the over leaves behind
    — the only objective that gets a run chase right, because 6 runs an over is
    a triumph at 30 off 60 and a disaster at 30 off 12. Batting first it is the
    expected runs minus what the wickets risked are genuinely worth, with the
    second wicket in an over priced higher than the first.
    """
    hand = wickets_in_hand(state)
    balls = _balls_per_unit(state)

    if chase and chase.get("balls_remaining", 0) > 0:
        req = chase["runs_required"]
        left = chase["balls_remaining"]
        value = 0.0
        for (runs, wkts), p in dist.items():
            if p <= 0:
                continue
            value += p * chase_win_prob(req - runs, left - balls, hand - wkts, edge)
        return value

    if _realism_objective(state):
        # Batting first in realism mode the objective is the same currency as
        # the chase: the win probability of the position the over leaves
        # behind. §10 of the brief — a captain should be maximising the chance
        # of winning, not the runs in the next six balls.
        #
        # This is not a cosmetic change. "Expected runs minus a wicket
        # penalty" is linear in runs, so it values the 180th run of an innings
        # exactly as highly as the 80th; the win-probability objective knows
        # the 180th is worth far more, and that a wicket in the second over
        # costs about 4.5 runs' worth of win probability against 0.3 in the
        # last. That is the difference between a captain who attacks on
        # principle and one who attacks when attacking is right.
        left = _balls_left(state)
        innings_balls = _innings_balls(state)
        edge = float(edge)
        value = 0.0
        for (runs, wkts), p in dist.items():
            if p <= 0:
                continue
            value += p * win_probability.first_innings_win_prob(
                int(state.get("total_runs") or 0) + int(runs),
                max(0, left - balls),
                max(0, hand - int(wkts)),
                innings_balls=innings_balls,
                edge=edge, opponent_edge=-edge)
        return value

    value = 0.0
    for (runs, wkts), p in dist.items():
        if p <= 0:
            continue
        penalty = 0.0
        for i in range(int(wkts)):
            penalty += wicket_cost(state, hand - i)
        value += p * (runs - penalty)
    return value


# ════════════════════════════════════════════════════════════════════
# The over as a 5×5 zero-sum game
# ════════════════════════════════════════════════════════════════════

# Memo of solved overs. One over is one distinct situation, so this is a single
# entry per decision in a live match; it exists so that sampling the same
# position a thousand times (a re-render, or a test) stays instant.
#
# Deliberately unlocked. Callers run this off the event loop via
# ``asyncio.to_thread``, so two matches can touch it at once — but every entry
# is a pure function of its key, so the worst a race can do is recompute a value
# or briefly overshoot the cap. Neither is worth a lock on the decision path.
_SOLVE_CACHE = {}
_SOLVE_CACHE_MAX = 128


def _approach_context(state, bowler=None):
    """The engine's own situational context for the over, or None on failure.

    Sharing ``cipl_match.approach_context`` is the whole point: the bot scores
    the over under the pitch/phase/fatigue/momentum conditions the engine will
    actually bowl it in. A failure here costs the bot those layers, never an
    over — it falls back to the bare approach match-up.
    """
    try:
        return cipl_match.approach_context(state, bowler)
    except Exception:
        logger.exception("bot tactics: could not build the approach context")
        return None


def _context_fingerprint(ctx):
    """The parts of a context that change the payoffs, as a hashable tuple."""
    if not ctx:
        return None
    carry = ctx.get("carry") or {}
    return (ctx.get("pitch"), ctx.get("phase"), ctx.get("bowling_type"),
            ctx.get("bowler_over_index"),
            round(float(ctx.get("partnership_overs") or 0.0), 2),
            ctx.get("batting_momentum"), ctx.get("bowling_momentum"),
            ctx.get("mind_games"), carry.get("name"),
            # Predictability changes the payoffs, so it has to change the cache
            # key too — otherwise the bot keeps serving the matrix from before
            # the opposition had it read, and walks into its own habit.
            ctx.get("bat_repeat"), ctx.get("bowl_repeat"))


def _fingerprint(state, bowler):
    """Everything the payoff matrix depends on, and nothing that it doesn't."""
    if odi_approach.is_odi(state):
        ctx = odi_approach.context(state, bowler)
        cfg = odi.settings(state)
        picked_bowler = bowler if bowler is not None else state.get("current_bowler") or {}
        return ("ODI", state.get("match_id"), cfg["version"], cfg["reference_sha256"],
                ctx.innings, ctx.innings_balls, ctx.balls_bowled, ctx.wickets, ctx.target, ctx.runs,
                ctx.pitch, ctx.dew, ctx.bat_rating, ctx.bowl_rating, ctx.balls_faced,
                ctx.batter_runs, ctx.batting_position, ctx.bat_style, ctx.bowl_style,
                ctx.bowl_hand, ctx.free_hit, tuple(ctx.extra.items()),
                picked_bowler.get("roster_id"), striker(state).get("roster_id"))
    bat = striker(state)
    bowl = bowler if bowler is not None else ((state or {}).get("current_bowler") or {})
    balls_faced, sr = striker_form(state)
    ch = _chase(state)
    return (
        (state or {}).get("match_id"), (state or {}).get("innings"), (state or {}).get("reference_hash"),
        (state or {}).get("event_realism_profile_hash"),
        (state or {}).get("pitch_type"), total_units(state), current_unit(state),
        (state or {}).get("current_ball"), (state or {}).get("ball_format"),
        int((state or {}).get("total_runs") or 0), wickets_lost(state),
        wickets_in_hand(state),
        bat.get("roster_id"), round(rating(bat, "bat_rating", "rating"), 1),
        round(match_up_edge(state, bowler), 4),
        round(batter_confidence.value(_striker_stats(state)), 3),
        (bowl or {}).get("roster_id"), round(rating(bowl, "bowl_rating", default=60.0), 1),
        balls_faced, round(sr, 1),
        None if not ch else (ch["runs_required"], ch["balls_remaining"]),
        _context_fingerprint(_approach_context(state, bowler)),
        # The special overs change what an ISPL over is worth.
        (tuple((state or {}).get("tape_overs") or ()), (state or {}).get("batting_pp"),
         tuple(sorted((str(k), str(v)) for k, v in ((state or {}).get("fifty50") or {}).items())))
        if ispl_engine.is_live(state) else None,
        # So does the field, which both captains can see.
        field_settings.current_key(state, phase(state)) if field_settings.active(state) else None,
    )


def _chase(state):
    """The live chase maths, or ``None`` when this is not a second innings."""
    try:
        return cipl_match.chase(state)
    except Exception:
        return None


def _odi_payoff_matrix(state, bowler):
    model = odi_approach.delivery_model(state, bowler)
    ctx, cfg, _, _, _, _ = model
    hand = wickets_in_hand(state)
    balls = min(6, ctx.balls_remaining)
    edge = math.tanh((ctx.bat_rating - ctx.bowl_rating + 6) / 23)
    remaining = ctx.balls_remaining - balls
    overs_to_bat = ctx.balls_remaining / 6
    depth = state.get("batting_order", [])[min(len(state.get("batting_order", [])), 11 - hand):]
    tail = 1.35 if depth and sum(rating(p, "bat_rating") for p in depth) / len(depth) < 54 else 1.0
    settled_value = 2 * min(1, ctx.balls_faced / 45)
    price = (3.1 + 0.22 * overs_to_bat + settled_value) * tail
    price *= 1.0 + max(0, 5 - hand) * 0.13
    if odi_v2.active(cfg):
        # A long innings turns over several batting positions after a wicket.
        # As resources expire, immediate runs gradually become more valuable.
        price = (3.4 + 0.32 * overs_to_bat + 2.5 * (1 - ctx.extra["depth"])
                 + settled_value) * (1 + max(0, 6 - hand) * 0.12)
    projected = ctx.runs + odi_approach.mean_remaining(ctx.balls_remaining, hand, ctx, cfg, edge=edge)
    par = odi_approach.mean_remaining(ctx.innings_balls, 10, ctx, cfg)
    if projected > par:
        price *= 1 + min(0.12, (projected - par) * 0.002)
    def value(bat, bowl):
        p = odi_approach.probabilities(model, bat, bowl)
        runs, wickets = odi.expectations(p, ctx, cfg)
        if ctx.target is not None and remaining > 0:
            # Approximate the probability change one over ahead by averaging
            # the no-wicket and wicket continuations under the same ODI curve.
            lost = min(1, wickets * balls)
            need = ctx.target - ctx.runs - runs * balls
            chase = odi_approach.win_chance
            win = ((1 - lost) * chase(need, remaining, hand, ctx, cfg, edge)
                   + lost * chase(need, remaining, hand - 1, ctx, cfg, edge))
            return win * 27 + (0.17 + 0.004 * overs_to_bat) * (runs - wickets * price) * balls
        if ctx.target is not None:
            # Actual finish is discrete. This short convolution keeps its
            # scoring tail, rather than treating expected runs as guaranteed.
            distribution = over_distribution(p, balls, hand)
            need = ctx.target - ctx.runs
            return 35 * sum(prob for (r, _), prob in distribution.items() if r >= need)
        return balls * (runs - wickets * price)
    return [[value(bat, bowl) for bowl in BOWL_KEYS] for bat in BAT_KEYS]


def payoff_matrix(state, bowler=None):
    """The 5×5 over payoffs, ``matrix[bat_index][bowl_index]``, batting side's view.

    Every cell is a full simulation of the over under that pair of approaches,
    scored by :func:`over_value`. This is the table the whole tactical layer
    reasons over — and it is rebuilt from the live match situation each time, so
    the same approach is a good idea in one over and a terrible one in the next.
    """
    if odi_approach.is_odi(state):
        return _odi_payoff_matrix(state, bowler)
    if ispl_engine.is_live(state):
        return ispl_engine.state_payoffs(state, bowler)
    base = ball_probabilities(state, bowler)
    bowl = bowler if bowler is not None else ((state or {}).get("current_bowler") or {})
    bowl_rating = rating(bowl, "bowl_rating", default=60.0) if bowl else 60.0
    edge = match_up_edge(state, bowler)
    ctx = _approach_context(state, bowler)
    # In realism mode the approach layer tilts the realism baseline, which
    # `base` already is; passing it switches approach_probabilities onto the
    # realism approach model so the solver and the engine agree.
    _rbase = base if _realism_context(state, bowler) is not None else None
    realism_tuning = (state.get("event_realism_profile") or {}).get("tuning")

    ch = _chase(state)
    hand = wickets_in_hand(state)
    balls = _balls_per_unit(state)

    matrix = []
    for bat_key in BAT_KEYS:
        row = []
        field = field_settings.make_hook(state, phase(state), bat_key)
        for bowl_key in BOWL_KEYS:
            probs = approach_probabilities(base, bat_key, bowl_key, bowl_rating,
                                           context=ctx, realism_baseline=_rbase, realism_tuning=realism_tuning)
            if field:
                probs = _normalized(field(probs))
            dist = over_distribution(probs, balls, hand)
            row.append(over_value(state, dist, chase=ch, edge=edge))
        matrix.append(row)
    return matrix


def field_values(state, bowler=None):
    """``{field: over value}`` for this phase, batting side's view: low is good.

    The batting captain sees the field before choosing, so each one is worth
    what the over is worth once both sides play it well.
    """
    return {key: solved_over({**state, "field_setting": key}, bowler)[3]
            for key in field_settings.PHASE_FIELDS[phase(state)]}


def solved_over(state, bowler=None, iters=RM_ITERS):
    """``(matrix, batting_mix, bowling_mix, value)`` for the upcoming over, memoised.

    The build and the solve are both pure functions of the situation, so they
    are cached together on it. A live match hits this once per over; the cache
    is what keeps sampling the same position repeatedly — a re-render, or a test
    drawing a thousand decisions from one scoreline — effectively free.
    """
    if odi_approach.is_odi(state) and iters == RM_ITERS:
        iters = 48
    key = _fingerprint(state, bowler) + (iters,)
    hit = _SOLVE_CACHE.get(key)
    if hit is not None:
        return hit
    matrix = payoff_matrix(state, bowler)
    bat_mix, bowl_mix, value = solve_zero_sum(matrix, iters=iters)
    if len(_SOLVE_CACHE) >= _SOLVE_CACHE_MAX:
        _SOLVE_CACHE.clear()
    _SOLVE_CACHE[key] = (matrix, bat_mix, bowl_mix, value)
    return _SOLVE_CACHE[key]


# Below this spread the 25 match-ups are effectively the same bet, and any
# "solution" is numerical noise amplified to look like a decision.
DECISIVE_SPAN = 0.02


def matrix_is_decisive(matrix):
    """True when the choice of approach actually changes the over's worth.

    A chase that is already gone, or a target already out of reach, produces a
    payoff matrix where every cell is the same number — win probability 0 or 1
    whatever anybody picks. Solving that returns an arbitrary mix, so callers
    check here first and fall back to their own judgement instead.
    """
    flat = [v for row in (matrix or []) for v in row]
    if len(flat) < 2:
        return False
    span = max(flat) - min(flat)
    scale = max(abs(max(flat)), abs(min(flat)), 1e-9)
    return span > DECISIVE_SPAN and span / scale > 0.005


def _regret_strategy(regret):
    """Regret matching's next mix: play each action in proportion to how much
    not having played it has cost so far. Uniform while nothing has regret yet."""
    pos = [r if r > 0.0 else 0.0 for r in regret]
    total = sum(pos)
    if total <= 0.0:
        return [1.0 / len(regret)] * len(regret)
    return [p / total for p in pos]


def solve_zero_sum(matrix, iters=RM_ITERS):
    """Nash mixed strategies for the over, by regret matching.

    Returns ``(batting_mix, bowling_mix, value)`` — two probability vectors and
    the game's value in the matrix's own units. Regret matching converges to a
    Nash equilibrium of a zero-sum game, and a Nash mix is precisely the thing a
    human opponent cannot find a counter to: any pattern they try to exploit is
    already priced in. It is also, for free, the fix for "the bot always picks
    the same approach" — an equilibrium mixes by construction.
    """
    rows = len(matrix)
    cols = len(matrix[0]) if rows else 0
    if not rows or not cols:
        return [], [], 0.0

    flat = [v for row in matrix for v in row]
    lo, hi = min(flat), max(flat)
    span = (hi - lo) or 1.0
    norm = [[(v - lo) / span for v in row] for row in matrix]

    regret_r = [0.0] * rows
    regret_c = [0.0] * cols
    sum_r = [0.0] * rows
    sum_c = [0.0] * cols
    value = 0.0

    for _ in range(max(1, int(iters))):
        pr = _regret_strategy(regret_r)
        pc = _regret_strategy(regret_c)
        for i in range(rows):
            sum_r[i] += pr[i]
        for j in range(cols):
            sum_c[j] += pc[j]

        # Row (batting) maximises, column (bowling) minimises.
        util_r = [sum(norm[i][j] * pc[j] for j in range(cols)) for i in range(rows)]
        util_c = [-sum(norm[i][j] * pr[i] for i in range(rows)) for j in range(cols)]
        value_r = sum(pr[i] * util_r[i] for i in range(rows))
        value_c = sum(pc[j] * util_c[j] for j in range(cols))
        for i in range(rows):
            regret_r[i] += util_r[i] - value_r
        for j in range(cols):
            regret_c[j] += util_c[j] - value_c
        value = value_r

    # Score the *average* strategies, which are what this returns. ``value``
    # inside the loop is the payoff of the last iterate, and the last iterate of
    # regret matching oscillates — reporting it alongside the averaged mixes
    # would put avoidable noise into the bowler ranking that reads it.
    tr = sum(sum_r) or 1.0
    tc = sum(sum_c) or 1.0
    avg_r = [x / tr for x in sum_r]
    avg_c = [x / tc for x in sum_c]
    value = sum(norm[i][j] * avg_r[i] * avg_c[j]
                for i in range(rows) for j in range(cols))
    return (avg_r, avg_c, lo + span * value)


def best_response(matrix, opponent, *, batting, sharpness=6.0):
    """The reply that exploits a predicted opponent mix, as a soft distribution.

    A hard arg-max would win the most against a *perfectly* predicted opponent
    and be trivially counter-exploited the moment the prediction is wrong, so
    the response is softmaxed over the payoff spread: clearly better answers
    dominate, marginally better ones stay a coin toss.
    """
    rows = len(matrix)
    cols = len(matrix[0]) if rows else 0
    if not rows or not cols:
        return []

    if batting:
        values = [sum(matrix[i][j] * opponent[j] for j in range(cols))
                  for i in range(rows)]
    else:
        values = [-sum(matrix[i][j] * opponent[i] for i in range(rows))
                  for j in range(cols)]

    top = max(values)
    span = top - min(values)
    if span <= 1e-9:
        return [1.0 / len(values)] * len(values)
    scale = span / sharpness
    weights = [math.exp((v - top) / scale) for v in values]
    total = sum(weights)
    return [w / total for w in weights]


# ════════════════════════════════════════════════════════════════════
# Public entry points used by services.bot_captain
# ════════════════════════════════════════════════════════════════════

def tactical_mixes(state, bowler=None):
    """``(batting_mix, bowling_mix, matrix)`` for the upcoming over.

    The two Nash mixes are what the bot plays when it has no read on its
    opponent; ``matrix`` is handed back so the caller can compute a best
    response once it does.
    """
    matrix, bat_mix, bowl_mix, _value = solved_over(state, bowler)
    return bat_mix, bowl_mix, matrix


def exploit_mix(matrix, opponent_probs, *, batting, keys):
    """Best response to a predicted opponent distribution, as a key→prob dict."""
    order = BOWL_KEYS if batting else BAT_KEYS
    vector = [max(0.0, float(opponent_probs.get(k, 0.0))) for k in order]
    total = sum(vector)
    vector = [v / total for v in vector] if total > 0 else [1.0 / len(order)] * len(order)
    response = best_response(matrix, vector, batting=batting)
    return {key: response[idx] for idx, key in enumerate(keys)}


def bowler_edge(state, player):
    """How well this bowler holds up in the upcoming over, in runs conceded.

    The *game value* of the over if this player bowls it — i.e. what the over is
    worth to the batting side once both captains pick optimally. Lower is
    better for the bowling side. Comparing candidates on this instead of on
    ``bowl_rating`` alone is what lets the bot notice that its off-spinner is
    the right answer to *this* batter in *this* phase, even though the quick is
    rated higher.
    """
    _matrix, _bat, _bowl, value = solved_over(state, player, iters=150)
    return value
