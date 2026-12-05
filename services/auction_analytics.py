"""Auction analytics — spend and records from the existing logs (Phase 5).

Flag ``analytics``. A **read-only** service derived entirely from the auction's
own records (`AuctionFranchise` purse columns, sold `AuctionLot` rows, the
`AuctionBid` log) — no duplicate auction state and no new stat store. Telegram
surfaces only this round (no webapp page). Gated by
``intel_enabled(season, "analytics")``, the caller's job.

Formatters return ``(blocks, html_fallback)``.
"""

from __future__ import annotations

import html
import logging

from sqlalchemy import func

from models import AuctionBid, AuctionLot
from services import auction_service as A
from services import rich_message as R

logger = logging.getLogger(__name__)


def _e(text):
    return html.escape(str(text if text is not None else ""))


def _money(season, lakh):
    return A.render_money(lakh, getattr(season, "currency_label", None) or "₹")


def _sold(session, season):
    return (session.query(AuctionLot)
            .filter(AuctionLot.season_id == season.id,
                    AuctionLot.status == A.LOT_SOLD)
            .all())


# ──────────────────────────────────────────────────────────────────────
# Reads
# ──────────────────────────────────────────────────────────────────────

def spend_leaderboard(session, season):
    """Per franchise: spent / purse left / squad size, biggest spender first.

    Spend is read from the persisted purse (``total − remaining``), the same
    number ``purse_summary`` reports — never reconstructed from squad prices.
    """
    rows = []
    for fr in A.franchises(session, season.id):
        total = int(fr.purse_total_lakh or 0)
        remaining = int(fr.purse_remaining_lakh or 0)
        rows.append({"name": fr.name, "spent": total - remaining,
                     "remaining": remaining, "squad": int(fr.squad_size or 0)})
    rows.sort(key=lambda r: (-r["spent"], r["name"]))
    return rows


def most_expensive(session, season, n=5):
    """The priciest sold lots, dearest first."""
    lots = [lot for lot in _sold(session, season) if lot.sold_price_lakh]
    lots.sort(key=lambda lot: -(lot.sold_price_lakh or 0))
    names = _franchise_names(session, season)
    return [{"name": lot.name, "price": lot.sold_price_lakh,
             "franchise": names.get(lot.sold_to_id, "—"),
             "role": lot.category} for lot in lots[:n]]


def price_by_role(session, season):
    """Count / total / average sold price per role, dearest average first."""
    buckets = {}
    for lot in _sold(session, season):
        b = buckets.setdefault(lot.category or "—", {"count": 0, "total": 0})
        b["count"] += 1
        b["total"] += int(lot.sold_price_lakh or 0)
    rows = [{"role": role, "count": b["count"], "total": b["total"],
             "avg": round(b["total"] / b["count"]) if b["count"] else 0}
            for role, b in buckets.items()]
    rows.sort(key=lambda r: -r["avg"])
    return rows


def bargains(session, season, n=5):
    """Best value by rating-per-lakh among paid buys (highest value first).

    Purely the records talking: a high-rated player bought cheap scores well.
    Players with no rating or no price are skipped (nothing to judge value on).
    """
    scored = []
    names = _franchise_names(session, season)
    for lot in _sold(session, season):
        price = int(lot.sold_price_lakh or 0)
        if price <= 0 or lot.rating is None:
            continue
        scored.append({"name": lot.name, "rating": int(lot.rating),
                       "price": price, "value": lot.rating / price,
                       "franchise": names.get(lot.sold_to_id, "—")})
    scored.sort(key=lambda r: -r["value"])
    return scored[:n]


def most_contested(session, season, n=5):
    """The lots that drew the most (non-void) bids, hottest first."""
    counts = dict(session.query(AuctionBid.lot_id, func.count(AuctionBid.id))
                  .filter(AuctionBid.season_id == season.id,
                          AuctionBid.is_void.isnot(True))
                  .group_by(AuctionBid.lot_id).all())
    if not counts:
        return []
    lots = {lot.id: lot for lot in _sold(session, season)}
    names = _franchise_names(session, season)
    rows = []
    for lot_id, c in counts.items():
        lot = lots.get(lot_id)
        if lot is None:
            continue
        rows.append({"name": lot.name, "bids": int(c),
                     "price": lot.sold_price_lakh,
                     "franchise": names.get(lot.sold_to_id, "—")})
    rows.sort(key=lambda r: (-r["bids"], -(r["price"] or 0)))
    return rows[:n]


def _franchise_names(session, season):
    return {fr.id: fr.name for fr in A.franchises(session, season.id)}


# ──────────────────────────────────────────────────────────────────────
# Formatters — (blocks, html_fallback)
# ──────────────────────────────────────────────────────────────────────

def _empty(season, title, note):
    return ([R.heading(title, 3), R.paragraph(note)],
            f"{title}\n\n{note}")


def analytics_block(session, season):
    """``/aanalytics`` — spend leaderboard, priciest buys, price by role."""
    board = spend_leaderboard(session, season)
    dear = most_expensive(session, season)
    roles = price_by_role(session, season)
    title = f"📊 {season.name} — auction analytics"
    if not any(r["spent"] for r in board) and not dear:
        return _empty(season, title, "Nothing has sold yet — no analytics to show.")

    blocks = [R.heading(title, 2)]
    html_lines = [f"📊 <b>{_e(season.name)}</b> — auction analytics"]

    cells = [[R.cell("Franchise", header=True), R.cell("Spent", header=True),
              R.cell("Left", header=True), R.cell("Squad", header=True)]]
    html_lines += ["", "💸 <b>Spend</b>"]
    for r in board:
        cells.append([R.cell(r["name"]), R.cell(_money(season, r["spent"])),
                      R.cell(_money(season, r["remaining"])), R.cell(str(r["squad"]))])
        html_lines.append(f"• {_e(r['name'])}: spent {_e(_money(season, r['spent']))} · "
                          f"left {_e(_money(season, r['remaining']))} · {r['squad']}")
    blocks.append(R.table(cells, caption="Spend leaderboard"))

    if dear:
        cells = [[R.cell("Player", header=True), R.cell("Franchise", header=True),
                  R.cell("Price", header=True)]]
        html_lines += ["", "💎 <b>Priciest buys</b>"]
        for r in dear:
            cells.append([R.cell(r["name"]), R.cell(r["franchise"]),
                          R.cell(_money(season, r["price"]))])
            html_lines.append(f"• {_e(r['name'])} ({_e(r['franchise'])}): "
                              f"{_e(_money(season, r['price']))}")
        blocks.append(R.table(cells, caption="Most expensive"))

    if roles:
        cells = [[R.cell("Role", header=True), R.cell("Sold", header=True),
                  R.cell("Total", header=True), R.cell("Avg", header=True)]]
        html_lines += ["", "🧩 <b>Price by role</b>"]
        for r in roles:
            cells.append([R.cell(r["role"]), R.cell(str(r["count"])),
                          R.cell(_money(season, r["total"])), R.cell(_money(season, r["avg"]))])
            html_lines.append(f"• {_e(r['role'])}: {r['count']} sold · "
                              f"avg {_e(_money(season, r['avg']))}")
        blocks.append(R.table(cells, caption="By role"))

    blocks.append(R.footer("Derived from this auction's own sale and bid logs."))
    html_lines += ["", "<i>Derived from this auction's own sale and bid logs.</i>"]
    return blocks, "\n".join(html_lines)


def records_block(session, season):
    """``/arecords`` — most-contested lots and best-value buys."""
    contested = most_contested(session, season)
    value = bargains(session, season)
    title = f"🏆 {season.name} — auction records"
    if not contested and not value:
        return _empty(season, title, "No records yet — nothing has sold.")

    blocks = [R.heading(title, 2)]
    html_lines = [f"🏆 <b>{_e(season.name)}</b> — auction records"]

    if contested:
        cells = [[R.cell("Player", header=True), R.cell("Bids", header=True),
                  R.cell("Sold for", header=True)]]
        html_lines += ["", "🔥 <b>Most contested</b>"]
        for r in contested:
            cells.append([R.cell(r["name"]), R.cell(str(r["bids"])),
                          R.cell(_money(season, r["price"]) if r["price"] else "—")])
            html_lines.append(f"• {_e(r['name'])}: {r['bids']} bids · "
                              f"{_e(_money(season, r['price'])) if r['price'] else '—'}")
        blocks.append(R.table(cells, caption="Bidding wars"))

    if value:
        cells = [[R.cell("Player", header=True), R.cell("OVR", header=True),
                  R.cell("Price", header=True)]]
        html_lines += ["", "💰 <b>Best value</b> (rating per lakh)"]
        for r in value:
            cells.append([R.cell(r["name"]), R.cell(str(r["rating"])),
                          R.cell(_money(season, r["price"]))])
            html_lines.append(f"• {_e(r['name'])} (⭐{r['rating']}): "
                              f"{_e(_money(season, r['price']))}")
        blocks.append(R.table(cells, caption="Bargains"))

    blocks.append(R.footer("Derived from this auction's own sale and bid logs."))
    html_lines += ["", "<i>Derived from this auction's own sale and bid logs.</i>"]
    return blocks, "\n".join(html_lines)
