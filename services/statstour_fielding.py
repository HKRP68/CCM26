"""Fielding and dropped-catch evidence. No changes to cricket scoring."""
from collections import defaultdict
from services import player_stat_splits as splits

CATCH_TYPES = {"caught", "c", "caught behind", "caught and bowled", "caught & bowled", "c&b", "c & b"}
FIELDS = ("catches", "drops", "lives", "bowling_drops")


def project(lines, *, name=None, context=None):
    """Project all XI members, including those who neither batted nor bowled.

    A legacy delivery without a drop flag does not establish zero drops.
    A known drop without a named fielder cannot establish any fielder's rate.
    """
    detail = next((line.get("record_detail") for line in lines if isinstance(line.get("record_detail"), dict)), {})
    starts = detail.get("innings_starts") or {}
    events = detail.get("deliveries") or []
    if detail.get("version") != 1 or not events:
        return []
    from services import record_telemetry
    if record_telemetry.analyse(detail, lines=lines).get("invalid_reason"):
        return []
    result = []
    for line in lines:
        player = line.get("name")
        team = splits.key(line.get("team_name"))
        if not player or not team or (name and splits.key(player) != name):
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
                "bowling_complete": True})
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
        if not groups:
            continue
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
