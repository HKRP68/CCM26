"""Translate numbered Quick Tour fixtures into an ordinary fixture-scored campaign."""
from datetime import datetime, timedelta
import json
import re
from zoneinfo import ZoneInfo

from services import event_studio_rules as rules, event_studio_schedule as schedule
from services import event_studio_missions as missions


def _goals(values, config, own=None, opponent=None, cards=None):
    if not isinstance(values, list) or len(values) != 3:
        raise ValueError("Provide exactly three objectives or omit objectives for automatic goals.")
    goals = []
    for value in values:
        if not isinstance(value, str):
            raise ValueError("Use simple objective strings.")
        parts = value.split(":")
        key = parts[0]
        if key in ("win", "powerplay_no_wickets") and len(parts) == 1:
            goal = {"key": key, "threshold": 1}
        elif key in missions.PLAYER and len(parts) == 3 and parts[2].isdigit():
            side = opponent if key == "dismiss_under" else own
            if side is None:
                raise ValueError("Assign player objectives separately to a team.")
            name = parts[1].strip()
            matches = [pid for pid in side["players"] if (cards or {}).get(pid, {}).get("name", "").casefold() == name.casefold()]
            if len(matches) != 1:
                raise ValueError(f"{name}: choose an unambiguous player from {side['name']}.")
            goal = {"key": key, "threshold": int(parts[2]), "player_id": matches[0],
                    "player_name": cards[matches[0]]["name"]}
        elif key == "allrounder" and len(parts) == 3 and all(re.fullmatch(r"[0-9]{1,3}", p) for p in parts[1:]):
            goal = {"key": key, "threshold": int(parts[1]), "wickets": int(parts[2])}
        elif key == "beat" and len(parts) == 2 and parts[1].isdigit():
            target = rules.integer(int(parts[1]), "Opponent", 1, len(config["teams"]))
            if opponent is None or config["teams"][target-1]["key"] != opponent["key"]:
                raise ValueError("Beat objective must target this team's opponent.")
            goal = {"key": "win", "threshold": 1}
        elif key in rules.OBJECTIVES and key not in missions.PLAYER | {"win", "allrounder", "powerplay_no_wickets"} and len(parts) == 2 and re.fullmatch(r"[0-9]{1,3}", parts[1]):
            goal = {"key": key, "threshold": int(parts[1])}
        else:
            raise ValueError(f"Unknown or invalid objective: {value}.")
        goals.append(goal)
    rules.validate_objectives({**config, "objectives": goals})
    return goals


def _event_goals(raw, config, cards=None):
    if not isinstance(raw, list) or len(raw) > 20:
        raise ValueError("Enter up to 20 event missions.")
    teams = config["teams"]
    def key(number):
        return teams[rules.integer(number, "Mission team number", 1, len(teams))-1]["key"]
    output = []
    for i, item in enumerate(raw, 1):
        if isinstance(item, str):
            item = {"goal": item}
        if not isinstance(item, dict) or set(item) - {"goal", "team", "reward"} or not isinstance(item.get("goal"), str):
            raise ValueError(f"Invalid event mission {i}.")
        parts = item["goal"].split(":")
        kind = parts[0]
        row = {"id": f"mission-{i}", "key": kind, "reward": item.get("reward", {})}
        if "team" in item:
            row["team"] = key(item["team"])
        if kind in ("player_runs", "player_wickets") and len(parts) == 3 and re.fullmatch(r"[0-9]{1,5}", parts[2]):
            candidates = [(team, pid) for team in teams if row.get("team", team["key"]) == team["key"]
                          for pid in team["players"] if (cards or {}).get(pid, {}).get("name", "").casefold() == parts[1].strip().casefold()]
            if len(candidates) != 1:
                raise ValueError(f"{parts[1]}: choose a unique player in the imported squads.")
            team, pid = candidates[0]
            row.update(team=team["key"], player_id=pid, player_name=cards[pid]["name"], target=int(parts[2]))
        elif kind == "beat" and len(parts) == 2 and re.fullmatch(r"[0-9]{1,3}(,[0-9]{1,3})*", parts[1]):
            row["opponents"] = [key(int(x)) for x in parts[1].split(",")]
            row["target"] = len(row["opponents"])
        elif kind in ("beat_all", "undefeated") and len(parts) == 1:
            row["target"] = 1
        elif kind in missions.EVENT and kind not in ("beat", "beat_all", "undefeated") and len(parts) == 2 and re.fullmatch(r"[0-9]{1,5}", parts[1]):
            row["target"] = int(parts[1])
        else:
            raise ValueError(f"Invalid event mission: {item['goal']}.")
        output.append(row)
    return output


def _match_time(value, field, zone):
    if not isinstance(value, str) or not re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}[ T][0-9]{2}:[0-9]{2}(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])?", value):
        raise ValueError(f"Use YYYY-MM-DD HH:MM for {field} (IST unless an offset is supplied).")
    try:
        return schedule.utc_instant(value, zone)
    except (ValueError, OverflowError) as exc:
        raise ValueError(f"Invalid {field} date or time.") from exc


def _fixtures(config, raw, cards=None):
    try:
        rows = json.loads(raw)
        if isinstance(rows, dict):
            rows = rows.get("matches")
    except (json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("Check the schedule JSON. Expected a list of matches.") from exc
    if not isinstance(rows, list) or not 1 <= len(rows) <= schedule.MAX_FIXTURES:
        raise ValueError(f"Upload 1 to {schedule.MAX_FIXTURES} matches.")
    teams = config["teams"]
    fixtures = []
    seen = set()
    for i, row in enumerate(rows, 1):
        try:
            if not isinstance(row, dict) or set(row) - {"match", "home", "away", "objectives", "start", "end"}:
                raise ValueError("Use home, away and optional match, start, end and objectives fields.")
            number = rules.integer(row.get("match", i), "Match number", 1, 999999)
            if number in seen:
                raise ValueError(f"Duplicate match number {number}.")
            seen.add(number)
            home, away = [rules.integer(row.get(k), k, 1, len(teams)) for k in ("home", "away")]
            if home == away:
                raise ValueError("Choose different teams.")
            key = f"match-{number}"
            fixtures.append({"key": key, "home": teams[home-1]["key"], "away": teams[away-1]["key"]})
            if "start" in row or "end" in row:
                if not {"start", "end"} <= row.keys():
                    raise ValueError("Provide both start and end, or omit both for automatic timing.")
                opens = _match_time(row["start"], "start", config["timezone"])
                end = _match_time(row["end"], "end", config["timezone"])
                if end <= opens:
                    raise ValueError("Match end must be after start.")
                # An explicit end is a hard cutoff, including for games in progress.
                fixtures[-1].update(opens_at=schedule.utc_text(opens), deadline=schedule.utc_text(end), grace=0)
            if "objectives" in row:
                values = row["objectives"]
                home_team, away_team = teams[home-1], teams[away-1]
                if isinstance(values, dict):
                    if not values or set(values)-{"home", "away"}:
                        raise ValueError("Use home and/or away for team-specific objectives.")
                    config["fixture_overrides"][key] = {"objectives_by_team": {
                        team["key"]: _goals(values[side], config, team, opponent, cards)
                        for side, team, opponent in (("home", home_team, away_team), ("away", away_team, home_team))
                        if side in values}}
                elif isinstance(values, list) and any(isinstance(v, str) and v.split(":")[0] in missions.PLAYER | {"beat"} for v in values):
                    # A flat named mission list describes the home team's campaign.
                    config["fixture_overrides"][key] = {"objectives_by_team": {
                        home_team["key"]: _goals(values, config, home_team, away_team, cards)}}
                else:
                    config["fixture_overrides"][key] = {"objectives": _goals(values, config)}
        except ValueError as exc:
            raise ValueError(f"Schedule row {i}: {exc}") from exc
    if all("opens_at" in row for row in fixtures):
        # Rounds follow list order, and a team must finish its earlier round first.
        fixtures.sort(key=lambda row: row["opens_at"])
    return fixtures


def _check_order(rows, zone):
    """A later round must not open first: its team could not start it in time."""
    latest = {}
    for row in sorted(rows, key=lambda row: row["round"]):
        opens = schedule.utc_instant(row["opens_at"], zone)
        for team in (row["home"], row["away"]):
            if team in latest and opens < latest[team]:
                raise ValueError(f"{row['key']}: list each team's matches in the order they are played, "
                                 "or give every match a start and end.")
            latest[team] = opens


def prepare(config, copied, order, mode, raw, fmt, start=None, *, difficulty=None, cards=None, event_goals=None):
    teams = {team["key"]: team for team in copied["teams"]}
    if len(teams) < 2 or sorted(order) != sorted(teams):
        raise ValueError("League teams changed or missing. Select the league again.")
    if fmt not in rules.FORMATS or mode not in ("single", "double", "json"):
        raise ValueError("Choose a supported format and schedule.")
    config.update(copied)
    config.update(teams=[teams[key] for key in order], format=fmt, objective_scope="fixture")
    settings = config["schedule"]
    settings.update(playoffs="none", legs=2 if mode == "double" else 1)
    if difficulty not in (None, "", "easy", "medium", "hard"):
        raise ValueError("Choose Easy, Medium or Hard objective difficulty.")
    config["objectives"] = missions.preset(fmt, difficulty) if difficulty else rules.auto_objectives(config)
    config["objectives_locked"] = True
    if mode == "json":
        try:
            payload = json.loads(raw)
        except (json.JSONDecodeError, RecursionError) as exc:
            raise ValueError("Check the schedule JSON.") from exc
        if isinstance(payload, dict):
            if set(payload)-{"matches", "event_missions"}:
                raise ValueError("Use matches and optional event_missions.")
            if "event_missions" in payload:
                if event_goals:
                    raise ValueError("Enter event missions in one place.")
                event_goals = payload["event_missions"]
        settings.update(preset="json", json_fixtures=_fixtures(config, raw, cards))
    elif len(order) * (len(order)-1) * settings["legs"] // 2 > schedule.MAX_FIXTURES:
        raise ValueError("Too many matches. Choose a shorter schedule.")
    config["event_missions"] = _event_goals(event_goals if event_goals is not None else [], config, cards)
    missions.validate_events(config)
    # Reserve only the explicitly authored mission rewards. Review shows maximum total cost.
    if config["event_missions"]:
        budget = config.setdefault("budget", {})
        for asset in rules.ASSETS:
            needed = config["max_users"] * sum(row["reward"].get(asset, 0) for row in config["event_missions"])
            budget[asset] = max(budget.get(asset, 0), needed)
    zone = ZoneInfo(config["timezone"])
    timed = [row for row in settings.get("json_fixtures", []) if "opens_at" in row]
    if timed:
        first = min(schedule.utc_instant(row["opens_at"], config["timezone"]) for row in timed)
        last = max(schedule.utc_instant(row["deadline"], config["timezone"]) for row in timed)
        if last - first > timedelta(days=365):
            raise ValueError("Match windows must fit within 365 days.")
        try:
            start = first.replace(tzinfo=ZoneInfo("UTC")).astimezone(zone).replace(tzinfo=None)
        except OverflowError as exc:
            raise ValueError("Schedule dates are out of range.") from exc
    if start is None:
        start = datetime.combine(datetime.now(zone).date() + timedelta(days=1), datetime.min.time()).replace(hour=9)
    config["opens_at"] = start.isoformat(timespec="minutes")
    # Dry-run the real calendar so the saved end includes every grace period.
    try:
        config["closes_at"] = (start + timedelta(days=365)).isoformat(timespec="minutes")
        rows = schedule.generate(config)
    except OverflowError as exc:
        raise ValueError("Schedule dates are out of range.") from exc
    _check_order(rows, config["timezone"])
    end = max(schedule.utc_instant(row["deadline"], config["timezone"]) +
              timedelta(minutes=row["grace"]) for row in rows)
    config["closes_at"] = end.replace(tzinfo=ZoneInfo("UTC")).astimezone(zone).strftime("%Y-%m-%dT%H:%M")
    return config
