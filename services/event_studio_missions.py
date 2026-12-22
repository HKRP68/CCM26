"""Fixture and campaign missions for personal Live Events.

All progress comes from official match state or immutable personal results.
No client-supplied scores are accepted.
"""
from collections import Counter
import re

# title, maximum threshold
MATCH = {
    "player_runs": ("Player runs", 600), "player_wickets": ("Player wickets", 10),
    "batter_runs": ("Any batter scores", 600), "bowler_wickets": ("Any bowler takes wickets", 10),
    "powerplay_runs": ("Powerplay runs", 600), "death_runs": ("Death-over runs", 600),
    "partnership": ("Highest partnership", 600), "sixes": ("Hit sixes", 200),
    "restrict": ("Restrict opponents to at most", 600), "win_balls_left": ("Win with balls remaining", 300),
    "economy": ("Bowler concedes at most (full quota)", 600),
    "dismiss_under": ("Dismiss opponent below", 600),
    "allrounder": ("Same player runs and wickets", 600),
    "powerplay_no_wickets": ("Lose no wickets in the powerplay", 1),
    "finisher_runs": ("Batter at No. 6 or lower scores", 600),
    "chase_runs": ("Score runs (capped at chase target)", 600),
}
PLAYER = {"player_runs", "player_wickets", "dismiss_under"}
EVENT = {
    "beat": "Defeat specified opponents", "runs": "Total team runs", "player_runs": "Player total runs",
    "player_wickets": "Player total wickets", "single_batter_runs": "Runs by one batter",
    "single_bowler_wickets": "Wickets by one bowler", "win_streak": "Consecutive wins",
    "sixes": "Total sixes", "centuries": "Individual centuries", "different_fifties": "Different players scoring 50+",
    "beat_all": "Beat every scheduled opponent", "three_star_matches": "Three-star matches",
    "undefeated": "Complete every match undefeated",
}
PRESETS = {
    "T20": {"easy": (140, 4), "medium": (170, 7), "hard": (200, 12)},
    "ODI": {"easy": (220, 4), "medium": (275, 7), "hard": (330, 12)},
}


def preset(fmt, level):
    total, sixes = PRESETS[fmt][level]
    return [{"key": "win", "threshold": 1}, {"key": "chase_runs", "threshold": total},
            {"key": "sixes", "threshold": sixes}]


def title(row):
    from services.event_studio_rules import OBJECTIVES
    key = row["key"]
    if key in PLAYER:
        label = {"player_runs": "Runs by", "player_wickets": "Wickets by", "dismiss_under": "Dismiss below target"}[key]
        return f'{label} {row["player_name"]}'
    if key == "allrounder":
        return f'One player takes {row["wickets"]}+ wickets and scores runs'
    return OBJECTIVES[key][0]


def describe(row):
    return {**row, "title": title(row),
            "comparator": "<" if row["key"] == "dismiss_under" else
            "<=" if row["key"] in ("restrict", "economy") else ">="}


def validate_match(row, config):
    from services.event_studio_rules import integer
    key = row["key"]
    if config["kind"] != "live" or config.get("objective_scope") != "fixture":
        raise ValueError("Advanced match missions require a fixture-scored personal campaign.")
    fields = {"key", "threshold", "min_balls"}
    if key in PLAYER:
        fields |= {"player_id", "player_name"}
        integer(row.get("player_id"), "Player card ID", 1, 2147483647)
        if not isinstance(row.get("player_name"), str) or not 1 <= len(row["player_name"]) <= 120:
            raise ValueError("Choose a player from the imported squad.")
    if key == "allrounder":
        fields.add("wickets")
        integer(row.get("wickets"), "All-rounder wickets", 1, 10)
    if key == "win_balls_left" and row["threshold"] >= (300 if config["format"] == "ODI" else 120):
        raise ValueError("Balls remaining must be less than the innings length.")
    if set(row) - fields:
        raise ValueError(f"{key}: unsupported mission fields.")


def game_values(assignments, state, team, won, final, balls, total_balls):
    """Match objectives are independently scored, including on a loss."""
    current_own = state.get("bat_team_id") == team
    second = state.get("innings", 1) == 2
    own_prefix = "" if current_own else "inn1_" if second else None
    opp_prefix = "inn1_" if current_own and second else "" if not current_own else None
    def side(prefix):
        if prefix is None:
            return {}, [], 0, 0
        stats = state.get(prefix + "bat_stats", {})
        xi = state.get(prefix + "bat_xi", [])
        return stats, xi, state.get("total_runs" if not prefix else "inn1_runs", 0), balls if not prefix else state.get("inn1_balls", 0)
    bat, xi, runs, bat_balls = side(own_prefix)
    opp, opp_xi, opp_runs, opp_balls = side(opp_prefix)
    bowl = state.get(opp_prefix + "bowl_stats", {}) if opp_prefix is not None else {}
    bowl_xi = state.get(opp_prefix + "bowl_xi", []) if opp_prefix is not None else []
    def card_stats(players, stats):
        return {p["player_id"]: stats.get(str(p["roster_id"]), {}) for p in players if "player_id" in p}
    bats, bowls, opponents = card_stats(xi, bat), card_stats(bowl_xi, bowl), card_stats(opp_xi, opp)
    own_innings = (2 if second else 1) if current_own else 1 if second else None
    delivery = [d for d in state.get("record_deliveries", []) if d.get("innings") == own_innings]
    phase = lambda name: [d for d in delivery if d.get("phase") == name]
    pp = phase("powerplay")
    death = phase("death")
    pp_balls = sum(bool(d.get("legal")) for d in pp)
    pp_size = 60 if total_balls == 300 else 36
    partnerships = state.get(own_prefix + "partnership_history", []) if own_prefix is not None else []
    stand = max([p.get("runs", 0) for p in partnerships] + [state.get("partnership_runs", 0) if current_own else 0])
    order = {}
    for d in delivery:
        for p in d.get("pair", []):
            rid = str(p.get("rid"))
            order.setdefault(rid, len(order)+1)
    results = []
    for row in assignments:
        key, threshold = row["key"], row["threshold"]
        pid = row.get("player_id")
        ready = True
        comparator = ">="
        if key == "win":
            measured = int(won)
        elif key in ("runs", "chase_runs"):
            measured = runs
            if key == "runs" and final and won and current_own and second and threshold > runs:
                ready = False
            if key == "chase_runs" and current_own and second and state.get("target"):
                threshold = min(threshold, state["target"])
        elif key == "boundaries":
            measured = sum(p.get("fours", 0)+p.get("sixes", 0) for p in bat.values())
        elif key == "wickets":
            measured = sum(p.get("wickets", 0) for p in bowl.values())
        elif key == "player_runs":
            measured = bats.get(pid, {}).get("runs", 0)
        elif key == "player_wickets":
            measured = bowls.get(pid, {}).get("wickets", 0)
        elif key == "batter_runs":
            measured = max((p.get("runs", 0) for p in bat.values()), default=0)
        elif key == "bowler_wickets":
            measured = max((p.get("wickets", 0) for p in bowl.values()), default=0)
        elif key == "sixes":
            measured = sum(p.get("sixes", 0) for p in bat.values())
        elif key in ("powerplay_runs", "death_runs"):
            measured = sum(d.get("team_runs", 0) for d in (pp if key == "powerplay_runs" else death))
        elif key == "partnership":
            measured = stand
        elif key == "restrict":
            measured, comparator = opp_runs, "<="
            ready = final and opp_prefix is not None
        elif key == "win_balls_left":
            measured = max(0, total_balls - bat_balls) if final and won and current_own and second else 0
        elif key == "economy":
            eligible = [p.get("runs", 0) for p in bowl.values() if p.get("balls", 0) >= total_balls // 5]
            measured, comparator = min(eligible, default=0), "<="
            ready = bool(eligible) and final
        elif key == "dismiss_under":
            line = opponents.get(pid, {})
            measured, comparator = line.get("runs", 0), "<"
            ready = bool(line.get("out"))
        elif key == "allrounder":
            measured = max((p.get("runs", 0) for pid, p in bats.items()
                            if bowls.get(pid, {}).get("wickets", 0) >= row["wickets"]), default=0)
        elif key == "powerplay_no_wickets":
            measured = int(bool(pp) and not any(d.get("wicket") for d in pp))
            ready = pp_balls >= pp_size
        elif key == "finisher_runs":
            measured = max((p.get("runs", 0) for rid, p in bat.items() if order.get(str(rid), 0) >= 6), default=0)
        else:
            raise ValueError(f"Unknown mission {key}")
        met = ready and (measured >= threshold if comparator == ">=" else
                         measured <= threshold if comparator == "<=" else measured < threshold)
        sufficient = (opp_balls if key in ("wickets", "player_wickets", "bowler_wickets") else bat_balls) >= row.get("min_balls", 0)
        results.append({**row, "title": title(row), "threshold": threshold, "measured": measured,
                        "comparator": comparator, "met": met,
                        "status": "met" if met else "missed" if sufficient and ready else "not_applicable"})
    return results


def validate_events(config):
    from services.event_studio_rules import integer, _validate_bundle
    rows = config.get("event_missions", [])
    if not isinstance(rows, list) or len(rows) > 20:
        raise ValueError("Choose up to 20 event missions.")
    if rows and (config["kind"] != "live" or config.get("objective_scope") != "fixture"):
        raise ValueError("Event missions require a personal fixture-scored campaign.")
    if not rows:
        return
    keys = {team["key"] for team in config["teams"]}
    seen = set()
    for row in rows:
        if not isinstance(row, dict) or set(row)-{"id","key","target","team","opponents","reward","player_id","player_name"}:
            raise ValueError("Invalid event mission.")
        ident, key = row.get("id"), row.get("key")
        if not isinstance(ident, str) or not re.fullmatch(r"[a-z0-9_-]{1,32}", ident) or ident in seen or key not in EVENT:
            raise ValueError("Use a unique mission ID and supported goal.")
        seen.add(ident)
        integer(row.get("target"), "Mission target", 1, 100000)
        if "team" in row and row["team"] not in keys:
            raise ValueError("Choose an imported team for the mission.")
        if key in ("player_runs", "player_wickets"):
            integer(row.get("player_id"), "Mission player ID", 1, 2147483647)
            if "team" not in row or not isinstance(row.get("player_name"), str) or not 1 <= len(row["player_name"]) <= 120:
                raise ValueError("A named event mission needs the player's imported team.")
        elif "player_id" in row or "player_name" in row:
            raise ValueError("Player fields require a named player mission.")
        if key == "beat":
            opponents = row.get("opponents")
            if not isinstance(opponents, list) or not opponents or any(x not in keys for x in opponents) or len(set(opponents)) != len(opponents):
                raise ValueError("Choose distinct opponents from the league.")
            if row.get("team") in opponents or row["target"] != len(opponents):
                raise ValueError("A team cannot beat itself.")
        elif "opponents" in row or (key in ("beat_all","undefeated") and row["target"] != 1):
            raise ValueError("Invalid event mission target.")
        _validate_bundle(row.get("reward", {}))


def event_progress(config, team, rows):
    """rows: official (game, result) pairs in calendar order, including unplayed games."""
    personal = [(g,r) for g,r in rows if team in (g.home,g.away)]
    # A missing/failed/forfeited fixture breaks a streak. AI-v-AI results are ignored.
    wins, scheduled, runs, wickets = set(), set(), Counter(), Counter()
    streak = best = centuries = sixes = perfect = team_runs = 0
    fifties = set()
    # Locked playoff slots may still add a personal match. A finished league
    # stage alone is not evidence that the campaign is undefeated.
    bracket_pending = any((g.home is None or g.away is None) and r is None for g, r in rows)
    undefeated = bool(personal) and not bracket_pending
    for game, result in personal:
        opponent = game.away if game.home == team else game.home
        scheduled.add(opponent)
        valid = result is not None and result.kind == "completed"
        if valid and result.winner == team:
            wins.add(opponent)
            streak += 1
            best = max(best, streak)
        else:
            streak = 0
        undefeated = undefeated and valid and result.winner in (team, None)
        if not valid:
            continue
        perfect += result.detail.get("stars", 0) == 3
        team_runs += sum(i["runs"] for i in result.detail.get("innings", []) if i["team"] == team)
        for line in result.detail.get("performance", []):
            pid = line["player_id"]
            bat, bowl = line.get("batting", {}), line.get("bowling", {})
            score = bat.get("runs", 0)
            runs[pid] += score
            wickets[pid] += bowl.get("wickets", 0)
            sixes += bat.get("sixes", 0)
            centuries += score >= 100
            if score >= 50:
                fifties.add(pid)
    values = {"runs":team_runs, "single_batter_runs":max(runs.values(),default=0), "single_bowler_wickets":max(wickets.values(),default=0),
              "win_streak":best, "sixes":sixes, "centuries":centuries, "different_fifties":len(fifties),
              "beat_all":int(bool(scheduled) and wins >= scheduled), "three_star_matches":perfect,
              "undefeated":int(undefeated)}
    goals = []
    for row in config.get("event_missions", []):
        if row.get("team", team) != team or team in row.get("opponents", []):
            continue
        key = row["key"]
        if key == "beat":
            measured = len(wins.intersection(row["opponents"]))
        elif key in ("player_runs", "player_wickets"):
            measured = (runs if key == "player_runs" else wickets)[row["player_id"]]
        else:
            measured = values[key]
        label = EVENT[key]
        if key in ("player_runs", "player_wickets"):
            label = f'{row["player_name"]} total {"runs" if key == "player_runs" else "wickets"}' 
        if key == "beat":
            names = {t["key"]:t["name"] for t in config["teams"]}
            label = "Beat " + ", ".join(names[k] for k in row["opponents"])
        goals.append({**row,"title":label,"measured":measured,"met":measured >= row["target"]})
    return goals


def validate_published(config, frozen):
    """Check named targets against the exact frozen squads and fixture participants."""
    def check(rows, team, opponent):
        for row in rows:
            if row["key"] in PLAYER:
                side = opponent if row["key"] == "dismiss_under" else team
                if side not in frozen or row["player_id"] not in {p["player_id"] for p in frozen[side]["squad"]}:
                    raise ValueError(f'{row["player_name"]}: mission player no longer belongs to the correct squad.')
    if any(row["key"] in PLAYER for row in config["objectives"]):
        raise ValueError("Assign named players to a specific team and fixture.")
    for fixture in config["fixtures"]:
        override = config["fixture_overrides"].get(fixture["key"], {})
        home, away = fixture["home"], fixture["away"]
        if any(row["key"] in PLAYER for row in override.get("objectives", [])):
            raise ValueError("Assign named players to a specific team and fixture.")
        for team, goals in override.get("objectives_by_team", {}).items():
            if team not in (home, away):
                raise ValueError("Team mission is assigned to a team outside its fixture.")
            check(goals, team, away if team == home else home)
    # Restrict explicit beat lists to real, scheduled opponents for that team.
    for mission in config.get("event_missions", []):
        if mission["key"] in ("player_runs", "player_wickets"):
            if mission["player_id"] not in {p["player_id"] for p in frozen[mission["team"]]["squad"]}:
                raise ValueError("Named event mission player is no longer in the selected squad.")
        if mission["key"] != "beat" or "team" not in mission:
            continue
        team = mission["team"]
        opponents = {f["away"] if f["home"] == team else f["home"] for f in config["fixtures"]
                     if team in (f["home"], f["away"])}
        if not set(mission["opponents"]) <= opponents:
            raise ValueError("A beat mission includes opponents outside the team's schedule.")



def catalog(config):
    teams = {t["key"]: t["name"] for t in config["teams"]}
    result = []
    for row in config.get("event_missions", []):
        key = row["key"]
        label = EVENT[key]
        if key == "beat":
            label = "Beat " + ", ".join(teams[k] for k in row["opponents"])
        elif key in ("player_runs", "player_wickets"):
            label = f'{row["player_name"]} total {"runs" if key == "player_runs" else "wickets"}'
        result.append({**row, "title": label, "team_name": teams.get(row.get("team"))})
    return result
