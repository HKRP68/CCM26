"""Auction franchise dashboard — a private "where do I stand" read for owners.

Phase 3 of Auction Intelligence. A **read-only** service that answers, for the
owner/co-owners of one franchise: how much purse is left, the most they may
legally bid right now, how the squad is shaped, and what they still have to
buy. It is gated by the ``dashboard`` module flag
(``auction_service.intel_enabled(season, "dashboard")``, the caller's job) and
each reader is scoped to the actor's own franchise by the handler's authz.

Design rules (the same as the rest of Auction Intelligence):

* **Reuse, don't re-derive.** Every number comes straight from
  ``auction_service``: ``purse_summary`` for money, **``max_bid_now`` — the one
  max-bid rule — for "how much can I bid"**, ``squad`` / ``squad_ratings`` /
  ``role_counts`` / ``overseas_count`` for the squad, and ``squad_warnings`` for
  the needs. There is **no second bidding formula** here.
* **Advisory only, never touches bidding.** Nothing here writes auction state or
  feeds a bid; "best XI" is an analytical read, not a team sheet the engine uses.
* **Private.** Each card is built for one franchise, which the handler resolves
  from the actor via ``franchise_for_actor``; an owner never sees a rival's.
* **Fail soft / never fabricate.** With no squad the cards say so plainly.

Each formatter returns ``(blocks, html_fallback)`` — native rich blocks
(``services.rich_message``) with a plain-HTML fallback for clients that do not
render blocks.
"""

from __future__ import annotations

import html
import logging

from services import auction_service as A
from services import rich_message as R

logger = logging.getLogger(__name__)

# A best XI is an analytical read, not a team sheet.
BEST_XI_SIZE = 11


def _e(text):
    return html.escape(str(text if text is not None else ""))


def _money(season, lakh):
    return A.render_money(lakh, getattr(season, "currency_label", None) or "₹")


def _avg_ovr(ratings):
    return round(sum(ratings) / len(ratings), 1) if ratings else 0.0


# ──────────────────────────────────────────────────────────────────────
# Reads (pure composition over auction_service)
# ──────────────────────────────────────────────────────────────────────

def overview(session, season, franchise):
    """The headline numbers for one franchise, as a plain dict."""
    lot = A.current_lot(session, season)
    purse = A.purse_summary(season, franchise, lot)
    ratings = A.squad_ratings(session, franchise.id)
    return {
        "purse": purse,
        "max_bid": A.max_bid_now(season, franchise),
        "on_block": lot.name if lot is not None else None,
        "squad_size": int(franchise.squad_size or 0),
        "max_squad": int(season.max_squad_size or 0),
        "min_squad": int(season.min_squad_size or 0),
        "avg_ovr": _avg_ovr(ratings),
        "overseas": A.overseas_count(session, franchise.id),
        "max_overseas": int(season.max_overseas or 0),
    }


def role_rows(session, season, franchise):
    """``[(role, have, minimum, maximum)]`` — the squad's role shape vs rules.

    Covers every role that is present in the squad or that carries a min/max
    rule, so a role an owner still owes shows even at zero.
    """
    have = A.role_counts(session, franchise.id)
    lows = A.role_minimums(season)
    highs = A.role_maximums(season)
    roles = sorted(set(have) | set(lows) | set(highs))
    rows = []
    for role in roles:
        rows.append((role, int(have.get(role, 0)),
                     lows.get(role), highs.get(role)))
    return rows


def best_xi(session, franchise_id):
    """The top ``BEST_XI_SIZE`` signed players by rating — an analytical read.

    Pure "highest OVR first"; it does not enforce a balanced XI, because the
    squad rules (and the owner) decide the real team. Returns the ``AuctionLot``
    rows (already rating-desc from ``squad``)."""
    return A.squad(session, franchise_id)[:BEST_XI_SIZE]


# ──────────────────────────────────────────────────────────────────────
# Formatters — (blocks, html_fallback)
# ──────────────────────────────────────────────────────────────────────

def _kv_table(pairs, *, caption=None):
    """A two-column key/value table from ``[(label, value)]``."""
    rows = [[R.cell(label), R.cell("" if value is None else str(value))]
            for label, value in pairs]
    return R.table(rows, caption=caption)


def dashboard_block(session, season, franchise):
    """``/myauction`` — purse, max legal bid, squad shape and the top need."""
    o = overview(session, season, franchise)
    p = o["purse"]
    sym = getattr(season, "currency_label", None) or "₹"

    blocks = [R.heading(f"📋 {franchise.name}", 2),
              R.paragraph([R.bold(season.name), f" · {A.status_label(season)}"])]
    html_lines = [f"📋 <b>{_e(franchise.name)}</b> — {_e(A.status_label(season))}"]

    money_pairs = [
        ("Purse left", _money(season, p["remaining_lakh"])),
        ("Spent", _money(season, p["used_lakh"])),
        ("Opening purse", _money(season, p["total_lakh"])),
    ]
    if p["standing_bid_lakh"]:
        money_pairs.append(("Standing bid", _money(season, p["standing_bid_lakh"])))
        money_pairs.append(("Purse after it", _money(season, p["after_bid_lakh"])))
    money_pairs.append(("Max legal bid now", _money(season, o["max_bid"])))
    blocks.append(_kv_table(money_pairs, caption="💰 Money"))
    html_lines.append("")
    html_lines.append("💰 <b>Money</b>")
    for label, value in money_pairs:
        html_lines.append(f"• {label}: {_e(value)}")

    squad_pairs = [
        ("Squad", f"{o['squad_size']}/{o['max_squad']}"
                  + (f" (min {o['min_squad']})" if o['min_squad'] else "")),
        ("Average OVR", o["avg_ovr"] or "—"),
        ("Overseas", f"{o['overseas']}/{o['max_overseas']}"
                     if o['max_overseas'] else str(o['overseas'])),
    ]
    blocks.append(_kv_table(squad_pairs, caption="👥 Squad"))
    html_lines.append("")
    html_lines.append("👥 <b>Squad</b>")
    for label, value in squad_pairs:
        html_lines.append(f"• {label}: {_e(value)}")

    # The single most urgent thing still to do (full list is /aneed).
    need = A.squad_warning_line(session, season, franchise)
    if need:
        blocks.append(R.paragraph(["⚠️ ", need]))
        html_lines += ["", f"⚠️ {_e(need)}"]

    note = "Max legal bid is the live rule — advisory, not a target. /aneed · /abestxi"
    blocks.append(R.footer(note))
    html_lines += ["", f"<i>{_e(note)}</i>"]
    return blocks, "\n".join(html_lines)


def needs_block(session, season, franchise):
    """``/aneed`` — every outstanding mandatory need and role shape."""
    warnings = A.squad_warnings(session, season, franchise)
    rows = role_rows(session, season, franchise)

    blocks = [R.heading(f"✅ {franchise.name} — what's left to buy", 3)]
    html_lines = [f"✅ <b>{_e(franchise.name)}</b> — what's left to buy", ""]

    icon = {"danger": "🔴", "locked": "🔒", "warning": "🟡", "info": "ℹ️"}
    if warnings:
        for w in warnings:
            mark = icon.get(w["level"], "•")
            blocks.append(R.paragraph([f"{mark} ", w["message"]]))
            html_lines.append(f"{mark} {_e(w['message'])}")
    else:
        done = "No outstanding requirements — the squad meets every rule. 🎉"
        blocks.append(R.paragraph(done))
        html_lines.append(_e(done))

    if rows:
        cells = [[R.cell("Role", header=True), R.cell("Have", header=True),
                  R.cell("Min", header=True), R.cell("Max", header=True)]]
        for role, have, low, high in rows:
            cells.append([R.cell(role), R.cell(str(have)),
                          R.cell("—" if low is None else str(low)),
                          R.cell("—" if high is None else str(high))])
        blocks.append(R.table(cells, caption="Role shape"))
        html_lines += ["", "<b>Role shape</b>  (role · have · min · max)"]
        for role, have, low, high in rows:
            html_lines.append(f"• {_e(role)}: {have} · "
                              f"{'—' if low is None else low} · "
                              f"{'—' if high is None else high}")
    return blocks, "\n".join(html_lines)


def bestxi_block(session, season, franchise):
    """``/abestxi`` — the top XI by OVR from the current squad (analytical)."""
    xi = best_xi(session, franchise.id)
    blocks = [R.heading(f"🏏 {franchise.name} — best XI by OVR", 3)]
    html_lines = [f"🏏 <b>{_e(franchise.name)}</b> — best XI by OVR", ""]
    if not xi:
        empty = "No players signed yet."
        blocks.append(R.paragraph(empty))
        html_lines.append(_e(empty))
        return blocks, "\n".join(html_lines)

    cells = [[R.cell("#", header=True), R.cell("Player", header=True),
              R.cell("Role", header=True), R.cell("OVR", header=True)]]
    for i, lot in enumerate(xi, 1):
        cells.append([R.cell(str(i)), R.cell(lot.name),
                      R.cell(lot.category or "—"),
                      R.cell("—" if lot.rating is None else str(lot.rating))])
    blocks.append(R.table(cells, caption=f"Top {len(xi)}"))
    for i, lot in enumerate(xi, 1):
        html_lines.append(f"{i}. {_e(lot.name)} · {_e(lot.category or '—')} · "
                          f"⭐{'—' if lot.rating is None else lot.rating}")

    ratings = [int(lot.rating) for lot in xi if lot.rating is not None]
    note = (f"Average OVR of this XI: {_avg_ovr(ratings)}. "
            "Analytical read — highest-rated first, not a fixed team sheet.")
    blocks.append(R.footer(note))
    html_lines += ["", f"<i>{_e(note)}</i>"]
    return blocks, "\n".join(html_lines)
