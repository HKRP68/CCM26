"""Bot commands for Challenge League Tournament stats.

- ``/statstour <player name>`` — a player's stats in the active tournament.
- ``/tournamentstats`` — stat leaderboards with category buttons (only the user
  who opened the command can switch categories). Each board ranks the top
  ``BOARD_LIMIT`` players: the first ten are shown open and the rest sit behind
  a tap, because 11th place is exactly the position somebody is chasing and a
  board that stops at 10 cannot tell them how far away they are.

The first of those categories is 🏅 **MVP**: one impact-point total for a whole
tournament rather than one column of it, so an all-rounder who keeps winning
matches with 40-odd and two wickets ranks where they belong. Its own card, with
the batting/bowling split and the scoring rubric, is ``/mvp``
(``handlers.tournament_mvp``); the scoring itself lives in
``services.tournament_mvp``.

Both boards are ranked columns of numbers, which is exactly what a proportional
font ruins, so each has a Bot API 10.1 block rendering beside its HTML one — a
native table, aligned by the client. ``services.rich_message`` falls back to the
HTML whenever the rich send is refused, so the two renderers stay live together
and must agree; see ``docs/rich-text-messages.md``.
"""

import asyncio
import logging
import time
from threading import Lock
from secrets import token_hex

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ContextTypes
from sqlalchemy import func
import html

from database import get_session
from models import (ChallengePlayer, Player, StatsSeason, StatsSeasonPlayer,
                    Tournament, TournamentPlayerStats)
from handlers import player_stat_splits as split_cards
from services import player_stat_splits as splits, statstour_advanced as advanced
from services import rich_message as R
from services import tournament_service
from utils.message_chunks import DEFAULT_CHUNK_LIMIT, expandable_quotes

logger = logging.getLogger(__name__)

NO_ACTIVE = "❌ No Challenge League Tournament is currently active."


async def _pick_tournament(update, session, league_id=None):
    """The tournament a stats command is about, or None after replying.

    ``league_id`` (a derived per-tournament command such as ``/tiplstats``)
    picks that league's tournament. Without it the single running one is used;
    with several running, the reply lists each one's own commands.
    """
    if league_id is not None:
        tour = tournament_service.get_active_tournament(session, league_id=league_id)
        if not tour:
            await update.message.reply_text(
                "❌ This league has no tournament running right now.")
        return tour
    running = tournament_service.get_active_tournaments(session)
    if not running:
        await update.message.reply_text(NO_ACTIVE)
        return None
    if len(running) > 1:
        await update.message.reply_text(
            tournament_service.running_commands_text(session, running),
            parse_mode="HTML")
        return None
    return running[0]

# How deep each board is ranked, and how much of it is shown without a tap.
#
# A Top 10 answers "who is winning" and nothing else. The player reading it is
# usually 12th, and the old board could not tell them that — it ended one line
# above them. So each board now ranks BOARD_LIMIT players and shows BOARD_OPEN
# of them straight away; the rest ride in a collapsible (a ``details`` block
# where the server renders one, an expandable blockquote in the HTML), so the
# card stays the same size on screen and the chase is one tap away.
BOARD_OPEN = 10
BOARD_LIMIT = 25

# (callback key, button label). "runs" is the default view.
_CATEGORIES = [
    ("mvp", "🏅 MVP"),
    ("potm", "🏆 Most POTM"),
    ("potmall", "📚 All-season POTM"),
    ("runs", "🏏 Most Runs"),
    ("wkts", "🎯 Most Wickets"),
    ("sixes", "6️⃣ Most Sixes"),
    ("fours", "4️⃣ Most Fours"),
    ("hs", "⭐ Highest Score"),
    ("avg", "📊 Batting Average"),
    ("fig", "💥 Best Figure"),
    ("sr", "⚡ Best Strike Rate"),
    ("econ", "🛡️ Best Economy"),
]
_CAT_LABELS = dict(_CATEGORIES)

# What the ranked number *is*, per category. The HTML board leaves it implicit
# ("— 412"); a table has a column to name it in.
_CAT_COLUMN = {
    "potm": "POTM", "potmall": "POTM",
    "mvp": "PTS", "runs": "RUNS", "wkts": "WKTS", "sixes": "6s",
    "fours": "4s", "hs": "HS", "avg": "AVG", "fig": "BEST",
    "sr": "SR", "econ": "ECON",
}

# The symbol each board's number wears, and the word for it. "412" alone says a
# player is top of *something*; a board read on a phone should not need its own
# header held in mind to be read.
_CAT_ICON = {
    "potm": "🏆", "potmall": "🏆",
    "mvp": "🏅", "runs": "🏃", "wkts": "🎯", "sixes": "6️⃣", "fours": "4️⃣",
    # ⚖️ rather than the 📊 the button wears, so the average does not collide
    # with the match count that closes the same line.
    "hs": "⭐", "avg": "⚖️", "fig": "💥", "sr": "⚡", "econ": "🛡️",
}
_CAT_UNIT = {
    "potm": "POTM", "potmall": "POTM",
    "mvp": "pts", "runs": "runs", "wkts": "wkts", "sixes": "sixes",
    "fours": "fours", "hs": "", "avg": "avg", "fig": "", "sr": "SR",
    "econ": "econ",
}
# What closes a line: how many matches it took. Carried only by the boards that
# rank a season — Highest Score ranks one knock and Best Figure one spell, and
# "in how many matches" has one answer there, so those leave it off.
_MATCHES_ICON = "📊"


def _sr(r):
    """Batting strike rate (runs per 100 balls) for a stats row, 0 if no balls."""
    return ((r.bat_runs or 0) / r.bat_balls * 100.0) if r.bat_balls else 0.0


def _econ(r):
    """Bowling economy (runs per over) for a stats row, 0 if no balls bowled."""
    overs = (r.bowl_balls or 0) / 6.0
    return ((r.bowl_runs or 0) / overs) if overs else 0.0


def _overs(balls):
    """Balls as cricket overs — 110 balls is 18.2, never 18.33."""
    balls = int(balls or 0)
    return f"{balls // 6}.{balls % 6}"


def _figure(r):
    """A best bowling figure, or ``None`` when nobody has taken one yet.

    ``best_bowl_runs`` is seeded at -1 rather than 0 precisely because 0 runs is
    a real (excellent) figure, so the sentinel is what this checks.
    """
    wkts = getattr(r, "best_bowl_wickets", None)
    runs = getattr(r, "best_bowl_runs", None)
    if wkts is None or runs is None or runs < 0:
        return None
    return f"{wkts}/{runs}"


def _leader(name, team, value, *, extras=(), matches=None, cells=()):
    """One ranked row, with the numbers behind its number.

    ``extras`` is what the HTML board prints in the bracket and ``cells`` the
    columns the table gives them; they carry the same figures in the two shapes
    the two renderers want. Everything is optional — a board with nothing to add
    still renders as the single-number line it always was.
    """
    return {"name": name, "team": team, "value": str(value),
            "extras": [e for e in extras if e], "matches": matches,
            "cells": [c for c in cells if c]}


def _unpack(row):
    """A board row as a dict, whatever shape the caller built it in.

    Rows used to be ``(name, team, value)`` tuples and a caller outside this
    module may still build one; those simply have nothing extra to show.
    """
    if isinstance(row, dict):
        return row
    name, team, value = (list(row) + [None, None, None])[:3]
    return _leader(name, team, value)


def _leaders_for(session, tour, category, limit=BOARD_LIMIT):
    """The ranked rows for one category, best first.

    Ranked ``limit`` deep rather than ten, and the renderers below decide how
    much of that is open and how much is behind a tap.

    Each row carries the numbers *behind* its number. "383" says who is top and
    nothing else — 383 off 144 balls in 13 matches is a season, and it is the
    difference between a board that settles an argument and one that starts
    one. The figures are already loaded (``stat_leaders`` reads whole rows), so
    this costs nothing but the formatting.
    """
    if category in ("potm", "potmall"):
        from services.potm_leaderboards import tournament_board
        return _potm_rows(tournament_board(session, tour, category == "potmall"), limit)
    leaders = tournament_service.stat_leaders(session, tour.id, limit=limit)
    out = []
    if category == "runs":
        out = [_leader(r.name, r.team_name, r.bat_runs,
                       extras=[f"{r.bat_balls}b", f"SR {_sr(r):.2f}"],
                       matches=r.matches,
                       cells=[("BALLS", str(r.bat_balls or 0)),
                              ("SR", f"{_sr(r):.2f}"),
                              ("M", str(r.matches or 0))])
               for r in leaders["most_runs"]]
    elif category == "wkts":
        out = [_leader(r.name, r.team_name, r.bowl_wickets,
                       extras=[f"{_overs(r.bowl_balls)} ov",
                               f"Econ {_econ(r):.2f}",
                               (f"Best {_figure(r)}" if _figure(r) else None)],
                       matches=r.matches,
                       cells=[("OVERS", _overs(r.bowl_balls)),
                              ("ECON", f"{_econ(r):.2f}"),
                              ("BEST", _figure(r) or "—"),
                              ("M", str(r.matches or 0))])
               for r in leaders["most_wickets"]]
    elif category == "sixes":
        out = [_leader(r.name, r.team_name, r.bat_sixes,
                       extras=[f"{r.bat_runs} runs", f"SR {_sr(r):.2f}"],
                       matches=r.matches,
                       cells=[("RUNS", str(r.bat_runs or 0)),
                              ("SR", f"{_sr(r):.2f}"),
                              ("M", str(r.matches or 0))])
               for r in leaders["most_sixes"]]
    elif category == "fours":
        out = [_leader(r.name, r.team_name, r.bat_fours,
                       extras=[f"{r.bat_runs} runs", f"SR {_sr(r):.2f}"],
                       matches=r.matches,
                       cells=[("RUNS", str(r.bat_runs or 0)),
                              ("SR", f"{_sr(r):.2f}"),
                              ("M", str(r.matches or 0))])
               for r in leaders["most_fours"]]
    elif category == "hs":
        # A single knock, not a season: the strike rate is this innings' own,
        # and there is no match count to give because the answer is one.
        out = [_leader(r.name, r.team_name,
                       f"{r.highest_score}{'*' if r.not_out else ''}",
                       extras=[f"{r.bat_balls}b",
                               (f"SR {r.highest_score * 100.0 / r.bat_balls:.2f}"
                                if r.bat_balls else None)],
                       cells=[("BALLS", str(r.bat_balls or 0)),
                              ("SR", (f"{r.highest_score * 100.0 / r.bat_balls:.2f}"
                                      if r.bat_balls else "—"))])
               for r in leaders["highest_score"]]
    elif category == "avg":
        out = [_leader(r.name, r.team_name, f"{v:.2f}",
                       extras=[f"{r.bat_runs} runs", f"{r.bat_outs} outs"],
                       matches=r.matches,
                       cells=[("RUNS", str(r.bat_runs or 0)),
                              ("OUTS", str(r.bat_outs or 0)),
                              ("M", str(r.matches or 0))])
               for r, v in leaders["top_average"]]
    elif category == "fig":
        # One spell, so there is nothing behind the figure but the figure.
        out = [_leader(r.name, r.team_name,
                       f"{r.best_bowl_wickets}/{r.best_bowl_runs}")
               for r in leaders["best_figure"]]
    elif category == "sr":
        out = [_leader(r.name, r.team_name, f"{v:.2f}",
                       extras=[f"{r.bat_runs} runs", f"{r.bat_balls}b"],
                       matches=r.matches,
                       cells=[("RUNS", str(r.bat_runs or 0)),
                              ("BALLS", str(r.bat_balls or 0)),
                              ("M", str(r.matches or 0))])
               for r, v in leaders["best_strike_rate"]]
    elif category == "econ":
        out = [_leader(r.name, r.team_name, f"{v:.2f}",
                       extras=[f"{r.bowl_wickets} wkts",
                               f"{_overs(r.bowl_balls)} ov"],
                       matches=r.matches,
                       cells=[("WKTS", str(r.bowl_wickets or 0)),
                              ("OVERS", _overs(r.bowl_balls)),
                              ("M", str(r.matches or 0))])
               for r, v in leaders["best_economy"]]
    elif category == "mvp":
        # MVP is the one board whose number means nothing on its own, so each
        # row carries the season behind it — the total is what ranks them, the
        # line under it is why.
        out = [_leader(r.name, r.team_name, f"{r.points:g} pts",
                       extras=[f"{r.bat_runs} runs", f"{r.bowl_wickets} wkts",
                               f"{r.wins}W",
                               (f"{r.awards}⭐" if r.awards else None)],
                       matches=r.matches,
                       cells=[("RUNS", str(r.bat_runs or 0)),
                              ("WKTS", str(r.bowl_wickets or 0)),
                              ("M", str(r.matches or 0))])
               for r in leaders["mvp"]]
    return out


POTM_NOTE = ("Ranked by known awards; + means at least this many. "
             "Missing player records or match evidence may be excluded. "
             "Historical awards may include reconstructions.")


def _potm_rows(entries, limit=BOARD_LIMIT):
    return [_leader(s.name, next(iter(s.teams)) if len(s.teams) == 1 else "Multiple teams" if s.teams else None,
                    s.display, extras=[s.rate + " award rate"], matches=s.matches,
                    cells=[("M", str(s.matches)), ("RATE", s.rate)])
            for s in [e for e in entries if e.awards > 0][:limit]]


_MEDALS = {1: "🥇", 2: "🥈", 3: "🥉"}


def _board_caption(rows):
    """What the board says it is showing: "Top 10", or "Top 10 of 23"."""
    if len(rows) <= BOARD_OPEN:
        return f"Top {len(rows)}" if rows else "Top 10"
    return f"Top {BOARD_OPEN} of {len(rows)}"


def _render(tour, category, rows):
    """Format a leaderboard message (HTML) for one category's ranked rows.

    The first ``BOARD_OPEN`` places are printed outright and everything below
    them goes into an expandable blockquote — Telegram's own "tap to expand", so
    the ranks past tenth cost a tap rather than a screenful.
    """
    label = _CAT_LABELS.get(category, "Stats")
    lines = [f"🏆 <b>{html.escape(tour.name)}</b> — Tournament Stats",
             f"<b>{label}</b> · {_board_caption(rows)}", ""]
    if not rows:
        lines.append("<i>No qualifying players yet.</i>")
    else:
        lines += [_rank_line(i, row, category)
                  for i, row in enumerate(rows[:BOARD_OPEN], 1)]
        rest = rows[BOARD_OPEN:]
        if rest:
            lines += ["",
                      f"<b>👇 Ranks {BOARD_OPEN + 1}–{len(rows)}</b> "
                      f"<i>(tap to expand)</i>"]
            lines += expandable_quotes(
                _rank_line(i, row, category)
                for i, row in enumerate(rest, BOARD_OPEN + 1))
    if category in ("potm", "potmall"):
        lines += ["", f"<i>{html.escape(POTM_NOTE)}</i>"]
    if category == "mvp":
        lines += ["", "<i>Impact points across the whole tournament — "
                      "/mvp for the full card.</i>"]
    return "\n".join(lines)


def _rank_line(position, row, category="runs"):
    """One ranked entry of the HTML board.

    Two lines, not one. The first names the player and their side; the second
    is what they actually did — the ranked number with its unit, the figures
    behind it in a bracket, and how many matches it took:

        🥇 Sai Sudharsan (PBKS)
             — 🏃 383 runs (144b · SR 265.97) · 📊 13 M

    A row with nothing to add falls back to the single line this used to be, so
    a board of bare figures (a best spell, say) does not grow a blank second
    line under every entry.
    """
    row = _unpack(row)
    rank = _MEDALS.get(position, f"{position}.")
    team_s = f" <i>({html.escape(str(row['team']))})</i>" if row.get("team") else ""
    head = f"{rank} <b>{html.escape(str(row.get('name') or 'Player'))}</b>{team_s}"

    icon = _CAT_ICON.get(category, "")
    unit = _CAT_UNIT.get(category, "")
    value = f"<b>{html.escape(str(row.get('value')))}</b>"
    detail = f"{icon} {value}".strip()
    if unit:
        detail += f" {unit}"
    if row.get("extras"):
        detail += " (" + " · ".join(html.escape(str(e)) for e in row["extras"]) + ")"
    if row.get("matches"):
        detail += f" · {_MATCHES_ICON} {row['matches']} M"
    if not row.get("extras") and not row.get("matches"):
        # Nothing behind the number — keep it on one line rather than wrapping
        # a bare figure onto its own.
        return f"{head} — {detail}"
    return f"{head}\n     — {detail}"


def _leaderboard_blocks(tour, category, rows):
    """The board as rich blocks — the block twin of :func:`_render`.

    Same heading, same rows in the same order, same split at
    ``BOARD_OPEN`` and same MVP footnote. Two deliberate differences: the table
    gives the rank its own cell, so 🥇🥈🥉 and "4." line up instead of shunting
    the names along; and the ranks past tenth sit in a ``details`` block, which
    is the client's own collapsible rather than the HTML's quoted stand-in.
    """
    try:
        return _leaderboard_tree(tour, category, rows)
    except Exception:
        # A renderer bug costs the rendering, not the board: None sends the HTML.
        logger.exception("tournament leaderboard blocks failed to build")
        return None


def _rank_cells(category, rows, start=1):
    """``rows`` as table rows, headed and numbered from ``start``.

    The supporting figures get columns of their own rather than the HTML
    board's bracket — a table has headers, which is the one place the numbers
    can be labelled without repeating the label on every row. The headers come
    from the first row that has any, so every row is laid out the same way even
    when one of them is missing a figure.
    """
    unpacked = [_unpack(row) for row in rows]
    extra_heads = next(([head for head, _ in row["cells"]]
                        for row in unpacked if row.get("cells")), [])
    cells = [[R.cell(R.bold("#"), header=True, align="center"),
              R.cell(R.bold("PLAYER"), header=True),
              R.cell(R.bold("TEAM"), header=True),
              R.cell(R.bold(_CAT_COLUMN.get(category, "VALUE")), header=True,
                     align="right")]
             + [R.cell(R.bold(head), header=True, align="right")
                for head in extra_heads]]
    for position, row in enumerate(unpacked, start):
        values = dict(row.get("cells") or ())
        cells.append([
            R.cell(_MEDALS.get(position, f"{position}."), align="center"),
            R.cell(row.get("name") or "Player"),
            R.cell(row.get("team") or "—"),
            R.cell(R.bold(str(row.get("value"))), align="right"),
        ] + [R.cell(values.get(head, "—"), align="right")
             for head in extra_heads])
    return cells


def _leaderboard_tree(tour, category, rows):
    label = _CAT_LABELS.get(category, "Stats")
    blocks = [R.heading(f"🏆 {tour.name}", size=2),
              R.paragraph([R.bold(label), f" · {_board_caption(rows)}"])]
    if not rows:
        blocks.append(R.paragraph(R.italic("No qualifying players yet.")))
        if category in ("potm", "potmall"):
            blocks.append(R.footer(POTM_NOTE))
        return blocks

    blocks.append(R.table(_rank_cells(category, rows[:BOARD_OPEN]),
                          bordered=True, striped=True, compact=True))
    rest = rows[BOARD_OPEN:]
    if rest:
        blocks.append(R.details(
            R.bold(f"👇 Ranks {BOARD_OPEN + 1}–{len(rows)}"),
            [R.table(_rank_cells(category, rest, start=BOARD_OPEN + 1),
                     bordered=True, striped=True, compact=True)]))
    if category in ("potm", "potmall"):
        blocks.append(R.footer(POTM_NOTE))
    if category == "mvp":
        blocks.append(R.footer(["Impact points across the whole tournament — ",
                                R.code("/mvp"), " for the full card."]))
    return blocks


_VIEW_ALIASES = {
    "bat": "bat", "batting": "bat", "bowl": "bowl", "bowling": "bowl",
    "both": "both", "all": "both",
}
_VIEW_HELP = "Views: Bat, Bowl, Both (default: player role). Opponents: | Vs Teams or | Vs TEAM."


def _parse_player_view(parts):
    """Separate an optional view from the existing result/pitch/phase filters."""
    view = None
    remaining = []
    for part in parts:
        selected = _VIEW_ALIASES.get(splits.key(part))
        if selected:
            if view is not None and view != selected:
                raise ValueError("Choose one view: Bat, Bowl or Both.")
            view = selected
        else:
            remaining.append(part)
    return view, remaining


def _player_role(session, row):
    from services.xi_rules import challenge_player_category
    from types import SimpleNamespace
    role = None
    roster_id = getattr(row, "roster_id", None)
    if roster_id is not None:
        roster = session.get(ChallengePlayer, roster_id)
        if roster is not None:
            role = challenge_player_category(roster)
    if role not in ("Batsman", "Wicket Keeper", "Bowler", "All-rounder"):
        player_id = getattr(row, "player_id", None)
        player = session.get(Player, player_id) if player_id is not None else None
        if player is not None:
            import json
            role = challenge_player_category(SimpleNamespace(
                details_json=json.dumps({"category": player.category})))
    return role if role in ("Batsman", "Wicket Keeper", "Bowler", "All-rounder") else "Role not recorded"


def _role_view(role):
    return {"Batsman": "bat", "Wicket Keeper": "bat", "Bowler": "bowl"}.get(role, "both")


def _compact_pairs(r, view):
    batting, bowling = _stat_pairs(r)
    # Headline figures first, milestones and best figures on the second row.
    batting = [(label, dict(batting)[label]) for label in
               ("Inns", "Runs", "Avg", "SR", "HS", "50s", "100s", "4s/6s", "Ducks")]
    bowling = [(label, dict(bowling)[label]) for label in
               ("Inns", "Wkts", "Avg", "Econ", "SR", "Overs", "BBF", "3-Fers", "5-Fers", "Hattricks")]
    for mode, title, pairs in (("bat", "🏏 Batting", batting), ("bowl", "🎯 Bowling", bowling)):
        if view not in (mode, "both"):
            continue
        # Two rows of labelled figures rather than a wide header/value table.
        midpoint = (len(pairs) + 1) // 2
        yield title, (pairs[:midpoint], pairs[midpoint:])


def _compact_stats(r, view):
    matches = f"🎮 Matches: {r.matches or 0} · 🏆 POTM: {_count(r, 'potm')}"
    blocks = [R.paragraph(matches)]
    lines = [matches]
    for title, groups in _compact_pairs(r, view):
        cells = [[R.cell([R.bold(label), " ", value]) for label, value in group]
                 for group in groups]
        if len(cells[1]) < len(cells[0]):
            cells[1].append(R.cell())
        blocks.append(R.table(cells, bordered=True, compact=True, caption=R.bold(title)))
        lines.append(f"<b>{title}</b>")
        lines.extend(" · ".join(f"{html.escape(label)} <b>{html.escape(value)}</b>"
                                for label, value in group) for group in groups)
    note = _stat_note(r)
    if note:
        blocks.append(R.paragraph(R.italic(note)))
        lines.append(f"<i>{html.escape(note)}</i>")
    return blocks, "\n".join(lines)


def _career_detail(label, blocks, body):
    """Native details and a readable HTML counterpart, never nested blockquotes."""
    return ([R.details(R.bold(label), blocks)],
            f"<b>{html.escape(label)}</b>\n<blockquote expandable>{body}</blockquote>")


def _split_figures(stats, view):
    def ratio(a, b, scale=1):
        return f"{a * scale / b:.2f}" if b else "—"
    groups = []
    if view != "bowl":
        groups.append(("Batting", [[("Runs", stats.runs), ("Balls", stats.faced)],
                                  [("Avg", ratio(stats.runs, stats.outs)), ("SR", ratio(stats.runs, stats.faced, 100))]]))
    if view != "bat":
        groups.append(("Bowling", [[("Wkts", stats.wickets), ("Avg", ratio(stats.conceded, stats.wickets)), ("Econ", ratio(stats.conceded, stats.legal, 6))],
                                   [("Overs", f"{stats.legal // 6}.{stats.legal % 6}"), ("Runs", stats.conceded), ("SR", ratio(stats.legal, stats.wickets))]]))
    blocks = [R.paragraph(f"{stats.matches} recorded matches")]
    lines = [f"{stats.matches} recorded matches"]
    for title, figures in groups:
        blocks.append(R.table([[R.cell([R.bold(label), " ", str(value)]) for label, value in line]
                               for line in figures], bordered=True, compact=True, caption=R.bold(title)))
        lines.append(f"<b>{title}</b>")
        lines.extend(" · ".join(f"{label} <b>{value}</b>" for label, value in line) for line in figures)
    return blocks, "\n".join(lines)


def _career_extras(career, view, evidence):
    breakdown = list(reversed(getattr(career, "breakdown", None) or []))
    if breakdown:
        journey = [f"{label} · {stats.team_name or 'Team not recorded'} · {stats.matches or 0} M"
                   for label, stats in breakdown]
        yield _career_detail("Franchise Journey · click to expand",
                             [R.paragraph(line) for line in journey],
                             "\n".join(html.escape(line) for line in journey))
    if evidence is not None:
        opponents, recent, missing, missing_seasons = evidence
        if opponents:
            opponent_cards = []
            for name, stats in opponents:
                if getattr(stats, "full_matches", 0) == stats.matches:
                    blocks, body = _compact_stats(stats.full_stats, view)
                else:
                    blocks, body = _split_figures(stats, view)
                summary = [f"{stats.matches} M"]
                if view != "bowl":
                    summary.append(f"{stats.runs} R")
                if view != "bat":
                    summary.append(f"{stats.wickets} W")
                opponent_cards.append(_career_detail(f"vs {name} · " + " / ".join(summary), blocks, body))
            yield from _group_details(f"Against Teams · {len(opponents)} opponents", opponent_cards)
        else:
            yield _career_detail("Against Teams · click to expand",
                                 [R.paragraph("No verified opponent records available.")],
                                 "No verified opponent records available.")
        if missing or missing_seasons:
            note = f"Opponent coverage: {missing} player records and {missing_seasons} seasons lack usable evidence."
            yield ([R.paragraph(R.italic(note))], f"<i>{note}</i>")
        if recent:
            lines = []
            for _, season, opponent, stats in recent:
                figures = []
                if view != "bowl":
                    figures.append(f"{stats.runs} ({stats.faced} balls)")
                if view != "bat":
                    figures.append(f"{stats.wickets}/{stats.conceded}")
                lines.append(f"{season} · vs {opponent} · " + " | ".join(figures))
            yield _career_detail("Recent Performance · last 5 recorded matches",
                                 [R.paragraph(line) for line in lines],
                                 "\n".join(html.escape(line) for line in lines))
        else:
            yield _career_detail("Recent Performance",
                                 [R.paragraph("No dated opponent scorecards available.")],
                                 "No dated opponent scorecards available.")
    if career is not None:
        records, milestones = [], []
        if view != "bowl":
            records.append("Highest score: " + dict(_stat_pairs(career)[0])["HS"])
            if breakdown:
                label, best = max(breakdown, key=lambda item: item[1].bat_runs or 0)
                records.append(f"Most runs in a season: {best.bat_runs or 0} · {label}")
            runs = career.bat_runs or 0
            next_mark = (runs // 500 + 1) * 500
            milestones.append(f"Career runs: {runs:,}/{next_mark:,} · next 500-run milestone")
        if view != "bat":
            records.append("Best bowling: " + dict(_stat_pairs(career)[1])["BBF"])
            if breakdown:
                label, best = max(breakdown, key=lambda item: item[1].bowl_wickets or 0)
                records.append(f"Most wickets in a season: {best.bowl_wickets or 0} · {label}")
            wickets = career.bowl_wickets or 0
            next_mark = (wickets // 50 + 1) * 50
            milestones.append(f"Career wickets: {wickets:,}/{next_mark:,} · next 50-wicket milestone")
        for label, lines in (("Career Records", records), ("Career Milestones", milestones)):
            yield _career_detail(label + " · click to expand", [R.paragraph(line) for line in lines],
                                 "\n".join(html.escape(line) for line in lines))


def _group_details(label, cards):
    """One collapsed native section per group; HTML fallback never nests quotes.

    Chunk long histories before wrapping so every entry stays accessible.
    """
    for index, (blocks, body) in enumerate(split_cards._batches(cards, 1800), start=1):
        heading = label if index == 1 else f"{label} · part {index}"
        body = body.replace("<blockquote expandable>", "").replace("</blockquote>", "")
        yield _career_detail(heading, blocks, body)


def _headline_stats(stats, view):
    values = [f"{stats.matches or 0} M"]
    if view != "bowl":
        values.append(f"{stats.bat_runs or 0:,} R")
    if view != "bat":
        values.append(f"{stats.bowl_wickets or 0:,} W")
    return " · ".join(values)


def _compact_pages(tour, row, career, role, view, evidence=None, opponent_only=False, scope_note=None):
    """Short default message, with full statistics inside grouped disclosures."""
    name = row.name or "Player"
    team = row.team_name or "Team not recorded"
    scope = f"{tour.name} · {role} · {team}"
    if scope_note:
        scope += f"\n{scope_note}"
    header = f"<b>{html.escape(name)}</b>\n{html.escape(scope)}"
    title = [R.paragraph(R.bold(name)), R.paragraph(scope)]
    cards = []
    totals = () if opponent_only else (("This Season Stats", row),
                         (f"Total Season Stats ({_seasons_label(career)})", career))
    for label, stats in totals:
        if stats is None:
            continue
        blocks, body = _compact_stats(stats, view)
        heading = f"{label} · {_headline_stats(stats, view)}"
        if stats is row:
            cards.append(([R.details(R.bold(heading), blocks, is_open=True)],
                          f"<b>{html.escape(heading)}</b>\n{body}"))
        else:
            cards.append(_career_detail(heading, blocks, body))
    breakdown = [] if opponent_only else list(reversed(getattr(career, "breakdown", None) or []))
    if breakdown:
        season_cards = []
        for label, stats in breakdown:
            season_team = stats.team_name or "Team not recorded"
            summary = [f"{stats.matches or 0} M"]
            if view != "bowl":
                summary.append(f"{stats.bat_runs or 0} R")
            if view != "bat":
                summary.append(f"{stats.bowl_wickets or 0} W")
            heading = f"{label} · {season_team} · " + " / ".join(summary)
            blocks, body = _compact_stats(stats, view)
            season_cards.append(_career_detail(heading, blocks, body))
        cards.extend(_group_details(f"Season by season · {len(breakdown)} seasons", season_cards))
    extras = list(_career_extras(None if opponent_only else career, view, evidence))
    if opponent_only:
        cards.extend(extras)
    else:
        more = []
        for blocks, body in extras:
            # Keep opponent records as a single discoverable section; fold
            # franchise journey, form, records and milestones into More.
            if body.startswith("<b>Against Teams"):
                cards.append((blocks, body))
            else:
                more.append((blocks, body))
        if more:
            cards.extend(_group_details("More records · teams, form, milestones", more))
    return [(title + blocks, f"{header}\n\n{body}")
            for blocks, body in split_cards._batches(cards, min(3200, DEFAULT_CHUNK_LIMIT - len(header) - 2))]


_STATS_TTL = 600
_STATS_MAX = 128


def _stats_keyboard(token, state):
    mode, page = state["mode"], state["page"]
    buttons = [[InlineKeyboardButton(("✓ " if mode == key else "") + label,
                                     callback_data=f"stour_{token}_{key}")
                for key, label in (("bat", "Batting"), ("bowl", "Bowling"), ("both", "Both"))
                if key in state["views"]]]
    buttons = [row for row in buttons if row]
    from services.statstour_fielding import BOARDS
    if mode in BOARDS:
        for keys in (("hands", "butter"), ("lucky", "unlucky"), ("safe", "costly")):
            buttons.append([InlineKeyboardButton(("✓ " if mode == key else "") + BOARDS[key][0],
                                                 callback_data=f"stour_{token}_{key}")
                            for key in keys if key in state["views"]])
    count = len(state["views"][mode])
    if count > 1:
        nav = []
        if page:
            nav.append(InlineKeyboardButton("‹ Previous", callback_data=f"stour_{token}_prev"))
        if page + 1 < count:
            nav.append(InlineKeyboardButton("Next ›", callback_data=f"stour_{token}_next"))
        if nav:
            buttons.append(nav)
    buttons.append([InlineKeyboardButton("✕ Close", callback_data=f"stour_{token}_close")])
    return InlineKeyboardMarkup(buttons)


def _stats_page(state):
    pages = state["views"][state["mode"]]
    blocks, body = pages[state["page"]]
    if len(pages) > 1:
        label = f"Page {state['page'] + 1}/{len(pages)}"
        return [*blocks, R.footer(label)], body + f"\n<i>{label}</i>"
    return blocks, body


def _schedule_stats_expiry(context, token, state):
    queue = getattr(context, "job_queue", None)
    if queue is not None:
        old = state.get("job")
        if old is not None:
            old.schedule_removal()
        state["job"] = queue.run_once(_expire_stats, _STATS_TTL + 0.1, data=token)


async def _expire_stats(context):
    cache = context.bot_data.get("statstour_cards", {})
    token = context.job.data
    state = cache.get(token)
    if state is None:
        return
    async with state["lock"]:
        if cache.get(token) is not state or time.monotonic() < state["expires"]:
            return
        cache.pop(token, None)
        if state.get("message_id") is not None:
            try:
                await context.bot.edit_message_reply_markup(state["chat_id"], state["message_id"], reply_markup=None)
            except Exception:
                logger.debug("statstour expiry markup removal failed", exc_info=True)


async def _send_stats_card(update, context, views, mode):
    # Plain test doubles and unsupported contexts retain all fallback pages.
    if not isinstance(getattr(context, "bot_data", None), dict):
        await split_cards.reply_pages(update.message, views[mode])
        return
    cache = context.bot_data.setdefault("statstour_cards", {})
    for key, value in list(cache.items()):
        if value["expires"] <= time.monotonic() and value.get("job") is None:
            cache.pop(key, None)
    if len(cache) >= _STATS_MAX:
        await split_cards.reply_pages(update.message, views[mode])
        return
    token = token_hex(8)
    state = dict(owner=update.effective_user.id, chat_id=update.message.chat_id,
                 message_id=None, views=views, mode=mode, page=0, lock=asyncio.Lock(),
                 expires=time.monotonic() + _STATS_TTL)
    cache[token] = state
    blocks, body = _stats_page(state)
    try:
        sent = await R.reply_rich(update.message, blocks, body,
                                  reply_markup=_stats_keyboard(token, state))
        state["message_id"] = getattr(sent, "message_id", None)
        if state["message_id"] is None:
            cache.pop(token, None)
        else:
            _schedule_stats_expiry(context, token, state)
    except Exception:
        cache.pop(token, None)
        raise


async def statstour_callback(update, context):
    q = update.callback_query
    try:
        _, token, action = q.data.split("_", 2)
    except (AttributeError, ValueError):
        await q.answer("Invalid statistics selection.", show_alert=True)
        return
    cache = context.bot_data.get("statstour_cards", {})
    state = cache.get(token)
    if state is None:
        await q.answer("This card has expired. Run /statstour again.", show_alert=True)
        return
    if (q.from_user.id != state["owner"] or q.message is None
            or q.message.chat_id != state["chat_id"]
            or q.message.message_id != state["message_id"]):
        await q.answer("Only the user who requested these statistics can use these buttons.", show_alert=True)
        return
    async with state["lock"]:
        if cache.get(token) is not state or state["expires"] <= time.monotonic():
            await q.answer("This card has expired. Run /statstour again.", show_alert=True)
            if cache.get(token) is state:
                cache.pop(token, None)
                try:
                    await q.edit_message_reply_markup(reply_markup=None)
                except Exception:
                    logger.debug("statstour expired keyboard removal failed", exc_info=True)
            return
        if action == "close":
            try:
                await q.edit_message_reply_markup(reply_markup=None)
                cache.pop(token, None)
                if state.get("job") is not None:
                    state["job"].schedule_removal()
                await q.answer()
            except Exception:
                await q.answer("Could not close the buttons. Try again.", show_alert=True)
            return
        old_mode, old_page = state["mode"], state["page"]
        if action in state["views"]:
            state["mode"], state["page"] = action, 0
        elif action in ("prev", "next"):
            state["page"] = max(0, min(len(state["views"][state["mode"]]) - 1,
                                       state["page"] + (1 if action == "next" else -1)))
        else:
            await q.answer("Invalid selection.", show_alert=True)
            return
        await q.answer()
        blocks, body = _stats_page(state)
        if await R.edit_rich(q, blocks, body, reply_markup=_stats_keyboard(token, state)):
            state["expires"] = time.monotonic() + _STATS_TTL
            _schedule_stats_expiry(context, token, state)
        else:
            state["mode"], state["page"] = old_mode, old_page


def _player_stats_blocks(tour, rows, careers=None):
    """Legacy helper kept for existing callers."""
    try:
        return _player_stats_tree(tour, rows, careers)
    except Exception:
        logger.exception("tournament player-stats blocks failed to build")
        return None


def _stat_tables(r):
    blocks = [R.paragraph(["🎮 Matches: ", R.bold(str(r.matches or 0))]),
              R.table(_batting_rows(r), bordered=True, compact=True,
                      caption=R.bold("🏏 Batting")),
              R.table(_bowling_rows(r), bordered=True, compact=True,
                      caption=R.bold("🎯 Bowling")),
              R.paragraph(["🏆 POTM awards: ", R.bold(_count(r, "potm"))])]
    note = _stat_note(r)
    if note:
        blocks.append(R.paragraph(R.italic(note)))
    return blocks


def _seasons_label(career):
    n = int(getattr(career, "seasons", 0) or 0)
    return f"{n} season{'s' if n != 1 else ''}"


def _season_line(label, s):
    """``"Season 1 · 5 m · 412 runs · HS 98 · 9 wkts"`` — one season, one line."""
    return (f"{label} · {s.matches or 0} m · {s.bat_runs or 0} runs · "
            f"HS {s.highest_score or 0} · {s.bowl_wickets or 0} wkts")


def _player_stats_tree(tour, rows, careers=None):
    careers = careers or [None] * len(rows)
    blocks = [R.heading(f"🏆 {tour.name}", size=2),
              R.paragraph(R.italic("Player tournament stats — tap a section "
                                   "to expand"))]
    for r, career in zip(rows, careers):
        name = r.name or "Player"
        header = ["👤 ", R.bold(name)]
        if r.team_name:
            header.append(f"  ·  {r.team_name}")
        blocks.append(R.paragraph(header))
        blocks.append(R.details(R.bold(f"📊 This Season Stats — {name}"),
                                _stat_tables(r)))
        if career is not None:
            blocks.append(R.details(
                R.bold(f"📚 Total Season Stats — {name} ({_seasons_label(career)})"),
                _stat_tables(career)))
            breakdown = getattr(career, "breakdown", None) or []
            if len(breakdown) > 1:
                blocks.append(R.details(
                    R.bold("🗂 Season by season"),
                    [R.list_block([[_season_line(label, s)]
                                   for label, s in breakdown])]))
    blocks.append(R.footer(["Leaderboards: ", R.code("/tournamentstats")]))
    return blocks


def _stats_html(r):
    """The stat lines for one row — tournament or career — as HTML."""
    batting, bowling = _stat_pairs(r)
    lines = [f"{'BATTING':<22}BOWLING", "─" * 38]
    for index in range(max(len(batting), len(bowling))):
        left = ": ".join(batting[index]) if index < len(batting) else ""
        right = ": ".join(bowling[index]) if index < len(bowling) else ""
        lines.append(f"{left:<22}{right}".rstrip())
    note = _stat_note(r)
    return (f"🎮 Matches: {r.matches or 0}\n"
            f"<pre>{html.escape(chr(10).join(lines))}</pre>\n"
            f"🏆 POTM awards: {_count(r, 'potm')}" +
            (f"\n<i>{html.escape(note)}</i>" if note else ""))


def _stat_note(r):
    recorded = getattr(r, "recorded_counts", {})
    notes = []
    if recorded:
        notes.append("+ = at least this many across seasons with available records.")
    if any(getattr(r, field, None) is None and field not in recorded
           for field in tournament_service.DETAILED_STAT_FIELDS):
        notes.append("— = not recorded in older scorecards.")
    return " ".join(notes)


def _count(r, field):
    value = getattr(r, field, None)
    if value is not None:
        return f"{int(value):,}"
    recorded = getattr(r, "recorded_counts", {}).get(field)
    return f"{recorded:,}+" if recorded is not None else "—"


def _stat_pairs(r):
    """Shared values keep Telegram's HTML and rich tables in agreement."""
    avg = tournament_service.batting_average(r)
    wickets = r.bowl_wickets or 0
    balls = r.bowl_balls or 0
    best = (f"{r.best_bowl_wickets}/{r.best_bowl_runs}"
            if r.best_bowl_runs is not None and r.best_bowl_runs >= 0 else "—")
    return ([
        ("Inns", _count(r, "bat_innings")), ("Runs", _count(r, "bat_runs")),
        ("50s", _count(r, "fifties")), ("100s", _count(r, "hundreds")),
        ("4s/6s", f"{_count(r, 'bat_fours')}/{_count(r, 'bat_sixes')}"),
        ("Avg", f"{avg:.2f}" if avg is not None else "—"),
        ("SR", f"{_sr(r):.2f}"), ("Ducks", _count(r, "ducks")),
        ("HS", f"{_count(r, 'highest_score')}{'*' if getattr(r, 'highest_score_not_out', False) else ''}"),
    ], [
        ("Inns", _count(r, "bowl_innings")), ("Wkts", _count(r, "bowl_wickets")),
        ("3-Fers", _count(r, "three_fers")), ("5-Fers", _count(r, "five_fers")),
        ("Hattricks", _count(r, "hattricks")),
        ("Avg", f"{(r.bowl_runs or 0) / wickets:.2f}" if wickets else "0.0"),
        ("Econ", f"{_econ(r):.2f}"),
        ("SR", f"{balls / wickets:.2f}" if wickets else "0.0"),
        ("BBF", best), ("Overs", f"{balls // 6}.{balls % 6}"),
    ])


def _batting_rows(r):
    return [[R.cell(R.bold(label)), R.cell(value, align="right")]
            for label, value in _stat_pairs(r)[0]]


def _bowling_rows(r):
    return [[R.cell(R.bold(label)), R.cell(value, align="right")]
            for label, value in _stat_pairs(r)[1]]


def _keyboard(active, opener_tg, tournament_id, potm_only=False):
    """Build the category inline keyboard, marking the active one and binding the opener.

    The tournament id rides along so the buttons keep showing *this*
    tournament when several are running."""
    rows, row = [], []
    for key, label in _CATEGORIES:
        if potm_only and key not in ("potm", "potmall"):
            continue
        mark = "● " if key == active else ""
        row.append(InlineKeyboardButton(f"{mark}{label}",
                                        callback_data=f"tstat_{key}_{opener_tg}_{tournament_id}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    return InlineKeyboardMarkup(rows)


async def tournamentstats_handler(update: Update, context: ContextTypes.DEFAULT_TYPE,
                                  league_id=None):
    """/tournamentstats — Top-10 tournament leaderboards with category buttons."""
    session = get_session()
    try:
        tour = await _pick_tournament(update, session, league_id)
        if not tour:
            return
        opener = update.effective_user.id
        rows = _leaders_for(session, tour, "runs")
        await R.reply_rich(
            update.message, _leaderboard_blocks(tour, "runs", rows),
            _render(tour, "runs", rows),
            reply_markup=_keyboard("runs", opener, tour.id))
    except Exception:
        logger.exception("/tournamentstats failed")
        await update.message.reply_text("⚠️ Could not load tournament stats.")
    finally:
        session.close()


async def tpotm_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Current, selected, linked-season or individual POTM board."""
    from services.potm_leaderboards import tournament_board, key
    args = list(context.args or [])
    selector = args.pop(0)[1:] if args and args[0].startswith("#") else None
    all_seasons = bool(args and args[0].casefold() == "all")
    if all_seasons:
        args.pop(0)
    search = " ".join(args).strip()
    session = get_session()
    try:
        if selector is not None:
            tour = session.get(Tournament, int(selector)) if selector.isdigit() else None
            if not tour:
                await update.message.reply_text("Tournament not found. Use /tpotm #ID.")
                return
        else:
            tour = await _pick_tournament(update, session)
            if not tour:
                return
        category = "potmall" if all_seasons or search else "potm"
        entries = tournament_board(session, tour, category == "potmall")
        if search:
            found = [e for e in entries if key(e.name) == key(search)]
            if not found:
                found = [e for e in entries if key(search) in key(e.name)]
            if len(found) != 1:
                await update.message.reply_text("No unique player found." if not found else
                    "Choose a full name: " + ", ".join(e.name for e in found[:10]))
                return
            e = found[0]
            title = f"🏆 {e.name} — POTM"
            summary = f"{e.display} awards · {e.matches} matches · {e.rate} award rate"
            details = [f"{label}: {count} POTM · {matches} M" for label, count, matches in e.breakdown]
            blocks = [R.heading(title, size=2), R.paragraph(R.bold(summary)),
                      R.details(R.bold("Season breakdown"), [R.list_block(details)], is_open=True),
                      R.footer(POTM_NOTE)]
            text = ("<b>" + html.escape(title) + "</b>\n" + html.escape(summary) +
                    "\n<blockquote expandable>" + "\n".join(html.escape(x) for x in details) +
                    "</blockquote>\n<i>" + html.escape(POTM_NOTE) + "</i>")
            await R.reply_rich(update.message, blocks, text)
            return
        rows = _potm_rows(entries)
        await R.reply_rich(update.message, _leaderboard_blocks(tour, category, rows),
                           _render(tour, category, rows),
                           reply_markup=_keyboard(category, update.effective_user.id, tour.id,
                                                  potm_only=not tournament_service.followable(tour)))
    except Exception:
        logger.exception("/tpotm failed")
        await update.message.reply_text("Could not load POTM stats.")
    finally:
        session.close()


async def tournamentstats_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Switch the /tournamentstats view — restricted to the user who opened it."""
    q = update.callback_query
    try:
        # ``tstat_<cat>_<opener>[_<tournament id>]`` — older buttons lack the id.
        parts = q.data.split("_")
        cat, opener = parts[1], int(parts[2])
        tid = int(parts[3]) if len(parts) > 3 else None
    except Exception:
        await q.answer("Invalid selection.", show_alert=True)
        return
    if q.from_user.id != opener:
        await q.answer("Only the person who opened this can use these buttons.",
                       show_alert=True)
        return
    if cat not in _CAT_LABELS:
        await q.answer("Unknown category.", show_alert=True)
        return
    await q.answer()
    session = get_session()
    try:
        if tid is not None:
            from models import Tournament
            tour = session.get(Tournament, tid)
            if tour is not None and not tournament_service.followable(tour) and cat not in ("potm", "potmall"):
                tour = None
        else:
            tour = tournament_service.get_active_tournament(session)
        if not tour:
            await q.edit_message_text(NO_ACTIVE)
            return
        rows = _leaders_for(session, tour, cat)
        await R.edit_rich(q, _leaderboard_blocks(tour, cat, rows),
                          _render(tour, cat, rows),
                          reply_markup=_keyboard(cat, opener, tour.id, potm_only=not tournament_service.followable(tour)))
    except Exception:
        logger.exception("/tournamentstats callback failed")
    finally:
        session.close()


def _player_cards(tournament_id, search, filters, opponent, parts):
    """``([(views, role)], error text or None)`` for /statstour, read in a worker."""
    session = get_session()
    cards = []
    try:
        tour = session.get(Tournament, tournament_id)
        rows = (session.query(TournamentPlayerStats)
                .filter(TournamentPlayerStats.tournament_id == tour.id,
                        func.lower(TournamentPlayerStats.name).contains(search.lower(), autoescape=True))
                .all())
        if not rows:
            return cards, f"❌ No tournament stats found for “{search}” in {tour.name}."
        # Prefer an exact name match; a player may appear for more than one team.
        exact = [r for r in rows if (r.name or "").strip().lower() == search.lower()]
        rows = exact or rows
        rows = sorted(rows, key=lambda r: (r.matches or 0, r.bat_runs or 0, r.bowl_wickets or 0), reverse=True)[:3]
        roles = [_player_role(session, row) for row in rows]
        rows = tournament_service.detailed_player_stats(session, tour.id, rows)
        for row, role in zip(rows, roles):
            try:
                career = tournament_service.career_player_stats(session, tour, row)
            except Exception:
                logger.exception("/statstour career aggregate failed")
                career = None
            try:
                evidence = splits.career_match_evidence(session, tour, row, filters=filters if opponent else None)
                if opponent and splits.key(opponent) not in ("teams", "all", "all teams"):
                    from services import franchise_rivalry
                    key, _ = franchise_rivalry._resolve(franchise_rivalry._sources(session, tour), opponent)
                    opponents, recent, missing, missing_seasons = evidence
                    evidence = ([item for item in opponents if splits.key(item[0]) == key],
                                [item for item in recent if splits.key(item[2]) == key],
                                missing, missing_seasons)
            except ValueError as exc:
                return cards, str(exc)
            except Exception:
                logger.exception("statstour opponent evidence failed")
                evidence = ([], [], 0, 0)
            scope_note = ("Vs " + opponent + (" · " + " | ".join(parts) if parts else "")) if opponent else None
            cards.append(({mode: _compact_pages(tour, row, career, role, mode, evidence,
                                                opponent_only=opponent is not None, scope_note=scope_note)
                           for mode in ("bat", "bowl", "both")}, role))
        return cards, None
    finally:
        session.close()


async def statstour_handler(update: Update, context: ContextTypes.DEFAULT_TYPE,
                            league_id=None):
    """/statstour [#id] <player> [| filters] — a player's tournament stats."""
    args = list(context.args or [])
    command = "/statstour"
    if context.args is None:
        # Reached from a derived command (``/tiplplayer``) through the league
        # MessageHandler, which leaves ``context.args`` unset.
        words = (getattr(update.effective_message, "text", None) or "").split()
        if words:
            command, *args = words
    selector = args.pop(0)[1:] if league_id is None and args and args[0].startswith("#") else None
    search, *parts = (part.strip() for part in " ".join(args).split("|"))
    if not search:
        await update.message.reply_text(
            f"Usage: {command} <player name> [| Bat/Bowl/Both] [| filters]\n"
            f"Example: {command} Virat Kohli | Loss | Green | Powerplay\n"
            + _VIEW_HELP + "\n" + splits.FILTER_HELP + "\n" + advanced.HELP + "\nFielding: | Fielding / Drops / Lives")
        return
    fielding = [part for part in parts if splits.key(part) in ("fielding", "drops", "catch drops", "dropped catches", "lives")]
    parts = [part for part in parts if part not in fielding]
    try:
        extra, parts = advanced.parse(parts)
    except ValueError as exc:
        await update.message.reply_text(f"{exc}\n{advanced.HELP}")
        return
    opponent = None
    ordinary = []
    for part in parts:
        if splits.key(part).startswith("vs "):
            if opponent is not None:
                await update.message.reply_text("Choose one opponent or use | Vs Teams.")
                return
            opponent = part.strip()[3:].strip()
        else:
            ordinary.append(part)
    parts = ordinary
    try:
        view, parts = _parse_player_view(parts)
        filters = splits.parse_filters(parts)
        if fielding and (view or extra.family or extra.captain):
            raise ValueError("Fielding is a separate view. Remove Bat/Bowl/Both, Vs Pace/Spin or Captain.")
        if extra.family and view not in (None, "bat"):
            raise ValueError("Vs Pace / Vs Spin measures batting against bowling types. Use | Bat.")
    except ValueError as exc:
        await update.message.reply_text(f"{exc}\n{_VIEW_HELP}\n{splits.FILTER_HELP}\n{advanced.HELP}")
        return
    session = get_session()
    try:
        if selector is not None:
            tour = next((tour for kind in (tournament_service.KIND_CHALLENGE,
                                           tournament_service.KIND_LETSPLAY)
                         for tour in tournament_service.get_active_tournaments(session, kind)
                         if str(tour.id) == selector), None)
            if not tour:
                await update.message.reply_text("❌ No active tournament with that ID.")
                return
            command += f" #{selector}"
        else:
            tour = await _pick_tournament(update, session, league_id)
        if not tour:
            return
        if fielding:
            tour_id = tour.id
            session.close()
            result, error = await asyncio.to_thread(_fielding_tournament, tour_id, search, extra, filters, opponent)
            if error:
                await update.message.reply_text(error)
            else:
                await _send_stats_card(update, context, {"fielding": result}, "fielding")
            return
        if extra.active:
            tour_id = tour.id
            session.close()
            result, error = await asyncio.to_thread(_advanced_tournament, tour_id, search,
                                                     extra, filters, opponent, view)
            if error:
                await update.message.reply_text(error)
            else:
                views, selected = result
                await _send_stats_card(update, context, views, selected)
            return
        if parts and opponent is None:
            tour_id = tour.id
            session.close()
            result, error = await asyncio.to_thread(
                _filtered_tournament, tour_id, search, filters, command, view, True)
            if error:
                await update.message.reply_text(error)
            else:
                views, selected = result
                await _send_stats_card(update, context, views, selected)
            return
        tour_id = tour.id
        session.close()
        # In a worker, so one long answer never holds up everybody else's.
        cards, error = await asyncio.to_thread(_player_cards, tour_id, search, filters, opponent, parts)
        for views, role in cards:
            await _send_stats_card(update, context, views, view or _role_view(role))
        if error:
            await update.message.reply_text(error)
    except Exception:
        logger.exception("/statstour failed")
        await update.message.reply_text("⚠️ Could not load player tournament stats.")
    finally:
        session.close()


_FIELD_BOARD_CACHE = {}
_FIELD_BOARD_LOCK = Lock()
_FIELD_BOARD_TTL = 60


def _field_board_pages(title, category, rows, coverage):
    from services import statstour_fielding as F
    label, metric, _ = F.BOARDS[category]
    header = f"<b>{html.escape(label)}</b>\n{html.escape(title)}"
    blocks = [R.paragraph(R.bold(label)), R.paragraph(title)]
    lines = [header]
    if not rows:
        hint = "No qualifying recorded evidence yet."
        blocks.append(R.paragraph(hint))
        lines.append(hint)
    else:
        def table(part, start):
            headings = ["#", "Fielder" if category == "costly" else "Player", metric]
            if category == "safe":
                headings.append("Chances")
            elif category == "costly":
                headings.append("Batter / score")
            else:
                headings.append("Cov.")
            cells = [[R.cell(R.bold(h), header=True) for h in headings]]
            text_rows = []
            for n, row in enumerate(part, start):
                value = f"{row['value']:.1f}%" if category == "safe" else str(row["value"])
                player = f"{row['name']} · {row['team']}"
                extra = (str(row["chances"]) if category == "safe" else
                         f"{row['batter']} {row['on']}→{row['final']}" if category == "costly" else
                         str(row["coverage"]))
                cells.append([R.cell(str(n)), R.cell(player), R.cell(R.bold(value)), R.cell(extra)])
                text_rows.append(f"{n}. {html.escape(player)} — <b>{html.escape(value)}</b> · {html.escape(extra)}")
            return R.table(cells, bordered=True, compact=True), "\n".join(text_rows)
        first, body = table(rows[:10], 1)
        blocks.append(first)
        lines.append(body)
        for start in range(10, len(rows), 10):
            extra, body = table(rows[start:start+10], start+1)
            label2 = f"Ranks {start+1}–{min(start+10, len(rows))}"
            blocks.append(R.details(R.bold(label2), [extra]))
            lines.append(f"<b>{label2}</b>\n<blockquote expandable>{body}</blockquote>")
    note = (f"Source coverage: {coverage['evidence']}/{coverage['matches']} scorecards with fielding evidence; "
            f"{coverage['drops']} with observed drop records. Historical gaps may affect ranks.")
    if coverage["missing_seasons"]:
        note += f" {coverage['missing_seasons']} seasons lack fielding projections."
    if category == "safe":
        note += f" Minimum {F.MIN_CHANCES} fully observed chances; catches / chances."
    elif category == "costly":
        note += " Final batter runs minus score before drop (including drop delivery). Each drop is separate."
    else:
        note += " Cov. = player records with observed figures; totals exclude missing evidence."
    blocks.append(R.footer(note))
    lines.append(f"<i>{html.escape(note)}</i>")
    body = "\n\n".join(lines)
    # Keep fallback messages safely within the Bot API limit.
    if len(body) > DEFAULT_CHUNK_LIMIT:
        # Long names/team labels: use ten-row pages instead of a giant fallback.
        pages = []
        for start in range(0, len(rows), 10):
            table_block, table_body = table(rows[start:start+10], start+1)
            pages.append(([R.paragraph(R.bold(label)), R.paragraph(title), table_block, R.footer(note)],
                          f"{header}\n{table_body}\n<i>{html.escape(note)}</i>"))
        return pages
    return [(blocks, body)]


def _load_field_boards(tour_id, query, filters, opponent, career):
    from services import statstour_fielding as F
    cache_key = (tour_id, tuple(vars(query).items()), filters, opponent, career)
    # All request computation is outside Telegram's event loop. Cache the
    # compact rendered boards, not full match data. One scan serves all tabs.
    with _FIELD_BOARD_LOCK:
        now = time.monotonic()
        cached = _FIELD_BOARD_CACHE.get(cache_key)
        if cached and now - cached[0] < _FIELD_BOARD_TTL:
            return cached[1], None
        with get_session() as session:
            tour = session.get(Tournament, tour_id)
            if not tour:
                return None, NO_ACTIVE
            try:
                boards, coverage = F.leaderboards(session, tour, query, filters, opponent, career=career)
            except ValueError as exc:
                return None, str(exc)
            scope = " / ".join(coverage["seasons"]) or tour.name
            tags = [query.team and "For " + query.team, opponent and "Vs " + opponent,
                    query.venue, query.innings, "Playoffs" if query.playoffs else ""]
            tags += [", ".join(group) for group in filters if group]
            tags = [tag for tag in tags if tag]
            if tags:
                scope += " · " + " | ".join(tags)
            views = {category: _field_board_pages(scope, category, rows, coverage)
                     for category, rows in boards.items()}
        for key, entry in list(_FIELD_BOARD_CACHE.items()):
            if now - entry[0] >= _FIELD_BOARD_TTL:
                _FIELD_BOARD_CACHE.pop(key, None)
        if len(_FIELD_BOARD_CACHE) >= 16:
            _FIELD_BOARD_CACHE.pop(next(iter(_FIELD_BOARD_CACHE)))
        _FIELD_BOARD_CACHE[cache_key] = (time.monotonic(), views)
        return views, None


async def fieldingstats_handler(update, context, league_id=None):
    """/fieldingstats [category] [| S6 / Career] [| filters]."""
    from services import statstour_fielding as F
    args = list(context.args or [])
    selector = args.pop(0)[1:] if args and args[0].startswith("#") else None
    parts = [part.strip() for part in " ".join(args).split("|")]
    mode, career, opponent = "hands", False, None
    ordinary = []
    try:
        for part in parts:
            token = splits.key(part)
            if not token:
                continue
            if token in F.ALIASES or token in F.BOARDS:
                mode = F.ALIASES.get(token, token)
            elif token in ("career", "all seasons"):
                career = True
            elif token.startswith("vs ") and token not in ("vs pace", "vs spin"):
                if opponent:
                    raise ValueError("Choose only one opponent.")
                opponent = part[3:].strip()
            else:
                ordinary.append(part)
        query, old = advanced.parse(ordinary)
        if query.family or query.captain or query.form:
            raise ValueError("Fielding boards support season, team, opponent, home/away, chase/defend, playoffs, result, pitch and phase filters.")
        filters = splits.parse_filters(old)
    except ValueError as exc:
        await update.message.reply_text(f"{exc}\nUsage: /fieldingstats [Golden Hands / Butter Fingers / Luckiest Batter / Unluckiest Bowler / Safe Hands / Costliest Drop] [| S6 / Career]")
        return
    session = get_session()
    try:
        if selector is not None:
            tour = next((t for t in tournament_service.get_active_tournaments(session) if str(t.id) == selector), None)
            if not tour:
                await update.message.reply_text("No active tournament with that ID.")
                return
        else:
            tour = await _pick_tournament(update, session, league_id)
        if not tour:
            return
        tour_id = tour.id
    finally:
        session.close()
    try:
        views, error = await asyncio.to_thread(_load_field_boards, tour_id, query, filters, opponent, career)
        if error:
            await update.message.reply_text(error)
        else:
            await _send_stats_card(update, context, views, mode)
    except Exception:
        logger.exception("/fieldingstats failed")
        await update.message.reply_text("Could not load fielding leaderboards.")


def _fielding_tournament(tour_id, search, extra, filters, opponent):
    from services import statstour_fielding as fielding
    with get_session() as session:
        tour = session.get(Tournament, tour_id)
        if not tour:
            return None, NO_ACTIVE
        try:
            name, reports, missing_seasons = fielding.report(session, tour, search, extra, filters, opponent)
        except ValueError as exc:
            return None, str(exc)
        scope = f"{tour.name} · Fielding & catching"
        tags = ([" vs ".join(f"S{n}" for n in extra.seasons)] if extra.seasons else [])
        tags += [value for value in (extra.team and "For " + extra.team, opponent and "Vs " + opponent,
                 extra.venue, extra.innings, "Playoffs" if extra.playoffs else "",
                 "Form" if extra.form else "") if value]
        tags += [", ".join(group) for group in filters if group]
        if tags:
            scope += " · " + " | ".join(tags)
        header = f"<b>{html.escape(name)}</b>\n{html.escape(scope)}"
        title = [R.paragraph(R.bold(name)), R.paragraph(scope)]
        cards = []
        for label, stats in reports:
            totals, coverage = stats["totals"], stats["coverage"]
            def value(field):
                return str(totals[field]) if coverage[field] else "—"
            rate = f"{stats['rate']:.1f}%" if stats["rate"] is not None else "—"
            chances = str(stats["chances"]) if stats["rate_matches"] else "—"
            groups = [[("Caught", value("catches")), ("Dropped", value("drops")), ("Catch %", rate)],
                      [("Chances", chances), ("Lives", value("lives")), ("Off bowling", value("bowling_drops"))]]
            blocks = [R.table([[R.cell([R.bold(k), " ", v]) for k, v in group] for group in groups],
                              bordered=True, compact=True)]
            body = "\n".join(" · ".join(f"{html.escape(k)} <b>{html.escape(v)}</b>" for k, v in group)
                             for group in groups)
            note = (f"Coverage: {coverage['catches']} catch / {coverage['drops']} drop / "
                    f"{coverage['lives']} batting / {coverage['bowling_drops']} bowling records. "
                    f"Catch % uses {stats['rate_matches']} fully observed fielding records only.")
            blocks.append(R.paragraph(R.italic(note)))
            body += f"\n<i>{html.escape(note)}</i>"
            if not cards:
                cards.append((blocks, body))
            else:
                cards.append(_career_detail(label, blocks, body))
        if missing_seasons:
            note = f"{missing_seasons} seasons lack full fielding evidence."
            cards.append(([R.paragraph(R.italic(note))], f"<i>{note}</i>"))
        hint = "Lives = times dropped while batting. Off bowling = chances dropped off this player's bowling. — = unavailable."
        cards.append(([R.footer(hint)], f"<i>{hint}</i>"))
        return [(title + blocks, f"{header}\n\n{body}")
                for blocks, body in split_cards._batches(cards, min(3200, DEFAULT_CHUNK_LIMIT - len(header) - 2))], None


def _advanced_pages(name, scope, selections, view):
    title = [R.paragraph(R.bold(name)), R.paragraph(scope)]
    header = f"<b>{html.escape(name)}</b>\n{html.escape(scope)}"
    cards = []
    for index, selection in enumerate(selections):
        stats = selection.figures
        heading = selection.label
        if selection.teams:
            heading += " · " + " / ".join(selection.teams)
        if not stats.matches:
            body = ("Insufficient historical evidence to calculate this split."
                    if selection.missing or selection.missing_seasons else "No matching recorded appearances.")
            blocks = [R.paragraph(body)]
        elif selection.full:
            blocks, body = _compact_stats(stats, view)
        else:
            blocks, body = _split_figures(stats, view)
        if selection.missing or selection.missing_seasons:
            note = f"Unavailable evidence: {selection.missing} match records · {selection.missing_seasons} seasons."
            blocks.append(R.paragraph(R.italic(note)))
            body += f"\n<i>{html.escape(note)}</i>"
        if selection.reconstructed:
            note = f"Historically reconstructed: {selection.reconstructed} matches (catalogue styles or reconciled encounters; original style may have changed)."
            blocks.append(R.paragraph(R.italic(note)))
            body += f"\n<i>{html.escape(note)}</i>"
        if selection.recent:
            lines = []
            for when, season, opponent, one in selection.recent:
                figures = []
                if view != "bowl":
                    figures.append(f"{one.runs} ({one.faced} balls)")
                if view != "bat":
                    figures.append(f"{one.wickets}/{one.conceded}")
                lines.append(f"{when[:10]} · {season} · vs {opponent} · " + " / ".join(figures))
            blocks.extend(R.paragraph(line) for line in lines)
            body += "\n" + "\n".join(html.escape(line) for line in lines)
        if index < 2:
            cards.append(([R.details(R.bold(heading), blocks, is_open=True)],
                          f"<b>{html.escape(heading)}</b>\n{body}"))
        else:
            cards.append(_career_detail(heading, blocks, body))
    if not cards:
        cards.append(([R.paragraph("No matching records.")], "No matching records."))
    return [(title + blocks, f"{header}\n\n{body}")
            for blocks, body in split_cards._batches(cards, min(3200, DEFAULT_CHUNK_LIMIT - len(header) - 2))]


def _advanced_tournament(tour_id, search, extra, filters, opponent, view):
    with get_session() as session:
        tour = session.get(Tournament, tour_id)
        if not tour:
            return None, NO_ACTIVE
        try:
            sources = advanced._select_sources(advanced._sources(session, tour), extra)
            candidates = []
            for kind, source, _ in sources:
                model = TournamentPlayerStats if kind == "t" else StatsSeasonPlayer
                column = model.tournament_id if kind == "t" else model.season_id
                candidates.extend(session.query(model).filter(column == source.id,
                    func.lower(model.name).contains(search.lower(), autoescape=True)).all())
            # Prefer exact names, and never silently merge distinct master IDs.
            exact = [row for row in candidates if splits.key(row.name) == splits.key(search)]
            candidates = exact or candidates
            names = {splits.key(row.name): row.name for row in candidates}
            if not names:
                return None, f"No recorded player matching “{search}” in the selected seasons."
            if len(names) != 1:
                return None, "Which player? " + ", ".join(sorted(names.values())[:8])
            ids = {row.player_id for row in candidates if row.player_id is not None}
            if len(ids) > 1:
                return None, "Multiple player identities match this name. Select a more specific tournament or season."
            row = next((r for r in candidates if r.player_id is not None), candidates[0])
            role = _player_role(session, row)
            selected = "bat" if extra.family else view or _role_view(role)
            selections = advanced.report(session, tour, row, extra, filters, opponent)
            labels = []
            if extra.seasons:
                labels.append(" vs ".join(f"S{n}" for n in extra.seasons))
            if extra.team:
                labels.append(f"For {extra.team}")
            if opponent:
                labels.append(f"Vs {opponent}")
            if extra.family:
                labels.append(f"Vs {extra.family.title()}")
            if extra.form:
                labels.append("Form")
            if extra.venue:
                labels.append(extra.venue.title())
            if extra.innings:
                labels.append(extra.innings.title())
            if extra.playoffs:
                labels.append("Playoffs")
            if extra.captain:
                labels.append("As captain")
            labels += [", ".join(values).title() for values in filters if values]
            scope = f"{tour.name} · " + " | ".join(labels)
            modes = ("bat",) if extra.family else ("bat", "bowl", "both")
            return ({mode: _advanced_pages(row.name, scope, selections, mode) for mode in modes}, selected), None
        except ValueError as exc:
            return None, str(exc)


def _filtered_tournament(tour_id, search, filters, command, view=None, all_views=False):
    from services import season_archive as archive

    with get_session() as session:
        tour = session.get(Tournament, tour_id)
        if not tour:
            return [], NO_ACTIVE
        names = {splits.key(display): display for display, in
                 session.query(TournamentPlayerStats.name)
                 .filter(TournamentPlayerStats.tournament_id == tour.id,
                         func.lower(TournamentPlayerStats.name).contains(search.lower(), autoescape=True))
                 .distinct() if display}
        name = splits.key(search)
        if not names:
            return [], f"❌ No tournament stats found for “{search}” in {tour.name}."
        if name not in names:
            words = {k: v for k, v in names.items() if name in k.split()}
            choices = words or names
            if len(choices) > 1:
                options = ", ".join(sorted(choices.values())[:8])
                return [], f"🔎 Which player? {options}\nUse {command} <full name> | filters."
            name = next(iter(choices))
        if view is None:
            matched = (session.query(TournamentPlayerStats)
                       .filter(TournamentPlayerStats.tournament_id == tour.id,
                               func.lower(TournamentPlayerStats.name) == names[name].lower()).all())
            modes = {_role_view(_player_role(session, row)) for row in matched}
            view = modes.pop() if len(modes) == 1 else 'both'
        phases = bool(filters[2])
        current = splits.live_matches(session, tour.id, phases=phases, name=name)
        this_season = splits.Report()
        this_season.add_season(current, name, filters)
        reports = [("This season", this_season, [])]
        def season_label(label, model, scope):
            # Filters are name-based as before; label all recorded season teams,
            # not just the teams represented by a particular filter.
            names_in_season = session.query(model.team_name).filter(
                scope, func.lower(model.name) == names[name].lower()).distinct()
            teams = sorted({team.strip() for team, in names_in_season
                            if team and team.strip()}, key=str.casefold)
            return f"{label} · {' / '.join(teams) or 'Team not recorded'}"

        linked = []
        for ref in archive.effective_refs(session, tour):
            kind, number = archive._parse_ref(ref)
            if kind == "t" and number != tour.id:
                past = session.get(Tournament, number)
                if past:
                    linked.append((archive._tour_date(past),
                                   season_label(past.name, TournamentPlayerStats,
                                                TournamentPlayerStats.tournament_id == past.id),
                                   splits.live_matches(session, past.id, phases=phases, name=name)))
            elif kind == "s":
                saved = session.get(StatsSeason, number)
                if saved:
                    linked.append((archive._saved_date(saved),
                                   season_label(saved.name, StatsSeasonPlayer,
                                                StatsSeasonPlayer.season_id == saved.id),
                                   splits.saved_matches(session, saved, phases=phases, name=name)))
        if linked:
            linked.append((archive._tour_date(tour),
                           season_label(tour.name, TournamentPlayerStats,
                                        TournamentPlayerStats.tournament_id == tour.id), current))
            total = splits.Report()
            season_rows = [(label, total.add_season(matches, name, filters))
                           for _, label, matches in sorted(linked, key=lambda item: (item[0], item[1]))]
            reports.append(("Total season stats", total, season_rows))
        if all_views:
            views = {mode: split_cards.pages(tour.name, names[name], filters, reports, view=mode)
                     for mode in ("bat", "bowl", "both")}
            return (views, view), None
        return split_cards.pages(tour.name, names[name], filters, reports, view=view), None
