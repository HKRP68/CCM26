"""Rich Telegram screens for Event Studio enrollment."""
from services import event_rich as E, rich_message as R
from services import event_studio_cricket as cricket, event_studio_objectives as goals
from services import event_studio_missions as missions, event_studio_rules as rules

MODES = {
    "solo": ("Solo", "Pick your team. AI plays the other teams."),
    "multi": ("Play with Friends", "Pick your team, then invite friends to take the others. AI plays any team nobody takes."),
    "tournament_team": ("Tournament Team", "Play the campaign with a published franchise squad."),
    "own_roster": ("Own Roster", "Replace a franchise’s squad with your eligible player cards."),
}
LESSONS = (
    ("Choose an event and team", "Pick the event you want to play and the franchise you want to manage."),
    ("Play fixtures and complete objectives", "Open your Tournament Hub to find the next match and track your objectives."),
    ("Earn stars, rewards and championships", "Complete objectives to earn stars, claim milestone rewards and play for the title."),
)


def rewards(config):
    from services.event_studio_items import previews

    rows = []
    for milestone in config["milestones"][:3]:
        items = previews(config, milestone) if config.get("inventory_snapshot") else {}
        rows.append([milestone["stars"], E.assets(milestone.get("free"), items.get("free", [])),
                     E.assets(milestone.get("diamond"), items.get("diamond", []))])
    if rows:
        return R.details("Featured rewards", [E.grid(["Stars", "Free", "Diamond"], rows)], is_open=True)
    rewards = config.get("rewards") or {}
    prizes = [E.assets(bundle) for bundle in rewards.values() if isinstance(bundle, dict)
              and all(isinstance(value, int) for value in bundle.values()) and any(bundle.values())]
    return E.label("Featured rewards", " · ".join(dict.fromkeys(prizes)) or "Check the event’s Rewards screen")


def calendar(config, now, limit=8):
    """The matches still to come of a real series, so a player sees them before joining."""
    from services import event_studio_series as series
    from services.event_studio_schedule import utc_instant

    rows = series.calendar(config, config.get("real_results"))
    coming = [row for row in rows if utc_instant(row["opens_at"], config["timezone"]) >= now] or rows[-1:]
    if not coming:
        return []
    table = [[f'{E.name(row["home"], 20)} v {E.name(row["away"], 20)}', E.date(row["opens_at"], config["timezone"]),
              row["venue"] or "—"] for row in coming[:limit]]
    blocks = [E.grid(["Match", "Opens", "Stadium"], table)]
    if coming[limit:]:
        blocks.append(R.paragraph(f"and {len(coming) - limit} more"))
    return [R.details("Schedule", blocks, is_open=True)]


def available_teams(config):
    keys = [team["key"] for team in config["teams"]]
    return keys[:1] if config["kind"] != "live" or config["schedule"]["preset"] == "survival" else keys


def squad_average(team):
    ratings = [player["rating"] for player in team["squad"] if player.get("rating") is not None]
    return f"{sum(ratings) / len(ratings):.1f} OVR" if ratings else "—"


def team_screen(event, config, key, *, screen, mode):
    team = config["snapshot"][key]
    blocks = [E.title(team["name"])]
    if team.get("logo_url"):
        blocks.insert(0, E.photo(team["logo_url"]))
    blocks.extend([E.label("Average squad rating", squad_average(team)),
                   E.label("Squad", f'{len(team["squad"])} players')])
    if mode == "own_roster":
        blocks.append(R.paragraph(f"Your Playing XI will replace {team['name']}’s squad."))
    if screen == "squad":
        squad = [[E.name(row["name"], 34), row["category"], row["rating"]] for row in team["squad"]]
        blocks.append(E.grid(["Player", "Role", "OVR"], squad[:11]))
        if squad[11:]:
            blocks.append(R.details("More squad members", [E.grid(["Player", "Role", "OVR"], squad[11:])]))
    elif screen == "info":
        blocks.extend([E.label("Event", event.name), E.label("Match format", config["format"])])
        venue = team.get("home_venue")
        if venue:
            blocks.append(E.label("Home venue", venue))
    return blocks


def review(event, config, key, mode, entry):
    team = config["snapshot"].get(key)
    count = sum(key in (row["home"], row["away"]) for row in config["fixtures"]) if team else None
    track = "own_roster" if mode == "own_roster" else "tournament_team"
    difficulty = cricket.difficulty(config, track).replace("_plus", "++").title()
    blocks = [E.title("Confirm enrollment"), E.label("Event", event.name),
              E.label("Franchise", team["name"] if team else "Assigned at enrollment"),
              E.label("Participation", MODES[mode][0]), E.label("Match format", config["format"]),
              E.label("Matches", f"{count} scheduled for this franchise" if count is not None
                      else f'{len(config["fixtures"])} on the published schedule'),
              E.label("Entry", entry or "Free"), E.label("AI difficulty", difficulty),
              rewards(config), R.footer("Enrollment · Review")]
    if mode == "own_roster":
        blocks.append(R.paragraph(f"Your squad will replace {team['name']}’s published squad."))
    return blocks


def welcome(event, config, key, *, lobby=False):
    team = config["snapshot"][key]
    blocks = [E.title(f"Welcome, {team['name']}"), E.label("Tournament", event.name)]
    if team.get("logo_url"):
        blocks.insert(0, E.photo(team["logo_url"]))
    fixture = next((row for row in config["fixtures"] if key in (row["home"], row["away"])), None)
    if fixture:
        labels = [config["snapshot"][side]["name"] for side in (fixture["home"], fixture["away"])]
        blocks.append(E.label("First fixture", " vs ".join(labels)))
    if goals.tournament(config):
        objectives = goals.active_rows(config)
        first = next(iter(objectives), None)
        objective = (first.get("title") or goals.METRICS[first["metric"]]) if first else None
    else:
        effective = rules.fixture_rules(config, fixture["key"], team=key) if fixture else config
        first = next(iter(effective["objectives"]), None)
        objective = missions.title(first) if first else None
    blocks.append(E.label("First objective", objective or "Complete your first fixture"))
    if lobby:
        blocks.append(R.paragraph("Registration is open. Your fixture becomes playable at kickoff."))
    blocks.extend([rewards(config), R.footer("Enrollment complete")])
    return blocks
