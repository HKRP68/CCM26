"""Every Challenge League Tournament view as a rich message, beside its HTML twin.

``services/cl_tournament_view.py`` keeps the queries and the plain-HTML
renderers (``render_table``, ``render_fixtures``, ``render_team_schedule`` …).
This module adds the Bot API 10.1 block rendering of the same things, following
the recipe in ``docs/rich-text-messages.md``: every builder here has an HTML
renderer next to it, the two share the logic that decides *content* (they call
into the view module for it), and a sender always passes the HTML as the
fallback so a refused rich message never loses the answer.

Why these views in particular: three of them are columns of numbers that the
HTML rendering has to fake with ``<code>`` and ``str.rjust``. That only lines up
while every team name is the same width, which lasts until somebody enters
"Royal Challengers Bengaluru". A native table is aligned by the client, so the
points table, the fixture list and a team's card stay readable at any name
length and on any screen.

Nothing here talks to Telegram; ``handlers/cl_tournament.py`` sends what these
build.
"""

import logging

from services import cl_tournament_view as V
from services import rich_message as R
from services import league_schedule_service, tournament_service

logger = logging.getLogger(__name__)

# The struck-through "already played" fixture, the pitch a match is pinned to,
# and the home-side marker are the three things a fixture list is read for, so
# they get the same glyphs in both renderings.
_LEGEND = ("🏠 home side · 🌱 the pitch this match must be played on · "
           "struck-through matches are done.")


def _guarded(name):
    """Wrap a builder so a failure costs the rendering, never the answer.

    ``handlers/cl_tournament.py`` calls the team cards directly rather than
    through :func:`render_blocks`, so the guard belongs on each builder rather
    than on the dispatcher. ``None`` is what tells ``rich_message`` to send the
    HTML twin instead.
    """
    def decorate(build):
        def guarded(*args, **kwargs):
            try:
                return build(*args, **kwargs)
            except Exception:
                logger.exception("Challenge League rich %s failed to build",
                                 name)
                return None
        guarded.__name__ = build.__name__
        guarded.__doc__ = build.__doc__
        return guarded
    return decorate


def _fixture_tag(fx):
    """``M7``, or the stage name for a knockout with no match number."""
    stage = V._STAGE_LABEL.get(fx.stage or "league", (fx.stage or "").title())
    return f"M{fx.match_no}" if fx.match_no else stage


def _form_run(form):
    """A team's last results as coloured pips, oldest first."""
    return " ".join(V._FORM_EMOJI.get(f, "⚪") for f in reversed(form))


# ── Points table ─────────────────────────────────────────────────────

@_guarded("points table")
def table_blocks(session, tour):
    """The points table as a native table — the twin of ``render_table``.

    The HTML version pads ``table_name_cell`` to fourteen characters and hopes;
    here the client aligns the columns, so the name column carries the full name
    and the adjustment star keeps its meaning without eating a letter of it.
    """
    tables = tournament_service.standings_tables(session, tour)
    blocks = [R.heading(f"🏆 {tour.name}", size=2),
              R.paragraph(R.bold("📊 Points Table"))]
    if tables == [(None, [])]:
        blocks.append(R.paragraph(
            R.italic("No teams have been added to this tournament yet.")))
        return blocks

    played, total = tournament_service.league_progress(session, tour.id)
    status = [V.status_label(tour)]
    if total:
        status.append(f"  ·  {played}/{total} league matches played")
    blocks.append(R.paragraph(status))

    blocks.extend(_table_sections_blocks(session, tour, tables))
    champion = tournament_service.tournament_champion(session, tour.id)
    if champion:
        blocks.append(R.pullquote(
            ["🥇 ", R.bold(champion.name or "—")], caption="Champion"))
    return blocks


def _table_sections_blocks(session, tour, tables):
    if not tables:
        return [R.paragraph(R.italic("No groups have been added to this tournament yet."))]

    header = [R.cell(R.bold("#"), header=True, align="center"),
              R.cell(R.bold("TEAM"), header=True)]
    header += [R.cell(R.bold(label), header=True, align="right")
               for label in ("P", "W", "L", "T", "PTS", "NRR")]
    blocks = []
    for group, rows, marks, spots, race in V.table_sections(session, tour, tables):
        if not rows:
            blocks.extend([R.heading(group.name, size=3),
                           R.paragraph(R.italic("No teams in this group yet."))])
            continue
        cells = [header]
        for position, tt in enumerate(rows, 1):
            adjusted = int(getattr(tt, "points_adjust", 0) or 0)
            name = (tt.name or "—") + ("*" if adjusted else "")
            mark = getattr(marks.get(tt.id), "mark", None)
            if mark:
                name += f"  ({mark})"
            cells.append([
                R.cell(str(position), align="center"),
                R.cell(name),
                R.cell(str(tt.played or 0), align="right"),
                R.cell(str(tt.won or 0), align="right"),
                R.cell(str(tt.lost or 0), align="right"),
                R.cell(str(tt.tied or 0), align="right"),
                R.cell(R.bold(str(tt.points or 0)), align="right"),
                R.cell(V._nrr_text(tt._nrr), align="right"),
            ])
        blocks.append(R.table(cells, bordered=True, striped=True, compact=True,
                              caption=R.bold(group.name) if group is not None else None))
        if marks:
            blocks.append(R.paragraph(R.italic(
                f"Q = through to the playoffs · E = can no longer finish in the top {spots}")))
        if race:
            blocks.append(R.details(R.bold(f"🎯 Race for the top {spots}"),
                                    [R.list_block([[line] for line in race])]))

        adjustments = [tt for tt in rows
                       if int(getattr(tt, "points_adjust", 0) or 0)]
        if adjustments:
            blocks.append(R.details(
                R.italic("* points adjusted by an admin"),
                [R.list_block([
                    [R.bold(tt.name or "—"), f"  {int(tt.points_adjust):+d} — ",
                     R.italic(tt.points_adjust_note or "no reason recorded")]
                    for tt in adjustments])]))
    return blocks


# ── Fixtures ─────────────────────────────────────────────────────────

def _fixture_row(fx, names, mine_ids, locked=()):
    """One fixture as a table row: tag, the two sides, and where it stands."""
    def slot(team_id, label):
        if team_id and team_id in names:
            text = names[team_id]
            return f"{text} 🏠" if fx.home_team_id and team_id == fx.home_team_id \
                else text
        return label or "TBD"

    a = slot(fx.team1_id, fx.slot1_label)
    b = slot(fx.team2_id, fx.slot2_label)
    versus = f"{a}  vs  {b}"
    if fx.status == "completed":
        # Struck through, exactly as the HTML does with <s> — a played fixture
        # is still worth reading, it just is not something left to do.
        state = ["✅ ", R.italic(fx.result_text or "done")]
        versus = R.strikethrough(versus)
    elif fx.status == "live":
        state = ["🔴 ", R.bold("in progress")]
    elif id(fx) in locked:
        state = ["🔒 ", R.italic(league_schedule_service.opening_words(fx))]
    else:
        pitch = (fx.pitch_type or "").strip()
        ground = (getattr(fx, "venue", None) or "").strip()
        state = ["⚪ ", "🌱 " + pitch if pitch else ("" if ground else "—")]
        if ground:
            state.append(f"  🏟️ {ground}")
    if getattr(fx, "match_id", None):
        state.extend([" · ", R.code(f"Game #{fx.match_id}")])
    row = [R.cell(R.code(_fixture_tag(fx)), align="center"),
           R.cell(versus), R.cell(state)]
    if mine_ids and mine_ids & {fx.team1_id, fx.team2_id}:
        row[1] = R.cell([R.bold("👈 "), versus])
    return row


@_guarded("fixtures")
def fixtures_blocks(session, tour, viewer_tg_id=None, limit=None):
    """The schedule — the twin of ``render_fixtures``.

    Keeps the HTML version's shape: the viewer's own remaining matches first,
    then the full list. "Yours" still means owner *or* co-owner.

    Every fixture is rendered. ``limit`` (default :data:`V.FIXTURE_OPEN`) only
    decides how many sit in the open table; the rest go into a ``details``
    block, which is the client's own collapsible rather than the HTML twin's
    expandable blockquote.
    """
    limit = V.FIXTURE_OPEN if limit is None else int(limit)
    from models import TournamentMatch
    fixtures = (session.query(TournamentMatch)
                .filter_by(tournament_id=tour.id)
                .order_by(TournamentMatch.round_no, TournamentMatch.match_no,
                          TournamentMatch.id).all())
    blocks = [R.heading(f"🗓️ {tour.name}", size=2),
              R.paragraph(R.bold("Fixtures"))]
    if not fixtures:
        blocks.append(R.paragraph(
            "No schedule has been generated yet — this tournament is "
            "free-play: any two participating teams can start a match."))
        return blocks
    from services import league_schedule_service
    fixtures, waiting, progress = league_schedule_service.with_locked(session, tour.id, fixtures)
    locked = {id(fx) for fx in waiting}
    banner = league_schedule_service.round_banner(progress, len(waiting), tour)
    if banner:
        blocks.append(R.paragraph(["🔵 ", R.bold(banner)]))

    rows = V.teams(session, tour.id)
    names = {tt.id: (tt.name or "—") for tt in rows}
    mine = {tt.id for tt in rows
            if viewer_tg_id is not None
            and tournament_service.is_team_member(tt, viewer_tg_id)}

    header = [R.cell(R.bold("#"), header=True, align="center"),
              R.cell(R.bold("MATCH"), header=True),
              R.cell(R.bold("STATE"), header=True)]

    my_rows = [_fixture_row(fx, names, mine, locked) for fx in fixtures + waiting
               if mine and fx.status != "completed"
               and mine & {fx.team1_id, fx.team2_id}][:8]
    if my_rows:
        blocks.append(R.table([header] + my_rows, bordered=True, compact=True,
                              caption=R.bold("👈 Your next matches")))

    from services.tournament_match_settings import fixture_sections
    for label, group in fixture_sections(fixtures):
        all_rows = [_fixture_row(fx, names, mine) for fx in group]
        blocks.append(R.table([header] + all_rows[:limit], bordered=True,
                              striped=True, compact=True,
                              caption=R.bold(f"{label} · {len(all_rows)} matches")))
        if all_rows[limit:]:
            blocks.append(R.details(R.bold(f"More {label} matches"),
                [R.table([header] + all_rows[limit:], bordered=True, striped=True, compact=True)]))
    if waiting:
        blocks.append(R.details(R.bold(f"🔒 Still to open · {len(waiting)} {'match' if len(waiting) == 1 else 'matches'}"),
            [R.table([header] + [_fixture_row(fx, names, mine, locked) for fx in waiting], bordered=True, striped=True, compact=True)]))
    blocks.append(R.footer(R.italic(_LEGEND)))
    return blocks


# ── One team: schedule, then numbers ─────────────────────────────────

def _standing_paragraph(pos, standing, total, group):
    """The team's rank and totals, with its group when applicable."""
    scope = f" of {total} in {group.name}" if group is not None else ""
    return R.paragraph([
        "📊 ", R.bold(f"#{pos}"), scope,
        f"  ·  {standing.played or 0}P {standing.won or 0}W "
        f"{standing.lost or 0}L {standing.tied or 0}T  ·  ",
        R.bold(f"{standing.points or 0} pts"),
        f"  ·  NRR {V._nrr_text(standing._nrr)}"])


def _owners_run(session, team):
    """``(👤 ana · 🤝 bob, cy)`` as plain text — handles never become mentions."""
    owner, co = V.team_owner_names(session, team)
    if not owner and not co:
        return []
    text = f"👤 {owner}" if owner else "👤 no owner"
    if co:
        text += " · 🤝 " + ", ".join(co)
    return [f" ({text})"]


def _team_heading(session, tour, team, viewer_tg_id, emoji, owners=False):
    """The shared head of both team cards: who they are and where they stand.

    ``owners`` puts the owner and co-owners beside the name — the /clsd card.
    """
    mine = (viewer_tg_id is not None
            and tournament_service.is_team_member(team, viewer_tg_id))
    title = [f"{emoji} ", R.bold(team.name or "—")]
    if owners:
        title += _owners_run(session, team)
    if mine:
        title += ["  ", R.italic("👈 your team")]
    blocks = [R.heading(title, size=2),
              R.paragraph(R.italic(tour.name or "—"))]
    standing = V._standing_of(session, tour, team)
    if standing is not None:
        blocks.append(_standing_paragraph(*standing))
    form = V.team_form(session, tour.id, team.id)
    if form:
        blocks.append(R.paragraph(
            ["📈 ", R.bold("Form: "), _form_run(form), "  ",
             R.italic("(oldest → latest)")]))
    return blocks, standing


@_guarded("team schedule")
def team_schedule_blocks(session, tour, team, viewer_tg_id=None, limit=40):
    """One team's whole tournament — the twin of ``render_team_schedule``.

    Every fixture is written from this team's side, won or lost, exactly as the
    HTML version writes it; the results go into a collapsed ``details`` because
    the question the card is opened for is what comes *next*.

    Nothing is dropped. ``limit`` caps how many fixtures the open table holds,
    and a longer list continues in a second, collapsed one.
    """
    from services.tournament_studio import is_enabled
    if is_enabled(session, tour.id):
        return _studio_team_schedule_blocks(session, tour, team, viewer_tg_id=viewer_tg_id)
    from models import TournamentMatch
    blocks, _ = _team_heading(session, tour, team, viewer_tg_id, "🗓️", owners=True)
    from services import league_schedule_service
    pitch_label = league_schedule_service.team_pitch_label(tour, team)
    if pitch_label:
        blocks.append(R.paragraph([R.bold(f"🏟️ {pitch_label[0]}: "),
                                   f"🌱 {pitch_label[1]}"]))

    fixtures = (session.query(TournamentMatch)
                .filter_by(tournament_id=tour.id)
                .filter((TournamentMatch.team1_id == team.id)
                        | (TournamentMatch.team2_id == team.id))
                .order_by(TournamentMatch.round_no, TournamentMatch.match_no,
                          TournamentMatch.id).all())
    if not fixtures:
        blocks.append(R.paragraph(
            "No fixtures are scheduled for this team yet — this tournament is "
            "free-play: any two participating teams can start a match."))
        return blocks

    names = {tt.id: (tt.name or "—") for tt in V.teams(session, tour.id)}

    def row(fx):
        other_id = fx.team2_id if fx.team1_id == team.id else fx.team1_id
        other = (names.get(other_id)
                 or (fx.slot2_label if fx.team1_id == team.id
                     else fx.slot1_label) or "TBD")
        at_home = fx.home_team_id == team.id
        venue = "🏠 vs" if at_home else ("✈️ at" if fx.home_team_id else "vs")
        if fx.status == "completed":
            if fx.winner_team_id == team.id:
                mark = ["✅ ", R.bold("WON")]
            elif fx.winner_team_id:
                mark = ["❌ ", R.bold("LOST")]
            else:
                mark = ["🤝 ", R.bold("TIED")]
            state = [mark, "  ", R.italic(fx.result_text or "done")]
        elif fx.status == "live":
            state = ["🔴 ", R.bold("in progress")]
        elif id(fx) in locked:
            state = ["🔒 ", R.italic(league_schedule_service.opening_words(fx))]
        else:
            pitch = (fx.pitch_type or "").strip()
            ground = (getattr(fx, "venue", None) or "").strip()
            state = ["⚪ ", "🌱 " + pitch if pitch else ("" if ground else "—")]
            if ground:
                state.append(f"  🏟️ {ground}")
        return [R.cell(R.code(_fixture_tag(fx)), align="center"),
                R.cell(f"{venue}  {other}"),
                R.cell(state)]

    header = [R.cell(R.bold("#"), header=True, align="center"),
              R.cell(R.bold("OPPONENT"), header=True),
              R.cell(R.bold("STATE"), header=True)]
    fixtures, waiting, _progress = league_schedule_service.with_locked(session, tour.id, fixtures)
    locked = {id(fx) for fx in waiting}
    upcoming = [fx for fx in fixtures if fx.status != "completed"] + waiting
    played = [fx for fx in fixtures if fx.status == "completed"]

    if upcoming:
        open_rows = [row(fx) for fx in upcoming[:limit]]
        blocks.append(R.table(
            [header] + open_rows, bordered=True, compact=True,
            caption=R.bold(f"Next up ({len(upcoming)} to play)")))
        rest = [row(fx) for fx in upcoming[limit:]]
        if rest:
            blocks.append(R.details(
                R.bold(f"👇 {len(rest)} more to play"),
                [R.table([header] + rest, bordered=True, compact=True)]))
    else:
        blocks.append(R.paragraph(
            R.italic("Nothing left to play — every fixture is done.")))
    if played:
        # Newest first: a results list is read backwards, and reversing here is
        # also what stops the oldest ones falling off the end.
        blocks.append(R.details(
            R.bold(f"📜 Results ({len(played)})"),
            [R.table([header] + [row(fx) for fx in reversed(played)],
                     bordered=True, striped=True, compact=True)]))

    blocks.append(R.footer(R.italic(
        "🏠 home · ✈️ away · 🌱 the pitch this match must be played on.")))
    return blocks


@_guarded("studio team schedule")
def _studio_team_schedule_blocks(session, tour, team, viewer_tg_id=None):
    """``/clsd`` for a multi-stage tournament — every match, grouped by stage.

    The whole road, each match from this team's side, with the
    three-lock vocabulary (🔓 open · 🔒 a later round · 🔐 a stage still to come).
    """
    from services import tournament_studio as studio
    from models import TournamentMatch
    blocks, _ = _team_heading(session, tour, team, viewer_tg_id, "🗓️", owners=True)
    names = {tt.id: (tt.name or "—") for tt in V.teams(session, tour.id)}
    open_rnd = league_schedule_service.open_round(session, tour.id)
    at_once = league_schedule_service.all_at_once(session, tour.id)
    header = [R.cell(R.bold("#"), header=True, align="center"),
              R.cell(R.bold("OPPONENT"), header=True),
              R.cell(R.bold("STATE"), header=True)]
    any_lock = False

    def row(fx):
        nonlocal any_lock
        other_id = fx.team2_id if fx.team1_id == team.id else fx.team1_id
        other = (names.get(other_id)
                 or (fx.slot2_label if fx.team1_id == team.id else fx.slot1_label) or "TBD")
        venue = "🏠 vs" if fx.home_team_id == team.id else ("✈️ at" if fx.home_team_id else "vs")
        if fx.status == "completed":
            mark = (["✅ ", R.bold("WON")] if fx.winner_team_id == team.id
                    else ["❌ ", R.bold("LOST")] if fx.winner_team_id else ["🤝 ", R.bold("TIED")])
            state = [mark, "  ", R.italic(fx.result_text or "done")]
        elif fx.status == "live":
            state = ["🔴 ", R.bold("in progress")]
        else:
            glyph = V.studio_fixture_lock(fx, open_rnd, at_once)
            any_lock = any_lock or bool(glyph)
            pitch = (fx.pitch_type or "").strip()
            if glyph == V.LOCK_ROUND:
                state = [glyph + " ", R.italic(league_schedule_service.opening_words(fx) if fx.opens_at else "later round")]
            else:
                state = [(glyph + " ") if glyph else "⚪ ",
                         ("🌱 " + pitch) if pitch else R.italic("open")]
        return [R.cell(R.code(_fixture_tag(fx)), align="center"),
                R.cell(f"{venue}  {other}"), R.cell(state)]

    shown = False
    for item in studio.stages(session, tour.id):
        trow = next((r for r in studio.stage_table(session, item)
                     if r["id"] == team.id), None)
        fixtures = studio.match_query(session, item).filter(
            (TournamentMatch.team1_id == team.id) | (TournamentMatch.team2_id == team.id)
        ).order_by(TournamentMatch.round_no, TournamentMatch.match_no).all()
        if not trow and not fixtures:
            continue
        shown = True
        locked_stage = V.studio_stage_locked(item)
        title = [R.bold(item.name)] + ([" ", V.LOCK_STAGE] if locked_stage else [])
        blocks.append(R.heading(title, size=3))
        if trow and item.config["format"] in studio.LEAGUE_FORMATS:
            blocks.append(R.paragraph(
                ["📊 ", R.bold(f"#{trow['rank']}"),
                 f"  ·  {trow['points']:g} pts  ·  NRR {V._nrr_text(trow['nrr'])}"]))
        if not fixtures:
            blocks.append(R.paragraph(R.italic(
                f"{V.LOCK_STAGE} Still to come — matches open once this stage begins."
                if locked_stage else "No matches yet.")))
            continue
        blocks.append(R.table([header] + [row(fx) for fx in fixtures],
                              bordered=True, striped=True, compact=True,
                              caption=R.bold(f"{len(fixtures)} match"
                                             f"{'es' if len(fixtures) != 1 else ''}")))
    if not shown:
        blocks.append(R.paragraph(R.italic(
            "This team has no matches in the tournament yet.")))
    legend = "🏠 home · ✈️ away · 🌱 the pitch this match is on."
    if any_lock:
        legend = f"{V.LOCK_LEGEND}\n{legend}"
    blocks.append(R.footer(R.italic(legend)))
    return blocks


@_guarded("team stats")
def team_stats_blocks(session, tour, team, viewer_tg_id=None):
    """One team by the numbers — the twin of ``render_team_stats``."""
    blocks, result = _team_heading(session, tour, team, viewer_tg_id, "📊")
    blocks.append(R.paragraph(V.status_label(tour)))

    if result is not None:
        _, standing, _, _ = result
        adjust = int(standing.points_adjust or 0)
        if adjust:
            note = (standing.points_adjust_note or "").strip()
            blocks.append(R.paragraph([
                "⚖️ ", R.bold(f"Points adjustment: {adjust:+d}"),
                (f" — {note}" if note else "")]))

    innings = V.team_innings(session, tour.id, team.id)
    if not innings:
        blocks.append(R.paragraph(R.italic(
            "No completed match with a recorded score yet — the batting and "
            "bowling numbers appear once this team has played one.")))
        return blocks

    names = {tt.id: (tt.name or "—") for tt in V.teams(session, tour.id)}

    def versus(entry):
        return names.get(entry["opponent_id"]) or "—"

    runs_for = sum(e["runs"] for e in innings)
    balls_for = sum(e["balls"] for e in innings)
    wkts_lost = sum(e["wickets"] for e in innings)
    rr_for = V._run_rate(runs_for, balls_for)
    best = max(innings, key=lambda e: e["runs"])
    worst = min(innings, key=lambda e: e["runs"])
    bat_rows = [
        [R.cell(R.bold("Runs")),
         R.cell(R.bold(f"{runs_for:,}"), align="right"),
         R.cell(f"in {V._overs_text(balls_for)} ov")],
        [R.cell(R.bold("Run rate")),
         R.cell(f"{rr_for:.2f}" if rr_for is not None else "—", align="right"),
         R.cell(f"{wkts_lost} wkts lost")],
        [R.cell(R.bold("Average total")),
         R.cell(str(runs_for // len(innings)), align="right"),
         R.cell(f"over {len(innings)} inns")],
        [R.cell(R.bold("Highest")),
         R.cell(R.bold(f"{best['runs']}/{best['wickets']}"), align="right"),
         R.cell(f"vs {versus(best)}")],
    ]
    if worst is not best:
        bat_rows.append([R.cell(R.bold("Lowest")),
                         R.cell(f"{worst['runs']}/{worst['wickets']}",
                                align="right"),
                         R.cell(f"vs {versus(worst)}")])
    blocks.append(R.table(bat_rows, bordered=True, compact=True,
                          caption=R.bold("🏏 With the bat")))

    runs_against = sum(e["conceded"] for e in innings)
    balls_against = sum(e["conceded_balls"] for e in innings)
    rr_against = V._run_rate(runs_against, balls_against)
    tightest = min(innings, key=lambda e: e["conceded"])
    blocks.append(R.table([
        [R.cell(R.bold("Conceded")),
         R.cell(R.bold(f"{runs_against:,}"), align="right"),
         R.cell(f"in {V._overs_text(balls_against)} ov")],
        [R.cell(R.bold("Run rate")),
         R.cell(f"{rr_against:.2f}" if rr_against is not None else "—",
                align="right"),
         R.cell("")],
        [R.cell(R.bold("Best defence")),
         R.cell(R.bold(f"{tightest['conceded']}/{tightest['conceded_wickets']}"),
                align="right"),
         R.cell(f"vs {versus(tightest)}")],
    ], bordered=True, compact=True, caption=R.bold("🎯 With the ball")))

    rows = V.team_player_stats(session, tour, team)
    batters = V._best_batting(rows)
    bowlers = V._best_bowling(rows)
    if batters or bowlers:
        leading = []
        if batters:
            leading.append(R.table(
                [[R.cell(R.bold("PLAYER"), header=True),
                  R.cell(R.bold("RUNS"), header=True, align="right"),
                  R.cell(R.bold("SR"), header=True, align="right"),
                  R.cell(R.bold("HS"), header=True, align="right")]]
                + [[R.cell(r.name or "Player"),
                    R.cell(R.bold(str(r.bat_runs or 0)), align="right"),
                    R.cell(f"{(r.bat_runs or 0) / r.bat_balls * 100.0:.1f}"
                           if r.bat_balls else "—", align="right"),
                    R.cell(str(r.highest_score or 0), align="right")]
                   for r in batters],
                bordered=True, compact=True, caption=R.bold("🏏 Runs")))
        if bowlers:
            leading.append(R.table(
                [[R.cell(R.bold("PLAYER"), header=True),
                  R.cell(R.bold("WKTS"), header=True, align="right"),
                  R.cell(R.bold("ECON"), header=True, align="right"),
                  R.cell(R.bold("BEST"), header=True, align="right")]]
                + [[R.cell(r.name or "Player"),
                    R.cell(R.bold(str(r.bowl_wickets or 0)), align="right"),
                    R.cell(_econ_text(r), align="right"),
                    R.cell(_figure_text(r), align="right")]
                   for r in bowlers],
                bordered=True, compact=True, caption=R.bold("🎯 Wickets")))
        blocks.append(R.details(R.bold("⭐ Leading the way"), leading,
                                is_open=True))

    blocks.append(R.footer(["🗓️ ", R.code("/clsd"),
                            " for this team's fixtures · 🏆 ",
                            R.code("/tournamentstats"),
                            " for the tournament-wide leaderboards."]))
    return blocks


def _econ_text(r):
    econ = V._run_rate(r.bowl_runs, r.bowl_balls)
    return f"{econ:.2f}" if econ is not None else "—"


def _figure_text(r):
    if (r.best_bowl_runs or -1) >= 0 and r.best_bowl_wickets is not None:
        return f"{r.best_bowl_wickets}/{r.best_bowl_runs}"
    return "—"


# ── The field, the front page, the treatment room ────────────────────

@_guarded("teams")
def teams_blocks(session, tour):
    """The field of teams with their owners — the twin of ``render_teams``."""
    rows = V.teams(session, tour.id)
    blocks = [R.heading(f"👥 {tour.name}", size=2),
              R.paragraph([R.bold("Teams"),
                           f"  ·  {len(rows)}/{tour.max_teams or '∞'}"])]
    if not rows:
        blocks.append(R.paragraph(R.italic("No teams have been entered yet.")))
        return blocks

    owned = tournament_service.owner_enforced(tour)
    header = [R.cell(R.bold("#"), header=True, align="center"),
              R.cell(R.bold("TEAM"), header=True),
              R.cell(R.bold("OWNER"), header=True),
              R.cell(R.bold("🌱 PITCHES"), header=True)]
    cells = [header]
    for position, tt in enumerate(rows, 1):
        # Plain text, never a mention: a team list must not ping everyone in it.
        owner = (tt.owner_name or "").strip()
        if tt.owner_tg_id and not owner:
            owner = str(tt.owner_tg_id)
        extras = len(tournament_service.co_owner_ids(tt))
        if owner:
            who = [owner] + ([f"  🤝 +{extras}"] if extras else [])
        elif owned or extras:
            who = [R.italic("no owner")]
        else:
            who = ["—"]
        cells.append([R.cell(str(position), align="center"),
                      R.cell(R.bold(tt.name or "—")),
                      R.cell(who),
                      R.cell((league_schedule_service.team_pitch_label(tour, tt)
                              or (None, "—"))[1])])
    blocks.append(R.table(cells, bordered=True, striped=True, compact=True))
    if owned:
        blocks.append(R.footer(R.italic(
            "🔒 Owner-locked: only a team's owner and its co-owners (🤝) may "
            "play with it.")))
    return blocks


@_guarded("overview")
def overview_blocks(session, tour):
    """The tournament's front page — the twin of ``render_overview``."""
    rows = V.teams(session, tour.id)
    played, total = tournament_service.league_progress(session, tour.id)
    tables = tournament_service.standings_tables(session, tour)
    overseas = tournament_service.tournament_overseas_rule(session, tour)

    facts = [
        [R.cell(R.bold("Status")), R.cell(V.status_label(tour))],
        [R.cell(R.bold("League")), R.cell(tour.league_name or "—")],
        [R.cell(R.bold("Format")),
         R.cell(f"{tour.format or 'League'} · {tour.overs} overs")],
        [R.cell(R.bold("Teams")),
         R.cell(f"{len(rows)}/{tour.max_teams or '∞'}")],
    ]
    if total:
        facts.append([R.cell(R.bold("Played")),
                      R.cell(f"{played}/{total} league matches")])
    elif rows:
        facts.append([R.cell(R.bold("Schedule")),
                      R.cell("free-play (no fixture list)")])
    facts.append([R.cell(R.bold("Overseas Rule")), R.cell(overseas.description)])
    rating_line = tournament_service.rating_rule_line(tour)
    if rating_line:
        facts.append([R.cell(R.bold("Rating rule (XI)")),
                      R.cell(rating_line)])

    from services import league_schedule_service
    pitch_rule = league_schedule_service.pitch_rule_text(tour)
    if pitch_rule:
        facts.append([R.cell(R.bold("Pitch")), R.cell(pitch_rule)])
    if tournament_service.owner_enforced(tour):
        facts.append([R.cell(R.bold("Team rule")),
                      R.cell("🔒 owner-locked — only a team's owner and "
                             "co-owners may play with it")])
    from services import injury_service
    if injury_service.enabled_for(tour):
        _e, _chance, cap = injury_service.settings(tour)
        hurt = len(injury_service.active_injuries(session, tour.id))
        facts.append([R.cell(R.bold("Injuries")),
                      R.cell(f"🚑 on — up to {cap} match"
                             f"{'' if cap == 1 else 'es'} out · "
                             + (f"{hurt} sidelined" if hurt
                                else "nobody sidelined"))])

    blocks = [R.heading(f"🏆 {tour.name}", size=1),
              R.table(facts, bordered=True, compact=True)]
    if tour.description:
        blocks.append(R.blockquote([R.paragraph(R.italic(tour.description))]))
    if tournament_service.uses_separate_group_tables(tour):
        blocks.extend(_table_sections_blocks(session, tour, tables))
    elif tables[0][1]:
        blocks.append(R.table(
            [[R.cell(R.bold("#"), header=True, align="center"),
              R.cell(R.bold("TEAM"), header=True),
              R.cell(R.bold("PTS"), header=True, align="right"),
              R.cell(R.bold("W-L"), header=True, align="right"),
              R.cell(R.bold("NRR"), header=True, align="right")]]
            + [[R.cell(str(i), align="center"),
                R.cell(tt.name or "—"),
                R.cell(R.bold(str(tt.points or 0)), align="right"),
                R.cell(f"{tt.won or 0}-{tt.lost or 0}", align="right"),
                R.cell(V._nrr_text(tt._nrr), align="right")]
               for i, tt in enumerate(tables[0][1][:5], 1)],
            bordered=True, striped=True, compact=True,
            caption=R.bold("Top of the table")))
    champion = tournament_service.tournament_champion(session, tour.id)
    if champion:
        blocks.append(R.pullquote(["🥇 ", R.bold(champion.name or "—")],
                                  caption="Champion"))
    blocks.append(R.footer(["Views: ", R.code("/cttable"), " · ",
                            R.code("/ctfixtures"), " · ", R.code("/ctteams"),
                            " · ", R.code("/clsd")]))
    return blocks


@_guarded("injuries")
def injuries_blocks(session, tour, viewer_tg_id=None):
    """The treatment room — the twin of ``render_injuries``."""
    from services import injury_service
    blocks = [R.heading(f"🚑 {tour.name}", size=2),
              R.paragraph(R.bold("Injury List"))]
    if not injury_service.enabled_for(tour):
        blocks.append(R.paragraph(
            "This tournament has no injury system — every player is available "
            "for every match."))
        return blocks
    rows = injury_service.active_injuries(session, tour.id)
    if not rows:
        blocks.append(R.paragraph(["✅ ", R.bold("Nobody is injured."),
                                   " Full squads available."]))
        return blocks

    team_rows = V.teams(session, tour.id)
    names = {tt.id: (tt.name or "—") for tt in team_rows}
    mine = {tt.id for tt in team_rows
            if viewer_tg_id is not None
            and tournament_service.is_team_member(tt, viewer_tg_id)}

    by_team = {}
    for row in rows:
        by_team.setdefault(row.tournament_team_id, []).append(row)

    header = [R.cell(R.bold("PLAYER"), header=True),
              R.cell(R.bold("INJURY"), header=True),
              R.cell(R.bold("OUT"), header=True, align="right")]
    for team_id, hurt in sorted(by_team.items(),
                                key=lambda kv: names.get(kv[0], "")):
        title = [R.bold(names.get(team_id, "Team"))]
        if team_id in mine:
            title.append("  👈 yours")
        cells = [header]
        for row in sorted(hurt, key=lambda r: -(r.matches_remaining or 0)):
            cells.append([R.cell(f"❌ {row.player_name or 'Player'}"),
                          R.cell(row.injury_type),
                          R.cell(injury_service.recovery_span(tour, row),
                                 align="right")])
        blocks.append(R.table(cells, bordered=True, compact=True,
                              caption=title))

    _e, _chance, cap = injury_service.settings(tour)
    blocks.append(R.footer(R.italic(
        f"Injuries are on: up to {cap} match{'' if cap == 1 else 'es'} out. "
        "An injured player cannot be picked in the XI until they are fit.")))
    return blocks


@_guarded("studio")
def studio_blocks(session, tour, view, *, position=None, round_no=0, team_id=0,
                  page=1, viewer_tg_id=None):
    """Native-table twin of the Studio (multi-stage) table and fixtures cards.

    ``render_studio`` fakes these columns with ``<code>`` padding, which only
    lines up while every team name is the same width. This renders the same
    content as a native table the client aligns, so a multi-stage tournament
    reads as well as a flat one. Returns ``None`` for any other view — the
    caller keeps the plain HTML ``render_studio`` builds for overview/teams/
    journey — and ``None`` on any failure, the signal to fall back to that HTML.
    """
    if view not in {"table", "fixtures"}:
        return None
    from services import tournament_studio as studio
    from models import TournamentMatch

    plans, _current, stage = V.studio_selection(session, tour, view, position)
    if not plans:
        return None
    names = {tt.id: (tt.name or "—") for tt in V.teams(session, tour.id)}
    blocks = [R.heading(f"🏆 {tour.name}", size=2)]
    if stage is None:
        blocks.append(R.paragraph(R.italic("Choose a stage from the buttons below.")))
        return blocks
    locked_stage = V.studio_stage_locked(stage)
    name_run = [R.bold(stage.name)] + (["  ", V.LOCK_STAGE] if locked_stage else [])

    if view == "table":
        blocks.append(R.paragraph(["📊 ", *name_run, "  ·  ", R.italic(stage.state)]))
        rows = (studio.stage_table(session, stage)
                if stage.config["format"] in studio.LEAGUE_FORMATS else [])
        if not rows:
            blocks.append(R.paragraph(R.italic(
                f"{V.LOCK_STAGE} This stage is still to come — standings appear once it begins."
                if locked_stage else
                "See Fixtures for the bracket or wait for stage publication.")))
            return blocks
        header = [R.cell(R.bold("#"), header=True, align="center"),
                  R.cell(R.bold("TEAM"), header=True)]
        header += [R.cell(R.bold(label), header=True, align="right")
                   for label in ("P", "W", "PTS", "NRR")]
        cells = [header]
        for row in rows:
            cells.append([
                R.cell(str(row["rank"]), align="center"),
                R.cell(names.get(row["id"], "—")),
                R.cell(str(row["played"]), align="right"),
                R.cell(str(row["won"]), align="right"),
                R.cell(R.bold(f"{row['points']:g}"), align="right"),
                R.cell(V._nrr_text(row["nrr"]), align="right"),
            ])
        blocks.append(R.table(cells, bordered=True, striped=True, compact=True))
        bonuses = [f"{names.get(row['id'], '—')} {row['starting_points']:+g}"
                   for row in rows if row["starting_points"]]
        if bonuses:
            blocks.append(R.paragraph(R.italic("Starting points · " + " · ".join(bonuses))))
        return blocks

    # Fixtures: the whole stage, every round kept and tagged 🔓 (open) or 🔒 (a
    # later round) rather than hidden, so the road ahead reads at a glance.
    blocks.append(R.paragraph(["🗓️ ", *name_run]))
    query = studio.match_query(session, stage)
    if round_no:
        query = query.filter_by(round_no=round_no)
    if team_id:
        query = query.filter((TournamentMatch.team1_id == team_id)
                             | (TournamentMatch.team2_id == team_id))
    fixtures = query.order_by(TournamentMatch.round_no, TournamentMatch.match_no).all()
    count = len(fixtures)
    if not count:
        blocks.append(R.paragraph(R.italic(
            f"{V.LOCK_STAGE} This stage is still to come — its fixtures open when {stage.name} begins."
            if locked_stage else "No fixtures match this selection.")))
        return blocks
    open_rnd = league_schedule_service.open_round(session, tour.id)
    at_once = league_schedule_service.all_at_once(session, tour.id)
    mine = {tt.id for tt in V.teams(session, tour.id)
            if viewer_tg_id is not None
            and tournament_service.is_team_member(tt, viewer_tg_id)}
    page = max(1, page)
    locks = {"any": False}

    def _row(fx):
        def slot(tid, label):
            if tid and tid in names:
                text = names[tid]
                return f"{text} 🏠" if fx.home_team_id and tid == fx.home_team_id else text
            return label or "TBD"
        versus = f"{slot(fx.team1_id, fx.slot1_label)}  vs  {slot(fx.team2_id, fx.slot2_label)}"
        pitch = (fx.pitch_type or "").strip()
        if fx.status == "completed":
            state = ["✅ ", R.italic(fx.result_text or "done")]
            versus = R.strikethrough(versus)
        elif fx.status == "live":
            state = ["🔴 ", R.bold("in progress")]
        else:
            glyph = V.studio_fixture_lock(fx, open_rnd, at_once)
            locks["any"] = locks["any"] or bool(glyph)
            if glyph == V.LOCK_ROUND:
                state = [glyph + " ", R.italic(league_schedule_service.opening_words(fx) if fx.opens_at else "later round")]
            else:
                state = [(glyph + " ") if glyph else "⚪ ",
                         ("🌱 " + pitch) if pitch else R.italic("open")]
        if mine and mine & {fx.team1_id, fx.team2_id} and fx.status != "completed":
            versus = [R.bold("👈 "), versus]
        return [R.cell(R.code(f"#{fx.match_no}"), align="center"),
                R.cell(str(fx.round_no or "—"), align="center"),
                R.cell(versus), R.cell(state)]

    header = [R.cell(R.bold("#"), header=True, align="center"),
              R.cell(R.bold("R"), header=True, align="center"),
              R.cell(R.bold("MATCH"), header=True),
              R.cell(R.bold("STATE"), header=True)]

    my_rows = [_row(fx) for fx in fixtures
               if mine and fx.status != "completed" and mine & {fx.team1_id, fx.team2_id}][:8]
    if my_rows:
        blocks.append(R.table([header] + my_rows, bordered=True, compact=True,
                              caption=R.bold("👈 Your next matches")))

    window = fixtures[20 * (page - 1):20 * page]
    cells = [header] + [_row(fx) for fx in window]
    blocks.append(R.table(cells, bordered=True, striped=True, compact=True,
                          caption=R.bold(f"{stage.name} · {count} matches")))
    if count > 20:
        blocks.append(R.footer(R.italic(
            f"Page {page}/{(count + 19) // 20} · "
            f"/ctfixtures {stage.position} {round_no or 0} {team_id or 0} [page]")))
    legend = "🏠 home side · 🌱 the pitch this match is on · struck-through matches are done."
    if locks["any"]:
        legend = f"{V.LOCK_LEGEND}\n{legend}"
    blocks.append(R.footer(R.italic(legend)))
    return blocks


@_guarded("team management")
def management_blocks(session, tour, viewer_tg_id=None, data=None):
    from services import ctour_management as M
    if data is None:
        data = M.load(session, tour, viewer_tg_id)
    return M.blocks(tour, data)


def render_blocks(session, tour, view, viewer_tg_id=None):
    """The block twin of ``cl_tournament_view.render`` — same view names.

    Returns ``None`` when a view fails to build, which is a signal to the caller
    to send the HTML rendering: a broken block builder must never cost a player
    the answer.
    """
    if view == "management":
        return management_blocks(session, tour, viewer_tg_id=viewer_tg_id)
    try:
        # Studio (multi-stage) tournaments render through ``studio_blocks``; the
        # single-table twins below assume one flat table, so step aside for them
        # (injuries is stage-agnostic and keeps its block twin). Guarded here so a
        # missing/None session falls back to HTML instead of raising.
        from services.tournament_studio import is_enabled
        if is_enabled(session, tour.id) and view != "injuries":
            return None
        if view == "table":
            return table_blocks(session, tour)
        if view == "fixtures":
            return fixtures_blocks(session, tour, viewer_tg_id=viewer_tg_id)
        if view == "teams":
            return teams_blocks(session, tour)
        if view == "injuries":
            return injuries_blocks(session, tour, viewer_tg_id=viewer_tg_id)
        return overview_blocks(session, tour)
    except Exception:
        logger.exception("Challenge League rich view %r failed to build", view)
        return None
