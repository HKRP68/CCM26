"""Auction and draft investment evidence for one explicitly linked tournament.

Contract prices come from final sold lots (not ratings, base prices, or current
catalogue). The same reader supports expansion drafts and full franchise drafts.
Do not attribute multi-player trade cash to an individual signing.
"""
import json
from collections import Counter, defaultdict

from services import tournament_service as TS
from services.tournament_stats_evidence import _key

SOURCES = ("all", "auction", "draft", "retained", "other")
MIN_MATCHES, MIN_BAT_BALLS, MIN_BOWL_BALLS = 3, 30, 18
LIMIT = 30


def _season(session, tour):
    """Use an explicit LeagueSeason link, or an unambiguous published league.

    Never choose the latest auction by name, or a previous/newer season that
    happens to reuse the same franchise names.
    """
    from models import AuctionSeason, LeagueSeason, Tournament
    links = session.query(LeagueSeason).filter_by(tournament_id=tour.id).all()
    if links:
        ids = {x.auction_season_id for x in links}
        if len(ids) != 1 or None in ids:
            return None
        row = session.get(AuctionSeason, next(iter(ids)))
        if row and row.status == "completed" and (not row.league_id or row.league_id == tour.league_id):
            return row
        return None
    if not tour.league_id:
        return None
    # Legacy tournaments can lack LeagueSeason. Only use the published league
    # link when the whole league has exactly one tournament and one completed
    # acquisition season, and that source isn't explicitly tied elsewhere.
    if session.query(Tournament.id).filter_by(league_id=tour.league_id).count() != 1:
        return None
    rows = session.query(AuctionSeason).filter_by(league_id=tour.league_id).all()
    if len(rows) != 1 or rows[0].status != "completed":
        return None
    if session.query(LeagueSeason.id).filter_by(auction_season_id=rows[0].id).first():
        return None
    return rows[0]


def _channels(lot, picks):
    """The actual acquisition channel; never infer a draft from the season name."""
    acquisition = lot.acquisition
    pick = picks.get(lot.id)
    if acquisition == "drafted":
        return "draft", f"Draft #{pick.overall_no}" if pick else "Expansion draft"
    if acquisition in ("auction", "rtm"):
        return "auction", "RTM" if acquisition == "rtm" else "Auction"
    if acquisition == "retained":
        return "retained", "Retained"
    return "other", "Autofill" if acquisition == "autofill" else "Other / unknown"


def _trades(session, season, lots):
    """Flag post-signing transfers, including later reversals.

    A pre-draft trade of unsigned rights is not a paid transfer of the later
    contract. Without reliable timestamps, conservatively withhold ROI.
    """
    from models import AuctionTrade
    by_id = {lot.id: lot for lot in lots}
    transferred = set()
    for trade in session.query(AuctionTrade).filter(
            AuctionTrade.season_id == season.id,
            AuctionTrade.status.in_(("completed", "reversed"))):
        for raw in (trade.lots_a_json, trade.lots_b_json):
            try:
                ids = json.loads(raw or "[]")
            except (TypeError, ValueError):
                continue
            if not isinstance(ids, list):
                continue
            for value in ids:
                try:
                    lot = by_id.get(int(value))
                except (TypeError, ValueError):
                    continue
                if lot and (not trade.completed_at or not lot.sold_at or trade.completed_at >= lot.sold_at):
                    transferred.add(lot.id)
    return transferred


def _team_names(session, tour, franchises):
    """The publishing code matches franchise to ChallengeTeam by exact name.
    Tournament display names can differ if that exact linked team is renamed.
    """
    from models import TournamentTeam, ChallengeTeam
    teams = session.query(TournamentTeam).filter_by(tournament_id=tour.id).all()
    ids = {t.challenge_team_id for t in teams if t.challenge_team_id}
    linked = {t.id: t for t in session.query(ChallengeTeam).filter(ChallengeTeam.id.in_(ids))} if ids else {}
    names = defaultdict(set)
    for team in teams:
        names[_key(team.name)].add(team.id)
        cp = linked.get(team.challenge_team_id)
        if cp and cp.league_id == tour.league_id:
            names[_key(cp.name)].add(team.id)
    by_id = {t.id: t for t in teams}
    # Require unique name in both systems; don't match by player name or owner.
    display_counts = Counter(_key(t.name) for t in teams)
    result = {}
    for franchise in franchises.values():
        hits = names.get(_key(franchise.name), set())
        if len(hits) == 1:
            t = by_id[next(iter(hits))]
            if display_counts[_key(t.name)] == 1:
                result[franchise.id] = _key(t.name)
    return result


def _performance(session, tour):
    from services.stats_hub.evidence import cards
    iterator, total = cards(session, tour, "investment")
    selected = list(iterator)
    fallback = TS._summary_awards(session, [(m.match_id, lines) for m, lines in selected])
    acc = defaultdict(Counter)
    for match, lines in selected:
        # Same card may play for different teams in a season. Team+card ID is
        # the join key; duplicate rows in one fixture are not reliable evidence.
        groups = defaultdict(list)
        for line in lines:
            if line.get("player_id") is not None and line.get("team_name"):
                groups[(_key(line["team_name"]), str(line["player_id"]))].append(line)
        award = TS._recorded_potm(lines) or fallback.get(match.match_id)
        winning = []
        if award and award.get("name"):
            winning = [line for line in lines if _key(line.get("name")) == _key(award["name"])
                       and (not award.get("team") or _key(line.get("team_name")) == _key(award["team"]))
                       and (award.get("player_id") is None or str(line.get("player_id")) == str(award["player_id"]))
                       and (award.get("roster_id") is None or str(line.get("roster_id")) == str(award["roster_id"]))]
        winner = winning[0] if len(winning) == 1 else None
        for key, group in groups.items():
            if len(group) != 1:
                continue
            line = group[0]
            c = acc[key]
            c["matches"] += 1
            if line.get("batted"):
                if line.get("bat_runs") is not None and line.get("bat_balls") is not None:
                    c["runs"] += int(line["bat_runs"])
                    c["bat_balls"] += int(line["bat_balls"])
                else:
                    c["bat_unknown"] += 1
            if line.get("bowled"):
                if line.get("bowl_wickets") is not None and line.get("bowl_balls") is not None:
                    c["wickets"] += int(line["bowl_wickets"])
                    c["bowl_balls"] += int(line["bowl_balls"])
                else:
                    c["bowl_unknown"] += 1
            if winner is not None:
                c["award_known"] += 1
                c["potm"] += int(line is winner)
    return acc, len(selected), total


def _rounds(session, season, picks):
    """The round each pick was made in, from the journal kept when it was made."""
    from models import AuctionFranchise, FranchiseDraft, FranchiseDraftTurn
    draft = session.get(FranchiseDraft, season.id)
    seats = session.query(AuctionFranchise.id).filter_by(season_id=season.id).count()
    if draft is None or not seats:
        return {}
    out = {}
    for turn in session.query(FranchiseDraftTurn).filter_by(season_id=season.id, kind="pick"):
        try:
            before = json.loads(turn.before_state_json or "{}")
            cursor, waiting = int(before["cursor"]), before.get("skipped") or []
            # Once the ordinary turns are over, skipped ones are made up in order.
            out[turn.pick_no] = (cursor // seats + 1 if cursor < int(draft.rounds) * seats else int(waiting[0]["round_no"]) if waiting else None)
        except (KeyError, TypeError, ValueError, IndexError):
            continue
    return {lot_id: out.get(pick.overall_no) for lot_id, pick in picks.items()}


def contracts(session, tour):
    """Every signed contract of the linked auction or draft, with what it returned.

    ``None`` when no completed auction or draft is certainly this tournament's.
    """
    from models import AuctionFranchise, AuctionLot, FranchiseDraftPick
    season = _season(session, tour)
    if season is None:
        return None
    teams = {t.id: t for t in session.query(AuctionFranchise).filter_by(season_id=season.id)}
    lots = session.query(AuctionLot).filter_by(season_id=season.id, status="sold").all()
    lots = [lot for lot in lots if lot.sold_to_id in teams]
    picks = {p.lot_id: p for p in session.query(FranchiseDraftPick).filter_by(season_id=season.id).order_by(FranchiseDraftPick.id)}
    transferred = _trades(session, season, lots)
    names = _team_names(session, tour, teams)
    rounds = _rounds(session, season, picks)
    figures, covered, total = _performance(session, tour)
    def key(lot):
        return (names.get(lot.sold_to_id), str(lot.player_id)) if lot.player_id is not None else None
    multiplicity = Counter(key(lot) for lot in lots if key(lot) is not None)
    rows = []
    for lot in lots:
        channel, label = _channels(lot, picks)
        price = lot.sold_price_lakh
        if price is not None and price < 0:
            price = None
        pick = picks.get(lot.id) if lot.acquisition == "drafted" else None
        moved = lot.id in transferred or (pick is not None and pick.franchise_id != lot.sold_to_id)
        mismatch = pick is not None and pick.price_lakh != price
        k = key(lot)
        c = figures.get(k) if k is not None and multiplicity[k] == 1 else None
        flags = []
        if moved:
            flags.append("Transferred: original contract only")
        if mismatch:
            flags.append("Pick/contract price differs")
        if not c:
            flags.append("No linked appearances")
        if price is None:
            flags.append("Price unknown")
        ratios = {}
        # Zero price (a free retention) is a real price; unknown never is.
        if c and price is not None and not moved and not mismatch and c["matches"] >= MIN_MATCHES:
            if c["bat_balls"] >= MIN_BAT_BALLS and c["runs"] > 0 and not c["bat_unknown"]:
                ratios["run"] = price / c["runs"]
            if c["bowl_balls"] >= MIN_BOWL_BALLS and c["wickets"] > 0 and not c["bowl_unknown"]:
                ratios["wicket"] = price / c["wickets"]
            if c["award_known"] == c["matches"] and c["potm"]:
                ratios["potm"] = price / c["potm"]
        rows.append(dict(name=lot.name, role=lot.category, rating=lot.rating, team=teams[lot.sold_to_id].name,
                         pid=lot.player_id, squad=names.get(lot.sold_to_id), round=rounds.get(lot.id) if pick else None,
                         overall=pick.overall_no if pick else None, alone=k is None or multiplicity[k] == 1,
                         channel=channel, acquisition=label, price=price, stats=c, ratios=ratios,
                         notes="; ".join(flags) or "Recorded", moved=moved, mismatch=mismatch))
    return dict(season=season.name, currency=(season.currency_label or "₹") + " lakh", rows=rows, covered=covered, total=total,
                purses=[dict(name=t.name, total=t.purse_total_lakh, left=t.purse_remaining_lakh) for t in teams.values()])


def held(session, tour):
    """``contracts``, kept for a minute or until a table behind it changes."""
    from services.stats_hub import records
    return records._cached(session, ("contracts", tour.id), lambda: contracts(session, tour))


def deals(session, tour):
    """``{(team, card id): how that player joined}`` for filters on price and source."""
    found = held(session, tour)
    if found is None:
        return {}
    from services.stats_hub.guru import tier
    # A traded player's price was agreed with another franchise, so it isn't used.
    priced = sorted(r["price"] for r in found["rows"] if r["price"] is not None and not r["moved"] and not r["mismatch"])
    bounds = (priced[len(priced) // 3], priced[2 * len(priced) // 3]) if len(priced) >= 6 else None
    out = {}
    for r in found["rows"]:
        if r["pid"] is None or r["squad"] is None or not r["alone"]:
            continue
        price = None if r["moved"] or r["mismatch"] else r["price"]
        label = "Trade" if r["moved"] else "Draft pick" if r["channel"] == "draft" else r["acquisition"]
        out[r["squad"], r["pid"]] = dict(price=price, label=label, channel=r["channel"], round=r["round"], overall=r["overall"], tier=tier(price, bounds))
    return out


def report(session, tour, source="all"):
    """Return public table data using the shared Advanced Stats response shape."""
    from services.stats_hub.evidence import table
    if source not in SOURCES:
        raise ValueError("Choose all, auction, draft, retained or other.")
    found = contracts(session, tour)
    base = dict(category="investment", source=source, tables=[])
    if found is None:
        return {**base, "note": "No unambiguous completed auction/draft is linked to this tournament. "
                               "Link its League Season and published squads first. No prices are guessed."}
    rows, covered, total, currency = [r for r in found["rows"] if source in ("all", r["channel"])], found["covered"], found["total"], found["currency"]
    # Price is the original signed contract, not cash-adjusted trade cost.
    def values(r):
        c = r["stats"]
        return [r["name"], r["team"], r["acquisition"], r["role"], r["rating"], r["price"],
                c["matches"] if c else None, c["runs"] if c and not c["bat_unknown"] else None,
                c["wickets"] if c and not c["bowl_unknown"] else None,
                (f"{c['potm']} ({c['award_known']}/{c['matches']} known)" if c and c["award_known"] else None),
                r["notes"]]
    cols = ["Player", "Franchise", "Acquisition", "Role", "OVR", f"Contract ({currency})",
            "Apps", "Runs", "Wickets", "POTM", "Evidence"]
    order = sorted(rows, key=lambda r: (r["price"] is None, -(r["price"] or 0), r["name"], r["team"]))
    tables = [table("Costliest signed contracts", cols, (values(r) for r in order[:LIMIT]))]
    for metric, title in (("run", "run"), ("wicket", "wicket"), ("potm", "POTM")):
        eligible = [r for r in rows if metric in r["ratios"]]
        for reverse, word in ((False, "Best value"), (True, "Highest cost")):
            ranked = sorted(eligible, key=lambda r: ((-1 if reverse else 1)*r["ratios"][metric], r["name"], r["team"]))
            # Opportunities ensure bowlers and batsmen are evaluated on a
            # meaningful sample in the relevant discipline, not on all roles.
            tables.append(table(f"{word} per {title}", cols[:-1] + [f"{currency} / {title}"],
                                (values(r)[:-1] + [round(r["ratios"][metric], 2)] for r in ranked[:LIMIT])))
    # A true zero is not an infinite ratio. Show expensive signings with
    # adequate recorded opportunities and zero output in a separate board.
    zeros = []
    for r in order:
        c = r["stats"]
        if not c or r["price"] is None or r["moved"] or r["mismatch"] or c["matches"] < MIN_MATCHES:
            continue
        if c["bat_balls"] >= MIN_BAT_BALLS and not c["bat_unknown"] and c["runs"] == 0:
            zeros.append(values(r)[:-1] + [f"0 runs from {c['bat_balls']} balls"])
        if c["bowl_balls"] >= MIN_BOWL_BALLS and not c["bowl_unknown"] and c["wickets"] == 0:
            zeros.append(values(r)[:-1] + [f"0 wickets from {c['bowl_balls']} legal balls"])
    tables.append(table("Costly contracts with zero output", cols[:-1] + ["Recorded outcome"], zeros[:LIMIT]))
    no_evidence = [r for r in order if not r["stats"]]
    tables.append(table("Signings without linked appearances", cols, (values(r) for r in no_evidence[:LIMIT])))
    groups = defaultdict(list)
    for r in rows:
        groups[(r["team"], r["channel"].title())].append(r)
    tables.append(table("Franchise contract investment (by acquisition)",
                        ["Franchise", "Source", "Signings", "Known prices", f"Known contracts ({currency})", "Linked players"],
                        ([team, channel, len(group), sum(r["price"] is not None for r in group),
                          sum(r["price"] for r in group if r["price"] is not None) if any(r["price"] is not None for r in group) else None,
                          sum(bool(r["stats"]) for r in group)] for (team, channel), group in sorted(groups.items()))))
    return {**base, "tables": tables, "covered": covered, "total": total,
            "summary": {"Recorded signings": len(rows), "Known contract prices": sum(r["price"] is not None for r in rows),
                        "Players with linked appearances": sum(bool(r["stats"]) for r in rows),
                        "Transferred contracts": sum(r["moved"] for r in rows)},
            "note": f"Source: {found['season']}. All money figures are in {currency}. Actual sold contracts only; no unsold or pending rights. "
                    f"Value lists require {MIN_MATCHES}+ recorded appearances, {MIN_BAT_BALLS}+ batting balls for run value or "
                    f"{MIN_BOWL_BALLS}+ bowling balls for wicket value; POTM value requires complete award evidence. "
                    "Transferred or inconsistent contracts are excluded from value comparisons; trade cash is not allocated to individual players. "
                    "Stats match exact card ID and franchise, using eligible real scorecards. Missing appearances/awards are unknown, not zero. "
                    "Contract sums are not net purse costs. Lists show up to 30 entries."}
