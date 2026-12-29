"""Tournament Dynamics — the Team Management & Captaincy System.

Implements the 12 interlocking systems (Team Morale, Team Unity, Captain Role
Bonus, Captain Performance, Captain Performance Index, Captaincy Factors, Dynamic
Team Morale, Small Team Performance Factors, Club Reputation, Fans, Tournament
Campaign Momentum, Captain Decision Review) **without** replacing the tournament
system or the match engine.

Core architectural principle
----------------------------
Every system is an **append-only fact log keyed by the originating match id** plus
a **pure ordered fold** into cached values — exactly like
``services.tournament_service.recompute_standings`` rebuilds ``points``. So:

* idempotency is a UNIQUE on (team/club, source_match_id);
* a replay or correction just deletes the fact rows and re-folds;
* restart-safety and determinism are free, because every value is a pure function
  of the recorded, immutable facts (streaks, diminishing returns and recovery are
  replayed in order, never mutated in place).

Match-power modifiers (captain role bonus + small-team factors + the captaincy
situational hook) are computed **once at match init**, frozen into the match
state, and bounded so the COMBINED effect on any one skill for any one player is
at most ``match_power.combined_cap`` (~+2 effective points). Reputation and Fans
never touch match power — they drive progression and presentation only.

The post-match ``record_*`` writers and the ``reverse_match_dynamics`` reverser
are wired into ``services.tournament_service`` (real + abstract + delete/retract
paths) in later steps; everything here is a pure, independently testable unit.
"""

from __future__ import annotations

import json
import logging
import math
from datetime import datetime

from services import double_chance
from services.tournament_dynamics_config import get_config, match_power, DEFAULTS

logger = logging.getLogger(__name__)

SNAPSHOT_VERSION = 1
# 2: team talks, good and poor runs, stage bonuses in full, reputation helps fans.
# Rows written as 1 keep folding the old way, so nobody's past figures move.
FOLD_VERSION = 2


# ════════════════════════════════════════════════════════════════════════
# Feature flags
# ════════════════════════════════════════════════════════════════════════

def is_enabled(session, tournament_id) -> bool:
    """True only when BOTH the global master switch and the tournament's own
    ``dynamics_enabled`` opt-in are on. Ships dark; existing tournaments are
    untouched until an admin turns it on."""
    cfg = get_config(session)
    if not cfg.get("enabled"):
        return False
    from models import Tournament
    tour = session.get(Tournament, int(tournament_id)) if tournament_id else None
    return bool(tour and getattr(tour, "dynamics_enabled", False))


def _sub_enabled(session, key) -> bool:
    return bool(get_config(session).get(key, True))


# ════════════════════════════════════════════════════════════════════════
# Small numeric helpers
# ════════════════════════════════════════════════════════════════════════

def _clamp(v, lo, hi):
    return lo if v < lo else hi if v > hi else v


def _diminish(value, delta, neutral, lo, hi, edge):
    """Scale ``delta`` down as ``value`` nears the edge it is pushing toward, so
    a value never slams into 0/100 and recovers naturally from the extremes.

    ``edge`` is the multiplier at the very edge (vs 1.0 at neutral)."""
    if delta == 0:
        return 0.0
    if delta > 0:
        head = (hi - value) / (hi - neutral) if value > neutral and hi > neutral else 1.0
    else:
        head = (value - lo) / (neutral - lo) if value < neutral and neutral > lo else 1.0
    head = _clamp(head, 0.0, 1.0)
    return delta * (edge + (1.0 - edge) * head)


# ════════════════════════════════════════════════════════════════════════
# Role classification (mirrors services.xi_rules.challenge_player_category but
# works off a plain category string from the engine player dict)
# ════════════════════════════════════════════════════════════════════════

def normalize_role(category) -> str:
    low = str(category or "").strip().lower().replace("-", " ")
    if low in ("wk", "keeper", "wicketkeeper", "wicket keeper",
               "wicket keeper batter", "wicket keeper batsman") or "wicket" in low:
        return "Wicket Keeper"
    if low in ("all rounder", "allrounder", "all round", "alr"):
        return "All-rounder"
    if low in ("bowler", "bowl"):
        return "Bowler"
    if low in ("batsman", "batter", "bat"):
        return "Batsman"
    return "Batsman"  # unknown roles bat by default, matching cp_to_player_dict


def _is_batting_bonus_role(role) -> bool:
    # A Batsman captain lifts the specialist batters. Keepers bat in CCM26, so
    # they count; all-rounders have their own (all-rounder-captain) case.
    return role in ("Batsman", "Wicket Keeper")


def _is_bowling_bonus_role(role) -> bool:
    return role == "Bowler"


# ════════════════════════════════════════════════════════════════════════
# Persistent club identity
# ════════════════════════════════════════════════════════════════════════

def club_key_for(kind, *, challenge_team_id=None, user_tg_id=None):
    """A soft, cross-tournament key for a club. ``None`` when neither identity is
    known (the fixture then contributes no reputation/fans)."""
    if challenge_team_id:
        return f"challenge:{int(challenge_team_id)}"
    if user_tg_id:
        return f"letsplay:{int(user_tg_id)}"
    return None


def club_key_for_tteam(tt):
    if tt is None:
        return None
    if getattr(tt, "challenge_team_id", None):
        return club_key_for("challenge", challenge_team_id=tt.challenge_team_id)
    if getattr(tt, "user_tg_id", None):
        return club_key_for("letsplay", user_tg_id=tt.user_tg_id)
    return None


def get_or_create_club(session, club_key, *, kind, challenge_team_id=None,
                       user_tg_id=None, display_name=None):
    from models import ClubProfile
    cp = session.query(ClubProfile).filter_by(club_key=club_key).first()
    if cp is None:
        cfg = get_config(session)
        rep0 = cfg["reputation"]["default"]
        cp = ClubProfile(
            club_key=club_key, kind=kind,
            challenge_team_id=challenge_team_id, user_tg_id=user_tg_id,
            display_name=display_name,
            reputation=rep0, reputation_tier=_tier_for(rep0, cfg),
            fans=cfg["fans"]["base"], fans_peak=cfg["fans"]["base"],
        )
        session.add(cp)
        session.flush()
    elif display_name and not cp.display_name:
        cp.display_name = display_name
    return cp


def _tier_for(reputation, cfg) -> str:
    tier = "Unknown"
    for threshold, label in cfg["reputation"]["tiers"]:
        if reputation >= threshold:
            tier = label
    return tier


def reputation_tier(reputation, session=None) -> str:
    return _tier_for(reputation, get_config(session))


# ════════════════════════════════════════════════════════════════════════
# Captain performance normalization (role- and format-aware, 0..100, 50 = par)
# ════════════════════════════════════════════════════════════════════════

def normalize_captain_contribution(role, ball_format, *, runs=0, balls=0,
                                   wickets=0, runs_conceded=0, balls_bowled=0,
                                   is_knockout=False, cfg=None):
    """A captain's own match contribution on a 0..100 scale where 50 is par.

    Role-fair: a Bowler is judged on wickets + economy only, a Batsman (and
    Wicket Keeper) on runs + strike rate only, an All-rounder on the blend of
    whichever halves they actually contributed. Format-aware via the reference
    points in config. Never penalizes a bowler for scoring few runs."""
    if cfg is None:
        cfg = get_config(None)
    cp = cfg["captain_perf"]
    _fmt = ball_format if cp.get(ball_format) else "T20"
    ref = cp[_fmt] if _fmt in cp else cp["T20"]
    _def_ref = DEFAULTS["captain_perf"].get(_fmt) or DEFAULTS["captain_perf"]["T20"]
    role_n = normalize_role(role)

    def _ref(key):
        # Reference points are divisors; a settings_json override of 0 (or a
        # negative/non-numeric value) would raise ZeroDivisionError or produce a
        # nonsensical score. Fall back to the format default for a non-positive
        # value — _deep_merge already blocks non-numeric overrides, but guard here
        # too so a bad config can never crash the fold.
        v = ref.get(key)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0:
            return v
        return _def_ref[key]

    def bat_score():
        if balls <= 0 and runs <= 0:
            return None
        runs_c = runs / _ref("bat_runs_ref")
        sr = (runs / balls * 100.0) if balls > 0 else 0.0
        sr_c = sr / _ref("bat_sr_ref")
        return 50.0 * (0.6 * runs_c + 0.4 * sr_c)

    def bowl_score():
        if balls_bowled <= 0:
            return None
        overs = balls_bowled / 6.0
        wkt_c = wickets / _ref("bowl_wkt_ref")
        econ = (runs_conceded / overs) if overs > 0 else _ref("bowl_econ_ref")
        econ_c = _ref("bowl_econ_ref") / max(0.5, econ)
        return 50.0 * (0.6 * wkt_c + 0.4 * econ_c)

    b, w = bat_score(), bowl_score()
    if role_n == "Bowler":
        score = w if w is not None else (b if b is not None else 50.0)
    elif role_n in ("Batsman", "Wicket Keeper"):
        score = b if b is not None else (w if w is not None else 50.0)
    else:  # All-rounder
        share = cp.get("allrounder_bat_share", 0.5)
        if b is not None and w is not None:
            score = share * b + (1.0 - share) * w
        elif b is not None:
            score = b
        elif w is not None:
            score = w
        else:
            score = 50.0
    if is_knockout:
        # A knockout performance counts for a little more either way.
        score = 50.0 + (score - 50.0) * cp.get("knockout_weight", 1.2)
    return _clamp(score, 0.0, 100.0)


# ════════════════════════════════════════════════════════════════════════
# Team result quality (for the CPI team blend and momentum)
# ════════════════════════════════════════════════════════════════════════

def _result_quality(result_type, opp_strength=0.5, own_strength=0.5):
    """0..100 quality of a team result, opponent-adjusted. 50 = par."""
    base = {"win": 72.0, "forfeit_win": 64.0, "tie": 50.0, "no_result": 50.0,
            "loss": 28.0, "forfeit_loss": 36.0}.get(result_type, 50.0)
    gap = (opp_strength or 0.5) - (own_strength or 0.5)  # + = opponent stronger
    if result_type in ("win", "forfeit_win"):
        base += 20.0 * gap          # beating a stronger side is worth more
    elif result_type in ("loss", "forfeit_loss"):
        base += 20.0 * gap          # losing to a stronger side hurts less
    return _clamp(base, 0.0, 100.0)


# ════════════════════════════════════════════════════════════════════════
# MATCH-INIT: frozen, bounded modifier snapshot
# ════════════════════════════════════════════════════════════════════════

def crowd_bonus(fans, mp):
    """Rating points the home crowd adds to every player of the home team."""
    full = mp["crowd_full_at"]
    share = _clamp(float(fans or 0) / full, 0.0, 1.0) if full > 0 else 0.0
    return mp["crowd_max"] * share


def club_fans(session, tt, cfg=None):
    """A team's fans now, or None where fans aren't counted. A league team begins
    every season with the same number; what its matches of this season did comes on top."""
    from sqlalchemy import func
    from models import ClubLedger, ClubProfile
    cfg = cfg or get_config(session)
    key = club_key_for_tteam(tt) if tt is not None else None
    if not key or not cfg.get("fans_enabled", True):
        return None
    if _seasonal(key):
        moved = (session.query(func.sum(ClubLedger.fan_delta)).filter_by(club_key=key, tournament_id=tt.tournament_id).scalar())
        return max(int(cfg["fans"]["min"]), int(cfg["fans"]["base"]) + int(moved or 0))
    row = session.query(ClubProfile).filter_by(club_key=key).first()
    return row.fans if row is not None else int(cfg["fans"]["base"])


def _seasonal(club_key):
    """A league team's fans start again every season; a Lets Play club keeps its own."""
    return club_key.startswith("challenge:")


def build_match_snapshot(session, *, tournament_id, ball_format, sides,
                         is_knockout=False, strength=None):
    """Compute the frozen match-power snapshot stored in ``state["dynamics"]``.

    ``sides`` is a list (innings order) of dicts::

        {"tournament_team_id": int, "club_key": str|None,
         "captain_roster_id": int|None, "xi": [player_dict, ...],
         "morale": int, "unity": int, "cpi": int,
         "home": bool, "fans": int|None, "talk": str|None,
         "coaches": dict|None}      # services.club_coaches.power

    ``strength`` is the tournament's ``dynamics_strength``.

    Returns a JSON-safe dict. ``enabled`` is False (and no deltas) when the global
    switch or the match-power sub-switch is off, so the caller can always apply it
    unconditionally and get a no-op."""
    cfg = get_config(session)
    mp = match_power(cfg, strength)
    active = bool(cfg.get("enabled") and cfg.get("match_power_enabled"))
    snap = {
        "version": SNAPSHOT_VERSION,
        "enabled": active,
        "cap": mp["combined_cap"],
        "ball_format": ball_format,
        "is_knockout": bool(is_knockout),
        "sides": [],
    }
    for side in sides:
        xi = side.get("xi") or []
        cap_id = side.get("captain_roster_id")
        # Resolve the captain role even when match power is off: the snapshot is
        # still frozen into state["dynamics"] so captain-performance/CPI can be
        # recorded, and the post-match scorer reads this role. Rating deltas and
        # the captaincy band remain gated on ``active``.
        cap_role = _captain_role(xi, cap_id)
        deltas = {}
        band = None
        fielding = 0.0
        if active:
            deltas = _role_bonus_deltas(xi, cap_id, cap_role, mp)
            nudge = _small_team_nudge(side.get("morale", 50), side.get("unity", 50), mp)
            if side.get("home"):
                nudge += crowd_bonus(side.get("fans"), mp)
            talk = cfg["talks"].get(side.get("talk")) or {}
            for p in xi:
                rid = p.get("roster_id")
                if rid is None:
                    continue
                d = deltas.setdefault(rid, {"bat": 0.0, "bowl": 0.0})
                d["bat"] += nudge + mp["talk"] * talk.get("bat", 0.0)
                d["bowl"] += nudge + mp["talk"] * talk.get("bowl", 0.0)
            coaches = side.get("coaches")
            if coaches:
                coach_deltas(xi, coaches, mp["coaches"], deltas)
                fielding = round(coaches.get("field", 0.0) * mp["coaches"], 2)
            band = _captaincy_band(side.get("cpi", 50), is_knockout, mp)
            if coaches and coaches.get("mental"):
                band["lean"] = _clamp(band["lean"] + coaches["mental"] * mp["coaches"], -1.0, 1.0)
            reserve = mp["captaincy_band_rating_equiv"] if band else 0.0
            deltas = cap_rating_deltas(deltas, mp["combined_cap"], reserve=reserve)
        snap["sides"].append({
            "tournament_team_id": side.get("tournament_team_id"),
            "captain_roster_id": cap_id,
            "captain_role": cap_role,
            "rating_deltas": deltas,
            "captaincy_band": band,
            "fielding": fielding,
            # On a strength without team talks a choice made before must not count.
            "talk": side.get("talk") if mp["talk"] and side.get("talk") in cfg["talks"] else None,
        })
    return snap


def prepare_match_snapshot(tournament_id, sides, *, ball_format="T20",
                           reserved_fixture_id=None, is_knockout=False):
    """Bridge for the match-init handlers: open a session, resolve each side's
    TournamentTeam + current morale/unity/cpi + player captain, and return a
    frozen, JSON-safe snapshot ready for ``apply_snapshot_to_xi`` and
    ``state["dynamics"]``. Returns None (a no-op) when the system is off.

    ``sides`` is in first-batting order; each is::

        {"challenge_team_id": int|None, "user_tg_id": int|None,
         "xi": [player_dict, ...], "captain_roster_id": int|None,
         "talk": str|None}

    Safe to run in a worker thread — it owns its session and never raises out."""
    from database import get_session
    session = get_session()
    try:
        if not is_enabled(session, tournament_id):
            return None
        from models import Tournament, TournamentMatch
        from services import club_coaches
        strength = session.get(Tournament, int(tournament_id)).dynamics_strength
        fx = session.get(TournamentMatch, int(reserved_fixture_id)) if reserved_fixture_id else None
        if fx is not None and not is_knockout:
            is_knockout = _is_knockout_stage(fx.stage)
        resolved = []
        for s in sides:
            tt = _resolve_tteam(session, tournament_id, s)
            cap_id = s.get("captain_roster_id")
            if s.get("challenge_team_id"):
                # Challenge Data is the sole franchise captain designation.
                # Never resurrect the previous match's captain if the current
                # designation was cleared, changed or left out of the XI.
                cap_id = _branding_captain(session, s["challenge_team_id"], s.get("xi") or [])
            elif cap_id is None and tt is not None and tt.captain_roster_id is not None:
                cap_id = int(tt.captain_roster_id)
            resolved.append({
                "tournament_team_id": tt.id if tt else None,
                "club_key": club_key_for_tteam(tt) if tt else None,
                "captain_roster_id": cap_id,
                "xi": s.get("xi") or [],
                "morale": tt.morale if tt else 50,
                "unity": tt.unity if tt else 50,
                "cpi": tt.cpi if tt else 50,
                "home": bool(tt and fx is not None and fx.home_team_id == tt.id),
                "fans": club_fans(session, tt),
                "talk": s.get("talk"),
                "coaches": club_coaches.for_match(session, tournament_id, tt.id) if tt else None,
            })
        return build_match_snapshot(session, tournament_id=tournament_id,
                                    ball_format=ball_format, sides=resolved,
                                    is_knockout=is_knockout, strength=strength)
    except Exception:
        logger.exception("prepare_match_snapshot failed for tournament %s", tournament_id)
        return None
    finally:
        session.close()


def _resolve_tteam(session, tournament_id, side):
    from models import TournamentTeam
    if side.get("challenge_team_id"):
        from services.tournament_service import tournament_team_for_challenge_team
        return tournament_team_for_challenge_team(
            session, tournament_id, side["challenge_team_id"])
    if side.get("user_tg_id"):
        return (session.query(TournamentTeam)
                .filter_by(tournament_id=tournament_id, user_tg_id=int(side["user_tg_id"]))
                .first())
    return None


def _branding_captain(session, challenge_team_id, xi):
    """The Challenge Data captain's roster ID, only when in the starting XI."""
    try:
        from models import ChallengeTeam
        from services.captain_broadcast_branding import designated_captain
        team = session.get(ChallengeTeam, int(challenge_team_id))
        player = designated_captain(session, team)
        return player.id if player and any(p.get("roster_id") == player.id for p in xi) else None
    except Exception:
        return None


def _captain_role(xi, captain_roster_id):
    if captain_roster_id is None:
        return None
    for p in xi:
        if p.get("roster_id") == captain_roster_id:
            return normalize_role(p.get("category"))
    return None


def _role_bonus_deltas(xi, captain_roster_id, cap_role, mp):
    """The fixed Captain Role Bonus (Section 4). Pure; returns
    ``{roster_id: {"bat": d, "bowl": d}}``. Empty when no captain in the XI."""
    out = {}
    if not cap_role or captain_roster_id is None:
        return out
    cb = mp["captain_bonus"]
    for p in xi:
        rid = p.get("roster_id")
        if rid is None:
            continue
        role = normalize_role(p.get("category"))
        bat = bowl = 0.0
        if cap_role == "All-rounder":
            bat = cb["allrounder_bat"]
            bowl = cb["allrounder_bowl"]
        elif cap_role in ("Batsman", "Wicket Keeper") and _is_batting_bonus_role(role):
            bat = cb["batsman_bat"]
        elif cap_role == "Bowler" and _is_bowling_bonus_role(role):
            bowl = cb["bowler_bowl"]
        if bat or bowl:
            out[rid] = {"bat": bat, "bowl": bowl}
    return out


def _small_team_nudge(morale, unity, mp):
    """A small rating nudge (points) from morale+unity — the Small Team
    Performance Factors expressed through effective ratings (NOT a second
    probability modifier, so no double-apply)."""
    mf = (_clamp(morale, 0, 100) - 50) / 50.0
    uf = (_clamp(unity, 0, 100) - 50) / 50.0
    raw = mp["small_team_morale_weight"] * mf + mp["small_team_unity_weight"] * uf
    return _clamp(raw, -1.0, 1.0) * mp["small_team_max"]


def coach_deltas(xi, coaches, share, deltas):
    """Add what a club's coaches are worth to each player, in place."""
    from engine.approach_modifiers import is_spin
    from services.cipl_match import approach_bowling_type
    from services.club_coaches import SAVES
    every = coaches.get("head", 0.0) - coaches.get("trouble", 0.0)
    saved = coaches.get("field", 0.0) * SAVES
    for p in xi:
        if p.get("roster_id") is None:
            continue
        d, role = deltas.setdefault(p["roster_id"], {"bat": 0.0, "bowl": 0.0}), normalize_role(p.get("category"))
        d["bat"] += share * (every + (coaches.get("bat", 0.0) if role != "Bowler" else 0.0))
        d["bowl"] += share * (every + (coaches.get("spin" if is_spin(approach_bowling_type(p)) else "pace", 0.0) + saved if role in ("Bowler", "All-rounder") else 0.0))


def _captaincy_band(cpi, is_knockout, mp):
    """The frozen situational band for the per-ball captaincy hook. The hook
    (in cipl_match) turns this + live pressure into a narrow multiplier bounded
    by ``width``. Steady lean comes from CPI (and knockout importance)."""
    cpi_f = (_clamp(cpi, 0, 100) - 50) / 50.0
    lean = mp["captaincy_cpi_weight"] * cpi_f
    if is_knockout:
        lean += mp["captaincy_knockout_weight"] * 0.25  # a steady knockout lift
    return {
        "lean": _clamp(lean, -1.0, 1.0),
        "width": mp["captaincy_band"],
        "pressure_weight": mp["captaincy_pressure_weight"],
    }


def cap_rating_deltas(deltas, cap, *, reserve=0.0):
    """SINGLE enforcement point for the combined match-power cap. Clamps each
    player's per-skill net delta so the positive side plus the reserved
    captaincy-band rating-equivalent never exceeds ``cap``."""
    avail = max(0.0, cap - max(0.0, reserve))
    out = {}
    for rid, d in deltas.items():
        out[rid] = {
            "bat": round(_clamp(float(d.get("bat", 0.0)), -cap, avail), 4),
            "bowl": round(_clamp(float(d.get("bowl", 0.0)), -cap, avail), 4),
        }
    return out


def apply_snapshot_to_xi(xi, side_snapshot):
    """Apply a frozen side snapshot to the engine XI *in place*: stamp
    ``is_captain`` and add the bounded rating deltas to ``bat_rating`` /
    ``bowl_rating``, preserving the immutable ``card_*`` printed ratings (exactly
    like services.event_studio_dressing.ratings). A no-op when disabled."""
    if not side_snapshot or not xi:
        return
    cap_id = side_snapshot.get("captain_roster_id")
    deltas = side_snapshot.get("rating_deltas") or {}
    fielding = side_snapshot.get("fielding") or 0.0
    for p in xi:
        if fielding:
            p["fielding_rating"] = min(99.0, float(p.get("fielding_rating") or p.get("rating") or 65) + fielding)
        rid = p.get("roster_id")
        if rid is not None and cap_id is not None and rid == cap_id:
            p["is_captain"] = True
        # Keys survive a JSON round-trip as strings; accept both.
        d = deltas.get(rid)
        if d is None and rid is not None:
            d = deltas.get(str(rid))
        if not d:
            continue
        for key, field in (("bat", "bat_rating"), ("bowl", "bowl_rating")):
            delta = float(d.get(key, 0.0) or 0.0)
            if not delta:
                continue
            orig = p.get(field)
            if orig is None:
                continue
            # card_* is the printed rating; keep it untouched (cp_to_player_dict
            # usually already set it, but be safe for other XI sources).
            p.setdefault("card_" + field, orig)
            p[field] = round(max(1.0, float(orig) + delta), 2)


def captaincy_multiplier(band, *, pressure=0.0):
    """Turn a frozen captaincy band into a bounded per-ball multiplier for the
    batting side. The steady lean comes from the captain's CPI (and a knockout
    lift); live match ``pressure`` (a 0..1 magnitude) AMPLIFIES it, so a composed
    captain (lean>0) holds up a little better under pressure and a poor one
    (lean<0) cracks a little more. Always within ±width of 1.0. Deterministic in
    replay (``pressure`` is derived from the seeded state). 1.0 when no band."""
    if not band:
        return 1.0
    width = float(band.get("width", 0.0))
    if width <= 0:
        return 1.0
    lean = float(band.get("lean", 0.0))
    pw = float(band.get("pressure_weight", 0.0))
    pmag = _clamp(abs(pressure), 0.0, 1.0)
    tilt = _clamp(lean * (1.0 + pw * pmag), -1.0, 1.0)
    return 1.0 + width * tilt


# ════════════════════════════════════════════════════════════════════════
# POST-MATCH: append fact rows (idempotent) + reverse (replay/correction)
# ════════════════════════════════════════════════════════════════════════

def _match_key(tm):
    """Stable idempotency key for a fixture's fact rows. Real matches key on the
    positive ``matches.id``; abstract/manual fixtures (no match id) key on the
    negative of the TournamentMatch id, so the UNIQUE constraints still bite and
    a later real replay (positive key) is a distinct set the reverser clears."""
    mid = getattr(tm, "match_id", None)
    if mid:
        return int(mid)
    return -int(tm.id)


def _event_seq(tm):
    """Monotonic-ish ordering key for the morale/unity/momentum fold: by
    scheduled position when known (round, then match), else the row id."""
    rn = getattr(tm, "round_no", None) or 0
    mn = getattr(tm, "match_no", None) or 0
    if rn or mn:
        return rn * 10000 + mn
    return int(tm.id)


def _is_knockout_stage(stage):
    return (stage or "league") not in ("league", "group")


def _margin_bucket(tm, result_type):
    if result_type in ("tie",):
        return "tie"
    if result_type in ("no_result", "forfeit_win", "forfeit_loss"):
        return "na"
    try:
        diff = abs(int(tm.inn1_runs or 0) - int(tm.inn2_runs or 0))
        tot = max(1, int(tm.inn1_runs or 0))
    except (TypeError, ValueError):
        return "comfortable"
    frac = diff / tot
    if frac >= 0.25:
        return "heavy"
    if frac <= 0.06:
        return "narrow"
    return "comfortable"


def team_strength(session, tt):
    """A 0.05..0.95 relative strength for a tournament team, frozen into the
    match facts. Blends the club's standing prestige (reputation) with its
    in-tournament win ratio, so "upset" swings are meaningful within a season."""
    if tt is None:
        return 0.5
    played = int(getattr(tt, "played", 0) or 0)
    won = int(getattr(tt, "won", 0) or 0)
    wr = (won / played) if played > 0 else 0.5
    rep = 50.0
    ck = club_key_for_tteam(tt)
    if ck:
        from models import ClubProfile
        cp = session.query(ClubProfile).filter_by(club_key=ck).first()
        if cp is not None:
            rep = cp.reputation
    return _clamp(0.4 * (rep / 100.0) + 0.6 * wr, 0.05, 0.95)


def _side_result_type(winner_team_id, result_type, team_id):
    if result_type == "no_result":
        return "no_result"
    if result_type == "tie" or winner_team_id is None:
        return "tie"
    return "win" if winner_team_id == team_id else "loss"


def record_match_dynamics_abstract(session, tm, *, simulated=False):
    """Record dynamics for a fixture settled WITHOUT ball-by-ball play (admin
    manual result or /tsim). No captain performance evidence and no XI
    continuity are available, so CPI stays neutral and the Captain Decision
    Review is marked unavailable (written by the review module in a later step).
    Idempotent; a no-op when the system is off for this tournament."""
    tid = getattr(tm, "tournament_id", None)
    if not tid or not is_enabled(session, tid):
        return
    from models import TournamentTeam
    t1 = session.get(TournamentTeam, tm.team1_id) if tm.team1_id else None
    t2 = session.get(TournamentTeam, tm.team2_id) if tm.team2_id else None
    if t1 is None or t2 is None:
        return
    sides = []
    for tt, other in ((t1, t2), (t2, t1)):
        rt = _side_result_type(tm.winner_team_id, tm.result_type, tt.id)
        sides.append({
            "tt": tt,
            "result_type": rt,
            "own_strength": team_strength(session, tt),
            "opp_strength": team_strength(session, other),
            "captain": None,                 # no evidence in an abstract result
            "xi_overlap": None,              # no XI info
            "voluntary_changes": 0,
            "captain_retained": False,
            "captain_changed": False,
            "collapse": False,
            "comeback": False,
        })
    _apply_match(session, tm, sides, simulated=simulated)


def record_match_dynamics(session, state, tm, *, simulated=False):
    """Record dynamics for a ball-by-ball CIPL result. Builds richer per-side
    facts (captain performance from the scorecard, XI continuity) from the match
    ``state`` + the recorded ``tm``. Wired into tournament_service in a later
    step. Idempotent; a no-op when the system is off."""
    tid = getattr(tm, "tournament_id", None)
    if not tid or not is_enabled(session, tid):
        return
    from models import TournamentTeam
    t1 = session.get(TournamentTeam, tm.team1_id) if tm.team1_id else None
    t2 = session.get(TournamentTeam, tm.team2_id) if tm.team2_id else None
    if t1 is None or t2 is None:
        return
    facts = _state_side_facts(session, state, tm, t1, t2)
    before = [_standing(session, side["tt"]) for side in facts]
    if _apply_match(session, tm, facts, simulated=simulated):
        # Rides back on the row, like the injury report, for the chat card.
        tm._spirit_report = [
            {"name": side["tt"].name, "before": was, "after": _standing(session, side["tt"]),
             "why": _reasons(session, side, tm) + coach_reasons(coach_moods(session, side["tt"]).get(_match_key(tm))), "talk": side.get("talk")}
            for side, was in zip(facts, before)]


def _standing(session, tt):
    return {"morale": tt.morale, "unity": tt.unity, "cpi": tt.cpi, "fans": club_fans(session, tt)}


def _reasons(session, side, tm):
    """What moved this side's morale and unity, in a few words."""
    rt = side["result_type"]
    return reasons(rt, _run(session, side["tt"], _match_key(tm)), _margin_bucket(tm, rt), side["opp_strength"] - side["own_strength"],
                   (side.get("captain") or {}).get("contribution_norm"), collapse=side.get("collapse"), comeback=side.get("comeback"),
                   captain_changed=side.get("captain_changed"), changes=side.get("voluntary_changes", 0))


def event_reasons(event, streak):
    """The same, from a saved fact row (:func:`fold_team` gives the streak)."""
    facts, unity = _loads(event.morale_input_json), _loads(event.unity_input_json)
    return reasons(event.result_type, streak, event.margin_bucket, facts.get("opp_strength", 0.5) - facts.get("own_strength", 0.5),
                   facts.get("captain_contribution"), collapse=facts.get("collapse"), comeback=facts.get("comeback"),
                   captain_changed=unity.get("captain_changed"), changes=unity.get("voluntary_changes", 0))


def coach_reasons(game):
    game = game or {}
    return [f"{name} wasn't paid" for name in game.get("unpaid", ())] + [f"{name} left" for name in game.get("left", ())]


def reasons(rt, run, margin, gap, norm, *, collapse=False, comeback=False, captain_changed=False, changes=0):
    sign = {"win": 1, "loss": -1}.get(rt, 0)
    said = [{"win": "won", "loss": "lost", "tie": "tied", "forfeit_win": "won by forfeit", "forfeit_loss": "lost by forfeit"}.get(rt, "no result")]
    if sign:
        if abs(run) >= 2:
            said[0] += f" ({abs(run)} in a row)"
        if margin == "heavy":
            said.append("big margin")
        if sign * gap > 0.08:
            said.append("beat a stronger team" if sign > 0 else "to a weaker team")
    if collapse:
        said.append("batting collapse")
    if comeback:
        said.append("great comeback")
    if norm is not None and abs(norm - 50) >= 15:
        said.append("captain led well" if norm > 50 else "captain had a bad day")
    if captain_changed:
        said.append("new captain")
    if (changes or 0) > 2:
        said.append(f"{changes} players changed")
    return said


def _run(session, tt, key):
    """Wins in a row up to this match as a positive number, losses as a negative one."""
    from models import TournamentTeamDynamicsEvent as Event
    run, rows = 0, session.query(Event.result_type).filter_by(tournament_team_id=tt.id)
    here = session.query(Event.seq, Event.id).filter_by(tournament_team_id=tt.id, source_match_id=key).first()
    if here:        # later rounds may have been played already
        rows = rows.filter((Event.seq < here.seq) | ((Event.seq == here.seq) & (Event.id <= here.id)))
    for (rt,) in (rows.order_by(Event.seq.desc(), Event.id.desc()).limit(20)):
        step = {"win": 1, "forfeit_win": 1, "loss": -1, "forfeit_loss": -1}.get(rt, 0)
        if not step or run * step < 0:
            break
        run += step
    return run


def _apply_match(session, tm, sides, *, simulated):
    """Shared writer for both record paths: append the fact rows (idempotent via
    the per-row UNIQUE), then re-fold the affected teams and clubs."""
    from models import (TournamentTeamDynamicsEvent, CaptainMatchPerformance,
                        ClubLedger)
    cfg = get_config(session)
    tid = tm.tournament_id
    key = _match_key(tm)
    seq = _event_seq(tm)
    knockout = _is_knockout_stage(tm.stage)

    # Idempotency: if we already logged this fixture, do nothing.
    if (session.query(TournamentTeamDynamicsEvent)
            .filter_by(tournament_id=tid, source_match_id=key).first()):
        return False

    affected_teams, affected_clubs = [], []
    for side in sides:
        tt = side["tt"]
        rt = side["result_type"]
        mbucket = _margin_bucket(tm, rt)
        morale_facts = {
            "opp_strength": side["opp_strength"],
            "own_strength": side["own_strength"],
            "collapse": side.get("collapse", False),
            "comeback": side.get("comeback", False),
        }
        cap = side.get("captain")
        if cap and cap.get("contribution_norm") is not None:
            morale_facts["captain_contribution"] = cap["contribution_norm"]
        if side.get("talk"):
            # The numbers, not the name: a later config change can't move the past.
            talk = cfg["talks"][side["talk"]]
            morale_facts["swing"] = talk["swing"]
        unity_facts = {
            "xi_overlap": side.get("xi_overlap"),
            "voluntary_changes": side.get("voluntary_changes", 0),
            "captain_retained": side.get("captain_retained", False),
            "captain_changed": side.get("captain_changed", False),
            "sustained": side.get("sustained", False),
            "poor_run": side.get("poor_run", False),
        }
        if side.get("talk"):
            unity_facts["talk"] = talk["unity"]
        session.add(TournamentTeamDynamicsEvent(
            tournament_id=tid, tournament_team_id=tt.id, source_match_id=key,
            seq=seq, result_type=rt, is_knockout=knockout, margin_bucket=mbucket,
            morale_input_json=json.dumps(morale_facts),
            unity_input_json=json.dumps(unity_facts),
            momentum_input_json=json.dumps({"opp_strength": side["opp_strength"],
                                            "own_strength": side["own_strength"]}),
            version=FOLD_VERSION))

        if cap:
            session.add(CaptainMatchPerformance(
                tournament_id=tid, tournament_team_id=tt.id, source_match_id=key,
                seq=seq, captain_roster_id=cap.get("roster_id"),
                captain_player_id=cap.get("player_id"), captain_name=cap.get("name"),
                role=cap.get("role"), ball_format=cap.get("ball_format"),
                is_knockout=knockout,
                runs=cap.get("runs", 0), balls=cap.get("balls", 0),
                wickets=cap.get("wickets", 0), runs_conceded=cap.get("runs_conceded", 0),
                balls_bowled=cap.get("balls_bowled", 0),
                contribution_norm=cap.get("contribution_norm", 50.0),
                evidence_available=bool(cap.get("evidence_available", True)),
                version=FOLD_VERSION))

        # Club reputation/fans ledger — eligible official results only.
        ck = club_key_for_tteam(tt)
        if ck and _club_progression_allowed(cfg, tt):
            get_or_create_club(
                session, ck,
                kind="challenge" if tt.challenge_team_id else "letsplay",
                challenge_team_id=tt.challenge_team_id, user_tg_id=tt.user_tg_id,
                display_name=tt.name)
            lfacts = {
                "result_type": rt,
                "opp_strength": side["opp_strength"],
                "own_strength": side["own_strength"],
                "stage": tm.stage,
                "rivalry": bool(tm.rivalry),
                "simulated": bool(simulated),
                "fan_eligible": (not simulated) and rt not in ("no_result",),
            }
            if tm.stage == "final" and tm.winner_team_id:
                if tm.winner_team_id == tt.id:
                    lfacts["title"] = True
                else:
                    lfacts["runner_up"] = True
            session.add(ClubLedger(
                club_key=ck, source_match_id=key, tournament_id=tid,
                reason_code="match_result", facts_json=json.dumps(lfacts),
                version=FOLD_VERSION))
            affected_clubs.append(ck)
        affected_teams.append(tt.id)

    session.flush()
    for ttid in affected_teams:
        recompute_team_dynamics(session, ttid)
    for ck in set(affected_clubs):
        recompute_club(session, ck)
    return True


def _club_progression_allowed(cfg, tt):
    if not (cfg.get("reputation_enabled", True) or cfg.get("fans_enabled", True)):
        return False
    # Lets Play (single-user) clubs are gated by their own sub-flag.
    if not tt.challenge_team_id and tt.user_tg_id:
        return bool(cfg.get("letsplay_rep_fans_enabled", True))
    return True


def _state_side_facts(session, state, tm, t1, t2):
    """Build per-side facts from a CIPL match ``state`` + recorded ``tm``:
    captain performance from the scorecard and XI continuity vs the team's
    previous fixture. Used by the real (ball-by-ball) record path."""
    sides = []
    cfg = get_config(session)
    lines = _scorecard_lines(tm)
    for tt, other in ((t1, t2), (t2, t1)):
        rt = _side_result_type(tm.winner_team_id, tm.result_type, tt.id)
        cap = _captain_perf_from_state(state, lines, tt, tm, cfg)
        cont = _xi_continuity(session, state, tt, tm)
        sides.append({
            "tt": tt,
            "result_type": rt,
            "own_strength": team_strength(session, tt),
            "opp_strength": team_strength(session, other),
            "captain": cap,
            "xi_overlap": cont.get("xi_overlap"),
            "voluntary_changes": cont.get("voluntary_changes", 0),
            "captain_retained": cont.get("captain_retained", False),
            "captain_changed": cont.get("captain_changed", False),
            "collapse": _detect_collapse(tm, tt),
            "comeback": _detect_comeback(tm, tt),
            "talk": next((s.get("talk") for s in (state.get("dynamics") or {}).get("sides") or []
                          if s.get("tournament_team_id") == tt.id and s.get("talk") in cfg["talks"]), None),
        })
    return sides


def _scorecard_lines(tm):
    try:
        return json.loads(tm.scorecard_json) if tm.scorecard_json else []
    except (ValueError, TypeError):
        return []


def _captain_from_snapshot(state, tt):
    """(captain_roster_id, captain_role) for ``tt`` from the frozen match-init
    snapshot in ``state["dynamics"]`` — the authoritative record of who actually
    captained (stamped is_captain at init). (None, None) when absent."""
    dyn = state.get("dynamics") if isinstance(state, dict) else None
    if not dyn:
        return None, None
    for side in dyn.get("sides", []) or []:
        if side.get("tournament_team_id") == tt.id:
            return side.get("captain_roster_id"), side.get("captain_role")
    return None, None


def _line_for_roster(lines, rid):
    if rid is None:
        return None
    for ln in lines or []:
        lr = ln.get("roster_id")
        if lr == rid or (lr is not None and int(lr) == int(rid)):
            return ln
    return None


def _user_for_tt_in_match(tm, tt):
    """The controlling user id for ``tt`` in ``tm`` (team1 bats first → host)."""
    if tm.team1_id == tt.id:
        return tm.host_user_id
    if tm.team2_id == tt.id:
        return tm.target_user_id
    return None


def _roster_set(lines, uid):
    """The roster ids ``uid`` fielded in a match (every selected player appears
    in the scorecard lines, batted or not)."""
    if uid is None:
        return set()
    out = set()
    for ln in lines or []:
        if ln.get("user_id") == uid and ln.get("roster_id") is not None:
            out.add(int(ln["roster_id"]))
    return out


def _captain_perf_from_state(state, lines, tt, tm, cfg):
    """Resolve the player captain's own match line from the scorecard, normalized
    role-fairly to 0..100 (50 = par). Returns None when no captain is known for
    this side (CPI then holds neutral). The captain identity is the one frozen in
    the match-init snapshot, so it is exactly who the handover audit and the
    broadcast card recorded — never re-derived from post-match ratings."""
    cap_rid, cap_role = _captain_from_snapshot(state, tt)
    if cap_rid is None:
        return None
    line = _line_for_roster(lines, cap_rid)
    ball_format = (state.get("ball_format") if isinstance(state, dict) else None) or "T20"
    knockout = _is_knockout_stage(tm.stage)
    runs = int(line.get("bat_runs", 0) or 0) if line else 0
    balls = int(line.get("bat_balls", 0) or 0) if line else 0
    wickets = int(line.get("bowl_wickets", 0) or 0) if line else 0
    runs_conceded = int(line.get("bowl_runs", 0) or 0) if line else 0
    balls_bowled = int(line.get("bowl_balls", 0) or 0) if line else 0
    if not cap_role and line:
        cap_role = line.get("role") or line.get("category")
    norm = normalize_captain_contribution(
        cap_role, ball_format, runs=runs, balls=balls, wickets=wickets,
        runs_conceded=runs_conceded, balls_bowled=balls_bowled,
        is_knockout=knockout, cfg=cfg)
    return {
        "roster_id": cap_rid,
        "player_id": (line.get("player_id") if line else None),
        "name": (line.get("name") if line else None),
        "role": normalize_role(cap_role),
        "ball_format": ball_format,
        "runs": runs, "balls": balls, "wickets": wickets,
        "runs_conceded": runs_conceded, "balls_bowled": balls_bowled,
        "contribution_norm": norm,
        "evidence_available": line is not None,
    }


def _previous_match_for_team(session, tm, tt):
    """This team's most recent completed fixture BEFORE ``tm`` (by completion
    time, id as tie-break). None for the team's first match."""
    from sqlalchemy import or_
    from models import TournamentMatch
    rows = (session.query(TournamentMatch)
            .filter(TournamentMatch.tournament_id == tm.tournament_id,
                    TournamentMatch.status == "completed",
                    TournamentMatch.id != tm.id,
                    or_(TournamentMatch.team1_id == tt.id,
                        TournamentMatch.team2_id == tt.id))
            .order_by(TournamentMatch.completed_at.desc(),
                      TournamentMatch.id.desc()).all())
    for pm in rows:
        if tm.completed_at and pm.completed_at and pm.completed_at > tm.completed_at:
            continue
        return pm
    return None


def _xi_continuity(session, state, tt, tm):
    """XI overlap vs this team's previous fixture (Team Unity). ``xi_overlap`` is
    the fraction of the previous XI retained; ``voluntary_changes`` the number
    dropped; plus captain continuity from the persisted performance rows. All
    derived from recorded scorecards, so a replay/correction re-derives it
    exactly. ``xi_overlap`` is None for a team's first match (no baseline)."""
    cur_uid = _user_for_tt_in_match(tm, tt)
    cur_set = _roster_set(_scorecard_lines(tm), cur_uid)
    if not cur_set:
        return {"xi_overlap": None}
    prev = _previous_match_for_team(session, tm, tt)
    if prev is None:
        return {"xi_overlap": None}
    prev_set = _roster_set(_scorecard_lines(prev), _user_for_tt_in_match(prev, tt))
    if not prev_set:
        return {"xi_overlap": None}
    # Leaving out an injured player is not the captain's choice.
    hurt = _injured_for(session, tm, tt)
    fit = prev_set - (hurt - cur_set)
    overlap = len(prev_set & cur_set) / len(fit) if fit else 1.0
    voluntary = len(fit - cur_set)
    from models import CaptainMatchPerformance
    prev_cap = (session.query(CaptainMatchPerformance)
                .filter_by(tournament_team_id=tt.id,
                           source_match_id=_match_key(prev)).first())
    cur_rid, _role = _captain_from_snapshot(state, tt)
    cap_retained = bool(prev_cap and cur_rid is not None
                        and prev_cap.captain_roster_id == cur_rid)
    cap_changed = bool(prev_cap and cur_rid is not None
                       and prev_cap.captain_roster_id != cur_rid
                       and prev_cap.captain_roster_id not in hurt)
    return {"xi_overlap": overlap, "voluntary_changes": voluntary,
            "captain_retained": cap_retained, "captain_changed": cap_changed}


def _injured_for(session, tm, tt):
    """Roster ids of this team that were injured when ``tm`` began."""
    from models import TournamentInjury
    from services.injury_service import _served
    return {int(row.roster_id) for row in session.query(TournamentInjury).filter_by(tournament_team_id=tt.id)
            if row.roster_id is not None and row.tournament_match_id != tm.id
            and (row.matches_remaining or tm.id in _served(row))}


def _detect_comeback(tm, tt):
    """Won the chase with three wickets or fewer left."""
    return bool(tm.team2_id == tt.id and tm.winner_team_id == tt.id
                and int(tm.inn2_wickets or 0) >= 7 and int(tm.inn2_runs or 0) > int(tm.inn1_runs or 0))


def _detect_collapse(tm, tt):
    """A true batting collapse: this side was bowled out (10 down) at a poor run
    rate. Deterministic from the recorded innings, so reversal-safe."""
    if tm.team1_id == tt.id:
        runs, wkts, balls = tm.inn1_runs, tm.inn1_wickets, tm.inn1_balls
    elif tm.team2_id == tt.id:
        runs, wkts, balls = tm.inn2_runs, tm.inn2_wickets, tm.inn2_balls
    else:
        return False
    if not balls or wkts is None or int(wkts) < 10:
        return False
    overs = balls / 6.0
    return overs > 0 and ((runs or 0) / overs) < 4.5


def reverse_match_dynamics(session, tm):
    """Delete every fact/review row this fixture produced and re-fold the
    affected teams and clubs — the exact reverse of a record, used on a replay
    (``_retract_simulated``) or a correction (``delete_tournament_match``).
    Pure-fold design makes this restore the precise pre-match state. Keyed on
    the fixture's CURRENT state, so call it BEFORE the caller clears match_id."""
    if tm is None or not getattr(tm, "tournament_id", None):
        return
    from models import (TournamentTeamDynamicsEvent, CaptainMatchPerformance,
                        CaptainDecisionReview, ClubLedger)
    tid = tm.tournament_id
    # Clear BOTH possible keys for the fixture: the abstract sentinel (−tm.id)
    # and the real match id. A /tsim fixture is recorded under −tm.id, but by
    # the time it is replayed it may already be bound to its real match_id, so
    # ``_match_key`` would miss the abstract rows. Clearing both makes the
    # reverse exact whichever key the earlier record used, and is harmless when
    # only one key has rows.
    keys = {_match_key(tm)}
    if getattr(tm, "match_id", None):
        keys.add(int(tm.match_id))
    keys.add(-int(tm.id))
    team_ids, clubs = set(), set()
    for ev in (session.query(TournamentTeamDynamicsEvent)
               .filter(TournamentTeamDynamicsEvent.tournament_id == tid,
                       TournamentTeamDynamicsEvent.source_match_id.in_(keys)).all()):
        team_ids.add(ev.tournament_team_id)
        session.delete(ev)
    for r in (session.query(CaptainMatchPerformance)
              .filter(CaptainMatchPerformance.tournament_id == tid,
                      CaptainMatchPerformance.source_match_id.in_(keys)).all()):
        team_ids.add(r.tournament_team_id)
        session.delete(r)
    for r in (session.query(CaptainDecisionReview)
              .filter(CaptainDecisionReview.tournament_id == tid,
                      CaptainDecisionReview.source_match_id.in_(keys)).all()):
        session.delete(r)
    for r in (session.query(ClubLedger)
              .filter(ClubLedger.tournament_id == tid,
                      ClubLedger.source_match_id.in_(keys)).all()):
        clubs.add(r.club_key)
        session.delete(r)
    session.flush()
    for ttid in team_ids:
        recompute_team_dynamics(session, ttid)
    for ck in clubs:
        recompute_club(session, ck)


# ════════════════════════════════════════════════════════════════════════
# FOLDS — pure functions of the recorded fact rows
# ════════════════════════════════════════════════════════════════════════

def fold_team(events, cfg, coached=None):
    """``[(event, morale, unity, streak)]``: where a team stood after each of its
    ordered fact rows. ``streak`` counts wins up and losses down. ``coached``:
    what its coaches did to morale (:func:`coach_moods`)."""
    morale = float(cfg["morale"]["default"])
    unity = float(cfg["unity"]["default"])
    streak, steps = 0, []
    for ev in events:
        facts = {**_loads(ev.morale_input_json), **(coached or {}).get(ev.source_match_id, {})}
        ufacts = _loads(ev.unity_input_json)
        rt = ev.result_type
        if rt in ("win", "forfeit_win"):
            streak = streak + 1 if streak > 0 else 1
        elif rt in ("loss", "forfeit_loss"):
            streak = streak - 1 if streak < 0 else -1
        else:
            streak = 0
        morale = _morale_step(morale, rt, ev.margin_bucket, bool(ev.is_knockout),
                              facts, streak, cfg["morale"])
        if (ev.version or 1) >= 2:
            ufacts["sustained"], ufacts["poor_run"] = streak >= 3, streak <= -3
        unity = _unity_step(unity, ufacts, cfg["unity"])
        steps.append((ev, morale, unity, streak))
    return steps


def coach_moods(session, tt):
    """``{match key: {mood, calm}}`` of a club with coaches, for :func:`fold_team`."""
    from models import TournamentMatch as F
    from services import club_coaches
    games = {i: g for i, g in club_coaches.moods(session, tt.tournament_id, tt.id).items() if g["mood"] or g["calm"] != 1}
    if not games:
        return {}
    rows = session.query(F.id, F.match_id).filter(F.id.in_(games)).all()
    # Simulated ones were recorded before they had a match of their own.
    return {key: games[r.id] for r in rows for key in (-r.id, r.match_id) if key}


def recompute_team_dynamics(session, tournament_team_id):
    """Rebuild morale / unity / campaign_momentum / cpi caches on a
    TournamentTeam from its ordered fact rows. Pure fold: correct after any
    append, replay, correction or restart."""
    from models import (TournamentTeam, TournamentTeamDynamicsEvent,
                        CaptainMatchPerformance)
    tt = session.get(TournamentTeam, int(tournament_team_id))
    if tt is None:
        return
    cfg = get_config(session)
    events = (session.query(TournamentTeamDynamicsEvent)
              .filter_by(tournament_team_id=int(tournament_team_id))
              .order_by(TournamentTeamDynamicsEvent.seq,
                        TournamentTeamDynamicsEvent.id).all())

    steps = fold_team(events, cfg, coach_moods(session, tt))
    morale, unity = steps[-1][1:3] if steps else (cfg["morale"]["default"], cfg["unity"]["default"])
    quality_by_match = {}
    for ev in events:
        facts = _loads(ev.morale_input_json)
        quality_by_match[ev.source_match_id] = _result_quality(
            ev.result_type, facts.get("opp_strength", 0.5), facts.get("own_strength", 0.5))

    tt.morale = int(round(morale))
    tt.unity = int(round(unity))
    tt.campaign_momentum = int(round(_fold_momentum(events, cfg["momentum"])))

    perf = (session.query(CaptainMatchPerformance)
            .filter_by(tournament_team_id=int(tournament_team_id))
            .order_by(CaptainMatchPerformance.seq,
                      CaptainMatchPerformance.id).all())
    tt.cpi = int(round(_fold_cpi(perf, quality_by_match, cfg["cpi"])))
    if perf:
        last = perf[-1]
        tt.captain_roster_id = last.captain_roster_id
        tt.captain_player_id = last.captain_player_id
    else:
        # No performance evidence survives (e.g. the only captain-bearing
        # fixture was reversed): clear the cache so the next launch's fallback
        # (prepare_match_snapshot) does not reuse a captain from a deleted match.
        tt.captain_roster_id = None
        tt.captain_player_id = None


def refresh_morale(session, tournament_id, always=False):
    """Fold every team's morale again after something else than a recorded match changed what
    its coaches did. ``always``: also where coaches have just been switched off."""
    from models import Tournament, TournamentTeam, TournamentTeamDynamicsEvent as Event
    from services import club_coaches
    if not always and club_coaches.draft_of(session, tournament_id) is None:
        return
    session.query(Tournament.id).filter_by(id=int(tournament_id)).with_for_update().first()     # as every result does
    cfg = get_config(session)
    for tt in session.query(TournamentTeam).filter_by(tournament_id=int(tournament_id)).order_by(TournamentTeam.id):
        events = session.query(Event).filter_by(tournament_team_id=tt.id).order_by(Event.seq, Event.id).all()
        if events:
            tt.morale = int(round(fold_team(events, cfg, coach_moods(session, tt))[-1][1]))


def _morale_step(morale, rt, margin_bucket, is_knockout, facts, streak, m):
    morale += (m["neutral"] - morale) * m["recovery_fraction"]
    sign = 1 if rt in ("win", "forfeit_win") else (-1 if rt in ("loss", "forfeit_loss") else 0)
    delta = {"win": m["win"], "loss": m["loss"], "tie": m["tie"],
             "no_result": m["no_result"], "forfeit_win": m["forfeit_win"],
             "forfeit_loss": m["forfeit_loss"]}.get(rt, 0.0)
    if sign != 0 and abs(streak) >= 2:
        delta += sign * min(m["streak_cap"], m["streak_step"] * (abs(streak) - 1))
    if margin_bucket == "heavy":
        delta += sign * m["heavy"]
    elif margin_bucket == "narrow":
        delta += sign * m["narrow"]
    if is_knockout and sign != 0:
        delta += sign * m["knockout"]
    gap = (facts.get("opp_strength", 0.5) - facts.get("own_strength", 0.5))
    if rt == "win" and gap > 0.08:
        delta += m["upset"] * min(1.0, gap * 2.0)        # beat a stronger side
    elif rt == "loss" and gap < -0.08:
        delta -= m["upset"] * min(1.0, (-gap) * 2.0)     # lost to a weaker side
    if facts.get("collapse"):
        delta += m["collapse"]
    if facts.get("comeback"):
        delta += m["comeback"]
    cc = facts.get("captain_contribution")
    if cc is not None:
        delta += m["captain_perf_weight"] * (cc - 50.0)
    delta *= facts.get("swing", 1.0)
    if sign < 0:
        delta *= facts.get("calm", 1.0)
    delta += facts.get("mood", 0.0)
    delta = _diminish(morale, delta, m["neutral"], m["min"], m["max"], m["diminishing_edge"])
    return _clamp(morale + delta, m["min"], m["max"])


def _unity_step(unity, f, u):
    unity += (u["neutral"] - unity) * u["recovery_fraction"]
    delta = u["play_together"]
    overlap = f.get("xi_overlap")
    if overlap is not None:
        delta += u["xi_continuity"] * _clamp(overlap, 0.0, 1.0)
        extra = max(0, int(f.get("voluntary_changes", 0)) - u["free_changes"])
        delta += u["change_penalty"] * extra
        if f.get("captain_changed"):
            delta += u["captain_changed"]
        elif f.get("captain_retained"):
            delta += u["captain_retained"]
    if f.get("sustained"):
        delta += u["sustained_perf"]
    if f.get("poor_run"):
        delta += u["poor_run"]
    delta += f.get("talk", 0.0)
    delta = _diminish(unity, delta, u["neutral"], u["min"], u["max"], 0.5)
    return _clamp(unity + delta, u["min"], u["max"])


def _fold_momentum(events, m):
    """Recency-weighted recent record over the last ``window`` fixtures, scaled
    to −cap..+cap. Normalized by the FULL window (not the actual count) so that
    the NUMBER of recent wins matters — a single win reads mild, four read
    strong — and a partial early window stays muted. Distinct from the engine's
    ball-by-ball Match Momentum."""
    window = int(m["window"])
    recent = events[-window:]
    if not recent:
        return 0.0
    n = len(recent)
    decay = m["recency_decay"]
    den_full = sum(decay ** age for age in range(window)) or 1.0
    num = 0.0
    for i, ev in enumerate(recent):
        age = (n - 1) - i  # 0 = latest
        w = decay ** age
        f = _loads(ev.momentum_input_json)
        base = {"win": m["win"], "loss": m["loss"], "tie": m["tie"],
                "no_result": m["no_result"], "forfeit_win": m["forfeit_win"],
                "forfeit_loss": m["forfeit_loss"]}.get(ev.result_type, 0.0)
        gap = f.get("opp_strength", 0.5) - f.get("own_strength", 0.5)
        if ev.result_type in ("win", "forfeit_win", "loss", "forfeit_loss"):
            base += m["opponent_scale"] * gap
        if ev.is_knockout:
            base *= m["knockout_scale"]
        num += w * base
    return _clamp((num / den_full) * m["scale"], -m["cap"], m["cap"])


def _fold_cpi(perf_rows, quality_by_match, c):
    rows = [r for r in perf_rows if r.evidence_available]
    if not rows:
        return c["default"]
    num = den = 0.0
    n = len(rows)
    for i, r in enumerate(rows):
        age = (n - 1) - i
        w = c["recency_decay"] ** age
        q = quality_by_match.get(r.source_match_id, 50.0)
        blended = ((1.0 - c["team_result_weight"]) * r.contribution_norm
                   + c["team_result_weight"] * q)
        num += w * blended
        den += w
    return _clamp(num / den if den else c["default"], c["min"], c["max"])


def recompute_club(session, club_key):
    """Rebuild a ClubProfile's reputation / tier / fans / peak from its whole
    ordered ledger. Pure fold (streak and decay are derived here, so a reversal
    re-derives everything); also refreshes each row's cached rep/fan deltas."""
    from models import ClubProfile, ClubLedger
    cp = session.query(ClubProfile).filter_by(club_key=club_key).first()
    if cp is None:
        return
    cfg = get_config(session)
    rcfg, fcfg = cfg["reputation"], cfg["fans"]
    rows = (session.query(ClubLedger).filter_by(club_key=club_key)
            .order_by(ClubLedger.created_at, ClubLedger.id).all())

    rep = float(rcfg["default"])
    fans_prev = int(round(_fans_from_points(0.0, fcfg)))
    peak = fans_prev
    seasons = {}        # tournament -> [fan points, wins in a row, losses in a row, fans]
    history = []
    for r in rows:
        f = _loads(r.facts_json)
        rt = f.get("result_type", "no_result")
        # Reputation: fixed, opponent-/stage-adjusted, clamped per match.
        new = (r.version or 1) >= 2
        rd = _rep_delta(rt, f, rcfg, whole_stage=new) if cfg.get("reputation_enabled", True) else 0.0
        rep_before = rep
        rep = _clamp(rep + rd, rcfg["min"], rcfg["max"])
        r.rep_delta = round(rep - rep_before, 4)
        season = seasons.setdefault(r.tournament_id if _seasonal(club_key) else None,
                                    [0.0, 0, 0, int(round(_fans_from_points(0.0, fcfg)))])
        fan_points, win_run, loss_run, fans_prev = season
        # Fans: additive points with streak/decay computed in-fold (so a reversal
        # re-derives them) → fans via a diminishing transform of cumulative points.
        if rt in ("loss", "forfeit_loss"):
            loss_run += 1
            win_run = 0
        elif rt in ("win", "forfeit_win"):
            win_run += 1
            loss_run = 0
        else:
            win_run = loss_run = 0
        pts = _fan_points(rt, f, win_run, loss_run, fcfg) if cfg.get("fans_enabled", True) else 0.0
        if new and pts > 0:
            # A respected club wins people over faster: 0.75 to 1.25 times.
            pts *= 0.75 + 0.5 * rep_before / 100.0
        fan_points += pts
        fans_now = int(round(_fans_from_points(fan_points, fcfg)))
        r.fan_delta = fans_now - fans_prev      # they add up to the season's total
        fans_prev = fans_now
        season[:] = fan_points, win_run, loss_run, fans_now
        peak = max(peak, fans_now)
        history.append({"match_id": r.source_match_id, "rep": round(rep, 1),
                        "fans": fans_now})

    cp.reputation = int(round(rep))
    cp.reputation_tier = _tier_for(rep, cfg)
    cp.fans = fans_prev
    cp.fans_peak = peak
    cp.history_json = json.dumps(history[-40:])
    cp.updated_at = datetime.utcnow()
    session.flush()         # ``club_fans`` adds the rows up in the database


_PLAYOFFS = {"qualifier1", "qualifier2", "eliminator", "semifinal", "quarterfinal", *double_chance.HOME_STAGES}


def _rep_delta(rt, f, rc, *, whole_stage=False):
    """``whole_stage``: a playoff, final or title counts in full, on top of the
    limit for one match. Older rows had everything squeezed under that limit."""
    base = {"win": rc["win"], "loss": rc["loss"], "tie": rc["tie"],
            "no_result": rc["no_result"], "forfeit_win": rc["forfeit_win"],
            "forfeit_loss": rc["forfeit_loss"]}.get(rt, 0.0)
    gap = f.get("opp_strength", 0.5) - f.get("own_strength", 0.5)
    if rt in ("win", "forfeit_win") and gap > 0.08:
        base += rc["upset_win"] * min(1.0, gap * 2.0)
    stage, extra = f.get("stage"), 0.0
    if f.get("title"):
        extra = rc["title"]
    elif f.get("runner_up"):
        extra = rc["runner_up"]
    elif stage == "final":
        extra = rc["final"]
    elif stage in _PLAYOFFS:
        extra = rc["playoff"]
    limit = rc["max_delta_per_match"]
    base = _clamp(base, -limit, limit) + extra if whole_stage else _clamp(base + extra, -limit, limit)
    if f.get("simulated"):
        base *= rc["simulated_scale"]
    return base


def _fan_points(rt, f, win_run, loss_run, fc):
    if f.get("simulated") and not fc["simulated_eligible"]:
        return 0.0
    if not f.get("fan_eligible", True):
        return 0.0
    pts = {"win": fc["win"], "loss": fc["loss"], "tie": fc["tie"],
           "no_result": fc["no_result"], "forfeit_win": fc["forfeit_win"],
           "forfeit_loss": fc["forfeit_loss"]}.get(rt, 0.0)
    if rt in ("win", "forfeit_win") and win_run >= 2:
        pts += min(fc["streak_cap"], fc["streak_bonus_pts"] * (win_run - 1))
    gap = f.get("opp_strength", 0.5) - f.get("own_strength", 0.5)
    if rt in ("win", "forfeit_win") and gap > 0.08:
        pts += fc["upset_pts"] * min(1.0, gap * 2.0)
    if rt == "win" and f.get("rivalry"):
        pts += fc["rivalry_pts"]
    if f.get("title"):
        pts += fc["title_pts"]
    elif f.get("runner_up") or f.get("stage") == "final":
        pts += fc["final_pts"]
    elif f.get("stage") in _PLAYOFFS:
        pts += fc["playoff_pts"]
    if rt in ("loss", "forfeit_loss") and loss_run >= fc["decay_after_losses"]:
        pts += fc["decay_pts"]
    return pts


def _fans_from_points(points, fc):
    """Diminishing transform of cumulative fan points → a fan total. Growth rate
    tapers as it approaches ``base + taper_ref``; negative points shrink the base,
    each one a little less than the last, and never under ``min``."""
    scale = fc["points_scale"]
    if not (isinstance(scale, (int, float)) and not isinstance(scale, bool)) or scale <= 0:
        # Defensive: a non-positive (or non-numeric) points_scale (bad config)
        # would divide by zero. Fall back to the DEFAULT scale — not an arbitrary
        # 1.0, which would avoid the crash but massively inflate fan gains —
        # so a bad override behaves like the default configuration.
        scale = DEFAULTS["fans"]["points_scale"]
    exponent = -points / scale
    taper = fc["taper_ref"]
    if taper <= 0:
        # No upward span (taper_ref == 0, or a non-positive override): the curve
        # is constant at the base regardless of points, so return it directly and
        # never evaluate the exponential — doing so avoids both a meaningless
        # computation and the math.exp overflow that would otherwise crash here.
        return max(fc["min"], fc["base"])
    room = fc["base"] - fc["min"]
    if points < 0:
        # Starts as steep as the way up. Cumulative points stay as they are, so
        # later wins still bring people back. The exponent is negative: no overflow.
        return fc["min"] + room * math.exp(points * taper / scale / room) if room > 0 else fc["min"]
    span = taper * (1.0 - math.exp(exponent))
    return max(fc["min"], fc["base"] + span)


# ════════════════════════════════════════════════════════════════════════
# JSON helper
# ════════════════════════════════════════════════════════════════════════

def _loads(blob):
    if not blob:
        return {}
    try:
        data = json.loads(blob)
        return data if isinstance(data, dict) else {}
    except (ValueError, TypeError):
        return {}
