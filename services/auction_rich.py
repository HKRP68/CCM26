"""Every Franchise Auction surface as a rich message, beside its HTML twin.

``services/auction_service.py`` keeps the rules and the plain-HTML renderers
(``render_board``, ``render_purses``, ``render_squad``). This module adds the
Bot API 10.4 rich-message rendering of the same things — native tables,
collapsible sections, headings — and the richer HTML the announcements are
sent in. It follows the recipe in ``docs/rich-text-messages.md``: every
``*_blocks`` builder here has an HTML rendering next to it, the two share the
logic that decides *content*, and a sender always passes the HTML as the
fallback so a refused rich message never loses the message.

Every builder returns ``(blocks, html)``. Nothing here commits or talks to
Telegram except the two ``send_*``/``edit_*`` helpers at the bottom, which the
scheduler and the handlers share.
"""

import logging
import re
from datetime import datetime
from html import escape

from services import auction_service as A
from services import rich_message as R
from services.franchise_bot_registry import COMMANDS, DOT_ALIASES, NATIVE_COMMANDS

logger = logging.getLogger(__name__)

# Telegram's ceiling for one text message. Long HTML lists are cut into parts
# under it rather than refused whole.
TEXT_LIMIT = 4096

# Rows per HTML quote in a long list, so one quote always fits one message and
# ``html_parts`` never has to cut inside it.
QUOTE_ROWS = 30

STATE_MARK = {"done": "✅", "live": "🔨", "next": "⏭", "queued": "⏳"}
STATE_WORD = {"done": "Done", "live": "Live", "next": "Next", "queued": "Queued"}


def _e(value):
    return escape(str(value if value is not None else ""))


def _money(season, lakh):
    return A.render_money(lakh, season.currency_label or "₹")


def _flag(lot):
    return "✈️" if lot.is_overseas else "🏠"


def _franchise(session, franchise_id):
    if not franchise_id:
        return None
    from models import AuctionFranchise
    return (session.query(AuctionFranchise)
            .filter(AuctionFranchise.id == franchise_id).first())


def _lot(session, lot_id):
    if not lot_id:
        return None
    from models import AuctionLot
    return session.query(AuctionLot).filter(AuctionLot.id == lot_id).first()


# ── Keyboards ────────────────────────────────────────────────────────

BID_CB = "au_bid_"
RTM_CB = "au_rtm_"
INFO_CB = "au_info_"
# 💼 My Purse / 📊 Status under every bid message: private popups, never a
# message, so any number of owners can check mid-lot without adding noise.
ME_CB = "au_me_"
# ❌ Close. Every card a command posts carries one, because a read in a live
# auction group is a message on top of the board the room is trying to read —
# and the person who asked for it is the one who should be able to take it
# away again. Owner-tagged like the card's own buttons, so a stranger cannot
# close somebody else's card, and so the tag survives a restart.
CLOSE_CB = "au_x_"
# 📊 CMU Stats. The Auction Intelligence historical-stats surface, additive and
# flag-gated: the button is only built when the auction has the module on, so a
# board with it off is byte-identical to before. Data rides in the callback as
# ``au_stat_<view>_<suffix>`` where view is c/s/h (career/seasons/history) and
# suffix is ``L<lot_id>`` (bind to the lot on the block) or ``P<base_card_id>``
# (bind to a named player, lot or no lot). A new, owner-tagged card is posted
# per press, the way /ainfo answers — the live board stays one compact button.
STAT_CB = "au_stat_"
_STAT_VIEWS = (("c", "📈 Career"), ("s", "📅 Seasons"), ("h", "💰 History"))


def stat_button(lot):
    """The single 📊 CMU Stats button for a live lot's card and board."""
    from telegram import InlineKeyboardButton
    return InlineKeyboardButton("📊 CMU Stats",
                                callback_data=f"{STAT_CB}c_L{lot.id}")


def stat_nav(suffix, active):
    """The other two stat views as one button row (no Close of its own).

    ``suffix`` is the same ``L<lot_id>`` / ``P<base_id>`` the card was opened
    with, so switching views keeps pointing at the same player. Both callers
    wrap this with :func:`with_close`, which owns the ❌ Close to the presser —
    so this helper deliberately does not add one (two Closes otherwise).
    """
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    row = [InlineKeyboardButton(label, callback_data=f"{STAT_CB}{k}_{suffix}")
           for k, label in _STAT_VIEWS if k != active]
    return InlineKeyboardMarkup([row])


def _tagged(prefix, owner_id):
    """``prefix`` with the owner written into it, and the separator to follow.

    Returns ``(data prefix, separator)``. Untagged when there is no owner, so
    a card posted before this shipped — or one where the user is unknown —
    still parses through exactly the same ``split_owner`` call.
    """
    from services.button_access import tag_owner
    tagged = tag_owner(prefix, owner_id)
    return tagged, ("_" if tagged != prefix else "")


def close_button(owner_id=None):
    """The ❌ Close button, owned by whoever asked for the card."""
    from telegram import InlineKeyboardButton
    from services.button_access import tag_owner
    return InlineKeyboardButton("❌ Close",
                                callback_data=tag_owner(CLOSE_CB, owner_id))


def with_close(markup, owner_id=None):
    """``markup`` plus a ❌ Close row — or a keyboard that is only that.

    Takes and returns a keyboard rather than being baked into each builder, so
    the views keep handing back what they are about and one caller decides
    whether this copy is somebody's to close. The pinned board is the
    deliberate exception: it belongs to the room, and a board any passer-by
    could delete is a board the auction loses mid-lot.
    """
    from telegram import InlineKeyboardMarkup
    rows = [list(row) for row in getattr(markup, "inline_keyboard", []) or []]
    rows.append([close_button(owner_id)])
    return InlineKeyboardMarkup(rows)

# The /ainfo menu. ``when`` decides whether a button is worth a slot: None is
# always, and the rest are asked of the season, because a menu offering
# 🔒 Retention to an auction that allows none is a button whose only answer is
# "not a thing here".
INFO_VIEWS = (
    ("rules", "📜 Rules", None),
    ("sets", "🗂 Sets", None),
    ("nextset", "⏭ Next Set", None),
    ("next", "👤 Next Player", None),
    ("squad", "👥 My Squad", None),
    ("purse", "💰 Purse", None),
    ("leaderboard", "🏆 Leaderboard", None),
    ("mybids", "📊 My Bids", None),
    ("retention", "🔒 Retention", lambda season: A.retention_configured(season)),
    ("retained", "📋 Retained", lambda season: A.retention_configured(season)),
    ("picks", "🆕 Picks", lambda season: A.expansion_configured(season)),
    ("sold", "✅ Sold", None),
    ("unsold", "❌ Unsold", None),
)


def _me_row():
    """💼 My Purse and 📊 Status — the popups every bid keyboard carries."""
    from telegram import InlineKeyboardButton
    return [InlineKeyboardButton("💼 My Purse", callback_data=f"{ME_CB}purse"),
            InlineKeyboardButton("📊 Status", callback_data=f"{ME_CB}lot")]


def bid_keyboard(season, lot):
    """Quick-bid buttons — the minimum and one step above it — and the popups.

    The exact amount rides in the callback data, so a button pressed after the
    price has moved bids a number that is no longer legal and is refused with
    "beaten to it" rather than quietly bidding the wrong thing.

    The second row is 💼 My Purse and 📊 Status: private popups, so checking a
    purse mid-lot costs the room nothing.
    """
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    from services.miniapp_buttons import auction_button

    switch = auction_button(season)
    switch_rows = [[switch]] if switch else []

    if lot is not None and lot.status == A.LOT_RTM_OFFERED:
        # The holder's two answers.
        if lot.rtm_stage in (A.RTM_INTENT, A.RTM_DECISION):
            # The lot AND the stage ride in the callback data, for the same
            # reason the quick-bid buttons carry the exact price: a "yes" from
            # the *intent* prompt, pressed thirty seconds late, would otherwise
            # land as a MATCH at the decision stage — signing a player for the
            # raised number when the franchise only ever agreed to the old one.
            tag = f"{RTM_CB}{lot.id}_{lot.rtm_stage}_"
            label = ("🪪 Use RTM" if lot.rtm_stage == A.RTM_INTENT
                     else f"🪪 Match {A.render_money(A.rtm_price(season, lot), season.currency_label)}")
            return InlineKeyboardMarkup([[
                InlineKeyboardButton(label, callback_data=f"{tag}yes"),
                InlineKeyboardButton("Pass", callback_data=f"{tag}no"),
            ], _me_row()] + switch_rows)
        if lot.rtm_stage == A.RTM_FINAL_OFFER:
            # The top bidder's one final raise, as a button too: the lowest
            # legal raise. Anyone else pressing it is refused by the rules.
            minimum = A.next_min_bid(season, lot)
            return InlineKeyboardMarkup([[InlineKeyboardButton(
                f"⬆️ Final raise {A.render_money(minimum, season.currency_label or '₹')}",
                callback_data=f"{BID_CB}{lot.id}_{minimum}")], _me_row()] + switch_rows)
        return None
    if lot is None or lot.status != A.LOT_ON_BLOCK:
        return InlineKeyboardMarkup(switch_rows) if switch_rows else None
    minimum = A.next_min_bid(season, lot)
    step = A.increment_for(season, minimum)
    symbol = season.currency_label or "₹"
    first = ("🎯 Open" if lot.current_bid_lakh is None else "💰 Bid")
    row = [InlineKeyboardButton(f"{first} {A.render_money(minimum, symbol)}",
                                callback_data=f"{BID_CB}{lot.id}_{minimum}")]
    if minimum + step <= 1_000_000:
        row.append(InlineKeyboardButton(
            f"➕ Bid {A.render_money(minimum + step, symbol)}",
            callback_data=f"{BID_CB}{lot.id}_{minimum + step}"))
    # 📊 CMU Stats sits under the quick-bid row only when the auction has the
    # historical-stats module on — off, this is the exact keyboard as before.
    extra = ([[stat_button(lot)]]
             if A.intel_enabled(season, "historical_stats") else [])
    return InlineKeyboardMarkup([row, _me_row()] + extra + switch_rows)


def info_keyboard(season=None, owner_id=None):
    """The /ainfo menu: every read-only view this auction has, one press each.

    ``season`` is optional so an older caller still gets the whole menu; passed,
    it drops the views this auction does not use.

    ``owner_id`` writes the asker into the callback data, which makes the card
    theirs: /ainfo is free and everything behind it is public, so a second pair
    of hands driving somebody's menu is pure noise in the one chat that has to
    stay readable — the same call the Tournament Draft's board already made.
    """
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    prefix, sep = _tagged(INFO_CB, owner_id)
    buttons = [InlineKeyboardButton(label,
                                    callback_data=f"{prefix}{sep}{key}")
               for key, label, when in INFO_VIEWS
               if when is None or season is None or when(season)]
    rows = [buttons[i:i + 3] for i in range(0, len(buttons), 3)]
    if season is not None:
        from services.miniapp_buttons import auction_button
        switch = auction_button(season)
        if switch:
            rows.append([switch])
    rows.append([close_button(owner_id)])
    return InlineKeyboardMarkup(rows)


# ── The board ────────────────────────────────────────────────────────

def _purse_rows(session, season):
    header = [R.cell(R.bold("Franchise"), header=True),
              R.cell(R.bold("Purse"), header=True, align="right"),
              R.cell(R.bold("Squad"), header=True, align="center"),
              R.cell(R.bold("✈️"), header=True, align="center"),
              R.cell(R.bold("Max bid"), header=True, align="right")]
    rows = [header]
    for franchise in A.franchises(session, season.id):
        ceiling = max(0, A.max_bid_now(season, franchise))
        kept = int(franchise.retained_count or 0)
        warning = A.squad_warning_line(session, season, franchise)
        rows.append([
            R.cell(franchise.name + (f" 🔒{kept}" if kept else "")
                   + (" · ⚠️ " + warning if warning else "")),
            R.cell(R.bold(_money(season, franchise.purse_remaining_lakh)),
                   align="right"),
            R.cell(f"{franchise.squad_size}/{season.max_squad_size}",
                   align="center"),
            R.cell(f"{A.overseas_count(session, franchise.id)}/{season.max_overseas}",
                   align="center"),
            R.cell(_money(season, ceiling), align="right"),
        ])
    return rows


def board_blocks(session, season, lot=None, *, now=None):
    """The pinned board as a rich message: the lot, the price, every purse."""
    now = now or datetime.utcnow()
    lot = lot if lot is not None else A.current_lot(session, season)
    counts = A.pool_counts(session, season.id)
    done = counts.get(A.LOT_SOLD, 0) + counts.get(A.LOT_UNSOLD, 0)

    blocks = [R.heading(f"🏟 {season.name}", size=2),
              R.paragraph([R.bold(A.status_label(season)), "  ·  ",
                           f"📊 {done}/{counts.get('total', 0)} lots resolved"
                           + (f" · 🔒 {counts['retained']} retained"
                              if counts.get("retained") else "")])]
    if lot is None:
        blocks.append(R.paragraph(R.italic("No lot is on the block.")))
    else:
        left = A.seconds_left(lot, now)
        blocks.append(R.heading(f"🔨 Lot {lot.lot_no} · {lot.name}", size=3))
        blocks.append(R.table([
            [R.cell(R.bold("⭐ Rating")), R.cell(f"{lot.rating} OVR")],
            [R.cell(R.bold("🏏 Role")), R.cell(lot.category)],
            [R.cell(R.bold(f"{_flag(lot)} Country")), R.cell(lot.country)],
            [R.cell(R.bold("🗂 Set")), R.cell(A.set_label(lot))],
            [R.cell(R.bold("🏷 Base")),
             R.cell(_money(season, lot.base_price_lakh))],
        ], bordered=True, compact=True))
        if lot.current_bid_lakh is None:
            blocks.append(R.paragraph(["💰 No bids yet — opening at ",
                                       R.bold(_money(season, lot.base_price_lakh))]))
        else:
            bidder = _franchise(session, lot.current_bidder_id)
            blocks.append(R.paragraph([
                "💰 ", R.bold(_money(season, lot.current_bid_lakh)), " — ",
                R.bold(bidder.name if bidder else "?"),
                f"  ({lot.bid_count} bid{'s' if lot.bid_count != 1 else ''})"]))
        if lot.status != A.LOT_RTM_OFFERED or lot.rtm_stage == A.RTM_FINAL_OFFER:
            minimum = A.next_min_bid(season, lot)
            blocks.append(R.paragraph([
                "➡️ Next bid: ", R.code(f"/bid {A._bid_hint(minimum)}"),
                f" ({_money(season, minimum)})"]))
        if lot.status == A.LOT_RTM_OFFERED:
            holder = A.rtm_holder(session, lot)
            who = holder.name if holder else "the previous franchise"
            price = _money(season, A.rtm_price(season, lot))
            if lot.rtm_stage == A.RTM_INTENT:
                blocks.append(R.paragraph([
                    "🪪 ", R.bold("Right To Match"), f" — {who}, use it? ",
                    R.code("/artm yes"), " / ", R.code("/artm no")]))
            elif lot.rtm_stage == A.RTM_FINAL_OFFER:
                bidder = _franchise(session, lot.current_bidder_id)
                blocks.append(R.paragraph([
                    "🪪 ", R.bold("Right To Match"),
                    f" — {who} will use it. "
                    f"{bidder.name if bidder else '?'}: one final raise, or stand."]))
            elif lot.rtm_stage == A.RTM_DECISION:
                blocks.append(R.paragraph([
                    "🪪 ", R.bold("Right To Match"),
                    f" — {who}, match at {price}? ",
                    R.code("/artm yes"), " / ", R.code("/artm no")]))
        if season.status == A.STATUS_PAUSED:
            blocks.append(R.paragraph(["⏸ ", R.bold("Paused"),
                                       " — bidding is closed."]))
        elif left is not None:
            staged = A.staged_clock(season)
            words = ({1: "⚠️ 1st warning", 2: "⚠️⚠️ 2nd warning"} if staged
                     else {1: "going once", 2: "GOING TWICE"})
            stage = ("" if lot.status == A.LOT_RTM_OFFERED else
                     words.get(A.going_stage_for(left, season), ""))
            parts = [f"⏳ {A.format_clock(left)} left"]
            if stage:
                parts += [" · ", R.bold(stage)]
            if staged and lot.status == A.LOT_ON_BLOCK:
                parts.append(f"  🔄 a bid under {staged[1]}s resets to {staged[1]}s")
            if lot.extensions_used and season.max_extensions and not staged:
                remaining = int(season.max_extensions) - int(lot.extensions_used)
                parts.append(f"  🛡 {lot.extensions_used} extension"
                             f"{'s' if lot.extensions_used != 1 else ''} used"
                             + (" · final" if remaining <= 0
                                else f" · {remaining} left"))
            blocks.append(R.paragraph(parts))
    for franchise in A.franchises(session, season.id):
        warning = A.squad_warning_line(session, season, franchise, urgent_only=True)
        if warning:
            blocks.append(R.paragraph(["⚠️ ", R.bold(franchise.name), ": ", warning]))
    blocks.append(R.divider())
    # Team purses fold away behind a tap: the board is re-posted on every
    # lot, and a table of every purse was most of its height. /apurse and
    # the 💼 My Purse popup still answer in full.
    blocks.append(R.details(R.bold("💼 Team Purses — tap to expand"),
                            [R.table(_purse_rows(session, season), bordered=True,
                                     striped=True, compact=True)]))
    blocks.append(R.footer(["Bid with ", R.code("/bid"), " · views: ",
                            R.code("/ainfo"), " · ", R.code("/arules"), " · ",
                            R.code("/asets"), " · ", R.code("/asquad")]))
    return blocks


def board_html(session, season, lot=None, *, now=None):
    """The HTML board, plus the footer that points at the team views."""
    body = A.render_board(session, season, lot, now=now)
    return (body + "\n\n<i>Views:</i> <code>/ainfo</code> · <code>/arules</code> "
            "· <code>/asets</code> · <code>/asquad</code> · "
            "<code>/asoldlist</code>")


# ── The lot card ─────────────────────────────────────────────────────

def lot_caption(session, season, lot):
    """The caption on a new lot's player card. HTML, under the 1024 limit."""
    lines = [f"🔨 <b>LOT {lot.lot_no} · {_e(lot.name).upper()}</b>",
             "<blockquote>"
             f"⭐ <b>{lot.rating}</b> OVR · {_e(lot.category)}\n"
             f"{_flag(lot)} {_e(lot.country)}"
             + (f" · {_e(lot.version)}" if lot.version and lot.version != "Base" else "")
             + f"\n🗂 Set: <b>{_e(A.set_label(lot))}</b>"
             + (f" · re-listed ×{lot.times_unsold}" if lot.times_unsold else "")
             + "</blockquote>",
             f"💰 Base price: <b>{_money(season, lot.base_price_lakh)}</b>",
             f"➡️ Open with <code>/bid {A._bid_hint(A.next_min_bid(season, lot))}</code>"]
    # One compact CMU history line, only when the module is on — kept to a
    # single line so the board stays readable; the 📊 CMU Stats button opens the
    # detail. Fail-soft: a stats hiccup must never break the lot card.
    if A.intel_enabled(season, "historical_stats"):
        try:
            from services import auction_intel as AI
            lines.append(AI.compact_line(session, AI.resolve_for_lot(session, lot)))
        except Exception:
            logger.debug("auction: compact CMU line failed", exc_info=True)
    holder = A.rtm_holder(session, lot) if A.rtm_configured(season) else None
    if holder is not None:
        lines.append(f"🪪 <i>{_e(holder.name)} hold a Right To Match on him.</i>")
    return "\n".join(lines)


# ── Announcements ────────────────────────────────────────────────────

def _outbid(session, lot, amount):
    """The franchise and bid this one beat — the standing bid just below it."""
    from models import AuctionBid
    if lot is None or amount is None:
        return None, None
    prev = (session.query(AuctionBid)
            .filter(AuctionBid.lot_id == lot.id,
                    AuctionBid.is_void.is_(False),
                    AuctionBid.amount_lakh < amount)
            .order_by(AuctionBid.amount_lakh.desc(), AuctionBid.id.desc())
            .first())
    if prev is None:
        return None, None
    return _franchise(session, prev.franchise_id), prev.amount_lakh


def bid_burst_html(session, season, events, *, now=None):
    """One "💥 New Bid" message for every bid that landed inside one tick.

    TeleAuction's shape — who bid, how much, whom they outbid, how long is
    left, what beats it — in three short lines, because the message this is
    sent with carries the quick-bid buttons and is the one the room is
    actually looking at.
    """
    steps = []
    lot = None
    for event in events:
        detail = A._loads(event.detail_json, {})
        amount = detail.get("amount_lakh")
        franchise = _franchise(session, event.franchise_id)
        name = franchise.name if franchise else "?"
        steps.append((name, amount, event.by_admin))
        lot = lot or _lot(session, event.lot_id)
    admin = lambda s: " <i>(admin)</i>" if s[2] else ""
    player = f" · {_e(lot.name)}" if lot is not None else ""
    if len(steps) == 1:
        step = steps[0]
        lines = [f"💥 <b>{_e(step[0])}</b> bids <b>{_money(season, step[1])}</b>"
                 f"{admin(step)}{player}"]
        try:
            beaten, beaten_at = _outbid(session, lot, step[1])
        except Exception:
            beaten, beaten_at = None, None
        if beaten is not None and beaten.name != step[0]:
            lines.append(f"⬆️ Outbids {A.owner_tag(session, beaten)} "
                         f"({_money(season, beaten_at)})")
        elif beaten is None:
            lines.append("🎯 Opening bid!")
    else:
        trail = " → ".join(f"<b>{_e(s[0])}</b> <code>{_money(season, s[1])}</code>"
                           f"{admin(s)}" for s in steps[-6:])
        more = f"<i>+{len(steps) - 6} earlier</i> → " if len(steps) > 6 else ""
        lines = [f"💥 {more}{trail} <i>leads</i>{player}"]
    reset_to = A._loads(events[-1].detail_json, {}).get("reset_to") if events else None
    if reset_to:
        lines.append(f"🔄 Clock back to <b>{int(reset_to)}s</b>")
    if lot is not None and lot.status == A.LOT_ON_BLOCK:
        left = A.seconds_left(lot, now)
        tail = []
        if left is not None and left > 0:
            tail.append(f"⏳ {A.format_clock(left)} left")
        tail.append(f"next <code>/bid {A._bid_hint(A.next_min_bid(season, lot))}</code>")
        lines.append(" · ".join(tail))
    return "\n".join(lines)


def event_html(session, season, event):
    """The richer announcement for an event, or its stored headline."""
    try:
        kind = event.kind
        lot = _lot(session, event.lot_id)
        franchise = _franchise(session, event.franchise_id)
        if kind == "lot_sold" and lot is not None:
            buyer = franchise or _franchise(session, lot.sold_to_id)
            price = lot.sold_price_lakh
            bids = int(lot.bid_count or 0)
            base = int(lot.base_price_lakh or 0)
            price_line = f"💰 <b>{_money(season, price)}</b>"
            if base and price and price > base:
                times = price / base
                price_line += (f" · {times:.1f}× base".replace(".0×", "×"))
            player_lines = [f"{_flag(lot)} <b>{_e(lot.name)}</b>",
                            f"⭐ {lot.rating} OVR · {_e(lot.category)} · "
                            f"{_e(lot.country)}",
                            price_line,
                            "🏆 " + A.owner_tag(session, buyer,
                                               by_tg_id=A.winning_bidder(session, lot))
                            + (f" · 🔥 {bids} bid{'s' if bids != 1 else ''}"
                               if bids else "")]
            lines = ["🔨 <b>SOLD!</b> ✅",
                     "<blockquote>" + "\n".join(player_lines) + "</blockquote>"]
            if buyer is not None:
                spent = sum(int(l.sold_price_lakh or 0)
                            for l in A.squad(session, buyer.id))
                ceiling = max(0, A.max_bid_now(season, buyer))
                lines.append(
                    f"📊 <b>{_e(buyer.name)}</b> — tap to expand\n"
                    f"<blockquote expandable>"
                    f"👛 Purse left: <b>{_money(season, buyer.purse_remaining_lakh)}</b>"
                    f" · 🎯 Max bid: {_money(season, ceiling)}\n"
                    f"👥 Players: {buyer.squad_size}/{season.max_squad_size}"
                    f" · 💸 Spent: {_money(season, spent)}</blockquote>")
            return "\n".join(lines)
        if kind == "lot_unsold" and lot is not None:
            where = f"<i>Moves to the {_e(A.UNSOLD_SET)} set.</i>"
            return (f"❌ <b>UNSOLD</b> — {_flag(lot)} {_e(lot.name)} "
                    f"({lot.rating} OVR · base {_money(season, lot.base_price_lakh)})\n"
                    f"No bids received. {where}")
        if kind == "published":
            rows = [f"• {A.owner_tag(session, f)} — "
                    f"{len(A.squad(session, f.id))} players"
                    for f in A.franchises(session, season.id)]
            return (event.headline + "\n<blockquote>"
                    + "\n".join(rows) + "</blockquote>\n"
                    "<i>Each squad belongs to its owner — tournaments on this "
                    "league inherit them.</i>")
        if kind == "retained" and lot is not None:
            return (f"🔒 <b>RETAINED</b>\n<blockquote><b>{_e(lot.name)}</b> stays "
                    f"with {A.owner_tag(session, franchise)} for "
                    f"<b>{_money(season, lot.sold_price_lakh)}</b></blockquote>")
        if kind.startswith("sim_"):
            return sim_html(season, event)
    except Exception:
        logger.debug("auction: rich event render failed", exc_info=True)
    return event.headline


# ── /afinish playback ────────────────────────────────────────────────

_SIM_ROLE = {"Batsman": "BAT", "Bowler": "BOWL", "All Rounder": "AR",
             "All-rounder": "AR", "Wicket Keeper": "WK"}
_SIM_ROLE_ORDER = ("Wicket Keeper", "Batsman", "All Rounder", "All-rounder",
                   "Bowler")


def _sim_role(role):
    return _SIM_ROLE.get(role or "", _e(role or "?"))


def _sim_lot_lines(season, entry, *, compact=False):
    """One simulated lot: who he is, the last few bids, where he went."""
    flag = "✈️" if entry.get("overseas") else "🏠"
    head = (f"#{entry['lot_no']} {flag} <b>{_e(entry['name'])}</b> "
            f"⭐{entry.get('rating')} · {_sim_role(entry.get('role'))}")
    outcome = entry.get("outcome")
    if outcome == "unsold":
        tail = (f"❌ <b>UNSOLD</b> · base {_money(season, entry.get('base'))}")
        return [head, tail] if not compact else [f"{head} — {tail}"]
    price = int(entry.get("price") or 0)
    base = int(entry.get("base") or 0)
    times = (f" · {price / base:.1f}× base".replace(".0×", "×")
             if base and price > base else "")
    if outcome == "rtm":
        tail = (f"🪪 <b>RTM!</b> {_e(entry.get('team'))} match "
                f"{_e(entry.get('rtm_from'))} — <b>{_money(season, price)}</b>")
    elif entry.get("standing"):
        tail = (f"🔨 <b>SOLD</b> to {_e(entry.get('team'))} at the standing bid "
                f"— <b>{_money(season, price)}</b>")
    else:
        tail = (f"🔨 <b>SOLD</b> to {_e(entry.get('team'))} — "
                f"<b>{_money(season, price)}</b>{times}")
    if compact:
        return [f"{head}\n   {tail}"]
    lines = [head]
    trail = entry.get("trail") or []
    if len(trail) > 1 or (trail and outcome == "rtm"):
        steps = " → ".join(f"{_e(team)} {_money(season, amount)}"
                           for team, amount in trail)
        more = int(entry.get("bids") or 0) - len(trail)
        lines.append(("… " if more > 0 else "") + steps)
    lines.append(tail + (f" · 🔥 {entry['bids']} bids"
                         if int(entry.get("bids") or 0) > 1 else ""))
    return lines


def _sim_squad(season, detail):
    players = detail.get("players") or []
    by_role = {}
    for player in players:
        by_role.setdefault(player.get("role") or "?", []).append(player)
    order = [r for r in _SIM_ROLE_ORDER if r in by_role]
    order += sorted(r for r in by_role if r not in order)
    rows = []
    for role in order:
        names = ", ".join(
            f"{_e(p['name'])}{' ✈️' if p.get('overseas') else ''} "
            f"({p.get('rating')}"
            + (f", {_money(season, p['price'])}" if p.get("price") else
               (", free" if p.get("how") == A.ACQ_AUTOFILL else ""))
            + ")"
            for p in by_role[role])
        rows.append(f"<b>{_sim_role(role)}</b>: {names}")
    return rows


def sim_html(season, event):
    """The ``/afinish`` playback, one message per ``sim_*`` event."""
    detail = A._loads(event.detail_json, {}) or {}
    kind = event.kind[len("sim_"):]
    if kind == "intro":
        rows = [f"• {_e(t['name'])} — {t['size']} players · "
                f"{_money(season, t['purse'])}" for t in detail.get("teams", [])]
        return ("⏩ <b>FAST-FORWARD</b> — the rest of the auction is being "
                "simulated\n"
                f"<b>{_e(detail.get('season', season.name))}</b> · "
                f"{detail.get('lots', 0)} lots left · squads "
                f"{detail.get('min')}–{detail.get('max')}\n"
                "<blockquote>" + "\n".join(rows) + "</blockquote>\n"
                "<i>Every team bids by its needs, its purse and the rules. "
                "Sit back…</i>")
    if kind == "set":
        return (f"📦 <b>Next set: {_e(detail.get('set'))}</b> — "
                f"{detail.get('count')} players")
    if kind == "lot":
        lines = _sim_lot_lines(season, detail)
        if detail.get("total"):
            lines.append(f"<i>Lot {detail['index']}/{detail['total']}</i>")
        return "\n".join(lines)
    if kind == "batch":
        chunks = ["\n".join(_sim_lot_lines(season, e, compact=True))
                  for e in detail.get("lots", [])]
        return "🔨 <b>Lots</b>\n" + "\n".join(chunks)
    if kind == "accel":
        return (f"⚡ <b>ACCELERATED ROUND</b> — {detail.get('count')} unsold "
                f"players go round once more at base price.")
    if kind == "team_done":
        return (f"✅ <b>{_e(detail.get('team'))}</b> have their minimum squad — "
                f"{detail.get('size')}/{detail.get('min')} "
                f"(max {detail.get('max')}) · "
                f"{_money(season, detail.get('purse'))} left")
    if kind == "team":
        owed = detail.get("owed") or {}
        status = ("✅ complete" if detail.get("size", 0) >= detail.get("min", 0)
                  and not owed else "⚠️ short")
        lines = [f"🏏 <b>{_e(detail.get('team'))}</b> — {status}",
                 f"👥 {detail.get('size')}/{detail.get('min')}–{detail.get('max')}"
                 f" · ✈️ {detail.get('overseas')}/{detail.get('max_overseas')}"
                 f" · 👛 {_money(season, detail.get('purse'))} left"]
        if owed:
            lines.append("Still owed: " + ", ".join(
                f"{_e(role)} ×{n}" for role, n in owed.items()))
        text = "\n".join(lines) + ("\n<blockquote expandable>"
                                   + "\n".join(_sim_squad(season, detail))
                                   + "</blockquote>")
        return text if len(text) < TEXT_LIMIT - 96 else "\n".join(lines)
    if kind == "outro":
        lines = ["🏁 <b>AUCTION COMPLETE</b> — every squad is final",
                 f"🔨 {detail.get('sold', 0) + detail.get('accel_sold', 0)} sold"
                 f" · 🪪 {detail.get('rtm', 0)} RTM"
                 f" · 🎁 {detail.get('autofilled', 0)} free"
                 f" · ❌ {detail.get('unsold', 0)} unsold"]
        buys = detail.get("top_buys") or []
        if buys:
            lines.append("\n💎 <b>Top buys</b>")
            lines += [f"{i}. {_e(b['name'])} → {_e(b['team'])} "
                      f"({_money(season, b['price'])})"
                      for i, b in enumerate(buys, 1)]
        teams = sorted(detail.get("teams") or [],
                       key=lambda t: -int(t.get("spent") or 0))
        if teams:
            lines.append("\n📊 <b>Squads</b>")
            lines += [f"{'✅' if t.get('complete') else '⚠️'} {_e(t['name'])} — "
                      f"{t['size']} players · spent {_money(season, t['spent'])}"
                      f" · {_money(season, t['purse'])} left" for t in teams]
        lines.append("\n<i>An admin can publish the squads with "
                     "<code>/apublish</code>.</i>")
        return "\n".join(lines)
    return event.headline


def warning_html(session, season, lot, stage, left):
    """The staged clock's 1st / 2nd warning: who he is going to, and for how much."""
    label = ("⚠️ <b>1st warning</b>" if stage == 1
             else "⚠️⚠️ <b>2nd warning</b>")
    secs = f"⏳ <b>{max(1, int(round(left)))}s</b> left"
    name = _e(lot.name or "?")
    if lot.current_bidder_id is None:
        return (f"{label} — <b>{name}</b> is going <b>UNSOLD</b>\n"
                f"No bids yet · base {_money(season, lot.base_price_lakh)}\n"
                f"{secs} · open with <code>/bid</code>")
    team = _franchise(session, lot.current_bidder_id)
    price = _money(season, lot.current_bid_lakh)
    head = (f"{label} — Selling <b>{name}</b> to "
            f"{A.owner_tag(session, team)} for <b>{price}</b>")
    try:
        holder, _ = A.rtm_available(session, season, lot)
    except Exception:
        holder = None
    if holder is not None:
        head += (f"\n<i>…then {A.owner_ping(holder)} may use a Right To "
                 f"Match</i>")
    nxt = A._bid_hint(A.next_min_bid(season, lot))
    staged = A.staged_clock(season)
    reset = (f"\n🔄 A bid now puts the clock back to {staged[1]}s"
             if staged else "")
    return f"{head}\n{secs} · beat it with <code>/bid {nxt}</code>{reset}"


# ── Team views ───────────────────────────────────────────────────────

def _squad_blocks(season, data):
    from html import unescape
    import re
    from services import auction_squad_report as REPORT
    blocks = [R.heading(f"👥 {data['team'].name}", size=2)]
    for line in REPORT.summary_lines(season, data)[1:]:
        blocks.append(R.paragraph(unescape(re.sub(r'</?(?:b|i)>', '', line))))
    if not data['players']:
        blocks.append(R.paragraph(R.italic("Nobody signed yet.")))
    for category, players in data['groups']:
        blocks.append(R.heading(f"{category} ({len(players)})", size=3))
        table = [[R.cell(R.bold(label), header=True) for label in
                  ('Player / version', 'Category', 'OVR', 'BAT', 'BOWL', 'Price')]]
        for player in players:
            icon = (A.acquisition_icon(player) + A.trade_mark(player, data['traded'])).strip()
            table.append([R.cell(f"{_flag(player)} {player.name} [{player.version or 'Base'}] {icon}"),
                          R.cell(player.category or 'Other'),
                          *[R.cell(REPORT.rating(player, attr), align='right')
                            for attr in ('rating', 'bat_rating', 'bowl_rating')],
                          R.cell(_money(season, player.sold_price_lakh), align='right')])
        blocks.append(R.table(table, bordered=True, striped=True, compact=True))
    if data['rights']:
        blocks.append(R.heading('Unretained squad rights — not signed', size=3))
        for category, players in data['rights']:
            blocks.append(R.paragraph(R.bold(f"{category} ({len(players)})")))
            table = [[R.cell(R.bold(label), header=True) for label in
                      ('Player / version', 'Category', 'OVR', 'BAT', 'BOWL')]]
            for player in players:
                table.append([R.cell(f"{player.name} [{player.version or 'Base'}]"),
                              R.cell(player.category or 'Other'),
                              *[R.cell(REPORT.rating(player, attr), align='right')
                                for attr in ('rating', 'bat_rating', 'bowl_rating')]])
            blocks.append(R.table(table, bordered=True, compact=True))
        blocks.append(R.paragraph(R.italic('Rights are excluded from signed squad counts and contract totals.')))
    return blocks


def squad_view(session, season, franchise):
    """The full squad by category, with all three ratings and current finances."""
    from services import auction_squad_report as REPORT
    data = REPORT.team_data(session, season, franchise)
    blocks = _squad_blocks(season, data)
    blocks.append(R.footer('🔒 retained · 🪪 RTM · 🆕 draft · 🎁 auto-filled · 🔁 traded'))
    return blocks, REPORT.render_team(season, data)


def teams_summary_view(session, season, franchise=None):
    from services import auction_squad_report as REPORT
    teams = [franchise] if franchise is not None else A.franchises(session, season.id)
    data = [REPORT.team_data(session, season, team) for team in teams]
    heading = f"📋 {season.name} — team summaries"
    blocks = [R.heading(heading, size=2)]
    table = [[R.cell(R.bold(label), header=True) for label in
              ('Team', 'Players', 'Used (net)', 'Left', 'Max bid')]]
    lines = [f'<b>{_e(heading)}</b>']
    for entry in data:
        team = entry['team']
        table.append([R.cell(team.name), R.cell(f"{entry['count']}/{season.max_squad_size}"),
                      R.cell(_money(season, entry['used'])), R.cell(_money(season, entry['left'])),
                      R.cell(_money(season, entry['max_bid']))])
        lines.append(f"{_e(team.name)} · {entry['count']}/{season.max_squad_size} players · "
                     f"used {_money(season, entry['used'])} · left {_money(season, entry['left'])}")
    blocks.append(R.table(table, bordered=True, striped=True, compact=True))
    if not data:
        lines.append('No teams configured yet.')
        blocks.append(R.paragraph('No teams configured yet.'))
    for entry in data:
        blocks.extend(_squad_blocks(season, entry))
        lines.append('\n' + REPORT.render_team(season, entry))
    note = 'Net purse use includes trade cash and purse adjustments; current contract value is shown separately.'
    blocks.append(R.footer(note))
    lines.append('\n<i>' + note + '</i>')
    return blocks, '\n'.join(lines)



def purses_view(session, season):
    blocks = [R.heading(f"💰 {season.name} — purses", size=2),
              R.table(_purse_rows(session, season), bordered=True,
                      striped=True, compact=True)]
    if A.rtm_configured(season):
        blocks.append(R.paragraph(
            "🪪 Right To Match left: " + ", ".join(
                f"{f.name} {A.rtm_cards_left(f)}"
                for f in A.franchises(session, season.id))))
    return blocks, A.render_purses(session, season)


MEDALS = ("🥇", "🥈", "🥉")


def leaderboard_view(session, season):
    """🏆 Who has spent most, who has the most players, and each one's big buy."""
    board = []
    for franchise in A.franchises(session, season.id):
        rows = A.squad(session, franchise.id)
        spent = sum(int(l.sold_price_lakh or 0) for l in rows)
        top = max(rows, key=lambda l: int(l.sold_price_lakh or 0), default=None)
        board.append((spent, len(rows), franchise, top))
    board.sort(key=lambda r: (-r[0], -r[1], r[2].name.lower()))

    header = [R.cell(R.bold("#"), header=True, align="center"),
              R.cell(R.bold("Franchise"), header=True),
              R.cell(R.bold("Spent"), header=True, align="right"),
              R.cell(R.bold("Players"), header=True, align="center"),
              R.cell(R.bold("Purse left"), header=True, align="right"),
              R.cell(R.bold("Top buy"), header=True)]
    table = [header]
    lines = [f"🏆 <b>{_e(season.name)} — Leaderboard</b>"]
    for i, (spent, count, franchise, top) in enumerate(board, start=1):
        rank = MEDALS[i - 1] if i <= len(MEDALS) else f"#{i}"
        top_text = (f"{_short(top.name)} {_money(season, top.sold_price_lakh)}"
                    if top is not None else "—")
        table.append([R.cell(rank, align="center"),
                      R.cell(franchise.name),
                      R.cell(R.bold(_money(season, spent)), align="right"),
                      R.cell(f"{count}/{season.max_squad_size}", align="center"),
                      R.cell(_money(season, franchise.purse_remaining_lakh),
                             align="right"),
                      R.cell(top_text)])
        lines.append(f"{rank} <b>{_e(franchise.name)}</b> — spent "
                     f"<b>{_money(season, spent)}</b> · 👥 {count}/"
                     f"{season.max_squad_size} · 👛 "
                     f"{_money(season, franchise.purse_remaining_lakh)} left"
                     + (f"\n   🌟 {_e(top.name)} {_money(season, top.sold_price_lakh)}"
                        if top is not None else ""))
    if not board:
        lines.append("<i>No franchises yet.</i>")
    blocks = [R.heading(f"🏆 {season.name} — Leaderboard", size=2)]
    if board:
        blocks.append(R.table(table, bordered=True, striped=True, compact=True))
    else:
        blocks.append(R.paragraph(R.italic("No franchises yet.")))
    return blocks, "\n".join(lines)


def mybids_view(session, season, franchise):
    """📊 Every player this franchise has bid on: its top bid, and how it ended."""
    from sqlalchemy import func
    from models import AuctionBid
    rows = (session.query(AuctionBid.lot_id,
                          func.max(AuctionBid.amount_lakh),
                          func.count(AuctionBid.id))
            .filter(AuctionBid.season_id == season.id,
                    AuctionBid.franchise_id == franchise.id,
                    AuctionBid.is_void.is_(False))
            .group_by(AuctionBid.lot_id).all())
    entries = []
    for lot_id, top, count in rows:
        lot = _lot(session, lot_id)
        if lot is None:
            continue
        if lot.status == A.LOT_SOLD and lot.sold_to_id == franchise.id:
            state = "🟢 Won"
        elif lot.status in (A.LOT_ON_BLOCK, A.LOT_RTM_OFFERED):
            state = ("🔨 Leading" if lot.current_bidder_id == franchise.id
                     else "🔨 Outbid")
        elif lot.status == A.LOT_SOLD:
            buyer = _franchise(session, lot.sold_to_id)
            state = f"🔴 Lost to {buyer.name if buyer else '?'}"
        else:
            state = "🔴 Lost"
        entries.append((lot, int(top or 0), int(count or 0), state))
    entries.sort(key=lambda e: (e[0].lot_no or 0))
    won = sum(1 for e in entries if e[3].startswith("🟢"))

    header = [R.cell(R.bold("Player"), header=True),
              R.cell(R.bold("Your top bid"), header=True, align="right"),
              R.cell(R.bold("Bids"), header=True, align="center"),
              R.cell(R.bold("Result"), header=True)]
    table = [header] + [[R.cell(f"{_flag(lot)} {lot.name}"),
                         R.cell(_money(season, top), align="right"),
                         R.cell(str(count), align="center"),
                         R.cell(state)] for lot, top, count, state in entries]
    summary = (f"{len(entries)} player{'s' if len(entries) != 1 else ''} bid on"
               f" · 🟢 {won} won · 🔴 {len(entries) - won} not won")
    blocks = [R.heading(f"📊 {franchise.name} — bid history", size=2),
              R.paragraph(summary)]
    lines = [f"📊 <b>{_e(franchise.name)} — bid history</b>", summary, ""]
    if entries:
        blocks.append(R.table(table[:QUOTE_ROWS + 1], bordered=True,
                              striped=True, compact=True))
        lines += [f"• <b>{_e(lot.name)}</b> — {_money(season, top)} {state}"
                  for lot, top, count, state in entries]
    else:
        blocks.append(R.paragraph(R.italic("No bids yet.")))
        lines.append("<i>No bids yet.</i>")
    return blocks, "\n".join(lines)


# ── Before a lot opens ───────────────────────────────────────────────
#
# Everything in this section is readable by anyone, and every one of them is
# at its most useful *before* the auction starts. A franchise works out what
# its purse can reach against numbers it has to be able to see first: the
# squad caps, the reserve the reachability rule holds back, the bid ladder,
# how long a lot stays on the block, what retention already cost it. Those
# lived only on the website's setup page and behind two admin-only commands —
# which, for the people actually doing the bidding, is the same as not
# existing. `/arules`, `/aretlock` and `/apicks` are the same facts, in the
# room, before they matter rather than after.


def retention_window_text(season, now=None):
    """Retention's window in one phrase — open, closing, or long shut.

    The deadline is enforced lazily (nothing sweeps while a season is in
    setup), so a window nobody can see is one that only ever announces itself
    by refusing somebody. Printed on the rules card, on the retention card and
    in the /ainfo summary for exactly that reason.
    """
    if A.retention_locked(season):
        return "🔒 Closed"
    left = A.retention_seconds_left(season, now)
    if left is None:
        return "🔓 Open — no deadline set"
    if left > 0:
        return f"🔓 Open — closes in {A.format_clock(left)}"
    return f"🔒 Closed — the deadline passed {A.format_clock(-left)} ago"


def rules_view(session, season):
    """📜 Every number that decides what a franchise may do.

    One card rather than seven commands: an owner reading this has not bid yet
    and does not know which number they are missing, so the answer to "what
    are the rules" has to be all of them.
    """
    symbol = season.currency_label or "₹"
    counts = A.pool_counts(session, season.id)
    field = A.franchises(session, season.id)
    sets = A.queued_sets(session, season)
    minimums = A.role_minimums(season)

    blocks = [R.heading(f"📜 {season.name} — the rules", size=2),
              R.paragraph([R.bold(A.status_label(season)), " · ",
                           f"{len(field)} franchise{'s' if len(field) != 1 else ''}"
                           f" · {counts.get('total', 0)} lots in {len(sets)} "
                           f"set{'s' if len(sets) != 1 else ''}"])]
    lines = [f"📜 <b>{_e(season.name)} — the rules</b>",
             f"{A.status_label(season)} · {len(field)} franchises · "
             f"{counts.get('total', 0)} lots in {len(sets)} sets", ""]

    # ── Money and the squad ──
    purse = A.render_money(season.opening_purse_lakh, symbol)
    floor = A.render_money(season.min_base_price_lakh, symbol)
    money = [
        R.paragraph(["💰 Opening purse: ", R.bold(purse)]),
        R.paragraph(["👥 Squad: ", R.bold(f"{season.min_squad_size}–"
                                         f"{season.max_squad_size}"),
                     " players"]),
        R.paragraph(["✈️ Overseas: ", R.bold(f"{season.min_overseas or 0}–{season.max_overseas}"),
                     f" — anyone not from {season.home_country}"]),
    ]
    body = [f"💰 Opening purse: <b>{purse}</b>",
            f"👥 Squad: <b>{season.min_squad_size}–{season.max_squad_size}</b> players",
            f"✈️ Overseas: <b>{season.min_overseas or 0}–{season.max_overseas}</b> — anyone not "
            f"from {_e(season.home_country)}"]
    if minimums:
        need = ", ".join(f"{role} ×{n}" for role, n in sorted(minimums.items()))
        money.append(R.paragraph(["🧩 Every squad needs: ", R.bold(need)]))
        body.append(f"🧩 Every squad needs: <b>{_e(need)}</b>")
    # The other end of the same rule, and the one a bid actually meets: a
    # franchise at a role's ceiling is refused outright rather than steered.
    ceilings = A.role_maximums(season)
    if ceilings:
        caps = ", ".join(f"{role} ≤{n}" for role, n in sorted(ceilings.items()))
        money.append(R.paragraph(["🚧 No squad may exceed: ", R.bold(caps)]))
        body.append(f"🚧 No squad may exceed: <b>{_e(caps)}</b>")
    # The rating rule: "at least N players rated X or lower" in a finished
    # squad, enforced as reachability like the role minimums above.
    rating_line = A.rating_rule_line(season)
    if rating_line:
        money.append(R.paragraph(["⭐ Rating rule: ", R.bold(rating_line)]))
        body.append(f"⭐ Rating rule: <b>{_e(rating_line)}</b>")
    reserve = (f"🎯 A franchise may never bid its way out of filling that "
               f"minimum: {floor} is held back for every slot it still has to "
               f"fill. That is the max bid the board prints — it is not a "
               f"suggestion, a bid above it is refused.")
    money.append(R.paragraph(R.italic(reserve)))
    body.append(f"<i>{reserve}</i>")
    blocks.append(R.details(R.bold("💰 Money and the squad"), money, is_open=True))
    lines.append("<b>💰 Money and the squad</b>")
    lines += body
    lines.append("")

    # ── The clock ──
    clock = [R.paragraph(["⏱ A lot stays on the block for ",
                          R.bold(f"{season.bid_seconds}s"),
                          " — every bid restarts it."]),
             R.paragraph(["🛡 Anti-snipe: a bid with ",
                          R.bold(f"{season.snipe_window_seconds}s"),
                          " or less left pushes the clock back to ",
                          R.bold(f"{season.snipe_extend_seconds}s"),
                          f", up to {season.max_extensions} times a lot."])]
    staged = A.staged_clock(season)
    if staged is not None:
        open_s, reset, warn1, warn2, count = staged
        steps = [f"🟢 A lot opens with {open_s}s.",
                 f"🔄 A bid with less than {reset}s left puts the clock back "
                 f"to {reset}s — as often as it takes.",
                 f"⚠️ 1st warning at {warn1}s, ⚠️⚠️ 2nd warning at {warn2}s: "
                 f"“Selling X to Team for ₹…”.",
                 (f"⏳ The last {count} seconds are counted down, then SOLD."
                  if count else "⏳ SOLD at 0 — no final count.")]
        clock = [R.paragraph(step) for step in steps]
    blocks.append(R.details(R.bold("⏱ The clock"), clock))
    lines.append("<b>⏱ The clock</b>")
    if staged is not None:
        lines += steps
    else:
        lines.append(f"⏱ A lot stays on the block for <b>{season.bid_seconds}s</b> "
                     f"— every bid restarts it.")
        lines.append(f"🛡 Anti-snipe: a bid with <b>{season.snipe_window_seconds}s</b>"
                     f" or less left pushes the clock back to "
                     f"<b>{season.snipe_extend_seconds}s</b>, up to "
                     f"{season.max_extensions} times a lot.")
    lines.append("")

    # ── The room ──
    # Only when it is on. The rule is "this group is the auction's group while
    # it runs"; saying so where it is NOT true would just be a paragraph of
    # rules card describing a lock nobody has.
    if A.focus_mode_on(season):
        focus = ("🎯 While this auction is live or paused, this group answers "
                 "auction commands and nothing else — the board is what the "
                 "room needs to be able to read. Every other command still "
                 "works in a DM with me, and talking is never blocked.")
        blocks.append(R.details(R.bold("🎯 In the group"),
                                [R.paragraph(focus)]))
        lines.append("<b>🎯 In the group</b>")
        lines.append(focus)
        lines.append("")

    # ── The two ladders ──
    header = [R.cell(R.bold("Rating"), header=True),
              R.cell(R.bold("Base price"), header=True, align="right")]
    rows, ladder_lines = [header], []
    for row in A.base_price_rules(season):
        # The band is the one the admin typed — ``base_price_rules`` has
        # already filled in the top of a rung left open, so this never has to
        # work it out from the neighbours and can never disagree with the
        # price the pool builder stamps.
        band = (A.render_rating_band(row) + " OVR" if row["min_rating"]
                else "everyone else")
        price = A.render_money(row["base_lakh"], symbol)
        rows.append([R.cell(band), R.cell(price, align="right")])
        ladder_lines.append(f"{band} → <b>{price}</b>")
    blocks.append(R.details(R.bold("🏷 Base prices"),
                            [R.table(rows, bordered=True, compact=True)]))
    lines.append("<b>🏷 Base prices</b>")
    lines += ladder_lines
    lines.append("")

    header = [R.cell(R.bold("Standing price"), header=True),
              R.cell(R.bold("Least raise"), header=True, align="right")]
    rows, step_lines = [header], []
    for row in A.increment_rules(season):
        ceiling = row["upto_lakh"]
        where = (f"under {A.render_money(ceiling, symbol)}" if ceiling > 0
                 else "above that")
        step = "+" + A.render_money(row["step_lakh"], symbol)
        rows.append([R.cell(where), R.cell(step, align="right")])
        step_lines.append(f"{where} → <b>{step}</b>")
    ladder_note = ("A bare /bid bids the next minimum — the number the bot "
                   "just printed.")
    if not A.direct_bids_on(season):
        ladder_note += (" Direct bids are OFF in this auction: every raise is "
                        "one step, so a typed amount is refused. Send /bid on "
                        "its own, or tap the board.")
    # One rule the room meets only by being refused by it, so it is printed
    # with the ladder it belongs to rather than left to the refusal.
    hands = ("🙋 One pair of hands per franchise per lot: whoever bids first "
             "for a side holds that lot, and the next lot is open to either "
             "an owner or a co-owner again.")
    blocks.append(R.details(R.bold("📈 Bid increments"),
                            [R.table(rows, bordered=True, compact=True),
                             R.paragraph(R.italic(ladder_note)),
                             R.paragraph(hands)]))
    lines.append("<b>📈 Bid increments</b>")
    lines += step_lines
    lines.append(f"<i>{_e(ladder_note)}</i>")
    lines.append(_e(hands))
    lines.append("")

    # ── Retention, RTM, the expansion picks ──
    if A.retention_configured(season):
        slabs = ", ".join(A.render_money(r["price_lakh"], symbol)
                          for r in A.retention_price_rules(season))
        keep = [R.paragraph([R.bold(retention_window_text(season))]),
                R.paragraph(["Up to ", R.bold(str(season.max_retentions)),
                             " per franchise"
                             + (f", at least {season.min_retentions}"
                                if season.min_retentions else "")]),
                R.paragraph(f"Ladder: {slabs}")]
        keep_lines = [f"<b>{retention_window_text(season)}</b>",
                      f"Up to <b>{season.max_retentions}</b> per franchise"
                      + (f", at least {season.min_retentions}"
                         if season.min_retentions else ""),
                      f"Ladder: {slabs}"]
        if season.retention_max_spend_lakh is not None:
            budget = A.render_money(season.retention_max_spend_lakh, symbol)
            keep.append(R.paragraph(f"Budget: {budget}"))
            keep_lines.append(f"Budget: {budget}")
        keep.append(R.paragraph(R.italic(
            "What a franchise keeps comes off the top of its purse. /aretlock "
            "shows who has kept whom.")))
        keep_lines.append("<i>What a franchise keeps comes off the top of its "
                          "purse — /aretlock shows who has kept whom.</i>")
        blocks.append(R.details(R.bold("🔒 Retention"), keep, is_open=True))
        lines.append("<b>🔒 Retention</b>")
        lines += keep_lines
        lines.append("")

    if A.rtm_configured(season):
        extra = (f"the final bid plus "
                 f"{A.render_money(season.rtm_extra_lakh, symbol)}"
                 if season.rtm_extra_lakh else "the final bid")
        spots = int(season.max_retentions or 0)
        if spots > 0:
            cards = (f"RTM = {spots} retention spots − players retained")
        else:
            cards = (f"{season.rtm_per_team} card"
                     + ("s" if season.rtm_per_team != 1 else "") + " each")
        how = ("The holder is asked first, the top bidder then gets one last "
               "raise, and the match is against that final number.")
        per_team = [A.rtm_card_line(season, f) for f in field]
        rtm_rows = [[R.cell(R.bold("Franchise"), header=True),
                     R.cell(R.bold("Kept"), header=True, align="center"),
                     R.cell(R.bold("🪪 RTM"), header=True, align="center"),
                     R.cell(R.bold("Left"), header=True, align="center")]]
        for f in field:
            kept = (f"{int(f.retained_count or 0)}/{spots}" if spots
                    else "—")
            rtm_rows.append([R.cell(f.name), R.cell(kept, align="center"),
                             R.cell(str(int(f.rtm_cards_total or 0)),
                                    align="center"),
                             R.cell(str(A.rtm_cards_left(f)), align="center")])
        rtm_blocks = [
            R.paragraph([R.bold(cards), " · ",
                         f"{season.rtm_window_seconds}s to answer"]),
            R.paragraph(f"Last season's franchise may match at {extra}."),
        ]
        if field:
            rtm_blocks.append(R.table(rtm_rows, bordered=True, striped=True,
                                      compact=True))
        rtm_blocks.append(R.paragraph(R.italic(how)))
        blocks.append(R.details(R.bold("🪪 Right To Match"), rtm_blocks))
        lines.append("<b>🪪 Right To Match</b>")
        lines.append(f"<b>{_e(cards)}</b> · {season.rtm_window_seconds}s to answer")
        lines.append(f"Last season's franchise may match at {extra}.")
        for f, line in zip(field, per_team):
            lines.append(f"· {_e(f.name)} — {_e(line)}")
        lines.append(f"<i>{how}</i>")
        lines.append("")

    if A.expansion_configured(season):
        how_many = (f"{season.expansion_picks} player"
                    + ("s" if season.expansion_picks != 1 else ""))
        blocks.append(R.details(R.bold("🆕 Expansion picks"), [
            R.paragraph(["A side new this season signs ", R.bold(how_many),
                         " before the auction opens."]),
            R.paragraph(R.italic("/apicks has the order and whose turn it is.")),
        ]))
        lines.append("<b>🆕 Expansion picks</b>")
        lines.append(f"A side new this season signs <b>{how_many}</b> before "
                     f"the auction opens.")
        lines.append("<i>/apicks has the order and whose turn it is.</i>")
        lines.append("")

    if A._as_int(getattr(season, "auto_accelerated", 1), 1):
        tail = ("⚡ Anyone unsold comes back once, as the Accelerated set, "
                "before the auction finishes — and whoever is still unsold "
                "after that tops up a short squad for free.")
    else:
        tail = ("⚡ Unsold players do not come back automatically; whoever is "
                "still unsold at the end tops up a short squad for free.")
    blocks.append(R.paragraph(R.italic(tail)))
    lines.append(f"<i>{tail}</i>")
    blocks.append(R.footer(["More: ", R.code("/ainfo · /asets · /apurse · "
                                             "/asquad")]))
    lines.append("\n<i>More:</i> <code>/ainfo · /asets · /apurse · /asquad</code>")
    return blocks, "\n".join(lines)


def retention_view(session, season):
    """🔒 Where retention stands, and who has kept whom.

    Open to the room, not just to admins: it is a franchise's own purse being
    spent, and every other franchise is planning against what it bought. The
    switch that *closes* the window stays with the admin — /aretlock on.
    """
    symbol = season.currency_label or "₹"
    if not A.retention_configured(season):
        text = ("🔓 <b>Retention</b> — this auction allows no retentions. "
                "Every squad is built at the auction.")
        return [R.heading("🔓 Retention", size=2),
                R.paragraph("This auction allows no retentions — every squad "
                            "is built at the auction.")], text

    window = retention_window_text(season)
    blocks = [R.heading("🔒 Retention", size=2),
              R.paragraph([R.bold(window)]),
              R.paragraph(["Up to ", R.bold(str(season.max_retentions)),
                           " per franchise"
                           + (f", at least {season.min_retentions}"
                              if season.min_retentions else "")])]
    lines = [f"🔒 <b>Retention</b> — {window}",
             f"Up to <b>{season.max_retentions}</b> per franchise"
             + (f", at least <b>{season.min_retentions}</b>"
                if season.min_retentions else "")]
    if season.retention_max_spend_lakh is not None:
        budget = A.render_money(season.retention_max_spend_lakh, symbol)
        blocks.append(R.paragraph(f"Budget: {budget}"))
        lines.append(f"Budget: {budget}")
    from services import retention_negotiation as RN
    dynamic = RN.is_dynamic(season)
    slot_by_key = {slot["key"]: slot for slot in RN.slots(season)}
    if dynamic:
        blocks.append(R.paragraph([R.bold("Dynamic retention"),
                                   " — owners negotiate with /retain, "
                                   "players decide."]))
        lines.append("<b>Dynamic retention</b> — owners negotiate with "
                     "<code>/retain &lt;player&gt;</code>, players decide.")
        for slot in slot_by_key.values():
            text = (f"{slot['emoji']} {slot['label']} · "
                    f"{_rating_span(slot)} · from "
                    f"{A.render_money(slot['floor_lakh'], symbol)}")
            blocks.append(R.paragraph(text))
            lines.append(_e(text))
    else:
        slabs = ", ".join(A.render_money(r["price_lakh"], symbol)
                          for r in A.retention_price_rules(season))
        blocks.append(R.paragraph(f"Ladder: {slabs}"))
        lines.append(f"Ladder: {slabs}")
    if A.retention_open(season):
        blocks.append(R.paragraph(["Owners: ", R.code("/arelease"),
                                   " lets one of your kept players go back "
                                   "into the auction, price refunded."]))
        lines.append("Owners: <code>/arelease</code> lets one of your kept "
                     "players go back into the auction, price refunded.")

    header = [R.cell(R.bold("Franchise"), header=True),
              R.cell(R.bold("Kept"), header=True, align="center"),
              R.cell(R.bold("Spent"), header=True, align="right"),
              R.cell(R.bold("Purse"), header=True, align="right")]
    rows = [header]
    lines.append("")
    keeps = [(f, A.retained(session, f.id))
             for f in A.franchises(session, season.id)]
    for franchise, kept in keeps:
        spent = A.retention_spent(session, franchise.id)
        rows.append([
            R.cell(franchise.name),
            R.cell(f"{len(kept)}/{season.max_retentions}", align="center"),
            R.cell(A.render_money(spent, symbol), align="right"),
            R.cell(R.bold(A.render_money(franchise.purse_remaining_lakh, symbol)),
                   align="right"),
        ])
        lines.append(f"<b>{_e(franchise.name)}</b> — {len(kept)}"
                     f"/{season.max_retentions} · "
                     f"{A.render_money(spent, symbol)} spent · "
                     f"{A.render_money(franchise.purse_remaining_lakh, symbol)} left")
        for lot in kept:
            slot = slot_by_key.get(getattr(lot, "retention_slot", None) or "")
            mark = f"{slot['emoji']} " if slot else "🔒 "
            lines.append(f"   {mark}{_e(lot.name)} — "
                         f"{A.render_money(lot.sold_price_lakh, symbol)}")
        if dynamic:
            left = RN.open_slots(session, season, franchise)
            if left:
                lines.append("   open: " + ", ".join(
                    f"{s['emoji']} {_e(s['label'])}" for s in left))
    if dynamic:
        talks = RN.open_talks(session, season.id)
        if talks:
            lines.append("")
            lines.append("🤝 <b>In talks</b>")
            names = {f.id: f.name for f in A.franchises(session, season.id)}
            for t in talks:
                lines.append(f"· {_e(t.player_name)} ↔ "
                             f"{_e(names.get(t.franchise_id, '?'))} · "
                             f"{RN.chances_left(season, t)} chance(s) left")
    blocks.append(R.table(rows, bordered=True, striped=True, compact=True))
    for franchise, kept in keeps:
        if not kept:
            continue
        blocks.append(R.details(
            R.bold(f"🔒 {franchise.name} ({len(kept)})"),
            [R.list_block([[R.bold(lot.name),
                            f" · {lot.rating} OVR · "
                            f"{A.render_money(lot.sold_price_lakh, symbol)}"]
                           for lot in kept])]))
    return blocks, "\n".join(lines)


def retained_view(session, season):
    """🔒 Every franchise's retained players, one tap-to-expand list per team.

    ``/aretained`` — the answer to "who did everybody keep?" without the
    window/ladder/purse detail of ``/aretlock``. Each team's header carries
    its retention count and the Right To Match cards the unused spots turned
    into, because those two numbers are read together.
    """
    symbol = season.currency_label or "₹"
    from services import retention_negotiation as RN
    slot_by_key = {slot["key"]: slot for slot in RN.slots(season)}
    spots = int(season.max_retentions or 0)
    keeps = [(f, A.retained(session, f.id))
             for f in A.franchises(session, season.id)]
    total = sum(len(kept) for _f, kept in keeps)

    blocks = [R.heading(f"🔒 {season.name} — retained players", size=2),
              R.paragraph([R.bold(str(total)), " retained across ",
                           f"{len(keeps)} franchise"
                           + ("s" if len(keeps) != 1 else "")])]
    lines = [f"🔒 <b>{_e(season.name)} — retained players</b>",
             f"<b>{total}</b> retained across {len(keeps)} franchises"]
    if not A.retention_configured(season):
        blocks.append(R.paragraph(R.italic(
            "This auction allows no retentions.")))
        lines.append("<i>This auction allows no retentions.</i>")
    lines.append("")

    for franchise, kept in keeps:
        count = f"{len(kept)}/{spots}" if spots else str(len(kept))
        head = f"🔒 {franchise.name} · {count}"
        if A.rtm_configured(season):
            head += f" · 🪪 {int(franchise.rtm_cards_total or 0)} RTM"
        player_lines = []
        items = []
        for lot in kept:
            slot = slot_by_key.get(getattr(lot, "retention_slot", None) or "")
            mark = f"{slot['emoji']} " if slot else ""
            price = A.render_money(lot.sold_price_lakh, symbol)
            player_lines.append(
                f"{mark}{_flag(lot)} <b>{_e(lot.name)}</b> · {lot.rating} OVR · "
                f"{_e(lot.category or '')} · {price}")
            items.append([mark + f"{_flag(lot)} ", R.bold(lot.name),
                          f" · {lot.rating} OVR · {lot.category or ''} · {price}"])
        if not kept:
            player_lines.append("<i>Nobody retained.</i>")
            body = [R.paragraph(R.italic("Nobody retained."))]
        else:
            body = [R.list_block(items)]
        blocks.append(R.details(R.bold(head), body))
        lines.append(f"<b>{_e(head)}</b>")
        lines.append("<blockquote expandable>" + "\n".join(player_lines)
                     + "</blockquote>")
        # A blank line between teams: html_parts cuts a long listing there,
        # never inside a team's quote.
        lines.append("")
    return blocks, "\n".join(lines).rstrip("\n")


def picks_view(session, season):
    """🆕 The expansion picks: the order, whose turn, and what is taken.

    A new side needs the running order more than the admin running it does —
    it is their turn that is coming up.
    """
    symbol = season.currency_label or "₹"
    order = A.pick_order(session, season)
    if not order:
        new_sides = A.expansion_franchises(session, season)
        if not new_sides:
            text = ("🆕 <b>Expansion picks</b> — nobody is new this season, so "
                    "there are no picks to make.")
            return [R.heading("🆕 Expansion picks", size=2),
                    R.paragraph("Nobody is new this season, so there are no "
                                "picks to make.")], text
        names = ", ".join(f.name for f in new_sides)
        text = ("🆕 <b>Expansion picks</b> — none dealt yet.\nNew this season: "
                + _e(names))
        return [R.heading("🆕 Expansion picks", size=2),
                R.paragraph("None dealt yet."),
                R.paragraph(["New this season: ", R.bold(names)])], text

    turn = A.pick_turn(session, season)
    blocks = [R.heading("🆕 Expansion picks", size=2)]
    lines = ["🆕 <b>Expansion picks</b>"]
    if turn is not None:
        blocks.append(R.paragraph(["▶️ It is ", R.bold(turn.name), "'s pick."]))
        lines.append(f"▶️ It is <b>{_e(turn.name)}</b>'s pick.")
    else:
        blocks.append(R.paragraph("✅ Every pick is used."))
        lines.append("✅ Every pick is used.")
    if A.retention_configured(season) and not A.retention_locked(season):
        # A pick made while retention is still open can be undone by somebody
        # else retaining the same player, so the room is told before it plans
        # around one.
        warn = ("Retention is still open — the picks are not final until it "
                "closes.")
        blocks.append(R.paragraph(["⚠️ ", warn]))
        lines.append(f"⚠️ {warn}")

    schedule = A.pick_schedule(session, season)
    made = sum(int(f.draft_picks_used or 0) for f in order)
    steps = []
    for i, franchise in enumerate(schedule, start=1):
        mark = "✅" if i <= made else ("▶️" if i == made + 1 else "⏳")
        steps.append(f"{mark} {i}. {franchise.name}")
    blocks.append(R.details(
        R.bold("Order — it snakes: last in a round picks first in the next"),
        [R.list_block([[step] for step in steps])], is_open=True))
    lines.append("")
    lines.append("<b>Order</b> (it snakes: last in a round picks first in "
                 "the next)")
    lines += [_e(step) for step in steps]

    lines.append("")
    for franchise in order:
        taken = A.drafted(session, franchise.id)
        left = A.picks_left(franchise)
        total = int(franchise.draft_picks_total or 0)
        purse = A.render_money(franchise.purse_remaining_lakh, symbol)
        lines.append(f"<b>{_e(franchise.name)}</b> — {left} left of {total} · "
                     f"{purse}")
        body = [[R.bold(lot.name),
                 f" · {A.render_money(lot.sold_price_lakh, symbol)}"]
                for lot in taken]
        blocks.append(R.details(
            R.bold(f"{franchise.name} — {left} left of {total} · {purse}"),
            [R.list_block(body)] if body else
            [R.paragraph(R.italic("Nobody taken yet."))]))
        for lot in taken:
            lines.append(f"   🆕 {_e(lot.name)} — "
                         f"{A.render_money(lot.sold_price_lakh, symbol)}")
    return blocks, "\n".join(lines)


# ── Sets: paged, with a set openable in place ────────────────────────
#
# A pool is routinely dozens of sets of dozens of players, which is several
# messages' worth of text — so the card is paged, and a set is opened rather
# than always printed. Three things carry that, in order of how little they
# cost the reader:
#
#   • every set on the page is a ``details`` collapsible (an expandable
#     blockquote in the HTML twin), so its first few players are one tap away
#     with no round trip at all;
#   • a button per set opens that set in full, itself paged, by editing the
#     message rather than posting another one;
#   • the page buttons walk the sets.
#
# Sets are addressed in callback data by ``set_no``, never by name: names carry
# emoji, spaces and commas, Telegram caps callback data at 64 bytes, and
# ``list_sets`` maps the number back. A number that no longer exists is refused
# rather than silently opening whatever now sits in that place.

SETS_CB = "au_sets_"
# Sets per page of the list.
SETS_PAGE_SIZE = 6
# Players per page of one opened set.
LOT_PAGE_SIZE = 20
# Players shown inside a set's collapsible on the list page. Deliberately small:
# this is the "is this the set I meant?" glance, and the button beside it is the
# whole thing.
INLINE_LOTS = 8


def _pages(total, per_page):
    return max(1, (total + per_page - 1) // per_page)


def _clamp_page(page, total_pages):
    return min(max(A._as_int(page, 1) or 1, 1), total_pages)


def _set_lot_table(session, season, rows):
    """One opened set's players, and where each of them ended up.

    Its own table rather than ``_lot_table``: a set holds queued, sold and
    unsold players at once, and the two shapes ``_lot_table`` offers each drop
    the half the other shows.
    """
    header = [R.cell(R.bold("#"), header=True, align="center"),
              R.cell(R.bold("Player"), header=True),
              R.cell(R.bold("OVR"), header=True, align="right"),
              R.cell(R.bold("Role"), header=True),
              R.cell(R.bold("Base"), header=True, align="right"),
              R.cell(R.bold("Result"), header=True)]
    table = [header]
    for lot in rows:
        table.append([R.cell(str(lot.lot_no), align="center"),
                      R.cell(f"{_flag(lot)} {lot.name}"),
                      R.cell(str(lot.rating), align="right"),
                      R.cell(lot.category),
                      R.cell(_money(season, lot.base_price_lakh), align="right"),
                      R.cell(_lot_result(session, season, lot))])
    return R.table(table, bordered=True, striped=True, compact=True)


def _lot_result(session, season, lot):
    """Where a lot stands, in the few words a table cell has room for."""
    if lot.status == A.LOT_SOLD:
        buyer = _franchise(session, lot.sold_to_id)
        return (f"{buyer.name if buyer else '?'}"
                f"{A.acquisition_mark(lot)} "
                f"{_money(season, lot.sold_price_lakh)}")
    return {A.LOT_QUEUED: "⏳ waiting", A.LOT_ON_BLOCK: "🔨 on the block",
            A.LOT_UNSOLD: "❌ unsold",
            A.LOT_WITHDRAWN: "🚫 withdrawn"}.get(lot.status, lot.status)


def sets_view(session, season, *, page=1, expand=None, lot_page=1,
              owner_id=None):
    """The sets card: one page of sets, or one set opened in full.

    ``expand`` is a ``set_no``. Returns ``(blocks, html, keyboard)`` — the third
    element is what makes it pageable, and ``_view`` already forwards it.
    Returns None for ``expand`` naming a set that is no longer there, so the
    caller can say the sets have moved instead of showing the wrong one.
    """
    entries = A.list_sets(session, season)
    groups = _grouped(A.lots(session, season.id))
    total_pages = _pages(len(entries), SETS_PAGE_SIZE)

    if expand is not None:
        chosen = next((e for e in entries
                       if e["set_no"] == A._as_int(expand, 0)), None)
        if chosen is None:
            return None
        return _set_detail_view(session, season, chosen, groups,
                                lot_page=lot_page, total_pages=total_pages,
                                owner_id=owner_id)

    page = _clamp_page(page, total_pages)
    start = (page - 1) * SETS_PAGE_SIZE
    shown = entries[start:start + SETS_PAGE_SIZE]

    blocks = [R.heading(f"🗂 {season.name} — sets", size=2)]
    lines = [f"🗂 <b>{_e(season.name)} — sets</b>"]
    if not entries:
        blocks.append(R.paragraph(R.italic("The pool is empty.")))
        lines.append("<i>The pool is empty.</i>")
    else:
        count = f"{len(entries)} set{'s' if len(entries) != 1 else ''}"
        blocks.append(R.paragraph(
            f"{count}, in the order they run · page {page}/{total_pages}"))
        lines.append(f"<i>{count}, in the order they run — page "
                     f"{page}/{total_pages}</i>")

    for entry in shown:
        mark = STATE_MARK[entry["state"]]
        rows = groups.get(entry["name"], [])
        summary = (f"#{entry['set_no']} {mark} {entry['name']} — "
                   f"{entry['queued']} left · {entry['sold']} sold · "
                   f"{entry['unsold']} unsold")
        body = [_set_lot_table(session, season, rows[:INLINE_LOTS])] if rows else []
        if len(rows) > INLINE_LOTS:
            body.append(R.paragraph(R.italic(
                f"…and {len(rows) - INLINE_LOTS} more — press "
                f"#{entry['set_no']} below for the whole set.")))
        blocks.append(R.details(
            R.bold(summary), body,
            # The set being auctioned right now is the one the room is actually
            # asking about, so it starts open.
            is_open=entry["state"] in ("live", "next")))

        lines.append(f"\n#{entry['set_no']} {mark} <b>{_e(entry['name'])}</b> — "
                     f"{STATE_WORD[entry['state']]} · {entry['queued']} left · "
                     f"{entry['sold']} sold · {entry['unsold']} unsold")
        if rows:
            preview = [_lot_line(season, lot) for lot in rows[:INLINE_LOTS]]
            if len(rows) > INLINE_LOTS:
                preview.append(f"<i>…and {len(rows) - INLINE_LOTS} more</i>")
            lines.append("<blockquote expandable>" + "\n".join(preview)
                         + "</blockquote>")

    unsold = A.unsold(session, season.id)
    tail = ("⚡ " + A.UNSOLD_SET + f": {len(unsold)} waiting")
    if (unsold and A._as_int(getattr(season, "auto_accelerated", 1), 1)
            and not A._as_int(getattr(season, "accelerated_done", 0), 0)):
        tail += " — they return once, automatically, when the main pool is done."
    blocks.append(R.paragraph(tail))
    lines.append(f"\n⚡ <b>{_e(A.UNSOLD_SET)}</b>: {len(unsold)} waiting")

    footer = ("✅ done · 🔨 live · ⏭ next · ⏳ queued — tap a set to see its "
              "first few, or press its number for the whole set")
    blocks.append(R.footer(footer))
    lines.append(f"\n<i>{footer}</i>")
    return blocks, "\n".join(lines), sets_keyboard(shown, page=page,
                                                  total_pages=total_pages,
                                                  owner_id=owner_id)


def _set_detail_view(session, season, entry, groups, *, lot_page, total_pages,
                     owner_id=None):
    """One set, in full, a page of players at a time."""
    rows = groups.get(entry["name"], [])
    lot_pages = _pages(len(rows), LOT_PAGE_SIZE)
    lot_page = _clamp_page(lot_page, lot_pages)
    start = (lot_page - 1) * LOT_PAGE_SIZE
    shown = rows[start:start + LOT_PAGE_SIZE]
    mark = STATE_MARK[entry["state"]]
    # Which page of the list this set sits on, so "All sets" goes back to it
    # rather than to the first page.
    back_page = ((entry["set_no"] - 1) // SETS_PAGE_SIZE) + 1

    title = f"🗂 #{entry['set_no']} {entry['name']}"
    stand = (f"{mark} {STATE_WORD[entry['state']]} · {entry['queued']} waiting · "
             f"{entry['sold']} sold · {entry['unsold']} unsold")
    blocks = [R.heading(title, size=2), R.paragraph(stand)]
    lines = [f"{mark} <b>{_e(title)}</b>", f"<i>{_e(stand)}</i>"]

    if not rows:
        blocks.append(R.paragraph(R.italic("This set has no players.")))
        lines.append("<i>This set has no players.</i>")
    else:
        span = (f"Players {start + 1}–{start + len(shown)} of {len(rows)}"
                + (f" · page {lot_page}/{lot_pages}" if lot_pages > 1 else ""))
        blocks.append(R.paragraph(span))
        blocks.append(_set_lot_table(session, season, shown))
        lines.append(f"<i>{span}</i>")
        for chunk in range(0, len(shown), QUOTE_ROWS):
            lines.append("<blockquote expandable>"
                         + "\n".join(_lot_line(season, lot)
                                     for lot in shown[chunk:chunk + QUOTE_ROWS])
                         + "</blockquote>")

    return (blocks, "\n".join(lines),
            sets_keyboard([], page=back_page, total_pages=total_pages,
                          expand=entry["set_no"], lot_page=lot_page,
                          lot_pages=lot_pages, owner_id=owner_id))


def sets_keyboard(entries, *, page, total_pages, expand=None, lot_page=1,
                  lot_pages=1, owner_id=None):
    """Page buttons for the sets card, and one button per set to open it.

    ``owner_id`` makes the card personal, for ``info_keyboard``'s reason: this
    one re-renders *in place*, so a second pair of hands on it genuinely fights
    the first — one reader three pages in, another flipping back to the top.
    /asets is free; a copy of your own costs a command.
    """
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup

    tag, sep = _tagged(SETS_CB, owner_id)
    head = f"{tag}{sep}"

    def nav(label, data):
        return InlineKeyboardButton(label, callback_data=data)

    rows = []
    if expand is None:
        # Three per row keeps the labels readable on a phone.
        opens = [nav(f"#{e['set_no']} {_short(e['name'])}",
                     f"{head}x_{e['set_no']}_1")
                 for e in entries]
        rows += [opens[i:i + 3] for i in range(0, len(opens), 3)]
        if total_pages > 1:
            bar = []
            if page > 1:
                bar.append(nav("⬅️ Prev", f"{head}p_{page - 1}"))
            bar.append(nav(f"Page {page}/{total_pages}", f"{head}noop"))
            if page < total_pages:
                bar.append(nav("Next ➡️", f"{head}p_{page + 1}"))
            rows.append(bar)
        rows.append([nav("🔄 Refresh", f"{head}p_{page}"),
                     close_button(owner_id)])
        return InlineKeyboardMarkup(rows)

    if lot_pages > 1:
        bar = []
        if lot_page > 1:
            bar.append(nav("⬅️", f"{head}x_{expand}_{lot_page - 1}"))
        bar.append(nav(f"Page {lot_page}/{lot_pages}", f"{head}noop"))
        if lot_page < lot_pages:
            bar.append(nav("➡️", f"{head}x_{expand}_{lot_page + 1}"))
        rows.append(bar)
    rows.append([nav("⬅️ All sets", f"{head}p_{page}"),
                 nav("🔄 Refresh", f"{head}x_{expand}_{lot_page}"),
                 close_button(owner_id)])
    return InlineKeyboardMarkup(rows)


def _short(name, limit=14):
    """A set name cut to fit a button beside its number.

    Cuts by code point, so an emoji built from several of them can lose its tail.
    That is a cosmetic risk on a label only — the button carries the set's number,
    never its name, so nothing is resolved from what this returns.
    """
    name = str(name or "").strip()
    return name if len(name) <= limit else name[:limit - 1].rstrip() + "…"


def _lot_table(season, rows, *, sold=False, session=None):
    header = [R.cell(R.bold("#"), header=True, align="center"),
              R.cell(R.bold("Player"), header=True),
              R.cell(R.bold("OVR"), header=True, align="right")]
    if sold:
        header += [R.cell(R.bold("Team"), header=True),
                   R.cell(R.bold("Price"), header=True, align="right")]
    else:
        header += [R.cell(R.bold("Role"), header=True),
                   R.cell(R.bold("Base"), header=True, align="right")]
    table = [header]
    traded = (A.traded_ids(session, season.id)
              if sold and session is not None else set())
    for lot in rows:
        row = [R.cell(str(lot.lot_no), align="center"),
               R.cell(f"{_flag(lot)} {lot.name}"),
               R.cell(str(lot.rating), align="right")]
        if sold:
            buyer = _franchise(session, lot.sold_to_id)
            icon = (A.acquisition_icon(lot) + A.trade_mark(lot, traded)).strip()
            row += [R.cell((buyer.name if buyer else "?") + (f" {icon}" if icon else "")),
                    R.cell(_money(season, lot.sold_price_lakh), align="right")]
        else:
            row += [R.cell(lot.category),
                    R.cell(_money(season, lot.base_price_lakh), align="right")]
        table.append(row)
    return R.table(table, bordered=True, striped=True, compact=True)


def _lot_line(season, lot):
    return (f"{_flag(lot)} <b>{_e(lot.name)}</b> · {lot.rating} · "
            f"{_e(lot.category)} · base {_money(season, lot.base_price_lakh)}")


def next_set_view(session, season):
    entry = A.next_set(session, season)
    if entry is None:
        text = "⏭ No other set is waiting — this is the last one."
        return [R.paragraph(text)], text
    rows = A.queued_lots(session, season, set_name=entry["name"])
    blocks = [R.heading(f"⏭ Next set #{entry['set_no']}: {entry['name']}", size=2),
              R.paragraph(f"{len(rows)} player{'s' if len(rows) != 1 else ''}, "
                          f"in the order they come up."),
              _lot_table(season, rows[:40])]
    lines = [f"⏭ <b>Next set #{entry['set_no']}: {_e(entry['name'])}</b> — "
             f"{len(rows)} players", ""]
    lines += [_lot_line(season, lot) for lot in rows[:40]]
    if len(rows) > 40:
        more = f"…and {len(rows) - 40} more"
        blocks.append(R.paragraph(R.italic(more)))
        lines.append(f"<i>{more}</i>")
    return blocks, "\n".join(lines)


def next_players_view(session, season, count=5):
    live = A.current_lot(session, season)
    rows = A.queued_lots(session, season, limit=count)
    blocks = [R.heading("👤 Next up", size=2)]
    lines = ["👤 <b>Next up</b>"]
    if live is not None:
        blocks.append(R.paragraph(["🔨 On the block: ", R.bold(live.name),
                                   f" ({A.set_label(live)})"]))
        lines.append(f"🔨 On the block: <b>{_e(live.name)}</b> "
                     f"({_e(A.set_label(live))})")
    if not rows:
        blocks.append(R.paragraph(R.italic("Nobody else is waiting.")))
        lines.append("<i>Nobody else is waiting.</i>")
        return blocks, "\n".join(lines)
    blocks.append(R.list_block(
        [[R.bold(lot.name), f" · {lot.rating} OVR · {lot.category} · "
          f"{A.set_label(lot)} · base {_money(season, lot.base_price_lakh)}"]
         for lot in rows], ordered=True))
    lines.append("")
    lines += [f"{i}. {_lot_line(season, lot)} · <i>{_e(A.set_label(lot))}</i>"
              for i, lot in enumerate(rows, start=1)]
    return blocks, "\n".join(lines)


def _grouped(rows):
    groups = {}
    for lot in rows:
        groups.setdefault(A.set_label(lot), []).append(lot)
    return groups


def sold_view(session, season):
    rows = A.sold_lots(session, season.id)
    total = sum(int(lot.sold_price_lakh or 0) for lot in rows)
    blocks = [R.heading(f"✅ Sold — {len(rows)}", size=2),
              R.paragraph(["Spent across the room: ", R.bold(_money(season, total))])]
    lines = [f"✅ <b>Sold — {len(rows)}</b> · {_money(season, total)} spent"]
    if not rows:
        blocks.append(R.paragraph(R.italic("Nobody has been sold yet.")))
        lines.append("<i>Nobody has been sold yet.</i>")
        return blocks, "\n".join(lines)
    groups = _grouped(rows)
    traded = A.traded_ids(session, season.id)
    for index, (name, group) in enumerate(groups.items()):
        blocks.append(R.details(R.bold(f"🗂 {name} ({len(group)})"),
                                [_lot_table(season, group, sold=True,
                                            session=session)],
                                is_open=index == len(groups) - 1))
        body = []
        for lot in group:
            buyer = _franchise(session, lot.sold_to_id)
            body.append(f"{_flag(lot)} {_e(lot.name)} → "
                        f"<b>{_e(buyer.name if buyer else '?')}</b> "
                        f"{_money(season, lot.sold_price_lakh)}"
                        f"{A.acquisition_mark(lot)}{A.trade_mark(lot, traded)}")
        for start in range(0, len(body), QUOTE_ROWS):
            more = " (cont.)" if start else ""
            lines.append(f"\n🗂 <b>{_e(name)}</b> ({len(group)}){more}")
            lines.append("<blockquote expandable>"
                         + "\n".join(body[start:start + QUOTE_ROWS])
                         + "</blockquote>")
    return blocks, "\n".join(lines)


def player_search_view(session, season, name):
    needle = name.casefold()
    matches = [lot for lot in A.lots(session, season.id) if needle in lot.name.casefold()]
    if not matches:
        return f"🔎 No players match <b>{_e(name[:150])}</b> in this auction."

    matches.sort(key=lambda lot: lot.name.casefold() != needle)
    heading = f"🔎 {season.name}"
    blocks = [R.heading(heading, size=2)]
    lines = [f"<b>{_e(heading)}</b>"]
    for lot in matches[:5]:
        title = f"{lot.name} · {lot.version or 'Base'} · #{lot.lot_no}"
        status = {
            A.LOT_ON_BLOCK: "On the block",
            A.LOT_RTM_OFFERED: "RTM pending",
        }.get(lot.status, lot.status.capitalize())
        fields = [("Sale price", "—"), ("Team", "—")]
        if lot.status == A.LOT_SOLD:
            status = {
                A.ACQ_RETAINED: "Retained",
                A.ACQ_DRAFTED: "Drafted",
                A.ACQ_AUTOFILL: "Auto-filled",
                A.ACQ_RTM: "Sold (RTM)",
            }.get(lot.acquisition, "Sold")
            team = lot.sold_to
            price = _money(season, lot.sold_price_lakh)
            if lot.acquisition in (*A.ACQ_PRE_AUCTION, A.ACQ_AUTOFILL):
                fields = [("Price", price), ("Team", team.name if team else "—")]
            else:
                # Trades change sold_to; the winning bid or RTM match stays on the lot.
                buyer = (_franchise(session, lot.rtm_matched_by_id)
                         if lot.acquisition == A.ACQ_RTM else lot.current_bidder)
                fields = [("Sold for", price)]
                if buyer:
                    fields.append(("Sold to", buyer.name))
                if team and (buyer is None or buyer.id != team.id):
                    fields.append(("Current team", team.name))
        elif lot.status in A.LOT_LIVE and lot.current_bid_lakh is not None:
            fields += [("Current bid", _money(season, lot.current_bid_lakh))]
            if lot.current_bidder:
                fields.append(("Leading team", lot.current_bidder.name))

        blocks.append(R.heading(title))
        lines += ["", f"<b>{_e(title)}</b>"]
        for label, value in [("Status", status), ("Set", A.set_label(lot)), *fields]:
            blocks.append(R.paragraph([f"{label}: ", R.bold(value)]))
            lines.append(f"{label}: <b>{_e(value)}</b>")

    if len(matches) > 5:
        note = f"Showing 5 of {len(matches)} matches. Try a more specific name."
        blocks.append(R.paragraph(R.italic(note)))
        lines.append(f"\n<i>{note}</i>")
    return blocks, "\n".join(lines)


def unsold_view(session, season):
    rows = A.unsold(session, season.id)
    blocks = [R.heading(f"❌ {A.UNSOLD_SET} — {len(rows)}", size=2)]
    lines = [f"❌ <b>{_e(A.UNSOLD_SET)} — {len(rows)}</b>"]
    if not rows:
        blocks.append(R.paragraph(R.italic("Nobody is unsold right now.")))
        lines.append("<i>Nobody is unsold right now.</i>")
        return blocks, "\n".join(lines)
    if (A._as_int(getattr(season, "auto_accelerated", 1), 1)
            and not A._as_int(getattr(season, "accelerated_done", 0), 0)):
        note = "They come back once, as the ⚡ Accelerated set, when the main pool is done."
    else:
        note = "Anyone still unsold at the end tops up a short squad, free."
    blocks.append(R.paragraph(R.italic(note)))
    lines.append(f"<i>{note}</i>")
    for name, group in _grouped(rows).items():
        blocks.append(R.details(R.bold(f"from {name} ({len(group)})"),
                                [_lot_table(season, group)]))
        body = [_lot_line(season, lot) for lot in group]
        for start in range(0, len(body), QUOTE_ROWS):
            more = " (cont.)" if start else ""
            lines.append(f"\n<b>from {_e(name)}</b> ({len(group)}){more}")
            lines.append("<blockquote expandable>"
                         + "\n".join(body[start:start + QUOTE_ROWS])
                         + "</blockquote>")
    return blocks, "\n".join(lines)


def _setup_lines(session, season, counts):
    """What /ainfo should say about an auction that has not started.

    "0/120 lots resolved" is true and useless before the first lot opens. What
    a franchise wants at that point is whether the pool is built, whether
    retention is still open, whether any picks are outstanding, and how long
    it has to do something about any of it. Returns ``(blocks, lines)``.
    """
    sets = A.queued_sets(session, season)
    field = A.franchises(session, season.id)
    queued = counts.get(A.LOT_QUEUED, 0)
    blocks, lines = [], []

    if queued:
        pool = (f"{queued} player{'s' if queued != 1 else ''} in "
                f"{len(sets)} set{'s' if len(sets) != 1 else ''}")
    else:
        pool = "the pool is not built yet"
    blocks.append(R.paragraph(["🗂 Pool: ", R.bold(pool), " · 👥 ",
                               R.bold(f"{len(field)}"), " franchises"]))
    lines.append(f"🗂 Pool: <b>{pool}</b> · 👥 <b>{len(field)}</b> franchises")

    if A.retention_configured(season):
        window = retention_window_text(season)
        kept = counts.get("retained", 0)
        blocks.append(R.paragraph(["🔒 Retention: ", R.bold(window),
                                   f" · {kept} kept so far"]))
        lines.append(f"🔒 Retention: <b>{window}</b> · {kept} kept so far")
    if A.expansion_configured(season):
        turn = A.pick_turn(session, season)
        where = (f"{turn.name} to pick" if turn is not None
                 else "every pick used")
        blocks.append(R.paragraph(["🆕 Expansion picks: ", R.bold(where)]))
        lines.append(f"🆕 Expansion picks: <b>{_e(where)}</b>")

    return blocks, lines


def info_menu(session, season, franchise=None):
    """The /ainfo card: where the auction stands, and a button per view."""
    counts = A.pool_counts(session, season.id)
    done = counts.get(A.LOT_SOLD, 0) + counts.get(A.LOT_UNSOLD, 0)
    live = A.current_lot(session, season)
    nxt = A.next_set(session, season)
    setup = season.status == A.STATUS_SETUP
    progress = ("not started yet" if setup
                else f"{done}/{counts.get('total', 0)} lots resolved")
    blocks = [R.heading(f"📋 {season.name}", size=2),
              R.paragraph([R.bold(A.status_label(season)), f" · {progress}"])]
    lines = [f"📋 <b>{_e(season.name)}</b> — {A.status_label(season)} · "
             f"{progress}"]
    if setup:
        extra_blocks, extra_lines = _setup_lines(session, season, counts)
        blocks += extra_blocks
        lines += extra_lines
    if live is not None:
        blocks.append(R.paragraph(["🔨 On the block: ", R.bold(live.name),
                                   f" · {A.set_label(live)}"]))
        lines.append(f"🔨 On the block: <b>{_e(live.name)}</b> · "
                     f"{_e(A.set_label(live))}")
    if nxt is not None:
        blocks.append(R.paragraph(["⏭ Next set: ", R.bold(nxt["name"]),
                                   f" ({nxt['queued']})"]))
        lines.append(f"⏭ Next set: <b>{_e(nxt['name'])}</b> ({nxt['queued']})")
    if franchise is not None:
        # Before a lot opens the interesting number is not what is left but
        # what has already gone: a purse that reads ₹73 Cr against an opening
        # ₹100 Cr is retention's bill, and an owner should not have to work
        # that out from two cards.
        spent = max(0, int(franchise.purse_total_lakh or 0)
                    - int(franchise.purse_remaining_lakh or 0))
        of_total = (f" of {_money(season, franchise.purse_total_lakh)}"
                    if setup and spent else "")
        blocks.append(R.paragraph([
            "👛 ", R.bold(franchise.name), ": ",
            _money(season, franchise.purse_remaining_lakh), of_total, " · 👥 ",
            f"{franchise.squad_size}/{season.max_squad_size}"]))
        lines.append(f"👛 <b>{_e(franchise.name)}</b>: "
                     f"{_money(season, franchise.purse_remaining_lakh)}"
                     f"{of_total} · 👥 "
                     f"{franchise.squad_size}/{season.max_squad_size}")
    if setup:
        note = ("Bidding has not opened. 📜 /arules has every number it will "
                "run by.")
        blocks.append(R.paragraph(R.italic(note)))
        lines.append(f"<i>{note}</i>")
    try:
        import re
        from services import auction_trade_service as T
        trade_line = T.window_line(session, season)
        blocks.append(R.paragraph(re.sub(r"<[^>]+>", "", trade_line)
                                  + " · /atrade <team>"))
        lines.append(trade_line + " · <code>/atrade &lt;team&gt;</code>")
    except Exception:
        logger.exception("ainfo: trade window line failed (non-fatal)")
    commands = ("/arules · /asets · /anextset · /anextplayer · /asquad · "
                "/apurse · /asearch · /asoldlist · /aunsoldlist · /atrades · /atradehelp")
    blocks.append(R.footer(["Or type: ", R.code(commands)]))
    lines.append(f"\n<i>Or type:</i> <code>{commands}</code>")
    return blocks, "\n".join(lines)


def call_html(session, season, message=None):
    """/acall: every owner and co-owner, tagged, grouped by franchise.

    HTML on purpose — a mention inside a plain ``sendMessage`` is the form
    Telegram is known to notify from — and cut into parts under the limit.
    """
    from services.draft_scheduler import mention
    head = f"📣 <b>Calling every franchise — {_e(season.name)}</b>"
    lines = []
    if message:
        if len(_e(message)) <= 2000:
            head += f"\n<blockquote>{_e(message)}</blockquote>"
        else:
            lines.extend(f"<blockquote>{_e(message[i:i + 500])}</blockquote>"
                         for i in range(0, len(message), 500))
    for franchise in A.franchises(session, season.id):
        people = [mention(session, tg_id,
                          (franchise.owner_name if tg_id == franchise.owner_tg_id
                           else "Co-owner") or "Owner")
                  for tg_id in A.owner_ids(franchise)]
        lines.append(f"🏛 <b>{_e(franchise.name)}</b>: "
                     + (", ".join(people) if people else "<i>no owner set</i>"))
    return split_html(head, lines)


def split_html(head, lines, limit=TEXT_LIMIT - 96, joiner="\n"):
    """``head`` then ``lines``, cut into messages that each fit Telegram."""
    parts, current = [], head
    for line in lines:
        candidate = f"{current}{joiner}{line}" if current else line
        if len(candidate) > limit and current:
            parts.append(current)
            current = line
        else:
            current = candidate
    if current:
        parts.append(current)
    return parts


# ── Admin help ───────────────────────────────────────────────────────

ADMIN_SECTIONS = (
    ("⚙️ Setting up", (
        ("/adminhelp", "Open this auction command guide"),
        ("/aadmins", "List the appointed auction admins"),
        ("/anew <name>", "Create an auction and bind it to this group"),
        ("/abind <name>", "Bind an existing auction to this group"),
        ("/atimer 60 40 20 10 5", "The staged clock: open 60s · a bid under "
                                  "40s resets to 40s · warnings at 20s & 10s "
                                  "· count 5→1 (default for new auctions). "
                                  "/atimer 45 = classic, bare reads it back"),
        ("/acountdown <seconds | off>", "The 3-2-1 countdown before a lot "
                                        "is sold or unsold (default 3)"),
        ("/abidgap <seconds | off>", "Seconds every team waits after a bid "
                                     "(default off — many teams can bid at "
                                     "once; spam is stopped per person)"),
        ("/asnipe <window> <extend> <max>", "Anti-snipe rule, e.g. /asnipe 10 10 5"),
        ("/aincrement 2:10L, 5:20L, 50L", "Bid increments — bare reads them, "
                                          "reset restores the default"),
        ("/afocus on|off", "While the auction runs, lock this group to auction "
                           "commands (on by default) — bare /afocus reads it back"),
        ("/adirect on|off", "Allow typed bid amounts (/bid 12), or the next "
                            "step only — bare /adirect reads it back"),
        ("/aco <team> | <id>", "Add a co-owner who may bid"),
        ("/aaccelmode on|off", "The automatic ⚡ Accelerated round"),
    )),
    ("🗂 Pool & sets", (
        ("/apool <min>-<max> [| set] [| all]", "Add every card in a rating range as a set"),
        ("/aaddpl Player | Version, Player | Version", "Add named cards to their matching existing sets"),
        ("/aautosets [size] [marquee] [min] [replace] [| versions]",
         "Build the whole pool as IPL-style sets"),
        ("/anextset <set | 80-85>", "Make a set or rating range come next"),
        ("/asetorder A, B, C", "Order the whole queue by set"),
        ("/asets", "Every set and where it stands"),
        ("/asetsexport [json|csv]", "Download every set as a file"),
        ("/asetsimport [replace]", "Reply to a .json/.csv file to load its "
                                   "sets — replace also drops queued players "
                                   "the file does not list"),
        ("/awithdraw <player>", "Pull a player out of the auction"),
        ("/areinstate <player | lot no>, …", "Bring a withdrawn player back"),
    )),
    ("▶️ Running it", (
        ("/astart · /apause · /aresume", "Start, pause and resume the clock"),
        ("/anext", "Put the next lot on the block"),
        ("/arestart confirm", "Restart the whole auction from the first "
                              "player — every sale undone, purses back"),
        ("/aextend [seconds]", "Add time to the lot on the block"),
        ("/asold", "Sell at the standing bid"),
        ("/aunsold", "Pass the lot (refused while a bid stands)"),
        ("/aunsold 67, 88, 89", "Send those players unsold — only ones on "
                                "no squad and with no standing bid"),
        ("/aforce <player | lot no>", "That player next — now, if nothing "
                                      "is on the block"),
        ("/arecall <player | lot no>", "Take a sold player back — the buyer "
                                       "is refunded and he is the next lot"),
        ("/aundobid", "Void the standing bid and fall back"),
        ("/aaccel [go]", "Re-list everything unsold now"),
        ("/afinish [go | go quick]", "End the auction now — the rest is "
                                     "simulated lot by lot and every squad "
                                     "completed by the rules"),
        ("/afinish quick | slow | mute", "While it plays back: five lots a "
                                         "message, one a message, or straight "
                                         "to the summary"),
    )),
    ("💰 Money", (
        ("/agrant <team> | <amount>", "Correct a purse — | 5 adds ₹5 Cr, | -2 takes ₹2 Cr"),
        ("/afine <team> | <amount> [| reason]", "Fine a team — docks the purse "
                                                "as a penalty, e.g. | 2 or | "
                                                "50L | Slow over-rate"),
    )),
    ("🔒 Retention", (
        ("/aprevious [league]", "Last season's league, and which team each "
                                "franchise was — retention needs it"),
        ("/aprevteam <team> | <last season's team>", "Tie a renamed side to "
                                                     "last season's team"),
        ("/aretain <team> [| <player> | price]", "Offer a retention from last "
                                                 "season's squad — bare team "
                                                 "name lists it as buttons"),
        ("/aretainforce <team> [| <player> | price]", "Auction Manager: retain a "
                                                      "player for this team at once"),
        ("/retain [team | player] [| price]", "Manager retention negotiation for an assigned team"),
        ("/retainlock", "Manager review and finalization of assigned retentions"),
        ("/arelease [player]", "Manager release with a refund, within the release window"),
        ("/aoffers", "Retention offers still waiting"),
        ("/aretcancel <player>", "Withdraw a waiting offer"),
        ("/aunretain <player>", "Release a retained player into the pool"),
        ("/aretlock on|off [all or team]", "Lock/reopen all teams or one team; bare shows status"),
        ("/aretmode classic|dynamic", "Which retention system — the ladder, "
                                      "or owners negotiating with players"),
        ("/aretslot [add|edit|remove|move|preset]", "Dynamic slots: rating "
                                                    "range and starting price"),
        ("/aretrule [knob value]", "Dynamic rules: budget, chances, counter, "
                                   "lowball, jitter, personalities"),
        ("/aretdemand 83=13-17 | 96=28-32", "The Demand Meter's price curve"),
        ("/aretained", "Every team's retained players — open to anyone"),
    )),
    ("⭐ Rating rule", (
        ("/aratingrule <max rating> <min players>", "e.g. 83 4 — every squad "
                                                    "needs 4+ players rated ≤83"),
        ("/aratingrule off <rating> · clear", "Remove one rule, or all"),
    )),
    ("🪪 Right To Match", (
        ("/artmset on [seconds] [premium]", "RTM on — cards are automatic: "
                                            "retention spots − retained. "
                                            "/artmset off turns it off"),
        ("/artmcards <team> <cards>", "Override one franchise's card count"),
        ("/artmforce yes|no|stand", "Answer an open RTM for a franchise"),
        ("/artmundo <player>", "Undo a match — money and card back"),
    )),
    ("🆕 Expansion picks", (
        ("/aretranges · /apickranges 94-96, 0, 2, 17", "Text ranges: rating, min, max, cost in Cr; separate rows with semicolons"),
        ("/aretlimits <min> <max|auto>", "Overall range retention count, e.g. 1 5; zero remains allowed"),
        ("/apickclock <seconds> | pause|skip|shortlist", "Optional expansion timer; off by default"),
        ("/apickclock pause · resume · off", "Pause, resume with full time, or disable"),
        ("/apickorder [team | team | …]", "View or set the opening order for snake picks"),
        ("/apick <team> | <player> | [version] | [price]", "A new side signs a specific player edition"),
        ("/apickset · /apickskip · /apickundo", "Deal picks, skip a turn, undo one"),
    )),
    ("🏛 Teams", (
        ("/acall [message]", "Tag teams in the group and DM owners/co-owners; reply to an image or caption it"),
        ("/aremoveteam <team>", "Remove a team — players back in the pool, purse shared"),
        ("/aaddplayer <team> | <player> | <price> [| reason]",
         "Sign any player onto any team at a price you set — charges the "
         "purse. Pause the auction first (never while published)"),
        ("/aremoveplayer <team> | <player> [| reason]",
         "Take a player off a team — the signing price is refunded and he "
         "goes back to the pool"),
    )),
    ("🔁 Trades", (
        ("/atrade [team]", "Build a trade with another franchise or reopen your current offer"),
        ("/atradecash <amount>", "Set cash in your offer. Negative means the other team pays"),
        ("/atradecancel", "Cancel your offer or decline one made to you"),
        ("/atradeblock [add <player> [| note] | remove <player>]",
         "View or manage the players available for trade"),
        ("/atrades", "View the trade log and open offers"),
        ("/atradewindow on|off", "Open or shut every trade window"),
        ("/atraderules [rule value]", "Pre/mid-auction, post, mid-season, "
                                      "cash, players per side, limits"),
        ("/atradedeadline <12 | 48h | date | off>", "The mid-season deadline "
                                                    "(the playoffs always close it)"),
        ("/atradeapprove [id]", "Auction managers can list pending trades or approve one"),
        ("/atradeveto <id> [reason]", "Auction managers can veto an agreed trade"),
        ("/atradeundo <id>", "Auction managers can reverse a completed trade"),
        ("/atradehelp", "The full trade guide and every trade command"),
    )),
    ("🏁 The end", (
        ("/apublish", "Publish squads as a Challenge League"),
        ("/aunpublish confirm", "Undo a publish — the auction reopens paused so "
                                "you can fix squads, then /apublish again"),
        ("/aclone <name>", "Start next season from this one"),
        ("/acancel", "Cancel the auction"),
    )),
)

BOT_ADMIN_SECTION = ("👮 Auction admin appointments (bot admins only)", (
    ("/aadminadd <id | @user | reply>", "Let someone run auctions"),
    ("/aadminremove <id | @user | reply>", "Take it away again"),
))

PLAYER_SECTION = ("👥 For owners & everyone", (
    ("/bid [amount]", "Bid — bare /bid is the next minimum. Or tap the "
                      "buttons under the newest bid"),
    (" · ".join(f".{name}" for name in sorted(DOT_ALIASES)),
     "Dot shortcuts in the bound auction group"),
    ("/artm yes|no", "Answer a Right To Match"),
    ("/ainfo", "Shortcuts to auction views"),
    ("/arules", "Purse, caps, base prices, bid steps, the clock — before a lot opens"),
    ("/asets · /anextset · /anextplayer", "Sets, the next set, the next players"),
    ("/asquad [team] · /apurse [team]", "Your squad, every purse"),
    ("/ateamsummary [team]", "Every team's categorized full squad, all ratings, purse use and limits"),
    ("/aretlock · /apicks", "Who kept whom, and the expansion pick order"),
    ("/aready", "Retention progress, range counts, purses and the next draft turn"),
    ("/aeligible [team | range | role | country | cost | page]", "Browse eligible draft players; cost in Cr"),
    ("/ashortlist", "View your team's ordered automatic-pick preferences"),
    ("/asearch Bumrah", "Find a player's sale price, team, status and set"),
    ("/asoldlist · /aunsoldlist", "Everyone sold, everyone unsold"),
    ("/aleaderboard · /amybids", "Who has spent most; your own bid history"),
    ("/aboard", "The live board with quick-bid buttons"),
))

INTELLIGENCE_SECTIONS = (
    ("📊 Historical CMU stats (requires the auction setting)", (
        ("/astats [player][, season]", "Show career stats or one season. Bare uses the current lot"),
        ("/aform [player]", "Show the player's most recent performances"),
        ("/acompare <player>, <player>", "Compare two players' career stats"),
        ("/ahistory [player]", "Show past auction prices and franchises"),
    )),
    ("🔭 Scouting & valuation (requires the auction setting)", (
        ("/ascout [player]", "Review the player's form, value and risk"),
        ("/avaluation [player]", "Show an estimated value and past sales"),
        ("/aalternatives [player]", "Find similar players, with available players first"),
    )),
)


def admin_help(*, bot_admin=False):
    """Render the auction workspace, auction and trade commands for this role."""
    sections = list(ADMIN_SECTIONS)
    if bot_admin:
        sections.append(BOT_ADMIN_SECTION)
    sections.append(PLAYER_SECTION)
    sections.extend(INTELLIGENCE_SECTIONS)
    sections.append(("🏠 Auction workspace", tuple(
        (" · ".join(f"/{name}" for name in names), description)
        for names, description in NATIVE_COMMANDS
    )))

    command_pattern = r"/([a-z][a-z0-9_]*)"
    documented = {name for _, rows in sections for usage, _ in rows
                  for name in re.findall(command_pattern, usage)}
    aliases = {
        names[0]: [f"/{alias}" for alias in names[1:] if alias not in documented]
        for module, names, _ in COMMANDS if module in {"auction", "trade"}
    }

    blocks = [R.heading("🔨 Franchise Auction — admin help", size=1),
              R.paragraph(["Amounts are in ", R.bold("crore"),
                           " unless you say lakh: ", R.code("/bid 15"),
                           " is ₹15 Cr, ", R.code("/bid 75L"), " is ₹75 lakh."])]
    lines = ["🔨 <b>Franchise Auction — admin help</b>",
             "<i>Amounts are in crore unless you say lakh: "
             "<code>/bid 15</code> is ₹15 Cr, <code>/bid 75L</code> is ₹75 lakh.</i>"]
    for index, (title, rows) in enumerate(sections):
        table = [[R.cell(R.bold("Command"), header=True),
                  R.cell(R.bold("What it does"), header=True)]]
        body = []
        for cmd, what in rows:
            for name in re.findall(command_pattern, cmd):
                command_aliases = aliases.pop(name, ())
                if command_aliases:
                    cmd += " · " + " · ".join(command_aliases)
            table.append([R.cell(R.code(cmd)), R.cell(what)])
            body.append(f"<code>{_e(cmd)}</code> — {_e(what)}")
        blocks.append(R.details(R.bold(title),
                                [R.table(table, bordered=True, compact=True)],
                                is_open=index == 0))
        lines.append(f"\n<b>{_e(title)}</b>\n<blockquote expandable>"
                     + "\n".join(body) + "</blockquote>")
    blocks.append(R.pre("/apool 85-90 | Marquee\n"
                        "/anextset Marquee\n"
                        "/aretain Mumbai | Virat Kohli | 18\n"
                        "/aremoveteam Delhi | confirm", language="text"))
    lines.append("\n<b>Examples</b>\n<pre><code class=\"language-text\">"
                 "/apool 85-90 | Marquee\n/anextset Marquee\n"
                 "/aretain Mumbai | Virat Kohli | 18\n"
                 "/aremoveteam Delhi | confirm</code></pre>")
    return blocks, "\n".join(lines)


def _rating_span(slot):
    low, high = slot["min_rating"], slot["max_rating"]
    if low <= 0 and high >= 999:
        return "any rating"
    if high >= 999:
        return f"{low}+ OVR"
    return f"{low}–{high} OVR"


def retention_slots_text(season):
    """/aretslot — the slot table, numbered the way the commands take it."""
    from services import retention_negotiation as RN
    symbol = season.currency_label or "₹"
    table = RN.slots(season)
    budget = RN.budget(season)
    floors = sum(slot["floor_lakh"] for slot in table)
    lines = [f"🎚 <b>Retention slots</b> — "
             f"{'dynamic' if RN.is_dynamic(season) else 'classic (not in use)'}"]
    for index, slot in enumerate(table, start=1):
        lines.append(f"{index}. {slot['emoji']} <b>{_e(slot['label'])}</b> · "
                     f"{_rating_span(slot)} · from "
                     f"<b>{A.render_money(slot['floor_lakh'], symbol)}</b>")
    lines.append(f"\nFloors {A.render_money(floors, symbol)} · budget "
                 + (A.render_money(budget, symbol) if budget is not None
                    else "uncapped"))
    lines.append("\n<i>Edit</i>\n"
                 "<code>/aretslot add Name | 70-82 | 5 | 🧢</code>\n"
                 "<code>/aretslot edit 2 | range 86-91</code> · "
                 "<code>| price 20</code> · <code>| name X</code> · "
                 "<code>| emoji 🥈</code>\n"
                 "<code>/aretslot remove 3</code> · "
                 "<code>/aretslot move Core 1</code> · "
                 "<code>/aretslot preset 3</code> (or 2)")
    return "\n".join(lines)


def retention_rules_text(season):
    """/aretrule — every negotiation knob, and how to turn it."""
    from services import retention_negotiation as RN
    symbol = season.currency_label or "₹"
    table = RN.rules(season)
    budget = RN.budget(season)
    curve = " · ".join(f"{r}: {A.render_money(lo, symbol)}–"
                       f"{A.render_money(hi, symbol)}"
                       for r, lo, hi in table["demand_curve"])
    persona = []
    for name in RN.PERSONALITY_ORDER:
        conf = table["personalities"][name]
        persona.append(f"{RN.personality_label(name)} ×{conf['factor']:g} "
                       f"· weight {conf['weight']}"
                       + ("" if conf["enabled"] else " · <i>off</i>"))
    lines = [
        f"⚙️ <b>Retention negotiation rules</b> — mode "
        f"<b>{RN.mode(season)}</b>",
        f"💰 Budget: <b>{A.render_money(budget, symbol) if budget is not None else 'uncapped'}</b>",
        f"🎯 Chances: <b>{table['chances']}</b>",
        f"💬 Counter when an offer is ≥ <b>{table['counter_pct']}%</b> of "
        f"his price",
        f"😤 Lowball under <b>{table['lowball_pct']}%</b> → price "
        f"+<b>{table['lowball_penalty_pct']}%</b>",
        f"🎲 Jitter ±<b>{table['jitter_pct']}%</b> · ⭐ Superstar from "
        f"<b>{table['superstar_min_rating']}</b> OVR",
        f"🤝 Loyalty −<b>{table['loyal_per_season_pct']}%</b> a season, "
        f"up to −<b>{table['loyal_max_pct']}%</b>",
        f"👁 Personality shown on cards: "
        f"<b>{'yes' if table['reveal_personality'] else 'no'}</b>",
        "", "<b>Demand curve</b>", _e(curve), "", "<b>Personalities</b>",
        *persona, "",
        "<i>Edit</i>",
        "<code>/aretmode dynamic</code> · <code>/aretmode classic</code>",
        "<code>/aretrule budget 53</code> · <code>chances 3</code> · "
        "<code>counter 90</code> · <code>lowball 75 5</code> · "
        "<code>jitter 4</code> · <code>superstar 93</code> · "
        "<code>loyal 3 12</code> · <code>reveal on</code>",
        "<code>/aretrule personality demanding 1.12 25</code> · "
        "<code>/aretrule personality money off</code>",
        "<code>/aretdemand 83=13-17 | 89=20-24 | 96=28-32</code>",
        "<code>/aretrule reset</code>",
    ]
    return "\n".join(lines)


VERDICT_MARK = {"accept": "✅", "counter": "💰", "reject": "❌",
                "walkout": "🔴"}


def retention_talk_card(session, season, talk):
    """The negotiation, as the room sees it. HTML — it carries the buttons."""
    from services import retention_negotiation as RN
    symbol = season.currency_label or "₹"
    franchise = _franchise(session, talk.franchise_id)
    table = RN.rules(season)
    slot = next((s for s in RN.slots(season) if s["key"] == talk.slot_key),
                None)
    low, high = RN.demand_range(table, talk.rating)
    lines = [f"🤝 <b>Retention talks</b> — {_e(franchise.name if franchise else '?')}",
             f"<blockquote><b>{_e(talk.player_name)}</b> · {talk.rating} OVR"]
    if slot:
        lines.append(f"{slot['emoji']} {_e(slot['label'])} slot · starts at "
                     f"{A.render_money(slot['floor_lakh'], symbol)}")
    lines.append(f"📈 Demand: <b>{_e(RN.demand_meter(table, talk.rating))}</b>")
    lines.append(f"💭 Expected: {A.render_money(low, symbol)}–"
                 f"{A.render_money(high, symbol)}")
    if table["reveal_personality"] or talk.status != RN.TALK_OPEN:
        lines.append(f"🧠 {RN.personality_label(talk.personality)}"
                     + (f" · {talk.tenure} season(s) with you"
                        if talk.tenure else ""))
    lines[-1] += "</blockquote>"
    if talk.last_offer_lakh is not None and talk.last_verdict:
        mark = VERDICT_MARK.get(talk.last_verdict, "")
        lines.append(f"Offer {talk.attempts}: "
                     f"<b>{A.render_money(talk.last_offer_lakh, symbol)}</b>")
        lines.append(f"{mark} <i>“{_e(talk.last_reply or '')}”</i>")
    if talk.status == RN.TALK_SIGNED:
        lines.append(f"\n✅ <b>PLAYER RETAINED 🔒</b> for "
                     f"{A.render_money(talk.signed_price_lakh, symbol)}")
    elif talk.status == RN.TALK_FAILED:
        lines.append("\n🔴 <b>RETENTION FAILED</b> — he enters the auction 🔨")
    elif talk.status == RN.TALK_WITHDRAWN:
        lines.append("\n🚫 <b>Talks withdrawn.</b>")
    else:
        left = RN.chances_left(season, talk)
        lines.append("")
        lines.append("🎯 Chances left: " + "🟢" * left
                     + "⚪" * max(0, table["chances"] - left)
                     + (" ⚠️ <b>Final offer</b>" if left == 1 else ""))
        if talk.counter_lakh:
            lines.append(f"💰 He asks <b>{A.render_money(talk.counter_lakh, symbol)}</b>"
                         f" — take it with the button, or offer again.")
        budget_left = RN.budget_left(session, season, franchise) if franchise else None
        if budget_left is not None:
            lines.append(f"👛 Retention budget left: "
                         f"{A.render_money(budget_left, symbol)}")
        lines.append(f"Offer with <code>/retain {_e(talk.player_name)} | "
                     f"&lt;price&gt;</code>")
    return "\n".join(lines)


def retention_talk_keyboard(season, talk):
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    from services import retention_negotiation as RN
    if talk.status != RN.TALK_OPEN:
        return None
    row = []
    if talk.counter_lakh:
        row.append(InlineKeyboardButton(
            f"✅ Accept {A.render_money(talk.counter_lakh, season.currency_label or '₹')}",
            callback_data=f"au_rtn_{talk.id}_ask"))
    row.append(InlineKeyboardButton(
        "🚫 Cancel talks" if not talk.attempts else "🏳️ Walk away (→ auction)",
        callback_data=f"au_rtn_{talk.id}_bye"))
    return InlineKeyboardMarkup([row])


def retention_offer_card(session, season, offer):
    """The card an owner presses Accept on. HTML — it carries the buttons."""
    franchise = _franchise(session, offer.franchise_id)
    price = A.offer_price(season, franchise, offer) if franchise else offer.price_lakh
    kept = int(franchise.retained_count or 0) if franchise else 0
    # Once accepted, this retention is already counted in ``kept``.
    slab = kept if offer.status == A.OFFER_ACCEPTED else kept + 1
    who = A.owner_ping(franchise) if franchise else "?"
    status = {A.OFFER_ACCEPTED: "✅ <b>Accepted</b>",
              A.OFFER_DECLINED: "❌ <b>Declined</b>",
              A.OFFER_CANCELLED: "🚫 <b>Withdrawn</b>"}.get(offer.status)
    lines = ["🔒 <b>Retention offer</b>",
             f"<blockquote><b>{_e(offer.player_name)}</b> → "
             f"<b>{_e(franchise.name if franchise else '?')}</b>\n"
             f"💰 {_money(season, price)} · retention "
             f"{slab}/{season.max_retentions}</blockquote>"]
    if status:
        lines.append(status)
    else:
        lines.append(f"{who}, only your franchise can accept this.")
        if franchise is not None:
            lines.append(f"👛 Purse now: {_money(season, franchise.purse_remaining_lakh)}")
    return "\n".join(lines)


def retention_offer_keyboard(offer):
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    if offer.status != A.OFFER_PENDING:
        return None
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ Accept retention",
                             callback_data=f"au_ret_{offer.id}_yes"),
        InlineKeyboardButton("❌ Decline", callback_data=f"au_ret_{offer.id}_no"),
    ]])


# ── Sending ──────────────────────────────────────────────────────────

def html_parts(html_text, limit=TEXT_LIMIT - 96):
    """``html_text`` cut into messages that each fit Telegram.

    Cut at blank lines first, which is where every renderer here puts its
    section breaks — a ``<blockquote>`` never contains one, so no tag is ever
    cut in half. Only a single section longer than a whole message falls back
    to cutting at line breaks.
    """
    if len(html_text) <= limit:
        return [html_text]
    parts = []
    for chunk in split_html("", html_text.split("\n\n"), limit=limit,
                            joiner="\n\n"):
        chunk = chunk.strip("\n")
        if len(chunk) <= limit:
            parts.append(chunk)
        else:
            parts.extend(p.strip("\n") for p in
                         split_html("", chunk.split("\n"), limit=limit))
    return [p for p in parts if p]


async def send(bot, chat_id, blocks, html_text, *, reply_markup=None,
               reply_to_message_id=None):
    """A rich message, or the HTML when rich is off, refused or unavailable.

    Uses the shared native transport and recovery. An HTML fallback too long
    for one message goes out in parts (buttons on the last, quote on the first).
    """
    try:
        sent = await R._post_rich(
            bot, chat_id, blocks, reply_markup, reply_to_message_id,
            fallback_text=html_text)
        if sent is not None:
            return sent
    except Exception:
        logger.warning('Auction rich rendering failed; preserving formatted HTML',
                       exc_info=True)
    parts = html_parts(html_text)
    sent = None
    for index, part in enumerate(parts):
        kwargs = {}
        if index == 0 and reply_to_message_id is not None:
            kwargs["reply_to_message_id"] = reply_to_message_id
        with R.legacy_delivery():
            sent = await bot.send_message(
                chat_id=chat_id, text=part, parse_mode="HTML",
                disable_web_page_preview=True,
                reply_markup=reply_markup if index == len(parts) - 1 else None,
                **kwargs)
    return sent


async def edit(bot, chat_id, message_id, blocks, *, reply_markup=None,
               html_text=None):
    """Edit a message into ``blocks``. True, False, or None (not attempted).

    "Not modified" is a success here, as it is for the HTML board: two ticks
    can render the same thing.

    Pass ``html_text`` for a message somebody is *driving* — a paged card whose
    buttons edit it in place. Without it a chat where rich text is off, refused
    or unavailable gets no edit at all, which is a button that does nothing; with
    it the edit falls back to HTML the same way :func:`send` does. The board
    leaves it out on purpose: it has its own HTML edit path and re-renders on the
    next tick anyway.
    """
    attempted = bool(R.rich_text_enabled(bot, 'editMessageText') and blocks
                     and getattr(bot, '_post', None))
    try:
        if await R.edit_rich_message(
                bot, chat_id, message_id, blocks, reply_markup=reply_markup,
                fallback_text=html_text):
            return True
    except Exception:
        logger.warning('Auction rich edit failed; preserving formatted HTML',
                       exc_info=True)
    if html_text is None:
        return False if attempted else None
    try:
        # Only the first part: an edit replaces one message, so a card driven by
        # buttons has to fit one. html_parts caps it rather than losing the tail
        # to Telegram's length limit.
        with R.legacy_delivery():
            await bot.edit_message_text(
                chat_id=chat_id, message_id=message_id,
                text=html_parts(html_text)[0], parse_mode="HTML",
                disable_web_page_preview=True, reply_markup=reply_markup)
        return True
    except Exception as exc:
        if "not modified" in str(exc).lower():
            return True
        logger.warning("auction HTML edit failed: %s", exc)
        return False


# ── Retention: last season's squad, and last season's teams ─────────

PICK_CB = "au_rpk_"
PICK_PAGE = 24
PICK_MARK = {"kept": "🔒", "talks": "🤝", "gone": "🔨"}


def retention_picker(session, season, franchise, mode, page=0):
    """``(html, keyboard)``: the franchise's last-season squad as buttons.

    ``mode`` is what a tap does — ``o`` posts an /aretain offer, ``f`` retains
    at once (/aretainforce), ``r`` opens dynamic talks (/retain). Players who
    are already kept, in talks or gone to the auction are listed without a
    button, so the list doubles as the franchise's retention sheet.
    """
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    from services import retention_negotiation as RN
    symbol = season.currency_label or "₹"
    rows = RN.retention_candidates(session, season, franchise)
    verb = {"o": "offer a retention", "f": "retain at once",
            "r": "open talks"}.get(mode, "pick")
    lines = [f"🔒 <b>{_e(franchise.name)}</b> — last season's squad "
             f"({len(rows)})"]
    if not rows:
        lines.append("Nobody from last season was found for this franchise. "
                     "Check its last-season team with /aprevious.")
        return "\n".join(lines), None
    dynamic = RN.is_dynamic(season)
    table = RN.rules(season) if dynamic else None
    pages = max(1, (len(rows) + PICK_PAGE - 1) // PICK_PAGE)
    page = max(0, min(int(page), pages - 1))
    chunk = rows[page * PICK_PAGE:(page + 1) * PICK_PAGE]
    buttons, row = [], []
    for player, state, note in chunk:
        mark = PICK_MARK.get(state, "▫️")
        extra = ""
        if dynamic and state == "free":
            low, high = RN.demand_range(table, player.rating)
            extra = (f" · {A.render_money(low, symbol)}–"
                     f"{A.render_money(high, symbol)}")
        tail = f" — {_e(note)}" if note else ""
        lines.append(f"{mark} {_e(player.name)} · {player.rating} · "
                     f"{_e(player.category or '')}{extra}{tail}")
        if state == "free":
            row.append(InlineKeyboardButton(
                f"{player.name} · {player.rating}"[:40],
                callback_data=f"{PICK_CB}{mode}_{franchise.id}_{player.id}"))
            if len(row) == 2:
                buttons.append(row)
                row = []
    if row:
        buttons.append(row)
    if pages > 1:
        nav = []
        if page > 0:
            nav.append(InlineKeyboardButton(
                "◀", callback_data=f"{PICK_CB}pg_{mode}_{franchise.id}_{page - 1}"))
        nav.append(InlineKeyboardButton(f"{page + 1}/{pages}",
                                        callback_data=f"{PICK_CB}noop"))
        if page < pages - 1:
            nav.append(InlineKeyboardButton(
                "▶", callback_data=f"{PICK_CB}pg_{mode}_{franchise.id}_{page + 1}"))
        buttons.append(nav)
    lines.append(f"\n<i>Tap a player to {verb}.</i> 🔒 kept · 🤝 in talks · "
                 f"🔨 in the auction")
    if mode == "o":
        lines.append("<i>A tap uses the ladder's price; for another, type "
                     f"</i><code>/aretain {_e(franchise.name)} | name | 20</code>")
    return "\n".join(lines), (InlineKeyboardMarkup(buttons) if buttons else None)


def previous_teams_view(session, season):
    """``(html, keyboard)``: which team each franchise was last season.

    A franchise nobody could match — usually one that changed its name — gets
    a row of buttons, one per last-season team still unclaimed.
    """
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    league_id = getattr(season, "previous_league_id", None)
    if not league_id:
        return ("🗓 <b>Last season</b> — this auction follows no league yet, "
                "so nobody can be retained.\n"
                "Link one with <code>/aprevious &lt;league name or id&gt;</code>."
                ), None
    from models import ChallengeLeague, ChallengePlayer
    league = (session.query(ChallengeLeague)
              .filter(ChallengeLeague.id == int(league_id)).first())
    links = A.previous_team_links(session, season)
    claimed = {team.id for _f, team in links.values()}
    free = [t for t in A.league_teams(session, league_id) if t.id not in claimed]
    lines = [f"🗓 <b>Last season</b> — "
             f"{_e(league.name if league else f'league #{league_id}')}"]
    buttons = []
    for franchise in A.franchises(session, season.id):
        link = links.get(franchise.id)
        if link is not None:
            team = link[1]
            count = (session.query(ChallengePlayer.id)
                     .filter(ChallengePlayer.team_id == team.id,
                             ChallengePlayer.source_player_id.isnot(None))
                     .count())
            pinned = "📌" if franchise.previous_team_id == team.id else "✅"
            same = (team.name or "").strip().lower() == (franchise.name or "").strip().lower()
            lines.append(f"{pinned} <b>{_e(franchise.name)}</b>"
                         + ("" if same else f" ← was <b>{_e(team.name)}</b>")
                         + f" · {count} players")
        else:
            lines.append(f"❓ <b>{_e(franchise.name)}</b> — no team found")
            row = []
            for team in free[:6]:
                row.append(InlineKeyboardButton(
                    f"{franchise.name[:14]} = {team.name[:18]}",
                    callback_data=f"{PICK_CB}tm_{franchise.id}_{team.id}"))
                if len(row) == 2:
                    buttons.append(row)
                    row = []
            if row:
                buttons.append(row)
    if free:
        lines.append("\nUnclaimed last-season teams: "
                     + ", ".join(_e(t.name) for t in free))
    lines.append("\n📌 pinned by id — a rename can't break it.\n"
                 "<i>Fix one by hand:</i> "
                 "<code>/aprevteam Kochi | Kochi Tuskers</code> "
                 "(<code>| none</code> clears it)")
    return "\n".join(lines), (InlineKeyboardMarkup(buttons) if buttons else None)
