"""Advanced /statstour selectors. Read-only, competition-scoped, evidence first."""
import re
import json
from dataclasses import dataclass
from types import SimpleNamespace
from collections import defaultdict

from services import player_stat_splits as splits
from services.double_chance import HOME_STAGES


HELP = ("Advanced: | S5 · | S5 vs S6 · | Form · | Home / Away · "
        "| Chase / Defend · | Playoffs · | Captain · | Vs Pace / Vs Spin · | For TEAM")
_KNOCKOUT = {"quarterfinal", "semifinal", "qualifier1", "qualifier2", "eliminator",
             "final", "round of 16", "round of 32", "knockout", "playoff", "playoffs", *(stage.replace("_", " ") for stage in HOME_STAGES)}


@dataclass
class Query:
    seasons: tuple = ()
    form: bool = False
    venue: str = ""
    innings: str = ""
    playoffs: bool = False
    captain: bool = False
    family: str = ""
    team: str = ""

    @property
    def active(self):
        return bool(self.seasons or self.form or self.venue or self.innings or
                    self.playoffs or self.captain or self.family or self.team)


def parse(parts):
    """Extract extra selectors without altering existing result/pitch/phase syntax."""
    query = Query()
    remaining = []

    def choose(field, value):
        old = getattr(query, field)
        if old and old != value:
            raise ValueError(f"Choose one {field} filter.")
        setattr(query, field, value)

    for part in parts:
        token = splits.key(part)
        season = re.fullmatch(r"(?:s|season\s*)(\d+)(?:\s+vs\s+(?:s|season\s*)(\d+))?", token)
        if season:
            numbers = tuple(dict.fromkeys(int(n) for n in season.groups() if n))
            if not all(numbers):
                raise ValueError("Season numbers must be positive.")
            choose("seasons", numbers)
        elif token in ("form", "recent form", "last 5"):
            query.form = True
        elif token in ("home", "away"):
            choose("venue", token)
        elif token in ("chase", "defend"):
            choose("innings", token)
        elif token in ("playoffs", "playoff", "knockouts", "knockout"):
            query.playoffs = True
        elif token in ("captain", "as captain"):
            query.captain = True
        elif token in ("vs pace", "vs spin"):
            choose("family", token.split()[-1])
        elif token.startswith("for "):
            choose("team", part.strip()[4:].strip())
        else:
            remaining.append(part)
    return query, remaining


def _sources(session, tour):
    from models import LeagueSeason, StatsSeason, Tournament
    from services import season_archive as archive

    refs = dict.fromkeys([archive.tour_ref(tour.id), *archive.effective_refs(session, tour)])
    live_ids = {archive._parse_ref(ref)[1] for ref in refs if ref.startswith("t:")}
    sources = []
    for ref in refs:
        kind, ident = archive._parse_ref(ref)
        source = session.get(Tournament if kind == "t" else StatsSeason, ident)
        if source is None or (kind == "s" and source.source_tournament_id in live_ids):
            continue
        column = LeagueSeason.tournament_id if kind == "t" else LeagueSeason.stats_season_id
        attached = session.query(LeagueSeason).filter(column == ident).all()
        numbers = {row.season_no for row in attached if row.season_no is not None}
        named = re.search(r"\b(?:season\s*|s)(\d+)\b", source.name or "", re.I)
        # Explicit linked season number is authoritative. Otherwise a named
        # season or the tournament's configured number is acceptable.
        if len(numbers) == 1:
            number = next(iter(numbers))
        elif numbers:
            number = None
        elif named:
            number = int(named.group(1))
        else:
            number = getattr(source, "season_number", None)
            if kind == "s":
                try:
                    snapshot = json.loads(source.franchise_results_json or "{}")
                    number = snapshot.get("season_number") if isinstance(snapshot, dict) else None
                except (TypeError, ValueError):
                    number = None
        sources.append((kind, source, number))
    return sources


def _select_sources(sources, query):
    if not query.seasons:
        return sources
    selected = []
    for number in query.seasons:
        candidates = [entry for entry in sources if entry[2] == number]
        if len(candidates) != 1:
            if not candidates:
                raise ValueError(f"Season {number} is not recorded or linked to this tournament.")
            raise ValueError(f"Season {number} matches multiple linked tournaments; check season links.")
        selected.append(candidates[0])
    return selected


def _aggregate_rows(session, kind, source, row, own):
    from models import StatsSeasonPlayer, TournamentPlayerStats
    from services import tournament_service as ts

    model = TournamentPlayerStats if kind == "t" else StatsSeasonPlayer
    column = model.tournament_id if kind == "t" else model.season_id
    from sqlalchemy import and_, func, or_
    pid = getattr(row, "player_id", None)
    name = func.lower(model.name) == (row.name or "").strip().lower()
    if pid is None:
        identity = name
    else:
        # Resolve identity per source: use the catalogue id where a source
        # recorded one, falling back to the name for legacy rows that predate
        # identities. Carrying one season's id across a comparison otherwise
        # zeroes a name-only season. A different player with the same name keeps
        # a distinct (non-null) id and stays excluded.
        identity = or_(model.player_id == pid, and_(model.player_id.is_(None), name))
    rows = session.query(model).filter(column == source.id, identity).all()
    if own:
        rows = [r for r in rows if splits.key(r.team_name) == own]
    if kind == "t":
        rows = ts.detailed_player_stats(session, source.id, rows)
    stats = ts.CareerStats(row.name)
    teams = set()
    for entry in rows:
        stats.add(entry)
        if entry.team_name:
            teams.add(entry.team_name)
    return stats, sorted(teams, key=str.casefold)


def _player_matches(player, row):
    if splits.key(player.get("name")) != splits.key(row.name):
        return False
    pid = getattr(row, "player_id", None)
    if pid is None:
        return True
    other = player.get("player_id")
    if other is None:
        # Legacy scorecard entry without an id: the name already matched, so
        # resolve it by name rather than as an unknown identity, mirroring the
        # aggregate fallback so a name-only season is neither dropped nor counted
        # as a coverage gap. A different same-named player keeps a distinct id.
        return True
    return str(other) == str(pid)


def _select_player(player, match, query, filters, own, opponent):
    """Return True / False / None (unavailable), never guess missing context."""
    results, pitches, phases = filters
    checks = [
        (own, player.get("team"), lambda actual, expected: splits.key(actual) == expected),
        (opponent, player.get("opponent"), lambda actual, expected: splits.key(actual) == expected),
        (query.venue, player.get("venue_side"), lambda actual, expected: actual == expected),
        (query.innings, player.get("innings_role"), lambda actual, expected: actual == expected),
        (query.playoffs, player.get("stage"), lambda actual, expected: splits.key(actual).replace("_", " ") in _KNOCKOUT),
        (query.captain, player.get("captain"), lambda actual, expected: actual is True),
        (results, player.get("result"), lambda actual, expected: actual in expected),
        (pitches, match.get("pitch"), lambda actual, expected: actual in expected),
    ]
    unknown = False
    for expected, actual, predicate in checks:
        if not expected:
            continue
        if actual is None or actual == "":
            unknown = True
        elif not predicate(actual, expected):
            return False
    return None if unknown else True


def _figures(player, query, filters):
    phases = filters[2]
    if query.family:
        values = player.get("matchups")
        if values is None or (phases and any(label.endswith(":all") for label in values)):
            return None
        chosen = [value for label, value in values.items()
                  if label.split(":")[0] == query.family and
                  (not phases or label.split(":")[1] in phases)]
    elif phases:
        values = player.get("phases")
        if values is None:
            return None
        chosen = [values[phase] for phase in phases if phase in values]
    else:
        return player.get("totals")
    return [sum(col) for col in zip(*chosen)] if chosen else []


@dataclass
class Selection:
    label: str
    figures: object
    full: bool
    teams: tuple = ()
    missing: int = 0
    missing_seasons: int = 0
    recent: tuple = ()
    reconstructed: int = 0


def _rollup(label, records, row, query, *, missing=0, missing_seasons=0):
    from services.tournament_service import CareerStats

    if query.form:
        records = [record for record in records if record[0]]
        records.sort(key=lambda item: item[0], reverse=True)
        records = records[:5]
    stats = splits.Split()
    full = CareerStats(row.name)
    full_ok = not query.family
    teams = set()
    recent = []
    reconstructed = 0
    for when, season, players, figures, allow_full in records:
        if query.family and any(player.get("matchup_reconstructed") for player in players):
            reconstructed += 1
        stats.add_match(figures)
        full_ok = full_ok and allow_full and all(isinstance(p.get("full"), dict) for p in players)
        if full_ok:
            for player in players:
                full.add(SimpleNamespace(**player["full"]))
        teams.update(p["team"] for p in players if p.get("team"))
        if query.form:
            one = splits.Split()
            one.add_match(figures)
            opponents = " / ".join(sorted({p["opponent"] for p in players if p.get("opponent")})) or "Unknown opponent"
            recent.append((when, season, opponents, one))
    if full_ok:
        full.matches = stats.matches
    return Selection(label, full if full_ok else stats, full_ok,
                     tuple(sorted(teams, key=str.casefold)), missing, missing_seasons, tuple(recent), reconstructed)


def report(session, tour, row, query, filters, opponent=None, *, source_override=None, snapshot_override=None):
    """Return selected season(s) or one combined report with explicit coverage."""
    from services import franchise_rivalry
    sources = _select_sources(_sources(session, tour) if source_override is None else source_override, query)
    matchup_lookup = splits._catalogue_styles(session) if query.family else None
    snapshots = (list(snapshot_override) if snapshot_override is not None else franchise_rivalry._sources(session, tour)) if (query.team or opponent) else []
    if query.team:
        # Older archives can retain franchise names in player totals without a
        # complete fixture manifest. Those names still support "For TEAM".
        from models import StatsSeasonPlayer, TournamentPlayerStats
        for kind, source, _ in sources:
            model = TournamentPlayerStats if kind == "t" else StatsSeasonPlayer
            column = model.tournament_id if kind == "t" else model.season_id
            teams = {name for name, in session.query(model.team_name).filter(column == source.id).distinct() if name}
            if teams:
                snapshots.append({"snapshot": {"teams": [{"name": name} for name in sorted(teams)]}})
    own = franchise_rivalry._resolve(snapshots, query.team)[0] if query.team else ""
    all_opponents = opponent and splits.key(opponent) in ("teams", "all", "all teams")
    against = franchise_rivalry._resolve(snapshots, opponent)[0] if opponent and not all_opponents else ""
    match_filters = bool(any(filters) or opponent or query.form or query.venue or query.innings
                         or query.playoffs or query.captain or query.family)
    output = []
    combined = []
    missing_total = unavailable_total = 0
    opponent_groups = defaultdict(list)
    for kind, source, number in sources:
        label = source.name
        if not match_filters:
            stats, teams = _aggregate_rows(session, kind, source, row, own)
            output.append(Selection(label, stats, True, tuple(teams)))
            continue
        matches = (splits.live_matches(session, source.id, phases=bool(filters[2]), name=splits.key(row.name), matchup_lookup=matchup_lookup)
                   if kind == "t" else splits.saved_matches(session, source, phases=bool(filters[2]),
                       name=splits.key(row.name), require_opponents=True, require_context=True, matchup_lookup=matchup_lookup))
        records = []
        missing = unavailable = 0
        if matches is None:
            unavailable = 1
        else:
            # Even a nonempty archive can cover only part of the player's
            # recorded appearances. Compare known scorecards with season totals.
            stored, _ = _aggregate_rows(session, kind, source, row, own)
            known = sum(1 for match in matches if any(
                _player_matches(player, row) is True and
                (not own or splits.key(player.get("team")) == own)
                for player in match.get("players", [])))
            missing += max(0, (stored.matches or 0) - known)
        for match in matches or []:
            accepted = []
            figures = []
            unknown = False
            for player in match.get("players", []):
                identity = _player_matches(player, row)
                if identity is False:
                    continue
                selected = _select_player(player, match, query, filters, own, against)
                if selected is False:
                    continue
                if identity is None or selected is None or (all_opponents and not player.get("opponent")):
                    unknown = True
                    continue
                value = _figures(player, query, filters)
                if value is None:
                    unknown = True
                elif value:
                    accepted.append(player)
                    figures.append(value)
            if unknown:
                missing += 1
            if accepted:
                when = match.get("when")
                if query.form and not when:
                    missing += 1
                    continue
                record = (when, label, accepted, figures, not bool(filters[2]) and not query.family)
                records.append(record)
                if all_opponents:
                    by_opponent = defaultdict(list)
                    for player, value in zip(accepted, figures):
                        by_opponent[player["opponent"]].append((player, value))
                    for name, pairs in by_opponent.items():
                        opponent_groups[(label if query.seasons else "", name)].append(
                            (when, label, [p for p, _ in pairs], [v for _, v in pairs], record[4]))
        missing_total += missing
        unavailable_total += unavailable
        if query.seasons and not all_opponents:
            output.append(_rollup(label, records, row, query, missing=missing, missing_seasons=unavailable))
        combined.extend(records)
    if not match_filters:
        if query.seasons:
            return output
        from services.tournament_service import CareerStats
        total = CareerStats(row.name)
        teams = set()
        for selection in output:
            total.add(selection.figures)
            teams.update(selection.teams)
        return [Selection("Linked-season totals", total, True, tuple(sorted(teams, key=str.casefold))), *output]
    if all_opponents:
        if query.form:
            # "Form" means five matches overall, not five for every opponent.
            recent_records = sorted(combined, key=lambda record: record[0] or "", reverse=True)[:5]
            allowed = {id(player) for record in recent_records for player in record[2]}
            opponent_groups = {key: [record for record in records
                                    if any(id(player) in allowed for player in record[2])]
                               for key, records in opponent_groups.items()}
            opponent_groups = {key: records for key, records in opponent_groups.items() if records}
        return [_rollup("Recorded opponent coverage", combined, row, query, missing=missing_total,
                        missing_seasons=unavailable_total)] + [
            _rollup(f"{season + ' · ' if season else ''}vs {name}", records, row, query)
            for (season, name), records in sorted(opponent_groups.items())]
    if query.seasons:
        return output
    return [_rollup("Last five matching dated matches" if query.form else "Matching career records",
                    combined, row, query, missing=missing_total, missing_seasons=unavailable_total)]
