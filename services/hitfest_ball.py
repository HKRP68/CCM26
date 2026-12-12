"""HitFest 2.0 per-ball resolver — tactical Super Over V4 mechanics.

One delivery of a HitFest round, resolved through the shared ball engine with
the Super Over V4 tactical model (priors + balance + drama + boundary layer).
Two HitFest-specific tunings versus a tournament Super Over:

  * a conditional **70%** attacking-shot boundary reference (entertainment
    first — boundaries flow when the manager picks the right shot), and
  * **minimal rating influence**: real 92+ OVR identities are preserved, but
    the ratings handed to the engine are compressed toward a neutral band so
    the better card wins only marginally more often (equal opportunity, no
    pay-to-win).

Pure: no Telegram, no database, no state mutation — safe to unit test and to
call from the engine's transition code. It mirrors the reference wrapper
``handlers.super_over._super_over_ball`` but never imports the handler; shared
helpers come from the service layer (``services.sim_match``) and the engines.
"""
from services import super_over_engine
from services.sim_match import _adapt_player, _normalize_outcome

TACTICAL_MODEL = "so-tactics-v4"
BOUNDARY_REFERENCE = 70.0        # conditional attacking-shot boundary anchor
LEGAL_BALLS = 6
WICKET_LIMIT = 2
EXTRAS_MULT = super_over_engine.EXTRAS_MULT
ENGINE_OVER = super_over_engine.ENGINE_OVER
ENGINE_TOTAL_OVERS = super_over_engine.TOTAL_OVERS

# Rating compression — identity stays real 92+, advantage stays minimal.
NEUTRAL_RATING = 85.0
COMPRESS = 0.12


def compress_rating(rating):
    """Squeeze a real OVR toward a neutral band so ratings barely tilt play."""
    try:
        r = float(rating)
    except (TypeError, ValueError):
        return NEUTRAL_RATING
    return NEUTRAL_RATING + (r - NEUTRAL_RATING) * COMPRESS


def _required_rate(target, runs, legal):
    if not target:
        return 0.0
    left = max(0, LEGAL_BALLS - legal)
    return max(0.0, (target - runs) * 6.0 / left) if left else 0.0


def resolve(batter_card, bowler_card, pitch, *, shot, variation, length,
            legal=0, runs=0, wickets=0, balls_faced=0, batter_runs=0,
            free_hit=False, target=None, delivery_repeat=1,
            history=None, striker_key=None):
    """Resolve ONE HitFest delivery and return a normalised outcome dict.

    ``history`` is the innings' committed delivery log (dicts with ``legal``,
    ``runs``, ``batter`` and, for repeat detection, the bowled variation/length)
    used to build the V4 balance pattern and drama context. ``striker_key``
    identifies the batter in that log so a new batter does not inherit a hot
    hand. The real ratings on the cards are compressed before the engine sees
    them; the displayed identities keep their true 92+ OVR.
    """
    from services.probability_engine import calculate_outcome
    from services.bowling_service import is_spinner
    from engine.super_over_balance import pattern
    from engine import super_over_drama

    history = history or []
    batter = _adapt_player(batter_card)
    bowler = _adapt_player(bowler_card)

    bat_real = batter.get("batting_rating") or batter_card.get("rating") or 50
    bowl_real = bowler.get("bowling_rating") or bowler_card.get("rating") or 40
    bat_rating = compress_rating(bat_real)
    bowl_rating = compress_rating(bowl_real)

    bowl_style = (bowler.get("bowl_style") or bowler.get("bowling_type")
                  or "Medium Pacer")

    so_pattern = pattern(history, variation, length)
    drama_context = super_over_drama.context(
        history, legal=legal, runs=runs, wickets=wickets, target=target,
        free_hit=free_hit, striker=striker_key)

    trait_ctx = {
        "over": ENGINE_OVER, "total_overs": ENGINE_TOTAL_OVERS, "innings": 1,
        "rrr": _required_rate(target, runs, legal),
        "bat_balls_faced": balls_faced, "bat_runs": batter_runs,
        "balls_left": max(0, LEGAL_BALLS - legal),
        "runs_needed": max(0, (target or 0) - runs) if target else 0,
        "bowler_balls": legal,
        "is_spin": bool(is_spinner(bowl_style)),
        "bat_rating": int(round(bat_rating)), "bowl_rating": int(round(bowl_rating)),
        "bat_hand": batter.get("batting_hand"), "bowl_hand": bowler.get("bowling_hand"),
        "striker_id": batter.get("pid"), "bowler_id": bowler.get("pid"),
        "pitch": pitch,
    }

    oc = calculate_outcome(
        bowl_style, bowler.get("bowling_hand") or "Right",
        variation, length, pitch, ENGINE_OVER, ENGINE_TOTAL_OVERS, shot,
        int(round(bat_rating)), int(round(bowl_rating)),
        striker_traits=[], bowler_traits=[], trait_ctx=trait_ctx,
        free_hit=free_hit, balls_faced=balls_faced, batter_runs=batter_runs,
        fielding_quality=bowler.get("fielding_rating"),
        bat_hand=batter.get("batting_hand") or "Right",
        delivery_repeat=delivery_repeat, extras_mult=EXTRAS_MULT,
        super_over=True, tactical_super_over=TACTICAL_MODEL,
        so_pattern=so_pattern, so_drama_context=drama_context, so_confidence=None,
        boundary_reference=BOUNDARY_REFERENCE,
        pressure=super_over_engine.chase_pressure(target, runs, legal, wickets),
    )
    oc = _normalize_outcome(oc)
    # A free hit (or no-ball) permits only a run out — never bowled/caught/LBW.
    return super_over_engine.protect_dismissal(oc, free_hit=free_hit)
