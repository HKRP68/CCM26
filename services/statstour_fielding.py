"""Fielding and dropped-catch evidence. No changes to cricket scoring."""
from collections import defaultdict
from services import player_stat_splits as splits

CATCH_TYPES = {"caught", "c", "caught behind", "caught and bowled", "caught & bowled", "c&b", "c & b"}
FIELDS = ("catches", "drops", "lives", "bowling_drops")


def _drop_costs(events, lines, starts):
    """Single-drop costs from a reconciled batter innings, not team runs.

    Includes runs on the drop delivery (final score minus pre-drop score).
    Repeated lives are separate events; never add overlapping costs.
    """
    batting = defaultdict(list)
    for event in events:
        if not isinstance(event, dict) or not event.get("batter") or event.get("rid") is None:
            continue
        identity = (str(event.get("innings")), splits.key(event.get("team")),
                    splits.key(event.get("batter")), str(event["rid"]))
        batting[identity].append(event)
    costs = {}
    for (innings, team, batter, rid), balls in batting.items():
        if not starts.get(innings, {}).get("complete"):
            continue
        candidates = [line for line in lines if splits.key(line.get("team_name")) == team
                      and splits.key(line.get("name")) == batter and str(line.get("roster_id")) == rid]
        if len(candidates) != 1:
            continue
        final = sum(int(ball.get("bat_runs") or 0) for ball in balls)
        faced = sum(int(ball.get("faced") or 0) for ball in balls)
        if final != int(candidates[0].get("bat_runs") or 0) or faced != int(candidates[0].get("bat_balls") or 0):
            continue
        before = 0
        for ball in balls:
            if ball.get("dropped_catch") and ball.get("drop_fielder") and (
                    ball.get("dropped_on") is None or ball.get("dropped_on") == before):
                costs[id(ball)] = dict(batter=ball["batter"], on=before, final=final,
                                       runs_after=final-before, innings=innings)
            before += int(ball.get("bat_runs") or 0)
    return costs


def project(lines, *, name=None, search=None, context=None):
    """Project all XI members, including those who neither batted nor bowled.

    A legacy delivery without a drop flag does not establish zero drops.
    A known drop without a named fielder cannot establish any fielder's rate.
    """
    detail = next((line.get("record_detail") for line in lines if isinstance(line.get("record_detail"), dict)), {})
    starts = detail.get("innings_starts") or {}
    events = detail.get("deliveries") or []
    from services import record_telemetry
    if detail.get("version") != 1:
        events = []
    elif events:
        try:
            if record_telemetry.analyse(detail, lines=lines).get("invalid_reason"):
                events = []
        except (AttributeError, KeyError, TypeError, ValueError):
            events = []  # malformed legacy evidence cannot establish counts
    costs = _drop_costs(events, lines, starts)
    result = []
    for line in lines:
        player = line.get("name")
        team = splits.key(line.get("team_name"))
        if not player or not team or (name and splits.key(player) != name) or (search and search not in splits.key(player)):
            continue
        def matches(event, role, team_field, rid_field):
            if splits.key(event.get(team_field)) != team:
                return False
            if splits.key(event.get(role)) != splits.key(player):
                return False
            if event.get(rid_field) is not None and line.get("roster_id") is not None:
                return str(event[rid_field]) == str(line["roster_id"])
            # Exact name fallback only when unique on this match team.
            return sum(splits.key(other.get("name")) == splits.key(player)
                       and splits.key(other.get("team_name")) == team for other in lines) == 1

        groups = {}
        for event in events:
            if not isinstance(event, dict):
                continue
            fielding = splits.key(event.get("opponent")) == team
            batting = splits.key(event.get("team")) == team
            if not (fielding or batting):
                continue
            phase = event.get("phase")
            if phase not in splits.PHASES:
                phase = "unknown"
            bucket = groups.setdefault(phase, dict.fromkeys(FIELDS, 0) | {
                "field_observed": False, "bat_observed": False, "bowl_observed": False,
                "catch_complete": True, "drop_complete": True, "life_complete": True,
                "bowling_complete": True, "costly_drops": []})
            complete = bool(starts.get(str(event.get("innings")), {}).get("complete"))
            if fielding:
                bucket["field_observed"] = True
                if not complete:
                    bucket["catch_complete"] = bucket["drop_complete"] = False
                how = splits.key(event.get("how"))
                is_catch = bool(event.get("wicket")) and how in CATCH_TYPES
                if is_catch:
                    if not event.get("fielder"):
                        bucket["catch_complete"] = False
                    elif matches(event, "fielder", "opponent", "fielder_rid"):
                        bucket["catches"] += 1
                if "dropped_catch" not in event:
                    bucket["drop_complete"] = False
                elif event.get("dropped_catch"):
                    if not event.get("drop_fielder"):
                        bucket["drop_complete"] = False
                    elif matches(event, "drop_fielder", "opponent", "drop_fielder_rid"):
                        bucket["drops"] += 1
                        if id(event) in costs:
                            bucket["costly_drops"].append(costs[id(event)])
                if matches(event, "bowler", "opponent", "bid"):
                    bucket["bowl_observed"] = True
                    if not complete or "dropped_catch" not in event:
                        bucket["bowling_complete"] = False
                    elif event.get("dropped_catch"):
                        bucket["bowling_drops"] += 1
            if batting and matches(event, "batter", "team", "rid"):
                bucket["bat_observed"] = True
                if not complete or "dropped_catch" not in event:
                    bucket["life_complete"] = False
                elif event.get("dropped_catch"):
                    bucket["lives"] += 1
        metadata = (context or {}).get(team, {})
        result.append(dict(name=player, player_id=line.get("player_id"), team=line.get("team_name"),
                           roster_id=line.get("roster_id"), groups=groups, **metadata))
    return result


def summarize(records, phases=()):
    totals = dict.fromkeys(FIELDS, 0)
    coverage = dict.fromkeys(FIELDS, 0)
    for record in records:
        groups = [bucket for phase, bucket in record["groups"].items() if not phases or phase in phases]
        for field, observed, complete in (
            ("catches", "field_observed", "catch_complete"),
            ("drops", "field_observed", "drop_complete"),
            ("lives", "bat_observed", "life_complete"),
            ("bowling_drops", "bowl_observed", "bowling_complete"),
        ):
            relevant = [bucket for bucket in groups if bucket[observed]]
            if relevant and all(bucket[complete] for bucket in relevant):
                totals[field] += sum(bucket[field] for bucket in relevant)
                coverage[field] += 1
    # Rate uses only matches where BOTH kinds of chance were fully observed.
    caught = dropped = rate_matches = 0
    for record in records:
        relevant = [bucket for phase, bucket in record["groups"].items()
                    if (not phases or phase in phases) and bucket["field_observed"]]
        if relevant and all(b["catch_complete"] and b["drop_complete"] for b in relevant):
            rate_matches += 1
            caught += sum(b["catches"] for b in relevant)
            dropped += sum(b["drops"] for b in relevant)
    return dict(totals=totals, coverage=coverage, rate_matches=rate_matches,
                chances=caught + dropped, rate=(100 * caught / (caught + dropped) if caught + dropped else None),
                matches=len(records))


def report(session, tour, search, query, filters, opponent):
    """Fielding reports by season, selected player and optional match filters."""
    from services import statstour_advanced as advanced, franchise_rivalry
    sources = advanced._select_sources(advanced._sources(session, tour), query)
    snapshots = franchise_rivalry._sources(session, tour) if (query.team or opponent) else []
    own = franchise_rivalry._resolve(snapshots, query.team)[0] if query.team else ""
    all_opponents = opponent and splits.key(opponent) in ("teams", "all", "all teams")
    against = franchise_rivalry._resolve(snapshots, opponent)[0] if opponent and not all_opponents else ""
    records = []
    unavailable_seasons = 0
    names = {}
    for kind, source, _ in sources:
        matches = (splits.live_matches(session, source.id, phases=False, fielding=True, fielding_only=True, fielding_search=splits.key(search))
                   if kind == "t" else splits.saved_matches(session, source, phases=False, fielding=True, fielding_search=splits.key(search)))
        if matches is None or not any("fielding_players" in match for match in matches):
            unavailable_seasons += 1
        for match in matches or []:
            players = match.get("fielding_players")
            if players is None:
                # Archived aggregate projections establish identity, not fielding.
                players = [{**player, "groups": {}} for player in match.get("players", [])]
            for player in players:
                if splits.key(search) not in splits.key(player.get("name")):
                    continue
                names[splits.key(player["name"])] = player["name"]
                selected = advanced._select_player(player, match, query, filters, own, against)
                if selected is False:
                    continue
                if selected is None or (all_opponents and not player.get("opponent")):
                    player = {**player, "groups": {}}
                records.append((source.name, match.get("when"), player))
    exact = splits.key(search)
    if exact in names:
        names = {exact: names[exact]}
    if not names:
        raise ValueError("No matching player in available fielding records.")
    if len(names) != 1:
        raise ValueError("Which player? " + ", ".join(sorted(names.values())[:8]))
    name, display = next(iter(names.items()))
    records = [record for record in records if splits.key(record[2]["name"]) == name]
    ids = {str(record[2]["player_id"]) for record in records if record[2].get("player_id") is not None}
    if len(ids) > 1:
        raise ValueError("Multiple player identities match this name. Select a specific season.")
    if query.form:
        records = sorted((r for r in records if r[1]), key=lambda r: r[1], reverse=True)[:5]
    groups = defaultdict(list)
    for season, _, player in records:
        label = season if query.seasons else ""
        if all_opponents:
            label = (label + " · " if label else "") + "vs " + (player.get("opponent") or "unknown team")
        groups[label].append(player)
    result = []
    if not query.seasons or all_opponents:
        result.append(("Matching records", summarize([r[2] for r in records], filters[2])))
    if query.seasons or all_opponents:
        for label, players in groups.items():
            result.append((label, summarize(players, filters[2])))
    if not result:
        result.append(("Matching records", summarize([], filters[2])))
    return display, result, unavailable_seasons


BOARDS = {
    "hands": ("Golden Hands", "Catches", "catches"),
    "butter": ("Butter Fingers", "Drops", "drops"),
    "lucky": ("Luckiest Batter", "Lives", "lives"),
    "unlucky": ("Unluckiest Bowler", "Drops off bowling", "bowling_drops"),
    "safe": ("Safe Hands", "Catch %", None),
    "costly": ("Costliest Drop", "Runs after drop", None),
}
ALIASES = {splits.key(label): key for key, (label, _, _) in BOARDS.items()}
ALIASES.update({"catches": "hands", "drops": "butter", "lives": "lucky",
                "bowling drops": "unlucky", "catch rate": "safe", "costliest": "costly"})
MIN_CHANCES = 10
BOARD_LIMIT = 30


def rank_boards(records, phases=()):
    """Build every board over one selection of match evidence."""
    grouped = defaultdict(list)
    for player in records:
        name = splits.key(player.get("name"))
        if not name:
            continue
        identity = ("id", str(player["player_id"])) if player.get("player_id") is not None else ("name", name)
        grouped[identity].append(player)
    boards = {key: [] for key in BOARDS}
    for players in grouped.values():
        summary = summarize(players, phases)
        name = players[0]["name"]
        teams = " / ".join(sorted({p["team"] for p in players if p.get("team")}, key=str.casefold)) or "—"
        for key, (_, _, field) in BOARDS.items():
            if field and summary["coverage"][field] and summary["totals"][field] > 0:
                boards[key].append(dict(name=name, team=teams, value=summary["totals"][field],
                                        coverage=summary["coverage"][field]))
        if summary["chances"] >= MIN_CHANCES and summary["rate"] is not None:
            boards["safe"].append(dict(name=name, team=teams, value=summary["rate"],
                                       coverage=summary["rate_matches"], chances=summary["chances"]))
        for player in players:
            for phase, bucket in player.get("groups", {}).items():
                if phases and phase not in phases:
                    continue
                for cost in bucket.get("costly_drops", []):
                    if cost["runs_after"] > 0:
                        boards["costly"].append(dict(name=name, team=player.get("team") or "—",
                            value=cost["runs_after"], batter=cost["batter"], on=cost["on"],
                            final=cost["final"], season=player.get("season") or "",
                            when=player.get("when") or ""))
    for key, rows in boards.items():
        rows.sort(key=lambda r: (-r["value"], -r.get("chances", 0), -r.get("coverage", 0),
                                 r["name"].casefold(), r["team"], r.get("batter", ""), r.get("when", "")))
        boards[key] = rows[:BOARD_LIMIT]
    return boards


def leaderboards(session, tour, query, filters, opponent, *, career=False):
    """Current season by default, linked history only when requested."""
    from services import statstour_advanced as advanced, franchise_rivalry
    sources = advanced._select_sources(advanced._sources(session, tour), query)
    if not career and not query.seasons:
        sources = [entry for entry in sources if entry[0] == "t" and entry[1].id == tour.id]
    snapshots = franchise_rivalry._sources(session, tour) if (query.team or opponent) else []
    own = franchise_rivalry._resolve(snapshots, query.team)[0] if query.team else ""
    against = franchise_rivalry._resolve(snapshots, opponent)[0] if opponent else ""
    records = []
    total_matches = evidence_matches = drop_matches = missing_seasons = 0
    for kind, source, _ in sources:
        matches = (splits.live_matches(session, source.id, phases=False, fielding=True, fielding_only=True)
                   if kind == "t" else splits.saved_matches(session, source, phases=False, fielding=True, fielding_only=True))
        if matches is None or not any("fielding_players" in match for match in matches):
            missing_seasons += 1
        for match in matches or []:
            players = match.get("fielding_players") or []
            total_matches += 1
            if any(player.get("groups") for player in players):
                evidence_matches += 1
            if any(any(bucket.get("drop_complete") and bucket.get("field_observed")
                       for bucket in player.get("groups", {}).values()) for player in players):
                drop_matches += 1
            for player in players:
                if advanced._select_player(player, match, query, filters, own, against) is True:
                    records.append({**player, "season": source.name, "when": match.get("when")})
    return rank_boards(records, filters[2]), dict(matches=total_matches, evidence=evidence_matches,
        drops=drop_matches, missing_seasons=missing_seasons, seasons=[source.name for _, source, _ in sources])
