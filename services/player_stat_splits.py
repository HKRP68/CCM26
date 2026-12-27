"""Player splits backed by official scorecards and their recorded deliveries."""

import json
from collections import defaultdict
from dataclasses import dataclass
from itertools import product

from sqlalchemy.orm import defer

from engine.pitch_registry import PITCHES


RESULTS = {"win": "Wins", "loss": "Losses", "tie": "Ties", "no result": "No results"}
PHASES = {"powerplay": "Powerplay", "middle": "Middle", "death": "Death"}
PITCH_NAMES = {pitch.casefold(): pitch for pitch in PITCHES}
FILTER_HELP = (
    "Filters: Win, Loss, Tie, No Result · "
    + ", ".join(PITCHES)
    + " · Powerplay, Middle, Death, All Phases. Use commas to compare values and | to combine filters."
)
_ALIASES = {
    "won": "win", "wins": "win", "lost": "loss", "losses": "loss",
    "tied": "tie", "ties": "tie", "draw": "tie", "nr": "no result",
    "no results": "no result", "power play": "powerplay", "pp": "powerplay",
    "middle overs": "middle", "death overs": "death",
}


def key(value):
    return " ".join((value or "").split()).casefold()


def parse_filters(parts):
    """Three sets of allowed values. Values in the same set are alternatives."""
    filters = ([], [], [])
    for part in parts:
        for value in part.split(","):
            token = key(value.replace("-", " ").replace("_", " "))
            token = _ALIASES.get(token, token).removesuffix(" pitch")
            if token == "all phases":
                filters[2][:] = PHASES
                continue
            for allowed, selected in zip((RESULTS, PITCH_NAMES, PHASES), filters):
                if token in allowed:
                    if token not in selected:
                        selected.append(token)
                    break
            else:
                raise ValueError(f'Unknown filter “{value.strip()[:80]}”.' if token
                                 else 'A filter is missing after a separator.')
    return tuple(tuple(values) for values in filters)


def _json(value, kind):
    try:
        decoded = json.loads(value or "null")
    except (TypeError, ValueError):
        return None
    return decoded if isinstance(decoded, kind) else None


# This order is shared by the scorecard projection and phase rollups.
_FIELDS = ("bat_runs", "bat_balls", "bat_out", "bowl_wickets", "bowl_runs", "bowl_balls")


def _same_player(event, role, line, team):
    if key(event.get(team)) != key(line.get("team_name")):
        return False
    rid = event.get("rid" if role == "batter" else "bid")
    if rid is not None and line.get("roster_id") is not None:
        return str(rid) == str(line["roster_id"])
    return key(event.get(role)) == key(line.get("name"))


def _phase_stats(line, detail, official):
    """Validate this player's splits against the authoritative scorecard line."""
    if not isinstance(detail, dict) or detail.get("version") != 1:
        return None
    starts = detail.get("innings_starts") or {}
    phases = defaultdict(lambda: [0] * len(_FIELDS))
    player_team = key(line.get("team_name"))
    for ball in detail.get("deliveries") or ():
        phase = ball.get("phase")
        if phase not in PHASES:
            continue
        batting = _same_player(ball, "batter", line, "team")
        bowling = _same_player(ball, "bowler", line, "opponent")
        dismissed = False
        if ball.get("wicket") and key(ball.get("team")) == player_team:
            # A non-striker run-out can occur without the player facing a ball.
            other = ball.get("dismissed_batter")
            dismissed = (key(other) == key(line.get("name"))) if other else batting
        if not (batting or bowling or dismissed):
            continue
        if not starts.get(str(ball.get("innings")), {}).get("complete"):
            return None
        totals = phases[phase]
        if batting:
            totals[0] += int(ball.get("bat_runs") or 0)
            totals[1] += int(ball.get("faced") or 0)
        totals[2] += int(dismissed)
        if bowling:
            totals[3] += int(bool(ball.get("bowler_wicket")))
            totals[4] += int(ball.get("conceded") or 0)
            totals[5] += int(bool(ball.get("legal")))
    if not phases or [sum(values) for values in zip(*phases.values())] != official:
        return None
    return dict(phases)


def _player_result(result, side, winner):
    if not side:
        return None
    if result in ("tie", "no result"):
        return result
    if result == "win" and winner:
        return "win" if side == winner else "loss"
    return None


def _bowling_family(style):
    # Unknown or unrecorded styles are NOT assumed to be medium pace.
    value = key(style)
    if any(token in value for token in ("spin", "orthodox", "chinaman", "wrist", "off break", "leg break")) or value in ("off", "leg"):
        return "spin"
    if any(token in value for token in ("pace", "fast", "medium", "seam", "swing")):
        return "pace"
    return None


def _catalogue_styles(session):
    """Read only the small catalogue projection, not full player objects.

    Historical styles are reconstructed, never represented as match snapshots.
    Names are accepted only when all matching catalogue variants agree.
    """
    from models import Player

    by_id, by_name = {}, defaultdict(set)
    for ident, name, style in session.query(Player.id, Player.name, Player.bowl_style):
        family = _bowling_family(style)
        by_id[str(ident)] = (key(name), family)
        if name:
            by_name[key(name)].add(family)

    def lookup(ident, name):
        normalized = key(name)
        if ident is not None:
            entry = by_id.get(str(ident))
            if entry is not None and entry[0] == normalized:
                return entry[1]
            return None  # do not substitute another player for a recorded ID
        families = by_name.get(normalized, set())
        if len(families) == 1:
            return next(iter(families))
        return None

    return lookup


def _matchup_family(ball, lines, lookup):
    """Snapshot first, then recorded bowler identity + catalogue if requested."""
    style = ball.get("bowler_style")
    if style:
        return _bowling_family(style), False
    team, rid = key(ball.get("opponent")), ball.get("bid")
    matches = [other for other in lines if key(other.get("team_name")) == team
               and rid is not None and str(other.get("roster_id")) == str(rid)
               and key(other.get("name")) == key(ball.get("bowler"))]
    if len(matches) == 1:
        style = matches[0].get("bowling_style")
        if style:
            return _bowling_family(style), False
    if lookup is None:
        return None, False
    ident = ball.get("bowler_id")
    if ident is None and len(matches) == 1:
        ident = matches[0].get("player_id")
    family = lookup(ident, ball.get("bowler"))
    return family, bool(family)


def _matchups(line, detail, official, lines, *, lookup=None, reconstructed=None):
    """Batting-only figures vs recorded bowling families, verified against totals."""
    if not isinstance(detail, dict) or detail.get("version") != 1:
        return None
    starts = detail.get("innings_starts") or {}
    groups = defaultdict(lambda: [0] * len(_FIELDS))
    for ball in detail.get("deliveries") or ():
        batting = _same_player(ball, "batter", line, "team")
        dismissed = bool(ball.get("wicket")) and key(ball.get("team")) == key(line.get("team_name")) and (
            key(ball.get("dismissed_batter")) == key(line.get("name")) if ball.get("dismissed_batter") else batting)
        if not (batting or dismissed):
            continue
        if not starts.get(str(ball.get("innings")), {}).get("complete"):
            return None
        family, inferred = _matchup_family(ball, lines, lookup)
        if not family:
            return None
        if inferred and reconstructed is not None:
            reconstructed.add("catalogue")
        phase = ball.get("phase")
        if phase not in PHASES:
            return None
        figures = groups[(family, phase)]
        if batting:
            figures[0] += int(ball.get("bat_runs") or 0)
            figures[1] += int(ball.get("faced") or 0)
        figures[2] += int(dismissed)
    if not groups or [sum(value[i] for value in groups.values()) for i in range(3)] != official[:3]:
        return None
    return {f"{family}:{phase}": values for (family, phase), values in groups.items()}


def _duel_matchups(line, official, lines, lookup, reconstructed):
    """Legacy per-bowler encounters can recover full-innings splits only.

    The duel counters exclude run-outs and may differ on old extras handling;
    accept them only when runs, balls and dismissals reconcile exactly.
    """
    if lookup is None:
        return None
    encounters = next((other.get("player_duels") for other in lines
                       if isinstance(other.get("player_duels"), list)), [])
    groups = defaultdict(lambda: [0] * len(_FIELDS))
    for encounter in encounters:
        batter = encounter.get("batter") or {}
        bowler = encounter.get("bowler") or {}
        if key(batter.get("team")) != key(line.get("team_name")) or key(batter.get("name")) != key(line.get("name")):
            continue
        if batter.get("roster_id") is not None and line.get("roster_id") is not None and str(batter["roster_id"]) != str(line["roster_id"]):
            continue
        family, inferred = _matchup_family(dict(bowler=bowler.get("name"), bowler_id=bowler.get("player_id"),
            bid=bowler.get("roster_id"), opponent=bowler.get("team"), bowler_style=bowler.get("bowl_style")), lines, lookup)
        if not family:
            return None
        values = groups[family]
        for index, field in enumerate(("runs", "balls", "dismissals")):
            values[index] += int(encounter.get(field) or 0)
    if not groups or [sum(value[i] for value in groups.values()) for i in range(3)] != official[:3]:
        return None
    reconstructed.add("duels")
    return {f"{family}:all": values for family, values in groups.items()}


def _players(lines, result, winner, sides, user_sides, *, phases, name=None, team_names=None,
             home=None, first=None, stage=None, captains=None, matchup_lookup=None):
    detail = next((line["record_detail"] for line in lines if line.get("record_detail")), None)
    from services import tournament_service as ts
    full = ts._aggregate_player_stats([(None, lines)])
    players = []
    for line in lines:
        player_name = line.get("name")
        if not player_name or (name and key(player_name) != name):
            continue
        official = [int(line.get(field) or 0) for field in _FIELDS]
        if not (any(official) or line.get("batted") or line.get("bowled")):
            continue
        side = sides.get(key(line.get("team_name"))) or user_sides.get(str(line.get("user_id")))
        opponents = [label for ident, label in (team_names or {}).items() if ident != side]
        opponent = opponents[0] if side in (team_names or {}) and len(opponents) == 1 else None
        batting_first = line.get("batting_first")
        if not isinstance(batting_first, bool):
            batting_first = side == first if first is not None and side is not None else None
        captain = line.get("was_captain")
        if captain is not True:
            evidence = (captains or {}).get(side)
            if evidence:
                rid, pid = evidence
                if rid is not None and line.get("roster_id") is not None:
                    captain = str(rid) == str(line["roster_id"])
                elif pid is not None and line.get("player_id") is not None:
                    captain = str(pid) == str(line["player_id"])
                else:
                    captain = None
        provenance = set()
        matchups = _matchups(line, detail, official, lines, lookup=matchup_lookup,
                             reconstructed=provenance)
        if matchups is None and matchup_lookup is not None:
            matchups = _duel_matchups(line, official, lines, matchup_lookup, provenance)
        players.append(dict(
            name=player_name, player_id=line.get("player_id"), team=line.get("team_name"),
            venue_side=("home" if side == home else "away") if home is not None and side is not None else None,
            innings_role=("defend" if batting_first else "chase") if batting_first is not None else None,
            stage=stage, captain=captain, matchups=matchups,
            matchup_reconstructed=bool(matchups is not None and provenance),
            opponent=opponent, result=_player_result(result, side, winner), totals=official,
            full=full.get(ts.player_identity(line)),
            phases=_phase_stats(line, detail, official) if phases else None,
        ))
    return players


def live_matches(session, tournament_id, *, phases, name=None, matchup_lookup=None, fielding=False, fielding_search=None, fielding_only=False, totals_only=False):
    """``totals_only`` leaves out what needs the deliveries: phases and matchups."""
    from services import scorecard_lines
    from models import CaptainMatchPerformance, Match, TournamentMatch, TournamentTeam

    names = dict(session.query(TournamentTeam.id, TournamentTeam.name)
                 .filter_by(tournament_id=tournament_id))
    captain_map = defaultdict(dict)
    for cap in session.query(CaptainMatchPerformance).filter_by(tournament_id=tournament_id):
        if cap.evidence_available:
            captain_map[cap.source_match_id][cap.tournament_team_id] = (cap.captain_roster_id, cap.captain_player_id)
    fixtures = (session.query(TournamentMatch, Match.pitch_type, Match.batting_first_id).options(defer(TournamentMatch.scorecard_json))
                .outerjoin(Match, Match.id == TournamentMatch.match_id)
                .filter(TournamentMatch.tournament_id == tournament_id,
                        TournamentMatch.status == "completed",
                        TournamentMatch.scorecard_json.isnot(None))
                .order_by(TournamentMatch.id).all())
    matches = []
    for (match, played_pitch, batting_first_id), raw in zip(fixtures, scorecard_lines.texts(session, [row[0] for row in fixtures])):
        batted_first = None
        try:
            card = scorecard_lines.card(raw or "[]")
        except ValueError:
            card = None
        if not card or not card["lines"]:
            continue
        if name and not fielding and not any(key(line.get("name")) == name for line in card["lines"]):
            continue  # the player wasn't in this match, so there is nothing to open it for
        if totals_only or fielding_only:
            lines, batted_first = card["lines"], card["batted_first"]
        else:
            lines = [line for line in _json(raw, list) or []
                     if isinstance(line, dict)]
        ids = (match.team1_id, match.team2_id)
        sides = {key(names[tid]): tid for tid in ids if tid in names and names[tid]}
        user_sides = {str(uid): tid for uid, tid in
                      zip((match.host_user_id, match.target_user_id), ids) if uid is not None}
        result = key((match.result_type or "").replace("_", " "))
        if not result:
            if key(match.result_text) in ("no result", "abandoned"):
                result = "no result"
            elif match.winner_team_id is not None:
                result = "win"
            else:
                result = "tie"
        winner = match.winner_team_id if match.winner_team_id in ids else None
        first = None
        if batting_first_id is not None:
            # Match.batting_first_id is a user id; resolve using the actual
            # scorecard user/team mapping, not fixture order or current roster.
            first_sides = {sides.get(key(line.get("team_name"))) for line in lines
                           if str(line.get("user_id")) == str(batting_first_id)}
            first_sides.discard(None)
            if len(first_sides) == 1:
                first = next(iter(first_sides))
        if first is None:
            if batted_first is None:
                detail = next((line.get("record_detail") for line in lines if isinstance(line.get("record_detail"), dict)), {})
                batted_first = {ball.get("team") for ball in detail.get("deliveries", []) if ball.get("innings") == 1}
            first_sides = {sides.get(key(team)) for team in batted_first}
            first_sides.discard(None)
            if len(first_sides) == 1:
                first = next(iter(first_sides))
        players = [] if fielding_only else _players(lines, result, winner, sides, user_sides, phases=phases, name=name,
                           team_names={tid: names[tid] for tid in ids if tid in names},
                           home=match.home_team_id if match.home_team_id in ids else None,
                           first=first, stage=match.stage,
                           captains=captain_map.get(match.match_id or -match.id, {}), matchup_lookup=matchup_lookup)
        field_rows = None
        if fielding:
            context = {key(names[side]): dict(
                opponent=names.get(next((tid for tid in ids if tid != side), None)),
                result=_player_result(result, side, winner),
                venue_side=("home" if side == match.home_team_id else "away") if match.home_team_id in ids else None,
                innings_role=("defend" if side == first else "chase") if first is not None else None,
                stage=match.stage) for side in ids if side in names}
            field_rows = [row for row in scorecard_lines.fielding(raw, context)
                          if (not name or key(row["name"]) == name) and (not fielding_search or fielding_search in key(row["name"]))]
        if players or field_rows or fielding:
            pitch = lines[0].get("played_pitch") or played_pitch or match.pitch_type
            item = dict(pitch=key(pitch), players=players,
                        when=(match.completed_at.isoformat() if match.completed_at else None))
            if fielding:
                item["fielding_players"] = field_rows
            matches.append(item)
    return matches


def saved_matches(session, saved, *, phases, name=None, require_opponents=False, require_context=False, matchup_lookup=None, fielding=False, fielding_search=None, fielding_only=False):
    from models import LeagueRecordConfig, LeagueSeason, Match

    matches = _json(saved.player_match_stats_json, list)
    required = ({"opponent", "full"} if require_opponents else set()) | (
        {"venue_side", "innings_role", "stage", "captain", "matchups"} if require_context else set())
    if matches is not None and (not fielding or all("fielding_players" in match for match in matches)) and all(required.issubset(player)
                for match in matches for player in match.get("players", [])):
        if matchup_lookup is None or all(player.get("matchups") is not None
                for match in matches for player in match.get("players", [])
                if not name or key(player.get("name")) == name):
            return matches
    legacy_matches = matches

    # League Seasons also archived full scorecards before player splits existed.
    evidence = (session.query(LeagueRecordConfig.archive_json)
                .join(LeagueSeason, LeagueSeason.id == LeagueRecordConfig.season_id)
                .filter(LeagueSeason.stats_season_id == saved.id,
                        LeagueRecordConfig.archive_json.isnot(None))
                .order_by(LeagueSeason.id).first())
    old_matches = _json(evidence[0], list) if evidence else None
    if old_matches is None:
        return legacy_matches
    match_ids = {m["match_id"] for m in old_matches if m.get("match_id")}
    pitches = dict(session.query(Match.id, Match.pitch_type).filter(Match.id.in_(match_ids)))
    results = (_json(saved.franchise_results_json, dict) or {}).get("matches", [])
    by_fixture = {result["fixture_id"]: result for result in results}
    matches = []
    for match in old_matches:
        sides = {key(match.get(side)): key(match.get(side)) for side in ("team1", "team2")
                 if match.get(side)}
        official = by_fixture.get(match.get("fixture_id"), {})
        winner = key(official.get("winner") or match.get("winner"))
        result = key((official.get("result") or "").replace("_", " "))
        if not result:
            if winner in sides:
                result = "win"
            elif key(match.get("result")) in ("match tied", "tie", "tied"):
                result = "tie"
            elif key(match.get("result")) in ("no result", "abandoned"):
                result = "no result"
        lines = [line for line in match.get("lines") or [] if isinstance(line, dict)]
        detail = next((line.get("record_detail") for line in lines if isinstance(line.get("record_detail"), dict)), {})
        first_sides = {key(ball.get("team")) for ball in detail.get("deliveries", []) if ball.get("innings") == 1}
        first_sides &= set(sides)
        first = next(iter(first_sides)) if len(first_sides) == 1 else None
        home = key(official.get("home_team"))
        players = [] if fielding_only else _players(lines, result, winner if winner in sides else None,
                           sides, {}, phases=phases, name=name,
                           team_names={key(match[side]): match[side] for side in ("team1", "team2") if match.get(side)},
                           home=home if home in sides else None, first=first, stage=official.get("stage") or match.get("stage"),
                           matchup_lookup=matchup_lookup)
        field_rows = None
        if fielding:
            from services import statstour_fielding
            names = {key(match[side]): match[side] for side in ("team1", "team2") if match.get(side)}
            context = {side: dict(opponent=next((label for other, label in names.items() if other != side), None),
                result=_player_result(result, side, winner),
                venue_side=("home" if side == home else "away") if home in sides else None,
                innings_role=("defend" if side == first else "chase") if first is not None else None,
                stage=official.get("stage") or match.get("stage")) for side in sides}
            field_rows = statstour_fielding.project(lines, name=name, search=fielding_search, context=context)
        if players or field_rows or (fielding and lines):
            pitch = lines[0].get("played_pitch") or pitches.get(match.get("match_id"))
            item = dict(pitch=key(pitch), players=players, when=official.get("when"))
            if fielding:
                item["fielding_players"] = field_rows
            matches.append(item)
    return matches or legacy_matches


@dataclass
class Split:
    matches: int = 0
    runs: int = 0
    faced: int = 0
    outs: int = 0
    wickets: int = 0
    conceded: int = 0
    legal: int = 0

    def add_match(self, lines):
        self.matches += 1
        for runs, faced, outs, wickets, conceded, legal in lines:
            self.runs += runs
            self.faced += faced
            self.outs += outs
            self.wickets += wickets
            self.conceded += conceded
            self.legal += legal


class Report:
    def __init__(self):
        self.total = Split()
        self.groups = defaultdict(Split)
        self.unavailable_matches = 0
        self.unavailable_seasons = 0

    def add_season(self, matches, name, filters):
        """Roll up each requested split, counting a fixture once in the total."""
        season = Split()
        if matches is None:
            self.unavailable_seasons += 1
            return season
        results, pitches, phases = filters
        for match in matches:
            pitch = match["pitch"]
            if pitches and pitch and pitch not in pitches:
                continue
            groups = defaultdict(list)
            unknown = False
            for player in match["players"]:
                if key(player["name"]) != name:
                    continue
                result = player["result"]
                if results and result and result not in results:
                    continue
                if (pitches and not pitch) or (results and not result):
                    unknown = True
                    continue
                prefix = (result if results else None, pitch if pitches else None)
                if not phases:
                    groups[prefix + (None,)].append(player["totals"])
                    continue
                if player["phases"] is None:
                    unknown = True
                    continue
                for phase in phases:
                    values = player["phases"].get(phase)
                    if values is not None:
                        groups[prefix + (phase,)].append(values)
            self.unavailable_matches += int(unknown)
            for group, lines in groups.items():
                self.groups[group].add_match(lines)
            if groups:
                totals = [line for lines in groups.values() for line in lines]
                self.total.add_match(totals)
                season.add_match(totals)
        return season


def group_labels(filters):
    for group in product(*(values or (None,) for values in filters)):
        yield group, " · ".join(labels[value] for labels, value in
                                zip((RESULTS, PITCH_NAMES, PHASES), group) if value)


def career_match_evidence(session, tour, row, *, filters=None):
    """Opponent/recent figures from recorded matches only; never infer opponents.

    Old archives without team/identity metadata are reported as missing coverage.
    Names are scoped to the linked competition, and no aliases are guessed.
    """
    from models import StatsSeason, Tournament
    from services import season_archive as archive
    from services.tournament_service import CareerStats
    from types import SimpleNamespace

    filtered = filters is not None and any(filters)
    phases = bool(filtered and filters[2])
    opponents = {}
    recent = []
    missing = 0
    missing_seasons = 0
    refs = dict.fromkeys([archive.tour_ref(tour.id), *archive.effective_refs(session, tour)])
    for ref in refs:
        kind, ident = archive._parse_ref(ref)
        source = session.get(Tournament if kind == "t" else StatsSeason, ident)
        if source is None:
            continue
        matches = (live_matches(session, ident, phases=phases, name=key(row.name), totals_only=not phases)
                   if kind == "t" else saved_matches(session, source, phases=phases, name=key(row.name), require_opponents=True))
        if matches is None:
            missing_seasons += 1
            continue
        for match in matches:
            grouped = defaultdict(list)
            for player in match.get("players", []):
                if key(player.get("name")) != key(row.name):
                    continue
                pid = getattr(row, "player_id", None)
                if pid is not None and player.get("player_id") != pid:
                    if player.get("player_id") is None:
                        missing += 1
                    continue
                opponent = player.get("opponent")
                if not opponent:
                    missing += 1
                    continue
                grouped[opponent].append(player)
            for opponent, players in grouped.items():
                if filtered:
                    report = Report()
                    report.add_season([{**match, "players": players}], key(row.name), filters)
                    missing += report.unavailable_matches
                    if not report.total.matches:
                        continue
                    sub = report.total
                    figures = [(sub.runs, sub.faced, sub.outs, sub.wickets, sub.conceded, sub.legal)]
                else:
                    figures = [player["totals"] for player in players]
                entry = opponents.setdefault(key(opponent), (opponent, Split()))
                summary = entry[1]
                summary.add_match(figures)
                if not hasattr(summary, "full_stats"):
                    summary.full_stats = CareerStats(row.name)
                    summary.full_matches = 0
                if not filtered and all(isinstance(player.get("full"), dict) for player in players):
                    for player in players:
                        summary.full_stats.add(SimpleNamespace(**player["full"]))
                    summary.full_matches += 1
                    summary.full_stats.matches = summary.full_matches
                if match.get("when"):
                    stat = Split()
                    stat.add_match(figures)
                    recent.append((match["when"], source.name, opponent, stat))
    recent.sort(key=lambda item: item[0], reverse=True)
    return sorted(opponents.values(), key=lambda item: (-item[1].matches, item[0].casefold())), recent[:5], missing, missing_seasons
