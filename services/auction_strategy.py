"""Auction Strategy Room — a franchise's private targets and notes.

Phase 3 of Auction Intelligence (flag ``strategy_room``). A **read/write but
engine-invisible** per-franchise watchlist: the owner keeps targets with a free
note and an optional personal max-bid *hint*. It is deliberately isolated:

* **Never read by the auction engine or the auto-pick shortlist.** It confers no
  bidding advantage and changes no outcome — which is what makes it fair to keep
  at all. (The separate ``/ashortlist`` / ``services.auction_preseason`` list is
  the one that drives auto-picks; this is not that, and the two never mix.)
* **Private per franchise.** Every read/write is scoped to one franchise, which
  the handler resolves from the actor via ``franchise_for_actor``. An owner never
  sees a rival's targets.
* **Gated.** Behind ``intel_enabled(season, "strategy_room")`` — off by default.

The max-bid *hint* is the owner's own note to self; it is never compared against
``max_bid_now`` and never limits or enables a real bid.
"""

from __future__ import annotations

import html
import logging

from models import AuctionTarget
from services import auction_service as A
from services import rich_message as R

logger = logging.getLogger(__name__)


def _e(text):
    return html.escape(str(text if text is not None else ""))


def _row(session, season, franchise, player_id):
    return (session.query(AuctionTarget)
            .filter(AuctionTarget.season_id == season.id,
                    AuctionTarget.franchise_id == franchise.id,
                    AuctionTarget.player_id == player_id)
            .one_or_none())


def targets(session, season, franchise):
    """Every target this franchise holds, highest max-bid hint first then newest.

    Returns ``AuctionTarget`` rows (a hint of ``None`` sorts last)."""
    rows = (session.query(AuctionTarget)
            .filter(AuctionTarget.season_id == season.id,
                    AuctionTarget.franchise_id == franchise.id)
            .all())
    rows.sort(key=lambda t: (-(t.max_bid_hint_lakh or 0), -(t.id or 0)))
    return rows


def add(session, season, franchise, identity, *, note=None, max_bid_hint=None):
    """Add (or update) a target for ``identity``. Returns the row.

    Idempotent per (season, franchise, player): a second add updates the note /
    hint rather than erroring, so ``/atarget add`` twice is harmless.
    """
    pid = getattr(identity, "base_id", None)
    row = _row(session, season, franchise, pid)
    if row is None:
        row = AuctionTarget(season_id=season.id, franchise_id=franchise.id,
                            player_id=pid, player_name=identity.name)
        session.add(row)
    if note is not None:
        row.note = note or None
    if max_bid_hint is not None:
        row.max_bid_hint_lakh = max_bid_hint
    row.player_name = identity.name
    session.flush()
    return row


def set_note(session, season, franchise, identity, note):
    """Set the note on a target, creating the target if it is new."""
    return add(session, season, franchise, identity, note=note or "")


def set_max_hint(session, season, franchise, identity, lakh):
    """Set the personal max-bid hint (lakh), creating the target if new."""
    return add(session, season, franchise, identity, max_bid_hint=int(lakh))


def remove(session, season, franchise, identity):
    """Remove a target. Returns True if one was removed."""
    pid = getattr(identity, "base_id", None)
    row = _row(session, season, franchise, pid)
    if row is None:
        return False
    session.delete(row)
    session.flush()
    return True


def clear(session, season, franchise):
    """Drop every target for this franchise. Returns how many were removed."""
    rows = targets(session, season, franchise)
    for row in rows:
        session.delete(row)
    session.flush()
    return len(rows)


# ──────────────────────────────────────────────────────────────────────
# Formatter — (blocks, html_fallback)
# ──────────────────────────────────────────────────────────────────────

def targets_block(session, season, franchise):
    """``/atarget`` (bare) — the franchise's private target list."""
    rows = targets(session, season, franchise)
    sym = getattr(season, "currency_label", None) or "₹"

    blocks = [R.heading(f"🎯 {franchise.name} — private targets", 3)]
    html_lines = [f"🎯 <b>{_e(franchise.name)}</b> — private targets", ""]
    if not rows:
        empty = ("No targets yet. Add one with /atarget add <player>, then "
                 "/atarget note <player> | <text> or /atarget max <player> | <lakh>.")
        blocks.append(R.paragraph(empty))
        html_lines.append(_e(empty))
        return blocks, "\n".join(html_lines)

    cells = [[R.cell("Player", header=True), R.cell("Max hint", header=True),
              R.cell("Note", header=True)]]
    for t in rows:
        hint = A.render_money(t.max_bid_hint_lakh, sym) if t.max_bid_hint_lakh else "—"
        cells.append([R.cell(t.player_name), R.cell(hint),
                      R.cell(t.note or "—")])
        html_lines.append(f"• <b>{_e(t.player_name)}</b>"
                          + (f" · hint {_e(hint)}" if t.max_bid_hint_lakh else "")
                          + (f" · {_e(t.note)}" if t.note else ""))
    blocks.append(R.table(cells, caption=f"{len(rows)} target(s)"))

    note = ("Private to your franchise · a planning note only — it never bids, "
            "limits a bid, or feeds the auto-pick shortlist.")
    blocks.append(R.footer(note))
    html_lines += ["", f"<i>{_e(note)}</i>"]
    return blocks, "\n".join(html_lines)
