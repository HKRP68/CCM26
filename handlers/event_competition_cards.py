"""Structured Telegram screens for canonical Solo and Multiplayer Live Events."""

from collections import defaultdict
from math import ceil
from types import SimpleNamespace

from services import event_rich as E, rich_message as R
from services.event_studio_award_media import LABELS
from services.event_studio_objectives import METRICS


FIXTURE_FILTERS = {
    "fixtures": ("My fixtures", lambda row: row["personal"]),
    "fxall": ("All fixtures", lambda row: True),
    "fxnext": ("Upcoming", lambda row: row["result"] is None),
    "fxdone": ("Completed", lambda row: row["result"] is not None),
    "fxleague": ("League stage", lambda row: row["stage"] == "league"),
    "fxplay": ("Playoffs", lambda row: row["stage"] == "playoff"),
}


def _page(rows, requested, size, nav, section):
    last = max(0, ceil(len(rows) / size) - 1)
    index = min(max(0, requested), last)
    keys = []
    if index:
        keys.append(nav("Previous", section, index - 1))
    keys.append(nav(f"{index + 1}/{last + 1} · Refresh", section, index))
    if index < last:
        keys.append(nav("Next", section, index + 1))
    return rows[index * size:(index + 1) * size], keys


def _status(row):
    result = row.get("result")
    if result and result.get("winner"):
        return f'{E.name(result["winner"], 35)} won'
    if result and result["kind"] == "completed":
        return "Tied"
    return row["status"].replace("_", " ").title()


def _matchup(row):
    return f'{E.name(row.get("home") or "Qualifier")} v {E.name(row.get("away") or "Qualifier")}'


def _fixture_info(row, zone):
    facts = [
        ("Venue", row.get("venue") or "—"), ("Pitch", row.get("pitch") or "—"),
        ("Opens", E.date(row.get("opens_at"), zone)), ("Deadline", E.date(row.get("deadline"), zone)),
    ]
    if row["status"] == "in_progress" and row.get("cutoff") and row["cutoff"] != row["deadline"]:
        facts.append(("Play until", E.date(row["cutoff"], zone)))
    return facts


def _fixtures(view, section, page, controls):
    nav, button = controls.nav, controls.button
    key, matches = FIXTURE_FILTERS[section]
    fixtures = [row for row in view["fixtures"] if matches(row)]
    scoped, pager = _page(fixtures, page, 5, nav, section)
    blocks = [R.heading(key, 3)]
    controls.rows.extend([
        [nav(FIXTURE_FILTERS[x][0], x) for x in ("fixtures", "fxall", "fxnext")],
        [nav(FIXTURE_FILTERS[x][0], x) for x in ("fxdone", "fxleague", "fxplay")
         if x != "fxplay" or controls.playoffs],
    ])
    grouped = defaultdict(list)
    for row in scoped:
        grouped[row["round"]].append(row)
    names = {item["key"]: item for item in view["fixtures"]}
    for number, rows in grouped.items():
        body = []
        for row in rows:
            body.append(R.heading(_matchup(row), 5))
            body.append(E.grid(["Status", "Venue", "Pitch"], [[_status(row), row.get("venue"), row.get("pitch")]]))
            dates = _fixture_info(row, view["timezone"])[2:]
            body.append(R.paragraph(" · ".join(f"{label} {value}" for label, value in dates)))
            if section == "fxplay":
                seeds = []
                for slot in row["dependencies"]:
                    if ":" in slot:
                        method, ref = slot.split(":", 1)
                        if method in ("winner", "loser"):
                            former = names.get(ref)
                            seeds.append(f'{method.title()} of {_matchup(former) if former else ref}')
                        elif method in ("rank", "group_rank"):
                            seeds.append("League seed " + ref.replace(":", " · "))
                if seeds:
                    body.append(R.paragraph(" · ".join(seeds)))
            if row["personal"] and (row["can_start"] or row["status"] == "in_progress"
                                    or (row["result"] or {}).get("kind") == "completed"):
                controls.rows.append([button(f'Round {number} · {_matchup(row)[:32]}', "fixture", row["id"])])
        blocks.append(R.details(f"Round {number}", body, is_open=True))
    if not scoped:
        blocks.append(R.paragraph("No fixtures match this filter."))
    controls.rows.append(pager)
    return blocks


def _table(view, qualification, controls):
    board = view["standings"]
    own = view["team"]
    chances = {row["team"]: row for row in view.get("qualification") or ()}
    rows = []
    for index, row in enumerate(board, 1):
        label = E.name(row["name"], 30)
        if row["team"] == own:
            label = R.bold(label + " · You")
        rows.append([index, label, row["played"], row["won"], row["lost"], row["tied"], row["points"], f'{row["nrr"]:+.3f}'])
    if qualification:
        if not chances:
            return [R.heading("Qualification Centre"), R.paragraph("Qualification evidence is not available for this format.")]
        estimate = view.get("qualification_estimate") or {}
        entries = [[E.name(row["name"]), chances.get(row["team"], {}).get("status", "—").title(),
                    chances.get(row["team"], {}).get("max_points"),
                    estimate.get("teams", {}).get(row["team"], {}).get("percent")] for row in board]
        blocks = [R.heading("Qualification Centre"), E.grid(["Team", "Status", "Max pts", "Est. %"], entries)]
        if estimate.get("model"):
            blocks.append(R.paragraph(R.italic(estimate["model"])))
        scenario = view.get("qualification_scenario")
        if scenario:
            text = "guarantees qualification" if scenario["guaranteed"] else "depends on other results or tiebreaks"
            blocks.append(E.label("Win-out scenario", f'{scenario["wins_needed_for_scenario"]} wins · {scenario["points"]} pts · {text}'))
    else:
        blocks = [R.heading("Standings"), E.grid(["#", "Team", "P", "W", "L", "T", "Pts", "NRR"], rows)]
        more = [[E.name(row["name"], 29), row["no_result"], row["forfeited"],
                 chances.get(row["team"], {}).get("status", "—").title()] for row in board]
        blocks.append(R.details("No results, forfeits and qualification", [
            E.grid(["Team", "NR", "Forfeit", "Qualification"], more)]))
        if view.get("tour_series"):
            blocks.append(R.details("Tour series", [E.grid(["Country", "Result"], [
                [row["country"], row["winner_name"] or ("Drawn" if row["complete"] else "Upcoming")]
                for row in view["tour_series"]])]))
    if (view.get("qualification") and not qualification) or controls.playoffs:
        controls.rows.append(
            ([controls.nav("Qualification Centre", "qual")] if view.get("qualification") and not qualification else [])
            + ([controls.nav("Playoff Bracket", "fxplay")] if controls.playoffs else []))
    return blocks


def _player(view, pid):
    stats = view["statistics"]
    bat = [row for row in stats["batting"] if row["player_id"] == pid]
    bowl = [row for row in stats["bowling"] if row["player_id"] == pid]
    if not bat and not bowl:
        return [R.heading("Player statistics"), R.paragraph("No verified appearances for this player.")]
    blocks = [R.heading(E.name((bat or bowl)[0]["name"], 64))]
    for group, rows, fields in (
        ("Batting", bat, (("Matches", "matches"), ("Innings", "innings"), ("Runs", "runs"), ("Balls", "balls"),
                          ("Not outs", "not_outs"), ("Average", "average"), ("Strike rate", "strike_rate"), ("Highest", "high"),
                          ("Fours", "fours"), ("Sixes", "sixes"), ("Fifties", "fifties"), ("Centuries", "centuries"))),
        ("Bowling", bowl, (("Matches", "matches"), ("Innings", "innings"), ("Overs", "overs"),
                            ("Wickets", "wickets"), ("Runs conceded", "runs"), ("Economy", "economy"), ("Average", "average"),
                            ("Bowling strike rate", "strike_rate"), ("Maidens", "maidens"), ("Dots", "dots"))),
    ):
        for row in rows:
            values = [[text, row.get(key)] for text, key in fields]
            if group == "Bowling":
                values.append(["Best figures", "/".join(map(str, row["best"]))])
            else:
                values.append(["Boundaries", row["fours"] + row["sixes"]])
            edition = f' · {row["version"]}' if row.get("version") else ""
            blocks.append(R.details(group + edition, [E.grid(["Field", "Value"], values)], is_open=True))
    return blocks


def _stats(view, section, page, controls):
    options = [("Batting", "stats"), ("Bowling", "bowl"), ("Teams", "teamsstats"), ("Records", "records")]
    controls.rows.extend([[controls.nav(label, key) for label, key in options[:2]],
                          [controls.nav(label, key) for label, key in options[2:]]])
    if section == "player":
        return _player(view, page)
    if section == "teamsstats":
        lines, keys = _page(view["standings"], page, 8, controls.nav, section)
        controls.rows.append(keys)
        return [R.heading("League team totals"), E.grid(["Team", "Runs", "Conceded", "Wins", "Losses"],
            [[E.name(row["name"], 32), row["scored"] if row["faced"] else None,
              row["conceded"] if row["bowled"] else None, row["won"], row["lost"]] for row in lines])]
    stats = view["statistics"]
    if section == "records":
        batting, bowling = stats["batting"], stats["bowling"]
        rows = []
        if batting:
            best = max(batting, key=lambda row: row["high"])
            rows.extend([["Most runs", E.name(batting[0]["name"]), batting[0]["runs"]],
                         ["Highest score", E.name(best["name"]), best["high"]]])
        if bowling:
            best = max(bowling, key=lambda row: (row["best"][0], -row["best"][1]))
            rows.extend([["Most wickets", E.name(bowling[0]["name"]), bowling[0]["wickets"]],
                         ["Best figures", E.name(best["name"]), "/".join(map(str, best["best"]))]])
        return [R.heading("Tournament records"), E.grid(["Record", "Player", "Value"], rows) if rows else
                R.paragraph("Records appear when official player performances are available.")]
    bat = section == "stats"
    scores = stats["batting" if bat else "bowling"]
    values, keys = _page(scores, page, 7, controls.nav, section)
    for row in values:
        controls.rows.append([controls.nav(E.name(row["name"], 40), "player", row["player_id"])])
    controls.rows.append(keys)
    columns = ["Player", "Inns", "Runs", "Avg", "SR"] if bat else ["Player", "Overs", "Wkts", "Econ", "Best"]
    rows = [[E.name(row["name"], 36), row["innings"], row["runs"], row["average"], row["strike_rate"]]
            if bat else [E.name(row["name"], 36), row["overs"], row["wickets"], row["economy"],
                         "/".join(map(str, row["best"]))] for row in values]
    title = R.heading("Batting leaders" if bat else "Bowling leaders")
    if not rows:
        return [title, R.paragraph("No official performances have been recorded.")]
    blocks = [title, E.grid(columns, rows), R.paragraph(R.italic("Select a player for their complete recorded figures."))]
    if section == "stats" and view.get("leaderboard"):
        blocks.append(R.details("Tournament star leaders", [E.grid(["#", "Manager", "Stars"], [
            [item["rank"], E.name(item["name"], 30), item["stars"]] for item in view["leaderboard"][:6]])]))
    return blocks


def _objectives(view, page, controls):
    stars = view["stars"]
    data, keys = _page(stars["objectives"], page, 6, controls.nav, "objectives")
    blocks = [R.heading("Objectives"), E.label("Stars", f'{stars["earned"]} earned · {stars["unclaimed"]} ready · {stars["claimed"]} claimed')]
    if controls.private and stars["unclaimed"]:
        controls.rows.append([controls.button("Claim All Stars", "stars", view["id"])])
    for row in data:
        status = {"ready": "Ready to claim", "in_progress": "In progress"}.get(row["status"], row["status"].title())
        mode = "Progressive" if view.get("progressive_objectives") else "Tournament"
        metric = METRICS.get(row.get("metric"), "Objective")
        expiry = f' · Claim by {E.date(row["expires_at"], view["timezone"])}' if row.get("expires_at") else ""
        blocks.extend([R.heading(E.name(row["title"], 65), 5), R.paragraph([E.bar(row["progress"]),
                        f'  {row["measured"]} {row.get("comparator", "≥")} {row["target"]} · {row["stars"]} ★']),
                       R.paragraph(f'{mode} · {metric} · {status}{expiry}')])
        if controls.private and row["status"] == "ready":
            controls.rows.append([controls.button("Claim Star · " + E.name(row["title"], 28), "star", view["id"], row["id"])])
    if not data:
        blocks.append(R.paragraph("No tournament objectives are configured."))
    controls.rows.append(keys)
    return blocks


def _rewards(view, page, controls):
    road = view.get("event_pass")
    items = view["rewards"]
    milestones = road["milestones"] if road else view["milestones"]
    data, keys = _page(milestones if milestones else items, page, 5, controls.nav, "rewards")
    blocks = [R.heading("Event Pass" if road else "Rewards"), E.label("Claimed stars", view["stars"]["claimed"])]
    if view.get("tier"):
        blocks.append(E.label("Reward track", view["tier"].title()))
    if any(item["status"] == "claimable" for item in items):
        controls.rows.append([controls.button("Claim All Rewards", "wallet", view["id"])])
    if milestones:
        table = []
        by_source = {item["source"]: item for item in items}
        for milestone in data:
            preview = milestone.get("item_preview", {})
            reward = milestone.get("reward") or by_source.get(f'stars:{milestone["stars"]}')
            state = (reward["status"] if reward else milestone.get("state", "locked")).title()
            table.append([milestone["stars"], E.assets(milestone.get("free"), preview.get("free", [])),
                          E.assets(milestone.get("diamond"), preview.get("diamond", [])), state])
            if reward and reward["status"] == "claimable":
                controls.rows.append([controls.button(f'Claim {milestone["stars"]} ★ reward', "wallet", view["id"], reward["id"])])
        blocks.append(E.grid(["Stars", "Free", "Diamond", "Status"], table))
        if road:
            blocks.append(E.label("Pass closes", E.date(road["expires_at"], view["timezone"])))
    if items:
        visible = data if not milestones else [item for item in items if not item["source"].startswith(("pass:", "stars:"))][-5:]
        if visible:
            blocks.append(R.details("Earned match rewards", [E.grid(["Reward", "Status", "Claim by"],
                [[E.assets(item["assets"], item.get("items", ())), item["status"].title(),
                  E.date(item["expires_at"], view["timezone"])] for item in visible])], is_open=True))
            for item in visible:
                if item["status"] == "claimable":
                    controls.rows.append([controls.button("Claim match reward · " + str(item["id"]), "wallet", view["id"], item["id"])])
        if any(item.get("items") for item in items):
            blocks.append(R.paragraph(["Open earned packs with ", R.code("/openpack"), "."]))
    if not data:
        blocks.append(R.paragraph("Earned rewards will appear here."))
    controls.rows.append(keys)
    return blocks


def _shop(view, page, controls):
    shop = view.get("star_shop")
    blocks = [R.heading("Star Shop")]
    if not shop:
        return blocks + [R.paragraph("This event has no Star Shop.")]
    data, keys = _page(list(enumerate(shop["entries"])), page, 6, controls.nav, "shop")
    blocks.append(E.grid(["Available ★", "Claimed", "Spent"],
                         [[shop["available"], shop["claimed"], shop["spent"]]]))
    rows = []
    for index, item in data:
        name = E.name(item["name"], 37)
        label = item["label"] or (f'{item["amount"]:,} {item["kind"].replace("_", " ")}' if item["amount"] else "—")
        stock = "Unlimited" if item["remaining"] is None else item["remaining"]
        status = "Available" if item["available"] else "Locked"
        if not item["eligible"]:
            status = item["tier"].title()
        elif item["purchased"] >= item["per_user"]:
            status = "Limit reached"
        elif stock == 0:
            status = "Sold out"
        elif not item["affordable"]:
            status = "More stars needed"
        rows.append([name, label, f'{item["cost"]} ★', stock, status])
        if item["available"]:
            controls.rows.append([controls.button(f'Buy {E.name(name, 25)} · {item["cost"]} ★',
                                                 "sp", view["id"], index)])
    if rows:
        blocks.append(E.grid(["Reward", "Contents", "Price", "Stock", "Status"], rows))
    controls.rows.extend([keys, [controls.nav("Rewards", "rewards"), controls.nav("Objectives", "objectives")]])
    return blocks


def _dressing(view, page, controls):
    data = view.get("dressing_room")
    if not data:
        return [R.heading("Dressing Room"), R.paragraph("This tournament has no Dressing Room.")]
    blocks = [R.heading("Dressing Room"), R.paragraph([R.bold("Morale "), E.bar(data["morale"] / 100), f' {data["morale"]}/100'])]
    unity = data.get("unity")
    if unity is not None:
        blocks.append(R.paragraph([R.bold("Unity "), E.bar(unity / 100), f' {unity}/100']))
    else:
        blocks.append(E.label("Unity", "Awaiting consecutive recorded lineups"))
    blocks.append(E.grid(["Fan support", "Reputation", "Recent form"],
                         [[data["fan_support"], data["reputation"], " ".join(row["result"] for row in data["recent"]) or "—"]]))
    players, keys = _page(data["players"], page, 6, controls.nav, "dressing")
    controls.rows.append(keys)
    for row in players:
        values = [("Appearances", row["appearances"]), ("Recent runs", row["runs"]), ("Recent wickets", row["wickets"]),
                  ("Strike rate", row["strike_rate"]), ("Economy", row["economy"]),
                  ("Fatigue · weighted workload", row["workload"]), ("Matches as captain", row["captained"]),
                  ("Captain performance", row["captain_impact"] if row["captained"] else None)]
        blocks.append(R.details(E.name(row["name"], 48), [E.grid(["Metric", "Value"], values)]))
    return blocks


def career(data):
    if not data:
        return [R.heading("Manager Career"), R.paragraph("Manager Career is disabled for this event.")]
    blocks = [R.heading("Manager Career"), E.label(data["rank"], f'{data["xp"]:,} Manager XP')]
    if data["next_xp"] is not None:
        floor = data["rank_xp"]
        progress = (data["xp"] - floor) / max(1, data["next_xp"] - floor)
        blocks.append(R.paragraph([E.bar(progress), f'  {max(0, data["next_xp"] - data["xp"]):,} XP to next rank']))
    for row in data["modes"]:
        blocks.append(R.details(f'{row["mode"].title()} · {row["format"]}', [E.grid(["Career", "Total"], [
            ["Matches", row["completed_matches"]], ["Wins", row["wins"]], ["Losses", row["losses"]],
            ["Win %", row["win_rate"]], ["Championships", row["titles"]], ["Stars", row["stars"]],
            ["Best winning streak", row["best_streak"]]])], is_open=True))
    if data["ratings"]:
        blocks.append(R.heading("Competitive Elo"))
        blocks.append(E.grid(["Format", "Band", "Elo", "Matches", "Status"],
            [[row["format"], row["strength_band"], row["rating"], row["games"],
              "Provisional" if row["provisional"] else "Rated"] for row in data["ratings"]]))
    return blocks


def _awards(view, controls):
    honour = view.get("honour_board") or {}
    blocks = [R.heading("Honour Board")]
    if honour.get("champion_name"):
        blocks.append(E.label("Champion", honour["champion_name"]))
    if honour.get("runner_up"):
        blocks.append(E.label("Runner-up", honour["runner_up"]))
    awards = honour.get("awards", {})
    if not awards:
        blocks.append(R.paragraph("Official honours appear when the tournament is final." if "honour_board" in view
                                  else "Honour Board is disabled for this tournament."))
    for award in ("runs", "wickets", "player_of_tournament", "player_of_final", "winning_captain", "team_of_tournament"):
        winners = awards.get(award)
        if not winners:
            continue
        title = {"runs": "Orange Cap", "wickets": "Purple Cap", "player_of_tournament": "MVP · Player of the Tournament"}.get(award, LABELS[award])
        blocks.append(R.details(title, [E.grid(["Player", "Team", "Record"],
            [[E.name(row["name"]), E.name(row["team"], 30), row["value"]] for row in winners[:11]])], is_open=award != "team_of_tournament"))
    if controls.private and view.get("dynasty_history"):
        blocks.append(R.details("Franchise history", [E.grid(["Edition", "Wins", "Played"], [
            [E.name(row["event"], 32), row["wins"], row["played"]] for row in view["dynasty_history"][:6]])]))
    if controls.private and view.get("trophies"):
        blocks.append(R.details("Trophy cabinet", [E.grid(["Edition", "Team", "Mode"], [
            [E.name(row["event"], 32), E.name(row["team"], 24), row["mode"].title()] for row in view["trophies"][:6]])]))
    if controls.private and honour.get("media_ready"):
        choices = ["champion"] if honour.get("champion_name") else []
        choices.extend(award for award in ("runs", "wickets", "player_of_tournament", "winning_captain", "team_of_tournament")
                       if award in awards)
        for index in range(0, len(choices), 2):
            controls.rows.append([controls.button("Champion graphic" if key == "champion" else
                                  {"runs": "Orange Cap graphic", "wickets": "Purple Cap graphic",
                                   "player_of_tournament": "MVP graphic", "winning_captain": "Captain graphic",
                                   "team_of_tournament": "Tournament XI graphic"}[key], "award_art", view["id"], key)
                                  for key in choices[index:index + 2]])
    return blocks


def _home(view, controls):
    own = view["my_standing"]
    rank = next(i for i, row in enumerate(view["standings"], 1) if row["team"] == view["team"])
    total = sum(row["personal"] for row in view["fixtures"])
    completed = total - view["remaining"]
    stars = view["stars"]
    blocks = [E.label(E.name(own["name"], 60), f'{view["room"]["kind"].title()} · {view["format"]}'),
              E.grid(["Position", "Points", "NRR", "Won", "Lost"], [[rank, own["points"], f'{own["nrr"]:+.3f}', own["won"], own["lost"]]]),
              R.paragraph([E.bar(completed / total if total else 0), f"  {completed}/{total} fixtures · Form {' '.join(view['form']) or '—'}"])]
    if controls.private:
        count = sum(row["status"] == "claimable" for row in view["rewards"])
        blocks.append(E.label("Objectives and rewards", f'{stars["earned"]}/{stars["maximum"]} ★ earned · {stars["unclaimed"]} ★ ready · {count} rewards available'))
    pending = [row for row in view["fixtures"] if row["personal"] and row["result"] is None]
    next_fixture = min(pending, key=lambda row: (row["status"] != "in_progress", not row["can_start"],
                                                row["opens_at"]), default=None)
    if next_fixture:
        blocks.extend([R.divider(), R.heading("Next fixture"), R.paragraph(_matchup(next_fixture)),
                       R.paragraph(" · ".join(f"{label} {value}" for label, value in _fixture_info(next_fixture, view["timezone"])[2:]))])
        if next_fixture["can_start"] or next_fixture["status"] == "in_progress":
            action = "Continue Match" if next_fixture["status"] == "in_progress" else "Play Next Match"
            controls.rows.append([controls.button(action, "fixture", next_fixture["id"])])
    controls.rows.extend([[controls.nav("Fixtures", "fixtures"), controls.nav("Standings", "table"), controls.nav("Squad", "squad")],
                          [controls.nav("Objectives", "objectives"), controls.nav("Statistics", "stats")]
                          + ([controls.nav("Rewards", "rewards")] if controls.private else [])])
    more = [(label, key) for feature, label, key in (
        ("news", "News", "news"), ("honour_board", "Awards", "history"),
        ("dressing_room", "Dressing Room", "dressing"), ("manager", "Manager Career", "manager"))
        if view.get(feature) is not None and (controls.private or key != "manager")]
    if controls.private and view.get("star_shop"):
        more.append(("Star Shop", "shop"))
    if controls.private and view.get("dynasty_history") and view.get("honour_board") is None:
        more.append(("Franchise History", "history"))
    for start in range(0, len(more), 2):
        controls.rows.append([controls.nav(label, section) for label, section in more[start:start + 2]])
    if view.get("trophy"):
        blocks.append(R.paragraph(R.bold(view["trophy"])))
    return blocks


def render(view, section, page, nav, button, *, private):
    controls = SimpleNamespace(rows=[], nav=nav, button=button, private=private,
                               playoffs=any(row["stage"] == "playoff" for row in view["fixtures"]))
    blocks = [E.title(view["name"])]
    if section in FIXTURE_FILTERS:
        body = _fixtures(view, section, page, controls)
    elif section in ("table", "qual"):
        body = _table(view, section == "qual", controls)
    elif section in ("stats", "bowl", "player", "teamsstats", "records"):
        body = _stats(view, section, page, controls)
    elif section == "objectives":
        body = _objectives(view, page, controls)
    elif section == "rewards":
        body = _rewards(view, page, controls)
    elif section == "shop":
        body = _shop(view, page, controls)
    elif section == "manager":
        body = career(view.get("manager"))
    elif section == "dressing":
        body = _dressing(view, page, controls)
    elif section == "news":
        feed = view.get("news") or {}
        body = [R.heading("Tournament News")]
        if page == 0 and view.get("banner"):
            body.append(E.photo(view["banner"]))
        for index, story in enumerate(feed.get("items", [])):
            if index:
                body.append(R.divider())
            body.extend([R.heading(E.name(story["title"], 85), 4),
                         R.paragraph(E.name(story["summary"], 230)),
                         R.footer(E.date(story["recorded_at"], view["timezone"]))])
        if not feed.get("items"):
            body.append(R.paragraph("Match reports appear when official results are recorded." if "news" in view
                                    else "Tournament News is disabled for this event."))
        controls.rows.append(([nav("Previous", "news", page - 1)] if page else []) +
                             [nav("Refresh", "news", page)] +
                             ([nav("Next", "news", page + 1)] if feed.get("has_more") else []))
    elif section == "history":
        body = _awards(view, controls)
    elif section == "squad":
        team = next(row for row in view["teams"] if row["key"] == view["team"])
        body = [R.heading(team["name"]), E.label("Squad rating", team["ovr"])]
        if team.get("crest"):
            body.append(E.photo(team["crest"]))
        data, keys = _page(team["squad"], page, 10, nav, "squad")
        body.append(E.grid(["Player", "Role", "OVR"],
                           [[E.name(row["name"]), row["category"], row["rating"]] for row in data]))
        controls.rows.append(keys)
    elif section == "claim":
        body = [R.heading("Claims"), R.paragraph("Open Objectives to claim stars or Rewards to redeem earned items.")]
        controls.rows.append([nav("Claim Stars", "objectives"), nav("Claim Rewards", "rewards")])
    else:
        body = _home(view, controls)
    if section != "home":
        controls.rows.append([nav("Home", "home")])
    else:
        controls.rows.append([nav("Refresh", "home")])
    return blocks + body, [row for row in controls.rows if row]
