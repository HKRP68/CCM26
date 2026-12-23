"""Auto-simulated cricket match engine (the /sim command).

Uses the SimCricketX engine (engine/) which provides:
  - Momentum & par-score curves (game_state_engine)
  - Psychological pressure factors (pressure_engine)
  - Realistic ball outcomes keyed to pitch profiles (ball_outcome / ground_config)
  - Format-aware bowler rotation (bowler_manager / format_config)

Team setup:
  - Batting order  = the order the player saved with /sbo, when they saved one
                     (the XI arrives stamped ``order_locked``); otherwise
                     highest batting rating to lowest.
  - Bowling        = Bowlers and All-rounders bowl; BowlerManager enforces quota
                     and no-consecutive-overs rule automatically.

The module is pure (no Telegram / asyncio). The handler layer drives it.
"""

import dataclasses
import logging
import math
import random
from datetime import datetime

from engine.ball_outcome import calculate_outcome
from engine.delivery_extras import extra_marker
from engine.realism import integration as realism_integration
from engine.batter_confidence import maiden_pressure_hook
from engine.pressure_engine import PressureEngine
from engine.game_state_engine import (
    make_ball_event,
    compute_game_state_vector,
    BALL_HISTORY_WINDOW,
)

logger = logging.getLogger(__name__)
from engine.format_config import get_format, FORMAT_REGISTRY, FormatConfig, Phase
from engine.bowler_manager import BowlerManager
from services import batting_order_service as _bos
from services import ispl_engine
from services import ispl_rules

# Wicket type → commentary event key.
_WICKET_EVENT = {
    "Bowled": "wicket_bowled",
    "LBW": "wicket_lbw",
    "Stumped": "wicket_stumped",
    "Caught Behind": "wicket_caught_keeper",
    "Caught": "wicket_caught_fielder",
    "Caught & Bowled": "wicket_caught_fielder",
    "Run Out": "wicket_runOut",
}

_RUNS_TO_EVENT = {0: "dot", 1: "one", 2: "two", 3: "three", 4: "four", 6: "six"}

# Re-export constants used by services/match_dynamics.py (super-over helper).
_HOW_TO_EVENT = _WICKET_EVENT   # alias
_RUNS_TO_EVENT = {0: "dot", 1: "one", 2: "two", 3: "three", 4: "four", 6: "six"}
_ATTACK = ["Drive", "Loft", "Slog", "Pull", "Slog Sweep", "Square Cut", "Hook", "Cut"]
_NORMAL = ["Drive", "Cut", "Flick", "Leg Glance", "On Drive", "Off Drive", "Glance", "Pull"]
_DEFENSIVE = ["Defend", "Leave", "Glance", "Leg Glance", "Flick"]

# Bowl-style name map: CCM26 style strings → engine bowling_type strings
_BOWL_TYPE_MAP = {
    "Fast": "Fast",
    "Fast-medium": "Fast-medium",
    "Fast Medium": "Fast-medium",
    "Medium-fast": "Medium-fast",
    "Medium Fast": "Medium-fast",
    "Medium": "Medium-fast",
    "Off spin": "Off spin",
    "Off Spin": "Off spin",
    "Off Break": "Off spin",
    "Leg spin": "Leg spin",
    "Leg Spin": "Leg spin",
    "Leg Break": "Leg spin",
    "Finger spin": "Finger spin",
    "Finger Spin": "Finger spin",
    "Wrist spin": "Wrist spin",
    "Wrist Spin": "Wrist spin",
    "Left-arm spin": "Finger spin",
    "Left Arm Spin": "Finger spin",
    "Slow Left Arm": "Finger spin",
    "Swing": "Fast-medium",
    "": "Medium-fast",
}


def _adapt_player(p):
    """Convert a CCM26 player dict to the format expected by the engine."""
    bowl_style = p.get("bowl_style") or p.get("bowling_type") or ""
    bowling_type = _BOWL_TYPE_MAP.get(bowl_style, "Medium-fast")
    category = p.get("category", "")
    will_bowl = (
        p.get("will_bowl", False)
        or category in ("Bowler", "All-rounder")
    )
    return {
        **p,
        "batting_rating": float(
            p.get("bat_rating") or p.get("batting_rating") or p.get("rating") or 50
        ),
        "bowling_rating": float(
            p.get("bowl_rating") or p.get("bowling_rating") or 40
        ),
        "fielding_rating": float(
            p.get("fielding_rating") or p.get("field_rating") or 65
        ),
        "batting_hand": p.get("bat_hand") or p.get("batting_hand") or "Right",
        "bowling_hand": p.get("bowl_hand") or p.get("bowling_hand") or "Right",
        "bowling_type": bowling_type,
        "will_bowl": will_bowl,
    }


def _fmt_to_engine_fmt(fmt_dict, overs):
    """Return an engine FormatConfig for the given fmt dict / overs count.

    Builds a custom FormatConfig when the label isn't in FORMAT_REGISTRY so
    that non-standard formats (T10, custom over counts) respect their
    max_bowler_overs and phase windows.
    """
    if fmt_dict is not None:
        label = fmt_dict.get("label", "") or fmt_dict.get("name", "") or ""
        if label in FORMAT_REGISTRY:
            return FORMAT_REGISTRY[label]
        fmt_overs = int(fmt_dict.get("overs", overs))
        max_q = int(fmt_dict.get("max_bowler_overs") or max(1, -(-fmt_overs // 5)))
        pp_end = int(fmt_dict.get("powerplay_end", max(1, round(fmt_overs * 0.3))))
        death_start = int(fmt_dict.get("death_start", fmt_overs - max(1, round(fmt_overs * 0.2)) + 1))
    else:
        fmt_overs = int(overs)
        max_q = max(1, -(-fmt_overs // 5))
        pp_end = max(1, round(fmt_overs * 0.3))
        death_start = fmt_overs - max(1, round(fmt_overs * 0.2)) + 1
        label = "T20" if fmt_overs <= 20 else "ListA"
        if label in FORMAT_REGISTRY:
            return FORMAT_REGISTRY[label]

    # Build a lightweight FormatConfig from the services.match_formats dict
    pp_phase = Phase(name="Powerplay", start=0, end=pp_end - 1)
    mid_phase = Phase(name="Middle", start=pp_end, end=death_start - 2)
    death_phase = Phase(name="Death", start=death_start - 1, end=fmt_overs - 1)

    base = FORMAT_REGISTRY["T20"]
    return FormatConfig(
        name=label or f"{fmt_overs}ov",
        overs=fmt_overs,
        max_bowler_overs=max_q,
        allow_consecutive_overs=False,
        powerplay_phases=[pp_phase],
        middle_phase=mid_phase,
        death_phase=death_phase,
        par_scores=base.par_scores,
        pitch_par_factors=base.pitch_par_factors,
        expected_rr=base.expected_rr,
        extras_per_innings=base.extras_per_innings,
        target_scores=base.target_scores,
        correct_toss_choice=base.correct_toss_choice,
        correct_toss_choice_dn=base.correct_toss_choice_dn,
        rrr_baseline=base.rrr_baseline,
    )


def _new_bat_stat():
    # ``nines`` is ISPL's nine street runs (§59c) and stays 0 in every other
    # format; a nine is NOT counted as a six.
    return {"runs": 0, "balls": 0, "fours": 0, "sixes": 0, "nines": 0,
            "out": False, "how": "", "bowler": ""}


def _new_bowl_stat():
    # The four ISPL figures stay 0 in every other format. See the same keys in
    # services/cipl_match._new_bowl_stat for why they are recorded per bowler.
    return {"balls": 0, "runs": 0, "wickets": 0, "maidens": 0,
            "tape_overs": 0, "tape_runs": 0, "tape_wickets": 0,
            "fifty50_bowled": 0, "fifty50_defended": 0}


def _eligible_bowlers(bowling_xi):
    eligible = [p for p in bowling_xi if p.get("will_bowl", False)
                or p.get("category") in ("Bowler", "All-rounder")]
    return eligible or list(bowling_xi)


def _bowler_overs_bowled(stat):
    return (stat or {}).get("balls", 0) / 6


def _bowler_economy(stat):
    overs = _bowler_overs_bowled(stat)
    if overs <= 0:
        return 0
    return (stat or {}).get("runs", 0) / overs


def _select_ai_bowler(bowling_xi, bowl_stats, over_idx, total_overs,
                      prev_bowler_id=None, max_bowler_overs=None):
    """Pick the next /sim bowler using rating, role, economy, wickets and phase.

    Kept for backward compatibility (tests import this directly).
    bowl_stats is keyed by id(player).
    """
    eligible = _eligible_bowlers(bowling_xi)
    if not eligible:
        return None

    quota = max_bowler_overs or math.ceil(total_overs / 5)
    cap = max(quota, math.ceil(total_overs / len(eligible)))

    def under_cap(player):
        return _bowler_overs_bowled(bowl_stats.get(id(player))) < cap

    available = [p for p in eligible if under_cap(p) and id(p) != prev_bowler_id]
    if not available:
        available = [p for p in eligible if under_cap(p)]
    if not available:
        available = [p for p in eligible if id(p) != prev_bowler_id] or eligible

    is_powerplay = over_idx < math.ceil(total_overs * 0.3)
    is_death_over = over_idx >= math.floor(total_overs * 0.75)

    def score(player):
        stat = bowl_stats.get(id(player), {})
        rating = player.get("bowl_rating", 0) or player.get("bowling_rating", 0) or 0
        economy = _bowler_economy(stat)
        overs_bowled = _bowler_overs_bowled(stat)
        wickets = stat.get("wickets", 0)

        value = rating * 2.2
        if player.get("category") == "Bowler":
            value += 18
        elif player.get("category") == "All-rounder":
            value += 10
        if overs_bowled > 0:
            value += max(0, 10 - economy) * 8
        else:
            value += 12
        value += wickets * 14
        if is_death_over:
            value += rating * 0.8
            if economy > 10 and overs_bowled > 0:
                value -= 35
            if wickets > 0:
                value += 20
        if is_powerplay:
            if rating >= 80:
                value += 20
            if player.get("category") == "Bowler":
                value += 10
        value -= (overs_bowled / cap) * 20
        return value

    return max(available, key=lambda p: (score(p),
                                         p.get("bowl_rating") or p.get("bowling_rating") or 0,
                                         p.get("name", "")))


def _build_bowling_plan(bowling_xi, overs, max_bowler_overs=None):
    """Pick an AI-style over-by-over bowler list for pre-match previews/tests.

    Kept for backward compatibility (tests import this directly).
    """
    eligible = _eligible_bowlers(bowling_xi)
    bowl_stats = {id(p): _new_bowl_stat() for p in eligible}
    plan, last = [], None
    for over_idx in range(overs):
        bowler = _select_ai_bowler(
            eligible, bowl_stats, over_idx, overs, last, max_bowler_overs)
        if bowler is None:
            break
        plan.append(bowler)
        bowl_stats[id(bowler)]["balls"] += 6
        last = id(bowler)
    return plan


def _normalize_outcome(oc):
    """Normalise a ball outcome dict to the new-engine format.

    Handles both new-engine format (type='run'/'wicket'/'extra') and the
    legacy probability_engine format (type='runs'/'wicket'/'wide'/'noball'/
    'legbye') so that monkeypatched tests still work.
    """
    otype = oc.get("type", "")
    # Already new-engine format
    if otype in ("run", "extra"):
        return oc
    # Legacy format → new format
    if otype == "wide":
        return {"type": "extra", "is_extra": True, "extra_type": "Wide",
                "runs": oc.get("runs", 0), "batter_out": False, "wicket_type": None}
    if otype == "noball":
        return dict(oc, type='extra', is_extra=True, extra_type='No Ball',
                    runs=oc.get('runs', 0), batter_out=bool(oc.get('batter_out')),
                    wicket_type=oc.get('wicket_type') or oc.get('how'))
    if otype == "legbye":
        return {"type": "extra", "is_extra": True, "extra_type": "LegByes",
                "runs": oc.get("runs", 1), "batter_out": False, "wicket_type": None}
    if otype == "runs":
        return dict(oc, type='run', is_extra=False,
                    runs=oc.get('runs', 0), batter_out=False, wicket_type=None)
    # Wicket: both old and new use type='wicket', but old uses 'how' not 'wicket_type'
    if otype == "wicket":
        return dict(oc, type='wicket', is_extra=False, runs=oc.get('runs', 0),
                    batter_out=True, wicket_type=oc.get('wicket_type') or oc.get('how', 'Caught'),
                    extra_type='')
    return oc


def _select_fallback_bowler(eligible, bowl_stats_by_name, over_idx, total_overs,
                             prev_bowler_name=None, max_bowler_overs=None):
    """Fallback bowler selection when BowlerManager returns empty."""
    if not eligible:
        return None
    quota = max_bowler_overs or math.ceil(total_overs / 5)
    cap = max(quota, math.ceil(total_overs / len(eligible)))
    is_powerplay = over_idx < math.ceil(total_overs * 0.3)
    is_death = over_idx >= math.floor(total_overs * 0.75)

    def score(p):
        stat = bowl_stats_by_name.get(p.get("name", ""), {})
        overs_done = stat.get("balls", 0) / 6
        rating = p.get("bowling_rating", 0)
        value = rating * 2.2
        if overs_done > 0:
            economy = stat.get("runs", 0) / overs_done
            value += max(0, 10 - economy) * 8
        value += stat.get("wickets", 0) * 14
        if is_death:
            value += rating * 0.8
        if is_powerplay and rating >= 80:
            value += 20
        value -= (overs_done / cap) * 20
        return value

    available = [
        p for p in eligible
        if (bowl_stats_by_name.get(p.get("name", ""), {}).get("balls", 0) / 6) < cap
        and p.get("name") != prev_bowler_name
    ]
    if not available:
        available = eligible
    return max(available, key=lambda p: (score(p), p.get("bowling_rating", 0)))


def _fielder_keeper(bowling_xi):
    keeper = next(
        (p["name"] for p in bowling_xi if p.get("category") == "Wicket Keeper"),
        "the keeper",
    )
    fielders = [p["name"] for p in bowling_xi] or ["the fielder"]
    return fielders, keeper


def simulate_innings(batting_xi, bowling_xi, overs, pitch_type,
                     innings_no, batting_team, bowling_team,
                     target=None, commentary=None, feed=None,
                     fmt=None, run_factor=1.0, scenario=False, rng=None,
                     drama=None):
    """Simulate one innings and return its result dict.

    Uses the SimCricketX engine (pressure_engine, game_state_engine,
    ball_outcome, bowler_manager) for realistic ball-by-ball simulation.

    commentary: optional callable(event_key, batsman, bowler, fielder, keeper,
                runs) -> str|None used to render a line per ball.
    feed: optional list to append ball-by-ball commentary entries to.
    fmt: optional services.match_formats format dict (or None).
    run_factor: pitch run factor (kept for API compatibility; engine uses
                ground_config's pitch scoring matrix directly).
    """
    # -- Player adaptation --
    # A line-up the player saved with /sbo is already in the order they want to
    # bat in, so it is used verbatim (``order_locked`` is stamped by
    # services.batting_order_service and survives _adapt_player's dict copy).
    # Everything else — bot XIs, and users who never saved an order — still gets
    # the batting-rating sort.
    adapted = [_adapt_player(p) for p in batting_xi]
    if _bos.is_order_locked(adapted):
        batting_order = adapted
    else:
        batting_order = sorted(
            adapted,
            key=lambda p: p.get("bat_rating") or p.get("batting_rating") or p.get("rating") or 0,
            reverse=True,
        )
    bowling_adapted = [_adapt_player(p) for p in bowling_xi]

    # Ensure we always have enough bowlers: promote batters/keepers if needed
    eligible = _eligible_bowlers(bowling_adapted)
    if len(eligible) < max(3, math.ceil(overs / 4)):
        for p in bowling_adapted:
            if not p.get("will_bowl"):
                p["will_bowl"] = True
            if len(_eligible_bowlers(bowling_adapted)) >= max(3, math.ceil(overs / 4)):
                break

    # -- Engine format config --
    engine_fmt = _fmt_to_engine_fmt(fmt, overs)

    # -- ISPL street cricket (services/ispl_rules.py) --
    # The three special overs. Nobody is at the controls in a sim, so the AI
    # captain (services/ispl_ai.py) makes all four calls — and makes them
    # through ``services.cipl_picks.apply``, the same code a human tap goes
    # through in /ispl, so the two surfaces cannot drift apart. ``street`` is
    # the small slice of match state those shared helpers read; it is built per
    # innings, which is also the reset the rulebook wants (§59: one 50-50, one
    # batting power-play and the tape-ball quota per innings).
    _ispl = ispl_rules.is_ispl(fmt)
    street = None
    if _ispl:
        # ISPL has its own ball model (services/ispl_engine.py), so the T20
        # drama overlay has nothing to shape.
        drama = None
        from services import cipl_picks as _ispl_picks
        from services import ispl_ai as _ispl_ai
        # The tennis-ball rating layer, on the adapted copies the sim works
        # with — the caller's XIs and the printed card ratings are untouched.
        ispl_rules.apply_street_ratings(batting_order)
        ispl_rules.apply_street_ratings(bowling_adapted)
        for _i, _p in enumerate(bowling_adapted):
            # The shared helpers address a bowler by roster id. A sim XI built
            # from an auto-roster may carry none, so give it a stable one.
            if _p.get("roster_id") is None:
                _p["roster_id"] = 900000 + _i
        # The AI's own stream, so its choices never shift the ball outcomes.
        # None on the legacy path: it then draws from the global module.
        _street_rng = (rng.derive("ispl", innings_no)
                       if hasattr(rng, "derive") else random)
        street = {"ispl": True, "overs": overs, "current_over": 1,
                  "bowl_xi": bowling_adapted, "bowl_stats": {},
                  "current_bowler": None, "total_wickets": 0,
                  "tape_overs": [], "fifty50": None, "batting_pp": None,
                  "tape_declined": [], "batting_pp_declined": []}

    # -- BowlerManager for quota + consecutive enforcement --
    bowler_mgr = BowlerManager(bowling_adapted, engine_fmt)

    # -- PressureEngine for psychological pressure --
    pressure_eng = PressureEngine(format_config=engine_fmt)

    # -- Misc state --
    fielders, keeper = _fielder_keeper(bowling_adapted)
    bat_stats = {id(p): _new_bat_stat() for p in batting_order}
    bowl_stats_by_name = {}   # name → _new_bowl_stat()
    bowl_stats_by_id = {}     # id(p) → same dict (for legacy scorecard rendering)
    for p in bowling_adapted:
        d = _new_bowl_stat()
        bowl_stats_by_name[p["name"]] = d
        bowl_stats_by_id[id(p)] = d

    total_runs = 0
    total_wkts = 0
    # `byes` is tracked separately from `legbyes` in realism mode (Cricket
    # Mechanics fix 1): they are different extras and grouping them misreports
    # the scorecard. Legacy keeps the three-key dict byte-identical.
    _rlive = realism_integration.live_for(engine_fmt)
    # Per-match random source (Cricket Mechanics fix 3 — deterministic sim).
    # ``rng`` is the match's own SimRng, shared across both innings so the ball
    # loop, fielding picks, extras and wicket types all draw from one seeded,
    # reproducible stream that never collides with another concurrent match.
    # None (every legacy caller) falls back to the global ``random`` module, so
    # legacy behaviour stays byte-identical.
    _match_rng = rng if rng is not None else random
    # Balanced Drama overlay (Prompt 05). One engine drives both innings; reset
    # its per-innings state here. None when no drama preset is active.
    if drama is not None:
        drama.new_innings(innings_no)
        from services import drama_runtime as _drama_rt
    # Over-to-over variation (Feature 2 — realism layer). Only when realism is
    # actually driving the deliveries and the flag is on. Drawn from an
    # independent child of the match RNG, so it is reproducible and does not
    # shift the ball-outcome stream.
    _overvol = None
    if _rlive:
        from engine.realism import config as _rcfg_ov
        if _rcfg_ov.over_volatility_enabled():
            from engine.realism import over_volatility as _ovmod
            _ov_cfg = dict(_rcfg_ov.over_volatility_config(), enabled=True)
            _ov_rng = rng.derive("overvol") if rng is not None else None
            _overvol = _ovmod.OverVolatility(_ov_cfg, _ov_rng)
    extras = ({"wides": 0, "noballs": 0, "legbyes": 0, "byes": 0} if _rlive
              else {"wides": 0, "noballs": 0, "legbyes": 0})
    fow = []
    timeline = []
    over_summaries = []
    plan = []

    # GSME ball history
    ball_history = []
    batter_streaks = {}    # name → {"boundaries": int}

    striker_i, non_striker_i, next_i = 0, 1, 2
    free_hit = False
    chased = False
    legal_balls = 0
    last_bowler_name = None

    def _balls_to_overs(b):
        return f"{b // 6}.{b % 6}"

    def _batting_snapshot():
        active = []
        for idx in (striker_i, non_striker_i):
            if idx >= len(batting_order):
                continue
            p = batting_order[idx]
            bs = bat_stats[id(p)]
            active.append({
                "name": p["name"],
                "runs": bs["runs"],
                "balls": bs["balls"],
                "fours": bs["fours"],
                "sixes": bs["sixes"],
                "out": bs["out"],
                "striker": idx == striker_i,
            })
        return active

    def _emit(event_key, batsman, bowler_name, runs, lb):
        line = None
        if commentary:
            try:
                line = commentary(event_key, batsman, bowler_name,
                                  _match_rng.choice(fielders), keeper, runs)
            except Exception:
                line = None
        if feed is not None:
            feed.append({
                "innings": innings_no,
                "over": _balls_to_overs(lb),
                "score": f"{total_runs}/{total_wkts}",
                "striker": batsman,
                "bowler": bowler_name,
                "event": event_key,
                "text": line or "",
            })

    def _record_over_summary(over_no, bowler_name, over_timeline, completed_balls):
        summary = {
            "innings": innings_no,
            "over": over_no,
            "over_label": _balls_to_overs(completed_balls),
            "batting_team": batting_team,
            "bowling_team": bowling_team,
            "team_score": f"{total_runs}/{total_wkts}",
            "batsmen_score": _batting_snapshot(),
            "bowler": bowler_name,
            "over_timeline": list(over_timeline),
        }
        over_summaries.append(summary)
        if feed is not None:
            current_striker = (batting_order[striker_i]["name"]
                               if striker_i < len(batting_order) else "")
            feed.append({
                "innings": innings_no,
                "over": _balls_to_overs(completed_balls),
                "score": summary["team_score"],
                "striker": current_striker,
                "bowler": bowler_name,
                "event": "end_of_over",
                "team_score": summary["team_score"],
                "batsmen_score": summary["batsmen_score"],
                "over_timeline": summary["over_timeline"],
                "text": (f"End of over {over_no}: {batting_team} "
                         f"{summary['team_score']}"),
            })

    def _street_sync(over_no, bowler=None):
        """Refresh the slice of match state the shared ISPL helpers read."""
        street["current_over"] = over_no
        street["total_wickets"] = total_wkts
        street["total_runs"], street["target"] = total_runs, target
        street["current_bowler"] = bowler
        street["prev_bowler_rid"] = plan[-1].get("roster_id") if plan and bowler is None else None
        street["batters_balls"] = [
            bat_stats[id(batting_order[i])]["balls"]
            for i in (striker_i, non_striker_i) if i < len(batting_order)]
        street["bowl_stats"] = {
            str(p.get("roster_id")): {
                "overs_done": bowl_stats_by_name.get(p.get("name", ""), {})
                .get("balls", 0) // 6}
            for p in bowling_adapted}

    def _street_before_over(over_no):
        """The strategic timeout, and whoever has been challenged (§59b).

        Returns ``(bowler, over_index)`` for the 50-50 over still to come (or
        starting now), or None when nobody is named.
        """
        _street_sync(over_no)
        if ispl_rules.fifty50_due(street):
            chosen_over = _ispl_ai.choose_fifty50_over(street, _street_rng)
            _ispl_picks.apply(street, _ispl_picks.PICK_F50_OVER, chosen_over)
            if chosen_over:
                challenged = _ispl_ai.choose_fifty50_bowler(street, _street_rng)
                if challenged is not None:
                    _ispl_picks.apply(
                        street, _ispl_picks.PICK_F50_BOWLER, challenged)
                else:
                    # Nobody left to challenge: the forced over-8 challenge
                    # stands instead, exactly as a decline would leave it.
                    _ispl_picks.apply(street, _ispl_picks.PICK_F50_OVER, 0)
        f50 = street.get("fifty50") or {}
        rid = f50.get("bowler_rid")
        if rid is None or f50.get("resolved"):
            return None
        for p in bowling_adapted:
            if p.get("roster_id") == rid:
                return p, f50["over"] - 1
        return None

    def _street_after_bowler(over_no, bowler):
        """The tape-ball and batting-power-play calls, once the bowler is set."""
        _street_sync(over_no, bowler)
        if ispl_rules.tape_due(street):
            _ispl_picks.apply(street, _ispl_picks.PICK_TAPE_OVER,
                              _ispl_ai.choose_tape_over(street, _street_rng))
        if ispl_rules.batting_pp_due(street):
            _ispl_picks.apply(street, _ispl_picks.PICK_BATTING_PP,
                              _ispl_ai.choose_batting_pp(street, _street_rng))

    def _street_ball(over_index, bowler):
        """The over as the street engine sees it, with both AI captains' plans
        already picked. The per-ball numbers are filled in as it is bowled."""
        over_no, f50 = over_index + 1, street.get("fifty50") or {}
        idx = min(striker_i, len(batting_order) - 1)
        in_f50 = f50.get("over") == over_no and not f50.get("resolved")
        ball = ispl_engine.Ball(
            bat=float(batting_order[idx].get("batting_rating", 50.0)),
            bowl=float(bowler.get("bowling_rating", 50.0)),
            family=ispl_rules.bowling_family(bowler),
            part_timer=bowler.get("category") not in (None, "", "Bowler", "All-rounder"),
            bat_app=street.get("bat_plan", "balanced"),
            bowl_app=street.get("bowl_plan", "balanced"),
            bat_repeat=street.get("bat_repeat", 0) + 1,
            bowl_repeat=street.get("bowl_repeat", 0) + 1,
            bowled=over_index * 6, balls=overs * 6, wickets=total_wkts,
            faced=bat_stats[id(batting_order[idx])]["balls"],
            need=_runs_required() if target is not None else None, pitch=pitch_type,
            tape=over_no in street["tape_overs"], batting_pp=street.get("batting_pp") == over_no,
            f50_need=(ispl_rules.normalize_fifty50_target(f50.get("target"))
                      if in_f50 else None))
        edge = ispl_engine.team_edge(batting_order, bowling_adapted)
        plans = ispl_engine.pick_approaches(ball, _street_rng, edge)
        for side, plan in zip(("bat", "bowl"), plans):
            again = plan == street.get(f"{side}_plan")
            street[f"{side}_repeat"] = street.get(f"{side}_repeat", 0) + 1 if again else 1
            street[f"{side}_plan"] = plan
        return dataclasses.replace(
            ball, bat_app=plans[0], bowl_app=plans[1],
            bat_repeat=street["bat_repeat"], bowl_repeat=street["bowl_repeat"])

    def _runs_required():
        """Runs left in the chase, with an unfinished 50-50 over priced in."""
        f50 = (street or {}).get("fifty50") or {}
        live = (f50 and not f50.get("resolved")
                and f50.get("over") == over_idx + 1)
        return ispl_rules.chase_runs_required(
            total_runs, target, total_runs - over_runs_before if live else None,
            ispl_rules.normalize_fifty50_target(f50.get("target")))

    # -- Main simulation loop --
    for over_idx in range(overs):
        if total_wkts >= 10 or chased:
            break

        # ISPL: the strategic timeout comes before the over (§59b), and the
        # challenged bowler has to bowl the over they were challenged to, so
        # BowlerManager keeps them back until then.
        challenged = (_street_before_over(over_idx + 1)
                      if street is not None else None)

        # Select bowler via BowlerManager
        overs_remaining_in_innings = overs - over_idx
        eligible_now = bowler_mgr.get_eligible_bowlers(
            over_idx, overs_remaining_in_innings, reserved=challenged)
        if not eligible_now:
            # Fallback: use old rating-based selector
            eligible_now = [
                _select_fallback_bowler(
                    _eligible_bowlers(bowling_adapted),
                    bowl_stats_by_name,
                    over_idx, overs,
                    last_bowler_name,
                    engine_fmt.max_bowler_overs,
                )
            ]
            if not eligible_now or eligible_now[0] is None:
                break

        # Pick highest-rated eligible bowler, avoiding consecutive same bowler
        def _bowler_score(p):
            stat = bowl_stats_by_name.get(p.get("name", ""), {})
            rating = p.get("bowling_rating", 0)
            overs_done = stat.get("balls", 0) / 6
            wickets = stat.get("wickets", 0)
            is_death = engine_fmt.is_death(over_idx)
            is_pp = engine_fmt.is_powerplay(over_idx)
            v = rating * 2.0 + wickets * 12
            if overs_done > 0:
                economy = stat.get("runs", 0) / overs_done
                v += max(0, 10 - economy) * 6
            if is_death:
                v += rating * 0.5
            if is_pp and rating >= 80:
                v += 15
            return v

        bowler = max(eligible_now, key=_bowler_score)
        plan.append(bowler)
        last_bowler_name = bowler.get("name")
        bw = bowl_stats_by_name[last_bowler_name]

        if street is not None:
            _street_after_bowler(over_idx + 1, bowler)
            street_ball = _street_ball(over_idx, bowler)
        # The 50-50 is settled on the runs scored in the over, extras included
        # (§59b), which is the team total's movement — not the bowler's figures.
        over_runs_before = total_runs
        tape_this_over = (street is not None
                          and (over_idx + 1) in street["tape_overs"])

        over_bowler_runs = 0
        # Snapshotted so a tape-ball over can report the bowler's OWN wickets
        # in it: the innings wicket count includes run-outs at the other end.
        over_bowler_wkts_before = bw.get("wickets", 0)
        over_had_extra = False
        balls_this_over = 0
        over_timeline = []

        # Over-to-over variation: draw this over's zero-mean scoring tendency.
        if _overvol is not None:
            _overvol.new_over()

        # Drama: decide clutch / rare activation at the start of this over.
        if drama is not None:
            _over_ctx = _drama_rt.make_context(
                innings=innings_no, runs=total_runs, wickets=total_wkts,
                target=target, innings_balls=overs * 6, balls_bowled=legal_balls,
                wicket_limit=10)
            drama.on_over_start(_over_ctx)

        while balls_this_over < 6:
            if total_wkts >= 10 or chased:
                break

            striker = batting_order[striker_i]
            bs = bat_stats[id(striker)]
            striker_name = striker["name"]
            batting_position = striker_i + 1
            _striker_runs_before = bs["runs"]
            _runs_before_ball = total_runs

            # Build match_state for pressure engine
            balls_left = overs * 6 - legal_balls
            required_rr = 0.0
            if target is not None and balls_left > 0:
                needed = _runs_required()
                required_rr = needed / balls_left * 6.0
            match_state = {
                "innings": innings_no,
                "current_over": over_idx,
                "score": total_runs,
                "wickets": total_wkts,
                "required_run_rate": required_rr,
                "overs_remaining": overs_remaining_in_innings,
            }

            # Pressure score (0-100 scale) from unified risk factor
            risk_factor = pressure_eng.calculate_unified_risk_factor(match_state)
            pressure_score = min(100.0, max(0.0, (risk_factor - 1.0) * 50.0))
            pressure_effects = pressure_eng.get_pressure_effects(
                pressure_score,
                striker.get("batting_rating", 50),
                bowler.get("bowling_rating", 50),
                pitch_type,
            )

            # GSME game state
            game_state = compute_game_state_vector(
                ball_history=ball_history[-BALL_HISTORY_WINDOW:],
                score=total_runs,
                current_over=over_idx,
                current_ball=balls_this_over,
                wickets=total_wkts,
                innings=innings_no,
                target=target or 0,
                pitch=pitch_type,
                format_config=engine_fmt,
            )

            # Batter form/streak
            streak = batter_streaks.get(striker_name, {"boundaries": 0})
            batter_with_form = dict(striker)

            # Bowler effectiveness with fatigue
            fatigue = bowler_mgr.get_fatigue_mult(bowler)
            bowler_effective = dict(bowler)
            bowler_effective["bowling_rating"] = bowler.get("bowling_rating", 40) * fatigue

            # Pitch wear. In realism mode this is MATCH-LONG, not per-innings:
            # a T20 pitch is bowled on for 40 overs, and resetting wear to zero
            # for the chase (which the old per-innings formula did) hands the
            # chasing side a fresh square and makes the two innings mechanically
            # interchangeable. engine.pitch_state.carry_wear spans innings 1
            # across 0.0-0.5 and innings 2 across 0.5-1.0, and is keyed on the
            # innings length so it is correct for any format. The legacy path
            # keeps the per-innings fraction so its behaviour is unchanged.
            # Requirement 7 of the Fairness & Simulation Fixes.
            total_balls = overs * 6
            if realism_integration.live_for(engine_fmt):
                from engine import pitch_state as _ps
                pitch_wear = _ps.carry_wear(innings_no, legal_balls, total_balls)
            else:
                pitch_wear = min(1.0, legal_balls / max(1, total_balls))

            # Compose the Balanced Drama overlay onto the maiden-pressure hook
            # so it is the LAST weight modifier before the single sample (§12).
            # The shaped weights are captured in _drama_holder for momentum's
            # expected-runs term.
            _base_hook = maiden_pressure_hook(balls_this_over, over_bowler_runs)
            # Over-volatility is a realism-layer shape applied before the drama
            # overlay (which must stay last). Composed onto the base hook.
            if _overvol is not None:
                _bh0 = _base_hook

                def _base_hook(weights, _bh0=_bh0, _ov=_overvol):
                    w = weights
                    if _bh0 is not None:
                        try:
                            hooked = _bh0(weights)
                            if hooked:
                                w = hooked
                        except Exception:
                            w = weights
                    return _ov.apply(w)

            _drama_holder = {}
            if drama is not None:
                _edge = (striker.get("batting_rating") or striker.get("rating") or 60.0) \
                    - (bowler.get("bowling_rating") or 60.0)
                _dctx = _drama_rt.make_context(
                    innings=innings_no, runs=total_runs, wickets=total_wkts,
                    target=target, innings_balls=overs * 6,
                    balls_bowled=legal_balls, wicket_limit=10,
                    edge=_edge / 17.0, free_hit=free_hit)
                _ball_hook = _drama_rt.compose_hook(
                    _base_hook, drama, _dctx, _drama_holder)
            else:
                _dctx = None
                _ball_hook = _base_hook

            oc = ispl_engine.bowl(
                dataclasses.replace(
                    street_ball, bat=float(striker.get("batting_rating", 50.0)),
                    bowled=legal_balls, wickets=total_wkts, faced=bs["balls"],
                    need=needed if target is not None and balls_left > 0 else None,
                    f50_need=(street_ball.f50_need - (total_runs - over_runs_before)
                              if street_ball.f50_need is not None else None),
                    f50_left=max(1, 6 - balls_this_over), free_hit=bool(free_hit),
                    heat=ispl_engine.heat(
                        street.get("last_over_runs", 0) + total_runs - over_runs_before,
                        (6 if over_idx else 0) + balls_this_over)),
                rng, bowling_type=bowler.get("bowling_type", ""),
            ) if _ispl else _normalize_outcome(calculate_outcome(
                batter=batter_with_form,
                bowler=bowler_effective,
                pitch=pitch_type,
                streak=streak,
                over_number=over_idx,
                batter_runs=bs["runs"],
                innings=innings_no,
                pressure_effects=pressure_effects,
                allow_extras=True,
                free_hit=free_hit,
                balls_faced=bs["balls"],
                game_state=game_state,
                pitch_wear=pitch_wear,
                batting_position=batting_position,
                format_config=engine_fmt,
                weight_hook=_ball_hook,
                # The scoreboard, for the Realism Engine's wickets-lost and
                # chase-situation baselines. Ignored when realism is off.
                match_context={
                    "runs": total_runs,
                    "wickets": total_wkts,
                    "balls_bowled": legal_balls,
                    "target": int(target) if target else None,
                    "innings_balls": overs * 6,
                },
                rng=rng,
            ))

            otype = oc.get("type")        # "run" | "wicket" | "extra"
            runs = oc.get("runs", 0)
            is_extra = oc.get("is_extra", False)
            extra_type = oc.get("extra_type", "")
            batter_out = oc.get("batter_out", False)
            wicket_type = oc.get("wicket_type")

            # -- Extra deliveries (Wide, No Ball) are not legal balls --
            if is_extra and extra_type in ("Wide", "No Ball"):
                total_runs += 1 + runs
                bw["runs"] += 1 + runs
                over_bowler_runs += 1 + runs
                over_had_extra = True

                if extra_type == "Wide":
                    # All runs from a wide are wide extras, including completed runs.
                    extras["wides"] += 1 + runs
                    if runs % 2:
                        striker_i, non_striker_i = non_striker_i, striker_i
                    mark = extra_marker("Wide", 1 + runs)
                    timeline.append(mark)
                    over_timeline.append(mark)
                    _emit("wide", striker_name, last_bowler_name, 1 + runs, legal_balls)
                else:  # No Ball
                    extras["noballs"] += 1
                    # A faced no-ball is a ball faced by the batter (it counts
                    # towards their balls, just never towards the over's legal
                    # deliveries), consistent with /cipl and /wpm.
                    bs["balls"] += 1
                    if runs:
                        bs["runs"] += runs
                        if runs == 4:
                            bs["fours"] += 1
                        elif runs == 6:
                            bs["sixes"] += 1
                    mark = extra_marker("No Ball", 1 + runs)
                    timeline.append(mark)
                    over_timeline.append(mark)
                    _emit("no_ball", striker_name, last_bowler_name, runs, legal_balls)
                    free_hit = True
                    if runs % 2 == 1:
                        striker_i, non_striker_i = non_striker_i, striker_i

                ball_history.append(make_ball_event(oc))
                if target is not None and _runs_required() == 0:
                    chased = True
                continue  # not a legal ball

            # -- Legal ball --
            free_hit = False
            balls_this_over += 1
            legal_balls += 1
            bw["balls"] += 1
            bs["balls"] += 1

            if is_extra and extra_type in ("Byes", "LegByes", "LegBye", "Leg Byes"):
                # Byes and leg byes: runs to the team, not the bowler, not the
                # batter. They are different extras, so realism mode books a
                # genuine bye under "byes" and a leg bye under "legbyes";
                # legacy groups both under legbyes as before.
                total_runs += runs
                _is_bye = _rlive and extra_type in ("Byes",)
                extras["byes" if _is_bye else "legbyes"] += runs
                over_had_extra = True
                timeline.append("B" if _is_bye else "LB")
                over_timeline.append("B" if _is_bye else "LB")
                _emit("extras", striker_name, last_bowler_name, runs, legal_balls)
                if runs % 2 == 1:
                    striker_i, non_striker_i = non_striker_i, striker_i

            elif otype == "wicket" or batter_out:
                wtype = wicket_type or "Caught"
                bat_runs = runs  # any completed runs on a run-out
                if bat_runs:
                    total_runs += bat_runs
                    bs["runs"] += bat_runs
                    over_bowler_runs += bat_runs
                    bw["runs"] += bat_runs
                total_wkts += 1
                bs["out"] = True
                bs["how"] = wtype
                bs["bowler"] = last_bowler_name
                if wtype != "Run Out":
                    bw["wickets"] += 1
                timeline.append("W")
                over_timeline.append("W")
                fow.append((total_runs, total_wkts, striker_name,
                            _balls_to_overs(legal_balls)))
                event_key = _WICKET_EVENT.get(wtype, "wicket_caught_fielder")
                _emit(event_key, striker_name, last_bowler_name, 0, legal_balls)
                batter_streaks.pop(striker_name, None)
                if next_i < len(batting_order):
                    striker_i = next_i
                    next_i += 1
                else:
                    total_wkts = 10

            else:  # run outcome
                total_runs += runs
                bs["runs"] += runs
                over_bowler_runs += runs
                bw["runs"] += runs
                if runs == 4:
                    bs["fours"] += 1
                    cur = batter_streaks.get(striker_name, {"boundaries": 0})
                    batter_streaks[striker_name] = {"boundaries": cur["boundaries"] + 1}
                elif runs == 6:
                    bs["sixes"] += 1
                    cur = batter_streaks.get(striker_name, {"boundaries": 0})
                    batter_streaks[striker_name] = {"boundaries": cur["boundaries"] + 1}
                elif runs == ispl_rules.NINE_RUNS:
                    # Nine street runs: a boundary of its own, never a six.
                    bs["nines"] += 1
                    cur = batter_streaks.get(striker_name, {"boundaries": 0})
                    batter_streaks[striker_name] = {"boundaries": cur["boundaries"] + 1}
                else:
                    batter_streaks[striker_name] = {"boundaries": 0}
                timeline.append(str(runs))
                over_timeline.append(str(runs))
                _emit(_RUNS_TO_EVENT.get(runs, "general"),
                      striker_name, last_bowler_name, runs, legal_balls)
                # A nine is an odd number but nobody ran it — the ball went into
                # the crowd, so the batters stay where they are.
                if runs % 2 == 1 and runs != ispl_rules.NINE_RUNS:
                    striker_i, non_striker_i = non_striker_i, striker_i

            ball_history.append(make_ball_event(oc))
            if len(ball_history) > BALL_HISTORY_WINDOW:
                ball_history = ball_history[-BALL_HISTORY_WINDOW:]

            # Drama: update momentum + detect highlights from the realised
            # legal delivery (after the ball, never altering it — §8).
            if drama is not None:
                _dkey, _is_wkt, _is_bwkt = _drama_rt.outcome_key(
                    otype, runs, is_extra, wicket_type)
                drama.get_tension(_dctx)
                drama.after_delivery(_dctx, {
                    "key": _dkey,
                    "runs": total_runs - _runs_before_ball,
                    "is_wicket": _is_wkt,
                    "legal": True,
                    "is_bowler_wicket": _is_bwkt,
                    "bowler_ref": last_bowler_name,
                    "team_ref": batting_team,
                    "striker_ref": striker_name,
                    "striker_runs_before": _striker_runs_before,
                    "striker_runs_after": bs["runs"],
                    "legal_ball_index": legal_balls - 1,
                }, _drama_holder.get("pre"))

            if target is not None and _runs_required() == 0:
                chased = True

        # End of over
        if balls_this_over >= 6 or total_wkts >= 10 or chased:
            # ISPL: settle the 50-50 before the card is written, so the over
            # summary shows the adjusted score (§59b). An over cut short by the
            # last wicket or the winning run is settled too: getting out of the
            # over early must not get a side out of the swing.
            if street is not None:
                street["last_over_runs"] = total_runs - over_runs_before
                _f50 = street.get("fifty50") or {}
                if (_f50 and not _f50.get("resolved")
                        and _f50.get("over") == over_idx + 1):
                    _f50_target = ispl_rules.normalize_fifty50_target(
                        _f50.get("target", ispl_rules.FIFTY50_MIN_TARGET))
                    _f50_over_runs = total_runs - over_runs_before
                    _adj = ispl_rules.fifty50_adjustment(
                        _f50_over_runs, _f50_target)
                    # The swing is team extras: no batter's and no bowler's
                    # figures move, and the total cannot go below zero.
                    _applied = max(0, total_runs + _adj) - total_runs
                    total_runs += _applied
                    if _applied:
                        extras["fifty50"] = extras.get("fifty50", 0) + _applied
                    _f50.update({
                        "resolved": True, "over_runs": _f50_over_runs,
                        "target": _f50_target, "adjustment": _applied,
                        "met": ispl_rules.fifty50_target_met(
                            _f50_over_runs, _f50_target)})
                    street["fifty50"] = _f50
                    # Credit whoever actually bowled it — on a forced over 8
                    # the batting captain never named anybody.
                    bw["fifty50_bowled"] = bw.get("fifty50_bowled", 0) + 1
                    if not _f50["met"]:
                        bw["fifty50_defended"] = bw.get("fifty50_defended", 0) + 1
                    if target is not None and total_runs >= target:
                        chased = True
        if balls_this_over >= 6:
            if over_bowler_runs == 0 and not over_had_extra:
                bw["maidens"] += 1
            bowler_mgr.record_over_completion(bowler, over_bowler_runs)
            if tape_this_over:
                bw["tape_overs"] = bw.get("tape_overs", 0) + 1
                bw["tape_runs"] = bw.get("tape_runs", 0) + over_bowler_runs
                bw["tape_wickets"] = bw.get("tape_wickets", 0) + (
                    bw.get("wickets", 0) - over_bowler_wkts_before)
            _record_over_summary(over_idx + 1, last_bowler_name, over_timeline, legal_balls)
            striker_i, non_striker_i = non_striker_i, striker_i
            if drama is not None:
                _oc_ctx = _drama_rt.make_context(
                    innings=innings_no, runs=total_runs, wickets=total_wkts,
                    target=target, innings_balls=overs * 6,
                    balls_bowled=legal_balls, wicket_limit=10)
                drama.on_over_complete(_oc_ctx, over_idx)

    opening_bowler_name = plan[0]["name"] if plan else ""
    opening_striker_name = batting_order[0]["name"] if batting_order else ""
    opening_non_striker_name = batting_order[1]["name"] if len(batting_order) > 1 else ""

    # Build bowl_stats keyed by player id for backward-compatible scorecard rendering
    final_bowl_stats = {}
    for p in bowling_adapted:
        final_bowl_stats[id(p)] = bowl_stats_by_id[id(p)]

    return {
        "innings": innings_no,
        "batting_team": batting_team,
        "bowling_team": bowling_team,
        # ISPL only: what the special overs did this innings (absent otherwise).
        **({"street": {"fifty50": street.get("fifty50"),
                       "tape_overs": list(street.get("tape_overs") or []),
                       "batting_pp": street.get("batting_pp")}}
           if street is not None else {}),
        "openers": [n for n in (opening_striker_name, opening_non_striker_name) if n],
        "opening_striker": opening_striker_name,
        "opening_bowler": opening_bowler_name,
        "innings_intro": [
            f"INNINGS {innings_no}",
            f"Batting {batting_team}",
            f"Bowling {bowling_team}",
            (f"{opening_striker_name} and {opening_non_striker_name} will open "
             f"the batting for {batting_team}. {opening_striker_name} is on strike."
             if opening_striker_name and opening_non_striker_name else ""),
            (f"{opening_bowler_name} will bowl the opening over for {bowling_team}"
             if opening_bowler_name else ""),
        ],
        "runs": total_runs,
        "wickets": total_wkts,
        "overs": _balls_to_overs(legal_balls),
        "balls": legal_balls,
        "extras": extras,
        "extras_total": (extras["wides"] + extras["noballs"] + extras["legbyes"]
                         + extras.get("byes", 0) + extras.get("fifty50", 0)),
        "fow": fow,
        "timeline": timeline,
        "over_summaries": over_summaries,
        "order": batting_order,
        "bat_stats": {id(p): bat_stats[id(p)] for p in batting_order},
        "bowl_plan": plan,
        "bowl_stats": final_bowl_stats,
        "_order_objs": batting_order,
        # Drama presentation metadata for this innings (empty when no overlay).
        "drama": ({"final_tension": drama.state.get("last_tension", 0),
                   "highlights": drama.get_highlights()}
                  if drama is not None else None),
    }


def simulate_match(home_xi, away_xi, overs, pitch_type,
                   home_name, away_name, toss_winner=None,
                   toss_decision=None, commentary=None, fmt=None, scenario=True,
                   seed=None):
    """Simulate a full two-innings match using the SimCricketX engine.

    home_xi / away_xi: lists of player dicts with keys: name, rating,
        bat_rating, bowl_rating, category, bowl_style, bowl_hand, bat_hand.
    fmt: optional services.match_formats format dict.
         If omitted, a format is derived from ``overs``.
    Returns a dict with both innings, the result, and a commentary feed.
    """
    from services.ground_conditions import get_pitch_meta

    pitch_meta = get_pitch_meta(pitch_type)
    run_factor = pitch_meta.get("run_factor", 1.0)

    # Deterministic simulation (Cricket Mechanics & Reliability, fix 3).
    # When realism is enabled the whole match — toss, both innings' ball loops,
    # fielding, extras and wicket types — runs off one SimRng seeded from
    # ``seed`` (a fresh system seed when None). Everything stays on this single
    # stream, so the same seed replays the match identically and two concurrent
    # matches never perturb each other through the global ``random`` state.
    # Legacy (flag off) keeps match_rng=None and the global module, byte-for-byte.
    from engine.realism import config as _rcfg
    from engine.sim.rng import SimRng, ENGINE_VERSION
    _realism_on = _rcfg.realism_enabled()
    match_rng = SimRng(seed) if _realism_on else None
    match_seed = match_rng.seed if match_rng is not None else None

    # Balanced Drama overlay (Codex Prompt 05). The preset is resolved ONCE at
    # match creation and recorded in the result, so flipping a global setting
    # cannot alter an ongoing match. The engine draws from an independent child
    # of the match RNG, so turning drama on or off never shifts the ball-outcome
    # stream (§20 — deterministic child streams). None when the active preset's
    # overlay is inactive (REALISTIC / disabled), leaving the path untouched.
    from services import drama_runtime
    _drama_preset = drama_runtime.resolve_preset()
    _drama_rng = match_rng.derive("drama") if match_rng is not None else SimRng(seed)
    drama_eng = drama_runtime.make_engine(
        _drama_preset, rng=_drama_rng, match_id="sim-%s" % (match_seed or 0))

    teams_by_name = {home_name: home_xi, away_name: away_xi}
    if toss_winner not in teams_by_name:
        # An unspecified toss is a coin spin, not a home-ground gift. The old
        # default handed the toss — and with it first or second innings on the
        # pitch's ideal_toss — to the home side every single time, a free and
        # permanent structural edge to whichever team happened to be named
        # first. Decide it from the match RNG instead, which is seeded by the
        # caller, so a seeded /sim stays reproducible while being fair.
        # Requirement 4 of the Fairness & Simulation Fixes.
        #
        # Gated on the realism flag so legacy mode is byte-identical by
        # default (the prompt wants every correction behind the flag with the
        # original engine as an immediate rollback). Rolls one RNG draw, so a
        # seeded realism /sim stays reproducible.
        if match_rng is not None:
            toss_winner = match_rng.choice([home_name, away_name])
        else:
            toss_winner = home_name

    if toss_decision is None:
        normalized_decision = str(pitch_meta.get("ideal_toss", "bat")).strip().lower()
    else:
        normalized_decision = str(toss_decision).strip().lower()
    if normalized_decision not in ("bat", "bowl"):
        normalized_decision = "bat"

    toss_winner_is_away = toss_winner == away_name
    toss_loser_name = home_name if toss_winner_is_away else away_name

    if normalized_decision == "bat":
        first_name = toss_winner
        second_name = toss_loser_name
    else:
        first_name = toss_loser_name
        second_name = toss_winner

    first_bat, first_bowl = teams_by_name[first_name], teams_by_name[second_name]

    feed = []
    inn1 = simulate_innings(first_bat, first_bowl, overs, pitch_type,
                            1, first_name, second_name,
                            target=None, commentary=commentary, feed=feed,
                            fmt=fmt, run_factor=run_factor, scenario=scenario,
                            rng=match_rng, drama=drama_eng)
    target = inn1["runs"] + 1
    inn2 = simulate_innings(first_bowl, first_bat, overs, pitch_type,
                            2, second_name, first_name,
                            target=target, commentary=commentary, feed=feed,
                            fmt=fmt, run_factor=run_factor, scenario=scenario,
                            rng=match_rng, drama=drama_eng)

    result = _compute_result(inn1, inn2, target)

    # Tie → resolve with an auto super over (reusing existing dynamics engine).
    super_over = None
    if result["margin_type"] == "tie":
        from services.match_dynamics import resolve_super_over
        so_feed = []
        # first_bat="b" — the side that batted SECOND in the match bats first in
        # the super over, as the Laws have it (and as the interactive Super Over
        # in handlers/super_over.py already did).
        from engine.super_over_confidence import from_sim
        form_a,form_b=from_sim(inn1,inn2)
        super_over = resolve_super_over(
            first_bat, first_bowl, first_name, second_name, pitch_type,
            run_factor=run_factor, commentary=commentary, feed=so_feed,
            first_bat="b",form_a=form_a,form_b=form_b)
        feed.extend(so_feed)
        if not super_over.get("shared"):
            result = {"winner": super_over["winner"], "loser": super_over["loser"],
                      "margin_type": "super_over", "margin": 0,
                      "text": f"Match tied — {super_over['text']}"}
        else:
            result = {"winner": None, "loser": None, "margin_type": "tie",
                      "margin": 0, "text": super_over["text"]}

    # Derive fmt label for output
    engine_fmt = _fmt_to_engine_fmt(fmt, overs)
    fmt_label = (fmt.get("label") if fmt and isinstance(fmt, dict) else None) or engine_fmt.name

    return {
        "overs": overs,
        "pitch": pitch_type,
        "pitch_meta": pitch_meta,
        "format": fmt_label,
        "toss": {
            "winner": toss_winner,
            "decision": normalized_decision,
            "text": f"{toss_winner} won the toss and elected to {normalized_decision.title()} first",
        },
        "innings1": inn1,
        "innings2": inn2,
        "target": target,
        "result": result,
        "super_over": super_over,
        "commentary_feed": feed,
        "potm": _player_of_the_match(inn1, inn2, result),
        # Reproducibility metadata (Cricket Mechanics fix 3): the seed and
        # engine version needed to replay this match. None in legacy mode.
        "rng_seed": match_seed,
        "engine_version": ENGINE_VERSION if _realism_on else None,
        # Balanced Drama metadata (Prompt 05): the preset this match was created
        # under, the drama engine version, and the detected highlights. The
        # preset is always recorded; the version/highlights only when the
        # overlay was active.
        "drama_preset": _drama_preset,
        "drama_engine_version": (drama_runtime.DRAMA_VERSION
                                 if drama_eng is not None else None),
        "drama_highlights": (drama_eng.get_highlights()
                             if drama_eng is not None else []),
    }


# ---------------------------------------------------------------------------
# Scorecard rendering helpers (unchanged API, kept for the handler layer)
# ---------------------------------------------------------------------------

def _esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def render_innings_card(inn):
    """Render a single innings as an HTML scorecard for Telegram.

    The full scorecard body is wrapped in a single expandable blockquote so the
    message stays collapsed in chat until the reader taps to expand it. Telegram
    does not allow nested blockquotes, so the batting/bowling tables are kept as
    plain lines inside the one outer expandable quote.
    """
    e = inn["extras"]
    # Header lines stay visible above the expandable quote.
    header = [
        f"🏏 <b>{_esc(inn['batting_team'])}</b>",
        f"<b>{inn['runs']}/{inn['wickets']}</b> ({inn['overs']} ov)",
    ]

    body = ["<b>BATTING</b>"]
    dnb = []
    for p in inn["order"]:
        bs = inn["bat_stats"][id(p)]
        if bs["balls"] == 0 and not bs["out"]:
            dnb.append(p["name"])
            continue
        sr = round(bs["runs"] / bs["balls"] * 100, 1) if bs["balls"] else 0.0
        mark = "" if bs["out"] else "*"
        dismissal = f" [{_esc(bs['how'])}]" if bs["out"] and bs["how"] else ""
        nines = f" 9s:{bs['nines']}" if bs.get("nines") else ""
        body.append(
            f"{_esc(p['name'])} {mark}{bs['runs']} ({bs['balls']}){dismissal} "
            f"4s:{bs['fours']} 6s:{bs['sixes']}{nines} SR:{sr}"
        )
    _ex_detail = ("(wd {wd}, nb {nb}, lb {lb}, b {b})".format(
                      wd=e['wides'], nb=e['noballs'], lb=e['legbyes'],
                      b=e['byes'])
                  if 'byes' in e else
                  f"(wd {e['wides']}, nb {e['noballs']}, lb {e['legbyes']})")
    # ISPL: the 50-50 swing is extras, but it is not a leg bye (§59b).
    if e.get("fifty50"):
        _ex_detail = _ex_detail[:-1] + f", 50-50 {e['fifty50']:+d})"
    body.append(f"Extras: {inn['extras_total']} " + _ex_detail)
    body.append(f"<b>TOTAL: {inn['runs']}/{inn['wickets']} ({inn['overs']} ov)</b>")
    if dnb:
        body.append(f"<i>DNB: {_esc(', '.join(dnb))}</i>")

    body.append("━━━━━━━━━━━━━━━━━━━")
    body.append("<b>BOWLING</b>")
    seen = set()
    for bp in inn["bowl_plan"]:
        if id(bp) in seen:
            continue
        seen.add(id(bp))
        bw = inn["bowl_stats"].get(id(bp), _new_bowl_stat())
        ov = f"{bw['balls'] // 6}.{bw['balls'] % 6}"
        econ = round(bw["runs"] / (bw["balls"] / 6), 2) if bw["balls"] else 0.0
        body.append(
            f"{_esc(bp['name'])} {ov}-{bw['maidens']}-{bw['runs']}-{bw['wickets']} (econ {econ})"
        )

    if inn["fow"]:
        fow = " · ".join(f"{r}/{w} ({_esc(nm)}, {ov})" for r, w, nm, ov in inn["fow"])
        body.append(f"<b>FoW:</b> {fow}")

    return "\n".join(header) + "\n<blockquote expandable>" + "\n".join(body) + "</blockquote>"


def render_result(match):
    """Render the final result / winner announcement."""
    res = match["result"]
    i1, i2 = match["innings1"], match["innings2"]
    so_line = ""
    if match.get("super_over") and match["super_over"].get("innings"):
        parts = []
        for fn, fi, sn, si in match["super_over"]["innings"]:
            parts.append(f"⚡ Super Over — {_esc(fn)}: {fi['runs']}/{fi['wickets']} · "
                         f"{_esc(sn)}: {si['runs']}/{si['wickets']}")
        so_line = "\n" + "\n".join(parts)
    return (
        "🏆 <b>MATCH RESULT</b>\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        f"{_esc(i1['batting_team'])}: <b>{i1['runs']}/{i1['wickets']}</b> ({i1['overs']})\n"
        f"{_esc(i2['batting_team'])}: <b>{i2['runs']}/{i2['wickets']}</b> ({i2['overs']})"
        f"{so_line}\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        f"🎉 <b>{_esc(res['text'])}</b>\n"
        f"🌟 Player of the Match: <b>{_esc(match['potm'])}</b>"
    )


def _top_batters(inn, limit=4):
    rows = []
    for p in inn["order"]:
        bs = inn["bat_stats"][id(p)]
        if bs["balls"] == 0 and not bs["out"]:
            continue
        rows.append({
            "name": p["name"],
            "runs": bs["runs"],
            "balls": bs["balls"],
            "fours": bs["fours"],
            "sixes": bs["sixes"],
            "out": bs["out"],
        })
    return sorted(rows, key=lambda r: (r["runs"], -r["balls"]), reverse=True)[:limit]


def _top_bowlers(inn, limit=4):
    rows = []
    seen = set()
    for bp in inn["bowl_plan"]:
        if id(bp) in seen:
            continue
        seen.add(id(bp))
        bw = inn["bowl_stats"].get(id(bp), _new_bowl_stat())
        if bw["balls"] == 0:
            continue
        rows.append({
            "name": bp["name"],
            "wickets": bw["wickets"],
            "runs": bw["runs"],
            "overs": f"{bw['balls'] // 6}.{bw['balls'] % 6}",
        })
    return sorted(rows, key=lambda r: (r["wickets"], -r["runs"]), reverse=True)[:limit]


def _potm_stats(match):
    name = match.get("potm")
    if not name:
        return None
    runs = wickets = 0
    for inn in (match["innings1"], match["innings2"]):
        for p in inn["order"]:
            if p["name"] == name:
                runs += inn["bat_stats"][id(p)]["runs"]
        seen = set()
        for bp in inn["bowl_plan"]:
            if id(bp) in seen:
                continue
            seen.add(id(bp))
            if bp["name"] == name:
                wickets += inn["bowl_stats"].get(id(bp), {}).get("wickets", 0)
    bits = []
    if runs:
        bits.append(f"{runs} runs")
    if wickets:
        bits.append(f"{wickets} wkts")
    return ", ".join(bits) or "Impact performance"


def render_match_summary_image(match, *, text_settings=None, stadium=None,
                               match_no=None, inn1_user_id=None,
                               inn2_user_id=None, potm_player_id=None):
    """Render the /sim match summary PNG bytes, or None if rendering fails.

    The user ids are optional but strongly preferred over the team names for
    branding: a ``/sim`` side can be called ``"🤖 Sim XI"``, ``"@someone"`` or
    ``"Someone's XI"``, none of which match a stored team name.
    """
    from services.match_summary_card import generate_match_summary

    i1, i2 = match["innings1"], match["innings2"]
    res = match["result"]
    winner = res.get("winner") or "Tied"
    margin = res.get("text") or "Match tied"
    top_per_team = {
        "inn1": {
            "team": i1["batting_team"],
            "batters": _top_batters(i1),
            "bowlers": _top_bowlers(i1),
        },
        "inn2": {
            "team": i2["batting_team"],
            "batters": _top_batters(i2),
            "bowlers": _top_bowlers(i2),
        },
    }
    # /sim calls the generator directly rather than through
    # scorecard_delivery, so its crests, colours and POTM portrait are resolved
    # here or not at all.
    visuals = {}
    try:
        from services import card_identity, scorecard_delivery
        session = card_identity.open_session()
        try:
            visuals = card_identity.summary_visuals(
                session,
                inn1_team=i1["batting_team"], inn2_team=i2["batting_team"],
                inn1_user_id=inn1_user_id, inn2_user_id=inn2_user_id,
                potm_player_id=potm_player_id, potm_name=match.get("potm"),
                # The award winner's collectible card goes *on* the summary
                # card now; the second photo /sim used to send is suppressed
                # while that is on, so asking for it here is what keeps the
                # card in the reply at all.
                potm_card=scorecard_delivery.potm_card_inline(),
                include_style=False)
        finally:
            session.close()
    except Exception:
        logger.exception("sim summary branding lookup failed — drawing plain")

    return generate_match_summary(
        **visuals,
        inn1_team=i1["batting_team"],
        inn1_runs=i1["runs"],
        inn1_wickets=i1["wickets"],
        inn1_overs=i1["overs"],
        inn2_team=i2["batting_team"],
        inn2_runs=i2["runs"],
        inn2_wickets=i2["wickets"],
        inn2_overs=i2["overs"],
        winner_name=winner,
        win_margin_text=margin,
        overs_total=match["overs"],
        potm_name=match.get("potm"),
        potm_stats=_potm_stats(match),
        top_per_team=top_per_team,
        stadium=stadium or match.get("pitch"),
        match_date=datetime.utcnow(),
        match_no=match_no,
        text_settings=text_settings,
        # ISPL only: the nines, the 50-50 swing and the tape-ball overs, in the
        # card's chip strip. Empty for every other format, which keeps the
        # strip — and the extra card height it brings — off those cards.
        conditions=ispl_rules.sim_street_chips(i1, i2),
        street=(ispl_rules.street_innings(ispl_rules.sim_innings_pairs(i1, i2))
                if i1.get("street") else None),
    )


def _compute_result(inn1, inn2, target):
    chasing_runs = inn2["runs"]
    chasing_wkts = inn2["wickets"]
    chasing_name = inn2["batting_team"]
    defending_name = inn1["batting_team"]
    if chasing_runs >= target:
        wkts_left = max(0, 10 - chasing_wkts)
        return {"winner": chasing_name, "loser": defending_name,
                "margin_type": "wickets", "margin": wkts_left,
                "text": f"{chasing_name} won by {wkts_left} wicket"
                        f"{'s' if wkts_left != 1 else ''}"}
    runs_short = target - 1 - chasing_runs
    if runs_short == 0:
        return {"winner": None, "loser": None, "margin_type": "tie",
                "margin": 0, "text": "Match tied"}
    return {"winner": defending_name, "loser": chasing_name,
            "margin_type": "runs", "margin": runs_short,
            "text": f"{defending_name} won by {runs_short} run"
                    f"{'s' if runs_short != 1 else ''}"}


def _player_of_the_match(inn1, inn2, result):
    """Highest impact player by runs + wickets*25 across both innings.

    POTM rule: the award goes to the highest-impact player on the winning team;
    a losing-team player is only eligible with 50+ impact. A tie (no winner)
    falls back to the overall highest impact.
    """
    # name -> {"impact": int, "team": str}. Batters belong to their innings'
    # batting team, bowlers to its bowling team.
    impact = {}

    def _bump(name, team, amount):
        entry = impact.setdefault(name, {"impact": 0, "team": team})
        entry["impact"] += amount
        if team and not entry.get("team"):
            entry["team"] = team

    for inn in (inn1, inn2):
        bat_team = inn.get("batting_team")
        bowl_team = inn.get("bowling_team")
        for p in inn["order"]:
            _bump(p["name"], bat_team, inn["bat_stats"][id(p)]["runs"])
        seen_bowlers = set()
        for bp in inn["bowl_plan"]:
            if id(bp) in seen_bowlers:
                continue
            seen_bowlers.add(id(bp))
            wkts = inn["bowl_stats"].get(id(bp), {}).get("wickets", 0)
            _bump(bp["name"], bowl_team, wkts * 25)
    if not impact:
        return None

    winner_name = (result or {}).get("winner")
    eligible = {
        name: data for name, data in impact.items()
        if (winner_name and data["team"] == winner_name)
        or (winner_name and data["impact"] >= 50)
        or not winner_name
    }
    if not eligible:
        eligible = impact
    return max(eligible.items(), key=lambda kv: kv[1]["impact"])[0]
