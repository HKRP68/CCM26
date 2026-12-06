"""Tournament-only player, card and season evidence."""

from collections import Counter, defaultdict

from sqlalchemy import func
from datetime import datetime
import re

from models import AuctionFranchise, AuctionLot, LeagueSeason, Player, StatsSeason, StatsSeasonPlayer
from models import Tournament, TournamentPlayerStats, TournamentMatch
from services import league_season_service as ls, season_archive as archive
from services import record_telemetry, tournament_intelligence as intel, tournament_service as ts


def sources(session, tour):
    """Choose one record per source tournament and only verified competition links."""
    current = ls.season_for_tournament(session, tour.id)
    series = {}
    if current:
        for season in session.query(LeagueSeason).filter_by(series_id=current.series_id):
            if season.tournament_id:
                series[archive.tour_ref(season.tournament_id)] = season
            if season.stats_season_id:
                series[archive.saved_ref(season.stats_season_id)] = season
    refs = archive.linked_refs(tour) or list(dict.fromkeys([*archive.default_refs(session, tour), *series]))
    live, saved = [], []
    for ref in dict.fromkeys([archive.tour_ref(tour.id), *refs]):
        kind, _, key = ref.partition(":")
        if not key.isdecimal() or not 0 < int(key) < 2**31:
            continue
        row = session.get(Tournament if kind == "t" else StatsSeason, int(key))
        if not row:
            continue
        same_league = tour.league_id is not None and tour.league_id == row.league_id
        same_kind = (tour.kind or "challenge") == (row.kind or "challenge")
        if row is not tour and (not same_kind or (not same_league and ref not in series)):
            continue
        if kind == "t" and row.id != tour.id and row.status != "completed":
            continue
        entry = (ref, row, series.get(ref))
        (live if kind == "t" else saved).append(entry)
    seen = {row.id for _, row, _ in live}
    for ref, row, season in sorted(saved, key=lambda entry: (entry[1].archived_at or datetime.min, entry[1].id),
                                   reverse=True):
        if row.source_tournament_id and row.source_tournament_id in seen:
            continue
        live.append((ref, row, season))
        seen.add(row.source_tournament_id)
    return live


def _name_query(query, label):
    tokens = intel.words(query).split()
    name = intel.words(label)
    if not tokens:
        return 0
    if " ".join(tokens) == name:
        return 3
    if (" ".join(tokens) in name.split() or
            len(tokens) == 1 and len(tokens[0]) >= 2 and tokens[0] == "".join(w[0] for w in name.split())):
        return 2
    if name.startswith(" ".join(tokens)):
        return 1
    parts = name.split()
    if len(parts) == len(tokens) and all(part.startswith(token) for part, token in zip(parts, tokens)):
        return 1
    return 0


def _selected_sources(records, selector):
    if not selector:
        return records
    key = selector.casefold()
    match = re.fullmatch(r"s(\d{1,5})", key)
    return [entry for entry in records
            if entry[0] == key or (match and entry[2] and entry[2].season_no == int(match[1]))]


def _format(tour):
    from services.match_formats import ball_format_for_overs

    if ts.tournament_kind(tour) == ts.KIND_LETSPLAY:
        return "T20", tour.overs
    league_format = getattr(tour.league, "match_format", None) or "T20"
    if league_format in ("T20", "ODI"):
        return ball_format_for_overs(tour.overs), tour.overs
    return league_format, 20


def _duplicate_sources(session, selected):
    ids = [row.id for ref, row, _ in selected if ref.startswith("t:")]
    query = session.query(TournamentMatch.match_id).filter(
        TournamentMatch.tournament_id.in_(ids), TournamentMatch.status == "completed",
        TournamentMatch.match_id.isnot(None))
    duplicates = query.group_by(TournamentMatch.match_id).having(func.count() > 1)
    return {tour_id for tour_id, in session.query(TournamentMatch.tournament_id).filter(
        TournamentMatch.tournament_id.in_(ids), TournamentMatch.status == "completed",
        TournamentMatch.match_id.in_(duplicates)).distinct()}


def _ratio(n, d, scale=1):
    return round(n * scale / d, 2) if n is not None and d else None


def summary(row):
    return {
        "appearances": row.matches,
        "batting": {"runs": row.bat_runs, "innings": row.bat_innings, "dismissals": row.bat_outs,
                    "balls_faced": row.bat_balls, "average": ts.batting_average(row),
                    "strike_rate": _ratio(row.bat_runs, row.bat_balls, 100),
                    "fours": row.bat_fours, "sixes": row.bat_sixes, "fifties": row.fifties, "hundreds": row.hundreds,
                    "highest": row.highest_score if row.bat_innings else None,
                    "highest_not_out": row.highest_score_not_out if row.bat_innings else None},
        "bowling": {"wickets": row.bowl_wickets, "innings": row.bowl_innings, "legal_balls": row.bowl_balls,
                    "runs": row.bowl_runs, "average": _ratio(row.bowl_runs, row.bowl_wickets),
                    "economy_per_six_balls": _ratio(row.bowl_runs, row.bowl_balls, 6),
                    "strike_rate": _ratio(row.bowl_balls, row.bowl_wickets),
                    "best": (f"{row.best_bowl_wickets}/{row.best_bowl_runs}"
                             if row.best_bowl_runs is not None and row.best_bowl_runs >= 0 else None)},
        "player_of_match_awards": row.potm,
    }


def _rows(session, records):
    batches = defaultdict(list)
    for model, column, marker in ((TournamentPlayerStats, TournamentPlayerStats.tournament_id, "t"),
                                  (StatsSeasonPlayer, StatsSeasonPlayer.season_id, "s")):
        ids = [row.id for ref, row, _ in records if ref.startswith(marker)]
        if ids:
            for row in session.query(model).filter(column.in_(ids)):
                batches[f"{marker}:{getattr(row, column.key)}"].append(row)
    return batches


def _family(card, cards):
    if card.parent_player_id and card.parent_player_id in cards:
        parent = cards[card.parent_player_id]
        if parent.id != card.id and not parent.parent_player_id:
            return parent.id
    return card.id


def _resolve(rows, cards, query):
    """Normalize names for search only. Merge only through stored, valid parent links."""
    ids = {row.player_id for row in rows if row.player_id is not None}
    card_id = re.fullmatch(r"#(\d{1,10})", query)
    ordinal = query.rpartition("|")
    if card_id:
        key = int(card_id[1])
        return (key, True, []) if key in ids else (None, False, [])
    name, version = (ordinal[0].strip(), ordinal[2].strip()) if ordinal[1] else (query, "")
    hits = defaultdict(set)
    for row in rows:
        card = cards.get(row.player_id)
        rank = max(_name_query(name, row.name), _name_query(name, card.name) if card else 0)
        if rank and version and (not card or intel.words(card.version) != intel.words(version)):
            continue
        if rank:
            key = row.player_id if version or not card else _family(card, cards)
            hits[rank].add(key)
    choices = hits[max(hits)] if hits else set()
    if len(choices) == 1 and None not in choices:
        return next(iter(choices)), bool(version), []
    candidates = [{"id": key, "name": cards[key].name, "version": cards[key].version}
                  if key in cards else {"id": key, "name": "Unverified historical identity", "version": None}
                  for key in sorted(choices, key=lambda value: value or 0)]
    return None, False, candidates


def _auction(session, season_ids, variants):
    if not season_ids or not variants:
        return []
    return [{"season_id": lot.season_id, "player_id": lot.player_id, "name": lot.name,
             "franchise": franchise.name, "price_lakh": lot.sold_price_lakh,
             "acquisition": lot.acquisition}
            for lot, franchise in (session.query(AuctionLot, AuctionFranchise)
                                    .join(AuctionFranchise, AuctionLot.sold_to_id == AuctionFranchise.id)
                                    .filter(AuctionLot.season_id.in_(season_ids),
                                            AuctionFranchise.season_id == AuctionLot.season_id,
                                            AuctionLot.player_id.in_(variants), AuctionLot.status == "sold",
                                            AuctionLot.sold_price_lakh.isnot(None))
                                    .order_by(AuctionLot.season_id, AuctionLot.id))]


def player(session, tour, query, *, season=None, current=False):
    records = sources(session, tour)
    if current:
        records = records[:1]
    selected = _selected_sources(records, season)
    batches = _rows(session, selected)
    rows = [row for batch in batches.values() for row in batch]
    ids = {row.player_id for row in rows if row.player_id is not None}
    cards = {card.id: card for card in session.query(Player).filter(Player.id.in_(ids))} if ids else {}
    parent_ids = {card.parent_player_id for card in cards.values() if card.parent_player_id} - set(cards)
    if parent_ids:
        cards.update({card.id: card for card in session.query(Player).filter(Player.id.in_(parent_ids))})
    player_id, card_only, candidates = _resolve(rows, cards, query.strip())
    if player_id is None:
        return {"available": False, "candidates": candidates[:12],
                "message": ("Use a card ID from the matching records." if candidates else
                            "No matching verified player records in this season selection.")}
    variants = {player_id} if card_only else {player_id, *(card.id for card in cards.values()
                                                          if _family(card, cards) == player_id)}
    card = cards.get(player_id)
    display = card.name if card else next(row.name for row in rows if row.player_id == player_id)
    coverage, total, auction_ids = [], ts.CareerStats(display), set()
    duplicates = _duplicate_sources(session, selected)
    match_format = _format(tour)
    for ref, row, league_season in selected:
        matches = [stat for stat in batches[ref] if stat.player_id in variants]
        if not matches:
            continue
        live = isinstance(row, Tournament)
        duplicate = live and row.id in duplicates
        compatible = live and _format(row) == match_format and not duplicate
        stats = ts.CareerStats(display)
        for stat in matches:
            stats.add(stat)
            if compatible:
                total.add(stat)
        coverage.append({"ref": ref, "season_no": league_season.season_no if league_season else None,
                         "name": row.name, "format": _format(row)[0] if live else None,
                         "overs": row.overs if live else None,
                         "included_in_total": compatible,
                         "stats": summary(stats) if not duplicate else None,
                         "missing": "Duplicate match evidence needs admin reconciliation." if duplicate else None,
                         "teams": sorted({stat.team_name for stat in matches if stat.team_name})})
        if league_season and league_season.auction_season_id:
            auction_ids.add(league_season.auction_season_id)
    verified = [entry for entry in coverage if entry["included_in_total"]]
    return {"available": True, "name": display, "id": player_id, "card_only": card_only,
            "card_ids": sorted(variants & ids), "seasons": coverage, "format": match_format[0], "overs": match_format[1],
            "total": summary(total) if verified else None, "auction_history": _auction(session, auction_ids, variants)}


def legacy(session, tour):
    out = []
    for ref, row, season in sources(session, tour):
        if isinstance(row, Tournament) and row.status != "completed":
            continue
        final = None
        honours = ls.honours(season) if season else {}
        if isinstance(row, Tournament):
            final = (session.query(TournamentMatch).filter_by(tournament_id=row.id, stage="final", status="completed")
                     .order_by(TournamentMatch.match_no.desc(), TournamentMatch.id.desc()).first())
            if final and final.winner_team_id in (final.team1_id, final.team2_id) and final.winner_team_id:
                teams = {team.id: team.name for team in row.teams}
                runner = final.team2_id if final.team1_id == final.winner_team_id else final.team1_id
                honours = {**honours, "champion": {"team": teams.get(final.winner_team_id)},
                           "runner_up": {"team": teams.get(runner)}}
        fields = {}
        for label in ("champion", "runner_up", "orange_cap", "purple_cap", "mvp"):
            entry = honours.get(label)
            if isinstance(entry, dict):
                fields[label] = {k: entry[k] for k in ("team", "player", "value") if k in entry}
        out.append({"name": row.name, "ref": ref, "season_no": season.season_no if season else None,
                    "honours": fields, "final_fixture_id": final.id if (final and (final.scorecard_json or final.match_id)) else None,
                    "final_result": final.result_text if final else None})
    return out


def _verified_cards(session, tour):
    cards = [(match, lines) for match, lines in ts.match_scorecards(session, tour.id)
             if match.status == "completed" and not match.is_simulated and match.result_type != "no_result"
             and lines]
    # Two tournament rows pointing at one match may disagree after a correction.
    # Omit that match from evidence-derived views until it has been reconciled.
    duplicates = Counter(match.match_id for match, _ in cards if match.match_id is not None)
    return [(match, lines) for match, lines in sorted(cards, key=lambda pair: intel.newest(pair[0]), reverse=True)
            if duplicates[match.match_id] < 2]


def analytics(session, tour, config):
    from engine.realism.phases import phase_for_ball

    phases, fielding, recent, partnerships = {}, {}, {}, []
    window = config.get("form_window", 5)
    minimum = config.get("min_phase_balls", 12)
    cards = _verified_cards(session, tour)
    observed = 0
    match_format, overs = _format(tour)
    for match, lines in cards:
        for line in lines:
            if not line.get("player_id") or not (line.get("batted") or line.get("bowled")):
                continue
            key = (line["player_id"], line.get("team_name"))
            row = recent.setdefault(key, {"id": key[0], "name": line.get("name"), "team": key[1], "form": []})
            if len(row["form"]) < window:
                row["form"].append({"fixture_id": match.id, "runs": line.get("bat_runs") if line.get("batted") else None,
                                    "wickets": line.get("bowl_wickets") if line.get("bowled") else None, "venue": match.venue})
        detail = next((line["record_detail"] for line in lines if isinstance(line.get("record_detail"), dict)), {})
        starts = detail.get("innings_starts") or {}
        events = detail.get("deliveries") or []
        if not isinstance(starts, dict) or not isinstance(events, list) or not starts or not events:
            continue
        if detail.get("ball_format") != match_format or detail.get("overs") != overs or not all(
                isinstance(event, dict) and isinstance(starts.get(str(event.get("innings"))), dict)
                and starts[str(event["innings"])].get("complete") for event in events):
            continue
        try:
            verified = record_telemetry.analyse(detail, lines)
        except (KeyError, TypeError, ValueError):
            continue
        if verified.get("invalid_reason") or not verified.get("coverage"):
            continue
        observed += 1
        for stand in verified["partnerships"]:
            if stand["complete"] and len(stand["names"]) == 2:
                partnerships.append({"fixture_id": match.id, **stand})
        for row in verified["fielding"]:
            if not row["name"] or sum(line.get("name") == row["name"] for line in lines) != 1:
                continue
            line = next(line for line in lines if line.get("name") == row["name"])
            if not line.get("player_id"):
                continue
            key = (line["player_id"], row["team"])
            metrics = ("catches", "keeper_catches", "stumpings", "direct_runouts", "assisted_runouts", "unclassified_runouts")
            total = fielding.setdefault(key, {"id": key[0], "name": row["name"], "team": key[1], **dict.fromkeys(metrics, 0)})
            for metric in metrics:
                total[metric] += row[metric]
        legal_seen = Counter()
        for event in verified["deliveries"]:
            phase = event["phase"]
            if match_format == "ODI":
                # Older telemetry stored T20 phase labels. Complete, verified
                # evidence still gives the exact legal-delivery position.
                innings = event["innings"]
                phase = phase_for_ball(legal_seen[innings], overs * 6, match_format)
                legal_seen[innings] += int(event["legal"])
            for side, ident, who, side_name, balls, runs in (
                ("bat", "batter_id", "batter", "team", event["faced"], event["bat_runs"]),
                ("bowl", "bowler_id", "bowler", "opponent", int(event["legal"]), event["conceded"]),
            ):
                card = str(event.get(ident) or "")
                if not card.isdecimal():
                    continue
                key = (int(card), event.get(side_name), side, phase, detail.get("ball_format"))
                total = phases.setdefault(key, dict(id=key[0], name=event.get(who), team=key[1],
                                                     side=side, phase=key[3], format=key[4], balls=0,
                                                     runs=0, dots=0, wickets=0))
                total["balls"] += balls
                total["runs"] += runs
                # A team dot is verifiable for the bowler; a batter's dot is
                # a faced delivery without a run off the bat.
                total["dots"] += balls if (runs if side == "bat" else event["team_runs"]) == 0 else 0
                total["wickets"] += int(side == "bowl" and bool(event["bowler_wicket"]))
    eligible = [dict(row, dot_rate=_ratio(row["dots"], row["balls"], 100))
                for row in phases.values() if row["balls"] >= minimum]
    awards = []
    for label, side, phase, metric in (("Powerplay King", "bat", "powerplay", "runs"),
                                       ("Death Specialist", "bowl", "death", "wickets"),
                                       ("Finisher", "bat", "death", "runs")):
        pool = [row for row in eligible if row["side"] == side and row["phase"] == phase]
        best = max((row[metric] for row in pool), default=0)
        if best:
            awards.append({"name": label, "criterion": f"Most {metric} in {phase}; minimum {minimum} balls",
                           "value": best, "holders": [row for row in pool if row[metric] == best]})
    return {"scorecards": len(cards), "delivery_scorecards": observed, "form_window": window,
            "min_phase_balls": minimum, "phases": eligible, "analytical_awards": awards,
            "fielding": list(fielding.values()),
            "partnerships": sorted(partnerships, key=lambda row: -row["runs"])[:10],
            "recent": list(recent.values())}
