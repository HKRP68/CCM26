"""Auction Intelligence — read-only historical CMU stats for the auction.

This is the shared façade every Auction Intelligence feature reads through. It
**never writes auction state and never touches the bidding engine**; it only
resolves a player's identity and reads existing stat stores, returning plain
dicts (safe to cache) plus small Telegram-HTML formatters.

Design rules (match the rest of the repo):

* **Reuse, don't re-derive.** Career totals come from
  ``services.global_stats_service`` (which sums ``PlayerGameStats`` across every
  owner, exactly as ``/gstats`` does); identity/version handling comes from
  ``services.player_query`` and ``services.player_name_display``. No second copy
  of any stat formula.
* **Never fabricate.** When a player has no record, the readers return
  ``has_data=False`` and the formatters print :data:`NO_RECORD`. Nothing here
  invents numbers, and nothing here changes a rating or a simulation
  probability.
* **Fail soft.** A stats-store problem must never break a live auction, so the
  readers catch and degrade to "no record" rather than raising into a board
  render. Gating (``auction_service.intel_enabled``) is the caller's job.
* Session-first, no Flask and no Telegram imports, so services and tests can
  both use it.

Identity: an :class:`Identity` carries the *display* fields (from the auction
lot snapshot when resolved from a lot, else the master card) and ``card_ids`` —
every card version that shares one base cricketer (via ``Player.parent_player_id``)
so a *combined career* can be read across editions, while a single id reads one
edition. Unrelated players that merely share a name are never merged: name
resolution that lands on two distinct base cards returns ``ambiguous`` with the
candidates for the caller to choose between.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
import html
import logging
import threading
from time import monotonic

from sqlalchemy import func, or_

from models import Player
from services.player_query import master_player_query, ordered
from services.player_name_display import _name_key, compact_player_name
from services import global_stats_service as G
from services import rich_message as R

logger = logging.getLogger(__name__)

NO_RECORD = "No CMU historical record available"

# A player on the block is typically up for ~30s and the same stats are read on
# every board edit and button tap during that window, so a short TTL turns a
# burst of identical lookups into one query without ever showing stale history
# that matters. Plain-dict results only — never ORM rows — so a cached value is
# safe to hand back under a different DB session.
_CACHE_TTL = 20.0
_CACHE_MAX = 256
_cache: "dict[tuple, tuple[float, object]]" = {}
_cache_lock = threading.Lock()


def invalidate():
    """Drop every cached lookup (e.g. after a sale changes the record)."""
    with _cache_lock:
        _cache.clear()


def _cached(key, build):
    now = monotonic()
    with _cache_lock:
        hit = _cache.get(key)
        if hit is not None and now - hit[0] < _CACHE_TTL:
            return hit[1]
    value = build()
    with _cache_lock:
        if len(_cache) >= _CACHE_MAX:
            # Cheap bound: oldest-inserted first.
            for old in list(_cache.keys())[: _CACHE_MAX // 4]:
                _cache.pop(old, None)
        _cache[key] = (now, value)
    return value


# ──────────────────────────────────────────────────────────────────────
# Identity resolution
# ──────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Identity:
    """A resolved player: display fields + the card ids to read stats from."""
    name: str
    version: str | None = None
    rating: int | None = None
    role: str | None = None
    country: str | None = None
    player_id: int | None = None          # the representative card id
    base_id: int | None = None            # the base-card id (version root)
    card_ids: tuple[int, ...] = ()        # every version's card id
    source: str = "name"                  # 'lot' | 'name' | 'snapshot'


@dataclass
class Resolution:
    status: str                            # 'ok' | 'ambiguous' | 'not_found'
    identity: Identity | None = None
    candidates: list = field(default_factory=list)


def _version_cards(session, base_id):
    """Every card that is this base card or a version of it."""
    return (session.query(Player)
            .filter(or_(Player.id == base_id, Player.parent_player_id == base_id))
            .all())


def _identity_from_card(session, card):
    """Build an :class:`Identity` from a master card, gathering its versions."""
    base_id = card.parent_player_id or card.id
    cards = _version_cards(session, base_id) or [card]
    rep = next((c for c in cards if c.id == base_id), None) or max(
        cards, key=lambda c: (c.rating or 0))
    return Identity(
        name=rep.name,
        version=getattr(rep, "version", None),
        rating=rep.rating,
        role=rep.category,
        country=rep.country,
        player_id=rep.id,
        base_id=base_id,
        card_ids=tuple(sorted(c.id for c in cards)),
        source="name",
    )


def resolve(session, text):
    """Resolve a typed name to a single player, or report ambiguity/absence.

    Exact (case/space/dot-insensitive) name matches win over substring matches.
    Matches are grouped by base cricketer; one group ⇒ ``ok`` (combined across
    its versions), several ⇒ ``ambiguous`` with one candidate per cricketer —
    two different players who share a name are never silently merged.
    """
    text = (text or "").strip()
    if not text:
        return Resolution("not_found")
    try:
        rows = ordered(master_player_query(session, {"q": text})).limit(80).all()
    except Exception:
        logger.warning("auction_intel: player lookup failed", exc_info=True)
        return Resolution("not_found")
    if not rows:
        return Resolution("not_found")

    key = _name_key(text)
    exact = [p for p in rows if _name_key(p.name) == key]
    pool = exact or rows

    groups: "dict[int, list]" = {}
    for p in pool:
        groups.setdefault(p.parent_player_id or p.id, []).append(p)

    if len(groups) == 1:
        cards = next(iter(groups.values()))
        rep = max(cards, key=lambda c: (c.rating or 0))
        return Resolution("ok", _identity_from_card(session, rep))

    candidates = []
    for cards in groups.values():
        rep = max(cards, key=lambda c: (c.rating or 0))
        candidates.append(_identity_from_card(session, rep))
    candidates.sort(key=lambda i: (-(i.rating or 0), i.name))
    return Resolution("ambiguous", None, candidates)


def identity_from_base(session, base_id):
    """Rebuild an :class:`Identity` from a base-card id (callback round-trip)."""
    try:
        card = session.get(Player, int(base_id))
    except Exception:
        return None
    if card is None:
        return None
    return _identity_from_card(session, card)


def resolve_for_lot(session, lot):
    """Resolve the player of an auction lot.

    The lot's snapshot is authoritative for *display* (the catalogue may have
    drifted since pool build), but stats are read from the live master card by
    ``player_id`` when it still exists — falling back to a name match when the
    card was deleted (``player_id`` set NULL).
    """
    disp = dict(name=lot.name, version=getattr(lot, "version", None),
                rating=lot.rating, role=lot.category, country=lot.country)
    pid = getattr(lot, "player_id", None)
    if pid:
        card = session.get(Player, pid)
        if card is not None:
            return replace(_identity_from_card(session, card),
                           source="lot", **disp)
    r = resolve(session, lot.name)
    if r.status == "ok":
        return replace(r.identity, source="lot", **disp)
    return Identity(player_id=pid, base_id=None, card_ids=(),
                    source="snapshot", **disp)


# ──────────────────────────────────────────────────────────────────────
# Stat readers (plain dicts; cacheable; never raise into a live auction)
# ──────────────────────────────────────────────────────────────────────

def career(session, card_ids, *, combined=True):
    """Career totals for these card ids (combined across versions, or one).

    Thin wrapper over ``global_stats_service`` so the numbers are byte-identical
    to ``/gstats``. ``has_data`` is False when the cricketer has never batted or
    bowled in any recorded match.
    """
    ids = tuple(sorted(int(i) for i in card_ids))
    if not ids:
        return {"has_data": False, "totals": G._empty_totals(),
                "derived": G.derived(G._empty_totals()), "hs": "-", "bbf": "-"}

    def build():
        try:
            totals = G.aggregate_stats(session, list(ids))
        except Exception:
            logger.warning("auction_intel: career aggregate failed", exc_info=True)
            totals = G._empty_totals()
        has = bool(totals.get("bat_inns") or totals.get("bowl_inns"))
        return {"has_data": has, "totals": totals, "derived": G.derived(totals),
                "hs": G.hs_str(totals), "bbf": G.bbf_str(totals)}

    return _cached(("career", ids), build)


def per_version(session, card_ids):
    """Innings/runs/wickets per edition, for a card that has variants."""
    ids = [int(i) for i in card_ids]
    if len(ids) < 2:
        return []
    try:
        cards = session.query(Player).filter(Player.id.in_(ids)).all()
        rows = G.per_version(session, cards)
    except Exception:
        logger.warning("auction_intel: per-version failed", exc_info=True)
        return []
    return [{"name": r["player"].name,
             "version": getattr(r["player"], "version", None) or "Base",
             "bat_inns": r["totals"]["bat_inns"],
             "runs": r["totals"]["runs"],
             "wickets": r["totals"]["wickets_taken"]}
            for r in rows]


# The season stat columns shared verbatim by TournamentPlayerStats and
# StatsSeasonPlayer — summed across every manager who played the card.
_SEASON_SUMS = ("matches", "bat_innings", "bat_runs", "bat_balls", "bat_outs",
                "bat_fours", "bat_sixes", "fifties", "hundreds", "ducks",
                "bowl_innings", "bowl_wickets", "bowl_runs", "bowl_balls",
                "three_fers", "five_fers", "hattricks", "potm")


def _season_line(name, summed, hs):
    runs = summed.get("bat_runs", 0)
    outs = summed.get("bat_outs", 0)
    balls = summed.get("bat_balls", 0)
    conceded = summed.get("bowl_runs", 0)
    wkts = summed.get("bowl_wickets", 0)
    bowl_balls = summed.get("bowl_balls", 0)
    return {
        "season": name,
        "matches": summed.get("matches", 0),
        "runs": runs,
        "bat_inns": summed.get("bat_innings", 0),
        "bat_avg": round(runs / outs, 2) if outs else 0.0,
        "bat_sr": round(runs * 100 / balls, 2) if balls else 0.0,
        "fifties": summed.get("fifties", 0) or 0,
        "hundreds": summed.get("hundreds", 0) or 0,
        "hs": hs or 0,
        "wickets": wkts,
        "economy": round(conceded * 6 / bowl_balls, 2) if bowl_balls else 0.0,
        "five_fers": summed.get("five_fers", 0) or 0,
        "potm": summed.get("potm", 0) or 0,
    }


def _grouped_seasons(session, model, join_model, join_on, group_col, name_col,
                     ids, ref_prefix):
    cols = [func.sum(getattr(model, n)) for n in _SEASON_SUMS]
    rows = (session.query(group_col, name_col, func.max(model.highest_score), *cols)
            .join(join_model, join_on)
            .filter(model.player_id.in_(ids))
            .group_by(group_col, name_col)
            .all())
    out = []
    for row in rows:
        gid, name, hs = row[0], row[1], row[2]
        summed = {n: int(v or 0) for n, v in zip(_SEASON_SUMS, row[3:])}
        line = _season_line(name, summed, int(hs or 0))
        line["id"] = gid
        # A source-aware ref ("t:<id>" live tournament, "s:<id>" archived
        # season) — the two stores are grouped separately, so the source is
        # known here. This is what the auction's "featured competitions" filter
        # matches on (see services/season_archive.py's ref encoding).
        line["ref"] = f"{ref_prefix}:{gid}"
        out.append(line)
    return out


def seasons(session, card_ids, refs=None):
    """Season-wise lines across live tournaments and archived past seasons.

    One line per competition, summed across every manager who played the card.
    Best bowling is deliberately left to the career block (its wickets-then-runs
    tiebreak can't be a single grouped aggregate); a season line shows wickets
    and economy. ``refs`` (a collection of ``"t:<id>"``/``"s:<id>"`` strings, an
    auction's *featured competitions*) narrows the result; empty/None ⇒ all.
    """
    ids = tuple(sorted(int(i) for i in card_ids))
    if not ids:
        return []

    def build():
        from models import Tournament, TournamentPlayerStats, StatsSeason, StatsSeasonPlayer
        lines = []
        try:
            lines += _grouped_seasons(
                session, TournamentPlayerStats, Tournament,
                Tournament.id == TournamentPlayerStats.tournament_id,
                TournamentPlayerStats.tournament_id, Tournament.name, list(ids), "t")
        except Exception:
            logger.warning("auction_intel: tournament seasons failed", exc_info=True)
        try:
            lines += _grouped_seasons(
                session, StatsSeasonPlayer, StatsSeason,
                StatsSeason.id == StatsSeasonPlayer.season_id,
                StatsSeasonPlayer.season_id, StatsSeason.name, list(ids), "s")
        except Exception:
            logger.warning("auction_intel: archived seasons failed", exc_info=True)
        # Most active first.
        lines.sort(key=lambda s: (-(s.get("matches") or 0), s.get("season") or ""))
        return lines

    # Cache the full (unfiltered) list, then narrow — so two auctions with
    # different featured sets never read each other's cached slice.
    full = _cached(("seasons", ids), build)
    wanted = {r for r in (refs or []) if r}
    if wanted:
        return [line for line in full if line.get("ref") in wanted]
    return full


def recent_form(session, card_ids, n=5):
    """The card's last ``n`` recorded match performances, newest first.

    Read across every owner (``PlayerFormHistory`` keeps the last five per
    owner), so this is "the most recent matches this card appeared in", not one
    manager's form. Raw performances only — no owner-relative form score, which
    needs a user baseline this context does not have.
    """
    ids = [int(i) for i in card_ids]
    if not ids:
        return {"has_data": False, "games": []}
    try:
        from models import PlayerFormHistory
        rows = (session.query(PlayerFormHistory)
                .filter(PlayerFormHistory.player_id.in_(ids))
                .order_by(PlayerFormHistory.recorded_at.desc())
                .limit(n).all())
    except Exception:
        logger.warning("auction_intel: recent form failed", exc_info=True)
        return {"has_data": False, "games": []}
    games = [{"runs": r.runs or 0, "balls": r.balls or 0, "out": bool(r.out),
              "wickets": r.wickets or 0, "runs_conceded": r.runs_conceded or 0,
              "overs": r.overs_bowled or 0} for r in rows]
    return {"has_data": bool(games), "games": games}


def auction_history(session, card_ids):
    """Every past auction sale of this card: season, price, franchise, how."""
    ids = [int(i) for i in card_ids]
    if not ids:
        return []
    try:
        from models import AuctionLot, AuctionFranchise, AuctionSeason
        rows = (session.query(AuctionLot, AuctionSeason.name, AuctionFranchise.name)
                .join(AuctionSeason, AuctionSeason.id == AuctionLot.season_id)
                .outerjoin(AuctionFranchise,
                           AuctionFranchise.id == AuctionLot.sold_to_id)
                .filter(AuctionLot.player_id.in_(ids),
                        AuctionLot.status == "sold")
                .order_by(AuctionLot.season_id.desc(), AuctionLot.lot_no.asc())
                .all())
    except Exception:
        logger.warning("auction_intel: auction history failed", exc_info=True)
        return []
    return [{"season": sname, "price_lakh": lot.sold_price_lakh,
             "franchise": fname, "acquisition": getattr(lot, "acquisition", None)}
            for lot, sname, fname in rows]


# ──────────────────────────────────────────────────────────────────────
# Telegram-HTML formatters (pure; small; no Telegram import)
# ──────────────────────────────────────────────────────────────────────

def _e(text):
    return html.escape(str(text if text is not None else ""))


def _role_shows(role):
    """Which stat halves to show for a role: (show_batting, show_bowling).

    Bowler → bowling only; All-rounder → both; Batsman / Wicket-Keeper / unknown
    → batting only. Keeps a card to the stats that matter for the player's job
    rather than padding it with the discipline they barely practise.
    """
    r = (role or "").lower()
    if "all" in r or "round" in r:
        return (True, True)
    if "bowl" in r and "keep" not in r and "wk" not in r:
        return (False, True)
    return (True, False)


def header(identity):
    """A one-line player header: ⭐ rating · role · country · version."""
    bits = [f"<b>{_e(identity.name)}</b>"]
    tail = []
    if identity.rating:
        tail.append(f"⭐ {identity.rating}")
    if identity.role:
        tail.append(_e(identity.role))
    if identity.country:
        tail.append(_e(identity.country))
    ver = identity.version
    if ver and str(ver).lower() != "base":
        tail.append(_e(ver))
    if tail:
        bits.append(" · ".join(tail))
    return "\n".join(bits)


def compact_line(session, identity):
    """The one compact CMU line for the live board. Never more than a line.

    Batting then bowling, each shown only if there is data; a cricketer with no
    record gets a short "no record" note rather than a row of zeros.
    """
    data = career(session, identity.card_ids)
    if not data["has_data"]:
        return f"📊 CMU: {NO_RECORD}"
    t, d = data["totals"], data["derived"]
    show_bat, show_bowl = _role_shows(getattr(identity, "role", None))
    bat = (f"{t['runs']} runs @ {d['bat_avg']} (SR {d['bat_sr']})"
           if t.get("bat_inns") else "")
    bowl = (f"{t['wickets_taken']} wkt @ {d['economy']} econ"
            if t.get("bowl_inns") else "")
    parts = [p for p, ok in ((bat, show_bat), (bowl, show_bowl)) if p and ok]
    # If the role-appropriate half has no data, fall back to whatever exists so
    # the line is never an empty "📊 CMU:".
    if not parts:
        parts = [p for p in (bat, bowl) if p]
    return "📊 CMU: " + " · ".join(parts)


def _career_body(data, show_bat, show_bowl):
    """The career stat lines (no header), role-gated, as HTML bullets."""
    t, d = data["totals"], data["derived"]
    lines = []
    if show_bat:
        lines.append("🏏 <b>Batting</b>")
        lines.append(f"• Inns {t['bat_inns']} · Runs {t['runs']} · HS {data['hs']}")
        lines.append(f"• Avg {d['bat_avg']} · SR {d['bat_sr']} · "
                     f"50s {t['fifties']} · 100s {t['hundreds']}")
        lines.append(f"• 4s {t['fours']} · 6s {t['sixes']} · Ducks {t['ducks']}")
    if show_bowl:
        if lines:
            lines.append("")
        lines.append("🎯 <b>Bowling</b>")
        lines.append(f"• Inns {t['bowl_inns']} · Wkts {t['wickets_taken']} · "
                     f"Best {data['bbf']}")
        lines.append(f"• Avg {d['bowl_avg']} · Econ {d['economy']} · "
                     f"SR {d['bowl_sr']} · 5w {t['five_fers']}")
    if t.get("potm"):
        lines.append("")
        lines.append(f"🏅 Player of the Match: {t['potm']}")
    return lines


def _season_bullets(rows, show_bat, show_bowl):
    lines = []
    for r in rows:
        bat = (f"{r['runs']} runs @ {r['bat_avg']}" if show_bat and r["bat_inns"] else "")
        bowl = (f"{r['wickets']} wkt @ {r['economy']}" if show_bowl and r["wickets"] else "")
        stat = " · ".join(p for p in (bat, bowl) if p) or "no play"
        lines.append(f"• <b>{_e(r['season'])}</b> ({r['matches']}m): {stat}")
    return lines


def career_block(session, identity, *, combined=True):
    """The full career card (HTML) for /astats and the board's Career button."""
    ids = (identity.card_ids if combined
           else tuple(x for x in (identity.player_id,) if x is not None))
    data = career(session, ids)
    lines = [header(identity), ""]
    if not data["has_data"]:
        lines.append(NO_RECORD)
        return "\n".join(lines)
    show_bat, show_bowl = _role_shows(getattr(identity, "role", None))
    lines += _career_body(data, show_bat, show_bowl)
    vers = per_version(session, identity.card_ids)
    if vers:
        lines.append("")
        lines.append("🃏 <b>By card version</b>")
        for v in vers:
            lines.append(f"• {_e(v['version'])}: {v['bat_inns']} inn · "
                         f"{v['runs']} runs · {v['wickets']} wkt")
    lines.append("")
    lines.append(f"<i>Across {data['totals'].get('owners', 0)} manager(s) · "
                 f"verified CMU match records</i>")
    return "\n".join(lines)


def seasons_block(session, identity, season_query=None, refs=None):
    """Season-wise lines (HTML) for /astats [season] and the Season button."""
    rows = seasons(session, identity.card_ids, refs=refs)
    if season_query:
        key = _name_key(season_query)
        rows = [r for r in rows if key in _name_key(r["season"] or "")]
    show_bat, show_bowl = _role_shows(getattr(identity, "role", None))
    lines = [header(identity), ""]
    if not rows:
        lines.append(NO_RECORD if not season_query
                     else f"No CMU record for a season matching “{_e(season_query)}”.")
        return "\n".join(lines)
    lines.append("📅 <b>Season by season</b>")
    lines += _season_bullets(rows, show_bat, show_bowl)
    return "\n".join(lines)


# ── Rich-text (native table) stat cards ──────────────────────────────
# Telegram aligns native tables itself (services/rich_message.py); numeric
# cells auto-right-align. Each card returns (blocks, html_fallback) — the HTML
# is what older clients / the fallback path render, so it must stand alone.

def _hrow(labels):
    return [R.cell(x, header=True) for x in labels]


def _row(values):
    return [R.cell("" if v is None else str(v)) for v in values]


def _identity_heading(identity):
    tail = []
    if identity.rating:
        tail.append(f"⭐ {identity.rating}")
    if identity.role:
        tail.append(str(identity.role))
    if identity.country:
        tail.append(str(identity.country))
    ver = identity.version
    if ver and str(ver).lower() != "base":
        tail.append(str(ver))
    blocks = [R.heading(identity.name, 3)]
    if tail:
        blocks.append(R.paragraph(" · ".join(tail)))
    return blocks


def _season_tables(rows, show_bat, show_bowl):
    blocks = []
    if show_bat:
        cells = [_hrow(["Competition", "Inns", "Runs", "50", "100", "Avg", "SR"])]
        for r in rows:
            cells.append(_row([r["season"], r["bat_inns"], r["runs"], r["fifties"],
                               r["hundreds"], r["bat_avg"], r["bat_sr"]]))
        blocks.append(R.table(cells, caption="Batting"))
    if show_bowl:
        cells = [_hrow(["Competition", "M", "Wkts", "Econ", "5w"])]
        for r in rows:
            cells.append(_row([r["season"], r["matches"], r["wickets"],
                               r["economy"], r["five_fers"]]))
        blocks.append(R.table(cells, caption="Bowling"))
    return blocks


def _total_tables(data, show_bat, show_bowl):
    t, d = data["totals"], data["derived"]
    blocks = []
    if show_bat:
        cells = [_hrow(["Inns", "Runs", "HS", "50", "100", "Avg", "SR"]),
                 _row([t["bat_inns"], t["runs"], data["hs"], t["fifties"],
                       t["hundreds"], d["bat_avg"], d["bat_sr"]])]
        blocks.append(R.table(cells, caption="Batting"))
    if show_bowl:
        cells = [_hrow(["Inns", "Wkts", "Best", "Econ", "Avg", "5w"]),
                 _row([t["bowl_inns"], t["wickets_taken"], data["bbf"],
                       d["economy"], d["bowl_avg"], t["five_fers"]])]
        blocks.append(R.table(cells, caption="Bowling"))
    return blocks


def career_card(session, identity, refs=None):
    """The main stats card: SEASON STATS (featured competitions) + TOTAL CMU
    STATS, as native tables with an HTML fallback. ``refs`` is the auction's
    featured-competition list (empty/None ⇒ all competitions)."""
    data = career(session, identity.card_ids)
    show_bat, show_bowl = _role_shows(getattr(identity, "role", None))
    rows = seasons(session, identity.card_ids, refs=refs)

    blocks = list(_identity_heading(identity))
    html_lines = [header(identity), ""]
    if rows:
        blocks.append(R.heading("📅 SEASON STATS", 4))
        blocks += _season_tables(rows, show_bat, show_bowl)
        html_lines.append("📅 <b>SEASON STATS</b>")
        html_lines += _season_bullets(rows, show_bat, show_bowl)
        html_lines.append("")
    blocks.append(R.heading("📊 TOTAL CMU STATS", 4))
    html_lines.append("📊 <b>TOTAL CMU STATS</b>")
    if not data["has_data"]:
        blocks.append(R.paragraph(NO_RECORD))
        html_lines.append(NO_RECORD)
        return blocks, "\n".join(html_lines)
    blocks += _total_tables(data, show_bat, show_bowl)
    html_lines += _career_body(data, show_bat, show_bowl)
    owners = data["totals"].get("owners", 0)
    blocks.append(R.footer(f"Across {owners} manager(s) · verified CMU match records"))
    html_lines += ["", f"<i>Across {owners} manager(s) · verified CMU match records</i>"]
    return blocks, "\n".join(html_lines)


def seasons_card(session, identity, refs=None, season_query=None):
    """Season-by-season card as native tables (+ HTML fallback)."""
    rows = seasons(session, identity.card_ids, refs=refs)
    if season_query:
        key = _name_key(season_query)
        rows = [r for r in rows if key in _name_key(r["season"] or "")]
    show_bat, show_bowl = _role_shows(getattr(identity, "role", None))
    html = seasons_block(session, identity, season_query=season_query, refs=refs)
    if not rows:
        return None, html
    blocks = list(_identity_heading(identity))
    blocks.append(R.heading("📅 SEASON STATS", 4))
    blocks += _season_tables(rows, show_bat, show_bowl)
    return blocks, html


def form_block(session, identity, n=5):
    """Recent-form card for /aform."""
    data = recent_form(session, identity.card_ids, n=n)
    lines = [header(identity), ""]
    if not data["has_data"]:
        lines.append(NO_RECORD)
        return "\n".join(lines)
    lines.append(f"📈 <b>Last {len(data['games'])} match(es)</b>")
    for g in data["games"]:
        bat = f"{g['runs']}{'' if g['out'] else '*'} ({g['balls']})" if g["balls"] or g["runs"] else ""
        bowl = f"{g['wickets']}/{g['runs_conceded']}" if (g["overs"] or g["wickets"]) else ""
        bits = " · ".join(p for p in (bat, bowl) if p) or "did not feature"
        lines.append(f"• {bits}")
    return "\n".join(lines)


def history_block(session, identity):
    """Previous-auction-price / franchise history for /ahistory."""
    rows = auction_history(session, identity.card_ids)
    lines = [header(identity), ""]
    if not rows:
        lines.append("No previous auction record available.")
        return "\n".join(lines)
    from services import auction_service as A
    lines.append("💰 <b>Previous auctions</b>")
    for r in rows:
        price = A.render_money(r["price_lakh"]) if r["price_lakh"] is not None else "—"
        who = _e(r["franchise"]) if r["franchise"] else "Unsold"
        how = f" ({_e(r['acquisition'])})" if r.get("acquisition") and r["acquisition"] != "auction" else ""
        lines.append(f"• {_e(r['season'])}: {price} → {who}{how}")
    return "\n".join(lines)


def compare_block(session, id_a, id_b):
    """Side-by-side career comparison for /acompare."""
    a = career(session, id_a.card_ids)
    b = career(session, id_b.card_ids)
    ta, da = a["totals"], a["derived"]
    tb, db = b["totals"], b["derived"]

    def col(data, totals, der, key, is_bat):
        if is_bat and not totals.get("bat_inns"):
            return "—"
        if not is_bat and not totals.get("bowl_inns"):
            return "—"
        return str(key(totals, der))

    rows = [
        ("Runs", lambda t, d: t["runs"], True),
        ("Bat avg", lambda t, d: d["bat_avg"], True),
        ("Strike rate", lambda t, d: d["bat_sr"], True),
        ("100s", lambda t, d: t["hundreds"], True),
        ("Wickets", lambda t, d: t["wickets_taken"], False),
        ("Economy", lambda t, d: d["economy"], False),
        ("Bowl avg", lambda t, d: d["bowl_avg"], False),
        ("5w", lambda t, d: t["five_fers"], False),
    ]
    lines = [f"⚔️ <b>{_e(id_a.name)}</b> vs <b>{_e(id_b.name)}</b>", ""]
    if not a["has_data"] and not b["has_data"]:
        lines.append(NO_RECORD)
        return "\n".join(lines)
    for label, key, is_bat in rows:
        va = col(a, ta, da, key, is_bat)
        vb = col(b, tb, db, key, is_bat)
        lines.append(f"• {label}: {va}  |  {vb}")
    lines.append("")
    lines.append(f"<i>{_e(id_a.name)} (left) vs {_e(id_b.name)} (right) · "
                 f"verified CMU career totals</i>")
    return "\n".join(lines)
