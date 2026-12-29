"""Admin commands that edit a running tournament from the chat.

Three things a tournament needs that neither the play commands nor the read-only
follow-along views cover, and that until now meant opening the admin site:

    /tpoints        dock or award points on the table (slow over rate, a
                    forfeit, a walkover) — and list what is currently applied
    /tpointsclear   drop a team's adjustment
    /taddmatch      record a fixture from a written scorecard, player stats
                    included, by replying to a text file with the card in it —
                    or, for a match the bot played, by naming its match id
    /tfixsync       un-stick fixtures left showing as "live" after their match
                    ended without recording a result

Everything works on the tournament that is *running* — the active Challenge
League tournament or the active Lets Play one. They share a single engine
(``services.tournament_service``) and these commands only ever touch that shared
part, so one set of commands covers both kinds. When both kinds are running at
once, pass the tournament's id (``#7``) as the first argument to say which.

All four are bot-admin only, and all four are reversible from the admin
dashboard: a points adjustment is a column you can set back to 0, and an
imported match is a recorded match like any other — removing it rebuilds the
standings and the leaderboards without it.
"""

import html
import logging
import re
import time

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ContextTypes

from database import get_session
from models import Tournament, TournamentMatch, TournamentTeam
from services import scorecard_import, tournament_service
from services.admin_ids import is_admin
from services.scorecard_import import ScorecardError

logger = logging.getLogger(__name__)

NOT_ADMIN = "⛔ Only bot admins can edit a tournament."
NO_ACTIVE = ("❌ No tournament is running right now.\n"
             "Activate one from the tournament panel, or name it by id: "
             "<code>#7</code>.")

# Callback prefix for the import confirmation. Outside every other tournament
# namespace (``ctv_``, ``lptv_``, ``lptstat_``) so nothing else can claim it.
CB_IMPORT = "timp_"

# A parsed scorecard waiting for its ✅ — the raw text, not the plan, because a
# plan holds database rows that would be stale by the time anyone presses. The
# text is re-parsed and re-planned against the live fixture on confirmation.
_PENDING_TTL = 30 * 60          # half an hour to look at a preview
_MAX_PENDING = 50               # bounded: this lives in bot memory

# A scorecard is a page of text. Anything much bigger is a file somebody
# attached by mistake, and is refused before it is downloaded.
MAX_CARD_BYTES = 256 * 1024


async def _reply(update, text, **kwargs):
    msg = update.effective_message
    if msg is None:
        return None
    kwargs.setdefault("parse_mode", "HTML")
    kwargs.setdefault("disable_web_page_preview", True)
    return await msg.reply_text(text, **kwargs)


async def _require_admin(update):
    user = update.effective_user
    if not user or not is_admin(user.id):
        await _reply(update, NOT_ADMIN)
        return False
    return True


# ──────────────────────────────────────────────────────────────────────
# Which tournament
# ──────────────────────────────────────────────────────────────────────

# ``#7`` and nothing looser: a bare number is a match number, and "T20" is the
# start of a perfectly ordinary team name.
_TOURNAMENT_ID_RE = re.compile(r"^#(\d+)$")


def _pop_tournament_id(args):
    """Strip a leading ``#7`` id from the arguments and return it, or None."""
    if not args:
        return None
    hit = _TOURNAMENT_ID_RE.match(str(args[0]).strip())
    if not hit:
        return None
    args.pop(0)
    return int(hit.group(1))


def _resolve_tournament(session, args):
    """The tournament these arguments are about.

    An explicit id wins. Otherwise the single running tournament is used — and
    when a Challenge League tournament and a Lets Play one are both running,
    neither is guessed: which table a penalty lands on is not something to get
    wrong quietly.

    Raises ``ValueError`` with a message written for the admin.
    """
    tournament_id = _pop_tournament_id(args)
    if tournament_id:
        tour = session.get(Tournament, tournament_id)
        if not tour:
            raise ValueError(f"No tournament with id {tournament_id}.")
        return tour

    running = (tournament_service.get_active_tournaments(
        session, kind=tournament_service.KIND_CHALLENGE)
        + tournament_service.get_active_tournaments(
            session, kind=tournament_service.KIND_LETSPLAY))
    if not running:
        raise ValueError(NO_ACTIVE)
    if len(running) > 1:
        listed = "\n".join(f"   <code>#{t.id}</code> — {html.escape(t.name)}"
                           for t in running)
        raise ValueError(
            "Several tournaments are running. Say which one by putting its id "
            f"first:\n{listed}")
    return running[0]


def _find_team(session, tour, query):
    """One participating team by the name that was typed.

    Raises ``ValueError`` naming the candidates when the query is ambiguous, so
    an admin never docks points from the wrong side because two teams share a
    prefix.
    """
    teams = (session.query(TournamentTeam)
             .filter_by(tournament_id=tour.id).all())
    if not teams:
        raise ValueError("This tournament has no teams yet.")
    team = scorecard_import.match_team(query, teams)
    if team is None:
        names = ", ".join(sorted((tt.name or "?") for tt in teams))
        raise ValueError(f"No single team matches {query!r}.\nTeams: {names}")
    return team


# ──────────────────────────────────────────────────────────────────────
# /tpoints — manual points adjustments
# ──────────────────────────────────────────────────────────────────────

_POINTS_USAGE = (
    "📊 <b>Points adjustment</b>\n\n"
    "<code>/tpoints &lt;TEAM&gt; | &lt;±N&gt; | &lt;reason&gt;</code>\n\n"
    "Examples:\n"
    "   <code>/tpoints Mumbai Indians | -2 | slow over rate</code>\n"
    "   <code>/tpoints MI | +2 | walkover</code>\n"
    "   <code>/tpoints #7 CSK | =0</code>  — clear it\n\n"
    "A leading <code>=</code> sets the adjustment outright; otherwise it moves "
    "by that many points. Adjustments survive every rebuild of the table, and "
    "<code>/tpoints</code> on its own lists the ones in force."
)


def _adjust_summary(session, tour):
    """The adjustments currently in force, as an HTML block."""
    rows = tournament_service.adjusted_teams(session, tour.id)
    head = f"📊 <b>{html.escape(tour.name)}</b> — points adjustments"
    if not rows:
        return f"{head}\n\nNone in force."
    lines = [head, ""]
    for tt in rows:
        reason = tt.points_adjust_note or "no reason recorded"
        lines.append(f"   <b>{html.escape(tt.name or '—')}</b>: "
                     f"{int(tt.points_adjust):+d} — {html.escape(reason)}")
    return "\n".join(lines)


def _parse_adjustment(token):
    """``"-2"`` → ``(delta=-2, set_to=None)``; ``"=0"`` → ``(None, 0)``."""
    token = str(token or "").strip().replace(" ", "")
    if not token:
        raise ValueError("Say how many points, like -2 or +2.")
    if token.startswith("="):
        body, absolute = token[1:], True
    else:
        body, absolute = token, False
    try:
        value = int(body)
    except ValueError:
        raise ValueError(
            f"{token!r} isn't a number of points. Use -2, +2 or =0.")
    return (None, value) if absolute else (value, None)


async def tpoints_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Dock or award points on the tournament table."""
    if not await _require_admin(update):
        return
    args = list(context.args or [])
    session = get_session()
    try:
        try:
            tour = _resolve_tournament(session, args)
        except ValueError as exc:
            await _reply(update, str(exc))
            return

        raw = " ".join(args).strip()
        if not raw:
            await _reply(update, _adjust_summary(session, tour)
                         + "\n\n" + _POINTS_USAGE)
            return

        parts = [p.strip() for p in raw.split("|")]
        if len(parts) < 2 or not parts[0] or not parts[1]:
            await _reply(update, _POINTS_USAGE)
            return
        team_query, points_token = parts[0], parts[1]
        note = parts[2] if len(parts) > 2 else None

        try:
            team = _find_team(session, tour, team_query)
            delta, set_to = _parse_adjustment(points_token)
            team = tournament_service.adjust_points(
                session, team.id, delta, set_to=set_to, note=note)
            session.commit()
        except ValueError as exc:
            session.rollback()
            await _reply(update, f"⚠️ {html.escape(str(exc))}")
            return

        total = int(team.points_adjust or 0)
        reason = team.points_adjust_note
        body = [f"✅ <b>{html.escape(team.name or '—')}</b> — adjustment now "
                f"<b>{total:+d}</b> point(s)."]
        if reason:
            body.append(f"Reason: {html.escape(reason)}")
        body.append(f"Table points: <b>{int(team.points or 0)}</b> "
                    f"(from {int(team.played or 0)} match(es), adjustment "
                    f"included).")
        await _reply(update, "\n".join(body))
    finally:
        session.close()


async def tpointsclear_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Remove a team's points adjustment entirely."""
    if not await _require_admin(update):
        return
    args = list(context.args or [])
    session = get_session()
    try:
        try:
            tour = _resolve_tournament(session, args)
        except ValueError as exc:
            # _resolve_tournament writes its own HTML (it lists ids to pick from).
            await _reply(update, str(exc))
            return
        try:
            query = " ".join(args).strip()
            if not query:
                raise ValueError("Which team? /tpointsclear <TEAM>")
            team = _find_team(session, tour, query)
            team = tournament_service.clear_points_adjust(session, team.id)
            session.commit()
        except ValueError as exc:
            session.rollback()
            await _reply(update, f"⚠️ {html.escape(str(exc))}")
            return
        await _reply(update,
                     f"✅ Adjustment cleared for <b>{html.escape(team.name or '—')}</b> "
                     f"— table points: <b>{int(team.points or 0)}</b>.")
    finally:
        session.close()


# ──────────────────────────────────────────────────────────────────────
# /tfixsync — un-stick fixtures left on "live"
# ──────────────────────────────────────────────────────────────────────

async def tfixsync_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Revert fixtures still showing as live after their match ended."""
    if not await _require_admin(update):
        return
    args = list(context.args or [])
    session = get_session()
    try:
        try:
            tour = _resolve_tournament(session, args)
        except ValueError as exc:
            await _reply(update, str(exc))
            return
        from services import league_schedule_service
        healed = league_schedule_service.heal_live_fixtures(session, tour.id)
        session.commit()
        if not healed:
            await _reply(update,
                         f"✅ <b>{html.escape(tour.name)}</b> — nothing stuck. "
                         "Every fixture showing as live has a match still being "
                         "played.")
            return
        names = {tt.id: tt.name for tt in
                 session.query(TournamentTeam).filter_by(tournament_id=tour.id).all()}
        lines = [f"🔧 <b>{html.escape(tour.name)}</b> — "
                 f"{len(healed)} fixture(s) put back to scheduled:", ""]
        for fx in healed:
            tag = f"M{fx.match_no}" if fx.match_no else f"#{fx.id}"
            pair = (f"{names.get(fx.team1_id, 'TBD')} vs "
                    f"{names.get(fx.team2_id, 'TBD')}")
            lines.append(f"   <code>{tag}</code> {html.escape(pair)} — "
                         f"{html.escape(getattr(fx, '_heal_reason', 'stale'))}")
        lines += ["", "They can be replayed, or recorded from a scorecard with "
                      "<code>/taddmatch</code>."]
        await _reply(update, "\n".join(lines))
    except Exception:
        session.rollback()
        logger.exception("tfixsync failed")
        await _reply(update, "⚠️ Couldn't sync the fixtures — check the logs.")
    finally:
        session.close()


# ──────────────────────────────────────────────────────────────────────
# /taddmatch — record a fixture from a written scorecard
# ──────────────────────────────────────────────────────────────────────

_ADDMATCH_USAGE = (
    "📄 <b>Record a match from a scorecard</b>\n\n"
    "<b>A match the bot played</b> — no file needed:\n"
    "   <code>/taddmatch &lt;match number&gt; &lt;bot match id&gt;</code>\n"
    "e.g. <code>/taddmatch 12 576</code>. The bot match id is the number in "
    "<code>MatchNo576.txt</code> and on its storage-channel caption "
    "(“📄 Scorecard · Match 576”). The bot rebuilds the full card — both "
    "innings, every batter and bowler — from its own records.\n\n"
    "<b>Any other scorecard</b> — send it as a <b>.txt file</b> (or as a plain "
    "message), then <b>reply to it</b> with:\n"
    "   <code>/taddmatch &lt;match number&gt;</code>\n\n"
    "The match number is the one on the fixture list "
    "(<code>/ctfixtures</code>, <code>/lptfixtures</code>).\n\n"
    "✅ <b>The bot's own <code>MatchNo&lt;id&gt;.txt</code> works as it is</b> — "
    "forward it here and reply to it; nothing needs editing. A Super Over in "
    "the file is read and kept out of the scoreline and the stats, the same "
    "way the bot records one itself.\n\n"
    "<b>Or write your own</b>\n<pre>{template}</pre>\n"
    "Batting lines are <code>Name runs (balls)</code> — add <code>6x4</code> / "
    "<code>2x6</code> for boundaries, <code>not out</code> or <code>*</code> for "
    "an unbeaten knock, and a dismissal if you have one. Bowling lines are "
    "<code>Name O-M-R-W</code>. A <code>Name, runs, balls, fours, sixes, "
    "out</code> comma form works too.\n\n"
    "The <b>Bowling</b> list under an innings is the fielding side's, exactly "
    "as a printed card reads. Nothing is written until you confirm the preview."
)


def _usage_text():
    return _ADDMATCH_USAGE.format(
        template=html.escape(scorecard_import.TEMPLATE))


def _pending(context):
    store = context.bot_data.setdefault("tour_import", {})
    # Drop anything nobody confirmed, oldest first, so a long-running bot never
    # accumulates abandoned previews.
    cutoff = time.time() - _PENDING_TTL
    for key in [k for k, v in store.items() if v.get("ts", 0) < cutoff]:
        store.pop(key, None)
    while len(store) > _MAX_PENDING:
        store.pop(min(store, key=lambda k: store[k].get("ts", 0)), None)
    return store


async def _read_card_text(update, context):
    """The scorecard text from the replied-to message, or None.

    A document is downloaded and decoded; a plain replied-to message is taken as
    the card itself, which is how a short one usually arrives.
    """
    message = update.effective_message
    reply = getattr(message, "reply_to_message", None) if message else None
    if reply is None:
        return None
    document = getattr(reply, "document", None)
    if document is None:
        return (reply.text or reply.caption or "").strip() or None
    size = getattr(document, "file_size", 0) or 0
    if size > MAX_CARD_BYTES:
        raise ScorecardError(
            f"That file is {size // 1024} KB — a scorecard should be a page of "
            f"text (limit {MAX_CARD_BYTES // 1024} KB).")
    handle = await context.bot.get_file(document.file_id)
    blob = bytes(await handle.download_as_bytearray())
    for encoding in ("utf-8", "utf-8-sig", "utf-16", "latin-1"):
        try:
            return blob.decode(encoding)
        except (UnicodeDecodeError, UnicodeError):
            continue
    raise ScorecardError(
        "Couldn't read that file as text — save it as a plain .txt file "
        "(UTF-8) and try again.")


def _find_fixture(session, tour, number):
    """The fixture an admin means by "match 45".

    Matches the number shown on the fixture list first, then falls back to the
    row id, so a free-play tournament (whose fixtures have no match number) can
    still be addressed.
    """
    fixture = (session.query(TournamentMatch)
               .filter_by(tournament_id=tour.id, match_no=int(number))
               .order_by(TournamentMatch.round_no, TournamentMatch.id).first())
    if fixture is None:
        # Fall back to the row id, but only for a fixture that carries no match
        # number of its own. Without that guard "/taddmatch 45" would land on
        # whatever row happens to have id 45 — which is some other match number
        # entirely, and an admin reading "45" has no way to see the difference.
        row = session.get(TournamentMatch, int(number))
        if row is not None and row.tournament_id == tour.id and not row.match_no:
            fixture = row
    if fixture is None:
        raise ScorecardError(
            f"No match {number} in {tour.name}. Check the number on "
            "/ctfixtures (or /lptfixtures).")
    return fixture


def _render_preview(tour, fixture, plan):
    """What the import would record, as an HTML message body."""
    first, second = plan["innings"]
    tag = f"Match {fixture.match_no}" if fixture.match_no else f"Fixture #{fixture.id}"
    lines = [
        f"📄 <b>{html.escape(tour.name)}</b> — {tag}",
        "",
        f"<b>{html.escape(first['team'].name or '—')}</b> "
        f"{first['runs']}/{first['wickets']} ({first['overs'] or '0'})",
        f"<b>{html.escape(second['team'].name or '—')}</b> "
        f"{second['runs']}/{second['wickets']} ({second['overs'] or '0'})",
        "",
        f"🏆 {html.escape(plan['result_text'])}",
    ]

    batters = [ln for ln in plan["lines"] if ln["batted"]]
    bowlers = [ln for ln in plan["lines"] if ln["bowled"]]
    if batters:
        top = sorted(batters, key=lambda ln: -ln["bat_runs"])[:5]
        lines += ["", "<b>Top scorers</b>"]
        lines += [f"   {html.escape(ln['name'])} {ln['bat_runs']}"
                  f"{'' if ln['bat_out'] else '*'} ({ln['bat_balls']})"
                  for ln in top]
    if bowlers:
        top = sorted(bowlers, key=lambda ln: (-ln["bowl_wickets"], ln["bowl_runs"]))[:5]
        lines += ["", "<b>Best bowling</b>"]
        lines += [f"   {html.escape(ln['name'])} "
                  f"{ln['bowl_wickets']}/{ln['bowl_runs']}" for ln in top]
    lines += ["", f"<i>{len(batters)} batting and {len(bowlers)} bowling "
                  f"line(s) will be added to the leaderboards.</i>"]
    if plan["swap_sides"]:
        lines.append("<i>The fixture's sides will be swapped so the team that "
                     "batted first is listed first (net run rate depends on "
                     "it).</i>")
    if plan["warnings"]:
        lines += ["", "⚠️ <b>Check these</b>"]
        lines += [f"   • {html.escape(w)}" for w in plan["warnings"][:8]]
        if len(plan["warnings"]) > 8:
            lines.append(f"   • …and {len(plan['warnings']) - 8} more.")
    lines += ["", "Nothing has been recorded yet — press <b>Record</b> to "
                  "write it to the table."]
    return "\n".join(lines)


async def taddmatch_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Preview a written scorecard against a fixture, ready to be recorded."""
    if not await _require_admin(update):
        return
    args = list(context.args or [])
    session = get_session()
    try:
        try:
            tour = _resolve_tournament(session, args)
        except ValueError as exc:
            await _reply(update, str(exc))
            return

        number = args[0].strip().lstrip("#mM") if args else ""
        if not number.isdigit():
            await _reply(update, _usage_text())
            return

        bot_match_id = (scorecard_import.parse_match_id(args[1])
                        if len(args) > 1 else None)
        if len(args) > 1 and bot_match_id is None:
            await _reply(update, _usage_text())
            return

        try:
            # A replied-to card always wins; the match id is for the file that
            # sits in the storage channel, where nobody can reply to it.
            text = await _read_card_text(update, context)
            if not text and bot_match_id is not None:
                text = scorecard_import.card_text_for_match(session, bot_match_id)
            if not text:
                await _reply(update,
                             "📄 Give the bot match id (<code>/taddmatch "
                             f"{html.escape(number)} 576</code>) or reply to the "
                             "message or text file holding the scorecard.\n\n"
                             + _usage_text())
                return

            # A fixture whose match died without recording is still marked live,
            # and would be refused below. Clear those first so the very matches
            # this command exists to rescue are importable.
            from services import league_schedule_service
            if league_schedule_service.heal_live_fixtures(session, tour.id):
                session.commit()

            fixture = _find_fixture(session, tour, number)
            parsed = scorecard_import.parse_scorecard(text)
            plan = scorecard_import.plan_import(session, fixture, parsed)
        except ScorecardError as exc:
            session.rollback()
            await _reply(update, f"⚠️ {html.escape(str(exc))}")
            return

        token = f"{int(time.time())}{fixture.id}"
        _pending(context)[token] = {
            "text": text, "fixture_id": fixture.id, "tournament_id": tour.id,
            "ts": time.time(),
        }
        keyboard = InlineKeyboardMarkup([[
            InlineKeyboardButton("✅ Record it", callback_data=f"{CB_IMPORT}ok_{token}"),
            InlineKeyboardButton("✖️ Cancel", callback_data=f"{CB_IMPORT}no_{token}"),
        ]])
        await _reply(update, _render_preview(tour, fixture, plan),
                     reply_markup=keyboard)
    except Exception:
        session.rollback()
        logger.exception("taddmatch preview failed")
        await _reply(update, "⚠️ Couldn't read that scorecard — check the logs.")
    finally:
        session.close()


async def taddmatch_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Record (or drop) a previewed scorecard."""
    query = update.callback_query
    if query is None:
        return
    data = (query.data or "")[len(CB_IMPORT):]
    action, _, token = data.partition("_")
    store = _pending(context)

    if action == "no":
        store.pop(token, None)
        await query.answer("Cancelled.")
        await query.edit_message_text("✖️ Import cancelled — nothing was recorded.")
        return

    pending = store.get(token)
    if not pending:
        await query.answer("That preview has expired — run /taddmatch again.",
                           show_alert=True)
        return
    if not is_admin(query.from_user.id if query.from_user else 0):
        await query.answer(NOT_ADMIN, show_alert=True)
        return

    session = get_session()
    try:
        tour = session.get(Tournament, pending["tournament_id"])
        fixture = session.get(TournamentMatch, pending["fixture_id"])
        if tour is None or fixture is None:
            raise ScorecardError("That fixture is gone — nothing was recorded.")
        # Re-parse and re-plan: the fixture may have been played, edited or
        # deleted between the preview and this press, and the plan must be built
        # against what is true now.
        parsed = scorecard_import.parse_scorecard(pending["text"])
        plan = scorecard_import.plan_import(session, fixture, parsed)
        scorecard_import.record_import(session, plan)
        session.commit()
        store.pop(token, None)
        # Read everything the confirmation needs while the session is still
        # open — a commit expires these rows, and they are about to detach.
        done = {
            "tour": tour.name or "—",
            "tag": (f"Match {fixture.match_no}" if fixture.match_no
                    else f"Fixture #{fixture.id}"),
            "result": plan["result_text"],
        }
    except ScorecardError as exc:
        session.rollback()
        await query.answer()
        await query.edit_message_text(f"⚠️ {html.escape(str(exc))}",
                                      parse_mode="HTML")
        return
    except Exception:
        session.rollback()
        logger.exception("taddmatch record failed")
        await query.answer("Couldn't record it — check the logs.", show_alert=True)
        return
    finally:
        session.close()

    await query.answer("Recorded.")
    await query.edit_message_text(
        f"✅ <b>{html.escape(done['tour'])}</b> — {done['tag']} recorded.\n"
        f"{html.escape(done['result'])}\n\n"
        "Points table, net run rate and the player leaderboards have been "
        "rebuilt. Remove it from the admin dashboard to undo.",
        parse_mode="HTML")


# ──────────────────────────────────────────────────────────────────────
# /tratingrule — "at least N players rated X or lower" in every XI
# ──────────────────────────────────────────────────────────────────────

async def tratingrule_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Read or set the tournament's rating rule.

    ``/tratingrule 83 3`` — every Playing XI must field at least 3 players
    rated 83 or lower. ``/tratingrule off 83`` drops that rule,
    ``/tratingrule clear`` drops them all, and a bare ``/tratingrule`` lists
    them. A leading ``#7`` picks the tournament when more than one is running.
    """
    if not await _require_admin(update):
        return
    from services import rating_rules as RR
    args = list(context.args or [])
    session = get_session()
    try:
        try:
            tour = _resolve_tournament(session, args)
            action, cap, need = RR.parse_command(args)
        except ValueError as exc:
            await _reply(update,
                         f"{html.escape(str(exc))}\nUsage: "
                         "<code>/tratingrule [#id] &lt;max rating&gt; &lt;min players&gt;</code>"
                         " · <code>/tratingrule off 83</code> · "
                         "<code>/tratingrule clear</code>")
            return
        rules = tournament_service.rating_rules(tour)
        if action != "list":
            rules = tournament_service.set_rating_rules(
                session, tour, RR.apply_command(rules, action, cap, need))
            session.commit()
        if not rules:
            await _reply(update,
                         f"⭐ <b>{html.escape(tour.name)}</b> — no rating rule.\n"
                         "Add one with <code>/tratingrule 83 3</code> — every XI "
                         "must field at least 3 players rated 83 or lower.")
            return
        lines = [f"⭐ <b>{html.escape(tour.name)}</b> — rating rule"]
        lines += [f"· {html.escape(RR.describe(rule))} in every XI" for rule in rules]
        lines += ["", "<i>The XI picker shows it as a live check, and the "
                      "bot's XI follows it too.</i>"]
        await _reply(update, "\n".join(lines))
    except Exception:
        session.rollback()
        logger.exception("tratingrule failed")
        await _reply(update, "⚠️ Couldn't update the rating rule — check the logs.")
    finally:
        session.close()


# ──────────────────────────────────────────────────────────────────────
# /dynamics — turn the Tournament Dynamics (Team Management) system on/off
# ──────────────────────────────────────────────────────────────────────
#
# The system is gated by TWO switches: a global master
# (``tournament_dynamics_config.enabled``) AND a per-tournament opt-in
# (``Tournament.dynamics_enabled``). Both must be on for anything to change.
# This command is the in-chat admin control for both, plus the sub-system
# flags — so an admin never has to touch the database to roll it out.

_DYN_SUBFLAGS = {
    "power": "match_power_enabled", "matchpower": "match_power_enabled",
    "match_power": "match_power_enabled",
    "reputation": "reputation_enabled", "rep": "reputation_enabled",
    "fans": "fans_enabled",
    "review": "decision_review_enabled", "decision": "decision_review_enabled",
    "letsplay": "letsplay_rep_fans_enabled", "lprepfans": "letsplay_rep_fans_enabled",
}

_DYN_SUB_LABEL = {
    "match_power_enabled": "Match power (in-match rating / captaincy effect)",
    "reputation_enabled": "Club reputation",
    "fans_enabled": "Fans",
    "decision_review_enabled": "Captain decision review",
    "letsplay_rep_fans_enabled": "Lets Play rep / fans",
}

_DYN_USAGE = (
    "⚙️ <b>/dynamics</b> — Tournament Dynamics (Team Management)\n"
    "<code>/dynamics</code> — show status\n"
    "<code>/dynamics on</code> · <code>/dynamics off</code> — global master switch\n"
    "<code>/dynamics tour on [#id]</code> · <code>/dynamics tour off [#id]</code>"
    " — this tournament's opt-in\n"
    "<code>/dynamics sub &lt;name&gt; on|off</code> — a sub-system "
    "(power, reputation, fans, review, letsplay)\n"
    "<i>Both the master switch AND a tournament's opt-in must be on for anything "
    "to change.</i>")


def _dyn_onoff(token):
    t = (token or "").strip().lower()
    if t in ("on", "enable", "enabled", "true", "1", "yes"):
        return True
    if t in ("off", "disable", "disabled", "false", "0", "no"):
        return False
    return None


def _dyn_get_or_create_row(session):
    from models import TournamentDynamicsConfig
    row = (session.query(TournamentDynamicsConfig)
           .order_by(TournamentDynamicsConfig.id).first())
    if row is None:
        row = TournamentDynamicsConfig()
        session.add(row)
        session.flush()
    return row


def _dyn_status_text(session):
    from services import tournament_dynamics_config as tdc
    cfg = tdc.get_config(session, force=True)
    master = bool(cfg.get("enabled"))
    lines = ["⚙️ <b>Tournament Dynamics</b> — status",
             f"· Master switch: {'🟢 ON' if master else '🔴 OFF'}"]
    for col, label in _DYN_SUB_LABEL.items():
        lines.append(f"   · {html.escape(label)}: "
                     f"{'on' if cfg.get(col) else 'off'}")
    running = (tournament_service.get_active_tournaments(
        session, kind=tournament_service.KIND_CHALLENGE)
        + tournament_service.get_active_tournaments(
            session, kind=tournament_service.KIND_LETSPLAY))
    if running:
        lines.append("· Running tournaments:")
        for t in running:
            opt = bool(getattr(t, "dynamics_enabled", False))
            if master and opt:
                state = "✅ active"
            elif opt:
                state = "🟡 opted-in (master is off)"
            else:
                state = "— off"
            lines.append(f"   <code>#{t.id}</code> {html.escape(t.name)}: {state}")
    else:
        lines.append("· No tournaments running right now.")
    if not master:
        lines.append("\n<i>Turn the master on with</i> <code>/dynamics on</code>"
                     "<i>, then opt a tournament in with</i> "
                     "<code>/dynamics tour on #id</code>.")
    return "\n".join(lines)


async def dynamics_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Admin control for the Tournament Dynamics system (see ``_DYN_USAGE``)."""
    if not await _require_admin(update):
        return
    from services import tournament_dynamics_config as tdc
    args = list(context.args or [])
    session = get_session()
    try:
        if not args:
            await _reply(update, _dyn_status_text(session))
            return
        sub = args[0].strip().lower()

        # Global master switch: /dynamics on|off
        master_state = _dyn_onoff(sub)
        if master_state is not None:
            row = _dyn_get_or_create_row(session)
            row.enabled = master_state
            session.commit()
            tdc.invalidate_cache()
            head = ("🟢 Tournament Dynamics master switch is now <b>ON</b>."
                    if master_state else
                    "🔴 Tournament Dynamics master switch is now <b>OFF</b> "
                    "— global kill-switch, nothing changes in any tournament.")
            await _reply(update, head + "\n\n" + _dyn_status_text(session))
            return

        # Per-tournament opt-in: /dynamics tour on|off [#id]
        if sub in ("tour", "tournament", "t"):
            rest = args[1:]
            state = _dyn_onoff(rest[0]) if rest else None
            if state is None:
                await _reply(update, "Say on or off: "
                             "<code>/dynamics tour on [#id]</code>.\n\n" + _DYN_USAGE)
                return
            try:
                tour = _resolve_tournament(session, rest[1:])
            except ValueError as exc:
                await _reply(update, html.escape(str(exc)))
                return
            tour.dynamics_enabled = state
            session.commit()
            cfg = tdc.get_config(session, force=True)
            note = "" if cfg.get("enabled") else (
                "\n⚠️ The global master switch is still OFF — run "
                "<code>/dynamics on</code> for this to take effect.")
            await _reply(update,
                         f"{'🟢' if state else '🔴'} <b>{html.escape(tour.name)}</b>"
                         f" dynamics opt-in is now <b>{'ON' if state else 'OFF'}</b>."
                         + note)
            return

        # Sub-system flag: /dynamics sub <name> on|off
        if sub in ("sub", "subsystem", "flag"):
            rest = args[1:]
            key = rest[0].strip().lower() if rest else ""
            state = _dyn_onoff(rest[1]) if len(rest) > 1 else None
            if key not in _DYN_SUBFLAGS or state is None:
                names = ", ".join(sorted(set(_DYN_SUBFLAGS)))
                await _reply(update, "Usage: <code>/dynamics sub &lt;name&gt; "
                             f"on|off</code>\nNames: {names}")
                return
            col = _DYN_SUBFLAGS[key]
            row = _dyn_get_or_create_row(session)
            setattr(row, col, state)
            session.commit()
            tdc.invalidate_cache()
            await _reply(update,
                         f"{'🟢' if state else '🔴'} "
                         f"{html.escape(_DYN_SUB_LABEL[col])} is now "
                         f"<b>{'on' if state else 'off'}</b>.\n\n"
                         + _dyn_status_text(session))
            return

        await _reply(update, _DYN_USAGE)
    except Exception:
        session.rollback()
        logger.exception("dynamics command failed")
        await _reply(update,
                     "⚠️ Couldn't update Tournament Dynamics — check the logs.")
    finally:
        session.close()


# ──────────────────────────────────────────────────────────────────────
# /tseasons — which past seasons "Total Season Stats" adds up
# ──────────────────────────────────────────────────────────────────────

async def tseasons_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Link a running tournament to completed seasons, by number.

    ``/tseasons`` lists 🟢 running tournaments and ✅ completed ones (📦 saved
    seasons included), each numbered. Then:

        /tseasons 2 | 3        running #2 adds completed #3
        /tseasons 2 | 3 5      …and #5
        /tseasons 2 | -3       unlink #3
        /tseasons 2 | auto     back to "every season in the league"
        /tseasons 2            what running #2 is linked to
    """
    if not await _require_admin(update):
        return
    from services import season_archive as SA
    raw = " ".join(context.args or [])
    session = get_session()
    try:
        try:
            action, run_no, numbers = SA.parse_link_command(raw)
        except ValueError as exc:
            await _reply(update, f"{html.escape(str(exc))}\n\n{_TSEASONS_USAGE}")
            return
        running = SA.running_tournaments(session)
        completed = SA.completed_seasons(session)

        if action == "list":
            await _reply_long(update, _tseasons_listing(session, SA, running, completed))
            return
        if not 1 <= run_no <= len(running):
            await _reply_long(update, f"There is no running tournament #{run_no}.\n\n"
                              + _tseasons_listing(session, SA, running, completed))
            return
        tour = running[run_no - 1]
        if numbers and any(not 1 <= n <= len(completed) for n in numbers):
            await _reply_long(update, "Those numbers aren't all on the completed list.\n\n"
                              + _tseasons_listing(session, SA, running, completed))
            return

        note = ""
        if action in ("link", "unlink", "auto"):
            refs = SA.linked_refs(tour)
            chosen = [completed[n - 1]["ref"] for n in (numbers or [])]
            if action == "link":
                refs += [r for r in chosen if r not in refs]
                note = "🔗 Linked."
            elif action == "unlink":
                refs = [r for r in refs if r not in chosen]
                note = "✂️ Unlinked."
            else:
                refs = []
                note = "♻️ Back to automatic."
            SA.set_linked_refs(session, tour, refs)
            session.commit()

        labels = SA.link_labels(session, tour)
        lines = [f"{note}\n" if note else "",
                 f"🟢 <b>{html.escape(tour.name)}</b> — Total Season Stats adds:"]
        if labels:
            lines += [f"   ✅ {html.escape(label)}" for label in labels]
        else:
            lines.append("   <i>every season in "
                         f"{html.escape(tour.league_name or 'the same league')} "
                         "(automatic)</i>")
        await _reply(update, "\n".join(line for line in lines if line is not None).strip())
    except Exception:
        session.rollback()
        logger.exception("tseasons failed")
        await _reply(update, "⚠️ Couldn't update the season links — check the logs.")
    finally:
        session.close()


_TSEASONS_USAGE = ("<code>/tseasons 2 | 3</code> link · "
                   "<code>/tseasons 2 | 3 5</code> several · "
                   "<code>/tseasons 2 | -3</code> unlink · "
                   "<code>/tseasons 2 | auto</code> reset")


def _tseasons_listing(session, SA, running, completed):
    """The two numbered lists, with each running tournament's links."""
    lines = ["📚 <b>Season links</b> — which past seasons each running "
             "tournament's <b>Total Season Stats</b> adds up", "",
             "🟢 <b>Running tournaments</b>"]
    if not running:
        lines.append("   <i>none</i>")
    for n, t in enumerate(running, start=1):
        labels = SA.link_labels(session, t)
        linked = (", ".join(html.escape(l) for l in labels) if labels
                  else "<i>auto: whole league</i>")
        lines.append(f"<code>{n}</code> {html.escape(t.name)}"
                     + (f" <i>({html.escape(t.league_name)})</i>" if t.league_name else ""))
        lines.append(f"     ↳ {linked}")
    lines += ["", "✅ <b>Completed tournaments</b> (📦 = deleted, stats kept)"]
    if not completed:
        lines.append("   <i>none yet</i>")
    for n, c in enumerate(completed, start=1):
        extra = " · ".join(x for x in (c["league"], c["when"]) if x)
        lines.append(f"<code>{n}</code> {'📦 ' if c['saved'] else ''}"
                     f"{html.escape(c['label'])}"
                     + (f" <i>({html.escape(extra)})</i>" if extra else ""))
    lines += ["", _TSEASONS_USAGE]
    return "\n".join(lines)


async def _reply_long(update, text):
    """Send ``text`` split at line breaks into messages Telegram accepts."""
    from utils.message_chunks import chunk_blocks
    # chunk_blocks drops empty blocks; a lone space keeps the blank lines.
    for part in chunk_blocks([line or " " for line in text.split("\n")]):
        await _reply(update, part)


# ──────────────────────────────────────────────────────────────────────
# /tsim — settle a fixture that won't be played
# ──────────────────────────────────────────────────────────────────────
#
# Some sides never get round to their match, and a round-by-round schedule
# can't move on while one fixture sits unplayed. /tsim settles it: team 1 wins,
# team 2 wins, or a coin toss — with a believable score line so net run rate
# still moves — and the result is marked "(simulated)" on the fixture list.

CB_SIM = "tsim_"

_SIM_USAGE = (
    "🎲 <b>Simulate a fixture</b>\n\n"
    "<code>/tsim</code> — the matches open right now, with buttons\n"
    "<code>/tsim &lt;match no&gt; 1</code> — team 1 wins\n"
    "<code>/tsim &lt;match no&gt; 2</code> — team 2 wins\n"
    "<code>/tsim &lt;match no&gt; random</code> — either side, at random\n"
    "<code>/tsim &lt;match no&gt; &lt;team name&gt;</code> — that team wins\n"
    "<code>/tsim round</code> — every unplayed match this round, at random\n\n"
    "Only a fixture that hasn't started can be simulated. When both a CIPL and a "
    "Lets Play tournament are running, put the id first: "
    "<code>/tsim #7 12 2</code>."
)

# How many fixtures get buttons in one /tsim listing (Telegram keyboards get
# unwieldy past this; the rest are still simulable by number).
_SIM_BUTTONS = 12


def _open_fixtures(session, tour):
    """Scheduled fixtures, both sides known, in the round that's open now."""
    from services import league_schedule_service
    rows = (session.query(TournamentMatch)
            .filter_by(tournament_id=tour.id, status="scheduled")
            .filter(TournamentMatch.team1_id.isnot(None),
                    TournamentMatch.team2_id.isnot(None))
            .order_by(TournamentMatch.match_no, TournamentMatch.id).all())
    rnd = league_schedule_service.open_round(session, tour.id)
    return [fx for fx in rows
            if not league_schedule_service.is_round_locked(fx, rnd)]


def _sim_tag(fx):
    return f"M{fx.match_no}" if fx.match_no else f"#{fx.id}"


def _sim_line(fx, names):
    sc1 = f"{fx.inn1_runs}/{fx.inn1_wickets}" if fx.inn1_runs is not None else "—"
    sc2 = f"{fx.inn2_runs}/{fx.inn2_wickets}" if fx.inn2_runs is not None else "—"
    return (f"<code>{_sim_tag(fx)}</code> "
            f"{html.escape(names.get(fx.team1_id, 'TBD'))} {sc1} · "
            f"{html.escape(names.get(fx.team2_id, 'TBD'))} {sc2}\n"
            f"   ✅ {html.escape(fx.result_text or 'done')}")


def _sim_listing(session, tour):
    """``(text, keyboard)`` for the fixtures that can be simulated now."""
    from services import league_schedule_service
    names = {tt.id: tt.name or "—" for tt in
             session.query(TournamentTeam).filter_by(tournament_id=tour.id).all()}
    open_fx = _open_fixtures(session, tour)
    head = f"🎲 <b>{html.escape(tour.name)}</b> — simulate a fixture"
    _, _, progress = league_schedule_service.split_open_round(session, tour.id, open_fx)
    banner = league_schedule_service.round_banner(progress, 0, tour)
    if banner:
        head += f"\n🔵 {banner}"
    if not open_fx:
        return (f"{head}\n\nNothing to simulate — no unplayed fixture with both "
                "teams set is open right now.", None)
    lines = [head, ""]
    buttons = []
    for fx in open_fx:
        a, b = names.get(fx.team1_id, "TBD"), names.get(fx.team2_id, "TBD")
        lines.append(f"<code>{_sim_tag(fx)}</code> {html.escape(a)} vs "
                     f"{html.escape(b)}")
        if len(buttons) < _SIM_BUTTONS:
            buttons.append([
                InlineKeyboardButton(f"✅ {a[:14]}",
                                     callback_data=f"{CB_SIM}{fx.id}_1"),
                InlineKeyboardButton(f"✅ {b[:14]}",
                                     callback_data=f"{CB_SIM}{fx.id}_2"),
                InlineKeyboardButton(f"🎲 {_sim_tag(fx)}",
                                     callback_data=f"{CB_SIM}{fx.id}_random"),
            ])
    if len(open_fx) > 1:
        buttons.append([InlineKeyboardButton(
            f"🎲 Simulate all {len(open_fx)} at random",
            callback_data=f"{CB_SIM}round{tour.id}_random")])
    lines += ["", "Pick the winner for a match, or 🎲 for either side. "
                  "Or type <code>/tsim &lt;match no&gt; 1|2|random</code>."]
    return "\n".join(lines), InlineKeyboardMarkup(buttons)


def _simulate(session, tour, fixtures, outcome):
    """Simulate ``fixtures`` in turn; returns the reply text. Caller commits."""
    names = {tt.id: tt.name or "—" for tt in
             session.query(TournamentTeam).filter_by(tournament_id=tour.id).all()}
    done, news = [], []
    for fx in fixtures:
        tm = tournament_service.simulate_fixture(session, fx.id, outcome)
        done.append(_sim_line(tm, names))
        line = tournament_service.schedule_news(session, tm)
        if line and line not in news:
            news.append(line)
    out = [f"🎲 <b>{html.escape(tour.name)}</b> — "
           f"{len(done)} fixture{'s' if len(done) != 1 else ''} simulated", ""]
    out += done
    if news:
        out += [""] + news
    out += ["", "<i>🔁 The teams can still play a simulated match — the real "
                "result then replaces the simulated one.</i>"]
    return "\n".join(out)


def _sim_outcome(session, tour, fx, token):
    """``"1"``/``"2"``/``"random"`` from what the admin typed."""
    t = (token or "").strip().lower()
    if t in ("1", "2", "random"):
        return t
    if t in ("r", "rand", "either", "any", "toss"):
        return "random"
    team = _find_team(session, tour, token)
    if team.id == fx.team1_id:
        return "1"
    if team.id == fx.team2_id:
        return "2"
    raise ValueError(f"{team.name} isn't playing {_sim_tag(fx)}.")


async def tsim_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/tsim — simulate an unplayed fixture (team 1, team 2 or random)."""
    if not await _require_admin(update):
        return
    args = list(context.args or [])
    session = get_session()
    try:
        try:
            tour = _resolve_tournament(session, args)
            if args and args[0].lower() in ("help", "?"):
                await _reply(update, _SIM_USAGE)
                return
            if not args:
                text, kb = _sim_listing(session, tour)
                await _reply(update, text, reply_markup=kb)
                return
            if args[0].lower() == "round":
                fixtures = _open_fixtures(session, tour)
                if not fixtures:
                    raise ValueError("Nothing to simulate — no unplayed fixture "
                                     "is open right now.")
                outcome = "random"
            else:
                tag = args[0].lstrip("mM#")
                if not tag.isdigit():
                    raise ValueError(_SIM_USAGE)
                fx = (session.query(TournamentMatch)
                      .filter_by(tournament_id=tour.id, match_no=int(tag)).first())
                if fx is None:
                    raise ValueError(f"No match number {tag} in {tour.name}.")
                outcome = _sim_outcome(session, tour, fx,
                                       " ".join(args[1:]) or "random")
                fixtures = [fx]
            text = _simulate(session, tour, fixtures, outcome)
            session.commit()
        except ValueError as exc:
            session.rollback()
            msg = str(exc)
            await _reply(update, msg if msg == _SIM_USAGE
                         else f"⚠️ {html.escape(msg)}")
            return
        await _reply(update, text)
    except Exception:
        session.rollback()
        logger.exception("tsim failed")
        await _reply(update, "⚠️ Couldn't simulate that — check the logs.")
    finally:
        session.close()


async def tsim_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """A /tsim button: ``tsim_<fixture>_<1|2|random>`` or ``tsim_round<tour>_random``."""
    query = update.callback_query
    if query is None:
        return
    if not is_admin(query.from_user.id if query.from_user else 0):
        await query.answer(NOT_ADMIN, show_alert=True)
        return
    target, _, outcome = (query.data or "")[len(CB_SIM):].partition("_")
    session = get_session()
    try:
        try:
            if target.startswith("round"):
                tour = session.get(Tournament, int(target[len("round"):]))
                if tour is None:
                    raise ValueError("That tournament is gone.")
                fixtures = _open_fixtures(session, tour)
                if not fixtures:
                    raise ValueError("Nothing left to simulate this round.")
            else:
                fx = session.get(TournamentMatch, int(target))
                if fx is None:
                    raise ValueError("That fixture is gone.")
                tour = session.get(Tournament, fx.tournament_id)
                fixtures = [fx]
            text = _simulate(session, tour, fixtures, outcome or "random")
            session.commit()
        except ValueError as exc:
            session.rollback()
            await query.answer(str(exc)[:200], show_alert=True)
            return
    except Exception:
        session.rollback()
        logger.exception("tsim callback failed")
        await query.answer("Couldn't simulate it — check the logs.", show_alert=True)
        return
    finally:
        session.close()
    await query.answer("Simulated.")
    msg = query.message
    if msg is not None:
        await msg.reply_text(text, parse_mode="HTML",
                             disable_web_page_preview=True)


# ──────────────────────────────────────────────────────────────────────
# The tournament watch job, /tsetchat and /tdeadline
# ──────────────────────────────────────────────────────────────────────

def _markup(rows):
    if not rows:
        return None
    return InlineKeyboardMarkup([[InlineKeyboardButton(label, callback_data=data)
                                  for label, data in row] for row in rows])


async def _send_post(bot, chat_id, post, with_buttons=True):
    markup = _markup(post.buttons) if with_buttons else None
    if post.photo:
        import io
        caption = post.text if len(post.text) <= 1024 else None
        await bot.send_photo(chat_id, io.BytesIO(post.photo), caption=caption,
                             parse_mode="HTML", reply_markup=markup)
        if caption is None and post.text:
            await bot.send_message(chat_id, post.text, parse_mode="HTML",
                                   disable_web_page_preview=True)
        return
    from utils.message_chunks import chunk_blocks
    parts = chunk_blocks([post.text])
    for i, part in enumerate(parts):
        await bot.send_message(chat_id, part, parse_mode="HTML",
                               disable_web_page_preview=True,
                               reply_markup=markup if i == len(parts) - 1 else None)


async def tournament_watch_job(context):
    """Every couple of minutes: send whatever the tournament watch says is due."""
    from services import tournament_watch
    session = get_session()
    try:
        due = tournament_watch.tick_all(session)
        # Commit first: the bookkeeping is what stops a post going out twice,
        # and a lost post is better than one repeated every two minutes.
        session.commit()
    except Exception:
        session.rollback()
        logger.exception("tournament watch tick failed")
        return
    finally:
        session.close()
    bot = context.bot
    for tid, post in due:
        if post.chat_id:
            async def send(post=post):
                await _send_post(bot, post.chat_id, post)
                return True
            try:
                if post.key:
                    from services.stats_hub.after_match import from_main_bot
                    await from_main_bot(tid, post.key, post.chat_id, send)
                else:
                    await send()
            except Exception:
                logger.warning("tournament watch: group post to %s failed",
                               post.chat_id, exc_info=True)
        for tg_id, text in post.dms:
            try:
                dm = type(post)(text=text, photo=post.photo,
                                buttons=post.buttons if post.dm_buttons else [])
                await _send_post(bot, tg_id, dm)
            except Exception:
                logger.info("tournament watch: DM to %s failed", tg_id)


async def tsetchat_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/tsetchat — post this tournament's news (recaps, deadlines…) in this group, or ``/tsetchat @channel`` in a channel."""
    if not await _require_admin(update):
        return
    chat = update.effective_chat
    args = list(context.args or [])
    channel = next((a for a in args if a.startswith(("@", "-100", "http", "t.me/"))), None)
    if channel:
        args.remove(channel)
        await _news_channel(update, context, channel, args)
        return
    if chat is None or chat.id > 0:
        await _reply(update, "Run <code>/tsetchat</code> inside the group the "
                             "tournament news should go to. For a channel, send "
                             "<code>/tsetchat @channelname</code>.")
        return
    session = get_session()
    try:
        try:
            tour = _resolve_tournament(session, args)
        except ValueError as exc:
            await _reply(update, str(exc))
            return
        tour.announce_chat_id = chat.id
        session.commit()
        if tour.news_chat_id:
            from services import news_place
            await _reply(update, f"📣 This is the group of <b>{html.escape(tour.name)}</b> now. Its pictures and news "
                                 f"still go to <b>{html.escape(news_place.name(session, tour))}</b>. To change that, open Match days on the website.")
            return
        await _reply(update, f"📣 <b>{html.escape(tour.name)}</b> — round recaps, "
                             "deadline alerts, the bracket and the awards "
                             "ceremony will be posted here. Strict daily matchday schedules "
                             "and deadline reminders will also be posted here when enabled.")
    finally:
        session.close()


async def _news_channel(update, context, place, args):
    """Post in a channel from now on. The website does the same (Match days)."""
    from telegram.error import TelegramError
    from services import news_place
    session = get_session()
    try:
        tour = _resolve_tournament(session, args)
        to = news_place.read(place)
        try:
            chat = await context.bot.get_chat(to)
            if chat.type == "private":
                raise ValueError("That is a person, not a channel. " + news_place.HOW)
            await context.bot.send_message(chat.id, news_place.hello(tour.name), parse_mode="HTML")
        except TelegramError as exc:
            raise news_place.refused(to, exc.message) from exc
        news_place.use(session, tour, dict(id=chat.id, title=chat.title or str(to), type=chat.type, username=getattr(chat, "username", None)))
        session.commit()
        await _reply(update, f"📣 The pictures and news of <b>{html.escape(tour.name)}</b> go to <b>{html.escape(chat.title or str(to))}</b> now.")
    except ValueError as exc:
        session.rollback()
        await _reply(update, str(exc))
    finally:
        session.close()


_DEADLINE_USAGE = (
    "⏳ <b>Round deadlines</b>\n\n"
    "<code>/tdeadline 48h</code> — every round gets 48 hours (or <code>2d</code>)\n"
    "<code>/tdeadline +12h</code> — give the current round 12 more hours\n"
    "<code>/tdeadline off</code> — no deadlines\n\n"
    "In batch modes the open rounds share a deadline. In phased mode a length "
    "updates future batches, and you can edit the initial IST deadline with /tfixturemode. "
    "Reminders go out 24h and 2h before the end. When a round's time runs out "
    "the admins are alerted — <b>nothing is simulated automatically</b>; settle "
    "a match with <code>/tsim</code> or extend the round."
)


# ── /tfixturemode — rolling, batch, manual, scheduled or all ─────────

_FIXTURE_MODE_USAGE = (
    "Usage: <code>/tfixturemode round</code> — release the schedule one round "
    "at a time (the next round opens when this one is finished)\n"
    "<code>/tfixturemode all</code> — release every fixture at once: all shown, "
    "any of them playable in any order\n"
    "<code>/tfixturemode 3</code> — keep three rounds open at a time\n"
    "<code>/tfixturemode batch 3</code> — open 1–3, then 4–6 when all finish\n"
    "<code>/tfixturemode phased 1 3 YYYY-MM-DD HH:MM 1 24h</code> — open 1–3 "
    "with a fixed IST deadline, then open one round at a time for 24h each\n"
    "<code>/tfixturemode manual 3</code> — open batches only when you choose\n"
    "<code>/tfixturemode scheduled 3 48h</code> — release 3 more rounds every 48h\n"
    "<code>/tfixturemode next 2</code> — open 2 additional rounds now\n"
    "Add <code>#id</code> first to pick a tournament when several are running."
)
_FIXTURE_MODE_WORDS = {
    "round": False, "rounds": False, "roundbyround": False, "locked": False,
    "all": True, "allatonce": True, "full": True, "open": True,
}


def _fixture_mode_summary(tour):
    from services.league_schedule_service import release_mode
    release = release_mode(tour)
    if getattr(tour, "fixtures_all_at_once", False):
        mode = "📋 <b>All at once</b> — every fixture is shown and playable"
    elif release == "matchday":
        mode = (f"📅 <b>Match days</b> — {tour.match_rounds_per_day} round(s) a day. "
                "Change them on the website, Match days page")
    elif release == "phased":
        from utils.tournament_time import format_ist
        mode = (f"🔵 <b>Initial rounds {tour.fixture_initial_round_from}–{tour.fixture_initial_round_to}</b> "
                f"due {format_ist(tour.fixture_initial_deadline_at)}. Then "
                f"<b>{tour.fixture_round_window}</b> round(s) per batch for <b>{tour.round_hours}h</b> each")
    elif release in ("batch", "manual", "scheduled"):
        descriptions = {"batch": "the next batch opens when the whole batch finishes",
                        "manual": "the admin opens additional rounds with /tfixturemode next",
                        "scheduled": f"another batch opens every {tour.fixture_batch_hours}h"}
        mode = f"🔵 <b>{tour.fixture_round_window} rounds per {release} batch</b> — {descriptions[release]}"
    elif (getattr(tour, "fixture_round_window", 1) or 1) > 1:
        mode = (f"🔵 <b>{tour.fixture_round_window} rounds at a time</b> — "
                "the window advances as the earliest round finishes")
    else:
        mode = ("🔵 <b>Round by round</b> — only the open round is shown and "
                "playable; the next unlocks when it's finished")
    return f"🗓️ <b>{html.escape(tour.name)}</b> fixtures: {mode}."


async def tfixturemode_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Configure league releases, or explicitly open additional rounds."""
    if not await _require_admin(update):
        return
    args = list(context.args or [])
    session = get_session()
    try:
        try:
            tour = _resolve_tournament(session, args)
        except ValueError as exc:
            await _reply(update, f"⚠️ {exc}")
            return
        if not args:
            await _reply(update, _fixture_mode_summary(tour) + "\n\n"
                         + _FIXTURE_MODE_USAGE)
            return
        from services import league_schedule_service as lss, match_days
        if args[0].lower() in ("batch", "manual", "scheduled", "next", "phased"):
            try:
                mode = args[0].lower()
                if mode == "next" and len(args) <= 2:
                    end = lss.open_next_rounds(session, tour, int(args[1]) if len(args) == 2 else None)
                    session.commit()
                    await _reply(update, f"✅ Rounds through {end} are now open.")
                    return
                if mode == "phased" and len(args) == 7:
                    from services.tournament_watch import parse_hours
                    hours, relative = parse_hours(args[6])
                    if relative:
                        raise ValueError("Use a duration such as 24h, without +.")
                    lss.configure_phased_release(session, tour, args[1], args[2],
                                                 f"{args[3]} {args[4]}", args[5], hours)
                    session.commit()
                    await _reply(update, "✅ " + _fixture_mode_summary(tour))
                    return
                if mode == "phased" or len(args) != (3 if mode == "scheduled" else 2):
                    raise ValueError("Check the command arguments.")
                hours = 48
                if mode == "scheduled":
                    from services.tournament_watch import parse_hours
                    hours, relative = parse_hours(args[2])
                    if relative:
                        raise ValueError("Use an interval such as 48h, without +.")
                lss.configure_release(session, tour, mode, int(args[1]), hours)
                session.commit()
                await _reply(update, "✅ " + _fixture_mode_summary(tour))
            except (ValueError, OverflowError) as exc:
                session.rollback()
                await _reply(update, f"⚠️ {html.escape(str(exc))}\n\n" + _FIXTURE_MODE_USAGE)
            return
        word = "".join(args).lower().replace("-", "").replace("_", "")
        if len(args) == 1 and args[0].isascii() and args[0].isdigit() and 0 < int(args[0]) <= 2147483647:
            if lss.release_mode(tour) == "phased":
                lss.clear_phased_release(tour)
            elif lss.release_mode(tour) == lss.MATCHDAY:
                match_days.clear(session, tour)
            tour.fixture_round_window = int(args[0])
            tour.fixtures_all_at_once = False
            tour.fixture_release_mode = "rolling"
            tour.fixture_open_through = 0
            tour.fixture_next_release_at = None
            session.commit()
            await _reply(update, "✅ " + _fixture_mode_summary(tour))
            return
        if word not in _FIXTURE_MODE_WORDS:
            await _reply(update, _FIXTURE_MODE_USAGE)
            return
        if lss.release_mode(tour) == "phased":
            lss.clear_phased_release(tour)
        elif lss.release_mode(tour) == lss.MATCHDAY:
            match_days.clear(session, tour)
        tour.fixtures_all_at_once = _FIXTURE_MODE_WORDS[word]
        tour.fixture_round_window = 1
        tour.fixture_release_mode = "rolling"
        tour.fixture_open_through = 0
        tour.fixture_next_release_at = None
        session.commit()
        await _reply(update, "✅ " + _fixture_mode_summary(tour))
    finally:
        session.close()


def _deadline_summary(session, tour):
    from services import tournament_watch as tw
    from services import league_schedule_service as lss
    from utils.tournament_time import format_ist
    mode = lss.release_mode(tour)
    batch = mode in lss.BATCH_RELEASE_MODES
    rnd = lss.deadline_round(session, tour)
    if mode == lss.MATCHDAY:
        from services import match_days
        return f"📅 <b>{html.escape(tour.name)}</b> — {match_days.banner(session, tour)}"
    if mode == "phased":
        line = (f"⏳ <b>{html.escape(tour.name)}</b> — initial rounds "
                f"{tour.fixture_initial_round_from}–{tour.fixture_initial_round_to} due "
                f"{format_ist(tour.fixture_initial_deadline_at)}. Follow-up batches get <b>{tour.round_hours}h</b>.")
        if rnd is not None and rnd > tour.fixture_initial_round_to:
            first = lss.current_round(session, tour.id)
            line += f"\nBatch through Round {rnd} · {tw.format_deadline(tw.phased_deadline(session, tour, rnd, first))}"
        return line
    if not tour.round_hours and not tour.round_deadline_at:
        return f"⏳ <b>{html.escape(tour.name)}</b> — no round deadlines."
    unit = "batch" if batch else "round"
    line = f"⏳ <b>{html.escape(tour.name)}</b>"
    if tour.round_hours:
        line += f" — each {unit} gets <b>{tour.round_hours}h</b>."
    left = tw.deadline_text(tour)
    if left:
        label = f"Batch through Round {rnd}" if batch else f"Round {rnd}"
        line += f"\n{label}: {left}."
    return line


async def tdeadline_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/tdeadline [48h | +12h | off] — round deadlines (alert only)."""
    if not await _require_admin(update):
        return
    from services import tournament_watch as tw
    args = list(context.args or [])
    session = get_session()
    try:
        try:
            tour = _resolve_tournament(session, args)
            if not args:
                await _reply(update, _deadline_summary(session, tour) + "\n\n" + _DEADLINE_USAGE)
                return
            token = args[0].lower()
            if token in ("off", "none", "clear", "0"):
                tw.set_round_hours(session, tour, None)
            else:
                hours, relative = tw.parse_hours(token)
                if relative:
                    tw.extend_deadline(session, tour, hours)
                else:
                    tw.set_round_hours(session, tour, hours)
            session.commit()
        except ValueError as exc:
            session.rollback()
            await _reply(update, f"⚠️ {html.escape(str(exc))}")
            return
        await _reply(update, "✅ " + _deadline_summary(session, tour))
    finally:
        session.close()


async def tdeadline_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """The "⏳ +24h" button on a deadline alert."""
    from services import tournament_watch as tw
    query = update.callback_query
    if query is None:
        return
    if not is_admin(query.from_user.id if query.from_user else 0):
        await query.answer(NOT_ADMIN, show_alert=True)
        return
    tid, _, rest = (query.data or "")[len(tw.CB_EXTEND):].partition("_")
    hours, _, suffix = rest.partition("_")
    batch_end, _, stage = suffix.partition("_s")
    session = get_session()
    try:
        tour = session.get(Tournament, int(tid))
        if tour is None:
            await query.answer("That tournament is gone.", show_alert=True)
            return
        try:
            options = {"expected_round": int(batch_end) if batch_end else None}
            if stage:
                options["expected_stage"] = int(stage)
            tw.extend_deadline(session, tour, int(hours or 24), **options)
            session.commit()
        except ValueError as exc:
            session.rollback()
            await query.answer(str(exc)[:200], show_alert=True)
            return
        scope = f"Batch through Round {batch_end}" if batch_end else f"Round {tour.round_tracked}"
        text = (f"⏳ <b>{html.escape(tour.name)}</b> — {scope} "
                f"extended by {int(hours or 24)}h · {tw.deadline_text(tour)}.")
    finally:
        session.close()
    await query.answer("Extended.")
    if query.message is not None:
        await query.message.reply_text(text, parse_mode="HTML")


# ──────────────────────────────────────────────────────────────────────
# /ttiebreak — how teams level on points are separated
# ──────────────────────────────────────────────────────────────────────

async def ttiebreak_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/ttiebreak [h2h | nrr | nrr_wins_h2h] — ordering after points."""
    if not await _require_admin(update):
        return
    from services import standings
    args = list(context.args or [])
    session = get_session()
    try:
        try:
            tour = _resolve_tournament(session, args)
        except ValueError as exc:
            await _reply(update, str(exc))
            return
        if not args:
            cur = tour.tiebreak or "nrr"
            await _reply(update,
                         f"⚖️ <b>{html.escape(tour.name)}</b> — tiebreak: "
                         f"<b>{standings.TIEBREAK_LABEL[cur]}</b>\n\n"
                         "<code>/ttiebreak h2h</code> — head-to-head first\n"
                         "<code>/ttiebreak nrr</code> — wins, then net run rate\n"
                         "<code>/ttiebreak nrr_wins_h2h</code> — NRR, wins, head-to-head, admin priority")
            return
        choice = args[0].lower().replace("-", "")
        choice = {"headtohead": "h2h", "h2h": "h2h", "nrr": "nrr",
                  "netrunrate": "nrr", "wins": "nrr"}.get(choice)
        if args[0].lower() == "nrr_wins_h2h":
            choice = "nrr_wins_h2h"
        if choice is None:
            await _reply(update, "⚠️ Use <code>h2h</code>, <code>nrr</code> or <code>nrr_wins_h2h</code>.")
            return
        tour.tiebreak = choice
        session.commit()
        await _reply(update, f"⚖️ <b>{html.escape(tour.name)}</b> — tiebreak is now "
                             f"<b>{standings.TIEBREAK_LABEL[choice]}</b>. The table "
                             "and playoff seeding follow it.")
    finally:
        session.close()


# ──────────────────────────────────────────────────────────────────────
# /tstadiums and /thome — where the tournament is played
# ──────────────────────────────────────────────────────────────────────

_STADIUMS_USAGE = (
    "🏟️ <b>Tournament stadiums</b> — picked from <b>Stadium Data</b> (admin site → "
    "Conditions → Stadium; add new grounds there)\n\n"
    "<code>/tstadiums</code> — this tournament's grounds\n"
    "<code>/tstadiums all</code> — every stadium in Stadium Data\n"
    "<code>/tstadiums add Wankhede Stadium</code>\n"
    "<code>/tstadiums remove Wankhede Stadium</code>\n"
    "<code>/tstadiums clear</code>\n\n"
    "Home grounds: <code>/thome &lt;team&gt; | &lt;stadium&gt;</code>. A league match "
    "is played at the home team's ground; otherwise at one of the tournament's "
    "grounds (knockouts always at a neutral one from the list)."
)


def _stadium_list_text(session, tour):
    from services import tournament_stadiums as TS
    names = TS.tour_stadiums(tour)
    homes = [(t.name, t.home_stadium) for t in
             session.query(TournamentTeam).filter_by(tournament_id=tour.id)
             .order_by(TournamentTeam.sort_order, TournamentTeam.id).all()]
    lines = [f"🏟️ <b>{html.escape(tour.name)}</b> — stadiums", ""]
    if names:
        lines += [f"• {html.escape(TS.describe(n))}" for n in names]
    else:
        lines.append("<i>No list — matches without a home ground get a random venue.</i>")
    lines += ["", "<b>Home grounds</b>"]
    lines += [f"• {html.escape(name or '—')}: "
              + (html.escape(home) if home else "<i>none</i>") for name, home in homes]
    return "\n".join(lines)


async def tstadiums_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/tstadiums [all | add <name> | remove <name> | clear]."""
    if not await _require_admin(update):
        return
    from services import tournament_stadiums as TS
    args = list(context.args or [])
    session = get_session()
    try:
        try:
            tour = _resolve_tournament(session, args)
            sub = (args[0].lower() if args else "")
            rest = " ".join(args[1:]).strip()
            if sub in ("", "list"):
                await _reply(update, _stadium_list_text(session, tour) + "\n\n"
                             + _STADIUMS_USAGE)
                return
            if sub in ("all", "data"):
                rows = TS.all_rows()
                lines = [f"🏟️ <b>Stadium Data</b> — {len(rows)} grounds", ""]
                lines += [f"• {html.escape(r.get('name'))}"
                          + (f" <i>({html.escape(r.get('city'))})</i>" if r.get("city") else "")
                          for r in rows]
                lines += ["", "Add more on the admin site → Conditions → Stadium."]
                await _reply_long(update, "\n".join(lines))
                return
            if sub == "add":
                if not rest:
                    raise ValueError("Name the stadium: /tstadiums add Eden Gardens")
                canon = TS.add_tour_stadium(tour, rest)
                note = f"➕ Added <b>{html.escape(canon)}</b>."
            elif sub in ("remove", "rm", "del"):
                canon = TS.remove_tour_stadium(tour, rest)
                note = f"➖ Removed <b>{html.escape(canon)}</b>."
            elif sub == "clear":
                TS.set_tour_stadiums(tour, [])
                note = "🧹 Cleared the stadium list."
            else:
                raise ValueError("Use add, remove, clear, all — or nothing to list.")
            session.flush()
            n = TS.assign_venues(session, tour.id, overwrite=(sub != "add"))
            session.commit()
        except ValueError as exc:
            session.rollback()
            await _reply(update, f"⚠️ {html.escape(str(exc))}")
            return
        await _reply(update, f"{note} {n} unplayed fixture venue(s) updated.\n\n"
                     + _stadium_list_text(session, tour))
    finally:
        session.close()


async def thome_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/thome <team> | <stadium> — a team's home ground (admin, or its owner)."""
    from services import tournament_stadiums as TS
    user = update.effective_user
    args = list(context.args or [])
    session = get_session()
    try:
        try:
            tour = _resolve_tournament(session, args)
            text = " ".join(args)
            if "|" not in text:
                await _reply(update, "🏠 <b>Home ground</b>\n\n"
                             "<code>/thome &lt;team&gt; | &lt;stadium&gt;</code> — e.g. "
                             "<code>/thome Mumbai | Wankhede Stadium</code>\n"
                             "<code>/thome Mumbai | none</code> — clear it\n\n"
                             "Stadiums come from Stadium Data — <code>/tstadiums all</code> "
                             "lists them.")
                return
            team_q, stadium_q = (p.strip() for p in text.split("|", 1))
            team = _find_team(session, tour, team_q)
            uid = user.id if user else None
            if not (is_admin(uid) or tournament_service.is_team_member(team, uid)):
                raise ValueError(f"Only an admin or {team.name}'s owner can set its "
                                 "home ground.")
            clear = stadium_q.lower() in ("", "none", "clear", "-")
            canon = TS.set_home_stadium(session, team, None if clear else stadium_q)
            session.commit()
        except ValueError as exc:
            session.rollback()
            await _reply(update, f"⚠️ {html.escape(str(exc))}")
            return
        if canon:
            await _reply(update, f"🏠 <b>{html.escape(team.name)}</b> now play their "
                                 f"home matches at <b>{html.escape(TS.describe(canon))}</b>. "
                                 "Unplayed home fixtures were moved there.")
        else:
            await _reply(update, f"🏠 <b>{html.escape(team.name)}</b> has no home "
                                 "ground now.")
    finally:
        session.close()


# ──────────────────────────────────────────────────────────────────────
# /tprize — prizes paid when the final is decided
# ──────────────────────────────────────────────────────────────────────

_PRIZE_USAGE = (
    "💰 <b>Tournament prizes</b> — paid automatically when the final is decided\n\n"
    "<code>/tprize champion 5000 50</code> — coins, then gems\n"
    "<code>/tprize runnerup 2500 20</code>\n"
    "<code>/tprize orange 1000</code> · <code>/tprize purple 1000</code> · "
    "<code>/tprize mvp 1500 10</code>\n"
    "<code>/tprize champion 0</code> — remove a prize\n\n"
    "All prizes earned by a team, including player awards, follow its owner/co-owner split. "
    "The default is equal shares: 60K Champion + 30K Orange Cap pays 45K each to two owners. "
    "Set custom percentages on Manage before starting; the split locks at tournament start. "
    "For finished tournaments, saving prizes or opening /awardceremony retries unpaid awards. "
    "Prizes already credited are never paid again or increased by later changes. "
    "Winners are listed in /halloffame → 🏆 Tournaments."
)


def _prize_summary(tour):
    from services import tournament_awards as TA
    table = TA.prizes(tour)
    lines = [f"💰 <b>{html.escape(tour.name)}</b> — prizes"]
    for award in TA.AWARDS:
        lines.append(f"{TA.AWARD_LABEL[award]}: "
                     + (TA.prize_text(table.get(award)) or "<i>none</i>"))
    lines.append("\n<i>Team prizes and player awards share the same owner/co-owner split. "
                 "Equal shares by default; custom splits lock before play.</i>")
    if tour.awards_given_at:
        lines.append("\n<i>Honours recorded. Saving prizes or opening /awardceremony retries unpaid awards; "
                     "prizes already credited stay unchanged.</i>")
    return "\n".join(lines)


async def tprize_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/tprize <award> <coins> [gems] — set a prize; bare lists them."""
    if not await _require_admin(update):
        return
    from services import tournament_awards as TA
    args = list(context.args or [])
    session = get_session()
    try:
        try:
            tour = _resolve_tournament(session, args)
            if not args:
                await _reply(update, _prize_summary(tour) + "\n\n" + _PRIZE_USAGE)
                return
            if len(args) < 2:
                raise ValueError("Give an award and an amount: /tprize champion 5000 50")
            try:
                coins = int(args[1].replace(",", ""))
                gems = int(args[2].replace(",", "")) if len(args) > 2 else 0
            except ValueError:
                raise ValueError("Amounts must be whole numbers: /tprize mvp 1500 10")
            TA.set_prize(tour, args[0], coins, gems)
            TA.finalize(session, tour)
            session.commit()
        except ValueError as exc:
            session.rollback()
            await _reply(update, f"⚠️ {html.escape(str(exc))}")
            return
        await _reply(update, "✅ " + _prize_summary(tour))
    finally:
        session.close()


# ──────────────────────────────────────────────────────────────────────
# /tteam — Team of the Tournament (anyone)
# ──────────────────────────────────────────────────────────────────────

async def tteam_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/tteam — the best XI of the running tournament, as cards."""
    import asyncio
    import io
    from services import team_of_tournament as TOT
    args = list(context.args or [])
    session = get_session()
    try:
        try:
            tour = _resolve_tournament(session, args)
        except ValueError as exc:
            await _reply(update, str(exc))
            return
        xi = TOT.pick_xi(session, tour.id)
        text = TOT.render_text(tour, xi)
        photo = await asyncio.to_thread(TOT.render_image, tour, xi) if xi else None
    finally:
        session.close()
    msg = update.effective_message
    if photo and msg is not None:
        await msg.reply_photo(io.BytesIO(photo), caption=text[:1024], parse_mode="HTML")
        if len(text) > 1024:
            await _reply(update, text)
    else:
        await _reply(update, text)


# ──────────────────────────────────────────────────────────────────────
# /tbracket — the playoff bracket as a picture (anyone)
# ──────────────────────────────────────────────────────────────────────

async def tbracket_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/tbracket — the running tournament's playoff bracket image."""
    import asyncio
    import io
    from services import bracket_image
    args = list(context.args or [])
    session = get_session()
    try:
        try:
            tour = _resolve_tournament(session, args)
        except ValueError as exc:
            await _reply(update, str(exc))
            return
        name = tour.name
        png = await asyncio.to_thread(bracket_image.render, session, tour)
    finally:
        session.close()
    msg = update.effective_message
    if not png:
        await _reply(update, f"🏆 <b>{html.escape(name)}</b> — no playoff bracket "
                             "yet. It appears once the league stage is over.")
        return
    if msg is not None:
        await msg.reply_photo(io.BytesIO(png),
                              caption=f"🏆 <b>{html.escape(name)}</b> — playoffs",
                              parse_mode="HTML")


async def awardceremony_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/awardceremony [#id] — present a finished tournament's awards in order."""
    if not await _require_admin(update):
        return
    session = get_session()
    try:
        args = list(context.args or [])
        tid = _pop_tournament_id(args)
        if tid:
            tour = session.get(Tournament, tid)
        else:
            from services import tournament_awards as TA
            finished = session.query(Tournament).filter(Tournament.awards_given_at.isnot(None)).order_by(Tournament.id.desc()).all()
            tours = []
            for candidate in finished:
                awards = TA.ceremony_honours(session, candidate.id)
                if not candidate.awards_announced_at or len(awards) < len(TA.CEREMONY_AWARDS) or any(h.announced_at is None for h in awards):
                    tours.append(candidate)
            if len(tours) > 1:
                await _reply(update, 'Choose a tournament: ' + ', '.join(f'<code>/awardceremony #{t.id}</code> — {html.escape(t.name)}' for t in tours))
                return
            tour = tours[0] if tours else None
        if tour is None:
            await _reply(update, 'No finished tournament is waiting for its ceremony. Use <code>/awardceremony #id</code> to select one.')
            return
        tid = tour.id
    finally:
        session.close()
    try:
        from services.tournament_ceremony import present
        await present(context, tid, update.effective_chat.id)
    except ValueError as exc:
        await _reply(update, html.escape(str(exc)))
    except Exception:
        logger.exception('Award ceremony failed for tournament %s', tid)
        await _reply(update, 'The ceremony paused before the next award. Resume with '
                     f'<code>/awardceremony #{tid}</code>. Awards already sent will be skipped.')


async def tchannels_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/tchannels [#id] [add|remove|clear] [@channel|-100id …]."""
    if not await _require_admin(update):
        return
    from services import tournament_channels as TC
    session = get_session()
    try:
        args = list(context.args or [])
        tour = _resolve_tournament(session, args)
        current = TC.channels(tour)
        action = args.pop(0).lower() if args else 'list'
        if action == 'add':
            if not args: raise ValueError('Give one or more @channel names or -100… channel IDs.')
            TC.set_channels(tour, current + args)
        elif action == 'remove':
            remove = [str(x).lower() for x in args]
            TC.set_channels(tour, [c for c in current if c.lower() not in remove])
        elif action == 'clear':
            TC.set_channels(tour, [])
        elif action != 'list':
            raise ValueError('Use /tchannels [#id] add|remove|clear, or bare /tchannels to list.')
        session.commit()
        selected = TC.channels(tour)
        text = f'📣 <b>{html.escape(tour.name)}</b> — result and ceremony channels\n'
        text += '\n'.join(html.escape(c) for c in selected) if selected else 'No channels configured.'
        text += '\n\n<code>/tchannels add @channel1 -1001234567890</code>\nChannel IDs work for private channels too. Add the bot as an administrator with permission to post in every channel.'
        await _reply(update, text)
    except ValueError as exc:
        session.rollback()
        await _reply(update, html.escape(str(exc)))
    finally:
        session.close()
