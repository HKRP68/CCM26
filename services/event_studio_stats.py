"""Live Event statistics from the official fixture result in one tournament instance."""

from collections import Counter, defaultdict
from types import SimpleNamespace

from sqlalchemy import func, select

from models_events import (StudioCompetition, StudioEnrollment, StudioHonourSnapshot, StudioLobbyPolicy,
                           StudioRevision, StudioTeamPerformance)
from services import cipl_match, event_studio_rules as rules, t20_championship_rich as boards
from services import t20_championship_stats as stats, tournament_mvp as mvp
from services.tournament_service import _apply_line, _collect_player_lines, _line_hattricks


def player_key(line):
    return (line["team_id"], line.get("player_id") or line.get("roster_id") or line["name"].casefold(),
            line.get("version") or "")


def player_slug(line):
    from hashlib import sha256

    return sha256(repr(player_key(line)).encode()).hexdigest()[:12]


def _fielding(state, lines, innings):
    """Count recorded dismissals only when the relevant innings is complete."""
    deliveries = defaultdict(list)
    for ball in state.get("record_deliveries") or ():
        deliveries[ball["innings"]].append(ball)
    by_side = {line["team_id"] for line in lines}
    for number, innings_score in enumerate(innings, 1):
        balls = deliveries[number]
        side = next((team for team in by_side if team != innings_score["team"]), None)
        fielders = [line for line in lines if line["team_id"] == side]
        names = Counter(line["name"] for line in fielders)
        starts = state.get("record_innings_starts") or {}
        complete = (starts.get(str(number), {}).get("complete")
                    and sum(bool(b["legal"]) for b in balls) == innings_score["balls"]
                    and sum(b["team_runs"] for b in balls) == innings_score["runs"]
                    and sum(bool(b["wicket"]) for b in balls) == innings_score["wickets"])
        fields = {key: Counter() for key in ("catches", "keeper_catches", "stumpings", "runouts")}
        evidence = dict.fromkeys(fields, bool(complete))
        streaks, hattricks = Counter(), Counter()
        for ball in balls:
            name, how = ball.get("fielder"), ball.get("how") or ""
            rid = str(ball["bid"])
            if ball["legal"]:
                streaks[rid] = streaks[rid] + 1 if ball.get("bowler_wicket") else 0
                if streaks[rid] == 3:
                    hattricks[rid] += 1
            if not ball.get("wicket"):
                continue
            if "caught" in how or how in ("c&b", "c & b"):
                kind = "catches"
                if ball.get("keeper"):
                    fields["keeper_catches"][name] += 1
                elif names[name] != 1:
                    evidence["keeper_catches"] = False
            elif "stump" in how:
                kind = "stumpings"
            elif "run out" in how:
                kind = "runouts"
                for assist in set(ball.get("assists") or ()) - {name}:
                    fields[kind][assist] += 1
                    evidence[kind] &= names[assist] == 1
            else:
                continue
            fields[kind][name] += 1
            evidence[kind] &= names[name] == 1
        for line in fielders:
            for field, figures in fields.items():
                line[field] = figures[line["name"]] if evidence[field] else None
            if complete and line["bowled"]:
                line["hattricks"] = hattricks[str(line["roster_id"])]


def capture(state, home, away, winner, summary, humans):
    """Build the archive using only the terminal CIPL checkpoint and its score."""
    from handlers.cipl_play import _cipl_potm_select
    from services.match_webapp_service import approach_scorecard

    if not state or state.get("innings") != 2:
        return None
    innings = summary.get("innings") or []
    if len(innings) != 2 or {i["team"] for i in innings} != {home, away}:
        return None
    if any(not isinstance(state.get(prefix + kind), expected)
           for prefix in ("inn1_", "") for kind, expected in
           (("bat_xi", list), ("bowl_xi", list), ("bat_stats", dict), ("bowl_stats", dict))):
        return None
    lines = _collect_player_lines(state, event=True)
    if {line["team_id"] for line in lines} != {home, away}:
        return None
    if (state.get("inn1_balls", innings[0]["balls"]) != innings[0]["balls"]
            or cipl_match.balls_bowled(state) != innings[1]["balls"]):
        return None
    if any(state.get(runs) != inning["runs"] or state.get(wickets) != inning["wickets"]
           or state.get(team) != inning["team"]
           for inning, (runs, wickets, team) in zip(innings, (
               ("inn1_runs", "inn1_wickets", "inn1_bat_team_id"),
               ("total_runs", "total_wickets", "bat_team_id")))):
        return None
    _fielding(state, lines, innings)
    best = _cipl_potm_select(state, event=True, winner_team_id=winner)
    potm = (next((line for line in lines if line["team_id"] == best["team_id"]
                  and line["roster_id"] == best["rid"]), None) if best else None)
    card = approach_scorecard(state, official_event=True)
    card.update(version=1, players=lines, potm=player_slug(potm) if potm else None,
                potm_name=potm["name"] if potm else None, potm_team=potm["team_name"] if potm else None,
                controllers={team: ("human" if team in humans else "ai") for team in (home, away)},
                margin=summary.get("margin"), margin_type=summary.get("margin_type"),
                winner=winner, winner_name=next((p["team_name"] for p in lines if p["team_id"] == winner), None))
    captains = state.get("event_captains") or {}
    card["captains"] = {p["team_id"]: p["player_id"] for p in lines
                        if captains.get(p["team_id"]) == p["roster_id"]}
    if state.get("event_super_over"):
        card["super_over"] = state["event_super_over"]
    return card


def _sample_lines(sample, team_name):
    for p in sample["players"]:
        bat, bowl = p["batting"], p["bowling"]
        yield dict(team_id=sample["team"], team_name=team_name, name=p["name"],
                   player_id=p["player_id"], version=p["version"],
                   batted=bool(bat.get("batted") or bat["runs"] or bat["balls"] or bat["out"]),
                   bat_runs=bat["runs"], bat_balls=bat["balls"], bat_out=bool(bat["out"]),
                   bat_fours=bat["fours"], bat_sixes=bat["sixes"],
                   bowled=bool(bowl["runs"] or bowl["balls"] or bowl["wickets"]),
                   bowl_runs=bowl["runs"], bowl_balls=bowl["balls"], bowl_wickets=bowl["wickets"],
                   maidens=bowl.get("maidens"), bowl_dots=bowl.get("dots"), hattricks=None)


def _partial(config, result, samples, home, away, humans):
    """Fall back to verified team scorecard figures if the checkpoint is absent."""
    players = [line for s in samples for line in _sample_lines(s, config["snapshot"][s["team"]]["name"])]
    scores = result.detail.get("innings") or ()
    innings = []
    for num, score in enumerate(scores, 1):
        batting = [line for line in players if line["team_id"] == score["team"]]
        bowling = [line for line in players if line["team_id"] != score["team"]]
        innings.append(dict(number=num, bat_team=config["snapshot"][score["team"]]["name"],
            runs=score["runs"], wickets=score["wickets"], overs=stats.overs(score["balls"]),
            partial_batting=not batting, partial_bowling=not bowling,
            batting=[dict(name=p["name"], runs=p["bat_runs"], balls=p["bat_balls"], fours=p["bat_fours"],
                          sixes=p["bat_sixes"], out=p["bat_out"], sr=stats.safe_rate(p["bat_runs"], p["bat_balls"], 100))
                     for p in batting if p["batted"]],
            bowling=[dict(name=p["name"], overs=stats.overs(p["bowl_balls"]), runs=p["bowl_runs"],
                          wickets=p["bowl_wickets"], maidens=p.get("maidens"),
                          econ=stats.safe_rate(p["bowl_runs"], p["bowl_balls"], 6))
                     for p in bowling if p["bowled"]]))
    return dict(innings=innings, players=players, partial=True,
                winner=result.winner, winner_name=config["snapshot"][result.winner]["name"] if result.winner else None,
                margin=result.detail.get("margin"), margin_type=result.detail.get("margin_type"),
                controllers={team: ("human" if team in humans else "ai") for team in (home, away)},
                captains={s["team"]: s["captain"] for s in samples if s.get("captain")})


def card_for(config, fixture, result, humans, samples=()):
    card = result.detail.get("scorecard")
    if card is not None:
        return card
    # Old settlements kept the terminal checkpoint. This reads its evidence without replay.
    return (capture(fixture.state, fixture.home, fixture.away, result.winner, result.detail, humans)
            or _partial(config, result, samples, fixture.home, fixture.away, humans))


def completed(db, config, rows, humans, *, legacy_team=None):
    missing = [f.id for f, r in rows if r and r.kind == "completed" and "scorecard" not in r.detail]
    samples = defaultdict(list)
    if missing and legacy_team is None:
        for row in db.scalars(select(StudioTeamPerformance).where(StudioTeamPerformance.fixture_id.in_(missing))):
            samples[row.fixture_id].append({"team": row.team_key, **row.detail})
    templates = rules.fixture_rows(config)
    for fixture, result in sorted(((f, r) for f, r in rows if r and r.kind == "completed"),
                                  key=lambda pair: (pair[1].recorded_at, pair[0].id)):
        fallback = samples[fixture.id]
        if legacy_team is not None and result.detail.get("performance"):
            fallback = [{"team": legacy_team, "players": result.detail["performance"]}]
        yield fixture, result, templates[fixture.fixture_key], card_for(config, fixture, result, humans, fallback)


def _total():
    return {**stats._new_totals(), "maidens": 0, "wins": 0, "max_catches": 0,
            "max_dismissals": 0, "max_keeper_dismissals": 0}


def _record_count(acc, field, value):
    acc[field] = acc[field] + value if value is not None and acc[field] is not None else None


def _match_row(fixture, result, template, team, card, line, points):
    return dict(id=fixture.id, round=template["round"], stage=template["stage"], team=team,
                result="W" if result.winner == team else "L" if result.winner else "T",
                opponent=next(side for side in (fixture.home, fixture.away) if side != team),
                batted=line["batted"], bowled=line["bowled"], runs=line["bat_runs"], balls=line["bat_balls"],
                out=line["bat_out"], wickets=line["bowl_wickets"], conceded=line["bowl_runs"],
                overs=stats.overs(line["bowl_balls"]), points=points,
                potm=card.get("potm") == player_slug(line) if "potm" in card else None)


def aggregate(matches, *, team=None, stage=None, controller=None):
    totals, history, innings_records = defaultdict(_total), defaultdict(list), []
    for fixture, result, template, card in matches:
        if stage and template["stage"] != stage:
            continue
        for line in card["players"]:
            side = line["team_id"]
            if (team and side != team) or (controller and card["controllers"].get(side) != controller):
                continue
            key = player_key(line)
            acc = totals[key]
            slug = player_slug(line)
            acc.update(team_id=side, version=line.get("version"), slug=slug,
                       role=line.get("role") or acc.get("role"))
            before = (acc["highest_score"], acc["highest_score_not_out"])
            _apply_line(acc, line, _line_hattricks(line, {}) if line["bowled"] else 0)
            # A zero-ball opener at the crease is an appearance, as is a DNB.
            acc["matches"] += int(not (line["batted"] or line["bowled"]))
            optional = ("bowl_dots", "keeper_catches", "stumpings", "runouts")
            stats._fold_extras(acc, line, before, extra_counts=False)
            if line["batted"] and line["bat_runs"] == acc["highest_score"] and (
                    not line["bat_out"]) == acc["highest_score_not_out"]:
                old = acc.get("event_highest_balls")
                acc["event_highest_balls"] = min(old, line["bat_balls"]) if old is not None and (
                    acc["highest_score"], acc["highest_score_not_out"]) == before else line["bat_balls"]
                acc["highest_score_balls"] = acc["event_highest_balls"]
            for field in optional:
                if field != "bowl_dots" or line["bowled"]:
                    _record_count(acc, field, line.get(field))
            if line["bowled"]:
                _record_count(acc, "maidens", line.get("maidens"))
            catches, keeper, stumpings, runouts = (line.get(field) for field in
                                                  ("catches", "keeper_catches", "stumpings", "runouts"))
            dismissals = None if None in (catches, stumpings, runouts) else catches + stumpings + runouts
            keeper_dismissals = None if None in (keeper, stumpings) else keeper + stumpings
            for field, value in (("catches", catches), ("dismissals", dismissals),
                                 ("keeper_dismissals", keeper_dismissals)):
                _record_count(acc, field, value)
                largest = f"max_{field}"
                acc[largest] = max(acc[largest], value) if None not in (acc[largest], value) else None
            batting, bowling = mvp.line_impact(line)
            won = result.winner == side
            bonus = (mvp.WIN_BONUS * won if result.winner else mvp.TIE_BONUS)
            if not (line["batted"] or line["bowled"] or dismissals):
                bonus = 0
            potm = int(card["potm"] == slug) if "potm" in card else None
            points = batting + bowling + bonus + potm * mvp.POTM_BONUS if potm is not None else None
            _record_count(acc, "potm", potm)
            _record_count(acc, "mvp", points)
            acc["batting"] += batting
            acc["bowling"] += bowling
            acc["wins"] += int(won)
            history[slug].append(_match_row(fixture, result, template, side, card, line, points))
            innings_records.append(dict(line, slug=slug, fixture_id=fixture.id))
    return list(totals.values()), history, innings_records


def scope(db, user, event_id):
    """Resolve the viewer's membership before reading any fixture or profile."""
    from services import event_studio_competition as competition, event_studio_play as legacy

    event = competition._event(db, event_id, include_deleted=True)
    competition._entrant(user)
    entrant = competition.membership(db, event, user.id)
    if entrant:
        room = db.get(StudioCompetition, entrant.competition_id)
        config = competition._config(db, room)
        policy = db.get(StudioLobbyPolicy, room.id)
        return SimpleNamespace(event=event, config=config, rows=competition._rows(db, room),
                               humans={p.team_key for p in competition._entries(db, room) if p.user_id is not None},
                               legacy_team=None, room_id=room.id, private=bool(policy and policy.visibility == "private"))
    entry = legacy._enrollment(db, event.id, user.id)
    if entry:
        config = db.get(StudioRevision, (entry.event_id, entry.revision)).config
        if config["kind"] == "live":
            return SimpleNamespace(event=event, config=config, rows=legacy._game_rows(db, entry),
                                   humans={entry.team_key}, legacy_team=entry.team_key, room_id=None, private=True)
    raise ValueError("Join this Live Event to view your tournament statistics.")


def joined_events(db, user):
    """List the Live Events with a stats scope belonging to this viewer."""
    from models_events import StudioEvent, StudioParticipant

    competitions = select(StudioParticipant.event_id.label("event_id"), StudioParticipant.joined_at.label("joined_at")).join(
        StudioEvent, (StudioEvent.id == StudioParticipant.event_id) &
                     (StudioEvent.published_number == StudioParticipant.revision)).where(StudioParticipant.user_id == user.id)
    campaigns = select(StudioEnrollment.event_id.label("event_id"), StudioEnrollment.joined_at.label("joined_at")).join(
        StudioRevision, (StudioRevision.event_id == StudioEnrollment.event_id) &
                        (StudioRevision.number == StudioEnrollment.revision)).where(
        StudioEnrollment.user_id == user.id, StudioRevision.config["kind"].as_string() == "live")
    joined = competitions.union_all(campaigns).subquery()
    recent = func.max(joined.c.joined_at)
    return db.execute(select(StudioEvent.id, StudioEvent.name).join(joined, joined.c.event_id == StudioEvent.id)
                      .where(StudioEvent.published_number.is_not(None))
                      .group_by(StudioEvent.id, StudioEvent.name).order_by(recent.desc(), StudioEvent.id.desc())).all()


def scoped_matches(db, view):
    return completed(db, view.config, view.rows, view.humans, legacy_team=view.legacy_team)


def fixture_card(db, view, fixture_id):
    rows = [(fixture, result) for fixture, result in view.rows if fixture.id == fixture_id]
    match = next(completed(db, view.config, rows, view.humans, legacy_team=view.legacy_team), None)
    if match is None:
        raise ValueError("This completed fixture is unavailable in your tournament.")
    fixture, _, template, card = match
    innings = card["innings"] + (card.get("super_over") or {}).get("innings", [])
    return {key: val for key, val in card.items() if key not in ("players", "captains", "potm", "innings")} | {
        "innings": [{**entry, "sections": scorecard_sections(entry)} for entry in innings],
        "result_text": scorecard_result(card), "id": fixture.id, "round": template["round"], "stage": template["stage"],
        "home": view.config["snapshot"][fixture.home]["name"], "away": view.config["snapshot"][fixture.away]["name"]}


def player_media(db, player_id, *, web=False):
    from models import Player
    from services.player_image_service import get_tg_file_id, has_custom_card

    player = db.get(Player, player_id) if player_id else None
    if player is None:
        return None, None, False
    image = player.image_url if (player.image_url or "").startswith(("https://", "http://")) else None
    telegram_image = image or get_tg_file_id(db, player.id) or player.card_file_id or player.gen_card_file_id
    has_local = bool(player.image_url or has_custom_card(player.id, db))
    if web and not image and has_local:
        from base64 import b64encode

        portrait = player_image_bytes(db, player)
        if portrait:
            image = "data:image/png;base64," + b64encode(portrait.read()).decode("ascii")
    return image, telegram_image, has_local


def player_image_bytes(db, player):
    from io import BytesIO
    from PIL import Image
    from services.player_image_service import get_custom_image_bytes
    from services.player_portrait_service import get_player_portrait

    try:
        image = get_player_portrait(player, include_global=False)
        if image is None:
            custom = get_custom_image_bytes(player.id, session=db)
            if custom:
                with Image.open(BytesIO(custom)) as source:
                    image = source.convert("RGBA")
        if image is None:
            return None
        image.thumbnail((480, 600))
        data = BytesIO()
        image.save(data, "PNG")
        data.seek(0)
        return data
    except OSError:
        return None


def select_players(totals, query=""):
    terms = query.casefold().split()
    matches = sorted((row for row in totals if all(term in row["name"].casefold() for term in terms)),
                     key=lambda row: (row["name"].casefold(), row["team_id"], row["version"] or "", row["slug"]))
    exact = [row for row in matches if row["name"].casefold() == " ".join(terms)]
    return exact or matches


def row_figure(line, *, bowling):
    if bowling:
        return f'{line["bowl_wickets"]}/{line["bowl_runs"]}' if line["bowled"] else "—"
    return f'{line["bat_runs"]}{"" if line["bat_out"] else "*"}' if line["batted"] else "—"


def history_cells(match, names):
    return [match["round"], names[match["opponent"]], match["result"],
            f'{match["runs"]}{"" if match["out"] else "*"} ({match["balls"]})' if match["batted"] else "—",
            f'{match["wickets"]}/{match["conceded"]} ({match["overs"]})' if match["bowled"] else "—",
            f'{match["points"]:.1f}' if match["points"] is not None else "—",
            "Yes" if match["potm"] else "—" if match["potm"] is None else "No"]


def _event_board_categories():
    from copy import copy
    categories = {key: copy(boards.category(key))
                  for group in boards.GROUPS for key, _ in boards.group_categories(group) if key != "pots"}

    def new(key, title, group, column, field, extras):
        return boards._Cat(key, title, group, column, lambda r: r[field],
                           cells=lambda r: [*((label, r[name]) for label, name in extras), *boards._m(r)],
                           sort=lambda r: r[field], eligible=lambda r: (r.get(field) or 0) > 0)

    for cat in (
        new("mdn", "Most Maidens", "Bowling", "MDN", "maidens", [("WKTS", "bowl_wickets")]),
        new("mcat", "Most Catches in a Match", "Fielding", "CAT", "max_catches", [("TOTAL", "catches")]),
        new("mdis", "Most Dismissals in a Match", "Fielding", "DIS", "max_dismissals", [("TOTAL", "dismissals")]),
        new("mwk", "Most Keeper Dismissals in a Match", "Fielding", "WK", "max_keeper_dismissals",
            [("TOTAL", "keeper_dismissals")]),
    ):
        categories[cat.key] = cat
    mvp_cells = categories["mvp"].cells
    categories["mvp"].cells = lambda row: [*mvp_cells(row)[:-1], ("WINS", row["wins"]), *boards._m(row)]
    categories["hs"].sort = lambda r: (r["highest_score"], r["highest_score_not_out"], -r["highest_score_balls"])
    categories["f50"].cells = categories["f100"].cells = categories["f150"].cells = lambda row: [
        ("SCORE", row_figure(row, bowling=False)), ("INNS BALLS", row["bat_balls"])]
    return categories


CATEGORIES = _event_board_categories()
HISTORY_COLUMNS = ["Round", "Opponent", "Result", "Batting", "Bowling", "Impact", "POTM"]


def ranked(key, totals, innings, *, limit=boards.BOARD_LIMIT):
    pool = totals
    if key in ("hs", "bfig", "f50", "f100", "f150"):
        pool = []
        for line in innings:
            if key == "bfig" and not line["bowled"] or key != "bfig" and not line["batted"]:
                continue
            row = {**line, "highest_score": line["bat_runs"], "highest_score_not_out": not line["bat_out"],
                   "highest_score_balls": line["bat_balls"], "bat_innings": int(line["batted"]),
                   "best_bowl_wickets": line["bowl_wickets"], "best_bowl_runs": line["bowl_runs"]}
            for n, field in ((50, "fastest_fifty"), (100, "fastest_hundred"), (150, "fastest_one_fifty")):
                row[field] = line.get(f"balls_to_{n}")
            pool.append(row)
    return boards._rank(CATEGORIES[key], pool, limit=limit)


def leaderboard_data(key, totals, innings):
    cat = CATEGORIES[key]
    rows = ranked(key, totals, innings)
    return {"key": key, "label": cat.label, "note": cat.note,
            "columns": ["Rank", "Player", "Team", cat.column, *([k for k, _ in cat.cells(rows[0])] if rows else [])],
            "rows": [{"player": row["slug"], "version": row.get("version"),
                      "cells": [index, row["name"], row["team_name"], cat.value(row), *[v for _, v in cat.cells(row)]]}
                     for index, row in enumerate(rows, 1)]}


def profile_sections(row, honours=()):
    def display(pairs):
        return [(label, "—" if value in (None, "None", "–") else value) for label, value in pairs]

    batting = boards._bat_pairs(row)
    bat_records = boards._add_bat_pairs(row)
    if not row["bat_innings"]:
        batting[-1] = ("HS", "—")
    else:
        bat_records[3] = ("HS balls", str(row["highest_score_balls"]))
    return [{"title": title, "rows": display(figure)} for title, figure in (
        ("Batting", batting), ("Bowling", boards._bowl_pairs(row)), ("Fielding", boards._fielding_pairs(row)),
        ("Awards and Performance", [pair for pair in boards._awards_pairs(row) if pair[0] != "POTS"]
         + [("Wins", row["wins"]), ("Tournament honours", " · ".join(honours) if honours else "—")]),
        ("Additional Batting Records", bat_records),
        ("Additional Bowling Records", boards._add_bowl_pairs(row)),
    )]


def player_honours(db, view, matches, slug):
    from services import event_studio_competition as competition, event_studio_insights as insights
    from services.event_studio_award_media import LABELS

    if not view.rows or any(result is None for _, result in view.rows):
        return []
    snapshot = db.get(StudioHonourSnapshot, (view.room_id, 1)) if view.room_id is not None else None
    if snapshot and snapshot.detail.get("rules_version") == 3:
        honours = snapshot.detail
    else:
        config = competition._table_config(view.config) if view.room_id is not None else view.config
        standings = competition.legacy.table(config, view.rows)
        honours = insights.honour(config, view.rows, standings, matches)
    return [LABELS[key] for key, winners in (honours or {}).get("awards", {}).items() if key in LABELS
            and any(player.get("player") == slug for player in winners)]


def filters(view, *, team=None, stage=None, controller=None):
    if team is not None and (not isinstance(team, str) or team not in view.config["snapshot"]):
        raise ValueError("Choose a team in your tournament.")
    if stage not in (None, "league", "playoff"):
        raise ValueError("Choose league stage or playoffs.")
    if controller not in (None, "human", "ai"):
        raise ValueError("Choose human-managed or AI-managed teams.")
    return dict(team=team, stage=stage, controller=controller)


def team_summaries(matches, team_names, *, team=None, stage=None, controller=None):
    """Team innings figures and results from completed fixture scorecards."""
    fields = ("runs", "balls", "wickets")
    totals = {key: dict(played=0, wins=0, ties=0, scored=dict.fromkeys(fields, 0), conceded=dict.fromkeys(fields, 0))
              for key in team_names if team is None or key == team}
    for fixture, result, template, card in matches:
        if stage and template["stage"] != stage:
            continue
        innings = {row["team"]: row for row in result.detail.get("innings", ())}
        for side, opponent in ((fixture.home, fixture.away), (fixture.away, fixture.home)):
            if side not in totals or (controller and card["controllers"].get(side) != controller):
                continue
            total = totals[side]
            total["played"] += 1
            total["wins"] += int(result.winner == side)
            total["ties"] += int(result.winner is None)
            for target, source in (("scored", side), ("conceded", opponent)):
                for field in fields:
                    value = innings.get(source, {}).get(field)
                    previous = total[target][field]
                    total[target][field] = previous + value if value is not None and previous is not None else None
    return sorted(((key, total) for key, total in totals.items() if total["played"]),
                  key=lambda row: (-row[1]["played"], team_names[row[0]].casefold(), row[0]))


def stats_view(db, view, *, category="runs", team=None, stage=None, controller=None, player=None, search=None):
    if not isinstance(category, str) or category not in CATEGORIES:
        raise ValueError("Choose a statistics category.")
    if search is not None and (not isinstance(search, str) or len(search) > 150):
        raise ValueError("Enter a player name of up to 150 characters.")
    selected = filters(view, team=team, stage=stage, controller=controller)
    matches = list(scoped_matches(db, view))
    totals, history, innings = aggregate(matches, **selected)
    names = {key: value["name"] for key, value in view.config["snapshot"].items()}
    if player is not None:
        row = next((item for item in totals if item["slug"] == player), None)
        if row is None:
            raise ValueError("This player has no recorded appearances with these filters.")
        image, _, _ = player_media(db, row["player_id"], web=True)
        played = list(reversed(history[player]))
        return {"name": row["name"], "team": row["team_name"], "version": row["version"], "image": image,
                "matches": row["matches"], "sections": profile_sections(row, player_honours(db, view, matches, player)),
                "history_columns": HISTORY_COLUMNS,
                "history": [{"id": game["id"], "cells": history_cells(game, names)} for game in played]}
    return {"event": view.event.name, "teams": [{"key": key, "name": name} for key, name in names.items()],
            "groups": [{"name": group, "categories": [{"key": cat.key, "label": cat.label}
                       for cat in CATEGORIES.values() if cat.group == group]}
                       for group in ("Batting", "Bowling", "Fielding", "Performance")],
            "scorecards": len(matches), "partial": sum(bool(card.get("partial")) for _, _, _, card in matches),
            "leaderboard": leaderboard_data(category, totals, innings),
            "players": [{"key": row["slug"], "name": row["name"], "team": row["team_name"], "version": row["version"]}
                        for row in select_players(totals, search or "")[:26]] if search is not None else []}


def scorecard_result(card):
    if not card["winner_name"]:
        return "Match tied"
    margin, kind = card.get("margin"), card.get("margin_type")
    if kind == "super_over":
        return f'{card["winner_name"]} won in the Super Over'
    return f'{card["winner_name"]} won by {margin} {kind}' if margin is not None and kind else f'{card["winner_name"]} won'


def scorecard_sections(innings):
    def section(title, columns, rows, *, present=True, empty=None):
        return {"title": title, "columns": columns, "rows": rows,
                "empty": (empty or "None recorded") if present else "—"}

    sections = [
        section("Batting", ["Batter", "Dismissal", "R", "B", "4s", "6s", "SR"], [
            [b["name"], b.get("how_out"), f'{b["runs"]}{"" if b["out"] else "*"}',
             b["balls"], b["fours"], b["sixes"], b["sr"]] for b in innings["batting"]],
            present=not innings.get("partial_batting"), empty="No batters recorded an innings"),
        section("Bowling", ["Bowler", "O", "M", "R", "W", "Econ"], [
            [b[key] for key in ("name", "overs", "maidens", "runs", "wickets", "econ")] for b in innings["bowling"]],
            present=not innings.get("partial_bowling"), empty="No bowlers recorded a spell"),
        section("Fall of Wickets", ["Wicket", "Score", "Batter", "Over"], [
            [w[key] for key in ("wicket", "runs", "batter", "progress")] for w in innings.get("fall_of_wickets", ())],
            present="fall_of_wickets" in innings, empty="No wickets fell"),
        section("Partnerships", ["Wicket", "Batters", "Runs", "Balls"], [
            [p["wicket"], " / ".join(p[key] or "—" for key in ("batsman1", "batsman2")),
             f'{p["runs"]}{"*" if p.get("notout") else ""}', p["balls"]] for p in innings.get("partnerships", ())],
            present="partnerships" in innings),
        section("Over History", ["Over", "Runs", "Wickets"], [
            [o[key] for key in ("number", "runs", "wickets")] for o in innings.get("over_history", ())],
            present="over_history" in innings),
    ]
    if innings.get("did_not_bat"):
        sections.insert(1, section("Did Not Bat", ["Player"], [[p] for p in innings["did_not_bat"]]))
    return sections
