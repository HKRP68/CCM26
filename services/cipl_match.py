"""Over-by-over "Approach" simulation for Challenge League (/cipl) matches.

Unlike services/sim_match.py (which auto-simulates whole innings), this module
drives the match interactively: each over the bowling captain picks a bowler and
a bowling approach, the batting captain picks a batting approach, and then this
module simulates the six balls of that over using the SimCricketX engine
(ball_outcome + pressure + game-state/momentum), tilted by the chosen approaches.

State is the JSON-serialisable dict persisted through services/match_state_store.
Stats are keyed by ``str(roster_id)`` so they survive a DB round-trip. The batting
order is fixed at Playing XI selection, so new batsmen come in automatically — no
mid-over batsman pick is required (per New Features.md).
"""

import json
import logging
import os
from engine import match_random as random

from engine.ball_outcome import calculate_outcome
from services import ispl_engine
from services import ispl_rules
from services import mtest_form, mtest_rules
from engine.delivery_extras import extra_marker, extra_kind
from engine.realism import integration as realism_integration
from engine.sim.rng import SimRng, ENGINE_VERSION

# Drama preset recorded on each match (Codex Prompt 05). Resolved defensively so
# a missing/invalid drama config can never block match creation.
_DRAMA_VERSION = "drama-v1"


def _drama_preset_at_creation():
    try:
        from engine.drama import config as _dcfg
        return _dcfg.active_preset()
    except Exception:
        return "REALISTIC"
from engine import chase_chance
from engine import chase_model
from engine import ground_config
from engine.pressure_engine import PressureEngine
from engine.game_state_engine import (
    make_ball_event,
    compute_game_state_vector,
    _compute_momentum,
    BALL_HISTORY_WINDOW,
)
from engine import approach_modifiers
from engine import momentum as momentum_engine
from engine import pitch_state
from engine import batter_confidence
from services import impact_player
from services import match_drama
from services import odi_approach
from engine.realism import odi
from services import sledging
from services import highlights as highlights_log
from services import weather_drift
from engine.approach_modifiers import batting_label, bowling_label
from services.match_engine import note_bowler_ball
from services.sim_match import (
    _adapt_player as _adapt_sim_player,
    _BOWL_TYPE_MAP,
    _fmt_to_engine_fmt,
    _normalize_outcome,
)

logger = logging.getLogger(__name__)

# Optional "dramatic finishes" realism layer (engine/scenario_engine.py). Loaded
# defensively — if the import fails the match simply runs without scenario
# steering, exactly as before.
try:
    from engine.scenario_engine import ScenarioEngine
except Exception:  # pragma: no cover - defensive import guard
    logger.exception("ScenarioEngine unavailable; CIPL runs without dramatic-finish steering")
    ScenarioEngine = None

WICKET_LIMIT = 10  # all out after 10 wickets (11-man side)

# ── Match-format spec ────────────────────────────────────────────────
# T20 and ODI change ends after each six-ball over. The Hundred changes
# ends after every two five-ball sets and allows two consecutive sets.
# state["overs"] always stores the number of captain turns per innings.
FORMAT_SPECS = {
    # ODI rules apply to any innings of MEDIUM_OVERS_MIN..50 overs (see
    # services.match_formats). ``units`` is the full-length ODI; a shortened
    # one reads its length off state["overs"] and scales the powerplay and
    # death with it, so the phase proportions never change.
    "ODI": {
        "balls_per_unit": 6, "swap_balls": 6, "powerplay_units": 10,
        "death_units": 10, "units": 50, "max_consecutive_units": 1,
        "unit_word": "over", "label": "ODI · 50 overs",
    },
    "T20": {
        "balls_per_unit": 6, "swap_balls": 6, "powerplay_units": 6,
        "max_consecutive_units": 1, "unit_word": "over", "label": "20 Overs",
    },
    "The100": {
        "balls_per_unit": 5, "swap_balls": 10, "powerplay_units": 5,
        "max_consecutive_units": 2, "unit_word": "set", "label": "The Hundred",
    },
}


def _spec(state):
    """Return the FORMAT_SPECS entry for a state (defaults to the T20/over rules)."""
    return FORMAT_SPECS.get((state or {}).get("ball_format"), FORMAT_SPECS["T20"])


def approach_engine_format(state):
    """Select mechanics independently of the match's reference identity."""
    overs = int((state or {}).get("overs") or 20)
    if mtest_rules.is_test(state):
        # The last innings can pass 20 overs, which would otherwise select ListA.
        return _fmt_to_engine_fmt(None, 20)
    if odi_approach.is_odi(state):
        from services.match_formats import MEDIUM_OVERS_MIN
        if not MEDIUM_OVERS_MIN <= overs <= FORMAT_SPECS["ODI"]["units"]:
            raise odi.ODIUnavailable(
                "An ODI Approach innings must be scheduled for "
                f"{MEDIUM_OVERS_MIN} to {FORMAT_SPECS['ODI']['units']} overs.")
        from engine.format_config import get_format
        return get_format("ListA")
    if is_hundred(state):
        engine_overs = max(1, round(total_balls(state) / 6))
        return _fmt_to_engine_fmt(
            {"label": "The100", "overs": engine_overs, "max_bowler_overs": 4,
             "powerplay_end": 4, "death_start": max(2, engine_overs - 3)}, overs)
    return _fmt_to_engine_fmt(None, overs)


def uses_t20_realism(state, engine_format):
    if state.get("official_event"):
        return bool(state.get("event_realism_profile"))
    return realism_integration.live_for(engine_format)


def format_label(state):
    if odi_approach.is_odi(state):
        overs = int(state.get("overs") or FORMAT_SPECS["ODI"]["units"])
        if overs == FORMAT_SPECS["ODI"]["units"]:
            return _spec(state)["label"]
        return f"ODI rules · {overs} overs"
    if is_hundred(state):
        return _spec(state)["label"]
    overs = int(state.get("overs") or 20)
    if ispl_rules.is_ispl(state):
        # Street cricket: the special overs matter more than the length, so the
        # label names the format rather than just "10 Overs".
        return f"ISPL Street T10 · {overs} overs"
    return f"{overs} Over{'s' if overs != 1 else ''}"


def balls_per_unit(state):
    """Legal balls in one captain turn (6 for an over, 5 for a Hundred set)."""
    return _spec(state)["balls_per_unit"]


def total_balls(state):
    """Legal balls in a full innings (overs x balls-per-unit) -- 120 or 100."""
    return int(state.get("overs", 20)) * balls_per_unit(state)


def is_hundred(state):
    """True when the state is a The-Hundred (100-ball) match."""
    return (state or {}).get("ball_format") == "The100"


# Overs at the end of an innings that count as the death. The powerplay length
# is per-format (``FORMAT_SPECS[...]["powerplay_units"]``); the death is not.
DEATH_UNITS = 4


def approach_phase(state):
    """``"powerplay"`` / ``"middle"`` / ``"death"`` for the over about to be bowled.

    One definition, used by both the live over (through :func:`approach_context`)
    and the AI captain's model of it (``services.bot_tactics``) — a bot reasoning
    about a different phase boundary from the one the engine bowls would pick the
    wrong plan and never know why. Short formats scale both windows down so a
    5-over game still has all three phases.
    """
    if mtest_rules.is_test(state):
        return "middle"      # no powerplay or death in a Test
    total = max(1, int((state or {}).get("overs") or 20))
    over = max(1, int((state or {}).get("current_over") or 1))
    if odi_approach.is_odi(state):
        from engine.realism.phases import phase_for_ball
        return phase_for_ball((over - 1) * 6, total_balls(state), "ODI")
    # ISPL (§55): the mandatory bowling powerplay is overs 1-2, and the over the
    # batting side takes its one batting powerplay (3-9) also plays under field
    # restrictions — so both score as a powerplay phase.
    if ispl_rules.is_ispl(state):
        if ispl_rules.is_bowling_pp_over(over) or (state or {}).get("batting_pp") == over:
            return "powerplay"
        if over > total - max(1, round(total * 0.2)):
            return "death"
        return "middle"
    if total >= 20:
        pp, death = _spec(state)["powerplay_units"], DEATH_UNITS
    else:
        pp, death = max(1, round(total * 0.3)), max(1, round(total * 0.2))
    if over <= pp:
        return "powerplay"
    if over > total - death:
        return "death"
    return "middle"


def _repeat_if_same(state, side):
    """What the repeat count becomes if this captain picks the same thing again.

    The state carries the run over the overs already bowled. The context is
    built *before* the pick, so the useful number — the one the AI captain has
    to reason about and the one the over will actually be judged on when the
    pick comes in — is one further along.
    """
    state = state or {}
    current = state.get(f"{side}ting_approach" if side == "bat" else "bowling_approach")
    last = state.get(f"last_{side}_approach")
    run = int(state.get(f"{side}_repeat") or 0)
    if current is not None:
        # The pick is already in — count it for real.
        return run + 1 if current == last else 1
    return run + 1


def approach_bowling_type(bowler):
    """Translate the styles used by player cards into Approach bowling types."""
    bowler = bowler or {}
    style = bowler.get("bowl_style") or bowler.get("bowling_type") or ""
    if style == "Off Spinner":
        return "Off spin"
    if style == "Leg Spinner":
        return "Leg spin"
    return _BOWL_TYPE_MAP.get(style, "Medium-fast")


def _adapt_player(player):
    adapted = _adapt_sim_player(player)
    adapted["bowling_type"] = approach_bowling_type(player)
    return adapted


def bowling_spell_unit(state, bowler):
    """Upcoming unit of a spell, with recovery after two intervening units."""
    rid = str((bowler or {}).get("roster_id"))
    last = state.get("current_over", 1)
    count = 1
    for over in reversed(state.get("approach_log") or []):
        if str(over.get("bowler_rid")) != rid or over["over"] >= last:
            continue
        if last - over["over"] > 2:
            break
        count += 1
        last = over["over"]
    return count


def approach_context(state, bowler=None):
    """The situational context for the upcoming over's approach match-up.

    Everything ``engine.approach_modifiers`` needs beyond the two picks: where
    the over is bowled (pitch, phase, bowling style), how deep the bowler is
    into their spell, how settled the partnership is, who has the momentum, and
    whatever the previous over's special combination carried over.

    Pure and read-only, so the AI captain can build the *same* context when it
    scores the over it is about to bowl into.
    """
    bowl = bowler if bowler is not None else (state or {}).get("current_bowler")
    bowl = bowl or {}
    bpu = balls_per_unit(state)
    # A Test's bowlers have their own stamina and rhythm (services.mtest_form),
    # so the over's generic versions of both stand down.
    test = mtest_rules.is_test(state)
    stats = {} if test else ((state or {}).get("bowl_stats") or {}).get(
        str(bowl.get("roster_id")), {})
    return approach_modifiers.make_context(
        pitch=(state or {}).get("pitch_type"),
        phase=approach_phase(state),
        bowling_type=approach_bowling_type(bowl) if bowl else None,
        bowler_over_index=1 if test else bowling_spell_unit(state, bowl),
        partnership_overs=float((state or {}).get("partnership_balls") or 0) / max(1, bpu),
        # The batting side of "momentum" is now the tracked accumulator in
        # engine.momentum, applied per ball through _make_mpi_hook. Feeding the
        # old 12-runs-last-over boolean in here as well would price the same
        # ascendancy twice — once as a flat +5% on the over, once as the MPI
        # band it also pushed the side into. The bowler's side stays: that rule
        # is about one bowler's rhythm, not the batting side's flow, and the MPI
        # has nothing to say about it.
        batting_momentum=False,
        bowling_momentum=bool(stats.get("last_over_wickets")),
        carry=(state or {}).get("approach_carry"),
        # +1 because the run recorded on the state covers the overs already
        # bowled; the over about to be bowled is the next one in the sequence if
        # the captain picks the same thing again. approach_context is called
        # before the pick is known, so this is the count the pick would produce
        # — which is exactly what the AI captain needs to see to avoid walking
        # into it.
        bat_repeat=_repeat_if_same(state, "bat"),
        bowl_repeat=_repeat_if_same(state, "bowl"),
    )


# Chase-chance steering: nudge ball outcomes toward the matrix-estimated
# chasing/defending chance in the back end of a chase (the matrix is an
# end-of-innings model — apply it over roughly the last 8 overs, "until the
# 18th over"). STRENGTH scales how hard the matrix nudge pulls (0 = off).
#
# Two layers, applied during the 2nd innings only:
#   1. The spec total-band chase baseline (see _chase_baseline_effects, applied
#      in simulate_over) that tilts the whole chase toward the pitch's Chase Win%.
#   2. The matrix steer on top, in the back overs, for situational realism
#      (e.g. 30 needed with ≤5 down stays a genuine ~56% chase).
CHASE_STEER_BALLS = 30
CHASE_STEER_STRENGTH = 0.30

# LetsPlay "clutch finale": how many legal balls before the innings end the
# rating/trait-aware death resolution kicks in (in addition to any scenario-engine
# finale phase). One over by default.
CLUTCH_WINDOW_BALLS = 6

# Calibrated chase model (engine.chase_model). Steers the last
# ``CHASE_MODEL_BALLS`` legal balls of a live chase, in BOTH /letsplay and
# Challenge League — the same situation used to resolve very differently in the
# two modes (12 off 6 at rating parity was 68% in one and 48% in the other)
# because only /letsplay ran the clutch amplifier. The controller owns the
# window outright: the layers that used to steer it (the final-over drama
# uplift, the chase-chance matrix steer, the clutch hook and the scripted
# scenario finale) all stand down while it is on, so they cannot double-count.
# Env kill-switch so a bad calibration can be turned off without a deploy.
CHASE_MODEL_CONTROL = os.getenv("CC_CHASE_MODEL", "1") not in ("0", "false", "False")

# How much of the chase the model steers. Five overs, matching the window the
# old matrix steer already used, so exactly one model owns the death instead of
# two taking turns. There is no shorter window with a clean handover: against
# real results the matrix runs ~34 points generous at 6-12 balls and ~40 points
# harsh at 24-30, so a narrower window only shrinks the seam rather than
# closing it.
CHASE_MODEL_BALLS = 30


# ══════════════════════════════════════════════════════════════════════
# PITCH RULE ENGINE — spec-driven realism layers
# ══════════════════════════════════════════════════════════════════════
# Three global rules from the Pitch Rule Engine spec, each implemented as a
# BOUNDED weight nudge layered on top of the existing rating/trait weights
# (never an override — ratings and traits still decide the raw distribution):
#
#   Sub-130 Rule   — v3.0 section 1.1: on a standard surface anything under 130
#                    is a collapse, not a total, and a side bowled out under 100
#                    stays under 2% globally. The tail digs in short of the
#                    pitch's own Floor (see _make_floor_hook).
#   Variance Rule  — the Ceiling is a cap, not a baseline; totals fluctuate
#                    between Floor and Ceiling, most near Par (_make_variance_hook).
#   Fighting Match — chases stay close and deep; a low-win-probability side loses
#                    by ~10-15 rather than capitulating (_make_no_collapse_hook +
#                    the total-band chase baseline set at the innings break).

# (Sub-130) The tail digs in once 5+ down and short of the pitch's floor. The
# global fallback is the section 1.1 Collapse Threshold, used only by a pitch
# with no scoring_dynamics of its own.
FLOOR_MIN_WICKETS = 5
FLOOR_GLOBAL = 130               # fallback floor when a pitch has no spec dynamics
FLOOR_WICKET_SCALE_MIN = 0.22    # hardest Wicket damping when far below floor
FLOOR_BOUNDARY_MAX = 1.70        # cap on lower-order boundary uplift
# The per-pitch Floor is a *relative* line — 190 on Flat, 120 on Dusty — and
# scaling resistance off it alone leaves a hole exactly where section 1.1 says
# there should be none. A side 5 down for 95 on a dusty track is only a quarter
# of the way below that pitch's Floor, gets a quarter of the protection, and is
# all out for 98: the outcome the Sub-100 rule exists to make rare. So the hard
# line gets its own term, in absolute runs, on every pitch. It fades in from
# COLLAPSE_HARD_FLOOR + FADE and saturates below it.
COLLAPSE_HARD_FLOOR = 100
COLLAPSE_HARD_FADE = 30

# (Variance) One multiplier per innings — the innings' scoring "mood".
#
# Tightened from sigma 0.11 / clamp 0.76-1.20 after measuring the innings-total
# distribution against real T20. The old spread put the interdecile range on a
# Dusty track at 121 runs (P10 105, P90 226) around a median of 164; real
# first-innings totals on one ground cluster far harder than that. It showed at
# both ends of the harness at once — every pitch's P90 sat above its spec
# ceiling, and the sub-100 rate on the turners was pushed over the global 2%
# bar. A narrower mood fixes both tails without touching the median, which is
# what "the Ceiling is a cap, not a baseline" was always meant to say.
VARIANCE_SIGMA = 0.085
VARIANCE_LO, VARIANCE_HI = 0.82, 1.15

# (Fighting Match) Anti-capitulation corridor for the 2nd-innings chase. It
# PURELY preserves wickets (no scoring help) so a losing chase bats deep and
# loses close instead of folding — it must not drag the chase back into a win.
CORRIDOR_BALLS_FROM = 30         # engage from ~over 5 once a chase can fall behind
CORRIDOR_WICKET_DAMP_MIN = 0.52  # ease the fold without preserving a slog-to-win bank
CORRIDOR_BOUNDARY_MAX = 1.0      # no catch-up scoring — anti-fold only
CORRIDOR_GAP_RUNS = 30.0         # deficit vs par-chase line that saturates the hook

# Chase baseline (who wins): steer a tough chase toward the spec Chase Win% by
# suppressing SCORING (they fall short), NOT by taking wickets (which would make
# them fold cheaply and break the Fighting Match rule). Wicket coupling is kept
# deliberately weak so the losing side bats deep and loses close.
BASELINE_BOUNDARY_K = 0.32       # ±32% boundaries — kept mild so a losing chase
BASELINE_DOT_K = 0.05            # stays in touch and loses CLOSE, not blown away
BASELINE_WICKET_K = 0.12         # only ∓12% wickets (weak on purpose)
#
# An asymmetric version of BASELINE_BOUNDARY_K — a larger gain on the hard-chase
# side, to pull a Flat 271+ chase down toward the v3.0 grid's 12% — was built,
# measured and removed. It cannot work, because the target it aims at is not
# self-consistent: section 9's Step-1 grid is keyed on the absolute total, while
# section 5A puts Flat par at ~230, so the grid's own "191-210 -> 62%" describes a
# total 20 runs BELOW par being chased down barely three times in five. Tightening
# the gain drags the batting pitches toward that figure and simultaneously pushes
# the bowling pitches past theirs the other way (Dry's above-par 210 band went
# from a 46% spec to 14% observed). Across the calibration sweep a symmetric 0.32
# produced the fewest out-of-tolerance bands; 0.45 and 0.58 both produced more.
# The residual on the flat-deck bands is the grid disagreeing with the par table,
# not the engine disagreeing with the grid.
# The engine gives the side batting second an intrinsic edge (it knows the
# target, dew, etc.). Shift the effective win% down so a spec-50% total is
# actually defended ~50% of the time rather than routinely chased down.
#
# Ease the early-chase suppression now that the final ball is open to all
# ordinary results. The calibrated controller takes over in the last five overs.
CHASE_INTRINSIC_BIAS = 12


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


def _draw_variance():
    """Draw this innings' scoring-mood multiplier (Variance Rule)."""
    return max(VARIANCE_LO, min(VARIANCE_HI, random.gauss(1.0, VARIANCE_SIGMA)))


def _chase_baseline_effects(chasing_pct):
    """Map the chasing side's spec win% to a ``pressure_effects`` bias that tilts
    the whole chase toward that result — but mostly via scoring, not wickets, so a
    low-probability chase falls SHORT rather than capitulating (Fighting Match
    Rule). ``tilt`` is +1 for a nailed-on chase, -1 for a hopeless one."""
    tilt = _clamp((chasing_pct - CHASE_INTRINSIC_BIAS - 50) / 50.0, -1.0, 1.0)
    return {
        "boundary_modifier": 1.0 + BASELINE_BOUNDARY_K * tilt,
        "dot_bonus": -BASELINE_DOT_K * tilt,
        "wicket_modifier": 1.0 - BASELINE_WICKET_K * tilt,
    }


def _merge_pressure(pressure_effects, bias):
    """Fold a steering bias into a pressure_effects dict: dot_bonus is additive,
    everything else multiplies onto any existing value."""
    for key, value in bias.items():
        if key == "dot_bonus":
            pressure_effects[key] = pressure_effects.get(key, 0.0) + value
        elif key in pressure_effects:
            pressure_effects[key] *= value
        else:
            pressure_effects[key] = value

# Dramatic-finish scenario types the engine can steer a 2nd-innings chase toward.
# ``controlled_finish`` completes the chase at a chosen ball (see
# _select_finish_profile) so finishes are spread out instead of always landing on
# the last ball.
SCENARIO_TYPES = ("last_ball_six", "win_by_1_run", "super_over_thriller",
                  "controlled_finish")


def _select_finish_profile(overs):
    """Pick a finish profile for an armed chase, returning ``(scenario_type,
    finish_ball)``. Thriller-forward weighting — finishes cluster at the wire so
    the mode lives up to "more drama":

        32%  last-ball win            (19.6)
        22%  win with 1 ball to spare (19.5)
        16%  tie → Super Over
        20%  finish in the 19th over  (18.1–18.6)
        10%  comfortable win          (17.1–17.6, 2+ overs to spare)

    ``finish_ball`` is an absolute legal-ball index (1..overs*6); ``None`` for the
    tie profile, which is handled by the super_over_thriller script.
    """
    balls = overs * 6
    r = random.random()
    if r < 0.32:
        return "controlled_finish", balls
    if r < 0.54:
        return "controlled_finish", balls - 1
    if r < 0.70:
        return "super_over_thriller", None
    if r < 0.90:
        return "controlled_finish", random.randint(balls - 11, balls - 6)
    return "controlled_finish", random.randint(balls - 17, balls - 12)

# Full SimCricketX commentary engine — micro (per-ball) lines + macro narratives
# (collapse, milestones, partnership, maiden/big/expensive over, last-over drama,
# death overs, powerplay, high-pressure dot). Loaded once; if it fails to load we
# silently fall back to the built-in terse lines so an over never crashes.
try:
    from engine.commentary_engine import CommentaryEngine
    _COMMENTARY = CommentaryEngine()
except Exception:  # pragma: no cover - defensive import guard
    logger.exception("CommentaryEngine unavailable; using fallback commentary")
    _COMMENTARY = None

_SYM = {0: "0️⃣", 1: "1️⃣", 2: "2️⃣", 3: "3️⃣", 4: "4️⃣", 6: "6️⃣",
        # 9 is ISPL's nine street runs; it can only appear in an ISPL timeline.
        9: "9️⃣",
        "W": "🟥", "WD": "↔️", "NB": "🅽🅱", "LB": "🅻🅱"}


# ════════════════════════════════════════════════════════════════════
# Player conversion (ChallengePlayer ORM → engine-friendly dict)
# ════════════════════════════════════════════════════════════════════

def _is_overseas(cp):
    try:
        from services.xi_rules import challenge_is_overseas
        return bool(challenge_is_overseas(cp))
    except Exception:
        return False


def cp_to_player_dict(cp):
    """Convert a ChallengePlayer row into the player dict the engine expects.

    Ratings/handedness/style live in ``details_json`` (written by the admin
    panel from the master Player). ``roster_id`` uses the ChallengePlayer id so
    every selected player has a unique, stable stats key.
    """
    details = {}
    raw = getattr(cp, "details_json", None) or ""
    if raw:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                details = parsed
        except Exception:
            details = {}

    def _g(*keys, default=None):
        for k in keys:
            if details.get(k) not in (None, ""):
                return details.get(k)
        return default

    category = _g("category", "role", default="Batsman")
    # Deliberately no ``country``/``version``: Challenge League squads are league
    # rosters handed to both captains, not cards anyone collected, so — exactly
    # like traits — Team Chemistry does not apply to them. See
    # handlers.cipl_play._chem_line for the display side of the same rule.
    rating = int(_g("rating", default=50) or 50)
    bat_rating = int(_g("bat_rating", default=50) or 50)
    bowl_rating = int(_g("bowl_rating", default=40) or 40)
    return {
        "roster_id": int(getattr(cp, "id")),
        "player_id": getattr(cp, "source_player_id", None),
        "name": getattr(cp, "name", None) or _g("name", default="Player"),
        # ``rating``/``bat_rating``/``bowl_rating`` are the ENGINE's numbers and
        # may be adjusted before the first ball (see
        # handlers.cipl_play._compress_team_gap). ``card_*`` is the squad-sheet
        # rating the captain picked, is never touched by any balancing pass, and
        # is what every piece of UI must show — otherwise an 87 turns up as 86 in
        # one dugout and 88 in the other, which reads as a bug even though the
        # simulation is behaving as designed. See display_rating() below.
        "rating": rating,
        "bat_rating": bat_rating,
        "bowl_rating": bowl_rating,
        "card_rating": rating,
        "card_bat_rating": bat_rating,
        "card_bowl_rating": bowl_rating,
        "category": category,
        "gender": _g("gender"),
        # Read by the Impact Player check that keeps the XI within the league's
        # overseas limits (services.impact_player.cipl_swap_error).
        "is_overseas": _is_overseas(cp),
        "bowl_style": _g("bowl_style", default="") or "",
        "bowl_hand": _g("bowl_hand", default="Right") or "Right",
        "bat_hand": _g("bat_hand", default="Right") or "Right",
    }


def display_rating(player, key="rating"):
    """The rating to SHOW for ``player`` — always the printed card number.

    ``key`` is the engine key ('rating', 'bat_rating', 'bowl_rating'); the
    matching ``card_<key>`` wins when present. States created before card
    ratings were stored have no ``card_*`` keys, so those fall back to the
    engine value and read exactly as they did before.
    """
    if not player:
        return 0
    val = player.get("card_" + key)
    if val is None:
        val = player.get(key, 0)
    return int(val or 0)


# ════════════════════════════════════════════════════════════════════
# Scenario engine (dramatic-finish realism layer) — JSON-safe adapter
# ════════════════════════════════════════════════════════════════════
#
# engine.scenario_engine.ScenarioEngine was written against engine.match.Match
# (an in-memory object). CIPL persists its match as a JSON-serialisable dict
# between overs, so we (1) expose that dict through a small attribute shim that
# mirrors the handful of Match fields the ScenarioEngine reads, and (2) marshal
# the engine's own mutable state (finale script, ball index, active flag …) in
# and out of state["scenario"] each over.


class _ScenarioFmtShim:
    """Stand-in for Match.fmt — the ScenarioEngine only reads ``.overs``."""
    __slots__ = ("overs",)

    def __init__(self, overs):
        self.overs = int(overs or 20)


class _ScenarioMatchShim:
    """Read-only adapter exposing the CIPL state dict through the attribute
    interface engine.scenario_engine.ScenarioEngine expects."""

    def __init__(self, state):
        self._s = state
        self.fmt = _ScenarioFmtShim(state.get("overs", 20))

    @property
    def innings(self):
        return self._s.get("innings", 1)

    @property
    def target(self):
        return self._s.get("target")

    @property
    def score(self):
        return self._s.get("total_runs", 0)

    @property
    def wickets(self):
        return self._s.get("total_wickets", 0)

    @property
    def current_over(self):
        # ScenarioEngine works in 0-indexed overs; CIPL stores it 1-indexed.
        return self._s.get("current_over", 1) - 1

    @property
    def current_ball(self):
        # Legal balls already bowled this over == 0-indexed upcoming ball.
        return self._s.get("current_ball", 0)

    @property
    def bowling_team(self):
        return self._s.get("bowl_xi", [])


def _scenario_probability():
    """Chance (0–1) that an eligible chase is armed with a dramatic finish.
    Tunable via the CIPL_SCENARIO_PROBABILITY env var (default 0.70 —
    thriller-forward, so most chases go down to the wire). Raised from 0.55 to
    make Challenge League matches less one-sided and more likely to finish
    close; the engine still self-disables a scripted finish per over when it
    would look unrealistic, so a genuinely dominant chase stays dominant."""
    import math
    try:
        v = float(os.environ.get("CIPL_SCENARIO_PROBABILITY", "0.70"))
    except (TypeError, ValueError):
        return 0.70
    if not math.isfinite(v):  # nan/inf → safe default
        return 0.70
    return max(0.0, min(1.0, v))


def _maybe_enable_scenario(state):
    """Optionally arm a dramatic-finish scenario for the 2nd-innings chase.

    Gated to 20-over matches because the scenario corridors / phase boundaries
    (free-play < 15, convergence 15–17, finale 18–19) are calibrated for T20.
    The engine self-disables per over when a scripted finish would look
    unrealistic, so arming it is always safe.
    """
    state["scenario"] = None
    if ScenarioEngine is None:
        return
    # The Hundred keeps overs == 20 but is a 100-ball innings; the scenario
    # engine's finish corridors are calibrated in 6-ball overs (finish balls up
    # to ~119), so never arm it for Hundred matches.
    if is_hundred(state):
        return
    if int(state.get("overs", 0)) != 20:
        return
    if not state.get("target"):
        return
    if random.random() >= _scenario_probability():
        return
    stype, finish_ball = _select_finish_profile(int(state.get("overs", 20)))
    state["scenario"] = {
        "type": stype,
        "active": True,
        "finish_ball": finish_ball,
        "finale_script": None,
        "finale_ball_index": 0,
        "convergence_logged": False,
        "endgame_checked_overs": [],
    }
    logger.info("[CIPL Scenario] Armed finish '%s' (finish_ball=%s) for match %s (target=%s)",
                stype, finish_ball, state.get("match_id"), state.get("target"))


def _load_scenario_engine(state):
    """Rebuild a ScenarioEngine from state["scenario"], restoring its mutable
    fields. Returns None when no scenario is active for this innings."""
    if ScenarioEngine is None:
        return None
    sc = state.get("scenario")
    if not sc or not sc.get("active") or not sc.get("type"):
        return None
    if state.get("innings") != 2 or not state.get("target"):
        return None
    try:
        eng = ScenarioEngine(sc["type"], _ScenarioMatchShim(state),
                              finish_ball=sc.get("finish_ball"))
    except Exception:  # pragma: no cover - defensive
        logger.exception("[CIPL Scenario] Failed to construct ScenarioEngine")
        return None
    eng.active = bool(sc.get("active", True))
    eng.finale_script = sc.get("finale_script")
    eng.finale_ball_index = int(sc.get("finale_ball_index", 0))
    eng._convergence_logged = bool(sc.get("convergence_logged", False))
    eng._endgame_checked_overs = set(sc.get("endgame_checked_overs", []))
    return eng


def _save_scenario_engine(state, eng):
    """Marshal a ScenarioEngine's mutable state back into state["scenario"]."""
    if eng is None:
        return
    state["scenario"] = {
        "type": eng.scenario_type,
        "active": bool(eng.active),
        "finish_ball": getattr(eng, "finish_ball", None),
        "finale_script": eng.finale_script,
        "finale_ball_index": int(eng.finale_ball_index),
        "convergence_logged": bool(getattr(eng, "_convergence_logged", False)),
        "endgame_checked_overs": sorted(getattr(eng, "_endgame_checked_overs", set())),
    }


# ════════════════════════════════════════════════════════════════════
# State construction
# ════════════════════════════════════════════════════════════════════

def _new_bat_stat():
    return {"runs": 0, "balls": 0, "fours": 0, "sixes": 0, "nines": 0, "dots": 0,
            "out": False, "how_out": "", "bowled_by": "",
            "confidence": batter_confidence.NEUTRAL}


def _new_bowl_stat():
    # ``dots`` is read by the bowling scorecard and by the dot-ball quests
    # (services.quest_service, 'dot_balls' / 'career_dot_balls'). The in-chat
    # and Mini App ball loops have always kept it; this one did not, so a
    # /letsplay or Challenge League match left those quests on 0 no matter how
    # many dots were bowled.
    return {"balls": 0, "runs": 0, "wickets": 0, "overs_done": 0, "dots": 0,
            "this_over_balls": 0, "this_over_runs": 0, "maidens": 0,
            # Wickets this bowler took in their own most recent over — the
            # rhythm half of the approach momentum rule.
            "last_over_wickets": 0,
            # ── ISPL street figures (zero in every other format) ──
            # Which of this bowler's overs were bowled with the tape ball, and
            # what they cost: `tape_overs` on the state records WHICH overs
            # carried it but not whose they were, so the only place to record
            # that is here, as the over is bowled. The 50-50 pair is the same:
            # a bowler who is challenged and holds the batting side under the
            # target has done the hardest thing in the format, and nothing else
            # in the scorecard would show it.
            "tape_overs": 0, "tape_runs": 0, "tape_wickets": 0,
            "fifty50_bowled": 0, "fifty50_defended": 0}


def build_cipl_state(match_id, overs, bat_user_id, bowl_user_id,
                     bat_user_tg, bowl_user_tg, bat_xi, bowl_xi,
                     bat_team_name, bowl_team_name, chat_id,
                     pitch_type="Hard", is_private=False, stadium=None,
                     bat_team_code="", bowl_team_code="",
                     bat_team_emoji="🏏", bowl_team_emoji="🏏", conditions=None,
                     ball_format="T20", bat_bench=None, bowl_bench=None, odi_settings=None,
                     rng_seed=None, ispl=False):
    """Build the initial state dict for a Challenge League approach match.

    ``ispl=True`` marks an ISPL (Indian Street Premier League) T10 match: a
    10-over, 2-over-per-bowler match that additionally runs the ISPL special
    overs (50-50, tape ball, nine street runs) and the ISPL power play. The ball
    structure stays the ordinary 6-ball ``"T20"`` ball_format; the ISPL rules are
    layered on by services.ispl_rules via the ``ispl`` flag and the per-innings
    ``tape_overs`` / ``fifty50`` / ``batting_pp`` state below.
    """
    if ball_format == "ODI":
        from services.match_formats import MEDIUM_OVERS_MIN
        overs = int(overs or 0)
        if not MEDIUM_OVERS_MIN <= overs <= FORMAT_SPECS["ODI"]["units"]:
            raise odi.ODIUnavailable(
                f"An ODI runs over {MEDIUM_OVERS_MIN} to "
                f"{FORMAT_SPECS['ODI']['units']} overs.")
        if not (odi_approach.valid_xi(bat_xi, overs) and odi_approach.valid_xi(bowl_xi, overs)):
            raise odi.ODIUnavailable(
                f"ODI requires two XIs with at least {overs} overs of legal bowling capacity.")
        odi_settings = odi_settings if odi_settings is not None else odi.new_settings()
    if rng_seed is None:
        rng_seed = random.SystemRandom().randrange(1 << 62)
    weather_rng = (random.Random(f"{rng_seed}/odi-weather")
                   if ball_format == "ODI" and odi_settings["version"] == "odi-approach-2" else None)
    bat_stats = {str(p["roster_id"]): _new_bat_stat() for p in bat_xi}
    bowl_stats = {str(p["roster_id"]): _new_bowl_stat() for p in bowl_xi}
    state = {
        **({"odi_settings": odi_settings} if ball_format == "ODI" else {}),
        "mode": "cipl_approach",
        "match_id": match_id, "overs": overs,
        # Match format: "T20" (20 overs x 6 balls) or "The100" (20 sets x 5).
        "ball_format": ball_format if ball_format in FORMAT_SPECS else "T20",
        # Bowling-spell tracker for The Hundred's 5/10-ball consecutive rule.
        "spell_rid": None, "spell_units": 0,
        # Team identity for the broadcast-style scorecard card
        "bat_team_code": bat_team_code, "bowl_team_code": bowl_team_code,
        "bat_team_emoji": bat_team_emoji or "🏏",
        "bowl_team_emoji": bowl_team_emoji or "🏏",
        "innings": 1, "target": None,
        "bat_team_id": bat_user_id, "bowl_team_id": bowl_user_id,
        "bat_user_tg": bat_user_tg, "bowl_user_tg": bowl_user_tg,
        "bat_team_name": bat_team_name, "bowl_team_name": bowl_team_name,
        "bat_xi": bat_xi, "bowl_xi": bowl_xi,
        # Squad members outside the XI, snapshotted here so Impact Player has a
        # substitute pool without re-querying. It has to be a snapshot: the three
        # squad sources behind this one engine (UserRoster for /letsplay,
        # ChallengePlayer for a league, the draft dict for /cdraft) are all out
        # of reach by the time an over is bowled. See services/impact_player.py.
        "bat_bench": list(bat_bench or []), "bowl_bench": list(bowl_bench or []),
        "batting_order": list(bat_xi),
        "record_sledges": [],
        "record_evidence_version": 1,
        "current_over": 1, "current_ball": 0,
        "total_runs": 0, "total_wickets": 0, "extras_total": 0,
        "striker_idx": 0, "non_striker_idx": 1, "next_batsman_idx": 2,
        "current_bowler": None, "prev_bowler_rid": None,
        "batting_approach": None, "bowling_approach": None,
        # What the previous over's special combination hands to the next one
        # (engine.approach_modifiers.combo_carry). None for all but a few overs.
        "approach_carry": None,
        "bat_stats": bat_stats, "bowl_stats": bowl_stats,
        "timeline": [], "over_runs": [], "over_wkts": [], "fow": [],
        "ball_history": [], "batter_streaks": {},
        "free_hit": False,
        # Narrative inputs for the commentary engine.
        "partnership_runs": 0, "partnership_balls": 0,
        "partnership_history": [], "wkt_marks": [],
        "momentum_prev": 0.0,
        # Sections 8A/8B: the two tracked accumulators, and one entry per
        # completed over so the match analysis report can draw them. Pressure
        # stays at 0.0 through innings 1 — there is nothing to chase yet.
        "momentum": 0.0, "pressure": 0.0,
        "momentum_history": [], "pressure_history": [],
        # Section 9: the live chasing chance after each over of the 2nd innings.
        "chase_history": [],
        # Completed over picks and bowling history. ODI derives workload from
        # these completed records, so a parked delivery adds no extra work.
        "approach_log": [],
        # How many overs in a row each side has now picked the same thing, and
        # what that thing was. Drives the predictability layer — see
        # engine.approach_modifiers.repeat_multipliers.
        "bat_repeat": 0, "bowl_repeat": 0,
        "last_bat_approach": None, "last_bowl_approach": None,
        "over_msg_ids": [],
        "commentary_log": [],
        "chat_id": chat_id, "is_private": is_private,
        "pitch_type": pitch_type or "Hard", "stadium": stadium,
        # Dynamic match conditions from the Pitch Report (None for non-league
        # callers) — drives the environmental weight hook in the ball loop.
        # ``weather_drift.plan`` adds the in-match forecast: weather and dew
        # that change as the match goes on (never rain).
        "conditions": (weather_drift.plan(conditions, overs, rng=weather_rng)
                       if conditions else conditions),
        "wicket_limit": WICKET_LIMIT,
        # Dramatic-finish steering (armed at the innings break for 20-over chases).
        "scenario": None,
        # Per-innings scoring "mood" for the Variance Rule (redrawn at the break).
        "innings_variance": _draw_variance(),
        # Chasing side's spec win% for the 2nd-innings target (set at the break).
        "chase_target_pct": 50,
        # innings-1 archive (filled at the break)
        "inn1_runs": 0, "inn1_wickets": 0, "inn1_overs": "0.0",
        # Deterministic simulation (Cricket Mechanics & Reliability, fix 3).
        # A per-match seed persisted in the (JSON-serialised) state. The ball
        # loop derives an independent stream per delivery from it, so the
        # realism per-ball draws — outcome, fielding, extras, wicket type — are
        # reproducible from this seed and never collide with another concurrent
        # match's global random state. ``engine_version`` pins the engine that
        # produced them, for debugging a saved match.
        "rng_seed": rng_seed,
        "engine_version": odi_settings["version"] if ball_format == "ODI" else ENGINE_VERSION,
        # Balanced Drama preset recorded at match creation (Codex Prompt 05,
        # §19/§20), so a competition records the engine version and preset used
        # and a later global change cannot alter this match. The per-ball drama
        # OVERLAY is wired into the /sim path; CIPL records the preset here and
        # keeps its existing (single) momentum mechanism. See
        # docs/balanced_drama_engine.md for the integration status per mode.
        "drama_preset": None if ball_format == "ODI" else _drama_preset_at_creation(),
        "drama_engine_version": _DRAMA_VERSION,
        # ── ISPL (Indian Street Premier League) T10 special rules ──
        # ``ispl`` activates the special overs and power play in the ball loop.
        # The per-innings decision state is reset at the innings break:
        #   tape_overs : 1-based overs the bowling side bowls with the tape ball
        #   fifty50    : the 50-50 challenge {over,target,bowler_*,resolved,...}
        #   batting_pp : the chosen batting-powerplay over (None until taken)
        # ``street_engine`` says the match is bowled by services.ispl_engine; a
        # match saved before that engine existed has no such key and is
        # finished on the shared one.
        **({"ispl": True, "match_format": "ISPL",
            "street_engine": ispl_engine.VERSION,
            "tape_overs": [], "fifty50": None, "batting_pp": None} if ispl else {}),
    }
    if ispl:
        # The tennis-ball rating layer: pace and power tell on a tape ball,
        # spin and timing tell less. Applied once, here, to what the engine
        # reads — the printed card ratings are preserved (see
        # ispl_rules.apply_street_ratings).
        for side in (state["bat_xi"], state["bowl_xi"],
                     state.get("bat_bench"), state.get("bowl_bench")):
            ispl_rules.apply_street_ratings(side)
    return state


# ════════════════════════════════════════════════════════════════════
# Bowler eligibility
# ════════════════════════════════════════════════════════════════════

def max_bowler_overs(state):
    """Per-bowler unit quota — ceil(units / 5), as in standard limited-overs.

    Both formats are 20 units, so this is 4 units for either — i.e. 24 balls in
    T20 (4 overs) and 20 balls in The Hundred (4 sets), exactly the real caps.
    """
    return max(1, -(-state["overs"] // 5))


def _bowler_legal_balls(state, rid):
    balls = state["bowl_stats"].get(str(rid), {}).get("balls", 0)
    balls += state.get("classic_prior_balls", {}).get(str(rid), 0)
    player = find_player(state.get("bowl_xi") or [], rid) or {}
    if player.get("concussion_quota_innings") == state.get("innings"):
        balls += int(player.get("concussion_bowling_offset") or 0)
    return balls


def _overs_bowled(state, rid):
    """Units (overs / sets) a bowler has completed so far."""
    if state.get("threetc_classic"):
        # A first-half all-out can leave an over unfinished. The next
        # opponent faces a new full over, so only offer complete overs that
        # fit in the remaining allowance.
        return -(-_bowler_legal_balls(state, rid) // balls_per_unit(state))
    return _bowler_legal_balls(state, rid) // balls_per_unit(state)


# Emergency part-time bowlers (batsmen) are capped well below the regular quota
# so a mismanaged attack can't simply farm out the innings to a batsman.
PART_TIME_MAX_OVERS = 2


def is_part_time_bowler(p):
    """A batsman/keeper offered as an *emergency* bowler — i.e. not a specialist
    Bowler or All-rounder. Used to annotate the picker so the captain knows the
    front-line attack is exhausted."""
    return p.get("category") not in ("Bowler", "All-rounder")


def quota_for(state, p):
    """Per-bowler over cap: the regular quota for specialists, but emergency
    part-timers are capped at PART_TIME_MAX_OVERS (and never more than a
    specialist could bowl)."""
    if mtest_rules.is_test(state):
        limit = mtest_rules.quota(state)
        return min(limit, PART_TIME_MAX_OVERS) if is_part_time_bowler(p) else limit
    base = max_bowler_overs(state)
    if state.get("threetc_classic"):
        return 1 if state.get("classic_super") else 3
    if is_part_time_bowler(p):
        return min(base, PART_TIME_MAX_OVERS)
    return base


def overs_left(state, p):
    """Overs this player may still bowl under their (part-time-aware) quota."""
    if odi_approach.is_odi(state):
        cap = quota_for(state, p) * 6
        return max(0, (cap - _bowler_legal_balls(state, p["roster_id"])) // 6)
    return max(0, quota_for(state, p) - _overs_bowled(state, p["roster_id"]))


def eligible_bowlers(state):
    """Bowlers a captain may pick for the upcoming over, in preference order.

    Tiered so an over can ALWAYS be bowled — even when the front-line attack has
    been mismanaged (e.g. only five bowlers and all their overs used up before
    the last over):

      1. Specialists (Bowler / All-rounder) under quota, not the previous bowler.
      2. Emergency part-timers (batsmen) under quota, not the previous bowler —
         this is the "someone has to bowl the 20th over" fallback.
      3. Last resort: anyone left under quota (ignoring the no-back-to-back rule),
         then anyone at all, so the match never deadlocks.

    Within each tier, highest bowl_rating first.
    """
    # active_players, not the raw list: after an Impact swap the XI carries the
    # outgoing player as an inactive entry, and they must never be handed the
    # ball again.
    xi = impact_player.active_players(state.get("bowl_xi") or [])
    xi = [p for p in xi if not p.get("concussion_replacement") or overs_left(state, p) > 0]
    if odi_approach.is_odi(state):
        return odi_approach.candidates(state, xi)
    # ISPL: a challenged bowler is kept for the 50-50 over they must bowl.
    held = ispl_rules.fifty50_held_bowler(state, max_bowler_overs(state))
    if held is not None:
        xi = [p for p in xi if p.get("roster_id") != held]
    # Which bowler is blocked from taking the next unit. In T20 it is simply the
    # previous over's bowler (no back-to-back overs). In The Hundred a bowler may
    # bowl two consecutive sets (a 10-ball spell), so only block them once that
    # spell hits the format's consecutive-unit cap.
    if is_hundred(state):
        spell_rid = state.get("spell_rid")
        spell_units = int(state.get("spell_units", 0) or 0)
        blocked = spell_rid if spell_units >= _spec(state)["max_consecutive_units"] else None
    else:
        blocked = state.get("prev_bowler_rid")

    # Medical replacements inherit the previous bowler's restriction even in
    # the emergency fallback; they cannot be used to create a longer spell.
    xi = [p for p in xi if not p.get("concussion_replacement")
          or p.get("roster_id") != blocked]

    def _avail(pool, enforce_quota=True, enforce_prev=True):
        out = list(pool)
        if enforce_quota:
            out = [p for p in out
                   if _overs_bowled(state, p["roster_id"]) < quota_for(state, p)]
        if enforce_prev and blocked is not None:
            out = [p for p in out if p["roster_id"] != blocked]
        return out

    def _sorted(pool):
        return sorted(pool, key=lambda p: p.get("bowl_rating", 0), reverse=True)

    specialists = [p for p in xi if p.get("category") in ("Bowler", "All-rounder")]
    part_timers = [p for p in xi if is_part_time_bowler(p)]

    if state.get("official_event"):
        remaining = state["overs"] - state["current_over"]
        capacity = {p["roster_id"]: overs_left(state, p) for p in xi}
        legal = []
        for player in _avail(xi):
            rid = player["roster_id"]
            # After using this bowler, at most floor(remaining / 2) of
            # their overs fit. Everyone else may start the remaining sequence.
            usable = sum(min(left - (other == rid), (remaining + (other != rid)) // 2)
                         for other, left in capacity.items())
            if usable >= remaining:
                legal.append(player)
        # Preserve a legal finish while keeping the same specialist-first
        # picker as CIPL Bot. A part-timer is available only in an emergency.
        return _sorted([p for p in legal if not is_part_time_bowler(p)] or legal)

    # 1) Front-line attack with overs left.
    pool = _avail(specialists)
    if pool:
        return _sorted(pool)

    # 2) Specialists are bowled out (or only the previous bowler remains) — throw
    #    the ball to a part-time batsman so the over can still be bowled.
    pool = _avail(part_timers)
    if pool:
        return _sorted(pool)

    if state.get("threetc_classic"):
        return []  # never relax the three-over cap
    # 3) Everyone is at quota / only the blocked bowler is left.
    if is_hundred(state):
        # Keep The Hundred's 20-ball-per-bowler cap strict — never relax quota
        # (which would offer an illegal 5th set). Only as a final resort relax
        # the 10-ball consecutive-spell rule so a set can still be bowled; with a
        # normal XI (44 sets of capacity vs 20 needed) this branch is unreachable.
        pool = _avail(xi, enforce_prev=False) or list(xi)
        return _sorted(pool)
    # T20: relax the back-to-back rule, then the quota, so play can always continue.
    pool = (_avail(xi, enforce_prev=False)
            or _avail(xi, enforce_quota=False, enforce_prev=False)
            or list(xi))
    return _sorted(pool)


def _fielding_quality(xi):
    """Average fielding quality (35-95) of a fielding XI.

    Players carry no dedicated fielding rating, so overall ``rating`` is the
    proxy (falling back to the bat/bowl mean). Feeds the drop-catch and
    misfield mechanics in engine/ball_outcome.calculate_outcome.
    """
    vals = []
    for p in xi or []:
        v = (p.get("fielding_rating") or p.get("rating")
             or (float(p.get("bat_rating") or 50) + float(p.get("bowl_rating") or 40)) / 2)
        try:
            vals.append(float(v))
        except (TypeError, ValueError):
            continue
    if not vals:
        return 65.0
    return max(35.0, min(95.0, sum(vals) / len(vals)))


def find_player(xi, roster_id):
    for p in xi:
        if p["roster_id"] == roster_id:
            return p
    return None


# ════════════════════════════════════════════════════════════════════
# Player traits (active only in /letsplay — personal-roster matches)
# ════════════════════════════════════════════════════════════════════
#
# Challenge League (/cipl) players carry no traits, so the trait hook below is
# never built for them and the engine call stays a no-op. /letsplay attaches a
# ``traits`` list to each player dict (see handlers/letsplay.py); those traits
# are folded into the engine's final outcome weights every ball via the generic
# ``weight_hook`` on engine.ball_outcome.calculate_outcome.

# trait_engine probability keys → engine raw-weight keys.
#
# Singles and doubles are in the map because traits work on them: Strike Rotator
# turns dots into singles, Gap Finder finds twos, Boundary Rider saves the four
# and concedes the two. Without those two rows their deltas were computed and
# then thrown away, so the traits looked equipped and did nothing.
_TRAIT_KEY_MAP = (("6", "Six"), ("4", "Four"), ("W", "Wicket"), ("dot", "Dot"),
                  ("1", "Single"), ("2", "Double"))


def _apply_trait_weights(raw_weights, striker_traits, bowler_traits, ctx,
                         collector=None):
    """Nudge the engine's raw outcome weights by the active player traits.

    Rescale the engine's weights to the legacy probability engine's ~0-100
    scale, apply the traits' relative changes, then rescale back. The engine
    renormalises afterwards. Relative changes are scale-independent, and the
    50/50 role shares, capping, stacking and level logic are reused verbatim,
    so /letsplay traits behave exactly like /cm and /wpm traits.

    When ``collector`` (a ``{"bat": set, "bowl": set}`` dict) is supplied, the
    traits that actually fired this ball are recorded — tagged by role and
    prefixed with their emoji — so the over summary can reveal them.
    """
    try:
        from services.trait_engine import apply_traits
    except Exception:
        return raw_weights
    total = sum(raw_weights.values())
    if total <= 0:
        return raw_weights
    scale = 100.0 / total
    probs = {tkey: raw_weights.get(ekey, 0.0) * scale
             for tkey, ekey in _TRAIT_KEY_MAP}
    try:
        activated = apply_traits(probs, striker_traits or [], bowler_traits or [], ctx)
    except Exception:
        logger.exception("letsplay trait application failed; ignoring this ball")
        return raw_weights
    new = dict(raw_weights)
    for tkey, ekey in _TRAIT_KEY_MAP:
        new[ekey] = max(0.0, probs.get(tkey, 0.0)) / scale
    if collector is not None and activated:
        _record_activated_traits(collector, activated, striker_traits, bowler_traits)
    return new


def _trait_label(t):
    name = t.get("display_name") or t.get("effect_key") or "Trait"
    return f"{name} Lv.{t.get('level', 1)}"


def _record_activated_traits(collector, activated, striker_traits, bowler_traits):
    """Classify the apply_traits 'Name Lv.X' strings into bat/bowl, with emoji."""
    from services.trait_engine import trait_allowed
    st = {_trait_label(t): t for t in (striker_traits or [])
          if trait_allowed(t.get("effect_key"), "batter")}
    bw = {_trait_label(t): t for t in (bowler_traits or [])
          if trait_allowed(t.get("effect_key"), "bowler")}
    for label in activated:
        if label in st:
            t = st[label]
            collector["bat"].add(f"{t.get('emoji', '✨')} {label}")
        elif label in bw:
            t = bw[label]
            collector["bowl"].add(f"{t.get('emoji', '✨')} {label}")
        else:
            collector["bowl"].add(f"✨ {label}")


def _trait_ctx(state, striker, bowler, bs, bws, streak, overs_total, innings,
               required_rr, balls_left, target, pitch):
    """Everything the trait engine may want to know about this delivery.

    See ``services.trait_engine`` for the contract: every key is optional and a
    handler that isn't told what it needs stays silent. This loop knows the most
    of any of them, so it fills the whole thing — the matchup traits (Spin
    Basher, Tail-End Hunter, Partnership Breaker, Golden Arm…) are only
    interesting because these numbers are available here.
    """
    try:
        from services.bowling_service import is_spinner
        is_spin = bool(is_spinner(bowler.get("bowl_style") or ""))
    except Exception:
        is_spin = None
    runs_needed = max(0, (target or 0) - state["total_runs"]) if target else 0
    return {
        "over": state["current_over"], "total_overs": overs_total,
        "innings": innings, "rrr": required_rr,
        "balls_left": balls_left, "runs_needed": runs_needed,
        "bat_balls_faced": bs.get("balls", 0), "bat_runs": bs.get("runs", 0),
        "bat_boundaries": bs.get("fours", 0) + bs.get("sixes", 0),
        "boundary_streak": (streak or {}).get("boundaries", 0),
        "bat_position": state.get("striker_idx", 0) + 1,
        "wickets": state.get("total_wickets", 0),
        "partnership_runs": state.get("partnership_runs", 0),
        "bowler_balls": bws.get("balls", 0), "bowler_runs": bws.get("runs", 0),
        "is_spin": is_spin,
        "bat_rating": striker.get("bat_rating") or striker.get("batting_rating"),
        "bowl_rating": bowler.get("bowl_rating") or bowler.get("bowling_rating"),
        "bat_hand": striker.get("bat_hand"), "bowl_hand": bowler.get("bowl_hand"),
        "striker_id": striker.get("roster_id"), "bowler_id": bowler.get("roster_id"),
        "pitch": pitch,
    }


def _make_trait_hook(striker_traits, bowler_traits, ctx, collector=None):
    """Return a one-arg weight hook (raw_weights -> raw_weights) bound to this
    delivery's traits + context, or None when neither side has any trait."""
    if not striker_traits and not bowler_traits:
        return None
    return lambda raw_weights: _apply_trait_weights(
        raw_weights, striker_traits, bowler_traits, ctx, collector)


def _make_environment_hook(conditions, ctx):
    """Per-ball weight hook for the dynamic conditions (dew/weather/overs).

    Thin wrapper over services.pitch_report so a missing module never crashes a
    delivery — returns None (no-op) on any failure or when there are no
    conditions to apply."""
    if not conditions:
        return None
    try:
        from services.pitch_report import make_environment_hook
        return make_environment_hook(conditions, ctx)
    except Exception:
        logger.exception("environment hook build failed; ignoring conditions")
        return None


def _make_conditions_hook(state, striker, bowler, ctx):
    """Conditions Engine v4 hook (``engine.sim.hook``), or None when it is
    switched off for this format, there are no conditions, or anything fails."""
    if not state.get("conditions"):
        return None
    try:
        from engine.sim.hook import make_conditions_hook
        return make_conditions_hook(state, striker, bowler, ctx)
    except Exception:
        logger.exception("conditions engine hook failed; falling back")
        return None


# Progressive throttle on the Wicket weight once wickets have already fallen in
# the CURRENT over. The momentum/collapse/consecutive-wicket layers in the
# game-state engine are recomputed after every ball, so each fresh wicket pushes
# the next ball's wicket chance up — left unchecked they stack toward the GSME
# clamp and produce unrealistic 4-5 wicket overs. Real T20 overs almost never
# yield more than two wickets; three is hat-trick-grade, four-plus effectively
# never. These scales keep the occasional double (and rare triple) without the
# cascade. Indexed by wickets already taken THIS over; 3+ falls back to the last.
_WICKET_OVER_THROTTLE = {1: 0.50, 2: 0.22, 3: 0.08}


def _make_wicket_cluster_hook(wkts_this_over):
    """Damp the per-ball Wicket weight after the first wicket of the over, so a
    single over can't realistically produce the 4-5 wicket cascades the raw
    momentum/collapse layers can otherwise stack up. Returns None (no-op) before
    the over's first wicket, so a normal delivery is completely unaffected."""
    if wkts_this_over <= 0:
        return None
    scale = _WICKET_OVER_THROTTLE.get(wkts_this_over, 0.08)

    def _hook(raw_weights):
        if "Wicket" not in raw_weights:
            return raw_weights
        rw = dict(raw_weights)
        rw["Wicket"] *= scale
        return rw

    return _hook


def _make_last_over_drama_hook(is_last_over, is_live_chase):
    """Mild final-over uplift so the last over of an innings swings harder — more
    big hits and late wickets, the tension of a finish coming down to the wire.
    A touch stronger during a live chase. Returns None (no-op) for every over
    except the innings' final over, so earlier overs are unchanged."""
    if not is_last_over:
        return None
    six = 1.32 if is_live_chase else 1.24
    four = 1.20 if is_live_chase else 1.14
    wkt = 1.24 if is_live_chase else 1.16
    dot = 0.84

    def _hook(raw_weights):
        rw = dict(raw_weights)
        if "Six" in rw:
            rw["Six"] *= six
        if "Four" in rw:
            rw["Four"] *= four
        if "Wicket" in rw:
            rw["Wicket"] *= wkt
        if "Dot" in rw:
            rw["Dot"] *= dot
        return rw

    return _hook


def _make_clutch_hook(runs_needed, balls_left, wickets_left, is_final_ball):
    """Death-overs "clutch" amplifier for a live LetsPlay chase.

    Unlike the scenario engine (which scripts a fixed run value and bypasses
    ratings/traits), this is a BOUNDED weight nudge layered on top of the normal
    rating/trait weights — so the batsman's rating, the bowler's rating and the
    active clutch traits (Finisher / Clutch / Death / Yorker) still decide the
    ball. It only tilts intent by how much the chase needs:

      • required-per-ball ``rpb`` high  → go big: Six/Four up, Singles down, and
        Dot AND Wicket up — swinging for the fence misses more often than
        milking a single does. (This used to cut dots while raising boundaries,
        which is free runs and is where the old inflated last-over win rates
        came from. The calibrated model in engine.chase_model now owns the
        closing overs; this hook only covers a scripted scenario finale that
        starts before them, and carries the same physics so the two agree.)
      • ``rpb`` low                     → play safe: Dot up, Six/Wicket down.
      • ``is_final_ball``               → maximum six-or-bust spread.

    Returns None when there's nothing to chase (defensive), leaving weights raw.
    """
    if balls_left <= 0:
        return None
    rpb = max(0.0, runs_needed) / balls_left

    # Intent factor 0..1: ~0 at rpb<=1 (cruising), ~1 at rpb>=2.5 (all-out).
    intent = max(0.0, min(1.0, (rpb - 1.0) / 1.5))

    six = 1.0 + 0.75 * intent          # up to 1.75
    four = 1.0 + 0.45 * intent         # up to 1.45
    wkt = 1.0 + 0.45 * intent          # up to 1.45 (going for it → risk)
    dot = 1.0 + 0.30 * intent          # up to 1.30 (the swing that misses)
    single = 1.0 - 0.40 * intent       # nobody is nudging it into the gap

    if rpb < 0.7:
        # Cruising home — protect wickets, milk singles, no need to slog.
        six, four, wkt, dot, single = 0.80, 0.90, 0.80, 1.25, 1.20

    if is_final_ball:
        # The very last ball of a live chase: crank the spread to the max within
        # bounds. Ratings/traits still pick who wins the moment.
        six = max(six, 1.85)
        four = max(four, 1.45)
        wkt = max(wkt, 1.55)
        dot = max(dot, 1.35)

    def _hook(raw_weights):
        rw = dict(raw_weights)
        if "Six" in rw:
            rw["Six"] *= six
        if "Four" in rw:
            rw["Four"] *= four
        if "Wicket" in rw:
            rw["Wicket"] *= wkt
        if "Dot" in rw:
            rw["Dot"] *= dot
        if "Single" in rw:
            rw["Single"] *= single
        return rw

    return _hook


def _make_variance_hook(v):
    """Variance Rule: shift the WHOLE innings up or down by one per-innings
    multiplier ``v`` — boost boundaries and trim dots symmetrically (Wicket
    untouched, so ratings and collapses still decide the result). Successive
    matches on the same pitch therefore fluctuate between the Floor and the
    Ceiling, most landing near Par. No-op when ``v`` is neutral."""
    if v is None or abs(v - 1.0) < 1e-6:
        return None
    dot_scale = max(0.1, 2.0 - v)   # v>1 → fewer dots; v<1 → more dots
    dbl_scale = 1.0 + (v - 1.0) * 0.5

    def _hook(raw_weights):
        rw = dict(raw_weights)
        if "Four" in rw:
            rw["Four"] *= v
        if "Six" in rw:
            rw["Six"] *= v
        if "Double" in rw:
            rw["Double"] *= dbl_scale
        if "Dot" in rw:
            rw["Dot"] *= dot_scale
        return rw

    return _hook


def _mult_hook(mult):
    """A weight hook that scales every outcome named in ``mult``.

    Shared by the two v3.0 layers below, which differ only in how they arrive at
    their multipliers — one place to change what "apply a multiplier table" means.
    """
    def _hook(raw_weights):
        rw = dict(raw_weights)
        for key, factor in mult.items():
            if key in rw:
                rw[key] *= factor
        return rw

    return _hook


def _make_dynamics_hook(state):
    """Tournament Dynamics — Captaincy Factors (the per-ball situational layer).

    A narrow, bounded multiplier on the BATTING side's scoring, driven by the
    frozen captaincy band in ``state["dynamics"]`` (the captain's CPI and
    knockout importance) and amplified by live match pressure. This is the ONLY
    place the captaincy *situational* effect enters the ball outcome; the fixed
    captain role bonus and the morale/unity small-team factors are applied once
    at match init through the effective ratings (never here), so nothing is
    double-counted. Inert unless the system is enabled for this match.
    """
    dyn = state.get("dynamics")
    if not dyn or not dyn.get("enabled"):
        return None
    sides = dyn.get("sides") or []
    if not sides:
        return None
    # Innings 1 → sides[0] bats; innings 2 → sides[1] bats (snapshot is built in
    # first-batting order to match cipl_play's bat/bowl arguments).
    idx = 0 if state.get("innings", 1) == 1 else 1
    if idx >= len(sides):
        return None
    band = (sides[idx] or {}).get("captaincy_band")
    if not band:
        return None
    try:
        from services import tournament_dynamics as _tdyn
        import math as _math
        # Pressure magnitude 0..1 from the chase accumulator; bounded so the
        # scale of ``pressure`` can never push the effect past the band width.
        pmag = _math.tanh(abs(float(state.get("pressure", 0.0))) / 50.0)
        m = _tdyn.captaincy_multiplier(band, pressure=pmag)
    except Exception:
        return None
    if abs(m - 1.0) < 1e-6:
        return None
    dot_scale = (1.0 / m) if m > 0 else 1.0
    # Scale the batting side's scoring outcomes up (and dots down) when the
    # captaincy tilt is positive; the inverse when negative. Keys absent from the
    # raw weights are ignored by _mult_hook.
    return _mult_hook({"Four": m, "Six": m, "Double": m,
                       "Single": 1.0 + (m - 1.0) * 0.5, "Dot": dot_scale})


def _make_dps_hook(state, pitch):
    """Dynamic Pitch State (v3.0 section 2): the *character* the surface takes on
    in the second innings.

    ``engine.ball_outcome._apply_pitch_wear`` already supplies the slow, generic
    drift, driven by :func:`engine.pitch_state.carry_wear` — but it only knows
    four pitches and cannot express "after over 16" or "overs 7-12". This hook
    supplies the part it cannot: the per-pitch, per-phase identity. The two do
    not overlap, so the pitch is applied once.

    No-op in the first innings, which is the whole point — the surface has to be
    the same one both sides played on, and different by the time the chase gets
    to it.
    """
    if mtest_rules.is_test(state):
        if state["mtest"]["innings"] < 3:
            return None
    elif state.get("innings") != 2:
        return None
    mult = pitch_state.innings2_effects(
        pitch,
        state.get("current_over", 1),
        state.get("overs", 20),
        is_spin=approach_modifiers.is_spin(
            _adapt_player(state.get("current_bowler") or {}).get("bowling_type")),
    )
    if not mult:
        return None

    return _mult_hook(mult)


def _make_ground_hook(state, bowling_type):
    """Home grounds: what earlier matches of the tournament left of this pitch
    (``services.home_ground``). Frozen before the toss, the same for both sides."""
    ground = state.get("home_ground")
    if not ground:
        return None
    from services import home_ground
    mult = home_ground.effects(ground, spin=approach_modifiers.is_spin(bowling_type), innings=state.get("innings", 1))
    return _mult_hook(mult) if mult else None


def _make_mpi_hook(state):
    """Momentum-Pressure Index (v3.0 section 8C).

    The two accumulators are updated once per completed over (see
    :func:`_update_mpi`); this reads their current net value and applies the band
    it falls in to every ball of the over. Inert in the neutral band, which is
    where most of an innings is spent.
    """
    net = momentum_engine.mpi(state.get("momentum", 0.0),
                              state.get("pressure", 0.0))
    mult = momentum_engine.mpi_effects(net)
    if not mult:
        return None

    return _mult_hook(mult)


# Dot-ball pressure. A batter who has not scored for several balls stops
# playing the percentages and goes looking for the boundary — which is exactly
# why a maiden over is a rare, remarked-upon event in T20 rather than a routine
# one. Measured before this existed, the engine bowled a maiden in 1.03% of
# overs against a real-world 0.25%: dots were clustering (an intent holds for a
# whole over, and the pressure layers reinforce it) with nothing modelling the
# batter's response to being tied down.
#
# Keyed on the run of dots the batter has just played out, and it lifts the
# wicket weight alongside the boundary weight, because the forced shot is the
# one that gets people out. Nothing fires below three: two dots is a good over
# so far, not pressure.
DOT_PRESSURE = {
    3: {"Dot": 0.82, "Single": 1.08, "Four": 1.12, "Six": 1.12, "Wicket": 1.06},
    4: {"Dot": 0.60, "Single": 1.14, "Four": 1.24, "Six": 1.26, "Wicket": 1.12},
    5: {"Dot": 0.40, "Single": 1.20, "Four": 1.36, "Six": 1.42, "Wicket": 1.18},
}
DOT_PRESSURE_MAX = max(DOT_PRESSURE)
DOT_PRESSURE_CARRY = 0.35


def _trailing_dots(over_timeline):
    """How many dots the batter has just played out, unbroken.

    Wides and no-balls neither break the run nor extend it — the batter did not
    face a legal ball, so the pressure is unchanged.
    """
    run = 0
    for mark in reversed(over_timeline or []):
        if mark == "0":
            run += 1
        elif extra_kind(mark):
            continue
        else:
            break
    return run


# ── Match drama bookkeeping (services.match_drama / services.sledging) ──
# Pressure at or above this is worth calling out by name in the commentary and
# the over summary ("Nerves! … sprays it wide"). Below it the mistake still
# happens more often than usual, it just reads as an ordinary one.
PRESSURE_CALLOUT = 0.35


def _new_over_drama():
    return {"drops": [], "sledges": [],
            "pressure": {"wides": 0, "noballs": 0, "drops": 0,
                         "mixups": 0, "misfields": 0}}


def _record_drop(state, drama, striker, fielder, bowler, batter_runs, bowl_p):
    """Log a dropped catch for the announcement, the batter's lives and the
    end-of-match "costliest drop". Returns the drop record."""
    rid = str(striker.get("roster_id"))
    bs = state["bat_stats"].setdefault(rid, _new_bat_stat())
    bs["lives"] = int(bs.get("lives") or 0) + 1
    # The first life is the one a later fifty or hundred is measured from.
    bs.setdefault("dropped_on", batter_runs)
    pressed = bowl_p >= PRESSURE_CALLOUT
    drop = {"batter": striker.get("name", ""), "batter_rid": rid,
            "fielder": fielder, "bowler": bowler.get("name", ""),
            "batter_runs": int(batter_runs), "innings": state.get("innings", 1),
            "team": state.get("bat_team_name", ""),
            "fielding_team": state.get("bowl_team_name", ""),
            "over": format_overs(state), "score": format_score(state),
            "pressure": pressed}
    drama["drops"].append(drop)
    if pressed:
        drama["pressure"]["drops"] += 1
    state.setdefault("drops", []).append(dict(drop))
    return drop


def costliest_drop(state):
    """The drop that cost the most: ``(drop, runs_after)`` or ``None``.

    Runs after the life are read from the batter's final score in the innings
    the drop happened in (both innings' cards are kept on the state).
    """
    best = None
    for d in state.get("drops") or []:
        inn = d.get("innings", 1)
        cards = (state.get("inn1_bat_stats") if inn == 1 and state.get("innings") == 2
                 else state.get("bat_stats")) or {}
        final = int((cards.get(str(d.get("batter_rid"))) or {}).get("runs") or 0)
        cost = final - int(d.get("batter_runs") or 0)
        if cost > 0 and (best is None or cost > best[1]):
            best = (d, cost)
    return best


def _append_to_last_ball_row(state, text):
    """Add a line to the most recent ball row in the commentary feed."""
    for entry in reversed(state.get("commentary_log") or []):
        if isinstance(entry, dict) and "runs" in entry:
            entry["text"] = f"{entry.get('text', '')} {text}".strip()
            return


def _after_ball_sledge(state, drama, oc, striker, bowler, batter_adapted,
                       bowl_adapted, over_timeline, bowl_p, innings, is_out):
    """Per legal ball: wear down any sledge the striker carries, then roll for
    a new exchange. Never raises — chirp is not worth an over."""
    if state.get("official_event"):
        return
    try:
        srid = str(striker.get("roster_id"))
        sledging.tick(state, srid, dismissed=is_out)
        runs = int(oc.get("runs") or 0)
        is_extra = bool(oc.get("is_extra"))
        prev = state.get("sledge_prev")
        trigger = sledging.pick_trigger(
            wicket=is_out, dropped=bool(oc.get("dropped_catch")), runs=runs,
            is_extra=is_extra, prev_was_dot=(prev == "dot"),
            trailing_dots=_trailing_dots(over_timeline),
            prev_was_boundary=(prev == "boundary"),
            chase_tight=(innings == 2 and bowl_p >= PRESSURE_CALLOUT))
        state["sledge_prev"] = ("other" if (is_out or is_extra) else
                                "boundary" if runs in (4, 6) else
                                "dot" if runs == 0 else "other")
        if not trigger:
            return
        fielder = (drama["drops"][-1]["fielder"]
                   if trigger == "drop" and drama.get("drops")
                   else _pick_fielder(state, bowler))
        event = sledging.maybe_sledge(
            state, trigger, batter=striker.get("name", ""),
            bowler=bowler.get("name", ""), fielder=fielder,
            batter_rid=None if is_out else srid,
            batter_rating=batter_adapted.get("batting_rating", 50),
            bowler_rating=bowl_adapted.get("bowling_rating", 50),
            ball_no=balls_bowled(state))
        if event:
            drama["sledges"].append(event)
            # Retain actual engine-generated exchanges, not commentary guesses.
            state.setdefault("record_sledges", []).append({
                **event, "innings": innings, "over": state.get("current_over"),
                "legal_ball": balls_bowled(state), "delivery_seq": len(state.get("record_deliveries") or []),
                "batting_team": state.get("bat_team_name"), "bowling_team": state.get("bowl_team_name"),
                "batter_rid": striker.get("roster_id"), "batter_id": striker.get("player_id"),
                "bowler_rid": bowler.get("roster_id"), "bowler_id": bowler.get("player_id"),
            })
            _push_card(state, {"type": "sledge", "name": striker.get("name", ""),
                               "text": "🗣️ " + " ".join(event["lines"])})
    except Exception:
        logger.exception("sledging failed (non-fatal)")


def _make_dot_pressure_hook(dot_streak, current_over_dots=None):
    """Weight hook for a batter who has been tied down. See ``DOT_PRESSURE``."""
    tier = min(dot_streak, DOT_PRESSURE_MAX)
    mult = DOT_PRESSURE.get(tier)
    if not mult:
        return None
    if current_over_dots is None or current_over_dots >= tier:
        return _mult_hook(mult)
    local = DOT_PRESSURE.get(current_over_dots, {})
    # The streak still matters after a break. Consecutive dots in the current
    # over bring the stronger urgency because the batter has less time to reset.
    return _mult_hook({
        bucket: local.get(bucket, 1.0) + DOT_PRESSURE_CARRY * (factor - local.get(bucket, 1.0))
        for bucket, factor in mult.items()
    })


def _longest_dot_run(over_timeline):
    """Longest run of consecutive dots in an over's timeline.

    Only true dot balls count: a wide is not a dot the batter faced, and the
    momentum rule this feeds is about a batter who cannot get the ball away.
    """
    best = run = 0
    for mark in over_timeline or []:
        if mark == "0":
            run += 1
            best = max(best, run)
        elif extra_kind(mark):
            continue          # not a ball faced — neither breaks nor extends
        else:
            run = 0
    return best


def _update_mpi(state, over_runs, over_wkts, over_timeline,
                partnership_before, partnership_after, bpu):
    """Advance Momentum (8A) and, in a chase, Pressure (8B) by one over, and
    append both to the per-over histories the analysis report draws from.

    Called once per *completed* over. A part-over — the last of an innings, or
    one interrupted — moves neither accumulator, because both tables are written
    in whole overs and a two-ball over would otherwise read as a strangling.
    """
    boundaries = sum(1 for m in over_timeline or [] if m in ("4", "6"))
    state["momentum"] = momentum_engine.update_momentum(
        state.get("momentum", 0.0),
        {
            "runs": over_runs,
            "wickets": over_wkts,
            "boundaries": boundaries,
            "is_maiden": over_runs == 0,
            "longest_dot_run": _longest_dot_run(over_timeline),
            "partnership_before": partnership_before,
            "partnership_after": partnership_after,
        })

    if state.get("innings") == 2 and state.get("target"):
        balls_left = total_balls(state) - balls_bowled(state)
        runs_needed = int(state["target"]) - int(state["total_runs"])
        required_rr = (runs_needed / balls_left * 6.0) if balls_left > 0 else 0.0
        # A boundary is only "relief" if it actually pulled the ask back — the
        # doc's "reduces the RRR gap by 1.0+". One boundary in an over of 6 does
        # that; one in an over of 6 that also went for a wicket may not, so it is
        # measured against the rate, not counted off the timeline.
        rr_before = ((runs_needed + over_runs) / (balls_left + bpu) * 6.0
                     if (balls_left + bpu) > 0 else 0.0)
        relief = 1 if (boundaries and rr_before - required_rr >= 1.0) else 0
        state["pressure"] = momentum_engine.update_pressure(
            state.get("pressure", 0.0),
            {
                "required_rr": required_rr,
                "current_rr": current_run_rate(state),
                "overs_left": max(0, balls_left) // max(1, bpu),
                "dots_last_6": sum(1 for m in (over_timeline or [])[-bpu:]
                                   if m == "0"),
                "relief_boundaries": relief,
                "wickets": over_wkts,
                "runs_needed": runs_needed,
                "wickets_in_hand": (state.get("wicket_limit", WICKET_LIMIT)
                                    - state["total_wickets"]),
            })

    state.setdefault("momentum_history", []).append(round(state["momentum"], 2))
    state.setdefault("pressure_history", []).append(round(state.get("pressure", 0.0), 2))


def _make_floor_hook(state, pitch):
    """Section 1.1: once the batting side is several wickets down and short of the
    pitch's expected Floor, the tail digs in and swings — damp Wicket and lift
    Four/Six, scaled by how far below the Floor the score is and how many are
    down.

    Two lines feed the scaling, and the stronger of them wins. The pitch's own
    Floor is relative (190 on Flat, 120 on Dusty) and drives the Sub-130 Collapse
    Threshold; ``COLLAPSE_HARD_FLOOR`` is absolute and drives the global
    "sub-100 stays under 2%" rule, which is the same number on every surface.

    Bounded (Wicket never below ``FLOOR_WICKET_SCALE_MIN``) so genuine collapses
    still happen. No-op above threshold."""
    wkts = state.get("total_wickets", 0)
    if wkts < FLOOR_MIN_WICKETS:
        return None
    dyn = ground_config.get_scoring_dynamics(pitch) or {}
    # Key to the pitch's own expected Floor — scores rarely dip below it, so a
    # side collapsing under it gets tail resistance until it climbs back toward it.
    floor = int(dyn.get("floor", FLOOR_GLOBAL))
    runs = state.get("total_runs", 0)
    # Both lines have to be clear before the hook stands down. Gating only on the
    # pitch Floor put a hole in the absolute term on every surface whose Floor is
    # under it: a Dusty Floor is 120, so a side five down for 125 was past the
    # relative line and returned here, never reaching the Sub-100 term that was
    # still worth something to them.
    if runs >= max(floor, COLLAPSE_HARD_FLOOR + COLLAPSE_HARD_FADE):
        return None
    # 0 at the floor → 1 when half the floor short. Clamped at 0 because past
    # that Floor — which is now reachable, see above — it goes negative.
    deficit = max(0.0, min(1.0, (floor - runs) / max(1.0, floor * 0.5)))
    # …but never less than the absolute Sub-100 term, whatever the pitch.
    hard = min(1.0, (COLLAPSE_HARD_FLOOR + COLLAPSE_HARD_FADE - runs)
               / float(COLLAPSE_HARD_FADE))
    deficit = max(deficit, max(0.0, hard))
    wkt_urgency = (wkts - FLOOR_MIN_WICKETS + 1) / (WICKET_LIMIT - FLOOR_MIN_WICKETS + 1)
    strength = min(1.0, deficit * (0.78 + 0.22 * wkt_urgency))
    wkt_scale = 1.0 - (1.0 - FLOOR_WICKET_SCALE_MIN) * strength
    bdry_scale = 1.0 + (FLOOR_BOUNDARY_MAX - 1.0) * strength

    def _hook(raw_weights):
        rw = dict(raw_weights)
        if "Wicket" in rw:
            rw["Wicket"] *= wkt_scale
        if "Four" in rw:
            rw["Four"] *= bdry_scale
        if "Six" in rw:
            rw["Six"] *= bdry_scale
        if "Dot" in rw:
            rw["Dot"] *= (1.0 - 0.15 * strength)
        return rw

    return _hook


def _make_no_collapse_hook(state):
    """Fighting Match Rule (2nd innings): keep a chase alive and deep. When the
    chasing side has slipped behind the even par-chase line, damp Wicket so they
    keep wickets in hand rather than folding — scaled by how far behind par they
    are. This tightens the losing margin and carries the game into the closing
    overs WITHOUT manufacturing a win: it adds no scoring (``CORRIDOR_BOUNDARY_MAX``
    is 1.0 by default — pure anti-fold), disengages the moment the score reaches
    par, and the result is still arbitrated by the total-band chase baseline + the
    back-overs matrix steer. No-op in innings 1, the opening overs, or when ahead."""
    if state.get("innings") != 2 or not state.get("target"):
        return None
    innings_balls = total_balls(state)
    bowled = balls_bowled(state)
    if bowled < CORRIDOR_BALLS_FROM or bowled >= innings_balls:
        return None
    target = int(state["target"])
    par_line = target * (bowled / innings_balls)   # runs an even chase would have
    behind = par_line - state.get("total_runs", 0)
    if behind <= 0:
        return None
    strength = min(1.0, behind / CORRIDOR_GAP_RUNS)
    wkt_scale = 1.0 - (1.0 - CORRIDOR_WICKET_DAMP_MIN) * strength
    bdry_scale = 1.0 + (CORRIDOR_BOUNDARY_MAX - 1.0) * strength

    def _hook(raw_weights):
        rw = dict(raw_weights)
        if "Wicket" in rw:
            rw["Wicket"] *= wkt_scale
        # Boundary lift is gated by CORRIDOR_BOUNDARY_MAX (1.0 by default = none).
        # No Dot reduction: the corridor must not add scoring — it only stops the
        # fold (see docstring), so a losing chase loses close, never gets dragged
        # back into a win.
        if bdry_scale != 1.0:
            if "Four" in rw:
                rw["Four"] *= bdry_scale
            if "Six" in rw:
                rw["Six"] *= bdry_scale
        return rw

    return _hook


def _compose_hooks(*hooks):
    """Combine weight hooks into one, applied left to right. Drops Nones and
    returns the single hook (or None) when zero/one remain."""
    real = [h for h in hooks if h is not None]
    if not real:
        return None
    if len(real) == 1:
        return real[0]

    def _composed(raw_weights):
        w = raw_weights
        for h in real:
            out = h(w)
            if out:
                w = out
        return w

    return _composed


# ════════════════════════════════════════════════════════════════════
# Score / chase helpers
# ════════════════════════════════════════════════════════════════════

# The bowlers a chasing side does not want to face in the closing overs. Keyed on
# ``effect_key`` — the trait engine's own identifier, and the only field that is
# stable: ``display_name`` is admin-editable, so matching on it would leave this
# rule one rename away from silently never firing. These are exactly the two
# effects in services.trait_engine that gate themselves on the death overs.
# /cipl players carry no traits at all, so this is a /letsplay rule in practice.
_DEATH_TRAIT_KEYS = {"bowl_death", "bowl_yorker"}


def _has_death_trait(bowler):
    """True when this bowler carries a death-overs trait (Section 9 Step 2)."""
    for trait in (bowler or {}).get("traits") or ():
        key = trait.get("effect_key") if isinstance(trait, dict) else trait
        if str(key or "").strip().lower() in _DEATH_TRAIT_KEYS:
            return True
    return False


def _powerplay_runs(state):
    """Runs the side currently batting scored in its powerplay.

    Read off ``over_runs`` rather than tracked separately: the list is one entry
    per completed over from the start of the innings, so the powerplay is just
    its first N entries, and it cannot drift out of step with the score.
    """
    pp = (_spec(state)["powerplay_units"] if int(state.get("overs") or 20) >= 20
          else max(1, round(int(state.get("overs") or 20) * 0.3)))
    return sum(int(r or 0) for r in (state.get("over_runs") or [])[:pp])


def _clamp_pct(v):
    """Keep a surfaced win% off the 0/100 rails — no chase is certain until the
    winning runs are hit, the same convention engine.chase_chance holds to."""
    return max(1.0, min(99.0, float(v)))


def chase_balls_left(state):
    """Legal balls left in the innings — the controller's window and the axis
    the calibrated table is keyed on. Derived from ``balls_bowled``, which
    counts legal deliveries only, so a wide never shortens the window."""
    return total_balls(state) - balls_bowled(state)


def _live_chase(state):
    """``(runs needed, legal balls left)`` for a live 2nd-innings chase, or None.

    Tolerant of a partial state: read-only callers such as the broadcast win bar
    hand this whatever they are holding, and a missing ball counter should mean
    "not a last over", not a crash.
    """
    try:
        if state.get("innings") != 2 or not state.get("target"):
            return None
        balls_left = chase_balls_left(state)
        int(state["total_runs"])          # absent or garbled: not a live chase
        runs_needed = ispl_rules.state_runs_required(state)
    except (KeyError, TypeError, ValueError):
        return None
    if balls_left <= 0 or runs_needed <= 0:
        return None
    return runs_needed, balls_left


def _chase_inputs(state, fielding_quality=None):
    """Everything :func:`engine.chase_model.target_probabilities` needs, read off
    a live 2nd-innings state. Returns None when this is not a live chase.

    Shared deliberately between the controller and :func:`chase_chance_now`, so
    the win% the analysis report charts is the same number the simulation was
    steered onto rather than a second opinion from a different model.
    """
    live = _live_chase(state)
    if not live:
        return None
    runs_needed, balls_left = live

    order = state.get("batting_order", []) or []
    s_idx, ns_idx = state.get("striker_idx", 0), state.get("non_striker_idx", 1)
    striker = order[s_idx] if s_idx < len(order) else {}
    non_striker = order[ns_idx] if ns_idx < len(order) else {}
    bowler = state.get("current_bowler") or {}
    bs = state.get("bat_stats", {}).get(str(striker.get("roster_id")), {})
    ns_bs = state.get("bat_stats", {}).get(str(non_striker.get("roster_id")), {})

    # Who walks in on a wicket — the continuation after a dismissal is priced
    # on them, so a side with a rabbit to come really is worse off at the death.
    nxt = state.get("next_batsman_idx", 2)
    next_in = order[nxt] if nxt < len(order) else {}
    bowling_type = approach_bowling_type(bowler) if bowler else None

    def matchup_rating(player):
        rating = float(player.get("bat_rating", 50) or 50)
        if bowling_type and player:
            rating += approach_modifiers.batting_matchup_delta(player, bowling_type)
        return max(1.0, min(100.0, rating))

    return {
        "runs_needed": runs_needed,
        "balls_left": balls_left,
        "striker_bat": matchup_rating(striker),
        "next_bat": matchup_rating(next_in) if next_in else None,
        "non_striker_bat": matchup_rating(non_striker),
        "bowler_rating": int(bowler.get("bowl_rating", 50) or 50),
        "bowler_spell_unit": bowling_spell_unit(state, bowler) if bowler else 1,
        "wickets_in_hand": (state.get("wicket_limit", WICKET_LIMIT)
                            - int(state.get("total_wickets", 0))),
        "striker_balls": int(bs.get("balls", 0) or 0),
        "non_striker_balls": int(ns_bs.get("balls", 0) or 0),
        "striker_traits": striker.get("traits"),
        "bowler_traits": bowler.get("traits"),
        "pitch": state.get("pitch_type"),
        "momentum": state.get("momentum", 0.0),
        "pressure": state.get("pressure", 0.0),
        "conditions": state.get("conditions"),
        "fielding_quality": fielding_quality,
        "part_time_bowler": is_part_time_bowler(bowler),
    }


def chase_model_active(state):
    """True when the calibrated controller owns this delivery: the final
    ``balls_per_unit`` legal balls of a live chase, with wickets still in hand.

    Keyed on balls left in the INNINGS rather than on the over number, so a
    rain-shortened innings, a Hundred set (5 balls) and an over that starts with
    fewer balls left than a full unit all land in the right place by themselves.
    """
    if (odi_approach.is_odi(state) or mtest_rules.is_test(state)
            or not CHASE_MODEL_CONTROL):
        return False
    if int(state.get("total_wickets", 0)) >= state.get("wicket_limit", WICKET_LIMIT):
        return False
    live = _live_chase(state)
    return bool(live) and live[1] <= CHASE_MODEL_BALLS


def chase_model_display(state):
    """True when the model, not the matrix, should supply the live win%.

    Wider than :func:`chase_model_active`: the model steers the last five overs
    but is the honest estimate for the whole second innings, and the chart has
    no reason to fall back to a model that reads a routine chase as 20%.
    """
    return (CHASE_MODEL_CONTROL and not mtest_rules.is_test(state)
            and bool(_live_chase(state)))


def _make_chase_hook(state, fielding_quality=None, free_hit=False,
                     extra_free_ball_share=chase_model.EXTRA_FREE_BALL_SHARE):
    """The calibrated last-over controller as a weight hook, or None.

    Composed after the natural weights — ratings,
    traits, pitch, conditions, approach, pressure and every bounded nudge above
    are already priced in. What it solves for is the residual between what those
    weights would produce and what real cricket produces, which is why it is a
    correction rather than an override.

    Wrapped like :func:`_make_environment_hook`: any failure degrades to "no
    controller" rather than killing a delivery.
    """
    try:
        inputs = _chase_inputs(state, fielding_quality)
        if not inputs:
            return None
        return chase_model.make_chase_hook(inputs, free_hit=free_hit,
                                           window=CHASE_MODEL_BALLS,
                                           extra_free_ball_share=extra_free_ball_share)
    except Exception:
        logger.exception("last-over controller build failed; ignoring this ball")
        return None


def chase_chance_now(state):
    """Live chasing-chance estimate for the current 2nd-innings situation, or
    None when not a live chase. Safe to surface read-only — it never decides the
    result.

    Answered by the calibrated chase model (engine.chase_model) for the whole
    second innings — the same model the simulation is steered by at the death,
    so the number shown is never a second opinion on the match being played.

    The runs-needed x wickets matrix in engine.chase_chance remains only as the
    fallback for CC_CHASE_MODEL=0. It cannot see the clock: it reads any ask up
    to 15 runs as 86% however many balls are left, and collapses everything
    above 51 into one row, so it pinned a routine chase at 20% from ball one.
    """
    if state.get("innings") != 2 or not state.get("target"):
        return None
    balls_left = total_balls(state) - balls_bowled(state)
    runs_needed = ispl_rules.state_runs_required(state)
    if balls_left <= 0 or runs_needed <= 0:
        return None
    if odi_approach.is_odi(state):
        wickets = state["total_wickets"]
        return {"runs_needed": runs_needed, "wickets_lost": wickets,
                "wickets_remaining": 10 - wickets,
                "chasing_chance": round(100 * odi_approach.forecast(state))}
    if ispl_engine.is_live(state):
        chasing = int(round(_clamp_pct(100 * ispl_engine.state_chase_chance(state))))
        lost = int(state["total_wickets"])
        return {"runs_needed": runs_needed, "wickets_lost": lost,
                "wickets_remaining": state.get("wicket_limit", WICKET_LIMIT) - lost,
                "chasing_chance": chasing, "defending_chance": 100 - chasing,
                "source": "street"}
    # Same dict shape as final_chase_chance, so chase_history, the analysis
    # report and the arena win bar are all unchanged.
    if chase_model_display(state):
        inputs = _chase_inputs(state)
        if inputs:
            probs = chase_model.target_probabilities(**inputs)
            chasing = int(round(_clamp_pct(probs["win"])))
            return {
                "runs_needed": runs_needed,
                "wickets_lost": int(state["total_wickets"]),
                "wickets_remaining": inputs["wickets_in_hand"],
                "base_chasing_chance": int(round(chase_model.target_probabilities(
                    runs_needed, balls_left)["win"])),
                "total_modifier": round(
                    chase_model.situational_shift(**inputs), 2),
                "chasing_chance": chasing,
                "defending_chance": 100 - chasing,
                "source": "chase_model",
            }
    order = state.get("batting_order", []) or []
    s_idx, ns_idx = state.get("striker_idx", 0), state.get("non_striker_idx", 1)
    striker = order[s_idx] if s_idx < len(order) else {}
    non_striker = order[ns_idx] if ns_idx < len(order) else {}
    bowler = state.get("current_bowler") or {}
    s_runs = state.get("bat_stats", {}).get(str(striker.get("roster_id")), {}).get("runs", 0)
    pitch = state.get("pitch_type")
    # Section 9 Step 2. Momentum comes from the tracked accumulators when they
    # exist; a caller that has not run an over yet still gets the old required-
    # rate proxy, so the estimate is never worse than it was.
    # Gated on the *history*, not on the accumulators being non-zero: they are
    # floats starting at 0.0, and an over with no momentum event at all — 4 to 11
    # runs, no boundary, no maiden, no dot run, no wicket — leaves momentum at
    # exactly 0.0. Reading that as "not tracked yet" would drop back to the
    # required-rate proxy for that one over, and the two estimators have
    # different ranges (±10/12 against ±6), so the live chance and the
    # chase_history series would jump scales mid-innings and back again.
    if state.get("momentum_history") or state.get("pressure_history"):
        momentum_mod = chase_chance.mpi_modifier(state.get("momentum", 0.0),
                                                 state.get("pressure", 0.0))
    else:
        required_rr = runs_needed / balls_left * 6.0
        recent = (state.get("ball_history") or [])[-6:]
        recent_runs = sum(int(b.get("runs", 0) or 0) for b in recent)
        momentum_mod = chase_chance.momentum_modifier(required_rr, recent_runs,
                                                      len(recent))
    situation_mod = (
        chase_chance.powerplay_modifier(_powerplay_runs(state))
        + chase_chance.deterioration_modifier(pitch, 2)
        + chase_chance.nothing_to_lose_modifier(state.get("target"), pitch))
    info = chase_chance.final_chase_chance(
        runs_needed, int(state["total_wickets"]),
        batter_mod=chase_chance.batter_modifier(striker, non_striker, s_runs),
        bowler_mod=chase_chance.bowler_modifier(
            bowler, is_emergency=is_part_time_bowler(bowler),
            is_death_phase=approach_phase(state) == "death",
            has_death_trait=_has_death_trait(bowler)),
        pitch_mod=chase_chance.pitch_modifier(pitch),
        momentum_mod=momentum_mod,
        situation_mod=situation_mod,
    )
    # The matrix is keyed only on runs+wickets; fold in the balls actually left so
    # an out-of-reach ask (e.g. 16 off 1) correctly favours the defence.
    return chase_chance.apply_feasibility(info, runs_needed, balls_left)


def balls_bowled(state):
    bpu = balls_per_unit(state)
    return (state["current_over"] - 1) * bpu + state["current_ball"]


def format_overs(state):
    b = balls_bowled(state)
    if is_hundred(state):
        # The Hundred has no overs — progress is shown as a ball count.
        return f"{b} balls"
    return f"{b // 6}.{b % 6}"


def format_score(state):
    return f"{state['total_runs']}/{state['total_wickets']}"


def current_run_rate(state):
    """Runs per over so far (0.0 before any legal ball is bowled)."""
    balls = balls_bowled(state)
    if balls <= 0:
        return 0.0
    return state["total_runs"] / balls * 6.0


def chase(state):
    if state.get("innings") != 2 or not state.get("target"):
        return None
    target = int(state["target"])
    # An unfinished ISPL 50-50 over is priced in, so passing the target only
    # wins once the total also gets there after the swing.
    runs_req = ispl_rules.state_runs_required(state)
    balls_left = max(0, total_balls(state) - balls_bowled(state))
    rrr = (runs_req / balls_left * 6.0) if balls_left > 0 else 0.0
    return {"target": target, "runs_required": runs_req,
            "balls_remaining": balls_left, "rrr": rrr}


def is_innings_over(state):
    c = chase(state)
    if c and c["runs_required"] == 0:
        return True
    if state["total_wickets"] >= state.get("wicket_limit", WICKET_LIMIT):
        return True
    if balls_bowled(state) >= total_balls(state):
        return True
    return False


# ════════════════════════════════════════════════════════════════════
# Over simulation
# ════════════════════════════════════════════════════════════════════

def _make_test_hook(state, striker, bowler, bowling_type):
    """Ball age, form, stamina and the draw fielders (``services.mtest_rules``)."""
    if not mtest_rules.is_test(state):
        return None
    return _mult_hook(mtest_rules.multipliers(
        state, striker, bowler, approach_modifiers.is_spin(bowling_type)))


def _make_set_finisher_hook(state):
    """Modest final-ball edge for the set striker when chase steering is off."""
    situation = chase(state)
    if (not situation or situation["balls_remaining"] != 1
            or not 0 < situation["runs_required"] <= 4):
        return None
    if is_innings_over(state):
        return None
    striker = state["batting_order"][state["striker_idx"]]
    bs = state["bat_stats"].get(str(striker["roster_id"]), {})
    if bs.get("balls", 0) < 40 or bs.get("out"):
        return None
    return _mult_hook({key: 1.2 for key, runs in (
        ("Single", 1), ("Double", 2), ("Three", 3), ("Four", 4), ("Six", 6))
        if runs >= situation["runs_required"]})


def _resolve_running_wicket(outcome, runs_needed):
    """Resolve the completed runs and ends on a naturally sampled run-out."""
    if outcome.get("wicket_type") != "Run Out":
        return outcome
    runs = random.choices((0, 1, 2), weights=(55, 40, 5))[0]
    if 0 < runs_needed <= runs:
        # Play ends as soon as the winning run is completed.
        return dict(outcome, type="run", runs=runs_needed, wicket_type=None,
                    batter_out=False, mixup=False)
    return dict(outcome, runs=runs, run_out_non_striker=random.random() < 0.35,
                run_out_crossed=random.random() < 0.5)


def simulate_over(state, pause_on_wicket=False, pause_after_delivery=False):
    """Simulate the current over using the stored approaches. Mutates state and
    returns a summary dict for rendering. Auto-advances batsmen on wickets and
    stops early on all-out / target reached / innings end.

    ``pause_on_wicket`` lets the batting captain choose who walks in. When a
    wicket falls and there is a real choice to make (the innings goes on and at
    least two batsmen are still to come), the over stops right after that ball:
    the partly-bowled over is parked in ``state["over_in_progress"]`` and a
    ``{"paused": True, ...}`` dict is returned instead of the summary. Put the
    new batsman in with :func:`bring_in_batsman`, then call this again — it picks
    the over up at the next ball and returns the summary of the WHOLE over.

    ``pause_after_delivery`` also parks after each non-terminal delivery,
    including wides/no-balls, returning ``delivery_paused``. This lets the live
    finale save and reveal a ball before the next one is sampled. Wicket picks
    take priority and still return ``paused``.
    """
    if state.get("concussion_pending"):
        raise ValueError("Play is paused for a concussion substitute.")
    is_odi = odi_approach.is_odi(state)
    _ispl = ispl_rules.is_ispl(state)
    _street = ispl_engine.is_live(state)
    _test = mtest_rules.is_test(state)
    if is_odi:
        odi.validate_reference(odi.settings(state))
    if is_odi and is_innings_over(state):
        raise odi.ODIUnavailable("This ODI innings has already ended.")
    if is_odi and state.get("over_in_progress"):
        pending = (state.get("current_bowler") or {}).get("roster_id")
        if pending != state["over_in_progress"].get("odi_bowler_rid") or pending == state.get("prev_bowler_rid"):
            raise odi.ODIUnavailable("The ODI over is paused with an invalid bowler.")
        p = state["current_bowler"]
        bowled = _bowler_legal_balls(state, pending)
        if bowled - state["current_ball"] + 6 > quota_for(state, p) * 6:
            raise odi.ODIUnavailable("The ODI over would exceed the bowler's quota.")
    if is_odi and not state.get("over_in_progress"):
        pending = (state.get("current_bowler") or {}).get("roster_id")
        if pending not in {p["roster_id"] for p in eligible_bowlers(state)}:
            raise odi.ODIUnavailable("Choose a legal ODI bowler before continuing.")
    bat_app = state.get("batting_approach")
    bowl_app = state.get("bowling_approach")
    bowler = state["current_bowler"]
    bowler_rid = str(bowler["roster_id"])
    pitch = state.get("pitch_type", "Hard")
    overs_total = state["overs"]
    over_idx = state["current_over"] - 1
    innings = state["innings"]
    target = state.get("target")
    # ── Format ──────────────────────────────────────────────────────
    bpu = balls_per_unit(state)            # 6 (over) or 5 (Hundred set)
    innings_balls = total_balls(state)     # 120 or 100
    hundred = is_hundred(state)
    swap_balls = _spec(state)["swap_balls"]  # change ends every N legal balls
    # The SimCricketX engine is natively over-based (6 balls/over). For The
    # Hundred we map the 100-ball innings onto ~17 six-ball overs so the
    # pressure / momentum / par-score curves operate over the right ball count.
    # The per-ball engine calls below feed it a divmod-by-6 view of the absolute
    # ball count, which is identical to the over view for T20.
    engine_fmt = approach_engine_format(state)
    engine_overs = max(1, round(innings_balls / 6)) if hundred else overs_total
    odi_workload = odi_approach.bowler_workload(state, bowler) if is_odi else None
    pressure_eng = PressureEngine(format_config=engine_fmt)
    # Does the realism ball model decide this match's deliveries? Resolved
    # once per over and used below to gate the result-steering hooks, so the
    # gameplay layers always agree with whichever ball model is running: a
    # missing reference file must not leave a match on the legacy ball model
    # with the realism engine's gameplay changes applied anyway.
    official = state.get("official_event") is True
    _realism_live = not is_odi and uses_t20_realism(state, engine_fmt)
    # Over-to-over variation (Feature 2 — realism layer). One zero-mean scoring
    # tendency per over, drawn from a child RNG keyed on (innings, over) so it is
    # reproducible and identical on a pause/resume of the same over, and never
    # perturbs the ball-outcome stream. None unless realism is live and the flag
    # is on.
    _overvol = None
    if _realism_live:
        from engine.realism import config as _rcfg_ov
        profile = state.get("event_realism_profile") if official else None
        volatility_enabled = profile["over_volatility"] if profile else _rcfg_ov.over_volatility_enabled()
        if volatility_enabled:
            from engine.realism import over_volatility as _ovmod
            _ov_seed = state.get("rng_seed")
            if _ov_seed is not None:
                _ov_rng = SimRng(_ov_seed).derive("overvol", innings, over_idx)
                tuning = (profile["tuning"]["over_volatility"] if profile
                          else _rcfg_ov.over_volatility_config())
                _overvol = _ovmod.OverVolatility(dict(tuning, enabled=True), _ov_rng)
                _overvol.new_over()
    # Dramatic-finish steering: live for the 2nd innings of an armed 20-over
    # chase, else None (and the per-ball logic below is a no-op).
    scenario_eng = None if official or is_odi else _load_scenario_engine(state)

    bowl_adapted = _adapt_player(bowler)
    # Fielding side quality — activates dropped catches / misfields in the
    # engine (computed once per over; the XI doesn't change mid-over).
    fielding_q = _fielding_quality(
        impact_player.active_players(state.get("bowl_xi")))
    bws = state["bowl_stats"].setdefault(bowler_rid, _new_bowl_stat())
    if _test:
        _style = bowl_adapted.get("bowling_type")
        _over_cost = mtest_form.over_cost(
            state, _style, approach_modifiers.is_spin(_style), bowl_app)

    # An over that stopped on a wicket for the batting captain to pick the new
    # batsman (see pause_on_wicket) carries on from where it stopped: same
    # conditions, same over-so-far, and none of the once-per-over set-up below
    # (weather, the bowler's card, the per-over counters) is repeated.
    resume = state.pop("over_in_progress", None)
    if not isinstance(resume, dict):
        resume = None
    elif _dismissed_end(state):
        # Resumed without a pick (a recovery path that skipped the prompt):
        # never let a dismissed batsman face again — send in the next one.
        bring_in_batsman(state)

    if resume is None:
        bws["this_over_balls"] = 0
        bws["this_over_runs"] = 0
        bowl_wkts_before = bws["wickets"]
        # The Approach Interaction System's situational layers for this
        # match-up — pitch, phase, the mind game, momentum, fatigue,
        # partnership chemistry and anything the previous over's special
        # combination carried in. Built once, from the state as it stands
        # BEFORE the first ball. The picks and bowling context hold over the
        # whole over, while chemistry follows the active partnership.
        approach_ctx = {} if is_odi else approach_context(state, bowler)
    else:
        bowl_wkts_before = resume.get("bowl_wkts_before", bws["wickets"])
        approach_ctx = {} if is_odi else resume.get("approach_ctx") or approach_context(state, bowler)
    # The name of the special combination these two picks make (None for most
    # pairs) and the line that describes the over they tend to produce.
    is_odi_v2 = is_odi and odi.odi_v2.active(odi.settings(state))
    if is_odi_v2:
        combo_name, combo_flavour = odi.odi_v2.combination(bat_app, bowl_app, pitch, approach_phase(state))
    else:
        combo_name, combo_flavour = approach_modifiers.over_flavour(bat_app, bowl_app)

    ball_history = list(state.get("ball_history", []))
    streaks = dict(state.get("batter_streaks", {}))
    free_hit = state.get("free_hit", False)
    if (resume is None and ispl_rules.is_ispl(state)
            and ispl_rules.is_fifty50_over(state)
            and not state["fifty50"].get("resolved")):
        state["fifty50"]["runs_before"] = state["total_runs"]

    def _chase_done():
        return (target is not None
                and ispl_rules.state_runs_required(state) == 0)

    chased = bool(target) and _chase_done()

    if resume is None:
        over_timeline = []
        over_events = []
        runs_before = state["total_runs"]
        wkts_before = state["total_wickets"]
        # Momentum's partnership milestones (8A) are crossings, so the stand
        # has to be measured from where it stood when the over started.
        partnership_at_over_start = state.get("partnership_runs", 0)
        momentum_before = state.get("momentum_prev", 0.0)
        balls_this_over = 0
        deliveries = 0
        cmt_start = len(state.get("commentary_log", []))
        if is_odi:
            state["_odi_over_commentary"] = []
        # Traits that fire this over (populated by the per-ball trait hook).
        # Stays empty for Challenge League players, who carry no traits.
        over_traits = {"bat": set(), "bowl": set()}

        # Weather and dew that have moved since the last over (see
        # services.weather_drift). Applied before the first ball so the whole
        # over is bowled in the new conditions; announced in the chat's over
        # summary.
        weather_events = weather_drift.apply_due(state)
        # Highlights reel: what the scoreboard looked like before this over.
        highlights_before = highlights_log.snapshot(state)

        # Commentary: announce the bowler taking the new over (into attack /
        # returns).
        _emit_bowler_card(state, bowler)
        # This over's drama — drops, pressure mistakes and sledges — for the
        # chat's over summary and the drop announcement. Kept on the state, not
        # in a local, so an over paused for a new-batsman pick keeps it.
        state["over_drama"] = _new_over_drama()
    else:
        over_timeline = list(resume.get("over_timeline") or [])
        over_events = list(resume.get("over_events") or [])
        runs_before = resume.get("runs_before", state["total_runs"])
        wkts_before = resume.get("wkts_before", state["total_wickets"])
        partnership_at_over_start = resume.get("partnership_at_over_start", 0)
        momentum_before = resume.get("momentum_before", 0.0)
        balls_this_over = int(resume.get("balls_this_over", 0) or 0)
        deliveries = int(resume.get("deliveries", 0) or 0)
        cmt_start = resume.get("cmt_start", len(state.get("commentary_log", [])))
        over_traits = {k: set((resume.get("over_traits") or {}).get(k) or [])
                       for k in ("bat", "bowl")}
        weather_events = list(resume.get("weather_events") or [])
        highlights_before = resume.get("highlights_before") or highlights_log.snapshot(state)
    pause_now = False
    delivery_pause = False
    drama = state.get("over_drama")
    if not isinstance(drama, dict):
        drama = state["over_drama"] = _new_over_drama()
    phase = approach_phase(state)
    wicket_limit = state.get("wicket_limit", WICKET_LIMIT)

    # Defensive: if some other code path shortened the innings, recompute the
    # over-derived inputs so this over's balls-left / required-rate / phase
    # boundaries match the current length.
    if state["overs"] != overs_total:
        overs_total = state["overs"]
        innings_balls = total_balls(state)
        engine_fmt = approach_engine_format(state)
        engine_overs = max(1, round(innings_balls / 6)) if hundred else overs_total
        pressure_eng = PressureEngine(format_config=engine_fmt)
        _realism_live = uses_t20_realism(state, engine_fmt)

    legal_extra_types = ("Byes", "LegByes", "LegBye", "Leg Byes")
    if is_odi:
        legal_extra_types += ("Leg Bye", "Penalty")
    odi_outcomes = dict((resume or {}).get("odi_outcomes") or {})
    chunk_start = deliveries
    while balls_this_over < bpu and not chased:
        if state["total_wickets"] >= state.get("wicket_limit", WICKET_LIMIT):
            break
        if is_odi and deliveries - chunk_start >= 30:
            delivery_pause = True
            break
        deliveries += 1
        if not is_odi and deliveries > 30:  # legacy safety guard
            break

        striker = state["batting_order"][state["striker_idx"]]
        srid = str(striker["roster_id"])
        bs = state["bat_stats"].setdefault(srid, _new_bat_stat())
        striker_name = striker["name"]
        batter_adapted = _adapt_player(striker)
        # Is THIS delivery a free hit (set by a no-ball earlier)? Captured before
        # the flag is consumed so the ball's commentary can carry the marker.
        is_free_hit_ball = bool(free_hit)
        fh_prefix = "🆓 FREE HIT — " if is_free_hit_ball else ""

        # Pressure. Use the actual ball count for the required rate, and feed the
        # engine its native 6-ball-over view of the innings (divmod by 6).
        balls_left = innings_balls - balls_bowled(state)
        eng_over_idx, eng_ball = divmod(balls_bowled(state), 6)
        if _test:
            eng_over_idx = mtest_rules.NEUTRAL_OVER
        required_rr = 0.0
        if target is not None and balls_left > 0:
            required_rr = ispl_rules.state_runs_required(state) / balls_left * 6.0
        streak = streaks.get(srid, {"boundaries": 0})
        runs_needed = ispl_rules.state_runs_required(state) if target else 0
        if not is_odi:
            match_state = {
                "innings": innings, "current_over": eng_over_idx,
                "score": state["total_runs"], "wickets": state["total_wickets"],
                "required_run_rate": required_rr,
                "overs_remaining": engine_overs - eng_over_idx,
            }
            risk = pressure_eng.calculate_unified_risk_factor(match_state)
            pressure_score = min(100.0, max(0.0, (risk - 1.0) * 50.0))
            pressure_effects = pressure_eng.get_pressure_effects(
                pressure_score, batter_adapted.get("batting_rating", 50),
                bowl_adapted.get("bowling_rating", 50), pitch)

            # Scenario phase for THIS delivery (free_play / convergence / finale, or
            # "inactive" when no scenario is armed). get_phase() also runs the
            # per-over feasibility gate that self-disables unrealistic steering.
            scenario_phase = scenario_eng.get_phase() if scenario_eng else "inactive"

            # Game state / momentum. Passing scenario_phase lets GSME dampen its
            # collapse layers during convergence so the scenario can steer the
            # wicket count instead of being overwhelmed by a cascade.
            game_state = compute_game_state_vector(
                ball_history=ball_history[-BALL_HISTORY_WINDOW:],
                score=state["total_runs"], current_over=eng_over_idx,
                current_ball=eng_ball, wickets=state["total_wickets"],
                innings=innings, target=target or 0, pitch=pitch,
                partnership_balls=state.get("partnership_balls", 0),
                partnership_runs=state.get("partnership_runs", 0),
                scenario_phase=scenario_phase,
                format_config=engine_fmt)

            streak = streaks.get(srid, {"boundaries": 0})

            # ── LetsPlay clutch finale ──
            # In a live LetsPlay chase, the death overs (scenario finale phase, or the
            # last CLUTCH_WINDOW_BALLS legal balls) are resolved through the NORMAL
            # engine path with a clutch intent amplifier — so ratings + traits decide
            # the six/wicket, instead of the scenario engine's fixed scripted value.
            # CIPL never sets ``clutch_finale`` so its scripted finale is untouched.
            runs_needed = (ispl_rules.state_runs_required(state)
                           if target is not None else 0)
            letsplay_finale = (
                not official and bool(state.get("clutch_finale"))
                and innings == 2 and target is not None
                and runs_needed > 0 and balls_left > 0
                and (scenario_phase == "finale" or balls_left <= CLUTCH_WINDOW_BALLS)
            )

            # ── Calibrated last over ──
            # ── Calibrated chase ──
            # For the last CHASE_MODEL_BALLS of a live chase the model
            # (engine.chase_model) owns the delivery in BOTH modes. Everything that
            # used to steer this window stands down below, so exactly one model
            # decides how often a chase of this size against these players comes
            # off. The layers that stand down are gated rather than deleted, so
            # CC_CHASE_MODEL=0 degrades to the old behaviour instead of to nothing.
            chase_active = not official and chase_model_active(state)

            # ── Pressure (services.match_drama) ──
            # How much each side is feeling it on this ball. A fielding side under
            # the pump drops catches and sprays extras; a batting side freezes and
            # runs itself out. Both are 0 through most of an innings.
            bowl_p = match_drama.bowl_pressure(
                phase, innings, target, state["total_runs"], state["total_wickets"],
                balls_left, state["total_runs"] - runs_before, wicket_limit)
            bat_p = match_drama.bat_pressure(
                phase, innings, target, state["total_runs"], state["total_wickets"],
                balls_left, _recent_wickets(state), wicket_limit)
            pitch_strength = 0.0

            # ── Scenario engine hook ──
            # Finale phase scripts the delivery outright; free-play/convergence
            # phases instead nudge the pressure effects toward the target corridor.
            # Skipped entirely for a LetsPlay clutch finale (no scripted override).
            scenario_override = (scenario_eng.get_override_outcome(striker, bowler)
                                 if (scenario_eng and not letsplay_finale
                                     and not chase_active) else None)
        if is_odi:
            bowl_p = bat_p = pitch_strength = 0.0
            _tick = state.get("_rng_tick", 0)
            _ball_rng = SimRng(f"{state['rng_seed']}/odi/{innings}/{_tick}")
            state["batter_streaks"] = streaks
            oc = odi_approach.bowl_delivery(
                state, bowler, bat_app, bowl_app, _ball_rng, free_hit=free_hit,
                workload=odi_workload, collector=over_traits)
            state["_rng_tick"] = _tick + 1
            primary = oc.get("odi_outcome")
            if primary:
                odi_outcomes[primary] = odi_outcomes.get(primary, 0) + 1
            scored = oc.get("odi_extras", 0) + oc.get("odi_bat_runs", oc.get("runs", 0))
            if oc.get("batter_out") and 0 < runs_needed <= scored:
                if oc.get("is_extra"):
                    oc["batter_out"], oc["wicket_type"] = False, None
                else:
                    oc.update(type="run", runs=runs_needed, batter_out=False, wicket_type=None)
        elif _street:
            # ISPL has its own ball model. Of the shared per-ball layers only
            # those that belong to a player, the weather or a tournament carry
            # over; everything about the state of the game is the engine's.
            _tick = state.get("_rng_tick", 0)
            state["_rng_tick"] = _tick + 1
            _ball_rng = SimRng(state["rng_seed"]).derive("street", innings, _tick)
            _over_ctx = {"over": state["current_over"], "innings": innings}
            oc = ispl_engine.bowl(
                ispl_engine.from_state(
                    state, bowler=bowler, striker=striker,
                    over_runs=state["total_runs"] - runs_before,
                    balls_this_over=balls_this_over, free_hit=free_hit,
                    fielding=fielding_q),
                _ball_rng, bowling_type=bowl_adapted.get("bowling_type"),
                hooks=(_make_trait_hook(
                           striker.get("traits"), bowler.get("traits"),
                           _trait_ctx(state, striker, bowler, bs, bws, streak,
                                      overs_total, innings, required_rr, balls_left,
                                      target, pitch),
                           collector=over_traits),
                       _make_conditions_hook(state, striker, bowler, _over_ctx)
                       or _make_environment_hook(
                           state.get("conditions"),
                           dict(_over_ctx, total_overs=overs_total)),
                       _make_dynamics_hook(state),
                       _make_ground_hook(state, bowl_adapted.get("bowling_type")),
                       sledging.make_hook(state, srid)))
            if not (state.get("_planned_super_overs") or state.get("_planned_winner_user_id")):
                oc = _resolve_running_wicket(oc, runs_needed)
        elif scenario_override:
            oc = _normalize_outcome(scenario_override)
        else:
            if scenario_eng and not letsplay_finale and not chase_active:
                _merge_pressure(pressure_effects, scenario_eng.get_scenario_bias({}))

            # Chase-chance steering — a controlled nudge toward the matrix-estimated
            # chasing chance. Skipped while a dramatic-finish scenario is actively
            # steering (those matches are curated by the ScenarioEngine), so the
            # two systems never fight.
            # Both layers stand down inside the controller's window: the
            # spec baseline and the matrix both answer "how likely is this
            # chase", which is exactly what the controller is now solving for,
            # and stacking them would only spend its authority undoing them.
            if (not official and not chase_active) \
                    and (scenario_eng is None or scenario_phase == "inactive") \
                    and innings == 2 and target:
                # Layer 1: spec total-band baseline — tilt the whole chase toward
                # the pitch's Chase Win% for this target (the "who wins" lever),
                # biasing scoring rather than wickets so a losing chase falls short
                # instead of folding cheaply.
                _merge_pressure(pressure_effects,
                                _chase_baseline_effects(state.get("chase_target_pct", 50)))
                # Layer 2: matrix steer in the back overs (situational realism).
                _balls_left_now = innings_balls - balls_bowled(state)
                if 0 < _balls_left_now <= CHASE_STEER_BALLS:
                    _cc = chase_chance_now(state)
                    if _cc:
                        _merge_pressure(pressure_effects,
                                        chase_chance.chase_steer_effects(
                                            _cc["chasing_chance"],
                                            strength=CHASE_STEER_STRENGTH))

            # Section 2: wear is measured across the MATCH, not the innings —
            # otherwise the chase is bowled on a brand-new square every time.
            pitch_wear = (mtest_rules.wear(state) if _test else
                          pitch_state.carry_wear(innings, balls_bowled(state),
                                                 innings_balls))
            # /letsplay traits: build a per-ball weight hook from the striker's
            # and bowler's active traits (None for Challenge League players, who
            # carry no traits — so the engine call is unchanged for /cipl).
            trait_hook = _make_trait_hook(
                striker.get("traits"), bowler.get("traits"),
                _trait_ctx(state, striker, bowler, bs, bws, streak,
                           overs_total, innings, required_rr, balls_left,
                           target, pitch),
                collector=over_traits)
            # Dynamic conditions hook (dew/weather/overs progression) for
            # Challenge League matches. None for callers without conditions, and
            # composed after traits so it layers on the final weights.
            # Conditions Engine v4 (engine/sim, config/sim_engine.json): weather,
            # clock, stadium and ball age as one bounded delta. When it is on it
            # REPLACES the string-table env hook — both describe the same
            # weather, and applying both would count it twice.
            env_hook = _make_conditions_hook(
                state, striker, bowler,
                {"over": state["current_over"], "innings": innings})
            if env_hook is None:
                env_hook = _make_environment_hook(
                    state.get("conditions"),
                    {"over": state["current_over"], "total_overs": overs_total,
                     "innings": innings})
            # Anti-cascade: throttle the wicket weight once wickets have already
            # fallen in THIS over, so the recomputed momentum/collapse layers
            # can't stack into a 4-5 wicket over (see _make_wicket_cluster_hook).
            #
            # OFF in realism mode (Fairness fix 5, measured). The throttle was
            # built for the legacy engine, whose unbounded momentum/collapse
            # layers could stack a 4-5 wicket over. The realism per-ball wicket
            # is already bounded and calibrated to the real dismissal rate, and
            # measured, the throttle then does the opposite of its name: it
            # SUPPRESSES legitimate clustering. Real T20 has ~6-8% two-plus
            # wicket overs; unthrottled realism produces ~5.8% (and only ~0.1%
            # four-wicket overs, so no runaway), while the throttle cuts that
            # to ~3.3% — flatter than a Poisson process, let alone real
            # cricket's collapses. So realism keeps the real clustering.
            wicket_hook = (None if _realism_live else
                           _make_wicket_cluster_hook(
                               state["total_wickets"] - wkts_before))
            # A little extra drama in the innings' final over (more boundaries /
            # late wickets), nudged up further when a live chase is on.
            # Still serves the 1st innings' final over and an already-decided
            # chase; retired where the controller is in charge, since its fixed
            # multipliers were tuned by feel against no outcome distribution.
            drama_hook = _make_last_over_drama_hook(
                not official and not _test
                and state["current_over"] >= overs_total and not chase_active,
                bool(target) and not chased)
            # Pitch Rule Engine layers: Sub-100 floor guard, the anti-capitulation
            # fighting-match corridor (2nd innings), and the per-innings variance
            # mood. All bounded nudges on top of the rating/trait weights.
            # Both prop up a T20 innings. A Test side is allowed to fall apart.
            floor_hook = None if official or _test else _make_floor_hook(state, pitch)
            corridor_hook = None if official or _test else _make_no_collapse_hook(state)
            variance_hook = None if official else _make_variance_hook(state.get("innings_variance"))
            # v3.0 layers: how this surface has changed for the chase (section 2)
            # and where the batting side's head is (sections 8A-8C). Both are
            # bounded nudges in the same family as the three above.
            dps_hook = _make_dps_hook(state, pitch)
            mpi_hook = _make_mpi_hook(state)
            # A batter who has been tied down for three or more balls starts
            # looking for the boundary — the reason maidens are rare in T20.
            dot_hook = _make_dot_pressure_hook(bs.get("dot_streak", 0), _trailing_dots(over_timeline))
            maiden_hook = batter_confidence.maiden_pressure_hook(
                balls_this_over, bws["this_over_runs"], bpu)
            # Per-batter recent rhythm. Rebuilt for each delivery so an over
            # can respond to its own events, including after a wicket/resume.
            # Distinct from permanent settling and team-wide momentum/MPI.
            def confidence_hook(weights):
                if _test:              # services.mtest_form has the Test's own
                    return weights
                weights = batter_confidence.apply(weights, bs)
                return batter_confidence.rotate_after_long_innings(weights, bs["balls"], required_rr)
            # LetsPlay clutch amplifier — layered AFTER traits so trait deltas
            # (Finisher/Clutch/Death/Yorker) land first, then chase intent scales
            # the six-or-bust spread. None for /cipl and non-finale balls.
            # Result steering in realism mode (brief §11). These five hooks
            # all decide what the scoreboard ought to say rather than letting
            # the probabilities say it: the par-band brake pulls a projecting
            # innings back toward the pitch's expected total, the contest hook
            # tightens the bowling when a side is running away, the pitch
            # character hook re-asserts a surface's reputation on top of the
            # surface's own modelled effect, the clutch amplifier sharpens the
            # last over and the mix-up converts the odd dismissal into a run
            # out. Each is individually switchable in config/realism.json and
            # each is ON outside realism mode, so exhibition and
            # admin-controlled matches keep every one of them.
            _drama = realism_integration.drama_hook_enabled
            clutch_hook = (
                _make_clutch_hook(
                    runs_needed, balls_left,
                    state.get("wicket_limit", WICKET_LIMIT) - state["total_wickets"],
                    balls_left == 1)
                if (letsplay_finale and not chase_active
                    and (not _realism_live or _drama("clutch_finale"))) else None)
            # Match drama: the surface playing to its name, the 270+ brake, the
            # no-runaway contest layer, pressure on either side and any sledge
            # the striker is still carrying. All bounded, all None when quiet.
            if official or (_realism_live and not _drama("pitch_character")):
                pitch_hook, pitch_strength = None, 0.0
            else:
                pitch_hook, pitch_strength = match_drama.make_pitch_character_hook(
                    pitch, phase, innings, bowl_adapted.get("bowling_type"),
                    balls_bowled(state) / float(max(1, innings_balls)))
            ceiling_hook = (None if (official or chase_active or (
                                _realism_live and not _drama("score_ceiling")))
                            else match_drama.make_score_ceiling_hook(
                                pitch, state["total_runs"], balls_bowled(state),
                                innings_balls, innings, target))
            contest_hook = (
                None if official or (_realism_live and not _drama("contest"))
                else match_drama.make_contest_hook(
                    pitch, innings, state["total_runs"], state["total_wickets"],
                    balls_bowled(state), innings_balls, target, chase_active))
            bat_p_hook = match_drama.make_bat_pressure_hook(bat_p)
            big_ask = match_drama.final_over_big_ask(innings, runs_needed, balls_left, bpu)
            bowl_p_hook, bowl_p_kwargs = match_drama.bowl_pressure_effects(bowl_p, big_ask)
            finisher_hook = None if official or _test or chase_active else _make_set_finisher_hook(state)
            sledge_hook = sledging.make_hook(state, srid)
            split = bowl_p_kwargs.get("extras_split", [0.40, 0.25, 0.20, 0.15])
            chase_hook = (_make_chase_hook(state, fielding_q, is_free_hit_ball,
                                           extra_free_ball_share=sum(split[:2]))
                          if chase_active else None)
            dynamics_hook = _make_dynamics_hook(state)
            # ISPL tape-ball over (§59a): the current over was designated a
            # tape-ball over. Never the 50-50 over (§59a-iii). Tilt the per-ball
            # weights toward the extra pace off the pitch.
            _this_over = over_idx + 1
            _fifty50_over = (state.get("fifty50") or {}).get("over")
            tape_hook = (ispl_rules.tape_ball_weight_hook()
                         if (_ispl and _this_over in (state.get("tape_overs") or [])
                             and _this_over != _fifty50_over)
                         else None)
            weight_hook = _compose_hooks(trait_hook, env_hook,
                                         wicket_hook, drama_hook,
                                         floor_hook, corridor_hook, variance_hook,
                                         ceiling_hook, contest_hook,
                                         dps_hook, mpi_hook, pitch_hook, dot_hook,
                                         confidence_hook,
                                         bat_p_hook, bowl_p_hook, sledge_hook, maiden_hook,
                                         clutch_hook, chase_hook, finisher_hook,
                                         dynamics_hook, tape_hook,
                                         _make_ground_hook(state, bowl_adapted.get("bowling_type")),
                                         _make_test_hook(state, striker, bowler,
                                                         bowl_adapted.get("bowling_type")))
            # Over-to-over variation: shape every ball of this over to its drawn
            # tendency, applied last (a realism-layer shape over the composed
            # hooks). Zero-mean, so the innings level is untouched.
            if _overvol is not None:
                _wh_inner = weight_hook

                def weight_hook(_w, _inner=_wh_inner, _ov=_overvol):
                    out = _inner(_w) if _inner is not None else _w
                    return _ov.apply(out or _w)

            delivery_ctx = dict(approach_ctx, partnership_overs=state.get("partnership_balls", 0) / bpu)
            # Deterministic per-delivery random stream (Cricket Mechanics fix 3).
            # Derived from the match seed and this ball's position, so the whole
            # delivery (outcome, fielding, extras, wicket type) draws from one
            # reproducible sequence isolated from the global ``random`` state
            # that other concurrent matches churn. Legacy mode passes None and
            # keeps the global module, byte-for-byte. Self-heals a pre-seed
            # state saved before this field existed.
            _ball_rng = None
            if _realism_live or official:
                _seed = state.get("rng_seed")
                if _seed is None:
                    _seed = random.SystemRandom().randrange(1 << 62)
                    state["rng_seed"] = _seed
                    state.setdefault("engine_version", ENGINE_VERSION)
                # A monotonic per-delivery counter — NOT the legal-ball count,
                # which stays put on a wide/no-ball and would hand the re-bowled
                # delivery the identical stream. This ticks on every physical
                # delivery, so each gets its own reproducible draw.
                _tick = state.get("_rng_tick", 0)
                state["_rng_tick"] = _tick + 1
                _ball_rng = SimRng(_seed).derive(innings, _tick)
            oc = _normalize_outcome(calculate_outcome(
                batter=batter_adapted, bowler=bowl_adapted, pitch=pitch,
                streak=streak, over_number=eng_over_idx, batter_runs=bs["runs"],
                innings=innings, pressure_effects=pressure_effects,
                allow_extras=True, free_hit=free_hit, balls_faced=bs["balls"],
                game_state=game_state, pitch_wear=pitch_wear,
                batting_position=state["striker_idx"] + 1,
                fielding_quality=fielding_q,
                format_config=engine_fmt,
                ground_config_override=state.get("ground_reference") if official else None,
                batting_approach=bat_app, bowling_approach=bowl_app,
                approach_context=delivery_ctx,
                weight_hook=weight_hook,
                # The scoreboard, for the Realism Engine's wickets-lost and
                # chase-situation baselines. Ignored when realism is off.
                match_context={
                    "runs": state["total_runs"],
                    "wickets": state["total_wickets"],
                    "balls_bowled": balls_bowled(state),
                    "target": int(target) if target else None,
                    "innings_balls": total_balls(state),
                    **({"balls_bowled": mtest_rules.NEUTRAL_OVER * 6 + state["current_ball"],
                        "innings_balls": mtest_rules.NEUTRAL_BALLS, "target": None,
                        "wicket_share_cap": mtest_rules.wicket_cap(state)}
                       if _test else {}),
                },
                rng=_ball_rng,
                **({"official_play": True, "realism_profile": state.get("event_realism_profile")}
                   if official else {}),
                **bowl_p_kwargs))
            # Batting side under the pump: the odd wicket becomes a mix-up.
            if not official and (not _realism_live or _drama("wicket_mixup")):
                oc = match_drama.maybe_mixup(oc, bat_p, free_hit=is_free_hit_ball)
            # ISPL nine street runs (§59c): a clean six into the crowd is worth
            # nine, credited to the batter. Rare, gated by power + intent.
            if _ispl:
                oc = ispl_rules.maybe_upgrade_six_to_nine(
                    oc, batting_rating=batter_adapted.get("batting_rating", 50.0),
                    batting_approach=bat_app, rng=_ball_rng)
            if official or not (state.get('_planned_super_overs') or state.get('_planned_winner_user_id')):
                oc = _resolve_running_wicket(oc, runs_needed)

        if not official and not is_odi and state.get('_planned_super_overs') and innings == 1:
            from services.tournament_match_settings import cap_first_innings
            oc = cap_first_innings(oc, state['total_runs'], 6 * total_balls(state))
        if not official and not is_odi and state.get('_planned_super_overs') and innings == 2:
            from services.tournament_match_settings import constrain_tie_outcome
            oc = constrain_tie_outcome(oc, runs=state['total_runs'], par=int(target) - 1,
                remaining=total_balls(state) - balls_bowled(state),
                wickets=state['total_wickets'], wicket_limit=state.get('wicket_limit', WICKET_LIMIT),
                innings_balls=total_balls(state))
        if not official and not is_odi and state.get('_planned_winner_user_id') and not state.get('_planned_super_overs'):
            from services.tournament_match_settings import apply_winner_outcome
            oc = apply_winner_outcome(
                oc, winner_is_batting=(int(state['_planned_winner_user_id'])
                                       == int(state['bat_team_id'])),
                runs=state['total_runs'], target=target,
                remaining=total_balls(state) - balls_bowled(state),
                wickets=state['total_wickets'],
                wicket_limit=state.get('wicket_limit', WICKET_LIMIT),
                innings_balls=total_balls(state),
                force_legal=deliveries + bpu - balls_this_over > 30)
        if state.get("last_man"):
            # Only completed pairs count off the bat. The automatic wide or
            # no-ball extra is applied separately below. There is no runner.
            oc = dict(oc, run_out_non_striker=False)
            if int(oc.get("runs") or 0) % 2:
                oc["runs"] -= 1
        from services.tournament_duels import record_ball
        record_ball(state, striker, bowler, oc)
        otype = oc.get("type")
        runs = oc.get("runs", 0)
        is_extra = oc.get("is_extra", False)
        extra_type = oc.get("extra_type", "")
        batter_out = oc.get("batter_out", False)
        wicket_type = oc.get("wicket_type")

        # Narrative inputs captured BEFORE this ball mutates state, so the engine
        # can detect milestone/partnership/collapse threshold crossings correctly.
        from services import record_telemetry
        record_before = record_telemetry.snapshot(state, striker, bowler)
        bs_runs_before = bs["runs"]
        partnership_before = state.get("partnership_runs", 0)
        over_runs_before = state["total_runs"] - runs_before
        recent_wkts = _recent_wickets(state)

        def _ec(is_maiden=False, *, batter=striker, batter_runs=bs_runs_before):
            return _engine_text(
                state, oc, batter, bowler, over_idx, innings, target,
                required_rr, batter_runs, partnership_before, recent_wkts,
                over_runs_before, balls_this_over, overs_total,
                is_maiden=is_maiden)

        # --- Wides / No-balls: not a legal ball ---
        illegal = is_extra and extra_type in ("Wide", "No Ball")
        joint_wicket = is_odi and is_extra and batter_out
        extra_runs = oc.get("odi_extras", 0)
        crossed_runs = (extra_runs - 1 if extra_type == "Wide"
                        else runs + oc.get("odi_byes", 0)) if is_odi else runs
        if illegal:
            scored = extra_runs + oc.get("odi_bat_runs", 0) if is_odi else 1 + runs
            charged = scored - oc.get("odi_byes", 0) if is_odi else scored
            state["total_runs"] += scored
            state["extras_total"] += (extra_runs if is_odi else
                                      scored if extra_type == "Wide" else 1)
            state["partnership_runs"] = partnership_before + scored
            bws["runs"] += charged
            bws["this_over_runs"] += charged
            # Under pressure the extra is a mistake worth calling out.
            _pressed = bowl_p >= PRESSURE_CALLOUT
            if _pressed:
                drama["pressure"]["wides" if extra_type == "Wide" else "noballs"] += 1
            if extra_type == "Wide":
                over_timeline.append(extra_marker("Wide", scored))
                over_events.append({"sym": "WD", "text": f"Wide +{scored} ({striker_name})"})
                _wd_text = (match_drama.line("pressure", "wide", bowler=bowler["name"])
                            if _pressed else None)
                _push_commentary(state, "extra", striker_name,
                                 _wd_text or _ec()
                                 or f"Wide. {bowler['name']} strays down leg.",
                                 runs=scored, event_key="wide")
            else:
                # A faced no-ball counts in the batter's balls, but never in
                # the over's legal deliveries (consistent with /wpm scoring).
                bs["balls"] += 1
                if runs:
                    bs["runs"] += runs
                    if runs == 4:
                        bs["fours"] += 1
                    elif runs == 6:
                        bs["sixes"] += 1
                over_timeline.append(extra_marker("No Ball", scored))
                over_events.append({"sym": "NB", "text": "No ball · +1 penalty"
                                    + (f" + {runs} off the bat" if runs else "")})
                _nb_text = ((match_drama.line("pressure", "noball",
                                              bowler=bowler["name"])
                             if _pressed else None)
                            or _ec() or f"No ball! {bowler['name']} oversteps.")
                _push_commentary(state, "extra", striker_name,
                                 f"{_nb_text} 🆓 FREE HIT next ball — only a run out "
                                 f"can dismiss.",
                                 runs=scored, event_key="no_ball")
                free_hit = True
            if not joint_wicket and crossed_runs % 2 == 1:
                _swap_strike(state)
            if not joint_wicket:
                state["timeline"].append(over_timeline[-1])
                state["timeline"] = state["timeline"][-18:]
                from services.batting_milestones import capture
                capture(bs, bs_runs_before)
                record_telemetry.capture(state, record_before, oc)
                ball_history.append(make_ball_event(oc))
                if _chase_done():
                    chased = True
                if pause_after_delivery and not chased:
                    delivery_pause = True
                    break
                continue

        # Only legal balls advance the over. An illegal dismissal falls
        # through to the same dismissal/partnership handling as a legal one.
        dismissed = None
        wkts_before_ball = bws["wickets"]
        # Read now: a run or a dismissal moves the pair about below.
        _partner = state["batting_order"][state["non_striker_idx"]]
        if not illegal:
            free_hit = False
            # Hat-trick streak baseline — compared once the outcome is applied.
            balls_this_over += 1
            state["current_ball"] += 1
            bws["balls"] += 1
            bws["this_over_balls"] += 1
            bs["balls"] += 1
            # Legal ball faced by the current pair → counts toward the partnership.
            state["partnership_balls"] = state.get("partnership_balls", 0) + 1
            bs["dot_streak"] = (min(DOT_PRESSURE_MAX, bs.get("dot_streak", 0) + 1)
                               if not (runs or is_extra or otype == "wicket" or batter_out) else 0)

        if is_extra and not joint_wicket and extra_type in legal_extra_types:
            state["total_runs"] += runs
            state["extras_total"] += runs
            state["partnership_runs"] = partnership_before + runs
            over_timeline.append("LB")
            over_events.append({"sym": "LB", "text": f"Leg byes +{runs}"})
            _push_commentary(state, "extra", striker_name,
                             fh_prefix + (_ec() or f"Leg byes, {runs} run(s)."),
                             runs=runs, event_key="legbye")
            if extra_type != "Penalty" and runs % 2 == 1:
                _swap_strike(state)

        elif otype == "wicket" or batter_out:
            wtype = wicket_type or "Caught"
            non_striker = state["batting_order"][state["non_striker_idx"]]
            dismissed = (non_striker if wtype == "Run Out" and oc.get("run_out_non_striker")
                         else striker)
            out_rid = str(dismissed["roster_id"])
            out_stat = state["bat_stats"].setdefault(out_rid, _new_bat_stat())
            out_name = dismissed["name"]
            if joint_wicket:
                if not illegal:
                    state["total_runs"] += extra_runs
                    state["extras_total"] += extra_runs
                    state["partnership_runs"] = partnership_before + extra_runs
                runs = 0
            if runs:  # completed runs on a run-out
                state["total_runs"] += runs
                bs["runs"] += runs
                bws["runs"] += runs
                bws["this_over_runs"] += runs
                state["partnership_runs"] = partnership_before + runs
            state["total_wickets"] += 1
            # A wicket off a no-run delivery is a dot ball for both the bowler
            # and the batter who faced it — the same rule handlers.match and
            # services.match_webapp_service apply, so a dot-ball quest counts
            # the same wherever the match was played.
            if not runs and not joint_wicket:
                bws["dots"] = bws.get("dots", 0) + 1
                bs["dots"] = bs.get("dots", 0) + 1
            out_stat["out"] = True
            out_stat["how_out"] = wtype
            out_stat["bowled_by"] = bowler["name"]
            # Attribute a fielder so the scorecard shows a full dismissal line
            # (c <fielder> b <bowler> / run out (<fielder>) / st <keeper> ...).
            needs_fielder = wtype.lower() in ("caught", "run out", "stumped")
            fielder = _pick_fielder(state, bowler,
                                    allow_bowler=(wtype.lower() == "run out"),
                                    rng=_ball_rng if is_odi or official else random) if needs_fielder else ""
            if wtype.lower() == "stumped":
                keeper = next((p for p in impact_player.active_players(state.get("bowl_xi") or [])
                               if str(p.get("category") or "").lower().replace(" ", "") == "wicketkeeper"), None)
                fielder = keeper.get("name") if keeper else ""
            out_stat["fielder"] = fielder
            out_stat["dismissal"] = _dismissal_text(wtype, bowler["name"], fielder)
            if wtype != "Run Out" and (not is_odi or wtype not in ("Obstructing The Field", "Hit The Ball Twice")):
                bws["wickets"] += 1
            event = {"sym": "W", "text": f"WICKET! {out_name} {wtype}"}
            if joint_wicket and illegal:
                mark = f"{over_timeline[-1]}+W"
                over_timeline[-1] = mark
                over_events[-1] = {"sym": mark, "text": f"{extra_type} · {event['text']}"}
            else:
                over_timeline.append("W")
                over_events.append(event)
            state["fow"].append([state["total_runs"], state["total_wickets"],
                                 out_name, format_overs(state)])
            # Ball row (paints the W badge in the over column) + the red OUT card.
            # On a free hit this can only be a run out (engine-enforced).
            out_runs_before = bs_runs_before if dismissed is striker else out_stat["runs"]
            _wkt_line = fh_prefix + (_ec(batter=dismissed, batter_runs=out_runs_before)
                                     or f"OUT! {out_name} {out_stat['dismissal']}.")
            if oc.get("mixup"):
                drama["pressure"]["mixups"] += 1
                _wkt_line = fh_prefix + (match_drama.line(
                    "pressure", "mixup", batter=out_name) or _wkt_line)
            elif bat_p >= PRESSURE_CALLOUT and random.random() < 0.30:
                _nerves = match_drama.line("pressure", "nerves", batter=out_name)
                if _nerves:
                    _wkt_line = f"{_wkt_line} {_nerves}"
            _push_commentary(state, "ball", out_name, _wkt_line,
                             runs=runs, is_wicket=True, event_key="wicket")
            _push_commentary(
                state, "wicket", out_name,
                f"OUT! {out_name} {out_stat['runs']}({out_stat['balls']}) {out_stat['dismissal']}")
            # Record the completed partnership for the Partnership tab, then reset.
            state.setdefault("partnership_history", []).append({
                "wicket": state["total_wickets"],
                "batsman1": striker_name,
                "batsman2": non_striker.get("name", ""),
                "runs": state.get("partnership_runs", 0),
                "balls": state.get("partnership_balls", 0),
            })
            state["partnership_runs"] = 0
            state["partnership_balls"] = 0
            state.setdefault("wkt_marks", []).append(balls_bowled(state))
            streaks.pop(out_rid, None)
            running = crossed_runs if joint_wicket and illegal else extra_runs if joint_wicket else runs
            if wtype == "Run Out" and (running + bool(oc.get("run_out_crossed"))) % 2:
                _swap_strike(state)
            # The batting captain picks who walks in: stop the over after this
            # ball (the rest of its bookkeeping still runs below) and hand the
            # choice back. Only when there is a real choice — the innings goes
            # on and at least two batsmen are still waiting.
            if state.get("threetc_classic") and state["total_wickets"] == 7:
                # The remaining batter faces every delivery, including after
                # a change of ends or a non-striker run-out.
                survivor = next(i for i, p in enumerate(state["batting_order"])
                                if not state["bat_stats"][str(p["roster_id"])].get("out"))
                state["striker_idx"] = state["non_striker_idx"] = survivor
                state["last_man"] = True
            elif pause_on_wicket and _can_pause_for_batsman(state):
                pause_now = True
            # Auto-promote next batsman (order fixed in Playing XI)
            elif not is_innings_over(state):
                if bring_in_batsman(state) is None:
                    state["total_wickets"] = state.get("wicket_limit", WICKET_LIMIT)

        else:  # runs
            state["total_runs"] += runs
            state["partnership_runs"] = partnership_before + runs
            bs["runs"] += runs
            bws["runs"] += runs
            bws["this_over_runs"] += runs
            if runs == 4:
                bs["fours"] += 1
                streaks[srid] = {"boundaries": streak.get("boundaries", 0) + 1}
            elif runs == 6:
                bs["sixes"] += 1
                streaks[srid] = {"boundaries": streak.get("boundaries", 0) + 1}
            elif runs == ispl_rules.NINE_RUNS:
                # ISPL nine street runs (§59c): a boundary-and-then-some, not a
                # six (kept out of the six tally), credited to the batter.
                bs["nines"] = bs.get("nines", 0) + 1
                streaks[srid] = {"boundaries": streak.get("boundaries", 0) + 1}
            else:
                streaks[srid] = {"boundaries": 0}
            if not runs:
                # Genuine dot ball off the bat — credit batter and bowler.
                bs["dots"] = bs.get("dots", 0) + 1
                bws["dots"] = bws.get("dots", 0) + 1
            over_timeline.append(str(runs))
            over_events.append({"sym": str(runs), "text": _run_text(runs, striker_name, bowler["name"])})
            # Byes do not count against a bowler's maiden.
            _maiden = balls_this_over >= bpu and bws["this_over_runs"] == 0
            _run_key = ("dot_ball" if runs == 0 else "four" if runs == 4
                        else "six" if runs == 6 else None)
            # A dropped catch converts a wicket into runs in the engine —
            # call it out, it's one of the most dramatic balls in cricket.
            if oc.get("dropped_catch"):
                _dropper = _pick_fielder(state, bowler) or "the fielder"
                _drop = _record_drop(state, drama, striker, _dropper, bowler,
                                     bs_runs_before, bowl_p)
                # Preserve the already-selected fielder; no extra RNG call.
                oc["drop_fielder"] = _dropper if _dropper != "the fielder" else None
                fielders = [p for p in impact_player.active_players(state.get("bowl_xi") or [])
                            if p.get("name") == oc["drop_fielder"]]
                if len(fielders) == 1:
                    oc["drop_fielder_rid"] = fielders[0].get("roster_id")
                    oc["drop_fielder_id"] = fielders[0].get("player_id")
                _drop_text = (f"DROPPED! {_dropper} puts down {striker_name} "
                              f"on {bs_runs_before} — they scamper {runs}."
                              if runs else
                              f"DROPPED! {_dropper} puts down {striker_name} "
                              f"on {bs_runs_before} — a costly miss in the field.")
                _extra = match_drama.line(
                    "drop", "pressure" if _drop["pressure"] else "lines")
                if _extra:
                    _drop_text = f"{_drop_text} {_extra}"
                # Replace the generic runs event appended above — don't add a
                # second event for the same delivery.
                over_events[-1] = {"sym": str(runs),
                                   "text": f"Dropped catch! {_dropper} puts down {striker_name}"}
                _push_commentary(state, _run_event(runs), striker_name,
                                 fh_prefix + _drop_text,
                                 runs=runs, event_key=_run_key)
            elif oc.get("duel") == "beaten" and runs == 0:
                # The bowler won this ball's rating duel outright — say so.
                _push_commentary(
                    state, _run_event(runs), striker_name,
                    fh_prefix + f"Beaten! {bowler['name']} squares "
                    f"{striker_name} up completely — pure class wins the duel.",
                    runs=runs, event_key=_run_key)
            elif oc.get("duel") == "punished" and runs in (4, 6):
                _push_commentary(
                    state, _run_event(runs), striker_name,
                    fh_prefix + f"PUNISHED! The moment {bowler['name']} "
                    f"missed the mark, {striker_name} put it away for {runs}.",
                    runs=runs, event_key=_run_key)
            else:
                _push_commentary(state, _run_event(runs), striker_name,
                                 fh_prefix + (_ec(is_maiden=_maiden)
                                              or _run_text(runs, striker_name, bowler["name"])),
                                 runs=runs, event_key=_run_key)
            # Nine street runs is a boundary into the crowd — no running, so no
            # change of strike, even though 9 is odd.
            if runs % 2 == 1 and runs != ispl_rules.NINE_RUNS:
                _swap_strike(state)

        from services.batting_milestones import capture
        capture(bs, bs_runs_before)
        record_telemetry.capture(state, record_before, oc, dismissed=dismissed)
        note_bowler_ball(bws, bowler_wicket=bws["wickets"] > wkts_before_ball)

        if not is_extra and otype != "wicket" and not batter_out:
            batter_confidence.record(bs, runs)
        if _test and not illegal:
            mtest_form.after_ball(
                state, striker["roster_id"], _partner["roster_id"], bowler_rid, runs=runs,
                out_rid=dismissed["roster_id"] if dismissed else None,
                bowlers_wicket=bws["wickets"] > wkts_before_ball, off_bat=not is_extra,
                beaten=oc.get("duel") == "beaten", dropped=bool(oc.get("dropped_catch")),
                approach=bat_app, cost=_over_cost)

        _ball_out = bool(otype == "wicket" or batter_out)
        if oc.get("misfield") and bowl_p >= PRESSURE_CALLOUT:
            drama["pressure"]["misfields"] += 1
        _flavour = match_drama.pitch_flavour(pitch, pitch_strength, oc)
        if _flavour:
            _append_to_last_ball_row(state, _flavour)
        sledge_batter = dismissed or striker
        sledge_adapted = batter_adapted if sledge_batter is striker else _adapt_player(sledge_batter)
        if not is_odi:
            _after_ball_sledge(state, drama, oc, sledge_batter, bowler, sledge_adapted,
                               bowl_adapted, over_timeline, bowl_p, innings, is_out=_ball_out)

        state["timeline"].append(over_timeline[-1] if over_timeline else "0")
        state["timeline"] = state["timeline"][-18:]
        ball_history.append(make_ball_event(oc))
        ball_history = ball_history[-BALL_HISTORY_WINDOW:]
        if _chase_done():
            chased = True
        if pause_now:
            break
        if (pause_after_delivery and balls_this_over < bpu
                and not is_innings_over(state)):
            delivery_pause = True
            break

    if pause_now or delivery_pause:
        summary = _park_over(
            state, bowler, scenario_eng, free_hit, ball_history, streaks, {
                "balls_this_over": balls_this_over,
                "deliveries": deliveries,
                "over_timeline": list(over_timeline),
                "over_events": list(over_events),
                "runs_before": runs_before,
                "wkts_before": wkts_before,
                "partnership_at_over_start": partnership_at_over_start,
                "momentum_before": momentum_before,
                "cmt_start": cmt_start,
                "over_traits": {k: sorted(v) for k, v in over_traits.items()},
                "weather_events": list(weather_events or []),
                "highlights_before": highlights_before,
                "bowl_wkts_before": bowl_wkts_before,
                "approach_ctx": approach_ctx,
                **({"odi_outcomes": odi_outcomes, "odi_bowler_rid": bowler["roster_id"]} if is_odi else {}),
            })
        if delivery_pause:
            summary.pop("paused", None)
            summary.pop("out_batsman", None)
            summary["delivery_paused"] = True
        return summary

    # ── End of over bookkeeping ──
    over_runs = state["total_runs"] - runs_before
    over_wkts = state["total_wickets"] - wkts_before
    if balls_this_over >= bpu and bws["this_over_runs"] == 0:
        bws["maidens"] += 1
    bws["overs_done"] = bws["balls"] // bpu
    bws["this_over_balls"] = 0
    state["over_runs"].append(over_runs)
    # Per-over wickets, parallel to over_runs. Lets the 2nd-innings score
    # comparison read each innings' wicket count at the same over without
    # re-deriving it from the fall-of-wickets list. Purely additive
    # bookkeeping — no RNG is drawn and no simulation probability changes.
    state.setdefault("over_wkts", []).append(over_wkts)
    # Snapshot this over for the approach-prompt scorecard card.
    state["last_over_timeline"] = list(over_timeline)
    state["last_over_commentary"] = (list(state.get("_odi_over_commentary", [])) if is_odi
                                     else list(state.get("commentary_log", [])[cmt_start:]))
    # The over's drama for the approach card's commentary section.
    state["last_over_drama"] = {
        "drops": list(drama.get("drops") or []),
        "sledges": list(drama.get("sledges") or []),
        "pressure": dict(drama.get("pressure") or {}),
    }
    state["free_hit"] = free_hit
    state["ball_history"] = ball_history
    state["batter_streaks"] = streaks
    state["prev_bowler_rid"] = bowler["roster_id"]
    over_completed = balls_this_over >= bpu
    # ISPL 50-50 over (§59b): if this was the designated 50-50 over, apply the
    # ±50% team adjustment now, as extras — personal batting and bowling figures
    # are untouched (over_runs/bs/bws already recorded above). An over cut short
    # by the last wicket or the winning run is settled too: getting out of the
    # over early must not get a side out of the swing.
    if _ispl and (over_completed or is_innings_over(state)):
        _f50 = state.get("fifty50") or {}
        if (_f50 and not _f50.get("resolved")
                and _f50.get("over") == state["current_over"]):
            _target = ispl_rules.normalize_fifty50_target(
                _f50.get("target", ispl_rules.FIFTY50_MIN_TARGET))
            _adj = ispl_rules.fifty50_adjustment(over_runs, _target)
            _new_total = max(0, state["total_runs"] + _adj)
            _applied = _new_total - state["total_runs"]   # clamp at 0 total
            state["total_runs"] = _new_total
            # May go below zero: a deduction is "in the form of extras"
            # (§59b-viii), and the scorecard has to add up to the total.
            state["extras_total"] = state.get("extras_total", 0) + _applied
            _f50["resolved"] = True
            _f50["over_runs"] = over_runs
            _f50["target"] = _target
            _f50["adjustment"] = _applied
            _f50["met"] = ispl_rules.fifty50_target_met(over_runs, _target)
            state["fifty50"] = _f50
            # Credit the bowler who actually bowled it, challenged or not: on a
            # forced over 8 the batting captain never named one, so the record
            # has to come from who held the ball.
            bws["fifty50_bowled"] = bws.get("fifty50_bowled", 0) + 1
            if not _f50["met"]:
                bws["fifty50_defended"] = bws.get("fifty50_defended", 0) + 1
            # The per-over series has to keep summing to the team total (the
            # power-play tally and the second-innings comparison both read it),
            # so the swing lands on this over's entry. ``over_runs`` itself is
            # left alone: the over card and the 50-50 record must keep showing
            # the raw figure the challenge was judged on.
            if _applied and state["over_runs"]:
                state["over_runs"][-1] = max(
                    0, state["over_runs"][-1] + _applied)
    # Approach momentum + carry-over. The bowler's rhythm is their OWN wickets
    # this over (a run-out at the other end is not a spell on), and the special
    # combination's carry is resolved now that the over's result is known — it
    # lands on the next over through approach_context(). Both are cleared and
    # re-set every over, so nothing leaks past the over that earned it.
    if _ispl and over_completed and ispl_rules.is_tape_over(state):
        bws["tape_overs"] = bws.get("tape_overs", 0) + 1
        bws["tape_runs"] = bws.get("tape_runs", 0) + over_runs
        bws["tape_wickets"] = bws.get("tape_wickets", 0) + (
            bws["wickets"] - bowl_wkts_before)
    bws["last_over_wickets"] = bws["wickets"] - bowl_wkts_before
    approach_carry = approach_modifiers.combo_carry(
        bat_app, bowl_app, over_runs, over_wkts) if over_completed and not _street else None
    if is_odi_v2:
        approach_carry = {"rotate": True} if over_completed and combo_name == "Tactical Chess" else None
    state["approach_carry"] = approach_carry
    # Track the current bowling spell for The Hundred's 5/10-ball rule: a bowler
    # may bowl up to two consecutive sets, then must hand the ball over. (Unused
    # for T20, where prev_bowler_rid already enforces no back-to-back overs.)
    if over_completed:
        if state.get("spell_rid") == bowler["roster_id"]:
            state["spell_units"] = int(state.get("spell_units", 0) or 0) + 1
        else:
            state["spell_rid"] = bowler["roster_id"]
            state["spell_units"] = 1
    # Persist the scenario engine's mutable state (script, ball index, active
    # flag) so it survives the JSON round-trip to the next over.
    _save_scenario_engine(state, scenario_eng)

    momentum_after = _compute_momentum(ball_history)
    state["momentum_prev"] = momentum_after

    # v3.0 sections 8A-8C. The momentum and pressure tables are written in whole
    # overs, so they run on a COMPLETED over only — the last part-over of an
    # innings would otherwise register as a strangling.
    if over_completed:
        _update_mpi(state, over_runs, over_wkts, over_timeline,
                    partnership_at_over_start, state.get("partnership_runs", 0),
                    bpu)
        # Predictability: how long each side has now been doing the same thing.
        # A different pick resets to 1 — the cost is for being readable, and one
        # changed over buys the surprise back.
        for side, pick in (("bat", bat_app), ("bowl", bowl_app)):
            last_key, run_key = f"last_{side}_approach", f"{side}_repeat"
            state[run_key] = (int(state.get(run_key) or 0) + 1
                              if pick == state.get(last_key) else 1)
            state[last_key] = pick

    # The records the analysis report reads are per-ball facts, not whole-over
    # tables, so a part-over still gets logged. A chase won or lost mid-over
    # would otherwise leave the deciding over out of the duel table, the match-up
    # grid and the win-probability chart — the one over the report exists to
    # explain. A part-over only ever happens at an innings end (the ball loop
    # breaks on all out, overs done or target reached), so there is no way for
    # the same over to be logged twice.
    if balls_this_over or (is_odi and deliveries):
        _cc_now = chase_chance_now(state)
        if _cc_now:
            state.setdefault("chase_history", []).append({
                "over": state["current_over"],
                "chasing": _cc_now["chasing_chance"],
                "runs_needed": _cc_now["runs_needed"],
            })
        elif state.get("innings") == 2 and state.get("target") and is_innings_over(state):
            # Decided. chase_chance_now has nothing to say once there is no
            # chance left to estimate, but a probability chart that stops one
            # over short of the result reads as though the match never finished.
            state.setdefault("chase_history", []).append({
                "over": state["current_over"],
                "chasing": 100 if chased else 0,
                "runs_needed": max(0, int(state["target"]) - state["total_runs"]),
            })
        # The approach duel, for the analysis report. Written here rather than
        # derived later because the picks are cleared the moment the over ends.
        state.setdefault("approach_log", []).append({
            "over": state["current_over"],
            "innings": state.get("innings", 1),
            "bowler_rid": bowler.get("roster_id"),
            "phase": approach_phase(state),
            "bat": bat_app,
            "bowl": bowl_app,
            "bowler": bowler.get("name", ""),
            "runs": over_runs,
            "wickets": over_wkts,
            # Legal balls actually bowled this over. The over is usually whole,
            # but the last one of an innings often is not, and services.
            # pitch_stats rates every approach per six balls — so it needs the
            # denominator rather than assuming one.
            "balls": balls_this_over,
            **({"target": state.get("target"), "overs_limit": state["overs"]}
               if is_odi_v2 else {}),
            "combo": combo_name,
            # The over's ball marks. Kept only because the match analysis report
            # lists the duel over by over; ``last_over_timeline`` above holds the
            # most recent over for the live card and is overwritten every over.
            "timeline": list(over_timeline),
            **({"odi_outcomes": odi_outcomes, "deliveries": deliveries} if is_odi else {}),
        })
        if state.get("innings") == 2:
            _dps = pitch_state.innings2_trace(pitch, state["current_over"],
                                              state.get("overs", 20))
            if _dps:
                state.setdefault("dps_trace", []).append({
                    "over": state["current_over"], "effects": _dps})

    # Change ends only at a format end-change boundary: every over (6 balls) in
    # T20, every 2nd set (10 balls) in The Hundred — so the batters keep their
    # ends after the first five-ball set.
    if over_completed and not is_innings_over(state) and balls_bowled(state) % swap_balls == 0:
        _swap_strike(state)

    # Mini App commentary: post an end-of-over summary card when the over is
    # complete (chronological feed only — the chat gets its own summary message).
    if over_completed:
        _emit_end_of_over_card(state, bowler, state["current_over"], over_runs)

    highlights_log.record_over(
        state, highlights_before, over_no=state["current_over"],
        bowler_name=bowler.get("name"), over_runs=over_runs,
        over_wkts=over_wkts, timeline=over_timeline,
        legal_balls=balls_this_over, bpu=bpu)

    if is_odi:
        state.pop("_odi_over_commentary", None)

    summary = {
        "over_no": state["current_over"],
        "bowler": bowler,
        # In-match weather / dew changes that took effect for this over.
        "weather_events": weather_events,
        "batting_approach": bat_app,
        "bowling_approach": bowl_app,
        "over_runs": over_runs,
        "over_wickets": over_wkts,
        "over_timeline": over_timeline,
        "over_events": over_events,
        "momentum_shift": momentum_after - momentum_before,
        "bowler_figures": _bowler_figures(bws, bpu),
        "traits_activated": {"bat": sorted(over_traits["bat"]),
                             "bowl": sorted(over_traits["bowl"])},
        # Approach Interaction System: what this match-up was, and what it left
        # behind. ``combo``/``flavour`` describe the over that was just bowled;
        # ``carry`` is the effect the next one inherits (None most overs).
        "combo": combo_name,
        "flavour": combo_flavour,
        "carry": approach_carry,
        # How long each side has now been doing the same thing. The chat uses
        # this to tell a captain their pattern has been read; the analysis report
        # uses it to show the longest run of the innings.
        "bat_repeat": int(state.get("bat_repeat") or 0),
        "bowl_repeat": int(state.get("bowl_repeat") or 0),
        # Match drama for the chat: catches put down, pressure mistakes and
        # any on-field chirp this over (see services.match_drama / sledging).
        "drops": list(drama.get("drops") or []),
        "sledges": list(drama.get("sledges") or []),
        "pressure_moments": dict(drama.get("pressure") or {}),
    }
    # ISPL special-over results for the over card (§59).
    if _ispl:
        _f50 = state.get("fifty50") or {}
        if _f50.get("resolved") and _f50.get("over") == state["current_over"]:
            summary["fifty50"] = {
                "over": _f50.get("over"),
                "target": _f50.get("target"),
                "over_runs": _f50.get("over_runs"),
                "adjustment": _f50.get("adjustment"),
                "met": _f50.get("met"),
                "bowler": _f50.get("bowler_name"),
            }
        if (over_idx + 1) in (state.get("tape_overs") or []):
            summary["tape_ball"] = True
        _nines = sum(1 for sym in over_timeline if sym == str(ispl_rules.NINE_RUNS))
        if _nines:
            summary["nines"] = _nines
    state.pop("over_drama", None)

    if over_completed and not is_innings_over(state):
        from services.concussion_substitute import maybe_replace
        incident = maybe_replace(state)
        if incident:
            summary['concussion_substitution'] = incident
            state['last_over_commentary'] = list(state.get('commentary_log', [])[cmt_start:])

    # Advance the over pointer if the over completed and play continues
    if over_completed and not is_innings_over(state):
        state["current_over"] += 1
        state["current_ball"] = 0
        state["batting_approach"] = None
        state["bowling_approach"] = None
        state["current_bowler"] = None
    return summary


def _swap_strike(state):
    state["striker_idx"], state["non_striker_idx"] = (
        state["non_striker_idx"], state["striker_idx"])


# ════════════════════════════════════════════════════════════════════
# New batsman pick — an over paused on a wicket (simulate_over's
# pause_on_wicket) waits here for the batting captain's choice.
# ════════════════════════════════════════════════════════════════════

def available_batsmen(state):
    """The batsmen still to come in, in batting-order order."""
    order = state.get("batting_order") or []
    nxt = int(state.get("next_batsman_idx", len(order)) or 0)
    from services.live_batting import eligible, stat
    return [p for p in order[nxt:] if p and eligible(p, stat(state, p.get("roster_id")))]


def awaiting_new_batsman(state):
    """True while an over is parked (a wicket pick or a live delivery)."""
    return bool(state) and isinstance(state.get("over_in_progress"), dict)


def needs_new_batsman(state):
    """True while a parked over is still waiting for its new batsman."""
    return awaiting_new_batsman(state) and _dismissed_end(state) is not None


def _dismissed_end(state):
    order = state.get("batting_order") or []
    stats = state.get("bat_stats") or {}
    for end in ("striker_idx", "non_striker_idx"):
        idx = state.get(end)
        if idx is not None and 0 <= idx < len(order):
            rid = str(order[idx].get("roster_id"))
            if stats.get(rid, {}).get("out"):
                return end
    return None


def dismissed_batsman(state):
    """Return the dismissed batter still waiting to be replaced at either end."""
    end = _dismissed_end(state)
    return state["batting_order"][state[end]] if end else None


def _can_pause_for_batsman(state):
    """A wicket has just fallen: is there a real pick for the batting captain?"""
    if is_innings_over(state):
        return False
    return len(available_batsmen(state)) >= 2


def _park_over(state, bowler, scenario_eng, free_hit, ball_history, streaks,
               progress):
    """Park the over after a delivery with everything a resume needs."""
    state["over_in_progress"] = progress
    state["free_hit"] = free_hit
    state["ball_history"] = ball_history[-BALL_HISTORY_WINDOW:]
    state["batter_streaks"] = streaks
    _save_scenario_engine(state, scenario_eng)
    out = dismissed_batsman(state) or {}
    bs = state["bat_stats"].get(str(out.get("roster_id")), {})
    return {
        "paused": True,
        "over_no": state["current_over"],
        "bowler": bowler,
        "over_timeline": list(progress["over_timeline"]),
        "over_events": list(progress["over_events"]),
        "over_runs": state["total_runs"] - progress["runs_before"],
        "over_wickets": state["total_wickets"] - progress["wkts_before"],
        "balls_left": max(0, balls_per_unit(state) - progress["balls_this_over"]),
        "out_batsman": {
            "roster_id": out.get("roster_id"),
            "name": out.get("name", "Batter"),
            "runs": int(bs.get("runs", 0) or 0),
            "balls": int(bs.get("balls", 0) or 0),
            "dismissal": bs.get("dismissal") or bs.get("how_out") or "out",
        },
    }


def bring_in_batsman(state, roster_id=None):
    """Send the chosen batsman out to replace the one just dismissed.

    ``roster_id`` must be one of :func:`available_batsmen`; ``None`` takes the
    next batsman in the batting order (the timeout / auto path). The chosen
    player is moved up to the next batting slot so the rest of the order keeps
    its shape, then promoted exactly as the automatic path does. Returns the
    player dict, or ``None`` when ``roster_id`` is not available.
    """
    order = state.get("batting_order") or []
    nxt = int(state.get("next_batsman_idx", len(order)) or 0)
    available = available_batsmen(state)
    if not available:
        return None
    roster_id = available[0]["roster_id"] if roster_id is None else roster_id
    if str(roster_id) not in {str(p["roster_id"]) for p in available}:
        return None
    pos = next(i for i in range(nxt, len(order))
               if str(order[i].get("roster_id")) == str(roster_id))
    if pos != nxt:
        order.insert(nxt, order.pop(pos))
    state[_dismissed_end(state) or "striker_idx"] = nxt
    state["next_batsman_idx"] = nxt + 1
    player = order[nxt]
    from services.live_batting import arrive
    arrive(state, player)
    _emit_new_batsman_card(state, player)
    return player


def _run_event(runs):
    return {0: "dot", 1: "one", 2: "two", 3: "three", 4: "four", 6: "six"}.get(runs, "run")


def _run_text(runs, batsman, bowler):
    if runs == 0:
        return f"Dot ball. {bowler} to {batsman}."
    if runs == 4:
        return f"FOUR! {batsman} finds the boundary."
    if runs == 6:
        return f"SIX! {batsman} goes big off {bowler}!"
    if runs == ispl_rules.NINE_RUNS:
        return f"NINE STREET RUNS! {batsman} smashes {bowler} clean into the crowd! 💥"
    return f"{runs} run(s), {batsman}."


def _bowler_figures(bws, bpu=6):
    balls = bws.get("balls", 0)
    if bpu != 6:  # The Hundred — figures are shown in balls, not overs.
        return f"{balls}b-{bws['runs']}-{bws['wickets']}"
    overs = f"{balls // 6}.{balls % 6}"
    return f"{overs}-{bws.get('maidens', 0)}-{bws['runs']}-{bws['wickets']}"


def _recent_wickets(state, window=12):
    """Wickets fallen within the last ``window`` legal balls (for the collapse
    narrative, which the engine triggers at >= 3)."""
    now = balls_bowled(state)
    marks = state.get("wkt_marks") or []
    return sum(1 for m in marks if m > now - window)


def _engine_text(state, oc, striker, bowler, over_idx, innings, target,
                 required_rr, bs_runs_before, partnership_before, recent_wkts,
                 over_runs_before, balls_this_over, overs_total, is_maiden=False):
    """Build the rich ball-by-ball line from the SimCricketX commentary engine
    (micro template + any macro narrative). Returns None on any failure so the
    caller can fall back to the built-in terse line."""
    if _COMMENTARY is None:
        return None
    try:
        otype = oc.get("type")
        is_wkt = bool(oc.get("batter_out") or otype == "wicket")
        ball_context = {
            "type": "wicket" if is_wkt else "run",
            "runs": oc.get("runs", 0),
            "is_extra": bool(oc.get("is_extra", False)),
            "extra_type": oc.get("extra_type", "") or "",
            "wicket_type": (oc.get("wicket_type") or "caught").lower().replace(" ", "_"),
            "batter": striker.get("name", "The batter"),
            "bowler": bowler.get("name", "The bowler"),
            "bowling_type": (bowler.get("bowl_style") or "").lower(),
            "batting_team": state.get("bat_team_name", "The batting side"),
            "bowling_team": state.get("bowl_team_name", "The fielding side"),
            "batter_out": is_wkt,
        }
        runs_needed = (max(0, int(target) - int(state["total_runs"]))
                       if target else 999)
        match_state = {
            "current_over": over_idx, "current_ball": balls_this_over,
            "innings": innings, "score": state["total_runs"],
            "wickets": state["total_wickets"],
            "batter_runs": bs_runs_before,
            "partnership_runs": partnership_before,
            "recent_wickets_match": recent_wkts,
            "required_run_rate": required_rr,
            "runs_needed": runs_needed,
            "current_over_runs": over_runs_before,
            "is_maiden_over": is_maiden,
            "_fmt_last_over": max(0, overs_total - 1),
            "_fmt_death_start": max(0, overs_total - 4),
            # Sequence-aware fields reflect the *previous* delivery.
            "last_ball_boundary": bool(state.get("last_ball_boundary")),
            "last_ball_wicket": bool(state.get("last_ball_wicket")),
            "consecutive_dots": int(state.get("cmt_consec_dots", 0)),
        }
        text = (_COMMENTARY.get_commentary(ball_context, match_state) or "").strip()
        # Record this ball so the next delivery's commentary can reference it.
        _runs = oc.get("runs", 0)
        _scoring = (not is_wkt) and (not ball_context["is_extra"])
        state["last_ball_boundary"] = bool(_scoring and _runs in (4, 6))
        state["last_ball_wicket"] = bool(is_wkt)
        if _scoring and _runs == 0:
            state["cmt_consec_dots"] = int(state.get("cmt_consec_dots", 0)) + 1
        else:
            state["cmt_consec_dots"] = 0
        return text or None
    except Exception:
        logger.exception("cipl engine commentary failed")
        return None


def _push_commentary(state, ctype, name, text, *, runs=None,
                     is_wicket=False, event_key=None):
    """Append a commentary entry the Mini App feed can render.

    Ball rows (``ctype`` not one of the special card types) need ``runs`` /
    ``isWicket`` / ``eventKey`` so static/cricket/app.js can paint the outcome
    badge (run count, ``W`` for a wicket, ``Wd``/``Nb``/``Lb`` for extras)
    instead of defaulting to ``0``.
    """
    log = state.setdefault("commentary_log", [])
    entry = {"type": ctype, "name": name, "text": text,
             "over": format_overs(state), "score": format_score(state),
             "isWicket": bool(is_wicket)}
    if runs is not None:
        entry["runs"] = runs
    if event_key:
        entry["eventKey"] = event_key
    log.append(entry)
    # Keep the log bounded so the JSON state stays small.
    if len(log) > 240:
        del log[:len(log) - 240]
    if "_odi_over_commentary" in state:
        over_log = state["_odi_over_commentary"]
        over_log.append(entry)
        del over_log[:-80]


def _push_card(state, entry):
    """Append a rich Mini App commentary *card* (new_bowler / new_batsman /
    end_of_over / over_complete). Always carries ``over``/``text`` so the
    snapshot consumers (and the over-by-over chat block) can rely on them.
    """
    entry.setdefault("over", format_overs(state))
    entry.setdefault("text", "")
    log = state.setdefault("commentary_log", [])
    log.append(entry)
    if len(log) > 240:
        del log[:len(log) - 240]
    if "_odi_over_commentary" in state:
        over_log = state["_odi_over_commentary"]
        over_log.append(entry)
        del over_log[:-80]


def _bat_card_for(state, player):
    """``{name, runs, balls}`` snapshot used by the end-of-over summary card."""
    bs = state["bat_stats"].get(str(player["roster_id"]), {})
    return {"name": player["name"],
            "runs": bs.get("runs", 0), "balls": bs.get("balls", 0)}


def _emit_bowler_card(state, bowler):
    """Blue 'into the attack' (first spell) or 'returns to bowl' (subsequent
    spell) card, posted to the commentary feed at the start of every over."""
    bws = state["bowl_stats"].get(str(bowler["roster_id"]), {})
    if bws.get("balls", 0) > 0:
        _push_card(state, {
            "type": "returning_bowler", "name": bowler["name"],
            "text": f"{bowler['name']} returns to bowl "
                    f"({_bowler_figures(bws, balls_per_unit(state))})."})
    else:
        style = bowler.get("bowl_style") or ""
        suffix = f" — {style}" if style else ""
        _push_card(state, {
            "type": "new_bowler", "name": bowler["name"],
            "text": f"{bowler['name']} comes into the attack{suffix}."})


def _emit_new_batsman_card(state, player):
    """Green 'comes to the crease' card when a new batsman is promoted."""
    from services.live_batting import stat
    bs = stat(state, player["roster_id"])
    saved_score = (f" Resumes on {bs.get('runs', 0)} ({bs.get('balls', 0)})."
                   if bs.get("balls") or bs.get("runs") else "")
    _push_card(state, {
        "type": "new_batsman", "name": player["name"],
        "text": f"{player['name']} comes to the crease.{saved_score}"})


def _emit_end_of_over_card(state, bowler, over_no, over_runs):
    """Cricbuzz-style end-of-over summary card (+ a one-line bowler figure)."""
    bpu = balls_per_unit(state)
    unit = _spec(state)["unit_word"]  # "over" or "set"
    bws = state["bowl_stats"].get(str(bowler["roster_id"]), {})
    balls = bws.get("balls", 0)
    overs_str = (f"{balls}b" if bpu != 6
                 else (f"{balls // 6}.{balls % 6}" if balls % 6 else str(balls // 6)))
    striker = state["batting_order"][state["striker_idx"]]
    non_striker = state["batting_order"][state["non_striker_idx"]]
    _push_card(state, {
        "type": "end_of_over",
        "text": f"End of {unit} {over_no}: {over_runs} run(s), "
                f"{state['total_runs']}/{state['total_wickets']}.",
        "overNumber": over_no,
        "runsScored": over_runs,
        "totalRuns": state["total_runs"],
        "totalWickets": state["total_wickets"],
        "striker": _bat_card_for(state, striker),
        "nonStriker": _bat_card_for(state, non_striker),
        "bowler": {"name": bowler["name"], "wickets": bws.get("wickets", 0),
                   "runsConceded": bws.get("runs", 0), "overs": overs_str},
    })
    _push_card(state, {
        "type": "over_complete", "name": bowler["name"],
        "text": f"{bowler['name']} completes the {unit} ({_bowler_figures(bws, bpu)})."})


def _pick_fielder(state, bowler, allow_bowler=False, rng=None):
    """Pick a plausible fielder name from the bowling XI for the scorecard
    dismissal line. The engine only emits a wicket *type*, not a fielder, so
    we attribute the catch/run-out to a random fieldsman."""
    # active only: a player replaced by an Impact substitute has left the field
    # and must never appear on a "c Smith b Jones" line.
    xi = impact_player.active_players(state.get("bowl_xi") or [])
    bowler_rid = bowler.get("roster_id") if bowler else None
    pool = [p for p in xi
            if allow_bowler or p.get("roster_id") != bowler_rid]
    if not pool:
        pool = list(xi)
    if not pool:
        return ""
    return (rng or random).choice(pool).get("name", "")


def _dismissal_text(how_out, bowler_name, fielder=""):
    """Render a full cricket-scorecard dismissal line, e.g. ``c Kohli b Bumrah``,
    ``lbw b Shami``, ``b Boult``, ``run out (Jadeja)``."""
    how = (how_out or "").strip()
    low = how.lower()
    bwl = bowler_name or ""
    fld = fielder or ""
    if low in ("bowled", "b"):
        return f"b {bwl}".strip()
    if low == "lbw":
        return f"lbw b {bwl}".strip()
    if low in ("caught", "c"):
        if fld and bwl and fld == bwl:
            return f"c & b {bwl}".strip()
        if fld:
            return f"c {fld} b {bwl}".strip()
        return f"c b {bwl}".strip()
    if low in ("caught and bowled", "c&b", "caught & bowled"):
        return f"c & b {bwl}".strip()
    if low == "stumped":
        return f"st {fld} b {bwl}".strip() if fld else f"st b {bwl}".strip()
    if low in ("run out", "runout"):
        return f"run out ({fld})".strip() if fld else "run out"
    if low == "hit wicket":
        return f"hit wicket b {bwl}".strip()
    # Unknown type — show it as-is so nothing is lost.
    return how or "out"


# ════════════════════════════════════════════════════════════════════
# Innings / match transitions
# ════════════════════════════════════════════════════════════════════

def end_first_innings(state):
    """Archive innings 1, set the target and swap batting/bowling sides."""
    if state.get("concussion_pending"):
        raise ValueError("Resolve the concussion substitute before the innings break.")
    state["inn1_runs"] = state["total_runs"]
    state["inn1_wickets"] = state["total_wickets"]
    state["inn1_extras"] = state["extras_total"]
    state["inn1_overs"] = format_overs(state)
    # The same figure as a ball count. ``inn1_overs`` is a display string
    # ("19.4") and The Hundred's is a ball count, so neither is arithmetic.
    state["inn1_balls"] = balls_bowled(state)
    state["inn1_bat_team"] = state["bat_team_name"]
    state["inn1_bowl_team"] = state["bowl_team_name"]
    # Alias used by the Mini App scorecard (services.match_webapp_service.build_scorecard)
    # to label the 1st-innings batting side while the 2nd innings is in progress.
    state["inn1_team"] = state["bat_team_name"]
    state["inn1_bat_team_id"] = state["bat_team_id"]
    state["inn1_bowl_team_id"] = state["bowl_team_id"]
    state["inn1_bat_stats"] = state["bat_stats"]
    state["inn1_bowl_stats"] = state["bowl_stats"]
    state["inn1_bat_xi"] = state["bat_xi"]
    state["inn1_bowl_xi"] = state["bowl_xi"]
    # Who batted, in order: the XI alone forgets a dismissed player whose place an Impact Player took.
    state["inn1_batting_order"] = list(state.get("batting_order") or [])
    state["inn1_next_batsman_idx"] = state.get("next_batsman_idx")
    state["inn1_fow"] = state["fow"]
    state["inn1_timeline"] = state["timeline"]
    state["inn1_over_runs"] = list(state.get("over_runs") or [])
    if state.get("engine_version") == "odi-approach-2":
        state["odi_first_balls"] = balls_bowled(state)
    # Per-over wickets snapshot, frozen for the 2nd-innings score comparison.
    state["inn1_over_wkts"] = list(state.get("over_wkts") or [])
    # v3.0 traces, frozen for the match analysis report. The chase history and
    # the pitch-state trace are 2nd-innings-only, so there is nothing to archive.
    state["inn1_momentum_history"] = list(state.get("momentum_history") or [])
    state["inn1_approach_log"] = list(state.get("approach_log") or [])
    state["target"] = state["total_runs"] + 1

    # Record the unbroken closing partnership, then freeze the 1st-innings
    # partnership list for the Mini App "Partnership" tab.
    if state.get("partnership_balls") or state.get("partnership_runs"):
        order = state.get("batting_order", []) or []
        s_idx, ns_idx = state.get("striker_idx", 0), state.get("non_striker_idx", 1)
        b1 = order[s_idx].get("name", "") if s_idx < len(order) else ""
        b2 = order[ns_idx].get("name", "") if ns_idx < len(order) else ""
        state.setdefault("partnership_history", []).append({
            "wicket": state["total_wickets"] + 1,
            "batsman1": b1, "batsman2": b2,
            "runs": state.get("partnership_runs", 0),
            "balls": state.get("partnership_balls", 0),
            "notout": True,
        })
    state["inn1_partnership_history"] = list(state.get("partnership_history") or [])
    state["partnership_history"] = []

    # Swap sides for innings 2
    state["bat_team_id"], state["bowl_team_id"] = state["bowl_team_id"], state["bat_team_id"]
    state["bat_user_tg"], state["bowl_user_tg"] = state["bowl_user_tg"], state["bat_user_tg"]
    state["bat_team_name"], state["bowl_team_name"] = state["bowl_team_name"], state["bat_team_name"]
    state["bat_team_code"], state["bowl_team_code"] = (
        state.get("bowl_team_code", ""), state.get("bat_team_code", ""))
    state["bat_team_emoji"], state["bowl_team_emoji"] = (
        state.get("bowl_team_emoji", "🏏"), state.get("bat_team_emoji", "🏏"))
    state["bat_xi"], state["bowl_xi"] = state["bowl_xi"], state["bat_xi"]
    state["bat_bench"], state["bowl_bench"] = (
        state.get("bowl_bench") or [], state.get("bat_bench") or [])
    # NOT list(bat_xi): a side that used its Impact Player while bowling carries
    # the outgoing player as an inactive entry with the substitute appended
    # last, so a straight copy would open the chase with someone who has left
    # the field and bury the substitute at number 12. rebuild_batting_order
    # drops the inactive entry and seats the substitute where the captain asked.
    state["batting_order"] = impact_player.rebuild_batting_order(
        state["bat_xi"],
        (state.get("impact_players") or {}).get("usage") or {},
        state.get("bat_team_id"))

    state["bat_stats"] = {str(p["roster_id"]): _new_bat_stat() for p in state["bat_xi"]}
    state["bowl_stats"] = {str(p["roster_id"]): _new_bowl_stat() for p in state["bowl_xi"]}

    state["innings"] = 2
    # ISPL: the 50-50 challenge, the tape-ball overs and the batting powerplay
    # are per-innings, so the chasing side gets its own set (§55/§59). Archive
    # the first innings' record FIRST — the reset wipes it, and the street
    # ladder, the stat boards and the match summary all read it afterwards.
    if ispl_rules.is_ispl(state):
        state["inn1_fifty50"] = state.get("fifty50")
        state["inn1_tape_overs"] = list(state.get("tape_overs") or [])
        state["inn1_batting_pp"] = state.get("batting_pp")
        ispl_rules.reset_innings_state(state)
    state["current_over"] = 1
    state["current_ball"] = 0
    state["total_runs"] = 0
    state["total_wickets"] = 0
    state["extras_total"] = 0
    state["striker_idx"], state["non_striker_idx"], state["next_batsman_idx"] = 0, 1, 2
    state["current_bowler"] = None
    state["prev_bowler_rid"] = None
    # Reset the bowling-spell tracker for the new innings (The Hundred rule).
    state["spell_rid"] = None
    state["spell_units"] = 0
    state["batting_approach"] = None
    state["bowling_approach"] = None
    # Nothing an innings-1 over set up survives the interval.
    state["approach_carry"] = None
    state["timeline"] = []
    state["over_runs"] = []
    state["over_wkts"] = []
    state["fow"] = []
    state["ball_history"] = []
    state["batter_streaks"] = {}
    state["free_hit"] = False
    state["partnership_runs"] = 0
    state["partnership_balls"] = 0
    state["wkt_marks"] = []
    state["momentum_prev"] = 0.0
    # Momentum does not survive the interval — the side batting second starts
    # level, whatever happened to the side batting first. Pressure starts at
    # zero because until now there was nothing to chase.
    state["momentum"] = 0.0
    state["pressure"] = 0.0
    state["momentum_history"] = []
    state["pressure_history"] = []
    state["approach_log"] = []
    # Nobody has read anybody yet: different players, different plans.
    state["bat_repeat"] = 0
    state["bowl_repeat"] = 0
    state["last_bat_approach"] = None
    state["last_bowl_approach"] = None
    # Clear sequence-aware commentary flags so innings-1's final ball can't
    # trigger a back-to-back / post-wicket / dot-streak line on the first
    # delivery of the chase.
    state["last_ball_boundary"] = False
    state["last_ball_wicket"] = False
    state["cmt_consec_dots"] = 0
    # Drop the 1st-innings over snapshot so innings 2 starts with a clean card.
    state["last_over_timeline"] = []
    state["last_over_commentary"] = []
    state["last_over_drama"] = {}

    # Fresh scoring mood for the chase (Variance Rule).
    state["innings_variance"] = _draw_variance()
    # Total-band Chase Win% for defending this target on this pitch — the
    # baseline that biases who wins the chase (Pitch Rule Engine spec).
    if not state.get("official_event"):
        state["chase_target_pct"] = ground_config.get_chase_win_pct(
            state.get("pitch_type", "Hard"), state["target"] - 1)

    # Optionally arm a dramatic-finish scenario for the chase now that the
    # target is known (20-over matches only; self-disables if unrealistic).
    if not state.get("official_event") and not odi_approach.is_odi(state):
        _maybe_enable_scenario(state)


def compute_result(state):
    """Return a result dict for a finished match (call after innings 2)."""
    inn1 = state.get("inn1_runs", 0)
    inn2 = state.get("total_runs", 0)
    target = state.get("target") or (inn1 + 1)
    # Par is one run short of the target, which equals the first-innings score
    # (target == inn1 + 1), so ties and run margins are judged against it.
    par = target - 1
    # Side that batted second is the current bat side.
    second_batting = state["bat_team_name"]
    first_batting = state.get("inn1_bat_team", state["bowl_team_name"])
    if inn2 >= target:
        wickets_in_hand = state.get("wicket_limit", WICKET_LIMIT) - state["total_wickets"]
        return {"winner": second_batting, "loser": first_batting,
                "margin_type": "wickets", "margin": max(0, wickets_in_hand),
                "tie": False}
    if inn2 == par:
        return {"winner": None, "loser": None, "margin_type": "tie",
                "margin": 0, "tie": True}
    return {"winner": first_batting, "loser": second_batting,
            "margin_type": "runs", "margin": par - inn2, "tie": False}
