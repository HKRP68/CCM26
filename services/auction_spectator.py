"""Spectator predictions — a free game of nerve (Phase 5).

Flag ``spectator``. Anyone in the room guesses what a lot will sell for; once it
sells, guesses are scored by closeness and a cosmetic leaderboard tallies the
points. The points live **only** in ``auction_predictions`` — they **never touch
a purse, a bid or the lot outcome**, so a pure spectator can play and a bidding
player gains no advantage. Everything here is isolated from the auction engine:

* :func:`predict` records one guess per person per lot (a repeat before the lot
  closes overwrites), only while the lot is still open.
* :func:`score_pending` is **pull, not push** — it scores sold lots whose
  guesses are still unscored, so nothing hooks the hammer or the scheduler.
* :func:`leaderboard` / :func:`leaderboard_block` tally and render.

Formatters return ``(blocks, html_fallback)``.
"""

from __future__ import annotations

import html
import logging

from sqlalchemy import func

from models import AuctionLot, AuctionPrediction
from services import auction_service as A
from services import rich_message as R

logger = logging.getLogger(__name__)

# Cosmetic scoring. A perfect guess is worth CLOSE_MAX; accuracy falls off with
# the relative error; the single closest guess on a lot earns a CLOSEST_BONUS.
CLOSE_MAX = 100
CLOSEST_BONUS = 20


def _e(text):
    return html.escape(str(text if text is not None else ""))


def _money(season, lakh):
    return A.render_money(int(lakh or 0), getattr(season, "currency_label", None) or "₹")


# ──────────────────────────────────────────────────────────────────────
# Writes (isolated — only ever this one table)
# ──────────────────────────────────────────────────────────────────────

def predict(session, season, lot, user_tg_id, guess_lakh, *, user_name=None):
    """Record (or overwrite) one person's guess for a still-open lot.

    Returns the saved :class:`AuctionPrediction`. Raises ``AuctionError`` when
    the lot has already resolved — a guess after the hammer is no guess.
    """
    if lot is None:
        raise A.AuctionError("There is no lot on the block to predict right now.")
    if lot.status in A.LOT_RESOLVED:
        raise A.AuctionError("That lot has already been decided — too late to guess.")
    guess_lakh = int(guess_lakh)
    row = (session.query(AuctionPrediction)
           .filter(AuctionPrediction.lot_id == lot.id,
                   AuctionPrediction.user_tg_id == user_tg_id)
           .first())
    if row is None:
        row = AuctionPrediction(season_id=season.id, lot_id=lot.id,
                                user_tg_id=user_tg_id, guess_lakh=guess_lakh,
                                user_name=(user_name or None))
        session.add(row)
    else:
        row.guess_lakh = guess_lakh
        if user_name:
            row.user_name = user_name
        row.scored = False      # re-opened guess, in case the lot was relisted
        row.points = 0
    session.flush()
    return row


def _points_for(error, price):
    """Cosmetic closeness score for one guess, 0..CLOSE_MAX."""
    if price <= 0:
        return 0
    frac = min(1.0, error / price)
    return max(0, round(CLOSE_MAX * (1 - frac)))


def score_pending(session, season):
    """Score every sold lot whose guesses are still unscored. Pull, not push.

    Returns the number of **predictions** scored. Writes only
    ``auction_predictions`` rows — never a purse, a bid or a lot.
    """
    pending_lot_ids = [lid for (lid,) in
                       (session.query(AuctionPrediction.lot_id)
                        .filter(AuctionPrediction.season_id == season.id,
                                AuctionPrediction.scored.is_(False))
                        .distinct().all())]
    if not pending_lot_ids:
        return 0
    sold = {lot.id: lot for lot in
            (session.query(AuctionLot)
             .filter(AuctionLot.id.in_(pending_lot_ids),
                     AuctionLot.status == A.LOT_SOLD).all())}
    scored = 0
    for lot_id, lot in sold.items():
        price = int(lot.sold_price_lakh or 0)
        rows = (session.query(AuctionPrediction)
                .filter(AuctionPrediction.lot_id == lot_id,
                        AuctionPrediction.scored.is_(False)).all())
        if not rows:
            continue
        best_error = min(abs(int(r.guess_lakh) - price) for r in rows)
        for r in rows:
            error = abs(int(r.guess_lakh) - price)
            pts = _points_for(error, price)
            if error == best_error:
                pts += CLOSEST_BONUS
            r.points = pts
            r.scored = True
            scored += 1
    if scored:
        session.flush()
    return scored


# ──────────────────────────────────────────────────────────────────────
# Reads
# ──────────────────────────────────────────────────────────────────────

def leaderboard(session, season, n=10):
    """Top spectators by total points. Most recent name per person."""
    rows = (session.query(AuctionPrediction.user_tg_id,
                          func.coalesce(func.sum(AuctionPrediction.points), 0),
                          func.count(AuctionPrediction.id))
            .filter(AuctionPrediction.season_id == season.id,
                    AuctionPrediction.scored.is_(True))
            .group_by(AuctionPrediction.user_tg_id).all())
    board = []
    for tg_id, points, played in rows:
        name = (session.query(AuctionPrediction.user_name)
                .filter(AuctionPrediction.season_id == season.id,
                        AuctionPrediction.user_tg_id == tg_id,
                        AuctionPrediction.user_name.isnot(None))
                .order_by(AuctionPrediction.id.desc()).first())
        board.append({"user_tg_id": tg_id,
                      "name": (name[0] if name else None) or f"Player {tg_id}",
                      "points": int(points or 0), "played": int(played or 0)})
    board.sort(key=lambda r: (-r["points"], r["name"]))
    return board[:n]


# ──────────────────────────────────────────────────────────────────────
# Formatters — (blocks, html_fallback)
# ──────────────────────────────────────────────────────────────────────

def leaderboard_block(session, season):
    """``/apredictors`` — the spectator points table."""
    board = leaderboard(session, season)
    title = f"🔮 {season.name} — spectator leaderboard"
    if not board:
        note = ("No scored guesses yet. Spectators: guess a lot's price with "
                "/apredict <amount> while it's on the block — points land once "
                "it sells. Just for fun — it never affects the auction.")
        return [R.heading(title, 3), R.paragraph(note)], f"{title}\n\n{note}"

    blocks = [R.heading(title, 2)]
    html_lines = [f"🔮 <b>{_e(season.name)}</b> — spectator leaderboard"]
    cells = [[R.cell("#", header=True), R.cell("Spectator", header=True),
              R.cell("Points", header=True), R.cell("Lots", header=True)]]
    for i, r in enumerate(board, 1):
        cells.append([R.cell(str(i)), R.cell(r["name"]),
                      R.cell(str(r["points"])), R.cell(str(r["played"]))])
        html_lines.append(f"{i}. {_e(r['name'])} — <b>{r['points']}</b> pts "
                          f"({r['played']} lots)")
    blocks.append(R.table(cells, caption="Closest guesses win"))
    blocks.append(R.footer("Just for fun — predictions never affect the auction."))
    html_lines += ["", "<i>Just for fun — predictions never affect the auction.</i>"]
    return blocks, "\n".join(html_lines)
