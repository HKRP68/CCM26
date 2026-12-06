"""Shared feature-gated read interfaces for Telegram and the Mini App."""

from services import cl_tournament_view, tournament_history as history, tournament_intelligence as intel
from services import tournament_pulse, tournament_scenarios, tournament_webapp

VIEW_FEATURE = {
    "hub": "hub", "mine": "hub", "table": "hub", "live": "hub", "pending": "hub",
    "results": "hub", "leaders": "hub", "squad": "hub",
    "qualification": "qualification", "nrr": "qualification",
    "player": "history", "compare": "history", "analytics": "analytics", "form": "analytics",
    "legacy": "legacy", "final": "legacy", "report": "media",
    "scout": "analytics", "finishers": "analytics",
}


def find_team(session, tour, actor, query):
    if not query:
        mine = intel.owned_team_ids(session, tour, actor)
        if len(mine) == 1:
            return next(team for team in tour.teams if team.id in mine)
        raise ValueError("Specify a team when you represent multiple teams or are following as a spectator.")
    team, candidates = cl_tournament_view.find_team(session, tour.id, query)
    if not team:
        if candidates:
            raise ValueError("Several teams match. Choose " + ", ".join(row.name for row in candidates[:8]) + ".")
        raise ValueError("No matching team in this tournament.")
    return team


def get(session, tour, config, actor, view, query="", args=None):
    if not intel.enabled(config, VIEW_FEATURE.get(view)):
        raise ValueError("This tournament has not enabled that view.")
    args = args or {}
    if view == "hub":
        return intel.hub(session, tour, actor)
    if view in ("mine", "live", "pending", "results"):
        return intel.fixture_list(session, tour, view, actor)
    if view == "table":
        return {"tables": intel.tables(session, tour)}
    if view == "leaders":
        return intel.leaders(session, tour)
    if view in ("qualification", "nrr", "squad"):
        team = find_team(session, tour, actor, query)
        if view == "qualification":
            payload = tournament_scenarios.calculate(session, tour, team, top=args.get("top"),
                                                       fixture_id=args.get("fixture_id"), outcome=args.get("outcome"))
        elif view == "nrr":
            payload = tournament_scenarios.defending_margin(session, tour, team, args.get("fixture_id"),
                                                             args.get("runs"), args.get("balls"))
        else:
            payload = {"players": tournament_webapp.team_roster(session, tour, team.id)}
        return {"team": team.name, **payload}
    if view == "player":
        if not query:
            raise ValueError("Enter a player name, #card ID or name | version.")
        return history.player(session, tour, query, season=args.get("season"), current=args.get("current") is True)
    if view == "compare":
        left, _, right = query.partition(" | ")
        if not left or not right:
            raise ValueError("Enter two player names separated by |.")
        return {"players": [history.player(session, tour, name) for name in (left, right)]}
    if view == "scout":
        if not query.isdecimal() or not 1 <= int(query) <= 100:
            raise ValueError("Enter a rating cutoff between 1 and 100.")
        cutoff = int(query)
        players = []
        for team in tour.teams:
            players.extend({"team": team.name, **row}
                           for row in (tournament_webapp.team_roster(session, tour, team.id) or [])
                           if row["rating"] is not None and row["rating"] < cutoff)
        return {"cutoff": cutoff, "players": sorted(players, key=lambda row: (-row["rating"], row["name"]))[:12]}
    if view in ("analytics", "form", "finishers"):
        return history.analytics(session, tour, config)
    if view in ("final", "legacy"):
        seasons = history.legacy(session, tour)
        if view == "final":
            seasons = [row for row in seasons if row["ref"] == query or f"s{row['season_no']}" == query.casefold()]
        return {"seasons": seasons}
    return tournament_pulse.report(session, tour)
