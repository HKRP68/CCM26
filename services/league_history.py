"""Read-only competition history: use recorded fixtures, standings and honours."""
import json
from collections import Counter, defaultdict

from services import league_season_service as LS
from services import league_records as LR
from services import franchise_rivalry as FR
from services import player_stat_splits as splits
from services import statstour_advanced as A


def sources(session, series):
    """Only explicit members of this series, not the active tour's link graph."""
    out, seen = [], set()
    for season in LS.seasons(session, series):
        live = LS.season_tournament(session, season)
        saved = LS.season_saved(session, season) if live is None else None
        source = live or saved
        if source is None:
            continue
        identity = ("t", live.id) if live else ("s", saved.id)
        if identity in seen:
            continue
        seen.add(identity)
        out.append((identity[0], source, season.season_no))
    return out


def snapshot(session, season):
    tour = LS.season_tournament(session, season)
    if tour:
        return FR.tournament_snapshot(session, tour.id)
    saved = LS.season_saved(session, season)
    try:
        value = json.loads(saved.franchise_results_json or "null") if saved else None
    except (ValueError, TypeError):
        value = None
    return value if isinstance(value, dict) and isinstance(value.get("teams"), list) and isinstance(value.get("matches"), list) else None


def manifests(session, series):
    out = []
    for season in LS.seasons(session, series):
        snap = snapshot(session, season)
        if snap is None:
            # Standings can establish franchise participation, not individual results.
            teams = {r["name"] for r in LR.standings_view(session, season) if r.get("name")}
            teams.update(r.team_name for r in LS.season_rows(session, season) if r.team_name)
            teams.update((LS.honours(season).get(award) or {}).get("team") for award in ("champion","runner_up"))
            teams.discard(None)
            teams.discard("")
            aliases = [{"name": t} for t in sorted(teams)]
        else:
            aliases = snap["teams"]
        out.append(dict(season=season, snapshot=snap, teams=aliases))
    return out


def resolver(manifest, query):
    return FR._resolve([dict(snapshot={"teams": entry["teams"]}) for entry in manifest], query)


def franchise_history(session, manifest, query):
    key, name = resolver(manifest, query)
    history, wins, losses, ties, nr = [], 0, 0, 0, 0
    titles = finals = qualified = playoff_known = 0
    results_covered = 0
    batting, bowling = Counter(), Counter()
    streak, best_streak = 0, 0
    streak_covered = 0
    for entry in manifest:
        season, snap = entry["season"], entry["snapshot"]
        if not any(FR._key(t.get("name")) == key for t in entry["teams"]):
            continue
        honours = LS.honours(season)
        champion = FR._key((honours.get("champion") or {}).get("team"))
        runner = FR._key((honours.get("runner_up") or {}).get("team"))
        titles += int(champion == key)
        finals += int(key in (champion, runner))
        games = [m for m in (snap or {}).get("matches", []) if key in
                 (FR._key(m.get("team1")), FR._key(m.get("team2")))]
        w = sum(m.get("result") == "win" and FR._key(m.get("winner")) == key for m in games)
        l = sum(m.get("result") == "win" and FR._key(m.get("winner")) != key for m in games)
        t = sum(m.get("result") == "tie" for m in games)
        n = sum(m.get("result") == "no_result" for m in games)
        if snap is not None:
            results_covered += 1
            if games and all(m.get("when") for m in games):
                streak_covered += 1
                streak = 0  # record a within-season streak, not cross-season guesses
                for m in sorted(games,key=lambda m:(m["when"],m.get("fixture_id") or 0)):
                    streak = streak+1 if m.get("result")=="win" and FR._key(m.get("winner"))==key else 0
                    best_streak=max(best_streak,streak)
            wins += w
            losses += l
            ties += t
            nr += n
        stage = any(splits.key(m.get("stage")).replace("_", " ") in A._KNOCKOUT for m in games)
        any_playoffs = any(splits.key(m.get("stage")).replace("_", " ") in A._KNOCKOUT
                           for m in (snap or {}).get("matches", []))
        if snap is not None and champion and any_playoffs:
            playoff_known += 1
            qualified += int(stage)
        appearances=set()
        for row in LS.season_rows(session, season):
            if FR._key(row.team_name) == key:
                if row.name:
                    appearances.add(row.name)
                if row.bat_runs:
                    batting[row.name] += row.bat_runs
                if row.bowl_wickets:
                    bowling[row.name] += row.bowl_wickets
        table = LR.standings_view(session, season)
        position = next((i for i, row in enumerate(table, 1) if FR._key(row.get("name")) == key), None)
        history.append(dict(season=season.season_no, title=champion == key,
                            final=key in (champion, runner), rank=position,
                            wins=w if snap is not None else None, losses=l if snap is not None else None,
                            ties=t if snap is not None else None, nr=n if snap is not None else None,
                            playoff=stage if any_playoffs and champion else None,
                            players=sorted(appearances,key=str.casefold)))
    played = wins + losses + ties + nr
    return dict(name=name, seasons=len(history), titles=titles, finals=finals,
                played=played, wins=wins, losses=losses, ties=ties, nr=nr,
                win_rate=100*wins/played if played else None, results_covered=results_covered,
                qualified=qualified, playoff_known=playoff_known, history=history,
                streak=best_streak if streak_covered else None, streak_covered=streak_covered,
                runs=batting.most_common(1), wickets=bowling.most_common(1))


def meetings(manifest, a, b):
    a, b = resolver(manifest, a), resolver(manifest, b)
    if a[0] == b[0]:
        raise ValueError("Choose two different franchises.")
    matches = [m for entry in manifest for m in (entry["snapshot"] or {}).get("matches", [])
               if {FR._key(m.get("team1")), FR._key(m.get("team2"))} == {a[0], b[0]}]
    return FR._tally(matches, a[0], b[0])


def season_metrics(session, season):
    """Do not estimate delivery-based metrics from aggregate-only scorecards."""
    snap = snapshot(session, season)
    games = LR.evidence(session, season)
    matches = (snap or {}).get("matches", [])
    innings = runs = legal = faced = boundaries = wickets = drops = 0
    drop_innings = chase_known = chase_won = complete_matches = complete_match_wickets = 0
    for game in games:
        analytics = game.get("analytics") or {}
        if analytics.get("invalid_reason"):
            continue
        events = analytics.get("deliveries") or []
        groups = defaultdict(list)
        for ball in events:
            if isinstance(ball, dict):
                groups[str(ball.get("innings"))].append(ball)
        lines = game.get("lines") or []
        detail = next((r.get("record_detail") for r in lines if isinstance(r.get("record_detail"), dict)), {})
        starts = detail.get("innings_starts") or {}
        # Require the full innings total to agree with the official innings
        # score, so resumed/partial deliveries are not called full coverage.
        observed_wickets = {}
        for inn, balls in groups.items():
            total = sum(int(e.get("team_runs") or 0) for e in balls)
            official = game.get("runs1" if inn == "1" else "runs2") if inn in ("1", "2") else None
            if not starts.get(inn, {}).get("complete") or official is None or total != official:
                continue
            innings += 1
            runs += total
            legal += sum(bool(e.get("legal")) for e in balls)
            faced += sum(int(e.get("faced") or 0) for e in balls)
            boundaries += sum(e.get("bat_runs") in (4, 6) and bool(e.get("faced")) for e in balls)
            inn_wickets = sum(bool(e.get("wicket")) for e in balls)
            wickets += inn_wickets
            observed_wickets[inn] = inn_wickets
            if all("dropped_catch" in e for e in balls):
                drop_innings += 1
                drops += sum(bool(e["dropped_catch"]) for e in balls)
            if inn == "2" and game.get("winner") and balls[0].get("team") and isinstance(game.get("runs1"), int) and official != game["runs1"]:
                chase_known += 1
                chase_won += int(official > game["runs1"] and FR._key(game["winner"]) == FR._key(balls[0]["team"]))
        if set(observed_wickets) == {"1","2"}:
            complete_matches += 1
            complete_match_wickets += sum(observed_wickets.values())
    return dict(teams=len(snap["teams"]) if snap is not None else len(LR.standings_view(session, season)) or None,
                matches=len(matches) if snap is not None else None,
                super_overs=sum(bool(m.get("super_over")) for m in matches) if snap is not None else None,
                simulated=sum(bool(m.get("simulated")) for m in matches) if snap is not None else None,
                innings=innings, avg=runs/innings if innings else None,
                rr=runs*6/legal if legal else None,
                boundary=100*boundaries/faced if faced else None,
                wickets=wickets/innings if innings else None,
                match_wickets=complete_match_wickets/complete_matches if complete_matches else None,
                complete_matches=complete_matches,
                drops=drops if drop_innings else None, drop_innings=drop_innings,
                chase_won=chase_won, chase_known=chase_known)


def awards(session, series, key=None):
    rows = []
    for season in reversed(LS.seasons(session, series)):
        for award, h in LS.honours(season).items():
            if not isinstance(h, dict) or (key and award != key):
                continue
            who = h.get("player") or h.get("team")
            if who:
                rows.append((f"S{season.season_no}", award.replace("_", " ").title(), who,
                             str(h.get("value") if h.get("value") is not None else "—")))
    return rows


def best_xi(session, series):
    """Official selections, not a synthetic all-time XI."""
    rows = []
    for season in reversed(LS.seasons(session, series)):
        names = (LS.honours(season).get("best_xi") or {}).get("players") or []
        if names:
            rows.append((f"S{season.season_no}", [str(n) for n in names]))
    return rows


def ownership(session, series):
    """Stored per-season assignments, not a transfer log; never expose IDs."""
    from models import TournamentTeam, AuctionFranchise
    result = []
    for season in reversed(LS.seasons(session, series)):
        tour = LS.season_tournament(session, season)
        entries = {}
        auction = LS.season_auction(session, season)
        if auction:
            for team in session.query(AuctionFranchise).filter_by(season_id=auction.id):
                if team.owner_name:
                    entries[FR._key(team.name)] = (team.name, team.owner_name, "Auction assignment")
        if tour:
            for team in session.query(TournamentTeam).filter_by(tournament_id=tour.id):
                if team.owner_name:
                    entries[FR._key(team.name)] = (team.name, team.owner_name, "Tournament assignment")
        result.extend((f"S{season.season_no}", *entry) for entry in entries.values())
    return result


def captains(session, series, team=None):
    """Rank recorded player captains, not franchise managers or current XI."""
    from models import CaptainMatchPerformance, TournamentMatch, TournamentTeam
    tally = defaultdict(lambda: [0, 0])
    for season in LS.seasons(session, series):
        tour = LS.season_tournament(session, season)
        if tour:
            team_ids = ({row.id for row in session.query(TournamentTeam).filter_by(tournament_id=tour.id)
                         if FR._key(row.name)==FR._key(team)} if team else None)
            fixtures = {m.match_id or -m.id: m for m in session.query(TournamentMatch)
                        .filter_by(tournament_id=tour.id, status="completed")}
            for cap in session.query(CaptainMatchPerformance).filter_by(tournament_id=tour.id):
                fixture = fixtures.get(cap.source_match_id)
                if not cap.evidence_available or not cap.captain_name or fixture is None:
                    continue
                if (team_ids is not None and cap.tournament_team_id not in team_ids) or cap.tournament_team_id not in (fixture.team1_id, fixture.team2_id):
                    continue
                record = tally[(cap.captain_player_id, cap.captain_name)]
                record[0] += 1
                record[1] += int(fixture.winner_team_id == cap.tournament_team_id)
        else:
            for game in LR.evidence(session, season):
                seen = set()
                for row in game.get("lines") or []:
                    if row.get("was_captain") is not True or not row.get("name") or not row.get("team_name"):
                        continue
                    if team and FR._key(row["team_name"])!=FR._key(team):
                        continue
                    ident = (row.get("player_id"), row["name"])
                    if ident in seen:
                        continue
                    seen.add(ident)
                    record = tally[ident]
                    record[0] += 1
                    record[1] += int(FR._key(game.get("winner")) == FR._key(row["team_name"]))
    return sorted(((name, p, w) for (_, name), (p, w) in tally.items()), key=lambda r: (-r[2], -r[1], r[0]))


def fielding(session, series, number=None):
    from services import statstour_fielding as F
    records, covered, total, drops, missing = [], 0, 0, 0, 0
    for kind, source, n in sources(session, series):
        if number is not None and n != number:
            continue
        matches = (splits.live_matches(session, source.id, phases=False, fielding=True, fielding_only=True)
                   if kind == "t" else splits.saved_matches(session, source, phases=False, fielding=True, fielding_only=True))
        if matches is None or not any("fielding_players" in m for m in matches):
            missing += 1
        for match in matches or []:
            players = match.get("fielding_players") or []
            total += 1
            covered += int(any(p.get("groups") for p in players))
            drops += int(any(any(b.get("field_observed") and b.get("drop_complete")
                                  for b in p.get("groups", {}).values()) for p in players))
            records.extend({**p, "season": f"S{n}", "when": match.get("when")} for p in players)
    return F.rank_boards(records), dict(matches=total, evidence=covered, drops=drops, missing_seasons=missing)
