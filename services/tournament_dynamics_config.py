"""Admin-tunable configuration for the Tournament Dynamics (Team Management)
system.

Mirrors ``services.community_config_service``: a single :class:`models.
TournamentDynamicsConfig` row holds the master/sub switches and a
``settings_json`` blob that is deep-merged over the baked-in :data:`DEFAULTS`
below, so a fresh install uses the spec's defaults and every tunable (caps,
weights, growth curves) stays editable from the admin panel without a code
change. ``get_config()`` caches the merged dict for a few seconds to keep
database usage low.

Every gameplay-affecting constant lives here, per the spec requirement that all
new modifiers be "small and configurable". Nothing in here is read on a hot
per-ball path except through the frozen match snapshot, so the short cache is
harmless to determinism.
"""

from __future__ import annotations

import copy
import json
import logging
from time import monotonic

logger = logging.getLogger(__name__)

CACHE_TTL_SECONDS = 5

# ── Baked-in defaults (the spec's default configuration) ────────────────────
# Calibrated conservatively per the balancing section: the COMBINED match-power
# effect for any one skill is capped at ~+2 effective rating points, including
# the fixed captain role bonus.
DEFAULTS = {
    # Master switches also exist as boolean columns on the row; these mirror
    # them for a uniform settings view and let an admin flip a sub-system from
    # the JSON editor too. The columns win when they disagree (see get_flags).
    "enabled": False,
    "reputation_enabled": True,
    "fans_enabled": True,
    "decision_review_enabled": True,
    "match_power_enabled": True,
    "letsplay_rep_fans_enabled": True,

    # ── Match-power modifiers (effective ratings + one situational hook) ─────
    "match_power": {
        # Hard ceiling on the NET effective-skill delta for any single player on
        # any single skill, summed across every new modifier (captain role bonus
        # + small-team factors + the rating-equivalent of the captaincy hook).
        # Batting and bowling only: a Fielding Coach's points of fielding are on
        # another scale (18 of them win about 1 match in 100 more).
        "combined_cap": 2.0,
        # Fixed Captain Role Bonus (Section 4). Not from CPI; never persisted.
        "captain_bonus": {
            "batsman_bat": 1.0,       # Batsman captain → +1 bat to all batsmen
            "bowler_bowl": 1.0,       # Bowler captain  → +1 bowl to all bowlers
            "allrounder_bat": 0.5,    # All-rounder     → +0.5 bat to everyone
            "allrounder_bowl": 0.5,   #                 → +0.5 bowl to everyone
        },
        # Small-team factors expressed as a rating nudge from morale+unity.
        # Max magnitude in rating points (charged against combined_cap).
        "small_team_max": 0.8,
        "small_team_morale_weight": 0.6,
        "small_team_unity_weight": 0.4,
        # Captaincy factors: one narrow per-ball multiplier band (fraction).
        # The rating-equivalent of a full band is charged against combined_cap.
        "captaincy_band": 0.04,
        "captaincy_band_rating_equiv": 0.6,
        # How much each situational input tilts the captaincy band, each in
        # [-1, 1] before being scaled by the band width.
        "captaincy_cpi_weight": 0.4,
        "captaincy_pressure_weight": 0.3,
        "captaincy_knockout_weight": 0.3,
        # Rating points a full home crowd is worth to the home team, and what a
        # team talk moves between batting and bowling. Nothing on "light".
        "crowd_max": 0.0,
        "crowd_full_at": 120000,
        "talk": 0.0,
        # How much of ``services.club_coaches.POWER`` a club's coaches are worth.
        "coaches": 0.5,
    },

    # ── Team talks: the captain's one choice before a match ──────────────────
    # bat / bowl are shares of match_power.talk; swing multiplies what the
    # result does to morale; unity is added after the match. A bowling point
    # wins more matches than a batting point, so the trade is not one for one:
    # ``tools.dynamics_impact 3000 talk`` should stay near 50%.
    "talks": {
        "attack": {"bat": 1.0, "bowl": -0.7, "swing": 1.5, "unity": 0.0},
        "calm": {"bat": -1.0, "bowl": 0.7, "swing": 0.6, "unity": 0.0},
        "together": {"bat": 0.0, "bowl": 0.0, "swing": 1.0, "unity": 3.0},
    },

    # ── Team Morale (Section 2) ──────────────────────────────────────────────
    "morale": {
        "default": 50,
        "neutral": 50,
        # Clamp strictly inside 0..100 so morale is never permanently pinned.
        "min": 3,
        "max": 97,
        # Natural recovery pulling toward neutral each match (fraction of the
        # gap to neutral), applied before the match's delta.
        "recovery_fraction": 0.08,
        # Base result swing.
        "win": 7.0, "loss": -7.0, "tie": 1.0, "no_result": 0.0,
        "forfeit_win": 3.0, "forfeit_loss": -4.0,
        # Streak reinforcement (per extra match in the run), capped.
        "streak_step": 1.5, "streak_cap": 6.0,
        # Context swings.
        "heavy": 3.0,          # convincing win / heavy defeat (signed by result)
        "narrow": 1.5,         # close match
        "knockout": 4.0,       # knockout win / defeat (signed by result)
        "upset": 4.0,          # win vs stronger / loss vs weaker (signed)
        "collapse": -3.0,      # major batting collapse
        "comeback": 3.0,       # successful recovery / comeback
        "captain_perf_weight": 0.06,  # × (contribution_norm − 50)
        # Diminishing returns: effect multiplier at the extreme edge (vs 1.0 at
        # neutral). A positive swing at high morale (or negative at low) is
        # scaled toward this.
        "diminishing_edge": 0.4,
    },

    # ── Team Unity (Section 3) ───────────────────────────────────────────────
    "unity": {
        "default": 50,
        "neutral": 50,
        "min": 5,
        "max": 97,
        "recovery_fraction": 0.04,
        # Playing a match together at all.
        "play_together": 1.5,
        # Continuity of the Playing XI vs the previous fixture (× overlap 0..1).
        "xi_continuity": 3.0,
        # Penalty per *voluntary* lineup change beyond a small free allowance;
        # forced changes (injuries/suspensions) are exempt.
        "free_changes": 2,
        "change_penalty": -0.7,
        # Captain continuity.
        "captain_retained": 1.5,
        "captain_changed": -3.0,
        # Collective-performance signals.
        "sustained_perf": 1.5,   # a good collective run
        "poor_run": -1.5,        # a long poor collective run
    },

    # ── Campaign Momentum (Section 11) ───────────────────────────────────────
    "momentum": {
        "window": 5,
        "min_window": 3,
        # Per-result base in "units" (a full recency-weighted window of wins
        # scores ``scale``); normalized by the FULL window so result count tells.
        "win": 1.0, "loss": -1.0, "tie": 0.0, "no_result": 0.0,
        "forfeit_win": 0.6, "forfeit_loss": -0.6,
        # Older results in the window count less (geometric).
        "recency_decay": 0.72,
        # Opponent strength tilt (× signed strength gap, −1..1).
        "opponent_scale": 0.3,
        "knockout_scale": 1.3,
        "scale": 100.0,
        "cap": 100.0,
    },

    # ── Captain Performance normalization (Section 5) ────────────────────────
    # Role- and format-aware reference points so a bowler is never judged on
    # runs nor a batsman on wickets. contribution_norm is 0..100, 50 = par.
    "captain_perf": {
        "T20": {
            "bat_runs_ref": 30.0, "bat_sr_ref": 130.0,
            "bowl_wkt_ref": 1.5, "bowl_econ_ref": 8.0,
        },
        "The100": {
            "bat_runs_ref": 25.0, "bat_sr_ref": 140.0,
            "bowl_wkt_ref": 1.3, "bowl_econ_ref": 8.5,
        },
        "ODI": {
            "bat_runs_ref": 45.0, "bat_sr_ref": 85.0,
            "bowl_wkt_ref": 2.0, "bowl_econ_ref": 5.5,
        },
        # All-rounders blend both halves; keepers are treated as batters.
        "allrounder_bat_share": 0.5,
        "knockout_weight": 1.2,
    },

    # ── Captain Performance Index (Section 6) ────────────────────────────────
    "cpi": {
        "default": 50,
        "neutral": 50,
        "min": 0, "max": 100,
        # Recency weighting: weight = recency_decay ** age (age 0 = latest).
        "recency_decay": 0.7,
        # Blend the captain's own normalized performance with the team result
        # quality (opponent-adjusted) so leadership isn't pure batting/bowling.
        "team_result_weight": 0.25,
    },

    # ── Club Reputation (Section 9) ──────────────────────────────────────────
    "reputation": {
        "default": 50,
        "min": 0, "max": 100,
        # Per-match deltas are small; reputation moves slowly.
        "win": 0.6, "loss": -0.4, "tie": 0.1, "no_result": 0.0,
        "forfeit_win": 0.2, "forfeit_loss": -0.5,
        "upset_win": 0.8,            # extra for beating a stronger side
        "playoff": 2.0, "final": 3.0, "runner_up": 2.5, "title": 6.0,
        # Admin /tsim results move reputation but muted; replays reverse+reapply.
        "simulated_scale": 0.3,
        # Hard clamp on the net movement from any one fixture.
        "max_delta_per_match": 1.5,
        # Tiers: ascending [threshold, label].
        "tiers": [
            [0, "Unknown"], [20, "Emerging"], [40, "Established"],
            [60, "Respected"], [80, "Elite"], [92, "Legendary"],
        ],
    },

    # ── Fans (Section 10) ────────────────────────────────────────────────────
    # Model: each eligible fixture contributes signed "fan points"; the fan TOTAL
    # is a diminishing transform of the cumulative points
    # (fans = base + taper_ref * (1 − e^(−cum/points_scale)), counted from the
    # start of each season). This keeps growth
    # realistic with built-in diminishing returns, allows decline after a poor
    # run, prevents runaway totals, and — crucially — stays a PURE FOLD so a
    # replay/correction re-derives everything (streak & decay are computed in the
    # fold, never farmed by duplicate processing).
    "fans": {
        # Every team begins every season with ``base`` fans. A losing run costs
        # some of them, each loss a little less, and never leaves under ``min``.
        "base": 40000,
        "min": 20000,
        # Saturation target and how fast the curve approaches it (in points).
        "taper_ref": 150000.0,
        "points_scale": 800.0,
        # Signed fan points per result.
        "win": 40.0, "loss": -15.0, "tie": 4.0, "no_result": 0.0,
        "forfeit_win": 10.0, "forfeit_loss": -12.0,
        # Winning-run reinforcement (per extra match), capped.
        "streak_bonus_pts": 6.0, "streak_cap": 24.0,
        "upset_pts": 15.0,
        # Beating a rival (services.rivals): on top of ``win``.
        "rivalry_pts": 25.0,
        # Tournament-stage bonuses.
        "playoff_pts": 30.0, "final_pts": 60.0, "title_pts": 150.0,
        # Extra decline only once a poor run reaches this many losses.
        "decay_after_losses": 3, "decay_pts": -10.0,
        # Admin /tsim and any ineligible result never move fans (anti-farming).
        "simulated_eligible": False,
    },

    # ── Captain Decision Review (rule-based, deterministic) ──────────────────
    # A post-match tactical review of the HUMAN manager who controlled a side.
    # Pure analytics; never alters the result. Each rule yields a 0..100
    # sub-score (50 = par); the overall score is their weighted mean. No LLM.
    "decision_review": {
        # A bowler counts as "frontline" by category, or by bowling rating.
        "frontline_rating": 70.0,
        # Reward using frontline bowlers at the death / in the powerplay.
        "death_bowling_weight": 1.0,
        "powerplay_bowling_weight": 0.6,
        # Reward a chase intent that fits the situation (aggression when the
        # required rate is high and wickets are in hand; restraint when not).
        "chase_intent_weight": 1.0,
        # Penalize throwing the batting to the wind with wickets already gone.
        "wicket_preservation_weight": 0.8,
        # A high required rate (runs/over) that calls for aggression.
        "high_rrr": 9.0,
        # "Wickets in hand" threshold (lost strictly fewer than this).
        "wickets_in_hand_max": 6,
        # Score bands for the templated summary.
        "band_excellent": 75, "band_good": 60, "band_fair": 45,
    },
}

# How strongly a tournament feels it (``Tournament.dynamics_strength``). Laid
# over ``match_power``; "light" is the plain defaults. The captain bonus is the
# same on every level. ``tools/dynamics_impact.py`` measures what each is worth.
STRENGTHS = {
    "light": {},
    "normal": {"combined_cap": 4.0, "small_team_max": 2.0, "captaincy_band": 0.08,
               "captaincy_cpi_weight": 0.8, "crowd_max": 0.6, "talk": 1.0, "coaches": 1.0},
    "strong": {"combined_cap": 6.0, "small_team_max": 3.5, "captaincy_band": 0.12,
               "captaincy_cpi_weight": 0.8, "crowd_max": 1.0, "talk": 1.5, "coaches": 1.5},
}


def match_power(cfg, strength=None) -> dict:
    """The match-power settings a tournament of this strength plays with."""
    return {**cfg["match_power"], **STRENGTHS.get(strength or "light", {})}


# Columns on the row that mirror top-level boolean keys in DEFAULTS.
_FLAG_COLUMNS = (
    "enabled", "reputation_enabled", "fans_enabled",
    "decision_review_enabled", "match_power_enabled", "letsplay_rep_fans_enabled",
)

# ── Cache ───────────────────────────────────────────────────────────────────
_CACHE = {"data": None, "loaded_at": 0.0}


def _deep_merge(base: dict, override: dict) -> dict:
    """Deep copy of ``base`` with ``override`` merged in (override wins). Only
    dicts recurse; lists and scalars replace wholesale."""
    out = copy.deepcopy(base)
    for key, val in (override or {}).items():
        if isinstance(val, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], val)
        elif isinstance(out.get(key), dict) and not isinstance(val, dict):
            # Never let a scalar / null override wipe a required dict section
            # (e.g. ``{"fans": null}``); retain the default section.
            logger.warning("tournament_dynamics settings_json: ignoring non-object "
                           "override for section %r", key)
        elif _is_number(out.get(key)) and not _is_number(val):
            # A numeric default must not be overridden by a non-numeric value
            # (e.g. ``{"fans": {"base": "x"}}``), which would raise downstream in
            # the arithmetic folds; keep the default.
            logger.warning("tournament_dynamics settings_json: ignoring non-numeric "
                           "override for %r", key)
        else:
            out[key] = copy.deepcopy(val)
    return out


def _is_number(x) -> bool:
    """A real numeric leaf — bools are excluded (``True`` is an int in Python)."""
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _load_row(session):
    from models import TournamentDynamicsConfig
    return (session.query(TournamentDynamicsConfig)
            .order_by(TournamentDynamicsConfig.id).first())


def _refresh(session=None):
    own = False
    if session is None:
        from database import get_session
        session = get_session()
        own = True
    try:
        row = _load_row(session)
        stored = {}
        flags = {k: DEFAULTS[k] for k in _FLAG_COLUMNS}
        if row is not None:
            for col in _FLAG_COLUMNS:
                flags[col] = bool(getattr(row, col))
            if row.settings_json:
                try:
                    stored = json.loads(row.settings_json) or {}
                except (ValueError, TypeError):
                    logger.warning("tournament_dynamics settings_json invalid; using defaults")
                    stored = {}
                if not isinstance(stored, dict):
                    # A non-object root (e.g. ``[1]``) would break _deep_merge;
                    # keep the defaults rather than fail even a disabled load.
                    logger.warning("tournament_dynamics settings_json is not an "
                                   "object; using defaults")
                    stored = {}
        merged = _deep_merge(DEFAULTS, stored)
        # The boolean COLUMNS are the source of truth for the switches.
        merged.update(flags)
        return merged
    finally:
        if own:
            session.close()


def get_config(session=None, *, force=False) -> dict:
    """The merged config dict. Cached ~5s unless ``force`` or a session is
    passed (callers inside a transaction get a fresh read against their view)."""
    if session is not None or force:
        data = _refresh(session)
        if session is None:
            _CACHE["data"] = data
            _CACHE["loaded_at"] = monotonic()
        return data
    now = monotonic()
    if _CACHE["data"] is None or (now - _CACHE["loaded_at"]) > CACHE_TTL_SECONDS:
        _CACHE["data"] = _refresh(None)
        _CACHE["loaded_at"] = now
    return _CACHE["data"]


def invalidate_cache():
    _CACHE["data"] = None
    _CACHE["loaded_at"] = 0.0
