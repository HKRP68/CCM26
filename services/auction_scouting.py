"""Auction Scouting & Valuation — decision support over verified CMU records.

Phase 2 of Auction Intelligence. This is a **read-only** service that turns the
same verified records Phase 1 exposes (via :mod:`services.auction_intel`) into
scouting signals: a fair-value estimate, value / form / consistency / risk
indices, a rating-vs-performance read, a hidden-gem flag, and "who else is like
this player". It is gated by the ``scouting`` module flag
(``auction_service.intel_enabled(season, "scouting")``), the caller's job.

Design rules (the same as ``auction_intel``):

* **Reuse, don't re-derive.** Career/season/form/price numbers come from
  ``auction_intel`` (which itself reuses ``global_stats_service`` etc.). The
  rating → price anchor is ``auction_service.base_price_for``. The form score
  reuses the exact weighting and labels of ``services.form_service``. The only
  genuinely new computations are the peer baseline (rating-vs-performance),
  consistency spread, the composite risk read and similarity search — and each
  of those is built on the existing readers/queries, not a second stat store.
* **Never fabricate, never mislead on small samples.** Every metric reports its
  sample size and whether it is ``verified`` or an ``estimate``; below a minimum
  sample the composite reads degrade to "not enough data" rather than a
  confident number. A player with no record at all gets
  :data:`~services.auction_intel.NO_RECORD`.
* **Advisory only — never touches bidding.** Fair value is never fed into
  ``max_bid_now``/``validate_bid`` and is never presented as a bid instruction.
* **Fail soft.** A stats hiccup degrades to "no record"; nothing here raises
  into a live auction.
"""

from __future__ import annotations

import html
import logging
import threading
from statistics import pstdev
from time import monotonic

from services import auction_intel as AI
from services import auction_service as A
from services import global_stats_service as G
from services.form_service import form_label
from services.player_query import master_player_query

logger = logging.getLogger(__name__)

# Minimum samples before a composite read is presented as solid rather than an
# estimate. Deliberately conservative — the spec is explicit that a thin record
# must never read as a confident verdict.
MIN_INNINGS = 5          # combined batting + bowling innings for "verified"
MIN_FORM_GAMES = 3       # recorded recent matches for a form read
MIN_PEER_INNINGS = 20    # peer-group innings for a trustworthy rating baseline

# Rating windows.
PEER_BAND = 2            # ± rating for the "players like this rating" baseline
ALT_BAND = 3             # ± rating for similar-player suggestions

NOT_ENOUGH = "Not enough CMU data for a confident read yet."


# ──────────────────────────────────────────────────────────────────────
# A small TTL cache for the one re-computable lookup (the peer baseline).
# Mirrors auction_intel's bound + lock; plain dicts only.
# ──────────────────────────────────────────────────────────────────────
_CACHE_TTL = 30.0
_CACHE_MAX = 128
_cache: "dict[tuple, tuple[float, object]]" = {}
_cache_lock = threading.Lock()


def invalidate():
    """Drop cached peer baselines (and clear the façade's caches too)."""
    with _cache_lock:
        _cache.clear()
    AI.invalidate()


def _cached(key, build):
    now = monotonic()
    with _cache_lock:
        hit = _cache.get(key)
        if hit is not None and now - hit[0] < _CACHE_TTL:
            return hit[1]
    value = build()
    with _cache_lock:
        if len(_cache) >= _CACHE_MAX:
            for old in list(_cache.keys())[: _CACHE_MAX // 4]:
                _cache.pop(old, None)
        _cache[key] = (now, value)
    return value


def _e(text):
    return html.escape(str(text if text is not None else ""))


def _clamp(value, lo, hi):
    return max(lo, min(hi, value))


# ──────────────────────────────────────────────────────────────────────
# Role helpers
# ──────────────────────────────────────────────────────────────────────

def _is_bat_role(role):
    r = (role or "").lower()
    return "bowl" not in r or "all" in r or "round" in r


def _is_bowl_role(role):
    r = (role or "").lower()
    return "bowl" in r or "all" in r or "round" in r


# ──────────────────────────────────────────────────────────────────────
# Fair value — the rating anchor, blended with realized past sale prices
# ──────────────────────────────────────────────────────────────────────

def fair_value(session, season, identity):
    """An advisory fair-value estimate in lakh.

    Anchor is the season's own rating → base-price ladder
    (``auction_service.base_price_for``); when the card has sold before, that
    anchor is blended with the recency-weighted mean of its past sale prices.
    Always an **estimate**; never a bid instruction.
    """
    rating = getattr(identity, "rating", None)
    anchor = A.base_price_for(season, rating) if season is not None else None

    sold = []
    try:
        for row in AI.auction_history(session, identity.card_ids):
            price = row.get("price_lakh")
            if price:
                sold.append(int(price))
    except Exception:
        logger.debug("scouting: auction history failed", exc_info=True)

    if anchor is None and not sold:
        return {"fair_lakh": None, "low": None, "high": None,
                "basis": "none", "samples": 0, "anchor_lakh": None}

    if not sold:
        return {"fair_lakh": anchor, "low": anchor, "high": anchor,
                "basis": "rating", "samples": 0, "anchor_lakh": anchor}

    # Recency-weighted mean (auction_history is newest-season first).
    weights = [1.0, 0.7, 0.5, 0.35, 0.25, 0.2][: len(sold)]
    while len(weights) < len(sold):
        weights.append(0.15)
    wmean = sum(w * p for w, p in zip(weights, sold)) / sum(weights[: len(sold)])

    if anchor is None:
        fair = round(wmean)
    elif len(sold) >= 3:
        fair = round(0.4 * anchor + 0.6 * wmean)
    else:
        fair = round(0.6 * anchor + 0.4 * wmean)

    span = [p for p in sold] + ([anchor] if anchor is not None else [])
    return {"fair_lakh": int(fair), "low": int(min(span)), "high": int(max(span)),
            "basis": "rating+sales", "samples": len(sold), "anchor_lakh": anchor}


# ──────────────────────────────────────────────────────────────────────
# Rating vs performance — does the card beat its rating's peers?
# ──────────────────────────────────────────────────────────────────────

def _peer_baseline(session, role, rating):
    """Summed stats of same-role cards within ±PEER_BAND rating (cached)."""
    def build():
        try:
            lo, hi = rating - PEER_BAND, rating + PEER_BAND
            rows = master_player_query(
                session, {"role": role, "rating_min": lo, "rating_max": hi}).all()
            ids = [p.id for p in rows]
            if not ids:
                return None
            totals = G.aggregate_stats(session, ids)
            return {"totals": totals, "derived": G.derived(totals),
                    "cards": len(ids)}
        except Exception:
            logger.debug("scouting: peer baseline failed", exc_info=True)
            return None

    if rating is None or not role:
        return None
    return _cached(("peer", role.lower(), int(rating)), build)


def rating_vs_performance(session, identity):
    """How far the card's record sits above/below same-rating peers.

    Returns a blended percentage delta (>0 = outperforms its rating band), the
    verdict label, and whether the peer sample was large enough to trust.
    """
    role, rating = getattr(identity, "role", None), getattr(identity, "rating", None)
    out = {"has_data": False, "delta_pct": 0.0, "verdict": "—",
           "estimate": True, "peer_innings": 0}
    base = _peer_baseline(session, role, rating)
    if base is None:
        return out
    try:
        career = AI.career(session, identity.card_ids)
    except Exception:
        return out
    if not career["has_data"]:
        return out

    pt, pd = base["totals"], base["derived"]
    t, d = career["totals"], career["derived"]
    peer_innings = int((pt.get("bat_inns") or 0) + (pt.get("bowl_inns") or 0))

    parts = []
    if _is_bat_role(role) and t.get("bat_inns") and pd["bat_avg"] and pd["bat_sr"]:
        parts.append((d["bat_avg"] - pd["bat_avg"]) / pd["bat_avg"])
        parts.append((d["bat_sr"] - pd["bat_sr"]) / pd["bat_sr"])
    if _is_bowl_role(role) and t.get("bowl_inns") and pd["economy"] and pd["bowl_avg"]:
        # Lower is better for a bowler, so invert.
        parts.append((pd["economy"] - d["economy"]) / pd["economy"])
        parts.append((pd["bowl_avg"] - d["bowl_avg"]) / pd["bowl_avg"])
    if not parts:
        return out

    delta = sum(parts) / len(parts) * 100.0
    delta = _clamp(delta, -100.0, 100.0)
    if delta >= 12:
        verdict = "📈 Outperforms its rating"
    elif delta <= -12:
        verdict = "📉 Below its rating"
    else:
        verdict = "➖ In line with its rating"
    return {"has_data": True, "delta_pct": round(delta, 1), "verdict": verdict,
            "estimate": peer_innings < MIN_PEER_INNINGS, "peer_innings": peer_innings}


# ──────────────────────────────────────────────────────────────────────
# Form index — the form_service math over cross-owner recent innings
# ──────────────────────────────────────────────────────────────────────

def form_index(session, identity):
    """A -10..+10 recent-form score + label, from the card's last matches.

    Reuses the per-innings scoring and recency weights of
    ``services.form_service`` (so it reads the same as in-match form), applied
    to the cross-owner ``auction_intel.recent_form`` rows rather than one
    owner's history.
    """
    out = {"has_data": False, "score": 0, "label": "—", "games": 0}
    try:
        data = AI.recent_form(session, identity.card_ids, n=5)
    except Exception:
        return out
    games = data.get("games") or []
    if len(games) < MIN_FORM_GAMES:
        out["games"] = len(games)
        return out

    weights = [1.0, 0.85, 0.7, 0.55, 0.4][: len(games)]
    bat_score = bowl_score = bat_w = bowl_w = 0.0
    for w, g in zip(weights, games):
        if g.get("balls"):
            r = _clamp(g["runs"] / 15.0 - 3.0, -5.0, 5.0)
            bat_score += w * r
            bat_w += w
        if g.get("overs"):
            balls = max(1, int(g["overs"] * 6))
            econ = (g.get("runs_conceded", 0) / balls) * 6
            econ_dev = _clamp((7.5 - econ) / 1.5, -3.0, 3.0)
            bowl_score += w * (g.get("wickets", 0) * 2.0 + econ_dev)
            bowl_w += w

    bat_avg = bat_score / bat_w if bat_w else 0.0
    bowl_avg = bowl_score / bowl_w if bowl_w else 0.0
    role = (getattr(identity, "role", None) or "")
    if role == "Bowler":
        score = bowl_avg
    elif role in ("All-rounder",) and bat_w and bowl_w:
        score = (bat_avg + bowl_avg) / 2
    else:
        score = bat_avg if bat_w else bowl_avg
    score = int(round(_clamp(score, -10.0, 10.0)))
    return {"has_data": True, "score": score, "label": form_label(score),
            "games": len(games)}


# ──────────────────────────────────────────────────────────────────────
# Consistency — spread of the available per-innings batting scores
# ──────────────────────────────────────────────────────────────────────

def consistency(session, identity):
    """A 0–100 consistency index from the spread of innings scores.

    Uses the recent per-innings runs (and, when present, per-season batting
    averages). Lower spread ⇒ higher score. Gated on a minimum sample so a
    two-innings card never reads as "rock solid".
    """
    out = {"has_data": False, "index": None, "label": "—",
           "samples": 0, "estimate": True}
    scores = []
    try:
        for g in AI.recent_form(session, identity.card_ids, n=5).get("games", []):
            if g.get("balls"):
                scores.append(float(g["runs"]))
    except Exception:
        logger.debug("scouting: consistency form read failed", exc_info=True)
    try:
        for line in AI.seasons(session, identity.card_ids):
            if line.get("bat_inns"):
                scores.append(float(line["bat_avg"]))
    except Exception:
        logger.debug("scouting: consistency season read failed", exc_info=True)

    out["samples"] = len(scores)
    if len(scores) < MIN_INNINGS:
        return out
    mean = sum(scores) / len(scores)
    if mean <= 0:
        return out
    cv = pstdev(scores) / mean          # coefficient of variation
    index = int(round(_clamp(100.0 - cv * 60.0, 0.0, 100.0)))
    if index >= 70:
        label = "🧱 Rock-solid"
    elif index >= 50:
        label = "✅ Reliable"
    elif index >= 30:
        label = "🎲 Streaky"
    else:
        label = "⚠️ Volatile"
    return {"has_data": True, "index": index, "label": label,
            "samples": len(scores), "estimate": len(scores) < MIN_INNINGS * 2}


# ──────────────────────────────────────────────────────────────────────
# Risk & hidden-gem — composites of the reads above
# ──────────────────────────────────────────────────────────────────────

def _total_innings(career):
    t = career["totals"]
    return int((t.get("bat_inns") or 0) + (t.get("bowl_inns") or 0))


def risk(session, identity):
    """A Low/Medium/High risk read with its reasons."""
    reasons, points = [], 0
    try:
        career = AI.career(session, identity.card_ids)
    except Exception:
        career = {"has_data": False, "totals": G._empty_totals()}
    if not career["has_data"] or _total_innings(career) < MIN_INNINGS:
        points += 2
        reasons.append("limited CMU sample")
    con = consistency(session, identity)
    if con["has_data"] and con["index"] is not None and con["index"] < 40:
        points += 2
        reasons.append("volatile scores")
    fi = form_index(session, identity)
    if fi["has_data"] and fi["score"] <= -2:
        points += 1
        reasons.append("poor recent form")
    level = "🟢 Low" if points <= 1 else ("🟡 Medium" if points <= 3 else "🔴 High")
    return {"level": level, "points": points, "reasons": reasons}


def hidden_gem(session, season, identity):
    """Flag an undervalued card: beats its rating peers on a sound sample."""
    try:
        career = AI.career(session, identity.card_ids)
    except Exception:
        return {"is_gem": False, "reason": ""}
    if not career["has_data"] or _total_innings(career) < MIN_INNINGS:
        return {"is_gem": False, "reason": ""}
    rvp = rating_vs_performance(session, identity)
    if rvp["has_data"] and not rvp["estimate"] and rvp["delta_pct"] >= 15:
        return {"is_gem": True,
                "reason": f"beats same-rating peers by {rvp['delta_pct']:.0f}%"}
    return {"is_gem": False, "reason": ""}


# ──────────────────────────────────────────────────────────────────────
# Value index — ties "value" to beating the price bracket's peers
# ──────────────────────────────────────────────────────────────────────

def value_index(session, season, identity):
    """A 0–100 value read: do the numbers beat what the price/rating implies?

    Defined off ``rating_vs_performance`` (outperform peers of the same rating
    band ⇒ high value), so it reuses that one baseline rather than inventing a
    second absolute performance formula.
    """
    rvp = rating_vs_performance(session, identity)
    if not rvp["has_data"]:
        return {"has_data": False, "index": None, "estimate": True}
    index = int(round(_clamp(50.0 + rvp["delta_pct"] * 0.5, 0.0, 100.0)))
    return {"has_data": True, "index": index, "estimate": rvp["estimate"]}


# ──────────────────────────────────────────────────────────────────────
# Similar players / alternatives
# ──────────────────────────────────────────────────────────────────────

def alternatives(session, season, identity, n=5):
    """Similar cards (same role, near rating), nearest first.

    Groups by base cricketer so editions don't crowd the list, excludes the
    player itself, and — in an auction — marks who is still available and
    surfaces them first.
    """
    role, rating = getattr(identity, "role", None), getattr(identity, "rating", None)
    if rating is None:
        return []
    try:
        rows = master_player_query(session, {
            "role": role, "rating_min": rating - ALT_BAND,
            "rating_max": rating + ALT_BAND}).all()
    except Exception:
        logger.debug("scouting: alternatives query failed", exc_info=True)
        return []

    own_base = getattr(identity, "base_id", None)
    groups: "dict[int, list]" = {}
    for p in rows:
        base = p.parent_player_id or p.id
        if base == own_base:
            continue
        groups.setdefault(base, []).append(p)
    if not groups:
        return []

    # Which of these are still on the block / queued in this auction?
    available = set()
    if season is not None:
        try:
            from models import AuctionLot
            all_ids = [p.id for cards in groups.values() for p in cards]
            lots = (session.query(AuctionLot.player_id)
                    .filter(AuctionLot.season_id == season.id,
                            AuctionLot.player_id.in_(all_ids),
                            AuctionLot.status.in_((A.LOT_QUEUED, A.LOT_ON_BLOCK)))
                    .all())
            lot_ids = {pid for (pid,) in lots}
            for base, cards in groups.items():
                if any(p.id in lot_ids for p in cards):
                    available.add(base)
        except Exception:
            logger.debug("scouting: availability lookup failed", exc_info=True)

    picks = []
    for base, cards in groups.items():
        rep = max(cards, key=lambda c: (c.rating or 0))
        picks.append((base, rep))
    # Available first, then nearest rating, then higher rated.
    picks.sort(key=lambda br: (br[0] not in available,
                               abs((br[1].rating or 0) - rating),
                               -(br[1].rating or 0)))

    out = []
    for base, rep in picks[:n]:
        ident = AI.identity_from_base(session, base)
        if ident is None:
            continue
        out.append({"identity": ident, "available": base in available})
    return out


# ──────────────────────────────────────────────────────────────────────
# Telegram-HTML formatters (pure; no Telegram import)
# ──────────────────────────────────────────────────────────────────────

def _money(lakh):
    return A.render_money(lakh) if lakh is not None else "—"


def scout_block(session, season, identity):
    """The full /ascout card."""
    try:
        career = AI.career(session, identity.card_ids)
    except Exception:
        career = {"has_data": False}
    lines = [AI.header(identity), ""]
    if not career.get("has_data"):
        # No verified record — still show the rating-anchored fair value, but be
        # explicit that there is nothing to scout.
        fv = fair_value(session, season, identity)
        lines.append(AI.NO_RECORD)
        if fv["fair_lakh"] is not None:
            lines.append(f"💰 Fair value (rating guide): ~{_money(fv['fair_lakh'])} "
                         f"<i>· estimate</i>")
        return "\n".join(lines)

    innings = _total_innings(career)
    verified = innings >= MIN_INNINGS
    fv = fair_value(session, season, identity)
    vi = value_index(session, season, identity)
    fi = form_index(session, identity)
    con = consistency(session, identity)
    rvp = rating_vs_performance(session, identity)
    rk = risk(session, identity)
    gem = hidden_gem(session, season, identity)

    if gem["is_gem"]:
        lines.append(f"💎 <b>Hidden gem</b> — {_e(gem['reason'])}")
        lines.append("")

    basis = "rating + past sales" if fv["basis"] == "rating+sales" else "rating guide"
    fair = f"~{_money(fv['fair_lakh'])}"
    if fv["basis"] == "rating+sales" and fv["low"] != fv["high"]:
        fair += f" ({_money(fv['low'])}–{_money(fv['high'])})"
    lines.append(f"💰 <b>Fair value</b>: {fair} <i>· {basis}, estimate</i>")

    if vi["has_data"]:
        tag = " · estimate" if vi["estimate"] else ""
        lines.append(f"📊 <b>Value index</b>: {vi['index']}/100{(' <i>' + tag + '</i>') if tag else ''}")
    if rvp["has_data"]:
        tag = " · small peer sample" if rvp["estimate"] else ""
        lines.append(f"🎯 <b>Rating vs record</b>: {rvp['verdict']} "
                     f"({rvp['delta_pct']:+.0f}%)<i>{tag}</i>")
    if fi["has_data"]:
        lines.append(f"📈 <b>Recent form</b>: {fi['label']} ({fi['score']:+d})")
    elif fi["games"]:
        lines.append("📈 <b>Recent form</b>: not enough recent matches")
    if con["has_data"]:
        lines.append(f"🧱 <b>Consistency</b>: {con['label']} ({con['index']}/100)")
    lines.append(f"⚠️ <b>Risk</b>: {rk['level']}"
                 + (f" — {_e(', '.join(rk['reasons']))}" if rk["reasons"] else ""))

    lines.append("")
    tag = "verified CMU records" if verified else f"limited sample ({innings} inns) · estimates"
    lines.append(f"<i>Scouting read · {tag}. Advisory only — not a bid target.</i>")
    return "\n".join(lines)


def valuation_block(session, season, identity):
    """The /avaluation card: fair value, past sales, value index."""
    fv = fair_value(session, season, identity)
    lines = [AI.header(identity), ""]
    if fv["fair_lakh"] is None:
        lines.append(AI.NO_RECORD)
        return "\n".join(lines)

    lines.append(f"💰 <b>Estimated fair value</b>: ~{_money(fv['fair_lakh'])}")
    if fv["anchor_lakh"] is not None:
        lines.append(f"• Rating base-price anchor: {_money(fv['anchor_lakh'])}")
    if fv["basis"] == "rating+sales":
        lines.append(f"• Blended with {fv['samples']} past sale(s): "
                     f"{_money(fv['low'])}–{_money(fv['high'])}")
    vi = value_index(session, season, identity)
    if vi["has_data"]:
        tag = " · estimate" if vi["estimate"] else ""
        lines.append(f"📊 Value index: {vi['index']}/100<i>{tag}</i>")

    try:
        hist = AI.auction_history(session, identity.card_ids)
    except Exception:
        hist = []
    if hist:
        lines.append("")
        lines.append("💸 <b>Past auctions</b>")
        for row in hist[:6]:
            who = _e(row["franchise"]) if row.get("franchise") else "Unsold"
            lines.append(f"• {_e(row['season'])}: {_money(row.get('price_lakh'))} → {who}")

    lines.append("")
    lines.append("<i>Advisory estimate from the rating ladder and realized sale "
                 "prices — never a bid instruction.</i>")
    return "\n".join(lines)


def alternatives_block(session, season, identity, n=5):
    """The /aalternatives card: similar players, with one career line each."""
    rows = alternatives(session, season, identity, n=n)
    lines = [f"🔄 <b>Alternatives to {_e(identity.name)}</b>", ""]
    if not rows:
        lines.append("No similar players found in the catalogue.")
        return "\n".join(lines)
    for row in rows:
        ident = row["identity"]
        bits = []
        if ident.rating:
            bits.append(f"⭐{ident.rating}")
        try:
            career = AI.career(session, ident.card_ids)
            if career["has_data"]:
                t, d = career["totals"], career["derived"]
                if t.get("bat_inns"):
                    bits.append(f"{t['runs']} runs @ {d['bat_avg']}")
                if t.get("bowl_inns"):
                    bits.append(f"{t['wickets_taken']} wkt @ {d['economy']}")
            else:
                bits.append(AI.NO_RECORD)
        except Exception:
            logger.debug("scouting: alt career read failed", exc_info=True)
        flag = " ✅ available" if row["available"] else ""
        lines.append(f"• <b>{_e(ident.name)}</b>{flag} — " + " · ".join(bits))
    lines.append("")
    lines.append("<i>Nearest by role and rating · available players first · "
                 "verified CMU career lines.</i>")
    return "\n".join(lines)
