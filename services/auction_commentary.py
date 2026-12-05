"""Drama commentary — one extra flavour line on a sale (Phase 5).

Flag ``commentary``. **Event-driven, not a new timer.** The scheduler's existing
event drain (`auction_scheduler.drain_events`) calls :func:`line` right after it
has announced a ``lot_sold`` event; this returns at most **one** short, bounded
line of colour — a record, a bidding war, a bargain, or a near-empty war chest —
or ``None`` when the sale is unremarkable. It is a **pure read** over the
auction's own records (the sold `AuctionLot` rows and the buyer's purse); it
writes nothing, places no bid and never extends the clock.

A light per-season cooldown + last-category dedup keeps it from ever flooding
when several sales drain in one tick. With the flag off the scheduler never calls
this, so the drain output stays byte-identical to today.
"""

from __future__ import annotations

import html
import logging
import time

from models import AuctionFranchise, AuctionLot
from services import auction_service as A

logger = logging.getLogger(__name__)

# A "record" over the auction's first lots is no record at all — mirrors
# auction_service.RECORD_NEWS_MIN_PRIOR_SALES.
MIN_SALES_FOR_CONTEXT = 3
BIG_SALE_MULTIPLE = 2.0       # price ≥ this × the running average ⇒ big money
BARGAIN_FRACTION = 0.5        # price ≤ this × the running average ⇒ a steal
BIDDING_WAR_BIDS = 8          # this many bids on one lot ⇒ a war
PURSE_LOW_FRACTION = 0.1      # buyer left with ≤ this share of their purse

COMMENTARY_GAP = 6.0          # seconds: at most one drama line per season per gap

# season_id -> (monotonic_ts, last_category); module-global, like the scheduler's
# own _last_bid_message. Cleared by invalidate() (tests).
_last: dict[int, tuple[float, str]] = {}


def invalidate():
    """Forget every season's cooldown (for tests)."""
    _last.clear()


def _e(text):
    return html.escape(str(text if text is not None else ""))


def _money(season, lakh):
    return A.render_money(int(lakh or 0), getattr(season, "currency_label", None) or "₹")


def classify(session, season, event):
    """The most newsworthy angle on a ``lot_sold`` event, or ``None``.

    Returns ``(category, text)``. A **pure read** — no writes, no cooldown.
    """
    if event is None or event.kind != "lot_sold" or not event.lot_id:
        return None
    lot = (session.query(AuctionLot)
           .filter(AuctionLot.id == event.lot_id).first())
    if lot is None:
        return None
    price = int(lot.sold_price_lakh or 0)
    name = _e(lot.name)

    # Running context from the auction's other sold lots.
    others = (session.query(AuctionLot)
              .filter(AuctionLot.season_id == season.id,
                      AuctionLot.status == A.LOT_SOLD,
                      AuctionLot.id != lot.id,
                      AuctionLot.sold_price_lakh.isnot(None))
              .all())
    prices = [int(o.sold_price_lakh or 0) for o in others]
    count = len(prices)
    avg = (sum(prices) / count) if count else 0
    best = max(prices) if prices else 0

    # Priority: record → bidding war → big money → bargain → purse low.
    if price > 0 and count >= MIN_SALES_FOR_CONTEXT and price > best:
        return ("record",
                f"🧨 <b>RECORD!</b> {name} is the priciest buy of the auction "
                f"at {_money(season, price)}.")

    bids = int(lot.bid_count or 0)
    if bids >= BIDDING_WAR_BIDS:
        return ("bidding_war",
                f"🔥 What a scrap — {bids} bids before {name} went for "
                f"{_money(season, price)}.")

    if price > 0 and count >= MIN_SALES_FOR_CONTEXT and price >= BIG_SALE_MULTIPLE * avg:
        return ("big_sale",
                f"💥 Big money! {name} fetched {_money(season, price)} — well "
                f"over the going rate.")

    if 0 < price <= BARGAIN_FRACTION * avg and count >= MIN_SALES_FOR_CONTEXT:
        return ("bargain",
                f"🪙 Steal of the day — {name} picked up for just "
                f"{_money(season, price)}.")

    buyer = None
    if lot.sold_to_id:
        buyer = (session.query(AuctionFranchise)
                 .filter(AuctionFranchise.id == lot.sold_to_id).first())
    if buyer is not None:
        total = int(buyer.purse_total_lakh or 0)
        remaining = int(buyer.purse_remaining_lakh or 0)
        if total > 0 and remaining <= PURSE_LOW_FRACTION * total:
            return ("purse_low",
                    f"💸 {_e(buyer.name)} are down to {_money(season, remaining)} "
                    f"after {name} — the war chest is nearly empty.")
    return None


def line(session, season, event, *, now=None):
    """A cooldown/dedup-aware drama line for a just-announced sale, or ``None``.

    Fail-soft: any error returns ``None`` so the drain is never disturbed. The
    caller gates on ``intel_enabled(season, "commentary")``; this does not.
    """
    try:
        verdict = classify(session, season, event)
    except Exception:
        logger.debug("commentary classify failed", exc_info=True)
        return None
    if not verdict:
        return None
    category, text = verdict
    clock = time.monotonic() if now is None else now
    stamp, last_cat = _last.get(season.id, (None, None))
    if stamp is not None:
        if clock - stamp < COMMENTARY_GAP:
            return None            # too soon — never flood
        if category == last_cat:
            return None            # don't repeat the same beat back-to-back
    _last[season.id] = (clock, category)
    return text
