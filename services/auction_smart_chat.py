"""Auction smart chat — strict informational query routing (Phase 4).

Flag ``smart_chat``. A read-only convenience layer for an auction-bound group: a
handful of **strict, deterministic** natural-language patterns ("stats Kohli",
"compare X and Y", "who bought X", "who is next", "my squad/purse") are routed to
the existing read-only readers and answered. Everything else is ignored, so the
handler never interferes with ordinary chat.

Non-negotiables:

* **Bids stay explicit.** Nothing here ever places a bid or writes auction state;
  free text is only ever answered with information. ``/bid`` and the inline
  buttons remain the only way to bid.
* **Deterministic, not conversational.** The router is a small regex table, not a
  language model — a message either matches a known shape or is left alone.
* **Gated & off by default.** The handler only acts when the chat has an auction
  bound **and** ``intel_enabled(season, "smart_chat")`` is true.

``route(text)`` returns ``(kind, args)`` or ``None``. ``answer(...)`` runs the
matched read and returns a reply: ``(blocks, html)`` for a rich card, a plain
HTML ``str`` for a line, or ``None`` to stay silent.
"""

from __future__ import annotations

import html
import logging
import re

from services import auction_intel as AI
from services import auction_service as A

logger = logging.getLogger(__name__)


def _e(text):
    return html.escape(str(text if text is not None else ""))


# Strict patterns. Each is anchored and specific so ordinary chat does not trip
# it. Order matters: the first match wins.
_PATTERNS = (
    ("compare", re.compile(r"^compare\s+(?P<a>.+?)\s+(?:and|vs\.?|v|versus)\s+(?P<b>.+?)\s*\??$", re.I)),
    ("history", re.compile(r"^who\s+(?:bought|has|got)\s+(?P<name>.+?)\s*\??$", re.I)),
    ("next", re.compile(r"^who(?:'s|\s+is)?\s+next\s*\??$", re.I)),
    ("next", re.compile(r"^next\s+(?:player|set|up)\s*\??$", re.I)),
    ("mypurse", re.compile(r"^(?:my\s+purse|how\s+much\s+(?:purse|money|can\s+i\s+(?:bid|spend)))\s*\??$", re.I)),
    ("mysquad", re.compile(r"^my\s+squad\s*\??$", re.I)),
    ("stats", re.compile(r"^(?:stats?|cmu\s*stats?)\s+(?P<name>.+?)\s*\??$", re.I)),
    ("stats", re.compile(r"^(?P<name>.+?)\s+(?:stats?|cmu\s*stats?)\s*\??$", re.I)),
)


def route(text):
    """``(kind, args)`` for a recognised informational query, else ``None``.

    ``args`` is ``None``, a name string, or a ``(name_a, name_b)`` tuple.
    """
    t = (text or "").strip()
    if not t or t.startswith(("/", ".")):
        return None
    # Keep it to one short line — a paragraph is conversation, not a query.
    if len(t) > 80 or "\n" in t:
        return None
    for kind, pat in _PATTERNS:
        m = pat.match(t)
        if not m:
            continue
        if kind == "compare":
            return kind, (m.group("a").strip(), m.group("b").strip())
        if kind in ("history", "stats"):
            return kind, m.group("name").strip()
        return kind, None
    return None


def _stats_answer(session, season, name):
    r = AI.resolve(session, name)
    if r.status == "ambiguous":
        return (f"🔎 “{_e(name)}” matches more than one player — try "
                f"<code>/astats {_e(name)}</code> with the version.")
    if r.status != "ok":
        return None  # stay silent on a non-match; this is ambient chat
    try:
        return AI.career_card(session, r.identity, refs=A.featured_seasons(season))
    except Exception:
        logger.warning("smart_chat: career_card failed", exc_info=True)
        return AI.career_block(session, r.identity)


def _compare_answer(session, name_a, name_b):
    ra, rb = AI.resolve(session, name_a), AI.resolve(session, name_b)
    if ra.status != "ok" or rb.status != "ok":
        return None
    try:
        return AI.compare_block(session, ra.identity, rb.identity)
    except Exception:
        logger.warning("smart_chat: compare_block failed", exc_info=True)
        return None


def _history_answer(session, name):
    r = AI.resolve(session, name)
    if r.status != "ok":
        return None
    return AI.history_block(session, r.identity)


def _next_answer(session, season):
    live = A.current_lot(session, season)
    nxt = A.next_set(session, season)
    bits = []
    if live is not None:
        bits.append(f"🔨 On the block: <b>{_e(live.name)}</b>")
    if nxt is not None:
        bits.append(f"⏭ Next set: <b>{_e(nxt['name'])}</b> ({nxt['queued']} queued)")
    if not bits:
        return None
    return "\n".join(bits)


def _purse_answer(session, season, franchise):
    if franchise is None:
        return None
    sym = getattr(season, "currency_label", None) or "₹"
    remaining = A.render_money(franchise.purse_remaining_lakh, sym)
    max_bid = A.render_money(A.max_bid_now(season, franchise), sym)
    return (f"👛 <b>{_e(franchise.name)}</b>: {_e(remaining)} left · "
            f"max legal bid now {_e(max_bid)}")


def _squad_answer(session, season, franchise):
    if franchise is None:
        return None
    size = int(franchise.squad_size or 0)
    overseas = A.overseas_count(session, franchise.id)
    return (f"👥 <b>{_e(franchise.name)}</b>: {size}/{season.max_squad_size} "
            f"players · {overseas} overseas · see /myauction")


def answer(session, season, user_id, routed):
    """Run a routed query. Returns ``(blocks, html)``, an HTML ``str``, or
    ``None`` (stay silent). Never writes; never bids."""
    kind, args = routed
    if kind == "stats":
        return _stats_answer(session, season, args)
    if kind == "compare":
        return _compare_answer(session, *args)
    if kind == "history":
        return _history_answer(session, args)
    if kind == "next":
        return _next_answer(session, season)
    if kind in ("mypurse", "mysquad"):
        franchise = (A.franchise_for_actor(session, season.id, user_id)
                     if user_id else None)
        if kind == "mypurse":
            return _purse_answer(session, season, franchise)
        return _squad_answer(session, season, franchise)
    return None
