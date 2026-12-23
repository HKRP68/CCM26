"""/mtctable, /mtcrank, /mtcstats and /mtchonours: the Test Championship boards.

Names are plain text, so reading a table never pings anybody.
"""

import html
import logging
from datetime import datetime

from telegram import Update
from telegram.ext import ContextTypes

from database import get_session
from models import User
from services import mtc_honours as H, mtc_service as T

logger = logging.getLogger(__name__)

RULE = "━━━━━━━━━━━━━━━"
MEDALS = {1: "🥇", 2: "🥈", 3: "🥉"}


def _name(user):
    if user is None:
        return "Player"
    return html.escape((user.team_name or "").strip() or (user.first_name or "").strip()
                       or user.username or "Player")


def _month(season_key):
    return datetime.strptime(season_key, "%Y-%m").strftime("%B %Y")


async def _reply(update, build):
    """Run ``build(session, me)`` and send what it returns."""
    session = get_session()
    try:
        me = session.query(User).filter(User.telegram_id == update.effective_user.id).first()
        T.roll(session)
        text = build(session, me)
        session.commit()
    except Exception:
        session.rollback()
        logger.exception("test championship board failed")
        text = "⚠️ That board isn't available right now. Try again in a moment."
    finally:
        session.close()
    await update.effective_message.reply_text(text, parse_mode="HTML",
                                              disable_web_page_preview=True)


# ── /mtctable ────────────────────────────────────────────────────────

def _final_line(session, season):
    one, two = (_name(session.get(User, uid)) for uid in (season.leader_id, season.runner_up_id))
    left = max(0, (season.final_deadline - datetime.utcnow()).days)
    when = f"{left} day{'s' if left != 1 else ''} left" if left else "last day"
    return (f"👑 <b>{_month(season.season_key)} Grand Final</b>\n{one} v {two} · {when}\n"
            f"/mtest final · a draw keeps the Mace with {one}")


def render_table(session, me):
    from models import MtcSeason
    key = T.live_key()
    rows = T.table(session, key)
    lines = [f"🏏 <b>CMU TEST CHAMPIONSHIP</b> · {_month(key)}", RULE]
    for season in session.query(MtcSeason).filter(MtcSeason.status == "final"):
        lines += [_final_line(session, season), RULE]
    if not rows:
        lines.append("No Tests yet this month. Open the season with /mtest @user.")
    for rank, r in enumerate(rows[:10], 1):
        mark = MEDALS.get(rank, f"{rank}.") if r["qualified"] else "▫️"
        lines.append(f"{mark} {_name(session.get(User, r['user_id']))} — <b>{r['pct']}%</b>\n"
                     f"     {r['played']} P · {r['won']} W · {r['drawn']} D · {r['lost']} L"
                     + (f" · {r['tied']} T" if r["tied"] else "") + f" · {r['points']} pts")
    mine = next(((i, r) for i, r in enumerate(rows, 1) if me and r["user_id"] == me.id), None)
    if mine and mine[0] > 10:
        lines.append(f"…\n{mine[0]}. You — <b>{mine[1]['pct']}%</b> from {mine[1]['played']}")
    if mine and not mine[1]["qualified"]:
        need = T.MIN_MATCHES - mine[1]["played"]
        lines.append(f"\n▫️ {need} more match{'es' if need != 1 else ''} to qualify.")
    lines += ["", f"<i>Win {T.WIN} · tie {T.TIE} · draw {T.DRAW} · loss {T.LOSS}. Ranked by "
              f"share of points won, from {T.MIN_MATCHES} matches. The top two play the "
              "Grand Final.</i>", "/mtctable champions · past winners"]
    return "\n".join(lines)


def render_champions(session, me=None):
    rows = T.champions(session)
    lines = ["👑 <b>HOLDERS OF THE TEST MACE</b>", RULE]
    if not rows:
        lines.append("Nobody has won it yet. The first champion is crowned after this month.")
    for s in rows:
        how = "won the Grand Final" if s.decided_by == "final" else "kept it as table leader"
        lines.append(f"🏆 <b>{_month(s.season_key)}</b> · "
                     f"{_name(session.get(User, s.champion_id))}\n     {how}")
    return "\n".join(lines)


async def mtctable_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """``/mtctable [champions]``."""
    past = bool(context.args) and context.args[0].lower() in (
        "champions", "champs", "history", "past", "winners")
    await _reply(update, render_champions if past else render_table)


# ── /mtcrank ─────────────────────────────────────────────────────────

def render_rank(session, me):
    key = T.live_key()
    rows = T.leaderboard(session, key)
    lines = [f"🎖️ <b>TEST LADDER</b> · {_month(key)}", RULE]
    if not rows:
        lines.append("No rated Tests yet this month.")
    for rank, row in enumerate(rows, 1):
        div, emoji = T.division_for(row.rating)
        lines.append(f"{MEDALS.get(rank, f'{rank}.')} {_name(session.get(User, row.user_id))} — "
                     f"<b>{row.rating}</b> {emoji} {div}")
    mine = me and T.ladder_row(session, me.id, key)
    if mine:
        div, emoji = T.division_for(mine.rating)
        lines += ["", f"You: {emoji} <b>{div}</b> · {mine.rating} · best {mine.career_peak}"]
        step = T.next_division(mine.rating)
        if step:
            lines.append(f"⬆️ {step[2]} to {step[1]} {step[0]}")
    lines += ["", "<i>" + " · ".join(f"{e} {n} {floor}" if floor else f"{e} {n}"
                                    for floor, n, e in reversed(T.DIVISIONS)) + "</i>",
              "<i>Separate from /rank. The table decides the final: /mtctable</i>"]
    return "\n".join(lines)


async def mtcrank_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """``/mtcrank``: the Test Elo ladder."""
    await _reply(update, render_rank)


# ── /mtcstats ────────────────────────────────────────────────────────

def render_player(session, name):
    p = T.player_career(session, name)
    if p is None:
        return (f"No Test record for <b>{html.escape(name)}</b> yet. Only rated Tests count."
                "\n/mtcstats shows the leaders.")
    lines = [f"📊 <b>{html.escape(p['name'])}</b> · Test career", RULE,
             f"Tests {p['matches']}"]
    if p["innings"]:
        avg = p["average"] if p["average"] is not None else "—"
        lines += ["", f"🏏 <b>{p['runs']} runs</b> · {p['innings']} innings · {p['not_outs']} not out",
                  f"Average {avg} · strike rate {p['strike_rate'] or '—'} · best {p['high']}",
                  f"50s {p['fifties']} · 100s {p['hundreds']}"]
    if p["bowl_balls"]:
        avg = p["bowl_average"] if p["bowl_average"] is not None else "—"
        overs = f"{p['bowl_balls'] // 6}.{p['bowl_balls'] % 6}"
        lines += ["", f"🎳 <b>{p['wickets']} wickets</b> · {overs} overs",
                  f"Average {avg} · economy {p['economy']}",
                  f"Best innings {p['best']} · best match {p['match_best']} · "
                  f"five-fors {p['five_fors']}"]
    return "\n".join(lines)


def render_leaders(session, me=None):
    key = T.live_key()
    lines = ["📊 <b>TEST LEADERS</b>", RULE]
    for title, season in ((_month(key), key), ("All time", None)):
        lines.append(f"<b>{title}</b>")
        for emoji, stat in (("🏏", "runs"), ("🎳", "wickets")):
            top = T.leaders(session, stat, season)
            lines.append(f"{emoji} " + (" · ".join(f"{html.escape(n)} {v}" for n, v in top)
                                        or f"no {stat} yet"))
        lines.append("")
    lines += ["/mtcstats player name · one player's Test career",
              "<i>Test figures are kept apart from T20 career stats.</i>"]
    return "\n".join(lines)


async def mtcstats_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """``/mtcstats [player]``."""
    name = " ".join(context.args or []).strip()[:80]
    await _reply(update, (lambda s, me: render_player(s, name)) if name else render_leaders)


# ── /mtchonours ──────────────────────────────────────────────────────

def render_ground(session, text):
    ground = H.find_ground(session, text)
    if ground is None:
        return (f"No Honours Board at <b>{html.escape(text)}</b> yet.\n"
                "/mtchonours lists the grounds that have one.")
    lines = [f"🏛️ <b>HONOURS BOARD</b> · {html.escape(ground)}", RULE]
    for kind, title in (("bat", "🏏 <b>Batting</b>"), ("bowl", "🎳 <b>Bowling</b>")):
        rows = H.board(session, ground, kind)
        lines.append(title)
        for h in rows:
            lines.append(f"{'🥇' if h.gold else '•'} {html.escape(h.player_name)} "
                         f"<b>{H.figures(h)}</b> v {html.escape(h.opponent or '')}, "
                         f"{h.created_at:%b %Y}")
        if not rows:
            lines.append("Nobody yet")
        lines.append("")
    return "\n".join(lines).rstrip()


def render_grounds(session, me=None):
    from services import fiveday_rules, mtest_rules as R
    by_mark = {}
    for f in (*R.FORMATS.values(), *fiveday_rules.FORMATS.values()):
        names = by_mark.setdefault((f["honour_runs"], f["honour_wickets"]), {})
        names[f["label"].split()[0]] = True
    marks = " · ".join(f"{' and '.join(names)} {runs} runs or {wickets} wickets"
                       for (runs, wickets), names in by_mark.items())
    lines = ["🏛️ <b>TEST HONOURS BOARDS</b>", RULE]
    rows = H.grounds(session)
    lines += [f"• {html.escape(g)} · {n} name{'s' if n != 1 else ''}" for g, n in rows]
    if not rows:
        lines.append("Every board is empty. Be the first name on one.")
    lines += ["", "/mtchonours ground name · open a board", f"<i>In one innings: {marks}. "
              "🥇 marks a true hundred or five-for. Names are never removed.</i>"]
    return "\n".join(lines)


async def mtchonours_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """``/mtchonours [ground]``."""
    ground = " ".join(context.args or []).strip()[:80]
    await _reply(update, (lambda s, me: render_ground(s, ground)) if ground else render_grounds)


# ── hourly job ───────────────────────────────────────────────────────

async def season_job(context):
    """Close finished months, and tell both finalists their final is on."""
    session, notes = get_session(), []
    try:
        T.roll(session)
        for season in T.unannounced_finals(session):
            text = _final_line(session, season)
            for uid in (season.leader_id, season.runner_up_id):
                user = session.get(User, uid)
                if user is not None and user.telegram_id > 0:
                    notes.append((user.telegram_id, text))
        session.commit()
    except Exception:
        session.rollback()
        logger.exception("test championship rollover failed")
        return
    finally:
        session.close()
    for tg_id, text in notes:
        try:
            await context.bot.send_message(tg_id, text, parse_mode="HTML")
        except Exception:
            logger.info("could not message a Test finalist")      # never opened the bot
