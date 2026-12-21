"""Translate numbered Quick Tour fixtures into an ordinary fixture-scored campaign."""
from datetime import datetime, timedelta
import json
import re
from zoneinfo import ZoneInfo

from services import event_studio_rules as rules, event_studio_schedule as schedule


def _goals(values, config):
    if not isinstance(values, list) or len(values) != 3:
        raise ValueError("Provide exactly three objectives or omit objectives for automatic goals.")
    goals = []
    for value in values:
        if value == "win":
            goals.append({"key": "win", "threshold": 1})
        elif isinstance(value, str) and re.fullmatch(r"(runs|boundaries|wickets):[1-9][0-9]{0,2}", value):
            key, number = value.split(":")
            goals.append({"key": key, "threshold": int(number)})
        else:
            raise ValueError("Use win, runs:150, boundaries:6 or wickets:4.")
    rules.validate_objectives({**config, "objectives": goals})
    return goals


def _fixtures(config, raw):
    try:
        rows = json.loads(raw)
    except (json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("Check the schedule JSON. Expected a list of matches.") from exc
    if not isinstance(rows, list) or not 1 <= len(rows) <= schedule.MAX_FIXTURES:
        raise ValueError(f"Upload 1 to {schedule.MAX_FIXTURES} matches.")
    teams = config["teams"]
    fixtures = []
    seen = set()
    for i, row in enumerate(rows, 1):
        try:
            if not isinstance(row, dict) or set(row) - {"match", "home", "away", "objectives"}:
                raise ValueError("Use home, away and optional match and objectives fields.")
            number = rules.integer(row.get("match", i), "Match number", 1, 999999)
            if number in seen:
                raise ValueError(f"Duplicate match number {number}.")
            seen.add(number)
            home, away = [rules.integer(row.get(k), k, 1, len(teams)) for k in ("home", "away")]
            if home == away:
                raise ValueError("Choose different teams.")
            key = f"match-{number}"
            fixtures.append({"key": key, "home": teams[home-1]["key"], "away": teams[away-1]["key"]})
            if "objectives" in row:
                config["fixture_overrides"][key] = {"objectives": _goals(row["objectives"], config)}
        except ValueError as exc:
            raise ValueError(f"Schedule row {i}: {exc}") from exc
    return fixtures


def prepare(config, copied, order, mode, raw, fmt, start=None):
    teams = {team["key"]: team for team in copied["teams"]}
    if len(teams) < 2 or sorted(order) != sorted(teams):
        raise ValueError("League teams changed or missing. Select the league again.")
    if fmt not in rules.FORMATS or mode not in ("single", "double", "json"):
        raise ValueError("Choose a supported format and schedule.")
    config.update(copied)
    config.update(teams=[teams[key] for key in order], format=fmt, objective_scope="fixture")
    settings = config["schedule"]
    settings.update(playoffs="none", legs=2 if mode == "double" else 1)
    if mode == "json":
        settings.update(preset="json", json_fixtures=_fixtures(config, raw))
    elif len(order) * (len(order)-1) * settings["legs"] // 2 > schedule.MAX_FIXTURES:
        raise ValueError("Too many matches. Choose a shorter schedule.")
    config["objectives"] = rules.auto_objectives(config)
    zone = ZoneInfo(config["timezone"])
    if start is None:
        start = datetime.combine(datetime.now(zone).date() + timedelta(days=1), datetime.min.time()).replace(hour=9)
    config["opens_at"] = start.isoformat(timespec="minutes")
    # Dry-run the real calendar so the saved end includes every grace period.
    config["closes_at"] = (start + timedelta(days=365)).isoformat(timespec="minutes")
    rows = schedule.generate(config)
    end = max(schedule.utc_instant(row["deadline"], config["timezone"]) +
              timedelta(minutes=row["grace"]) for row in rows)
    config["closes_at"] = end.replace(tzinfo=ZoneInfo("UTC")).astimezone(zone).strftime("%Y-%m-%dT%H:%M")
    return config
