"""A real series in one step: paste the real schedule and play it.

The admin gives a league (where the squads come from) and a list of matches with a date, two teams
and a stadium. Everything else is worked out here: which teams play, the rounds, how long each match
stays open and when friends can still join. The result is an ordinary Live Event draft.

A schedule can also say who won in real life. Players then see whether they changed history.
"""

from datetime import date, datetime, time, timedelta, timezone
import json
import re
from zoneinfo import ZoneInfo

from sqlalchemy.orm.attributes import flag_modified

from models_events import StudioAudit
from services import event_studio as studio
from services.event_studio_schedule import MAX_FIXTURES, utc_instant, utc_text

GRACE = 30                          # minutes to finish a match that is being played at its deadline
OPEN_AT_MOST = timedelta(days=7)    # a match closes before the next match day, or after this
LAST_MATCH = timedelta(days=2)
SHORTEST = timedelta(minutes=90)
DEFAULT_TIME = time(10)
ANY_TIME_UNTIL_FIRST_MATCH = 7 * 24 * 60
DRAWN = {"tie": "tie", "tied": "tie", "draw": "tie", "drawn": "tie",
         "no result": "no_result", "no_result": "no_result", "abandoned": "no_result", "washed out": "no_result"}
OUTCOMES = {"tie": "Tied", "no_result": "No result"}

FIELDS = {
    "home": ("home", "team1", "team_1", "team a", "home_team"),
    "away": ("away", "team2", "team_2", "team b", "away_team"),
    "teams": ("teams", "fixture", "match"),
    "number": ("match_no", "match_number", "number", "no"),
    "date": ("date", "day", "start"),
    "time": ("time",),
    "stadium": ("stadium", "venue", "ground"),
    "name": ("name", "title", "stage", "round"),
    "winner": ("winner", "won", "real_winner"),
    "pitch": ("pitch",),
}
ALIASES = {alias: field for field, names in FIELDS.items() for alias in names}
DATES = ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d %b %Y", "%d %B %Y", "%b %d %Y", "%B %d %Y")
TIMES = ("%H:%M", "%I:%M %p", "%I:%M%p", "%I %p", "%I%p")
KNOCKOUT = re.compile(r"final|knockout|play-?off|qualifier|eliminator", re.I)


def _read(raw):
    try:
        rows = json.loads(raw or "")
    except (json.JSONDecodeError, RecursionError) as exc:
        where = f" Look at line {exc.lineno}." if isinstance(exc, json.JSONDecodeError) and raw else ""
        raise ValueError("The schedule is not valid JSON." + where) from exc
    if isinstance(rows, dict):
        rows = rows.get("matches", rows.get("schedule", rows.get("fixtures")))
    if not isinstance(rows, list) or not rows:
        raise ValueError("Paste a list with at least one match.")
    if len(rows) > MAX_FIXTURES:
        raise ValueError(f"A schedule can have up to {MAX_FIXTURES} matches.")
    return rows


def _row(row):
    if not isinstance(row, dict):
        raise ValueError("write each match as {\"date\": …, \"home\": …, \"away\": …, \"stadium\": …}.")
    found = {}
    for key, value in row.items():
        field = ALIASES.get(str(key).strip().casefold())
        if field is None:
            raise ValueError(f"“{key}” is not a known field. Use date, time, home, away, stadium, name and winner.")
        if value in (None, ""):
            continue
        if not isinstance(value, (str, int)) or isinstance(value, bool) or len(str(value)) > 120:
            raise ValueError(f"“{key}” must be short text.")
        if field == "teams" and (isinstance(value, int) or str(value).strip().isdigit()):
            field = "number"   # "match": 3 is a number, "match": "India v Australia" is the teams
        found[field] = str(value).strip()
    if found.get("name", "").isdigit():
        del found["name"]   # "round": 2 is not a title
    if "teams" in found:
        sides = re.split(r"\s+(?:vs?\.?|versus)\s+", found.pop("teams"), flags=re.I)
        if len(sides) != 2:
            raise ValueError("write the teams as “India v Australia”.")
        found.setdefault("home", sides[0].strip())
        found.setdefault("away", sides[1].strip())
    for field in ("date", "home", "away"):
        if field not in found:
            raise ValueError(f"add the {field}." if field == "date" else f"add the {field} team.")
    return found


def _when(row):
    """The match start on the clock of the event, and whether a time was given."""
    text = row["date"].replace("T", " ").replace(",", " ")
    clock = row.get("time")
    combined = re.fullmatch(r"(.*?)\s+(\d{1,2}:\d{2}(?::\d{2})?(?:\s*[AaPp][Mm])?)", text)
    if combined and not clock:
        text, clock = combined[1], re.sub(r"^(\d{1,2}:\d{2}):\d{2}", r"\1", combined[2])
    text = re.sub(r"\s+", " ", text).strip()
    day = next((found for found in (_parse(text, pattern) for pattern in DATES) if found), None)
    if day is None:
        raise ValueError(f"“{row['date']}” is not a date. Write it as 2027-01-31.")
    if not clock:
        return datetime.combine(day.date(), DEFAULT_TIME)
    at = next((found for found in (_parse(clock.strip().upper(), pattern) for pattern in TIMES) if found), None)
    if at is None:
        raise ValueError(f"“{clock}” is not a time. Write it as 19:30.")
    return datetime.combine(day.date(), at.time())


def _parse(text, pattern):
    try:
        return datetime.strptime(text, pattern)
    except ValueError:
        return None


def _team_index(teams):
    index = {}
    for team in teams:
        for name in (team["name"], team.get("short_name") or "", team["key"]):
            if name.strip():
                index.setdefault(name.strip().casefold(), set()).add(team["key"])
    return index


def _side(text, index, teams, references):
    """A team key, or a place that is decided by earlier matches."""
    plain = re.sub(r"\s+", " ", text).strip().casefold()
    found = index.get(plain, set())
    if len(found) == 1:
        return next(iter(found))
    if found:
        raise ValueError(f"more than one team is called “{text}”.")
    place = re.fullmatch(r"(?:#?(\d{1,2})|(\d{1,2})(?:st|nd|rd|th))(?: place(?:d)?| in table)?", plain)
    if place:
        return f"rank:{int(place[1] or place[2])}"
    earlier = re.fullmatch(r"(winner|loser)(?: of)?(?: match)? (.+)", plain)
    if earlier:
        key = references.get(earlier[2])
        if key is None:
            raise ValueError(f"“{text}” points to a match that is not in the list before it.")
        return f"{earlier[1]}:{key}"
    names = ", ".join(team["name"] for team in teams)
    raise ValueError(f"“{text}” is not a team in this league. The teams are {names}. "
                     "For a final you can write “1st”, “2nd” or “winner of 5”.")


def _stadium(name, notes):
    from services.tournament_stadiums import resolve

    if len(name) > 80:
        raise ValueError("the stadium name is too long.")
    known = resolve(name)
    if known is None:
        notes.add(name)
    return known or name


def matches(config, raw, *, first_day=None):
    """The schedule in playing order, with local start times and what to tell the admin."""
    teams = config["teams"]
    index = _team_index(teams)
    parsed = []
    for number, item in enumerate(_read(raw), 1):
        try:
            row = _row(item)
            parsed.append({**row, "position": number, "starts": _when(row)})
        except ValueError as exc:
            raise ValueError(f"Match {number}: {exc}") from exc
    parsed.sort(key=lambda row: (row["starts"], row["position"]))
    if first_day is not None:
        moved = first_day - parsed[0]["starts"].date()
        for row in parsed:
            row["starts"] += moved
    references, output, unknown, results, seen = {}, [], set(), {}, set()
    for order, row in enumerate(parsed, 1):
        try:
            number = row.get("number") or str(row["position"])
            if not re.fullmatch(r"[0-9]{1,4}", number) or number in seen:
                raise ValueError(f"match number “{number}” is used twice or is not a number.")
            seen.add(number)
            home, away = (_side(row[side], index, teams, references) for side in ("home", "away"))
            if home == away:
                raise ValueError("a team can not play itself.")
            name = row.get("name", "")
            playoff = ":" in home or ":" in away or bool(KNOCKOUT.search(name))
            fixture = {"key": f"match-{number}", "home": home, "away": away, "stage": "playoff" if playoff else "league",
                       "starts": row["starts"], "label": name or f"Match {number}"}
            if row.get("stadium"):
                fixture["venue"] = _stadium(row["stadium"], unknown)
            if row.get("pitch"):
                fixture["pitch"] = row["pitch"].title()
            if row.get("winner"):
                text = row["winner"].casefold()
                winner = DRAWN.get(text) or next(iter(index.get(text, ())), None)
                if winner is None or winner not in OUTCOMES and ":" not in home + away and winner not in (home, away):
                    raise ValueError(f"the winner “{row['winner']}” did not play this match.")
                results[fixture["key"]] = winner
            references[number] = fixture["key"]
            if name:
                references.setdefault(re.sub(r"\s+", " ", name).casefold(), fixture["key"])
            output.append(fixture)
        except ValueError as exc:
            raise ValueError(f"Match {row['position']}: {exc}") from exc
    started = False
    for row in output:
        started = started or row["stage"] == "playoff"
        if started and row["stage"] == "league":
            raise ValueError(f"{row['label']}: every league match has to come before the knockout matches.")
    return output, results, sorted(unknown)


def _rounds(rows):
    """One round for each match day. A team that plays twice that day starts another."""
    rounds = []
    for row in rows:
        sides = {row["home"], row["away"]}
        today = rounds[-1] if rounds else None
        if (today and today[0]["starts"].date() == row["starts"].date() and today[0]["stage"] == row["stage"]
                and not any(sides & {other["home"], other["away"]} for other in today)
                and not any(f"winner:{other['key']}" in sides or f"loser:{other['key']}" in sides for other in today)):
            today.append(row)
        else:
            rounds.append([row])
    return rounds


def _windows(rows, zone):
    """Each match opens at its real time and stays open until just before the next match day."""
    def instant(wall):
        return wall.replace(tzinfo=ZoneInfo(zone), fold=0).astimezone(timezone.utc).replace(tzinfo=None)

    rounds = _rounds(rows)
    for number, games in enumerate(rounds, 1):
        following = instant(rounds[number][0]["starts"]) if number < len(rounds) else None
        for row in games:
            opens = instant(row["starts"])
            deadline = (min(following - timedelta(minutes=GRACE), opens + OPEN_AT_MOST) if following
                        else opens + LAST_MATCH)
            if deadline - opens < SHORTEST:
                raise ValueError(f"{row['label']}: the next match day starts too soon after it. "
                                 "Leave at least two hours, or give both matches the same date.")
            row.update(round=number, opens=opens, deadline=deadline)
    return rows


def prepare(copied, raw, fmt, now, *, first_day=None, prize=0):
    """``(config, rows, notes)``: a full draft configuration made from a league and a schedule."""
    from services.event_studio_rules import FORMATS, integer

    if fmt not in FORMATS:
        raise ValueError("Choose T20 or ODI.")
    config = studio.defaults()
    config.update(copied)
    zone = config["timezone"]
    day = None
    if first_day:
        try:
            day = date.fromisoformat(first_day)
        except ValueError as exc:
            raise ValueError("Choose the new date of the first match.") from exc
    rows, results, unknown = matches(config, raw, first_day=day)
    _windows(rows, zone)
    first = rows[0]
    if min(row["deadline"] for row in rows if row["round"] == 1) - now <= timedelta(minutes=90):
        raise ValueError(f"{first['label']} is on {first['starts']:%d %b %Y}, which is too soon or already over. "
                         "Use “Move the first match to” and every other match moves with it.")
    playing = {side for row in rows for side in (row["home"], row["away"]) if ":" not in side}
    if len(playing) < 2:
        raise ValueError("The schedule needs at least two teams.")
    local_now = now.replace(tzinfo=timezone.utc).astimezone(ZoneInfo(zone))
    closes = max(row["deadline"] for row in rows) + timedelta(minutes=GRACE)
    config.update(
        format=fmt, objective_scope="tournament", teams=[t for t in config["teams"] if t["key"] in playing],
        opens_at=local_now.strftime("%Y-%m-%dT%H:%M"), real_results=results,
        closes_at=closes.replace(tzinfo=timezone.utc).astimezone(ZoneInfo(zone)).strftime("%Y-%m-%dT%H:%M"))

    def authored(stage):
        return [{"key": row["key"], "home": row["home"], "away": row["away"], "round": row["round"],
                 "opens_at": utc_text(row["opens"]), "deadline": utc_text(row["deadline"]), "grace": GRACE,
                 **{field: row[field] for field in ("venue", "pitch") if field in row}}
                for row in rows if row["stage"] == stage]

    league, playoffs = authored("league"), authored("playoff")
    if not league:
        raise ValueError("Add the league matches as well. A schedule can not be only knockout matches.")
    config["schedule"].update(preset="json", json_fixtures=league, custom_playoffs=playoffs,
                              playoffs="custom" if playoffs else "none", grace=GRACE)
    config["entry"]["refund_policy"] = "full"
    config["notifications"]["enabled"] = True
    config["competition"].update(lobby_v2=True, honour_board=True, group_engagement=True,
                                 registration_minutes=ANY_TIME_UNTIL_FIRST_MATCH)
    prize = integer(prize, "Prize for the champion", 0, 1_000_000)
    if prize:
        config["awards"] = {"champion": {"free": {"coins": prize}, "diamond": {"coins": prize}}}
    return studio.generate(studio.normalize(config), "all"), rows, {"unknown_stadiums": unknown}


def summary(config, rows, notes):
    """What the admin checks before the draft is made."""
    names = {team["key"]: team["name"] for team in config["teams"]}
    zone = ZoneInfo(config["timezone"])
    drawn = {row["key"]: row for row in config["fixtures"]}
    labels = {row["key"]: row["label"] for row in rows}

    def side(value):
        kind, _, reference = value.partition(":")
        return (names.get(value) or (f"No. {reference} in the table" if kind == "rank" else
                                     f"{kind.title()} of {labels.get(reference, reference)}"))

    def local(stamp):
        return stamp.replace(tzinfo=timezone.utc).astimezone(zone).strftime("%a %d %b, %H:%M")

    return {"teams": list(names.values()),
            "matches": [{"label": row["label"], "teams": f"{side(row['home'])} v {side(row['away'])}",
                         "opens": row["starts"].strftime("%a %d %b %Y, %H:%M"), "until": local(row["deadline"]),
                         "stadium": drawn[row["key"]].get("venue") or "", "given": "venue" in row,
                         "winner": outcome(config, config["real_results"].get(row["key"])) or ""} for row in rows],
            "unknown_stadiums": notes["unknown_stadiums"]}


# ---- Real results -------------------------------------------------------------------------------

def validate_results(results, teams):
    allowed = {team["key"] for team in teams} | OUTCOMES.keys()
    if not isinstance(results, dict) or len(results) > MAX_FIXTURES or any(
            not isinstance(key, str) or not studio.KEY.fullmatch(key) or not isinstance(value, str) or value not in allowed
            for key, value in results.items()):
        raise ValueError("Real results must name a match and one of its teams, a tie or no result.")


def outcome(config, value):
    """“India won”, “Tied”, “No result”, or nothing when the real match is still to come."""
    if not value:
        return None
    return OUTCOMES.get(value) or next((f"{team['name']} won" for team in config["teams"] if team["key"] == value), None)


def save_results(db, event, results, actor, now):
    """Change only what players are told about real life. No match, table or reward moves."""
    from services import event_studio_operations as operations

    if not event.published_number:
        raise ValueError("Publish the event first.")
    config = studio.revision(db, event, published=True).config
    known = {row["key"]: row for row in config["fixtures"]}
    results = {key: value for key, value in results.items() if value}
    validate_results(results, config["teams"])
    for key, value in results.items():
        row = known.get(key)
        if row is None:
            raise ValueError("That match is not in this event.")
        if value not in OUTCOMES and ":" not in row["home"] + row["away"] and value not in (row["home"], row["away"]):
            raise ValueError("Choose one of the two teams that played the match.")
    saved = operations.state(db, event, create=True)
    saved.presentation = {**(saved.presentation or {}), "real_results": results}
    flag_modified(saved, "presentation")
    db.add(StudioAudit(event_id=event.id, actor=actor, action="real_results", detail={"results": results}, created_at=now))


def history(config, results, fixtures):
    """Compare a player's own matches with real life, and say so on every fixture.

    ``fixtures`` are the views a player is shown. Each gets ``real`` and, once the player has
    finished it, ``changed``. Returns the totals, or nothing when there is nothing to compare.
    """
    if not results:
        return None
    names = {team["key"]: team["name"] for team in config["teams"]}
    changed = same = 0
    for row in fixtures:
        value = results.get(row["key"])
        text = outcome(config, value)
        if not text:
            continue
        row["real"] = text
        played = row.get("result")
        if not row["personal"] or not played or played["kind"] != "completed" or value == "no_result":
            continue
        row["changed"] = (played["winner"] or "tie") != names.get(value, value)
        changed += row["changed"]
        same += not row["changed"]
    shown = [row["key"] for row in fixtures if row.get("real")]
    if not shown:
        return None
    real = {name: 0 for name in names.values()}
    for key in shown:
        if results[key] in names:
            real[names[results[key]]] += 1
    return {"changed": changed, "same": same,
            "real": [{"team": name, "won": won} for name, won in real.items()] if len(names) == 2 else []}


def calendar(config, results=None):
    """The published schedule for someone who has not joined, or nothing for a generated one."""
    from services.event_studio_report import slot
    from services.event_studio_rules import fixture_rules, fixture_rows

    if config["schedule"]["preset"] != "json" or config.get("objective_scope") != "tournament":
        return []
    templates = fixture_rows(config)
    return [{"home": slot(config, row["home"]), "away": slot(config, row["away"]), "opens_at": row["opens_at"],
             "venue": fixture_rules(config, row["key"], templates).get("venue"),
             "real": outcome(config, (results or {}).get(row["key"]))}
            for row in sorted(config["fixtures"], key=lambda row: (utc_instant(row["opens_at"], config["timezone"]), row["round"]))]
