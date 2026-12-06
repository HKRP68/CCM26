"""Read-only player-facing views of a Challenge League Tournament.

The admin site has a full dashboard; this is the same competition rendered for
Telegram — a points table, the fixture list, the field of teams (with their
owners) and a front page tying them together. It is deliberately read-only:
nothing here starts, edits or records a match.

The fixture list is the piece players actually open. Each line shows the surface
the match must be played on and which side is at home, and a match that has been
played is struck through with its result, so a glance says what is left to do.
"Your next matches" means the teams the viewer owns *or co-owns* — a franchise
can be run by several people, and all of them need to see what they have to play.
"""

import logging
from html import escape

from models import (Tournament, TournamentGroup, TournamentTeam, TournamentMatch,
                    TournamentPlayerStats)
from services import league_schedule_service, qualification, tournament_service
from utils.message_chunks import expandable_quotes

logger = logging.getLogger(__name__)

_STATUS_LABEL = {
    "draft": "📝 Draft (not started)",
    "scheduled": "🗓️ Scheduled",
    "active": "🟢 Live",
    "paused": "⏸️ Paused",
    "completed": "🏁 Completed",
    "cancelled": "❌ Cancelled",
}

_STAGE_LABEL = {
    "league": "League", "group": "Group",
    "quarterfinal": "Quarter-final", "semifinal": "Semi-final",
    "qualifier1": "Qualifier 1", "eliminator": "Eliminator",
    "qualifier2": "Qualifier 2", "final": "Final",
    "round_of_16": "Round of 16", "round_of_32": "Round of 32",
}

# Views the hub card can switch between, in tab order. "injuries" is only worth
# a tab when the tournament actually has them on — see ``views_for``.
VIEWS = ("overview", "table", "fixtures", "teams", "injuries", "management")


def views_for(tour):
    """The views worth showing for this tournament."""
    from services import injury_service
    out = [v for v in VIEWS if v != "management"]
    if not injury_service.enabled_for(tour):
        out = [v for v in out if v != "injuries"]
    # The Team Management tab appears only when the tournament has opted into the
    # advanced dynamics system (the global master switch is checked when the view
    # itself renders, so the tab never lies about being available).
    if getattr(tour, "dynamics_enabled", False):
        out.append("management")
    return tuple(out)


def status_label(tour):
    """A tournament's lifecycle status as a badge players can read."""
    return _STATUS_LABEL.get((tour.status or "").lower(), tour.status or "—")


def _nrr_text(value):
    """Net run rate, always signed — a leading '+' reads as deliberate."""
    return f"{value:+.3f}"


def active_tournament(session):
    """The live Challenge League tournament, or None."""
    return tournament_service.get_active_tournament(
        session, kind=tournament_service.KIND_CHALLENGE)


def active_tournaments(session):
    """Every live Challenge League tournament (one per league), newest first."""
    return tournament_service.get_active_tournaments(
        session, kind=tournament_service.KIND_CHALLENGE)


def teams(session, tournament_id):
    """Participating teams in display order."""
    return (session.query(TournamentTeam)
            .filter_by(tournament_id=int(tournament_id))
            .order_by(TournamentTeam.sort_order, TournamentTeam.id).all())


# ──────────────────────────────────────────────────────────────────────
# Renderers — each returns one HTML message body
# ──────────────────────────────────────────────────────────────────────

def render_table(session, tour):
    """The points table as an HTML message body."""
    studio = render_studio(session, tour, "table")
    if studio is not None:
        return studio
    tables = tournament_service.standings_tables(session, tour)
    if tables == [(None, [])]:
        return (f"🏆 <b>{escape(tour.name)}</b>\n"
                "No teams have been added to this tournament yet.")
    played, total = tournament_service.league_progress(session, tour.id)
    out = [f"🏆 <b>{escape(tour.name)}</b> — Points Table",
           status_label(tour)
           + (f" · {played}/{total} league matches played" if total else "")]
    out.extend(_table_sections_html(session, tour, tables))
    champion = tournament_service.tournament_champion(session, tour.id)
    if champion:
        out += ["", f"🥇 <b>Champion:</b> {escape(champion.name or '—')}"]
    return "\n".join(out)


def table_sections(session, tour, tables):
    """Attach qualification marks and race lines to their standings table."""
    marks, spots = qualification.table_marks(session, tour)
    for group, rows in tables:
        section_marks = {tt.id: marks[tt.id] for tt in rows if tt.id in marks}
        race = qualification.race_lines(
            rows, section_marks, spots, limit=None if group is not None else 8)
        yield group, rows, section_marks, spots, race


def _table_sections_html(session, tour, tables):
    if not tables:
        return ["", "No groups have been added to this tournament yet."]
    out = []
    for group, rows, marks, spots, race in table_sections(session, tour, tables):
        out.append("")
        if group is not None:
            out.append(f"<b>{escape(group.name)}</b>")
        if not rows:
            out.append("<i>No teams in this group yet.</i>")
            continue
        points_label = "PTS" if group is not None else "Pts"
        out.append(f"<code>#   TEAM            P  W  L  T {points_label}   NRR</code>")
        for i, tt in enumerate(rows, 1):
            name = tournament_service.table_name_cell(tt)
            mark = getattr(marks.get(tt.id), "mark", None) or " "
            out.append(
                f"<code>{i:>2}{mark} {escape(name)} "
                f"{tt.played or 0:>2} {tt.won or 0:>2} "
                f"{tt.lost or 0:>2} {tt.tied or 0:>2} "
                f"{tt.points or 0:>3} {_nrr_text(tt._nrr):>6}</code>")
        out += tournament_service.points_adjust_footnote(rows)
        if marks:
            out += ["", qualification.legend(spots)]
        if race:
            out += [f"🎯 <b>Race for the top {spots}</b>"]
            out += [f"• {escape(line)}" for line in race]
    return out


# How many fixtures the schedule shows without a tap. Everything past this
# still ships — it goes into an expandable blockquote (a ``details`` block in
# the rich rendering), because "…and 22 more." is not a schedule: the fixture
# somebody opened this card for was usually one of the 22.
FIXTURE_OPEN = 20


def render_fixtures(session, tour, viewer_tg_id=None, limit=None):
    """The fixture list as an HTML message body.

    A completed fixture is struck through and carries its result; a live one is
    flagged as in progress. When the viewer owns a team, their own remaining
    fixtures are pulled out into a "Your next matches" block — the thing a team
    owner actually opens this for.

    **Every** fixture is rendered. ``limit`` caps how many are shown open, and
    defaults to :data:`FIXTURE_OPEN`; the rest are behind Telegram's own tap-to-
    expand rather than dropped. A schedule long enough to outgrow one message is
    split across sends by ``rich_message.html_parts``, which never cuts inside a
    blockquote.
    """
    studio = render_studio(session, tour, "fixtures")
    if studio is not None:
        return studio
    limit = FIXTURE_OPEN if limit is None else int(limit)
    fixtures = (session.query(TournamentMatch)
                .filter_by(tournament_id=tour.id)
                .order_by(TournamentMatch.round_no, TournamentMatch.match_no,
                          TournamentMatch.id).all())
    rows = teams(session, tour.id)
    names = {tt.id: (tt.name or "—") for tt in rows}
    header = [f"🗓️ <b>{escape(tour.name)}</b> — Fixtures"]
    if not fixtures:
        header += ["",
                   "No schedule has been generated yet — this tournament is "
                   "free-play: any two participating teams can start a match."]
        return "\n".join(header)
    from services import league_schedule_service
    fixtures, locked, progress = league_schedule_service.split_open_round(
        session, tour.id, fixtures)
    banner = league_schedule_service.round_banner(progress, locked, tour)
    if banner:
        header.append(f"🔵 <b>{banner}</b>")

    # "Yours" means owner *or* co-owner: a franchise can be run by more than
    # one person, and they all need to see the matches they have to play.
    mine = {tt.id for tt in rows
            if viewer_tg_id is not None
            and tournament_service.is_team_member(tt, viewer_tg_id)}

    def _slot(team_id, label, home_id):
        if team_id and team_id in names:
            text = escape(names[team_id])
            return f"{text} 🏠" if home_id and team_id == home_id else text
        return escape(label or "TBD")

    from services.tournament_match_settings import fixture_sections
    sections = fixture_sections(fixtures)
    fixtures = [fx for _label, group in sections for fx in group]
    my_lines, all_lines = [], []
    lines_by_id = {}
    for fx in fixtures:
        stage = _STAGE_LABEL.get(fx.stage or "league", (fx.stage or "").title())
        a = _slot(fx.team1_id, fx.slot1_label, fx.home_team_id)
        b = _slot(fx.team2_id, fx.slot2_label, fx.home_team_id)
        tag = f"M{fx.match_no}" if fx.match_no else stage
        pitch = (fx.pitch_type or "").strip()
        if fx.status == "completed":
            body = f"✅ <s>{a} vs {b}</s> — {escape(fx.result_text or 'done')}"
            if league_schedule_service._replay_allowed(session, fx, tour):
                body += " · <i>🔁 can still be played</i>"
        elif fx.status == "live":
            body = f"🔴 {a} vs {b} — <i>in progress</i>"
        else:
            body = f"⚪ {a} vs {b}"
            if pitch:
                body += f" · 🌱 {escape(pitch)}"
            if (fx.venue or "").strip():
                body += f" · 🏟️ {escape(fx.venue)}"
        line = f"<code>{tag}</code> {body}"
        all_lines.append(line)
        lines_by_id[fx.id] = line
        if mine and fx.status != "completed" and mine & {fx.team1_id, fx.team2_id}:
            my_lines.append(line)

    out = list(header)
    if my_lines:
        out += ["", "<b>Your next matches</b>"] + my_lines[:8]
    out += ["", "<b>This round & results</b>" if progress else "<b>Full schedule</b>"]
    for label, group in sections:
        lines = [lines_by_id[fx.id] for fx in group]
        out += ["", f"<b>{escape(label)}</b> · {len(lines)} matches"]
        out += lines[:limit]
        if lines[limit:]:
            out.append("<i>👇 More matches (tap to expand)</i>")
            out += expandable_quotes(lines[limit:])
    if tour.knockout_generated:
        out += ["", "🏆 Playoff bracket as a picture: /tbracket"]
    out += ["", "<i>🏠 home side · 🌱 the pitch this match must be played on · "
                "struck-through matches are done.</i>"]
    return "\n".join(out)


# ──────────────────────────────────────────────────────────────────────
# Finding one team by the name a player typed
# ──────────────────────────────────────────────────────────────────────
#
# ``/clsd <TEAM NAME>`` is typed by hand, in a chat, usually on a phone. It has
# to cope with case, with the short name everybody actually uses ("MI"), and
# with a half-typed name — and when it genuinely cannot tell two teams apart it
# has to say so rather than guess, because guessing shows somebody the wrong
# schedule and they act on it.

def _norm(text):
    """Casefold and squeeze whitespace — the form names are compared in."""
    return " ".join(str(text or "").split()).casefold()


def _initials(name):
    """``"Mumbai Indians"`` → ``"mi"``, so the short form people say out loud
    finds the team even when nobody entered a ``short_name``."""
    parts = [p for p in str(name or "").split() if p]
    return "".join(p[0] for p in parts).casefold() if len(parts) > 1 else ""


def find_team(session, tournament_id, query):
    """``(team, candidates)`` for a typed team name.

    Exactly one of the two is meaningful: a resolved ``team`` with an empty
    ``candidates``, or ``None`` plus every team the query could have meant (which
    is empty when it matched nothing at all). Matching runs strongest-first —
    exact name, exact short name or initials, prefix, then substring — and stops
    at the first round that matches, so typing the full name of a team whose name
    is also the prefix of another still lands on the one that was typed.
    """
    rows = teams(session, tournament_id)
    q = _norm(query)
    if not q:
        return None, rows

    def _pick(predicate):
        return [tt for tt in rows if predicate(tt)]

    for predicate in (
            lambda tt: _norm(tt.name) == q,
            lambda tt: _norm(tt.short_name) == q or _initials(tt.name) == q,
            lambda tt: _norm(tt.name).startswith(q),
            lambda tt: q in _norm(tt.name)):
        hits = _pick(predicate)
        if len(hits) == 1:
            return hits[0], []
        if hits:
            return None, hits
    return None, []


def team_form(session, tournament_id, team_id, limit=5):
    """The team's last ``limit`` results, most recent first: ``['W', 'L', …]``.

    'T' covers a tie and 'N' a no-result — a completed fixture with no winner is
    one or the other, and neither is a loss.
    """
    rows = (session.query(TournamentMatch)
            .filter_by(tournament_id=int(tournament_id), status="completed")
            .filter((TournamentMatch.team1_id == int(team_id))
                    | (TournamentMatch.team2_id == int(team_id)))
            .order_by(TournamentMatch.round_no.desc(),
                      TournamentMatch.match_no.desc(),
                      TournamentMatch.id.desc()).limit(int(limit)).all())
    out = []
    for fx in rows:
        if fx.winner_team_id == int(team_id):
            out.append("W")
        elif fx.winner_team_id:
            out.append("L")
        else:
            out.append("T")
    return out


_FORM_EMOJI = {"W": "🟢", "L": "🔴", "T": "🟡", "N": "⚪"}


def _standing_of(session, tour, team):
    """The team's position, row, table size and group, when it has a standing."""
    group = None
    if tournament_service.uses_separate_group_tables(tour):
        if team.group_id is None:
            return None
        group = session.get(TournamentGroup, team.group_id)
        if group is None or group.tournament_id != tour.id:
            return None
    rows = tournament_service.points_table(
        session, tour.id, group_id=group.id if group is not None else None)
    for i, tt in enumerate(rows, 1):
        if tt.id == team.id:
            return i, tt, len(rows), group
    return None


# ── Who runs a team, by name — never as a mention ────────────────────
#
# /clsd and /teamowner name a team's owner and co-owners. Printing them as
# ``@handle`` would ping every one of them each time anybody looked a team up,
# so the handle is shown as plain text (``ana_07``, not ``@ana_07``) — the same
# rule ``services.display_name`` sets for every other read-only listing.

def _plain_handle(user):
    """A user's handle (no ``@``), else first name, else team name, else ''."""
    if user is None:
        return ""
    for value in (getattr(user, "username", None),
                  getattr(user, "first_name", None),
                  getattr(user, "team_name", None)):
        text = (value or "").strip().lstrip("@").strip()
        if text:
            return text
    return ""


def team_owner_names(session, team):
    """``(owner, [co_owners])`` as plain, *unescaped* text — never a mention.

    The owner is the user's Telegram handle when the bot knows them, else the
    name the admin typed when assigning the team, else the bare id. A Lets Play
    team has no owner of record — the person playing it is its owner. ``owner``
    is ``""`` when nobody owns the team.
    """
    from models import User
    owner_id = (getattr(team, "owner_tg_id", None)
                or getattr(team, "user_tg_id", None))
    co_ids = [i for i in tournament_service.co_owner_ids(team)
              if not owner_id or i != int(owner_id)]
    ids = ([int(owner_id)] if owner_id else []) + co_ids
    users = {}
    if ids:
        users = {u.telegram_id: u for u in
                 session.query(User).filter(User.telegram_id.in_(ids)).all()}

    owner = ""
    if owner_id:
        owner = (_plain_handle(users.get(int(owner_id)))
                 or (team.owner_name or "").strip().lstrip("@").strip()
                 or str(owner_id))
    elif (team.owner_name or "").strip():
        owner = team.owner_name.strip().lstrip("@").strip()
    co = [_plain_handle(users.get(i)) or str(i) for i in co_ids]
    return owner, co


def owners_html(session, team):
    """``👤 ana · 🤝 bob, cy`` as escaped HTML, or ``""`` for an unowned team."""
    owner, co = team_owner_names(session, team)
    if not owner and not co:
        return ""
    text = f"👤 {escape(owner)}" if owner else "👤 <i>no owner</i>"
    if co:
        text += " · 🤝 " + ", ".join(escape(c) for c in co)
    return text


def render_team_owners(session, tours, only=None):
    """The ``/teamowner`` card: every team in each live tournament, with the
    owner and co-owners named — as plain text, so nobody listed is pinged.

    ``only`` narrows the card to one ``TournamentTeam``.
    """
    out = ["👑 <b>Team owners</b>"]
    for tour in tours:
        rows = teams(session, tour.id)
        if only is not None:
            rows = [tt for tt in rows if tt.id == only.id]
        if not rows:
            continue
        out += ["", f"🏆 <b>{escape(tour.name or '—')}</b>"]
        for i, tt in enumerate(rows, 1):
            who = owners_html(session, tt) or "<i>unowned</i>"
            out.append(f"{i}. <b>{escape(tt.name or '—')}</b> — {who}")
    if len(out) == 1:
        out += ["", "No teams have been entered yet."]
    else:
        out += ["", "<i>👤 owner · 🤝 co-owners</i>"]
    return "\n".join(out)


def render_team_schedule(session, tour, team, viewer_tg_id=None, limit=40):
    """One team's whole tournament on a single card — the ``/clsd`` answer.

    The fixture list (``render_fixtures``) is the competition seen from above:
    every match, in order, with the viewer's own pulled to the top. This is the
    competition seen from inside one dressing room — where that team stands, how
    it has been going, who it plays next and on what, and every result it has
    already posted, each one marked won or lost *from this team's side* rather
    than by which name sits on the left.
    """
    journey = render_studio(session, tour, "journey", team_id=team.id)
    if journey is not None:
        return journey
    name = escape(team.name or "—")
    fixtures = (session.query(TournamentMatch)
                .filter_by(tournament_id=tour.id)
                .filter((TournamentMatch.team1_id == team.id)
                        | (TournamentMatch.team2_id == team.id))
                .order_by(TournamentMatch.round_no, TournamentMatch.match_no,
                          TournamentMatch.id).all())
    rows = teams(session, tour.id)
    names = {tt.id: (tt.name or "—") for tt in rows}

    # Whether this is the viewer's own team is decided up front: it belongs on
    # the card whether or not the team has any fixtures yet, and an owner
    # opening their brand-new franchise is exactly the person who needs telling
    # which one they are looking at.
    mine = (viewer_tg_id is not None
            and tournament_service.is_team_member(team, viewer_tg_id))
    who = owners_html(session, team)
    out = [f"🗓️ <b>{name}</b>{f' ({who})' if who else ''}"
           f"{' 👈 <b>your team</b>' if mine else ''}"
           f" — {escape(tour.name)}"]

    # ── Where they stand ──
    result = _standing_of(session, tour, team)
    if result is not None:
        pos, standing, total, group = result
        scope = f" of {total} in {escape(group.name)}" if group is not None else ""
        if (standing.played or 0) >= 0:
            out.append(
                f"📊 <b>#{pos}</b>{scope} · {standing.played or 0}P "
                f"{standing.won or 0}W {standing.lost or 0}L {standing.tied or 0}T · "
                f"<b>{standing.points or 0}</b> pts · NRR {_nrr_text(standing._nrr)}")
    form = team_form(session, tour.id, team.id)
    if form:
        out.append("📈 <b>Form:</b> "
                   + " ".join(_FORM_EMOJI.get(f, "⚪") for f in reversed(form))
                   + "  <i>(oldest → latest)</i>")
    from services import league_schedule_service
    pitch_label = league_schedule_service.team_pitch_label(tour, team)
    if pitch_label:
        out.append(f"🏟️ <b>{pitch_label[0]}:</b> 🌱 {escape(pitch_label[1])}")

    if not fixtures:
        out += ["", "No fixtures are scheduled for this team yet — this "
                    "tournament is free-play: any two participating teams can "
                    "start a match."]
        return "\n".join(out)

    def _line(fx):
        """One fixture, written from this team's point of view."""
        other_id = fx.team2_id if fx.team1_id == team.id else fx.team1_id
        other = escape(names.get(other_id) or
                       (fx.slot2_label if fx.team1_id == team.id
                        else fx.slot1_label) or "TBD")
        at_home = fx.home_team_id == team.id
        venue = "🏠 vs" if at_home else ("✈️ at" if fx.home_team_id else "vs")
        stage = _STAGE_LABEL.get(fx.stage or "league", (fx.stage or "").title())
        tag = f"M{fx.match_no}" if fx.match_no else stage
        if fx.status == "completed":
            if fx.winner_team_id == team.id:
                mark = "✅ <b>WON</b>"
            elif fx.winner_team_id:
                mark = "❌ <b>LOST</b>"
            else:
                mark = "🤝 <b>TIED</b>"
            body = f"{mark} {venue} {other} — {escape(fx.result_text or 'done')}"
        elif fx.status == "live":
            body = f"🔴 {venue} {other} — <i>in progress</i>"
        else:
            body = f"⚪ {venue} {other}"
            pitch = (fx.pitch_type or "").strip()
            if pitch:
                body += f" · 🌱 {escape(pitch)}"
            if (fx.venue or "").strip():
                body += f" · 🏟️ {escape(fx.venue)}"
        return f"<code>{tag}</code> {body}"

    fixtures, locked, _progress = league_schedule_service.split_open_round(
        session, tour.id, fixtures)
    upcoming = [fx for fx in fixtures if fx.status != "completed"]
    played = [fx for fx in fixtures if fx.status == "completed"]

    def _section(title, entries):
        """A block of fixtures: the first ``limit`` open, the rest a tap away."""
        lines = [_line(fx) for fx in entries]
        out = [title] + lines[:limit]
        rest = lines[limit:]
        if rest:
            out.append(f"<b>👇 {len(rest)} more</b> <i>(tap to expand)</i>")
            out += expandable_quotes(rest)
        return out

    if upcoming:
        out += [""] + _section(f"<b>Next up</b> ({len(upcoming)} to play)",
                               upcoming)
    elif locked:
        out += ["", "<b>Next up</b>", "<i>Nothing to play this round — the "
                "next round opens once every match in it is finished.</i>"]
    else:
        out += ["", "<b>Next up</b>", "<i>Nothing left to play — "
                "every fixture is done.</i>"]
    if locked:
        out.append(f"<i>🔒 {locked} more league match"
                   f"{'es' if locked != 1 else ''} in later rounds.</i>")
    if played:
        # Newest first, so the ones a tap away are the oldest — which is the
        # right way round for a results list, and never drops one.
        out += [""] + _section(f"<b>Results</b> ({len(played)})",
                               list(reversed(played)))

    out += ["", "<i>🏠 home · ✈️ away · 🌱 the pitch this match must be played "
                "on.</i>"]
    return "\n".join(out)


# ══════════════════════════════════════════════════════════════════════
# /teamtourstats — one team's numbers, not its schedule
# ══════════════════════════════════════════════════════════════════════
#
# ``render_team_schedule`` answers "what do we play next?". This answers the
# other half of the same question: "how have we actually been doing?" — the
# standing and form, what the team scores and concedes, its best and worst days
# with the bat, and which of its own players are carrying it.
#
# Everything here is derived from the recorded matches and the tournament's
# player-stat rows, so correcting or deleting a match moves this card exactly as
# it moves the points table.


def _overs_text(balls):
    """Balls as cricket overs — ``27`` → ``4.3``."""
    balls = int(balls or 0)
    return f"{balls // 6}.{balls % 6}" if balls % 6 else str(balls // 6)


def _run_rate(runs, balls):
    """Runs per over, or ``None`` when nothing has been bowled."""
    balls = int(balls or 0)
    return (int(runs or 0) / (balls / 6.0)) if balls else None


def team_innings(session, tournament_id, team_id):
    """Every completed innings this team has batted, newest fixture last.

    Returns ``[{runs, wickets, balls, opponent_id, won, match}, …]``. Which
    innings belongs to which side is fixed by the schema: innings 1 is always
    ``team1``'s and innings 2 always ``team2``'s — the same mapping
    ``recompute_standings`` builds net run-rate from.
    """
    tid, team_id = int(tournament_id), int(team_id)
    rows = (session.query(TournamentMatch)
            .filter_by(tournament_id=tid, status="completed")
            .filter((TournamentMatch.team1_id == team_id)
                    | (TournamentMatch.team2_id == team_id))
            .order_by(TournamentMatch.round_no, TournamentMatch.match_no,
                      TournamentMatch.id).all())
    out = []
    for fx in rows:
        first = fx.team1_id == team_id
        runs = fx.inn1_runs if first else fx.inn2_runs
        if runs is None:
            continue    # a walkover or a manually recorded result with no score
        out.append({
            "runs": int(runs or 0),
            "wickets": int((fx.inn1_wickets if first else fx.inn2_wickets) or 0),
            "balls": int((fx.inn1_balls if first else fx.inn2_balls) or 0),
            "conceded": int((fx.inn2_runs if first else fx.inn1_runs) or 0),
            "conceded_wickets": int((fx.inn2_wickets if first else fx.inn1_wickets) or 0),
            # The balls this team *bowled* — the other innings. Economy read off
            # their own batting balls would be a different number entirely.
            "conceded_balls": int((fx.inn2_balls if first else fx.inn1_balls) or 0),
            "opponent_id": fx.team2_id if first else fx.team1_id,
            "won": fx.winner_team_id == team_id,
            "match": fx,
        })
    return out


def team_player_stats(session, tour, team):
    """The tournament's player-stat rows belonging to this team.

    Rows carry the team name they were played under, which is what the stat
    leaderboards show — so the name is the primary key here too. A Lets Play
    team *is* a person, though, and a player who renames their team mid-run
    would otherwise vanish from their own card; for those the owning user is
    used as a fallback identity.
    """
    rows = (session.query(TournamentPlayerStats)
            .filter_by(tournament_id=int(tour.id)).all())
    wanted = _norm(team.name)
    mine = [r for r in rows if _norm(r.team_name) == wanted]
    if mine or not getattr(team, "user_tg_id", None):
        return mine
    from models import User
    owner = (session.query(User)
             .filter(User.telegram_id == int(team.user_tg_id)).first())
    if owner is None:
        return mine
    return [r for r in rows if r.user_id == owner.id]


def _best_batting(rows, limit=3):
    """Top run-scorers — runs first, then the better strike rate."""
    scored = [r for r in rows if (r.bat_runs or 0) > 0]
    scored.sort(key=lambda r: ((r.bat_runs or 0),
                               (r.bat_runs or 0) / (r.bat_balls or 1)),
                reverse=True)
    return scored[:limit]


def _best_bowling(rows, limit=3):
    """Top wicket-takers — wickets first, then the better economy."""
    took = [r for r in rows if (r.bowl_wickets or 0) > 0]
    took.sort(key=lambda r: ((r.bowl_wickets or 0),
                             -((r.bowl_runs or 0) / ((r.bowl_balls or 1) / 6.0))))
    took.reverse()
    return took[:limit]


def render_team_stats(session, tour, team, viewer_tg_id=None):
    """One team's tournament, by the numbers — the ``/teamtourstats`` answer."""
    name = escape(team.name or "—")
    mine = (viewer_tg_id is not None
            and tournament_service.is_team_member(team, viewer_tg_id))
    out = [f"📊 <b>{name}</b>{' 👈 <b>your team</b>' if mine else ''}"
           f" — {escape(tour.name)}", f"{status_label(tour)}"]

    # ── Where they stand ──────────────────────────────────────────────
    result = _standing_of(session, tour, team)
    if result is not None:
        pos, standing, total, group = result
        scope = f" in {escape(group.name)}" if group is not None else ""
        out += ["", "<b>🏆 Standing</b>",
                f"Position: <b>#{pos}</b> of {total}{scope} · "
                f"<b>{standing.points or 0}</b> pts",
                f"Played {standing.played or 0} · "
                f"W {standing.won or 0} · L {standing.lost or 0} · "
                f"T {standing.tied or 0}",
                f"Net run rate: <b>{_nrr_text(standing._nrr)}</b>"]
        adjust = int(standing.points_adjust or 0)
        if adjust:
            note = (standing.points_adjust_note or "").strip()
            out.append(f"Points adjustment: <b>{adjust:+d}</b>"
                       + (f" — <i>{escape(note)}</i>" if note else ""))
    form = team_form(session, tour.id, team.id)
    if form:
        out.append("Form: "
                   + " ".join(_FORM_EMOJI.get(f, "⚪") for f in reversed(form))
                   + "  <i>(oldest → latest)</i>")

    innings = team_innings(session, tour.id, team.id)
    if not innings:
        out += ["", "<i>No completed match with a recorded score yet — the "
                    "batting and bowling numbers appear once this team has "
                    "played one.</i>"]
        return "\n".join(out)

    names = {tt.id: (tt.name or "—") for tt in teams(session, tour.id)}

    def _versus(entry):
        return escape(names.get(entry["opponent_id"]) or "—")

    # ── With the bat ──────────────────────────────────────────────────
    runs_for = sum(e["runs"] for e in innings)
    balls_for = sum(e["balls"] for e in innings)
    wkts_lost = sum(e["wickets"] for e in innings)
    rr_for = _run_rate(runs_for, balls_for)
    best = max(innings, key=lambda e: e["runs"])
    worst = min(innings, key=lambda e: e["runs"])
    out += ["", "<b>🏏 With the bat</b>",
            f"Runs: <b>{runs_for:,}</b> in {_overs_text(balls_for)} overs"
            + (f" · RR <b>{rr_for:.2f}</b>" if rr_for is not None else ""),
            f"Average total: <b>{runs_for // len(innings)}</b> "
            f"({wkts_lost} wickets lost across {len(innings)} innings)",
            f"Highest: <b>{best['runs']}/{best['wickets']}</b> vs {_versus(best)}"]
    if worst is not best:
        out.append(f"Lowest: <b>{worst['runs']}/{worst['wickets']}</b> "
                   f"vs {_versus(worst)}")

    # ── With the ball ─────────────────────────────────────────────────
    runs_against = sum(e["conceded"] for e in innings)
    balls_against = sum(e["conceded_balls"] for e in innings)
    rr_against = _run_rate(runs_against, balls_against)
    tightest = min(innings, key=lambda e: e["conceded"])
    out += ["", "<b>🎯 With the ball</b>",
            f"Conceded: <b>{runs_against:,}</b>"
            + (f" · RR <b>{rr_against:.2f}</b>" if rr_against is not None else ""),
            f"Best defence: <b>{tightest['conceded']}/"
            f"{tightest['conceded_wickets']}</b> vs {_versus(tightest)}"]

    # ── Who is doing it ───────────────────────────────────────────────
    rows = team_player_stats(session, tour, team)
    batters = _best_batting(rows)
    bowlers = _best_bowling(rows)
    if batters or bowlers:
        out += ["", "<b>⭐ Leading the way</b>"]
    for r in batters:
        sr = ((r.bat_runs or 0) / r.bat_balls * 100.0) if r.bat_balls else None
        out.append(f"🏏 {escape(r.name or 'Player')} — <b>{r.bat_runs}</b> runs"
                   + (f" · SR {sr:.1f}" if sr is not None else "")
                   + f" · HS {r.highest_score}")
    for r in bowlers:
        econ = _run_rate(r.bowl_runs, r.bowl_balls)
        figure = (f" · Best {r.best_bowl_wickets}/{r.best_bowl_runs}"
                  if (r.best_bowl_runs or -1) >= 0 else "")
        out.append(f"🎯 {escape(r.name or 'Player')} — "
                   f"<b>{r.bowl_wickets}</b> wkts"
                   + (f" · Econ {econ:.2f}" if econ is not None else "")
                   + figure)

    out += ["", "<i>🗓️ /clsd for this team's fixtures and results · "
                "🏆 /tournamentstats for the tournament-wide leaderboards.</i>"]
    return "\n".join(out)


def render_teams(session, tour):
    """The field of teams, with owners, as an HTML message body."""
    studio = render_studio(session, tour, "teams")
    if studio is not None:
        return studio
    rows = teams(session, tour.id)
    out = [f"👥 <b>{escape(tour.name)}</b> — Teams "
           f"({len(rows)}/{tour.max_teams or '∞'})"]
    if not rows:
        out += ["", "No teams have been entered yet."]
        return "\n".join(out)
    owned = tournament_service.owner_enforced(tour)
    out.append("")
    for i, tt in enumerate(rows, 1):
        # Plain text, never a mention: a team list must not ping everyone in it.
        owner = (tt.owner_name or "").strip()
        if tt.owner_tg_id and not owner:
            owner = str(tt.owner_tg_id)
        extras = len(tournament_service.co_owner_ids(tt))
        if owner:
            suffix = f" · 👤 {escape(owner)}"
        elif extras:
            suffix = " · 👤 <i>no owner</i>"
        else:
            suffix = " · <i>unowned</i>" if owned else ""
        if extras:
            suffix += f" 🤝 +{extras}"
        pitch_label = league_schedule_service.team_pitch_label(tour, tt)
        if pitch_label:
            suffix += f" · 🌱 {escape(pitch_label[1])}"
        out.append(f"{i}. <b>{escape(tt.name or '—')}</b>{suffix}")
    if owned:
        out += ["", "<i>🔒 Owner-locked: only a team's owner and its co-owners "
                    "(🤝) may play with it.</i>"]
    return "\n".join(out)


def render_overview(session, tour):
    """The tournament's front page as an HTML message body."""
    studio = render_studio(session, tour, "overview")
    if studio is not None:
        return studio
    rows = teams(session, tour.id)
    played, total = tournament_service.league_progress(session, tour.id)
    tables = tournament_service.standings_tables(session, tour)
    overseas = tournament_service.tournament_overseas_rule(session, tour)
    out = [f"🏆 <b>{escape(tour.name)}</b>",
           "━━━━━━━━━━━━━━━━━━━",
           f"<b>Status:</b> {status_label(tour)}",
           f"<b>League:</b> {escape(tour.league_name or '—')}",
           f"<b>Format:</b> {escape(tour.format or 'League')} · {tour.overs} overs",
           f"<b>Teams:</b> {len(rows)}/{tour.max_teams or '∞'}"]
    if total:
        out.append(f"<b>Played:</b> {played}/{total} league matches")
    elif rows:
        out.append("<b>Schedule:</b> free-play (no fixture list)")
    out.append(f"<b>Overseas Rule:</b> {overseas.description}")
    rating_line = tournament_service.rating_rule_line(tour)
    if rating_line:
        out.append(f"<b>Rating rule (XI):</b> {escape(rating_line)}")
    from services import league_schedule_service
    pitch_rule = league_schedule_service.pitch_rule_text(tour)
    if pitch_rule:
        out.append(f"<b>Pitch:</b> {escape(pitch_rule)}")
    if tournament_service.owner_enforced(tour):
        out.append("<b>Team rule:</b> 🔒 owner-locked — only a team's owner "
                   "and co-owners may play with it")
    from services import injury_service
    if injury_service.enabled_for(tour):
        _e, _chance, cap = injury_service.settings(tour)
        hurt = len(injury_service.active_injuries(session, tour.id))
        out.append(f"<b>Injuries:</b> 🚑 on — up to {cap} match"
                   f"{'' if cap == 1 else 'es'} out"
                   + (f" · {hurt} player{'' if hurt == 1 else 's'} sidelined"
                      if hurt else " · nobody sidelined"))
    if tour.description:
        out += ["", f"<i>{escape(tour.description)}</i>"]
    if tournament_service.uses_separate_group_tables(tour):
        out.extend(_table_sections_html(session, tour, tables))
    elif tables[0][1]:
        out += ["", "<b>Top of the table</b>"]
        for i, tt in enumerate(tables[0][1][:5], 1):
            out.append(f"{i}. {escape(tt.name or '—')} — "
                       f"{tt.points or 0} pts ({tt.won or 0}W {tt.lost or 0}L) "
                       f"NRR {_nrr_text(tt._nrr)}")
    champion = tournament_service.tournament_champion(session, tour.id)
    if champion:
        out += ["", f"🥇 <b>Champion:</b> {escape(champion.name or '—')}"]
    out.append("━━━━━━━━━━━━━━━━━━━")
    out.append("All tournament commands: /tourhelp")
    return "\n".join(out)


def render_injuries(session, tour, viewer_tg_id=None):
    """The treatment room: who is out, for what, and for how much longer."""
    from services import injury_service
    head = f"🚑 <b>{escape(tour.name)}</b> — Injury List"
    if not injury_service.enabled_for(tour):
        return (f"{head}\n\nThis tournament has no injury system — "
                "every player is available for every match.")
    rows = injury_service.active_injuries(session, tour.id)
    names = {tt.id: (tt.name or "—") for tt in teams(session, tour.id)}
    if not rows:
        return f"{head}\n\n✅ Nobody is injured. Full squads available."

    mine = {tt.id for tt in teams(session, tour.id)
            if viewer_tg_id is not None
            and tournament_service.is_team_member(tt, viewer_tg_id)}

    by_team = {}
    for row in rows:
        by_team.setdefault(row.tournament_team_id, []).append(row)

    out = [head, ""]
    for team_id, hurt in sorted(
            by_team.items(), key=lambda kv: names.get(kv[0], "")):
        flag = " 👈 <b>yours</b>" if team_id in mine else ""
        out.append(f"<b>{escape(names.get(team_id, 'Team'))}</b>{flag}")
        for row in sorted(hurt, key=lambda r: -(r.matches_remaining or 0)):
            n = int(row.matches_remaining or 0)
            span = "1 more match" if n == 1 else f"{n} more matches"
            out.append(f"  ❌ {escape(row.player_name or 'Player')} — "
                       f"{escape(row.injury_type)} · out {span}")
        out.append("")
    _e, chance, cap = injury_service.settings(tour)
    out.append(f"<i>Injuries are on: up to {cap} match"
               f"{'' if cap == 1 else 'es'} out. An injured player cannot be "
               "picked in the XI until they are fit.</i>")
    return "\n".join(out)


def render(session, tour, view, viewer_tg_id=None):
    """Render one of the hub's views by name."""
    if view == "table":
        return render_table(session, tour)
    if view == "fixtures":
        return render_fixtures(session, tour, viewer_tg_id=viewer_tg_id)
    if view == "teams":
        return render_teams(session, tour)
    if view == "injuries":
        return render_injuries(session, tour, viewer_tg_id=viewer_tg_id)
    if view == "management":
        return render_team_dynamics(session, tour, viewer_tg_id=viewer_tg_id)
    return render_overview(session, tour)


def _dyn_meter(value):
    """A tiny 5-cell meter for a 0..100 stat."""
    try:
        v = max(0, min(100, int(value)))
    except (TypeError, ValueError):
        v = 50
    filled = round(v / 20)
    return "▰" * filled + "▱" * (5 - filled)


def _morale_word(v):
    return "riding high" if v >= 66 else ("low on confidence" if v < 34 else "steady")


def _unity_word(v):
    return "tight-knit" if v >= 66 else ("fractured" if v < 34 else "settled")


def _cpi_word(v):
    return "captain in form" if v >= 60 else ("captain struggling" if v < 40 else "captain at par")


def _momentum_text(v):
    try:
        v = int(v)
    except (TypeError, ValueError):
        v = 0
    if v > 4:
        return f"▲ +{v} (surging)"
    if v < -4:
        return f"▼ {v} (sliding)"
    return f"– {v:+d} (flat)"


def _fans_text(v):
    try:
        return f"{int(v):,}"
    except (TypeError, ValueError):
        return "—"


def render_team_dynamics(session, tour, viewer_tg_id=None):
    """The Team Management room: each team's morale, unity, captaincy index,
    campaign momentum, club reputation + fans, and the previous match's Captain
    Decision Review. Read-only; mirrors the injuries view's shape."""
    from services import tournament_dynamics as td
    head = f"📊 <b>{escape(tour.name)}</b> — Team Management"
    if not td.is_enabled(session, tour.id):
        return (f"{head}\n\nThe advanced team-management system is off for this "
                "tournament right now.")
    from models import ClubProfile, CaptainDecisionReview
    tts = teams(session, tour.id)
    if not tts:
        return f"{head}\n\nNo teams yet."
    mine = {tt.id for tt in tts if viewer_tg_id is not None
            and tournament_service.is_team_member(tt, viewer_tg_id)}
    out = [head, ""]
    for tt in sorted(tts, key=lambda t: (t.sort_order or 0, t.name or "")):
        flag = " 👈 <b>yours</b>" if tt.id in mine else ""
        out.append(f"<b>{escape(tt.name or 'Team')}</b>{flag}")
        out.append(f"  🔥 Morale {_dyn_meter(tt.morale)} {int(tt.morale or 0)} · "
                   f"{_morale_word(int(tt.morale or 50))}")
        out.append(f"  🤝 Unity {_dyn_meter(tt.unity)} {int(tt.unity or 0)} · "
                   f"{_unity_word(int(tt.unity or 50))}")
        _cpi = int(tt.cpi if tt.cpi is not None else 50)
        out.append(f"  🧠 CPI {_cpi} · {_cpi_word(_cpi)}")
        out.append(f"  📈 Momentum {_momentum_text(tt.campaign_momentum)}")
        ck = td.club_key_for_tteam(tt)
        cp = (session.query(ClubProfile).filter_by(club_key=ck).first()
              if ck else None)
        if cp is not None:
            tier = escape(cp.reputation_tier or "—")
            _rep = int(cp.reputation if cp.reputation is not None else 50)
            out.append(f"  ⭐ Reputation {_rep} ({tier}) · "
                       f"👥 Fans {_fans_text(cp.fans)}")
        rev = (session.query(CaptainDecisionReview)
               .filter_by(tournament_team_id=tt.id)
               .order_by(CaptainDecisionReview.id.desc()).first())
        if rev is not None:
            if rev.evidence_available and rev.score is not None:
                out.append(f"  📝 Captain review: {rev.score}/100 — "
                           f"{escape(rev.summary_text or '')}")
            else:
                out.append("  📝 Captain review: n/a (no live captaincy this match)")
        out.append("")
    out.append("<i>Morale, Unity, CPI and Momentum give a small, capped in-match "
               "edge; Reputation and Fans are prestige only. Everything here is "
               "off unless the tournament opts in.</i>")
    return "\n".join(out)


# A stage is "released" once it begins: before that (draft, ready, awaiting
# qualification, locked) its fixtures and table are not generated yet, but the
# schedule still shows the stage exists so a player can see the whole road ahead.
STUDIO_RELEASED_STATES = {"active", "completed", "archived"}


# The three-lock vocabulary, used everywhere a schedule shows its locks so the
# glyphs mean the same thing on every card:
#   🔓  this round is open for play right now
#   🔒  a later round in a released stage — not open yet
#   🔐  a whole stage that has not been released yet
LOCK_OPEN = "🔓"
LOCK_ROUND = "🔒"
LOCK_STAGE = "🔐"
LOCK_LEGEND = "🔓 open now · 🔒 a later round · 🔐 a stage still to come"


def studio_stage_locked(stage):
    """True for a stage whose fixtures have not been released yet."""
    return stage is not None and stage.state not in STUDIO_RELEASED_STATES


def _round_gated(fx):
    """True when ``fx`` is a league/group round that round-release can gate."""
    return bool(fx.round_no) and (
        fx.tournament_stage_id is not None
        or (fx.stage or "") in league_schedule_service.LEAGUE_STAGES)


def studio_fixture_lock(fx, open_rnd, at_once):
    """``🔓``/``🔒`` for a not-yet-played, round-gated fixture, else ``''``.

    A completed or ungated (knockout, round-0) fixture carries no lock glyph —
    locking is only about which league round may be *played* next.
    """
    if at_once or open_rnd is None or fx.status == "completed" or not _round_gated(fx):
        return ""
    return LOCK_ROUND if league_schedule_service.is_round_locked(fx, open_rnd) else LOCK_OPEN


def studio_selection(session, tour, view, position=None):
    """``(plans, current, stage)`` — the stages, the live one, and the one to show.

    ``stage`` is whichever ``position`` names (locked stages included, so the
    schedule can show every round), or the natural default for the view: the
    current table stage for a table, otherwise the active stage (falling back to
    the last finished one).
    """
    from services import tournament_studio as studio
    plans = studio.stages(session, tour.id)
    if not plans:
        return [], None, None
    current = studio.active_stage(session, tour.id) or next(
        (item for item in reversed(plans) if item.state in {"completed", "archived"}), None)
    default = studio.current_table_stage(session, tour.id) if view == "table" else current
    stage = next((p for p in plans if p.position == position), None) if position else default
    return plans, current, stage


def render_studio(session, tour, view, *, position=None, round_no=None, team_id=None, page=1):
    """Stage-aware versions of the existing tournament cards."""
    from services import tournament_studio as studio

    plans, current, stage = studio_selection(session, tour, view, position)
    if not plans or view not in {"overview", "table", "fixtures", "teams", "journey"}:
        return None
    names = {team.id: escape(team.name or "—") for team in teams(session, tour.id)}
    out = [f"🏆 <b>{escape(tour.name)}</b>"]
    if view == "overview":
        if tournament_service.tournament_kind(tour) == tournament_service.KIND_CHALLENGE:
            overseas = tournament_service.tournament_overseas_rule(session, tour)
            out.append(f"<b>Overseas Rule:</b> {overseas.description}")
        for item in plans:
            query = studio.match_query(session, item)
            played, total = query.filter_by(status="completed").count(), query.count()
            progress = f"{played}/{total} played" if total else item.state.capitalize()
            out.append(f"{item.position}. <b>{escape(item.name)}</b> · {progress}")
        champion = tournament_service.tournament_champion(session, tour.id)
        if champion:
            out.append(f"🥇 <b>Champion</b> {names[champion.id]}")
    elif view == "teams":
        first = {m.team_id: m.pot_no for m in studio._members(session, plans[0])}
        latest = {m.team_id for m in studio._members(session, current)} if current else set()
        for team in teams(session, tour.id):
            pot = f" · Pot {first[team.id]}" if first.get(team.id) else ""
            status = ""
            if current and current.position > 1:
                status = f" · Qualified for {escape(current.name)}" if team.id in latest else " · Eliminated"
            owner = owners_html(session, team)
            out.append(f"<b>{names[team.id]}</b>{pot}{status}" + (f" · {owner}" if owner else ""))
    elif view == "journey":
        # /clsd for a multi-stage tournament: the team's whole road, every match
        # across every stage, from this team's side, with the locks shown.
        out[0] = f"🗓️ <b>{names.get(team_id, 'Team')}</b> — {escape(tour.name)}"
        open_rnd = league_schedule_service.open_round(session, tour.id)
        at_once = league_schedule_service.all_at_once(session, tour.id)
        any_lock = False

        def _jline(fx):
            nonlocal any_lock
            other_id = fx.team2_id if fx.team1_id == team_id else fx.team1_id
            other = names.get(other_id) or escape(
                (fx.slot2_label if fx.team1_id == team_id else fx.slot1_label) or "TBD")
            venue = "🏠 vs" if fx.home_team_id == team_id else ("✈️ at" if fx.home_team_id else "vs")
            tag = f"M{fx.match_no}" if fx.match_no else _STAGE_LABEL.get(
                fx.stage or "league", (fx.stage or "").title())
            if fx.status == "completed":
                mark = ("✅ <b>WON</b>" if fx.winner_team_id == team_id
                        else "❌ <b>LOST</b>" if fx.winner_team_id else "🤝 <b>TIED</b>")
                body = f"{mark} {venue} {other} — {escape(fx.result_text or 'done')}"
            elif fx.status == "live":
                body = f"🔴 {venue} {other} — <i>in progress</i>"
            else:
                glyph = studio_fixture_lock(fx, open_rnd, at_once)
                any_lock = any_lock or bool(glyph)
                body = f"{glyph or '⚪'} {venue} {other}"
                pitch = (fx.pitch_type or "").strip()
                if pitch:
                    body += f" · 🌱 {escape(pitch)}"
            return f"<code>{tag}</code> {body}"

        for item in plans:
            row = next((row for row in studio.stage_table(session, item)
                        if row["id"] == team_id), None)
            fixtures = studio.match_query(session, item).filter(
                (TournamentMatch.team1_id == team_id) | (TournamentMatch.team2_id == team_id)
            ).order_by(TournamentMatch.round_no, TournamentMatch.match_no).all()
            if not row and not fixtures:
                continue
            locked_stage = studio_stage_locked(item)
            out.append(f"\n<b>{escape(item.name)}</b>" + (f" {LOCK_STAGE}" if locked_stage else ""))
            if row and item.config["format"] in studio.LEAGUE_FORMATS:
                out.append(f"📊 Rank {row['rank']} · {row['points']:g} pts · "
                           f"NRR {_nrr_text(row['nrr'])}")
            if not fixtures:
                out.append(f"{LOCK_STAGE} <i>Still to come — matches open once this stage begins.</i>"
                           if locked_stage else "<i>No matches yet.</i>")
                continue
            out += [_jline(fx) for fx in fixtures]
        if any_lock:
            out.append(f"\n<i>{LOCK_LEGEND}</i>")
    elif stage is None:
        out.append("Choose a stage from the buttons below.")
    elif view == "table":
        lock = f" {LOCK_STAGE}" if studio_stage_locked(stage) else ""
        out.append(f"📊 <b>{escape(stage.name)}</b> · {escape(stage.state)}{lock}")
        rows = studio.stage_table(session, stage) if stage.config["format"] in studio.LEAGUE_FORMATS else []
        if rows:
            out.append("<code>#   TEAM            P  W Pts    NRR</code>")
            for row in rows:
                from types import SimpleNamespace
                team = escape(tournament_service.table_name_cell(SimpleNamespace(**row)))
                out.append(f"<code>{row['rank']:2}  {team} {row['played']:2} {row['won']:2} "
                           f"{row['points']:3g} {_nrr_text(row['nrr']):>6}</code>")
            bonuses = [f"{names[row['id']]} {row['starting_points']:+g}" for row in rows if row["starting_points"]]
            if bonuses:
                out.append("Starting points · " + " · ".join(bonuses))
        else:
            if studio_stage_locked(stage):
                out.append(f"{LOCK_STAGE} This stage is still to come — standings appear once it begins.")
            else:
                out.append("See Fixtures for the bracket or wait for stage publication.")
    elif view == "fixtures":
        lock = f" {LOCK_STAGE}" if studio_stage_locked(stage) else ""
        out.append(f"🗓️ <b>{escape(stage.name)}</b>{lock}")
        query = studio.match_query(session, stage)
        if round_no:
            query = query.filter_by(round_no=round_no)
        if team_id:
            query = query.filter((TournamentMatch.team1_id == team_id) | (TournamentMatch.team2_id == team_id))
        # The whole road is shown, not just the open round: every fixture is kept
        # and tagged 🔓 (open) or 🔒 (a later round) rather than hidden.
        fixtures = query.order_by(TournamentMatch.match_no).all()
        open_rnd = league_schedule_service.open_round(session, tour.id)
        at_once = league_schedule_service.all_at_once(session, tour.id)
        count = len(fixtures)
        page = max(1, page)
        any_lock = False
        for fx in fixtures[20 * (page - 1):20 * page]:
            left = names.get(fx.team1_id, escape(fx.slot1_label or "TBD"))
            right = names.get(fx.team2_id, escape(fx.slot2_label or "TBD"))
            if fx.status == "completed":
                mark, versus = "✅ ", f"<s>{left} vs {right}</s>"
            elif fx.status == "live":
                mark, versus = "🔴 ", f"{left} vs {right}"
            else:
                glyph = studio_fixture_lock(fx, open_rnd, at_once)
                any_lock = any_lock or bool(glyph)
                mark, versus = (f"{glyph} " if glyph else "⚪ "), f"{left} vs {right}"
            result = f" · {escape(fx.result_text)}" if fx.result_text else ""
            out.append(f"{mark}#{fx.match_no} · R{fx.round_no} · {versus}{result}")
        if not count:
            if studio_stage_locked(stage):
                out.append(f"{LOCK_STAGE} This stage is still to come — its fixtures "
                           f"open once {escape(stage.name)} begins.")
            else:
                out.append("No fixtures match this selection.")
        elif count > 20:
            out.append(f"Page {page}/{(count + 19) // 20} · /ctfixtures {stage.position} {round_no or 0} {team_id or 0} [page]")
        if any_lock:
            out.append(f"<i>{LOCK_LEGEND}</i>")
    return "\n".join(out)
