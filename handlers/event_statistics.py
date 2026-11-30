"""Rich Telegram controls for Live Event boards, profiles and scorecards."""

from math import ceil

from services import event_rich as E, event_studio_stats as stats, rich_message as R
from services import t20_championship_rich as boards
from services.t20_championship_stats import overs
from services.miniapp_buttons import miniapp_button


STAGES = (None, "league", "playoff")
CONTROLLERS = (None, "human", "ai")
STAGE_LABELS = ("All stages", "League stage", "Playoffs")
CONTROLLER_LABELS = ("All managers", "Human-managed", "AI-managed")


VIEWS = {
    "stats": ("Tournament Statistics", "b", "runs"),
    "bowl": ("Tournament Statistics", "b", "wkts"),
    "player": ("Player Statistics", "l", "runs"),
    "teamsstats": ("Team Statistics", "u", "runs"),
    "records": ("Tournament Records", "r", "runs"),
}


def render_section(db, user, private, button, event_id, section, *, query=None, search_key=None):
    _, tab, board = VIEWS[section]
    return render(db, user, private, button, event_id, board=board, tab=tab, query=query, search_key=search_key)


def _pager(index, size, total, button):
    last = max(0, ceil(total / size) - 1)
    index = min(max(0, index), last)
    return index, ([button("Previous", index - 1)] if index else []) + (
        [button("Next", index + 1)] if index < last else [])


def _details(title, blocks):
    return R.details(R.bold(title), blocks)


def _panel(blocks, keyboard):
    # Classic Bot API also supports independent expandable blockquotes.
    fallback = []
    for block in blocks:
        if block["type"] == "details":
            from services.rich_message_html import inline

            body = E.compatibility_html(block["blocks"])
            fallback.append(f'<b>{inline(block["summary"])}</b>\n<blockquote expandable>{body}</blockquote>')
        elif block["type"] != "photo" or block["photo"]["media"].startswith(("http://", "https://")):
            fallback.append(E.compatibility_html([block]))
    return "\n".join(fallback), [row for row in keyboard if row], blocks


def _scorecard(card, part, controls):
    blocks = [E.title(f'{card["home"]} v {card["away"]}'),
              R.paragraph(R.bold(card["result_text"])), E.label("Player of the Match", card.get("potm_name") or "—"),
              E.grid(["Team", "Score", "Overs", "Extras"],
                     [[inn["bat_team"], f'{inn["runs"]}/{inn["wickets"]}', inn["overs"], inn.get("extras")]
                      for inn in card["innings"]])]
    if card.get("partial"):
        blocks.append(R.paragraph("Some scorecard details are unavailable for this fixture."))
    keyboard = []
    count = len(card["innings"])
    for index, innings in enumerate(card["innings"], 1):
        label = innings.get("label") or f"Innings {index}"
        keyboard.append([controls(label, index), controls(f"Over history {index}", index + count)])
        if part not in (index, index + count):
            continue
        blocks.append(R.heading(innings["bat_team"], 3))
        for section in innings["sections"]:
            if (section["title"] == "Over History") != (part == index + count):
                continue
            table = E.grid(section["columns"], section["rows"]) if section["rows"] else R.paragraph(section["empty"])
            if section["title"] in ("Batting", "Bowling", "Over History"):
                blocks.extend([R.heading(section["title"], 4), table])
            else:
                blocks.append(_details(section["title"], [table]))
    return blocks, keyboard


def _team_board(matches, names, selected, teams, page, nav):
    summaries = stats.team_summaries(matches, names, **selected)
    index, pager = _pager(page, 8, len(summaries), lambda label, n: nav(label, "u", n))
    rows, keyboard = [], []
    for side, figures in summaries[index * 8:(index + 1) * 8]:
        scored, conceded = figures["scored"], figures["conceded"]
        rows.append([names[side], figures["played"], figures["wins"], figures["ties"],
                     scored["runs"], overs(scored["balls"]) if scored["balls"] is not None else None,
                     conceded["runs"], overs(conceded["balls"]) if conceded["balls"] is not None else None,
                     conceded["wickets"]])
        if not selected["team"]:
            keyboard.append([nav(E.name(names[side], 52), "u", team=teams.index(side))])
    if rows:
        table = E.grid(["Team", "P", "W", "T", "Runs", "Overs faced", "Conceded", "Overs bowled", "Wkts"], rows)
        blocks = [table]
    else:
        blocks = [R.paragraph("No completed fixtures match these team filters.")]
    if selected["team"]:
        keyboard.append([nav("Team player leaderboards"), nav("All teams", "u", team=0)])
    keyboard.append(pager)
    return blocks, keyboard


def _record_board(totals, innings, nav):
    blocks, keyboard = [], []
    for group in boards.GROUPS:
        rows, buttons = [], []
        for key, cat in stats.CATEGORIES.items():
            if cat.group != group:
                continue
            leaders = stats.ranked(key, totals, innings, limit=1)
            if leaders:
                player = leaders[0]
                rows.append([cat.label, player["name"], player["team_name"], cat.value(player)])
                buttons.append(nav(cat.label, category=key))
        if rows:
            blocks.append(R.details(R.bold(group), [E.grid(["Record", "Player", "Team", "Value"], rows)],
                                    is_open=group == "Batting"))
            keyboard.extend(buttons[i:i + 2] for i in range(0, len(buttons), 2))
    if not blocks:
        blocks.append(R.paragraph("Tournament records appear after completed fixtures have recorded player statistics."))
    return blocks, keyboard


def render(db, user, private, button, event_id, *, board="runs", team_index=0, scope_code="00",
           tab="b", value="0", query=None, fixture_back=None, search_key=None):
    view = stats.scope(db, user, event_id)
    if view.private and not private:
        link = miniapp_button("Open your event", f"events_{event_id}", is_private=False)
        return E.panel([R.paragraph("Open your private tournament in the Mini App or a private chat.")],
                       [[link]] if link else [])
    teams = [None, *view.config["snapshot"]]
    if not 0 <= team_index < len(teams) or len(scope_code) != 2 or not set(scope_code) <= {"0", "1", "2"}:
        raise ValueError("Choose statistics filters from the current menu.")
    stage_index, controller_index = map(int, scope_code)
    selected = stats.filters(view, team=teams[team_index], stage=STAGES[stage_index], controller=CONTROLLERS[controller_index])
    cat = stats.CATEGORIES.get(board)
    if not cat:
        raise ValueError("Choose a statistics category.")

    def nav(label, tab="b", ref="0", *, category=board, team=team_index, code=scope_code):
        return button(label, "es", user.telegram_id, event_id, category, team, code, tab, ref)

    home = button("Home", "panel", user.telegram_id, event_id, "home", 0)
    label = {"l": "Player Statistics", "p": "Player Statistics",
             "r": "Tournament Records", "u": "Team Statistics"}.get(tab, "Tournament Statistics")
    title = f"{view.event.name} · {label}"
    team_names = {key: side["name"] for key, side in view.config["snapshot"].items()}
    team_label = team_names.get(selected["team"], "All teams")
    summary = " · ".join((team_label, STAGE_LABELS[stage_index], CONTROLLER_LABELS[controller_index]))
    keyboard = []
    blocks = [E.title(title), R.paragraph(summary)]

    if tab in ("s", "h"):
        ref, _, page = value.partition(".")
        card = stats.fixture_card(db, view, int(ref))
        def score_nav(title, unit):
            if fixture_back:
                player, _, player_page = fixture_back.partition(".")
                return button(title, "ep", user.telegram_id, format(event_id, "x"), format(int(ref), "x"),
                              unit, player, team_index, scope_code, player_page or 0)
            return nav(title, tab, f"{ref}.{unit}")

        blocks, keyboard = _scorecard(card, int(page or 1), score_nav)
        back = nav("Back to fixtures", "x") if tab == "h" else (
            button("Back to fixtures", "panel", user.telegram_id, event_id, "fxdone", 0) if not view.legacy_team
            else nav("Back to fixtures", "x"))
        if fixture_back:
            back = nav("Back to player", "p", fixture_back)
        return _panel(blocks, [*keyboard, [back, home]])

    if tab == "x":
        fixtures = [(fixture, template) for fixture, _, template, card in stats.scoped_matches(db, view)
                    if (not selected["stage"] or template["stage"] == selected["stage"]) and any(
                        (not selected["team"] or selected["team"] == side) and
                        (not selected["controller"] or selected["controller"] == control)
                        for side, control in card["controllers"].items())]
        page, pager = _pager(int(value), 8, len(fixtures), lambda text, index: nav(text, "x", index))
        for fixture, template in fixtures[page * 8:(page + 1) * 8]:
            matchup = f'{team_names[fixture.home]} v {team_names[fixture.away]}'
            keyboard.append([nav(f'View Scorecard · R{template["round"]} · {E.name(matchup, 40)}', "h", fixture.id)])
        blocks.append(R.heading("Completed fixtures", 3))
        if not fixtures:
            blocks.append(R.paragraph("No completed fixtures match these filters."))
        return _panel(blocks, [*keyboard, pager, [nav("Back"), home]])

    if tab == "t":
        target, _, requested = value.partition(".")
        if target not in ("b", "u", "r"):
            target, requested = "b", value  # menus sent before views had individual filters
        page, pager = _pager(int(requested or 0), 12, len(teams),
                             lambda text, index: nav(text, "t", f"{target}.{index}"))
        ref = f"{target}.{page}"
        blocks.append(R.heading("Filter statistics", 3))
        keyboard.extend([
            [nav(label, "t", ref, code=f"{index}{controller_index}")
             for index, label in enumerate(STAGE_LABELS)],
            [nav(label, "t", ref, code=f"{stage_index}{index}")
             for index, label in enumerate(CONTROLLER_LABELS)],
        ])
        choices = list(enumerate(teams))[page * 12:(page + 1) * 12]
        keyboard.extend([[nav(E.name(team_names.get(team, "All teams"), 38), "t", ref, team=index)
                          for index, team in choices[i:i + 2]] for i in range(0, len(choices), 2)])
        return _panel(blocks, [*keyboard, pager, [nav("Apply filters", target),
                                                  nav("Reset", target, team=0, code="00")], [home]])

    matches = list(stats.scoped_matches(db, view))
    if tab == "u":
        body, keyboard = _team_board(matches, team_names, selected, teams, int(value), nav)
        return _panel([*blocks, *body], [*keyboard, [nav("Filters", "t", "u.0"), nav("Leaderboards"), home]])

    totals, history, innings = stats.aggregate(matches, **selected)
    if tab == "r":
        body, keyboard = _record_board(totals, innings, nav)
        return _panel([*blocks, *body], [*keyboard, [nav("Filters", "t", "r.0"), nav("Leaderboards"), home]])

    if tab in ("l", "p"):
        ref, _, requested = value.partition(".")
        found = stats.select_players(totals, query or "")
        player = next((row for row in totals if row["slug"] == ref), None) if tab == "p" else (
            found[0] if query and len(found) == 1 else None)
        if tab == "p" and player is None:
            raise ValueError("This player has no recorded appearances with these filters.")
        if player:
            _, image, has_local = stats.player_media(db, player["player_id"])
            blocks.extend([R.heading(player["name"], 3),
                           R.paragraph(f'{player["team_name"]} · {player["version"] or "—"} · {player["matches"]} matches')])
            if image:
                blocks.insert(1, E.photo(image))
            if (image and not image.startswith(("http://", "https://"))
                    or not image and has_local):
                keyboard.append([button("Player image", "ei", user.telegram_id, event_id, player["slug"])])
            games = list(reversed(history[player["slug"]]))
            page, pager = _pager(int(requested or 0), 5, len(games),
                                 lambda text, index: nav(text, "p", f'{player["slug"]}.{index}'))
            honours = stats.player_honours(db, view, matches, player["slug"])
            blocks.extend(_details(section["title"], [boards._pairs_table(section["rows"], section["title"])])
                          for section in stats.profile_sections(player, honours))
            recent, shown = games[:5], games[page * 5:(page + 1) * 5]
            for heading, items in (("Recent Form", recent), ("Match-by-Match Performance", shown)):
                blocks.append(_details(heading, [E.grid(stats.HISTORY_COLUMNS, [stats.history_cells(m, team_names) for m in items])]))
            keyboard.extend([[button(f'View Scorecard · R{game["round"]} v {E.name(team_names[game["opponent"]], 30)}',
                                     "ep", user.telegram_id, format(event_id, "x"), format(game["id"], "x"), 1,
                                     player["slug"], team_index, scope_code, page)] for game in shown])
            return _panel(blocks, [*keyboard, pager, [nav("Back", "l"), nav("Leaderboards"), home]])

        page, pager = _pager(int(ref or 0), 10, len(found),
                             lambda text, index: nav(text, "l", f"{index}~{search_key}" if search_key else index))
        blocks.extend([R.heading("Find a player", 3),
                       R.paragraph([R.code(f"/eventplayer {event_id} PLAYER NAME"), " searches by name."])])
        if query and not found:
            blocks.append(R.paragraph(f'No player matches “{query}” in this tournament. Try part of the name, '
                                      'or choose another joined tournament.'))
        elif query:
            blocks.append(R.paragraph(f'{len(found)} matches for “{query}”'))
        elif not found:
            blocks.append(R.paragraph("Player profiles appear after fixtures are completed."))
        keyboard = [[nav(E.name(f'{row["name"]} · {row["team_name"]} · {row["version"] or "—"}', 52),
                         "p", row["slug"])] for row in found[page * 10:(page + 1) * 10]]
        return _panel(blocks, [*keyboard, pager, [nav("Search by name", "q"), nav("Back"), home]])

    ranked = stats.ranked(board, totals, innings)
    second = min(max(0, int(value)), 1) and len(ranked) > boards.BOARD_OPEN
    start = boards.BOARD_OPEN if second else 0
    shown = ranked[start:boards.BOARD_LIMIT if second else boards.BOARD_OPEN]
    blocks.append(R.heading(cat.label, 3))
    if shown:
        blocks += [R.paragraph(R.bold(f"Ranks {start + 1}–{start + len(shown)}")),
                   R.table(boards._rank_cells(cat, shown, start=start + 1), bordered=True, striped=True, compact=True)]
    else:
        blocks.append(R.paragraph("No recorded players qualify for this board."))
    if cat.note:
        blocks.append(R.footer(cat.note))
    if any(card.get("partial") for _, _, _, card in matches):
        blocks.append(R.footer("Some historical scorecard details are unavailable."))
    groups = [(name, next(key for key, item in stats.CATEGORIES.items() if item.group == name))
              for name in boards.GROUPS]
    buttons = [nav(name, category=key) for name, key in groups]
    keyboard.extend([buttons[:2], buttons[2:]])
    categories = [nav(item.label, category=key) for key, item in stats.CATEGORIES.items() if item.group == cat.group]
    keyboard.extend(categories[i:i + 3] for i in range(0, len(categories), 3))
    if len(ranked) > boards.BOARD_OPEN:
        keyboard.append([nav("Ranks 1–10", ref=0) if second else nav("Ranks 11–25", ref=1)])
    keyboard.extend([[nav("Filters", "t"), nav("Player search", "l")],
                     [nav("Team stats", "u"), nav("Records", "r")], [nav("Scorecards", "x"), home]])
    return _panel(blocks, keyboard)
