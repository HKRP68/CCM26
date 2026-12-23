"""Telegram group-only HitFest. Public views; controls enforce actual Telegram IDs."""
import asyncio
import html
import json
import logging
import time
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, ReplyParameters
from telegram.error import BadRequest, TelegramError
from telegram.ext import CommandHandler, CallbackQueryHandler, PollAnswerHandler, MessageHandler, filters
from services import hitfest_engine as E, hitfest_service as S, rich_message as R
from services import hitfest_modes as M
from services import hitfest_arena as A
from services import hitfest_polls as P
from services import hitfest_drama as D
from services import hitfest_commentary as CM
from services import hitfest_intel as I
from services import hitfest_stats as ST
from services import hitfest_achievements as ACH
from services import hitfest_conditions as COND
from services import hitfest_powercards as PWR
from services import hitfest_highlights as HL
from services import hitfest_admin as ADM
from services import hitfest_card_image as PIC
from services import hitfest_recovery as RECV
from services import button_access as BA
from services.event_rich import photo

logger = logging.getLogger(__name__)
_locks = {}
_recent_group_messages = {}

# Topic 42: the epoch at which THIS bot process started. A per-ball deadline that
# elapsed *before* this marker lapsed while the bot was DOWN (not during live
# play), so the sweeper grants a single fresh shot clock for that verified
# downtime incident rather than auto-playing a timeout miss. The marker doubles as
# the incident id for persistent, per-incident deduplication of the grace (one
# grace per boot, re-granted only on a genuinely new process start).
_BOOT_AT = int(time.time())

# Lifecycle phases the compact scorecard renders between registration and play.
_PRE_PLAY = ("reg_closed", "allocation", "ready_check", "prediction", "batting_order")
_PHASE_HEADLINE = {
    "reg_closed": "Registration closed — preparing the arena…",
    "allocation": "🌟 Allocating superstar batters and elite AI bowlers…",
    "ready_check": "✅ Ready check — battle starts shortly.",
    "prediction": "🔮 Spectator predictions open — closing soon.",
    "batting_order": "📋 Locking the batting order…",
}
_POST_HEADLINE = {
    "round_done": "Round complete…",
    "results": "🏁 FINAL RESULTS",
    "rewarding": "Finalizing rewards…",
    "awards": "🎖 Community awards…",
    "completed": "🏆 FINAL RESULTS",
    "interrupted": "⚠️ Battle interrupted — recovering…",
    "recovery": "⚠️ Recovering battle…",
}
# Standings are meaningful once play has begun and through the async tail.
_STANDINGS_STATUSES = ("active", "round_done", "results", "rewarding", "awards",
                       "completed", "interrupted", "recovery")

# Shown on the 📖 Rules button (Telegram callback alert, ≤200 chars).
RULES_SHORT = ("HitFest rules\n"
               "• Six legal balls, two wickets per round.\n"
               "• Elite 92+ stars bat; an AI bowler attacks.\n"
               "• Pick a shot each ball — most runs wins.\n"
               "• Finish before another CMU game.")


def _busy_text(match):
    """Forward-protection notice: this manager is already in a CMU match."""
    ident = getattr(match, "id", None)
    label = ident if isinstance(ident, str) else (f"match #{ident}" if ident else "a CMU match")
    return ("🔒 You're already in " + label + ".\n"
            "Finish your current match before starting a HitFest battle.")


def lock(chat):
    return _locks.setdefault(chat, asyncio.Lock())


def registered(user):
    from database import get_session
    from models import User
    s = get_session()
    try:
        row = s.query(User).filter_by(telegram_id=user.id).first()
        return E.participant(user.id, row.id, ("@" + user.username) if user.username else user.full_name[:60]) if row else None
    finally:
        s.close()


def _cfg(path, default):
    try:
        from services import community_config_service as C
        return C.get(path, default)
    except Exception:
        return default


def reg_seconds():
    try:
        return max(15, int(_cfg("hitfest.registration_seconds", 90)))
    except (TypeError, ValueError):
        return 90


def max_participants():
    try:
        return max(2, int(_cfg("hitfest.max_participants", E.MAX_PARTICIPANTS)))
    except (TypeError, ValueError):
        return E.MAX_PARTICIPANTS


def afk_misses():
    """Consecutive timeout misses before a manager is treated as AFK (Topic 14)."""
    try:
        return max(1, int(_cfg("hitfest.afk_misses", E.AFK_MISSES)))
    except (TypeError, ValueError):
        return E.AFK_MISSES


def afk_seconds():
    """Short shot clock used to fast-forward an AFK manager's remaining balls,
    one ball at a time — never a whole over on a single miss."""
    try:
        return max(1, int(_cfg("hitfest.afk_seconds", 2)))
    except (TypeError, ValueError):
        return 2


def pin_retain_seconds():
    """How long the result pin is retained after a battle completes before the
    sweeper unpins ONLY the HitFest message (Topic 17; default 5 minutes)."""
    try:
        return max(0, int(_cfg("hitfest.pin_retain_seconds", 300)))
    except (TypeError, ValueError):
        return 300


def post_poll_enabled():
    """Whether the single optional post-battle community rematch poll is sent
    (Topic 18; host/admin-configurable, on by default)."""
    try:
        return bool(_cfg("hitfest.post_poll", True))
    except Exception:
        return True


def event_gifs_enabled():
    """Whether HitFest reuses CMU event GIFs on MAJOR events (Topic 21). Off by
    default and config-gated so it never hijacks admins' normal-match GIF config
    or floods Telegram; the shared sender adds an 8s per-event cooldown."""
    try:
        return bool(_cfg("hitfest.event_gifs", False))
    except Exception:
        return False


def podium_image_enabled():
    """Whether an optional podium image is attached to the final card (Topic 24).
    Off by default; the image is sent AFTER the result is committed and never
    blocks it."""
    try:
        return bool(_cfg("hitfest.podium_image", False))
    except Exception:
        return False


# Major HitFest events that may trigger ONE reused CMU GIF (config-gated). Maps a
# detected event to the shared event_media_service key.
_MAJOR_GIF = {"six_hat_trick": "six", "total_destruction": "six",
              "wicket": "wicket", "champion": "match_won"}


async def _fire_major_gif(context, chat, event_kind):
    """Optionally reuse a CMU GIF for a MAJOR HitFest event. No-op unless enabled
    and an admin configured a clip; silent on any error; cooldown-protected."""
    if not event_gifs_enabled():
        return
    key = _MAJOR_GIF.get(event_kind)
    if not key:
        return
    try:
        from services import event_media_service as EM
        await EM.fire_event_media(context, chat, key)
    except Exception:
        logger.info("HitFest event GIF failed for %s", event_kind, exc_info=True)


# Pin attempts are bounded so a chat where the bot lacks pin permission is not
# retried on every render (the pin failure never blocks gameplay either way).
_PIN_MAX_TRIES = 3

# Topic 19: spectators follow the pinned centre and react with NATIVE Telegram
# reactions. The bot does not process or tally them (zero infra change, no
# gameplay effect, no locks) — this line only invites them.
SPECTATOR_LINE = "👀 Spectators — react: 🔥 On Fire · 🚀 Massive Hit · 🐐 GOAT · 😂 What a Shot · 💀 Destroyed"


def _name_for_tg(s, tg):
    for p in (s.get("players") or []):
        if p.get("tg") == tg:
            return p.get("name", "Manager")
    return "Manager"


def _delivery_deadline(state, now):
    """Per-delivery committed deadline: a longer preparation window for the first
    ball of a manager's over, the shot clock for every subsequent delivery."""
    first = not (state.get("over") or [])
    return now + (E.PREP_SECONDS if first else E.shot_seconds(state))


def cmu_busy(user_db_id):
    """A live CMU match this manager is in (HitFest excluded), or ``None``.

    Global match protection: a manager already in any CMU gameplay mode cannot
    join or create a HitFest battle. Fails open — a lookup error must not block
    HitFest entry.
    """
    if not user_db_id:
        return None
    from database import get_session
    s = get_session()
    try:
        from handlers.match import _active_match_for_user
        return _active_match_for_user(s, user_db_id, include_events=True,
                                      include_hitfest=False)
    except Exception:
        logger.exception("HitFest forward lock lookup failed for %s", user_db_id)
        return None
    finally:
        s.close()


def allowed(chat):
    """Enable HitFest in any Telegram group, independent of Community Arena.

    Telegram group/supergroup IDs are negative. Command registration additionally
    checks the actual chat type; callbacks check the stored battle's chat ID.
    Keep the global emergency switch and reject private-chat IDs.
    """
    import os
    return os.getenv("HITFEST_ENABLED", "0") == "1" and isinstance(chat, int) and chat < 0


def protected(chat):
    from database import get_session
    from handlers.match import ACTIVE_MATCH_STATUSES, _expire_stale_pending_matches
    from models import Match
    from services.community_game_service import active_game_for_chat
    s = get_session()
    try:
        _expire_stale_pending_matches(s)
        return (s.query(Match.id).filter(Match.chat_id == chat,
                                         Match.status.in_(ACTIVE_MATCH_STATUSES)).first() is not None
                or active_game_for_chat(s, chat) is not None)
    finally:
        s.close()


def button(b, label, action, stable=False):
    version = 0 if stable else b["revision"]
    return InlineKeyboardButton(label, callback_data=f'hf:{b["id"]}:{version}:{action}')


def keyboard(b):
    state = b["state"]
    status = b["status"]
    def btn(label, action, stable=False):
        return button(b,label,action,stable)
    if status == "setup":
        ranked = state.get("ranked", False)
        rows = [[btn(decl["menu"], f"fmt_{key}")] for key, decl in M.menu_modes()
                if not ranked or M.ranked_eligible(key)]
        rows.append([btn(("🏆 Ranked ✓" if ranked else "🏆 Ranked"), "ranked"),
                     btn(("🎮 Casual ✓" if not ranked else "🎮 Casual"), "casual")])
        # Topic 34: Casual lets the host pick/cycle the optional condition;
        # Ranked is controlled (chosen at start from the ranked-safe subset).
        if not ranked:
            cond = state.get("condition") or "random"
            clabel = "🎲 Random" if cond == "random" else COND.label(cond)
            rows.append([btn(f"🌦 {clabel}", "cond")])
        rows.append([btn("📖 Rules", "rules"), btn("❌ Cancel", "cancel")])
    elif status == "registration":
        rows = [[btn("⚡ Join Battle","join",True),btn("Leave","leave",True)],
                [btn("▶ Start Battle","start",True)],
                [btn("📖 Rules","rules",True),btn("❌ Cancel","cancel",True)]]
    elif status in ("ready_check", "prediction"):
        # Before the first delivery each manager may reorder their own trio
        # (striker/non-striker/reserve) — a reorder, not a reroll — and mark ready.
        rows = [[btn("🔀 Batting Order","order",True),btn("✅ Ready","ready",True)],
                [btn("📖 Rules","rules",True)]]
    elif status == "active":
        # Shot controls below the body, in two compact rows of four (native
        # inline markup — never embedded in the rich card body).
        rows = [[btn(shot, f"shot{i}") for i, shot in enumerate(E.SHOTS) if i in grp]
                for grp in ((0, 1, 2, 3), (4, 5, 6, 7))]
        if E.double_available(state):
            rows.append([btn("⚡ Double Trouble","double")])
        # Topic 35: Arcade power-card row (only when the ruleset is active for this
        # battle). Shown to all, but only the active batter can activate (the
        # ownership gate rejects everyone else); each card one-shot, within the
        # equal allowance. A card arms for the next ball — it does not play it.
        if state.get("power_cards"):
            cs = E.active(state).get("cards") or {}
            if PWR.remaining(cs) > 0:
                avail = [k for k in PWR.ORDER if k not in (cs.get("used") or [])]
                for i in range(0, len(avail), 2):
                    rows.append([btn(PWR.label(k), f"card_{k}") for k in avail[i:i+2]])
        # No whole-over autoplay: every timeout consumes one of five attempts.
    elif status == "completed" and not state.get("closed"):
        # Final screen (Topic 37): the confirmed keyboard — every button
        # functional, native inline markup outside the text. Rematch opens a fresh
        # lobby (new battle id); Vote Format opens the community format poll.
        rows = [[btn("🔁 Rematch", "rematch", True), btn("🗳️ Vote Format", "vote_format", True)],
                [btn("📊 Records", "records", True), btn("🎬 Replay", "replay", True)],
                [btn("📤 Share", "share", True), btn("❌ Close", "close", True)],
                [btn("📖 Rules", "rules", True)]]
    elif status in ("results", "rewarding", "awards", "completed"):
        # Async reward/award tail, or a closed final card: only a stable Rules
        # alert remains; records/replay/highlights live in the expandables.
        rows = [[btn("📖 Rules", "rules", True)]]
    else:
        return None
    return InlineKeyboardMarkup(rows)


def _clock(secs):
    secs = max(0, int(secs))
    return f'{secs//60:02d}:{secs%60:02d}'


def _ovr(card):
    return int((card or {}).get("rating") or 0)


def _trio_label(p):
    """`Gayle 97 · de Villiers 98 · Devine 96` in the manager's batting order."""
    trio = p.get("trio")
    order = p.get("order") or [0, 1, 2]
    if not trio:
        star = (p.get("superstar") or {}).get("name")
        return f'🌟 {star}' if star else "trio pending"
    names = []
    for pos in order:
        if pos < len(trio):
            c = trio[pos]
            names.append(f'{c["name"]} {_ovr(c)}')
    return " · ".join(names)


def _bowler_label(s, rnd):
    """Real AI bowler name (+ style) prepared for a round, or ``''``."""
    sched = s.get("schedule") or []
    if sched:
        entry = sched[rnd % len(sched)]
        name, style = entry.get("name"), entry.get("style")
        return f'{name} ({style})' if style else (name or "")
    bowlers = s.get("bowlers") or []
    if bowlers:
        c = bowlers[rnd % len(bowlers)]
        return f'{c.get("name")} ({c.get("bowl_style")})'
    return ""


def _shot_hint(s, variation, length):
    """Suitability hint for the upcoming delivery (advisory, never a guarantee)."""
    try:
        from services import hitfest_tactics as T
        style = (E.round_bowler(s) or {}).get("bowl_style")
        return T.hint(variation, length, style)
    except Exception:
        return ""


def _fallback_html(title, lines):
    """Compact, always-valid HTML scoreboard — the last-resort fallback carrying
    the first-screen numbers with escaped names (Topic 15.6)."""
    body = "\n".join(html.escape(line) for line in lines if line)
    return "<b>" + html.escape(title) + "</b>\n" + body


# ── Expandable detail sections (client-side; no public-message callbacks) ─────

def _d_standings(s, status):
    final = status in ("results", "rewarding", "awards", "completed")
    active_tg = (E.active(s)["tg"] if status == "active" and s.get("players") else None)
    rows = [[R.cell(R.bold("#"), header=True), R.cell(R.bold("MANAGER"), header=True),
             R.cell(R.bold("TOTAL"), header=True, align="right"),
             R.cell(R.bold("RDS"), header=True, align="right"),
             R.cell(R.bold("STATUS"), header=True)]]
    overs = int(s.get("overs", 1))
    for rank, p in E.standings(s):
        done = len(p.get("rounds") or [])
        st = ("Forfeited" if p.get("forfeited") else "Finished" if final or done >= overs
              else "Batting" if p["tg"] == active_tg else "Waiting")
        rows.append([R.cell(str(rank)), R.cell(R.mention(p["name"], p["tg"])),
                     R.cell(R.bold(str(E.total(p))), align="right"),
                     R.cell(str(done), align="right"), R.cell(st)])
    label = "Final standings" if final else "Live standings"
    return R.details(R.bold(f"▸ {label}"),
                     [R.table(rows, bordered=True, compact=True)])


def _d_rounds(s, status):
    overs, rnd = int(s.get("overs", 1)), s.get("round", 0)
    active_p = E.active(s) if status == "active" and s.get("players") else None
    hdr = ([R.cell(R.bold("MANAGER"), header=True)]
           + [R.cell(R.bold(f"R{i+1}"), header=True, align="right") for i in range(overs)]
           + [R.cell(R.bold("TOT"), header=True, align="right")])
    rows = [hdr]
    for p in (s.get("players") or []):
        by = {r.get("round", 0): r.get("runs", 0) for r in (p.get("rounds") or [])}
        cells = [R.cell(p["name"])]
        for i in range(overs):
            if i in by:
                cells.append(R.cell(str(by[i]), align="right"))
            elif active_p is not None and p is active_p and i == rnd and s.get("innings"):
                cells.append(R.cell(f'{s["innings"]["runs"]}*', align="right"))
            else:
                cells.append(R.cell("—", align="right"))
        cells.append(R.cell(R.bold(str(E.total(p))), align="right"))
        rows.append(cells)
    return R.details(R.bold("▸ Round-by-round scorecard"),
                     [R.table(rows, bordered=True, compact=True)])


def _d_trio(s):
    inner = []
    for p in (s.get("players") or []):
        bats = E.batter_totals(p)
        if not bats:
            continue
        ovr_by = {c.get("name"): c.get("rating") for c in (p.get("trio") or [])}
        rows = [[R.cell(R.bold("BATTER"), header=True),
                 R.cell(R.bold("R (B)"), header=True, align="right"),
                 R.cell(R.bold("4s"), header=True, align="right"),
                 R.cell(R.bold("6s"), header=True, align="right"),
                 R.cell(R.bold("SR"), header=True, align="right")]]
        for t in bats:
            sr = f'{t["runs"] / t["balls"] * 100:.0f}' if t["balls"] else "—"
            name = t["name"] + ("" if t["out"] else "*")      # * = not out
            if t.get("version") and t["version"] != "Base":
                name += f' · {t["version"]}'
            if ovr_by.get(t["name"]):
                name += f' [{ovr_by[t["name"]]}]'
            rows.append([R.cell(name), R.cell(f'{t["runs"]} ({t["balls"]})', align="right"),
                         R.cell(str(t["fours"]), align="right"),
                         R.cell(str(t["sixes"]), align="right"), R.cell(sr, align="right")])
        inner.append(R.table(rows, bordered=True, compact=True,
                             caption=R.bold(f'{p["name"]} — {E.total(p)}')))
    figs = E.bowling_figures(s)
    if figs:
        brows = [[R.cell(R.bold("AI BOWLER"), header=True),
                  R.cell(R.bold("O"), header=True, align="right"),
                  R.cell(R.bold("R"), header=True, align="right"),
                  R.cell(R.bold("W"), header=True, align="right")]]
        for f in figs:
            brows.append([R.cell(f["name"]), R.cell(A.over_notation(f["balls"]), align="right"),
                          R.cell(str(f["runs"]), align="right"),
                          R.cell(R.bold(str(f["wkts"])), align="right")])
        inner.append(R.table(brows, bordered=True, compact=True, caption=R.bold("AI bowling")))
    if not inner:
        return None
    return R.details(R.bold("▸ Batting trio & bowling figures"), inner)


def _d_intel(s, status):
    lines = []
    if status == "active" and s.get("players"):
        p = E.active(s)
        lines.append(R.paragraph([R.bold(f'{p["name"]}: '), A.lead_line(s, p)]))
        for il in I.intel_lines(s, p, s.get("career")):     # Topic 22 full set
            lines.append(R.paragraph("• " + il))
    name, score = A.overall_leader(s)
    rb_name, rb = A.round_best(s)
    lines.append(R.paragraph(f'Overall leader: {name} {score}'))
    if not A.is_one_over_classic(s):
        lines.append(R.paragraph(f'Round best: {rb_name} {rb}'))
    for p in (s.get("players") or []):
        pbs = [r.get("runs", 0) for r in (p.get("rounds") or [])]
        if status == "active" and p is E.active(s) and s.get("innings"):
            pbs.append(s["innings"]["runs"])
        lines.append(R.paragraph(f'{p["name"]} best round: {max(pbs or [0])}'))
    return R.details(R.bold("▸ Battle intelligence"), lines)


def _d_predictions(s, status):
    lines = []
    pp = s.get("prediction_poll")
    if status == "prediction" and not (pp and (pp.get("closed") or pp.get("skipped"))):
        lines.append(R.paragraph("🔮 Winner-prediction poll is OPEN — cast your vote below!"))
    elif pp and pp.get("closed") and isinstance(pp.get("result"), dict):
        res = pp["result"]
        if res.get("void"):
            lines.append(R.paragraph("🔮 Prediction poll cancelled — battle void."))
        elif res.get("winner_tgs"):
            names = ", ".join(_name_for_tg(s, tg) for tg in res["winner_tgs"])
            tie = " (tie)" if len(res["winner_tgs"]) > 1 else ""
            votes = res.get("top", 0)
            lines.append(R.paragraph(
                f'🔮 Crowd pick{tie}: {names} — {votes} vote{"" if votes == 1 else "s"}'))
        else:
            lines.append(R.paragraph("🔮 Prediction poll closed — no votes cast."))
    elif pp and pp.get("skipped"):
        why = "lobby size" if pp["skipped"] == "lobby_size" else "unavailable"
        lines.append(R.paragraph(f'🔮 Prediction poll skipped ({why}).'))
    else:
        poll = "closed" if s.get("prediction_closed") else "not opened"
        lines.append(R.paragraph(f'Predictions: {poll}'))
    # Evidence-based drama highlights (Topic 20) — provisional until all finish.
    try:
        drama = D.round_achievements(s)
    except Exception:
        drama = []
    for a in drama[-6:]:
        lines.append(R.paragraph("• " + a["label"]))
    if s.get("post_poll") and not s["post_poll"].get("skipped"):
        lines.append(R.paragraph("🔁 Community rematch poll is open below."))
    if s.get("last"):
        lines.append(R.paragraph("Latest: " + s["last"]))
    return R.details(R.bold("▸ Predictions & highlights"), lines)


def _detail_sections(s, status):
    sections = [_d_standings(s, status)]
    if not A.is_one_over_classic(s):
        sections.append(_d_rounds(s, status))
    trio = _d_trio(s)
    if trio is not None:
        sections.append(trio)
    sections.append(_d_intel(s, status))
    sections.append(_d_predictions(s, status))
    return sections


# ── The LIVE BATTLE CENTRE renderer (Topic 15) ───────────────────────────────

def render(b):
    """One canonical broadcast-style card for a battle, lobby through result.

    Returns ``(blocks, fallback)``: native Rich-Message blocks (headings, a
    compact score table, a timeline, state-aware commentary and five client-side
    expandable detail sections) plus a compact, always-valid HTML fallback that
    carries the same first-screen numbers. Presentation only — no state is
    changed and no simulation is run here.
    """
    s, status = b["state"], b["status"]
    now = int(time.time())
    blocks, lines = [], []

    # ── Lobby / terminal states keep the compact branded layout ──
    if status == "setup":
        title = "🔥 CMU HITFEST"
        lines = ["One over. Maximum destruction.", "Choose your battle format.",
                 f'Mode: {"🏆 Ranked" if s.get("ranked") else "🎮 Casual"}']
        blocks = [R.heading(title, 3)] + [R.paragraph(t) for t in lines]
        return blocks, _fallback_html(title, lines)
    if status in ("cancelled", "expired"):
        title = f'🏏 CMU HITFEST #{b["id"]}'
        lines = [s.get("blocked_reason") or "Battle cancelled."] if status == "cancelled" \
            else ["Battle expired."]
        blocks = [R.heading(title, 3)] + [R.paragraph(t) for t in lines]
        return blocks, _fallback_html(title, lines)
    if status == "registration":
        return _render_lobby(b)

    one_over = A.is_one_over_classic(s)
    rs = A.ruleset(s)
    overs = int(s.get("overs", 1))

    # ── Heading: event id · ruleset · overs · round ──
    phase = "FINAL" if status in ("results", "rewarding", "awards", "completed") else "LIVE"
    if one_over:
        title = f'⚡ HITFEST ARENA · {phase} #{b["id"]} · {rs} · {overs} over'
    else:
        title = f'⚡ HITFEST ARENA · {phase} #{b["id"]} · {rs} · {overs} overs · Round {min(overs, s.get("round",0)+1)}/{overs}'
    blocks.append(R.heading(title, 3))
    lines.append(title)
    if not one_over:
        prog = A.round_progress(s)
        blocks.append(R.paragraph([R.italic(prog)]))
        lines.append(prog)
    # Topic 34: the committed battle condition (shared, equal for every manager).
    cond = s.get("condition")
    if cond and COND.is_valid(cond):
        cline = f'{COND.label(cond)} — {COND.blurb(cond)}'
        blocks.append(R.paragraph([R.italic(cline)]))
        lines.append(cline)

    if status in _PRE_PLAY:
        _render_preplay(b, blocks, lines)
    elif status == "active":
        _render_active(b, blocks, lines)
    else:
        _render_result(b, blocks, lines)

    # ── Expandable details (collapsed), kept below a divider ──
    if status in _STANDINGS_STATUSES:
        blocks.append(R.divider())
        for section in _detail_sections(s, status):
            blocks.append(section)

    return blocks, _fallback_html(title, lines)


def _render_lobby(b):
    s = b["state"]
    title = f'🏏 CMU HITFEST #{b["id"]}'
    mode_label = M.get(s.get("format", ""))
    banner = (mode_label["label"] if mode_label else f'{A.ruleset(s)} · {s.get("overs",1)} overs')
    owner_name = next((p["name"] for p in s["players"] if p["tg"] == s.get("owner")), "Host")
    remaining = _clock(b["deadline"] - int(time.time()))
    lines = [banner, f'👑 Host: {owner_name}',
             f'👥 Participants: {len(s["players"])}/{max_participants()}',
             f'⏱ Registration: {remaining} remaining', "JOINED MANAGERS"]
    blocks = [R.heading(f'⚡ HITFEST ARENA · LOBBY #{b["id"]}', 3),
              R.paragraph([R.bold(banner)]),
              R.paragraph(f'👑 Host: {owner_name}   ·   👥 {len(s["players"])}/{max_participants()}'),
              R.paragraph(f'⏱ Registration: {remaining} remaining')]
    roster = []
    for i, p in enumerate(s["players"], 1):
        tag = " — Host" if p["tg"] == s.get("owner") else ""
        roster.append(R.mention(f'{i}. {p["name"]}{tag}', p["tg"]))
        lines.append(f'{i}. {p["name"]}{tag}')
    if roster:
        blocks.append(R.list_block(roster))
    tail = "Six balls · Two wickets · Elite players" + (" · 🏆 Ranked" if s.get("ranked") else "")
    blocks.append(R.paragraph(tail))
    lines.append(tail)
    # Topic 34: the pending condition (Casual shows the pick; Ranked is controlled
    # and chosen at allocation, so the lobby notes that rather than a fixed value).
    if s.get("ranked"):
        cline = "🌦 Condition: controlled (ranked-safe, set at start)"
    else:
        cond = s.get("condition")
        cline = ("🌦 Condition: 🎲 Random" if not cond or cond == "random"
                 else f'🌦 Condition: {COND.label(cond)}')
    blocks.append(R.paragraph(cline))
    lines.append(cline)
    return blocks, _fallback_html(title, lines)


def _render_preplay(b, blocks, lines):
    s, status = b["state"], b["status"]
    headline = _PHASE_HEADLINE.get(status, "Preparing the arena…")
    blocks.append(R.paragraph([R.bold(headline)]))
    lines.append(headline)
    if b["deadline"]:
        secs = max(0, b["deadline"] - int(time.time()))
        if secs:
            blocks.append(R.paragraph(f'Starts in ~{secs}s'))
            lines.append(f'Starts in ~{secs}s')
    opp = _bowler_label(s, 0)
    if opp:
        blocks.append(R.paragraph([R.bold("🎯 Round 1 challenge: "), opp]))
        lines.append(f'🎯 Round 1 challenge: {opp}')
    # Each manager's real 92+ power trio (striker · non-striker · reserve) in
    # their chosen batting order — authorised Ready/Batting-Order controls below.
    rows = [[R.cell(R.bold("MANAGER"), header=True),
             R.cell(R.bold("POWER TRIO (OVR)"), header=True)]]
    for p in s["players"]:
        rows.append([R.cell(R.mention(p["name"], p["tg"])), R.cell(_trio_label(p))])
        lines.append(f'👤 {p["name"]} — {_trio_label(p)}')
    table = R.table(rows, bordered=True, compact=True)
    url = PIC.picture_url(b, "cast") if s["players"] and all(p.get("trio") for p in s["players"]) else None
    if url:
        blocks.insert(1, photo(url))
        table = _folded("📋 Line-up in text", [table])
    blocks.append(table)


def _render_active(b, blocks, lines, *, ping=False):
    s = b["state"]
    p = E.active(s)
    inn = s.get("innings")
    scores = A.round_scores(s).get(p["tg"], dict(prev=0, round=0, total=E.total(p)))
    idx, n = s.get("index", 0) + 1, len(s["players"])
    one_over = A.is_one_over_classic(s)

    # ── NOW BATTING ──
    if inn is not None:
        score_txt = f'{inn["runs"]}/{inn["wkts"]} ({A.over_notation(inn["legal"])})'
    else:   # v1/v2 record fallback
        score_txt = f'{E.total(p)}/{p["wickets"]} ({A.over_notation(p["balls"])})'
    blocks.append(R.paragraph([R.bold("🏏 NOW BATTING: "), (R.mention(R.bold(p["name"]), p["tg"]) if ping else R.bold(p["name"])),
                               f'  ·  Manager {idx}/{n}']))
    lines.append(f'NOW BATTING: {p["name"]} · Manager {idx}/{n}')
    totline = [R.bold(score_txt)]
    if not one_over:
        totline += [f'  ·  {scores["total"]} TOTAL  ·  Previous rounds: {scores["prev"]}']
    blocks.append(R.paragraph(totline))
    lines.append(score_txt + ("" if one_over else
                 f'  ·  {scores["total"]} TOTAL  ·  Previous rounds: {scores["prev"]}'))
    if not one_over:
        rb_name, rb = A.round_best(s)
        ov_name, ov = A.overall_leader(s)
        blocks.append(R.paragraph(f'Round best: {rb_name} {rb}  ·  Overall leader: {ov_name} {ov}'))
        lines.append(f'Round best: {rb_name} {rb}  ·  Overall leader: {ov_name} {ov}')

    # ── THIS OVER timeline + factual headline ──
    strip = A.timeline(s)
    blocks.append(R.paragraph([R.bold("THIS OVER: "), strip]))
    lines.append(f'THIS OVER: {strip}')
    hl = A.headline(s)
    if hl:
        if hl["milestone"]:
            blocks.append(R.pullquote(hl["text"]))
        else:
            blocks.append(R.paragraph([R.bold(hl["text"])]))
        lines.append(hl["text"])

    # ── Drama engine (Topic 20): evidence-based achievements + momentum badge.
    # Announcements only — nothing here changes probabilities. Every manager
    # starts neutral; the badge reads committed deliveries alone.
    over = s.get("over") or []
    ach = D.over_achievements(over)
    if ach:
        txt = "  ·  ".join(a["label"] for a in ach)
        blocks.append(R.paragraph([R.bold(txt)]))
        lines.append(txt)
    mo = D.momentum(over)
    blocks.append(R.paragraph(f'Momentum: {mo["label"]}'))
    lines.append(f'Momentum: {mo["label"]}')

    # ── Commentary flavour (Topic 21): one deterministic, factual, non-abusive
    # line for the last committed delivery (stable per committed seq — no thrash).
    if over:
        last = over[-1]
        o = last.get("outcome")
        kind = {"6": "six", "4": "four", "9": "nine", "wicket": "wicket",
                "dot": "dot", "wide": "extra", "noball": "extra", "lb": "extra"}.get(o, "dot")
        if kind in ("six", "four", "nine") and any(
                a["kind"] in ("on_fire", "six_hat_trick") for a in ach):
            kind = "boundary_streak"
        elif A.free_hit_now(s):
            kind = "free_hit"
        trio = p.get("trio") or []
        bi = last.get("batter")
        scorer = trio[bi]["name"] if (isinstance(bi, int) and 0 <= bi < len(trio)) else p["name"]
        bowler = (E.round_bowler(s) or {}).get("name", "the bowler")
        flavour = CM.line(kind, seq=last.get("seq", len(over)),
                          scorer=scorer, bowler=bowler, manager=p["name"])
        if flavour:
            blocks.append(R.paragraph([R.italic(flavour)]))
            lines.append(flavour)

    # ── Live battle intelligence (Topic 22): the single most-relevant line on the
    # first screen (full set in the Battle-intelligence expandable). Display only.
    intel_line = I.headline_intel(s, p, s.get("career"))
    if intel_line:
        blocks.append(R.paragraph([R.bold("📡 "), intel_line]))
        lines.append(intel_line)
    # Rivalry preview (Topic 28): a compact line when two established rivals are
    # in this battle (snapshot at batting_order; read-only, no gameplay effect).
    rivalry = s.get("rivalry_preview")
    if rivalry:
        blocks.append(R.paragraph(rivalry))
        lines.append(rivalry)

    # ── At the crease (two active batsmen, reserve noted) ──
    if inn is not None:
        trio = p.get("trio") or []
        crows = [[R.cell(R.bold("BATTER"), header=True),
                  R.cell(R.bold("R (B)"), header=True, align="right"),
                  R.cell(R.bold("4s"), header=True, align="right"),
                  R.cell(R.bold("6s"), header=True, align="right")]]

        def crease_row(slot, star):
            e = inn["bat"][slot]
            if e["out"]:
                return None
            nm = trio[e["i"]]["name"] if e["i"] < len(trio) else "—"
            disp = f'{nm}*' if star else nm
            return [R.cell(R.bold(disp) if star else disp),
                    R.cell(f'{e["runs"]} ({e["balls"]})', align="right"),
                    R.cell(str(e["fours"]), align="right"),
                    R.cell(str(e["sixes"]), align="right")]
        srow = crease_row(inn["strike"], True)
        if srow:
            crows.append(srow)
            e = inn["bat"][inn["strike"]]
            nm = trio[e["i"]]["name"] if e["i"] < len(trio) else "—"
            lines.append(f'🔴 {nm}* {e["runs"]}({e["balls"]})')
            if inn["non_strike"] != inn["strike"]:
                nrow = crease_row(inn["non_strike"], False)
                if nrow:
                    crows.append(nrow)
                    e = inn["bat"][inn["non_strike"]]
                    nm = trio[e["i"]]["name"] if e["i"] < len(trio) else "—"
                    lines[-1] += f' · {nm} {e["runs"]}({e["balls"]})'
        blocks.append(R.table(crows, bordered=True, compact=True))
        reserve = None
        waiting = [e for e in inn["bat"]
                   if e["i"] not in (inn["bat"][inn["strike"]]["i"],
                                     inn["bat"][inn["non_strike"]]["i"]) and not e["out"]]
        if waiting and waiting[0]["i"] < len(trio):
            reserve = trio[waiting[0]["i"]]["name"]
        if reserve:
            blocks.append(R.paragraph(f'Next batter: {reserve}'))
            lines.append(f'Next batter: {reserve}')
        blocks.append(R.paragraph(f'Extras {inn["extras"]}'))

    # ── Bowler + next delivery (committed info only) ──
    bowler = _bowler_label(s, s["round"])
    figs = {f["round"]: f for f in E.bowling_figures(s)}.get(s["round"])
    fig_txt = f' · {figs["wkts"]}/{figs["runs"]} ({A.over_notation(figs["balls"])})' if figs else ""
    variation, length = E.next_delivery(s)
    hint = _shot_hint(s, variation, length)
    free = " · 🆓 FREE HIT" if A.free_hit_now(s) else ""
    nextball = f'{variation}' + (f' · {length}' if length else '')
    remaining = (max(0, b["deadline"] - int(time.time())) if b["deadline"] else (E.PREP_SECONDS if not s.get("over") else E.shot_seconds(s)))
    blocks.append(R.paragraph([R.bold("🎯 "), f'{bowler}{fig_txt}']))
    blocks.append(R.paragraph([R.bold("NEXT BALL: "), f'{nextball} · ⏱ {remaining}s{free}']
                              + ([f'  ({hint})'] if hint else [])))
    lines.append(f'🎯 {bowler}{fig_txt}')
    lines.append(f'NEXT BALL: {nextball} · ⏱ {remaining}s{free}' + (f'  ({hint})' if hint else ""))

    # ── Lead intel (round vs overall, distinct) ──
    if not one_over:
        lead = A.lead_line(s, p)
        blocks.append(R.paragraph(lead))
        lines.append(lead)
    left = E.autoplay_left(p)
    notice = f"⏱ AutoPlay remaining: {left}/{E.MAX_AUTOPLAY}"
    if left == 0:
        notice += " · FINAL CHANCE — next timeout forfeits remaining turns"
    elif left <= 2:
        notice += " · Please play manually"
    blocks.append(R.paragraph([R.bold(notice)]))
    lines.append(notice)
    if s.get("double"):
        raw = sum(d["runs"] for d in s["over"])
        dt = f'⚡ Double Trouble: {raw}/10 · projected {raw + E.double_adjustment(raw)}'
        blocks.append(R.paragraph(dt))
        lines.append(dt)
    blocks.append(R.paragraph([R.italic(SPECTATOR_LINE)]))
    lines.append(SPECTATOR_LINE)


def _render_result(b, blocks, lines):
    s, status = b["state"], b["status"]
    final = status == "completed"
    head = _POST_HEADLINE.get(status, "Finalizing rewards…")
    # Podium only once results are in; never announce a winner before then.
    ordered = E.standings(s)
    # The live modes post the cover as a notice of its own, at the chat's end.
    if final and _live_mode(s) == "minimal":
        url = PIC.picture_url(b, "cover")
        if url:
            blocks.insert(0, photo(url))
    if ordered and ordered[0][0] == 1:
        champ, cp = ordered[0]
        if final or status in ("results", "rewarding", "awards"):
            blocks.append(R.pullquote([f'🏆 {cp["name"]} — {E.total(cp)}'],
                                      caption="Champion" if final else "Leading"))
    blocks.append(R.paragraph([R.bold(head)]))
    lines.append(head)
    medals = {1: "🥇", 2: "🥈", 3: "🥉"}
    rewards = s.get("rewards", {}) or {}
    for rank, p in ordered:
        # Show ACTUAL credited CXP only (idempotent ledger values already in
        # state); amounts/caps/eligibility are unchanged — this only displays them.
        credited = rewards.get(str(p["user"]))
        reward = f'  ·  +{credited} CXP' if (final and credited) else ""
        row = f'{medals.get(rank, f"{rank}.")} {p["name"]} — {E.total(p)}/{p["wickets"]} ({A.over_notation(p["balls"])}){reward}'
        if p.get("forfeited"):
            row += " · Forfeited"
        blocks.append(R.paragraph(row))
        lines.append(row)
    # ── MATCH AWARDS (Topic 24): evidence-based, omitted when no basis. ──
    if final or status in ("results", "rewarding", "awards"):
        awards = D.match_awards(s)
        aw_rows = []

        def _award(emoji, label, a):
            if a and a.get("who"):
                aw_rows.append(f'{emoji} {label} — {", ".join(a["who"])} ({a["detail"]})')
        _award("🚀", "Six Machine", awards["six_machine"])
        _award("🔥", "Best Strike Rate", awards["best_strike_rate"])
        _award("🧊", "Clutch Moment", awards["clutch"])
        _award("💥", "Best Over", awards["best_over"])
        if aw_rows:
            blocks.append(R.paragraph([R.bold("🏅 MATCH AWARDS")]))
            lines.append("MATCH AWARDS")
            for a in aw_rows:
                blocks.append(R.paragraph(a))
                lines.append(a)
    if final:
        # Rematch is the post-battle community poll (no fake button) — point to it.
        if s.get("post_poll") and not s["post_poll"].get("skipped"):
            note = "🔁 Vote in the rematch poll below."
            blocks.append(R.paragraph(note))
            lines.append(note)
        blocks.append(R.paragraph([R.italic(SPECTATOR_LINE)]))
        lines.append(SPECTATOR_LINE)


async def _unpin(bot, chat, message_id):
    """Unpin exactly ONE message (ours), never a blanket unpin, so unrelated
    tournament / admin / community pins are untouched. Best-effort."""
    if not message_id:
        return
    try:
        await bot.unpin_chat_message(chat_id=chat, message_id=message_id)
        return True
    except TelegramError as exc:
        if isinstance(exc, BadRequest) and any(x in str(exc).lower() for x in
                ("not pinned", "message to unpin not found", "message_id_invalid")):
            return True
        logger.info("HitFest unpin failed for %s/%s", chat, message_id, exc_info=True)


async def _sync_pins(bot, b):
    """Auto-pin the one canonical battle message and track its id for cleanup
    (Topic 17). Silent pin; a permission/HTTP failure is logged and never blocks
    gameplay; a message reconstructed by ``publish`` is re-pinned (old one
    unpinned). Mutates ``b["state"]`` in place; the caller persists it. Returns
    True when the pin state changed and must be saved."""
    s, mid = b["state"], b["score"]
    if not mid:
        return False
    pin = s.get("pin")
    if b["status"] in E.TERMINAL and not (pin or {}).get("cleanup_at"):
        return False
    if pin is None:
        pin = s["pin"] = dict(msg=mid, pinned=False, retain=pin_retain_seconds(),
                              cleanup_at=None, cleaned=False, tries=0)
    if pin.get("cleaned"):
        return False
    changed = False
    # The canonical message was reconstructed (deleted & re-posted): retire the
    # obsolete pin and pin the new message.
    if pin.get("msg") != mid:
        if pin.get("pinned"):
            await _unpin(bot, b["chat"], pin.get("msg"))
        pin.update(msg=mid, pinned=False, tries=0)
        changed = True
    # Pin once; never re-pin an already-pinned message. Bounded retries so a
    # chat without pin permission is not hammered on every render.
    if not pin.get("pinned") and pin.get("tries", 0) < _PIN_MAX_TRIES:
        pin["tries"] = pin.get("tries", 0) + 1
        changed = True
        try:
            await bot.pin_chat_message(chat_id=b["chat"], message_id=mid,
                                       disable_notification=True)
            pin["pinned"] = True
        except TelegramError:
            logger.info("HitFest pin failed for %s/%s (permission?)",
                        b["chat"], mid, exc_info=True)
    return changed


async def _stop_poll_safe(bot, chat, message_id):
    try:
        return await bot.stop_poll(chat_id=chat, message_id=message_id)
    except TelegramError as exc:
        if isinstance(exc, BadRequest) and any(x in str(exc).lower() for x in
                ("poll has already been closed", "poll is closed", "message to stop not found")):
            from types import SimpleNamespace
            return SimpleNamespace(options=[])
        logger.info("HitFest stop_poll failed for %s/%s", chat, message_id, exc_info=True)
        return None


def _finish_poll(b, poll_state, poll):
    counts = [o.voter_count for o in poll.options]
    poll_state["closed"] = True
    if poll_state is b["state"].get("prediction_poll"):
        poll_state["result"] = (dict(void=True) if b["status"] in ("cancelled", "expired")
                                else P.resolve(poll_state.get("option_tgs", []), counts))
    elif poll_state is b["state"].get("format_poll"):
        top = max(counts, default=0)
        poll_state.update(resolved=True, winner=next(
            (k for k, c in zip(poll_state.get("keys", []), counts) if c == top and top), None))


async def _close_poll(bot, b, mid):
    for key in ("prediction_poll", "post_poll", "format_poll"):
        p = b["state"].get(key)
        if p and p.get("msg") == mid and not p.get("closed"):
            poll = await _stop_poll_safe(bot, b["chat"], mid)
            if poll is None:
                return False
            _finish_poll(b, p, poll)
            return True
    return True


async def _sync_polls(bot, b):
    """Open the winner-prediction poll at the ``prediction`` phase, close it (and
    resolve the crowd pick from aggregate counts) before the first competitive
    delivery, and send the single optional post-battle community poll at
    completion (Topic 18). Aggregate-at-close only — no per-user tracking. Every
    Telegram call is guarded so a poll failure never blocks gameplay. Mutates
    ``b["state"]``; returns True when poll state changed and must be saved."""
    s, status = b["state"], b["status"]
    changed = False
    pred = s.get("prediction_poll")
    if status == "prediction" and pred is None and not s.get("prediction_closed"):
        spec = P.prediction_spec(s, b["id"])
        if not spec:
            s["prediction_poll"] = dict(skipped="lobby_size")
        else:
            try:
                # Non-anonymous so poll_answer updates carry the voter, enabling
                # per-user prediction statistics (Topic 33). The crowd pick is
                # still read from aggregate counts at close; votes are final at
                # close and resolved against the actual champion at completion.
                msg = await bot.send_poll(b["chat"], spec["question"], spec["options"],
                                          is_anonymous=False, allows_multiple_answers=False)
                s["prediction_poll"] = dict(poll_id=msg.poll.id, msg=msg.message_id,
                                            option_tgs=spec["option_tgs"],
                                            closed=False, result=None)
            except TelegramError:
                logger.info("HitFest prediction poll open failed", exc_info=True)
                s["prediction_poll"] = dict(skipped="error")
        changed = True
    elif status != "prediction" and pred and pred.get("poll_id") and not pred.get("closed"):
        changed = await _close_poll(bot, b, pred["msg"])
    # One optional post-battle community rematch poll, at completion.
    if status == "completed" and post_poll_enabled() and s.get("post_poll") is None:
        spec = P.post_battle_spec(s, b["id"])
        try:
            msg = await bot.send_poll(b["chat"], spec["question"], spec["options"],
                                      is_anonymous=True, allows_multiple_answers=False)
            s["post_poll"] = dict(poll_id=msg.poll.id, msg=msg.message_id)
        except TelegramError:
            logger.info("HitFest post-battle poll failed", exc_info=True)
            s["post_poll"] = dict(skipped="error")
        changed = True
    return changed


async def _pin_cleanup(bot, b):
    """Retire the result pin once its retain window has elapsed (Topic 17): unpin
    ONLY the HitFest message, mark it cleaned and clear the cleanup deadline so
    the battle leaves the sweep set. Idempotent; a failure simply retries next
    sweep. ``b`` is a terminal snapshot."""
    s = b["state"]
    pin = s.get("pin")
    if not pin or not pin.get("pinned") or pin.get("cleaned"):
        return
    now = int(time.time())
    if pin.get("cleanup_at") is None or now < pin["cleanup_at"]:
        return
    if not await _unpin(bot, b["chat"], pin.get("msg")):
        return
    pin["pinned"] = False
    pin["cleaned"] = True
    # Persist without bumping the revision (no re-render of the final card).
    S.message_ids(b, deadline=0, state_json=json.dumps(s))


async def _remember_group_message(update, context):
    """Bounded, process-local reply targets; never a DB write per group message."""
    chat, user, msg = update.effective_chat, update.effective_user, update.message
    if chat is None or user is None or msg is None or user.is_bot:
        return
    key = (chat.id, user.id)
    _recent_group_messages.pop(key, None)
    _recent_group_messages[key] = (msg.message_id, time.monotonic())
    if len(_recent_group_messages) > 2048:
        _recent_group_messages.pop(next(iter(_recent_group_messages)), None)


def _turn_reply_id(chat, p):
    recent = _recent_group_messages.get((chat, p["tg"]))
    if recent and time.monotonic() - recent[1] < 3600:
        return recent[0]
    return p.get("join_reply_id")


def _live_mode(state):
    # Pre-2.1 in-flight battles retain the original presentation.
    mode = state.get("message_mode", "minimal")
    return mode if mode in ("live", "compact", "minimal") else "minimal"


def _live_identity(state):
    turn = f'{state.get("round", 0)}:{E.active(state)["tg"]}'
    key = turn if _live_mode(state) == "compact" else f'{turn}:{state.get("delivery_seq", 0)}'
    return turn, key


async def _retire_live_keyboard(bot, chat, mid, centre):
    if mid and mid != centre:
        try:
            await bot.edit_message_reply_markup(chat_id=chat, message_id=mid, reply_markup=None)
        except TelegramError:
            logger.info("HitFest old keyboard retirement failed for %s/%s", chat, mid)
            # Revision and message-id checks still reject the old buttons.


def _broadcast_standings(s, *, limit=None, completed_round=None):
    """Native compact scoreboard; numeric columns stay aligned on phones."""
    header = [R.cell("#", header=True), R.cell("Manager", header=True)]
    if completed_round is not None:
        header.append(R.cell(f"R{completed_round + 1}", header=True, align="right"))
    header.append(R.cell("Total", header=True, align="right"))
    rows = [header]
    ordered = E.standings(s)
    for rank, p in ordered if limit is None else ordered[:limit]:
        row = [R.cell("—" if p.get("forfeited") else str(rank)),
               R.cell(p["name"] + (" · AFK" if p.get("forfeited") else ""))]
        if completed_round is not None:
            record = next((r for r in p.get("rounds", []) if r.get("round") == completed_round), None)
            row.append(R.cell(str(record["runs"]) if record is not None else "—", align="right"))
        row.append(R.cell(R.bold(str(E.total(p))), align="right"))
        rows.append(row)
    return R.table(rows, compact=True, striped=True)


def _folded(title, blocks):
    return R.details(R.bold(title), blocks)


def _broadcast_ball(b, blocks, lines, *, new_turn=False, figures=None):
    """Read-only delivery overlay. No full standings/analysis on every ball.

    ``figures`` takes the blocks a picture already shows, so the card can lead
    with the picture and fold them away. Without it everything goes in ``blocks``.
    """
    figures = blocks if figures is None else figures
    s = b["state"]
    p = E.active(s)
    inn = s.get("innings")
    over = s.get("over") or []
    trio = p.get("trio") or []
    legal = sum(bool(d.get("legal")) for d in over)
    runs = inn["runs"] if inn is not None else sum(d.get("runs", 0) for d in over)
    wickets = inn["wkts"] if inn is not None else sum(d.get("outcome") == "wicket" for d in over)
    rank = next((r for r, q in E.standings(s) if q is p), None)
    if new_turn:
        label = "🔔 YOU'RE UP, "
        blocks.append(R.paragraph([R.bold(label), R.mention(R.bold(p["name"]), p["tg"])]))
    else:
        figures.append(R.paragraph([R.bold("🏏 " + p["name"]), f' · Turn {s["index"] + 1}/{len(s["players"])}']))
        lines.append(f'{p["name"]} · Turn {s["index"] + 1}/{len(s["players"])}')
    score = f'{runs}/{wickets} ({A.over_notation(legal)})'
    position = f'#{rank}' if rank is not None else "—"
    figures.append(R.table(
        [[R.cell("THIS OVER", header=True), R.cell("TOTAL", header=True, align="right"),
          R.cell("POSITION", header=True, align="right")],
         [R.cell(R.bold(score)), R.cell(R.bold(str(E.total(p))), align="right"),
          R.cell(position, align="right")]], compact=True, bordered=True))
    lines.append(f'{score}  ·  {E.total(p)} total  ·  {position}')
    parts = A.timeline_parts(s)
    strip = " · ".join(parts)
    figures.append(R.paragraph([R.bold("BALLS  "), R.code(strip)]))
    lines.append("BALLS  " + strip)

    headline = A.headline(s)
    if headline:
        last = over[-1]
        outcome = last.get("outcome")
        ach = D.over_achievements(over)
        major = outcome in ("wicket", "9") or any(a.get("kind") in ("six_hat_trick", "total_destruction") for a in ach)
        event = headline["text"]
        # One evidence-based headline; no duplicated momentum and commentary sections.
        if major:
            blocks.append(R.pullquote(R.bold(event)))
        else:
            blocks.append(R.paragraph(R.bold(event)))
        lines.append(event)
        if outcome in ("4", "6", "9"):
            bi = last.get("batter")
            scorer = trio[bi]["name"] if isinstance(bi, int) and 0 <= bi < len(trio) else p["name"]
            flavour = CM.line({"4": "four", "6": "six", "9": "nine"}[outcome],
                              seq=last.get("seq", len(over)), scorer=scorer,
                              bowler=(E.round_bowler(s) or {}).get("name", "the bowler"),
                              manager=p["name"])
            if flavour:
                blocks.append(R.paragraph(R.italic(flavour)))
                lines.append(flavour)

    striker = None
    if inn is not None:
        rows = [[R.cell("BATTER", header=True), R.cell("R (B)", header=True, align="right"),
                 R.cell("4s", header=True, align="right"), R.cell("6s", header=True, align="right")]]
        seen = set()
        for slot in (inn["strike"], inn["non_strike"]):
            if slot in seen:
                continue
            seen.add(slot)
            e = inn["bat"][slot]
            if e.get("out"):
                continue
            name = trio[e["i"]]["name"] if e["i"] < len(trio) else "—"
            star = slot == inn["strike"]
            if star:
                striker = name
            display = name + ("*" if star else "")
            if new_turn and e["i"] < len(trio):
                display += f' · {_ovr(trio[e["i"]])}'
            rb = f'{e["runs"]} ({e["balls"]})'
            rows.append([R.cell(R.bold(display) if star else display),
                         R.cell(rb, align="right"), R.cell(str(e["fours"]), align="right"),
                         R.cell(str(e["sixes"]), align="right")])
            lines.append(f'{display} — {rb} · 4s {e["fours"]} / 6s {e["sixes"]}')
        if new_turn:
            for i, e in enumerate(inn["bat"]):
                if i not in seen and not e.get("out") and e["i"] < len(trio):
                    card = trio[e["i"]]
                    reserve = f'{card["name"]} · {_ovr(card)} (reserve)'
                    rows.append([R.cell(R.italic(reserve)), R.cell("—"), R.cell("—"), R.cell("—")])
                    lines.append(reserve)
        if len(rows) > 1:
            figures.append(R.table(rows, compact=True, striped=True))
    elif new_turn:
        trio_line = "Power trio: " + _trio_label(p)
        figures.append(R.paragraph(trio_line))
        lines.append(trio_line)

    others = [q for q in s["players"] if q is not p and not q.get("forfeited")]
    if others:
        best = max(E.total(q) for q in others)
        need = best - E.total(p) + 1
        left = max(0, E.LEGAL_BALLS - legal)
        target = (f'🎯 {need} to lead · {left} legal balls left' if need > 0 else
                  f'👑 Leading by {E.total(p) - best} · {left} legal balls left')
        figures.append(R.paragraph(R.italic(target)))
        lines.append(target)

    variation, length = E.next_delivery(s)
    bowler = E.round_bowler(s) or {}
    name = bowler.get("name") or _bowler_label(s, s["round"]) or "AI bowler"
    matchup = f'{name} → {striker}' if striker else name
    delivery = str(variation) + (f' · {length}' if length else "")
    if A.free_hit_now(s):
        delivery += " · 🆓 FREE HIT"
    blocks.append(R.divider())
    blocks.append(R.paragraph([R.bold("🎯 NEXT BALL  "), R.bold(matchup)]))
    lines.append("NEXT BALL  " + matchup)
    deadline = b.get("deadline") or 0
    seconds = (max(0, deadline - int(time.time())) if deadline else
               (E.PREP_SECONDS if not over else E.shot_seconds(s)))
    # An uncommitted deadline must not be estimated: the engine starts the
    # actual clock only after the latest usable controls are published.
    clock = R.date_time(f'{seconds}s', deadline, "r") if deadline and seconds > 0 else f'{seconds}s'
    blocks.append(R.paragraph([delivery, " · ⏱ ", clock]))
    lines.append(f'{delivery} · ⏱ {seconds}s')
    hint = _shot_hint(s, variation, length)
    if hint:
        blocks.append(R.footer(hint))
        lines.append(hint)
    remaining = E.autoplay_left(p)
    if remaining < E.MAX_AUTOPLAY:
        warning = f'AutoPlay left: {remaining}/{E.MAX_AUTOPLAY}'
        if not remaining:
            warning += " · Next timeout forfeits remaining turns"
        blocks.append(R.footer([R.bold(warning)]))
        lines.append(warning)
    if s.get("double"):
        dt = f'⚡ Double Trouble: {runs}/10 · projected {runs + E.double_adjustment(runs)}'
        blocks.append(R.paragraph(R.bold(dt)))
        lines.append(dt)
    # Optional power-card controls remain in the existing native keyboard.


def _live_card_view(b, new_turn):
    s = b["state"]
    p = E.active(s)
    title = f'⚡ HITFEST · R{s["round"] + 1}/{s["overs"]} · #{b["id"]}'
    url = PIC.picture_url(b, "turn" if new_turn else "live")
    blocks = [photo(url)] if url else [R.heading(title, 4)]
    figures = [] if url else blocks
    lines = []
    if new_turn:
        last = s.get("last_turn") or {}
        if last:
            summary = (f'🏁 OVER COMPLETE — {last["name"]}: {last["runs"]}/{last["wickets"]}'
                       f' ({A.over_notation(last["balls"])}) · {last["total"]} total')
            if last.get("forfeited"):
                summary += " · Forfeited"
            figures.append(R.paragraph(R.bold(summary)))
            lines.append(summary)
            if last.get("timeline"):
                figures.append(R.paragraph(R.code(last["timeline"])))
                lines.append(last["timeline"])
            if last.get("round") is not None and last["round"] != s.get("round"):
                rnd = last["round"]
                leader = next(((r, q) for r, q in E.standings(s) if not q.get("forfeited")), None)
                label = f'🏆 ROUND {rnd + 1} COMPLETE'
                if leader:
                    label += f' · {leader[1]["name"]} {E.total(leader[1])} leads' if leader[0] == 1 else ""
                blocks.append(R.details(R.bold(label), [_broadcast_standings(s, completed_round=rnd)]))
                lines.append(label)
            if not url:
                blocks.append(R.divider())
    _broadcast_ball(b, blocks, lines, new_turn=new_turn, figures=figures)
    if url:
        blocks.append(_folded("📋 Score in text", figures))
    # Standard HTML cannot render real tables; retain every first-screen
    # figure as escaped text and a stable user-ID mention on the new turn.
    formatted = []
    for line in lines:
        safe = html.escape(line)
        if line.startswith("BALLS  "):
            formatted.append("<b>BALLS</b>  <code>" + html.escape(line[7:]) + "</code>")
        elif line.startswith("NEXT BALL  ") or line.startswith("🏁 OVER COMPLETE") or " total  ·  #" in line:
            formatted.append("<b>" + safe + "</b>")
        elif line.startswith(("🎯", "👑", "🏆 ROUND")):
            formatted.append("<i>" + safe + "</i>")
        else:
            formatted.append(safe)
    fallback = "<b>" + html.escape(title) + "</b>\n"
    if new_turn:
        fallback += (f'<b>🔔 YOU\'RE UP, <a href="tg://user?id={int(p["tg"])}">'
                     f'{html.escape(p["name"])}</a>!</b>\n')
    fallback += "\n".join(formatted)
    return blocks, fallback


def _battle_centre_view(b):
    """Pinned overview only in dual-message modes; full details stay collapsed."""
    s = b["state"]
    p = E.active(s)
    title = f'📌 HITFEST #{b["id"]} · BATTLE CENTRE'
    blocks = [R.heading(title, 3)]
    progress = f'{A.ruleset(s)} · Round {s["round"] + 1}/{s["overs"]} · {p["name"]} batting'
    blocks.append(R.paragraph(R.italic(progress)))
    blocks.append(_broadcast_standings(s))
    lines = [progress] + [f'{r}. {q["name"]} — {E.total(q)}' for r, q in E.standings(s)]
    blocks.append(R.divider())
    for section in _detail_sections(s, "active"):
        # Standings already appear above the fold; retain the other details.
        if section.get("summary") == R.bold("▸ Live standings"):
            continue
        blocks.append(section)
    blocks.append(R.footer("Live batting controls are in the latest delivery message."))
    lines.append("Live batting controls are in the latest delivery message.")
    return blocks, _fallback_html(title, lines)


async def _edit_live_card(bot, chat, mid, blocks, fallback, markup):
    try:
        if not await R.edit_rich_message(bot, chat, mid, blocks, reply_markup=markup,
                                         fallback_text=fallback):
            await bot.edit_message_text(fallback, chat_id=chat, message_id=mid,
                                        parse_mode="HTML", reply_markup=markup,
                                        disable_web_page_preview=True)
    except BadRequest as exc:
        if "not modified" not in str(exc).lower():
            raise


async def _publish_live_card(bot, b, markup):
    """One new card per delivery (or turn in compact mode). An intent is
    persisted before sending: after an ambiguous failure/restart, use the
    known pinned message rather than send the same delivery twice."""
    s = b["state"]
    turn, key = _live_identity(s)
    old = s.get("live_card") or {}
    same = old.get("key") == key
    new_turn = old.get("turn") != turn
    chat = b["chat"]
    if same:
        mid = old.get("msg") or b["score"]
        blocks, fallback = render(b) if mid == b["score"] else _live_card_view(b, False)
        try:
            await _edit_live_card(bot, chat, mid, blocks, fallback, markup)
        except BadRequest as exc:
            if not any(x in str(exc).lower() for x in ("not found", "can't be edited", "message_id_invalid")):
                raise
            mid = b["score"]
            blocks, fallback = render(b)
            await _edit_live_card(bot, chat, mid, blocks, fallback, markup)
        s["live_card"] = dict(key=key, turn=turn, msg=mid)
        return mid
    await _retire_live_keyboard(bot, chat, old.get("msg") or b.get("control"), b["score"])
    # Persist the send intent before calling Telegram. A transport failure may
    # still have delivered the card; never blindly repeat the send.
    s["live_card"] = dict(key=key, turn=turn, msg=None)
    if not S.message_ids(b, state_json=json.dumps(s)):
        return None
    blocks, fallback = _live_card_view(b, new_turn)
    reply = _turn_reply_id(chat, E.active(s)) if new_turn else None
    options = {"reply_parameters": ReplyParameters(message_id=reply, allow_sending_without_reply=True)} if reply else {}
    msg = await R.send_rich_message(bot, chat, blocks, fallback, reply_markup=markup,
                                    strict_transport=True, **options)
    mid = msg.message_id
    s["live_card"]["msg"] = mid
    if not S.message_ids(b, state_json=json.dumps(s), control_message=mid):
        return None
    return mid


async def _publish_final_notice(bot, b):
    # The canonical final card is authoritative. One additional result notice
    # brings it back to the bottom of the conversation; no duplicate buttons.
    s = b["state"]
    if s.get("final_notice_attempted"):
        return
    s["final_notice_attempted"] = True
    if not S.message_ids(b, state_json=json.dumps(s)):
        return
    title = f'🏆 HITFEST #{b["id"]} — FINAL RESULTS'
    lines = [f'{r}. {p["name"]} — {E.total(p)}' + (" · Forfeited" if p.get("forfeited") else "")
             for r,p in E.standings(s)]
    last = s.get("last_turn") or {}
    if last:
        lines.insert(0, f'🏁 Final over — {last["name"]}: {last["runs"]}/{last["wickets"]}')
    url = PIC.picture_url(b, "cover")
    figures = [R.paragraph(R.bold(lines[0]))] if last else []
    figures.append(_broadcast_standings(s))
    blocks = [photo(url), _folded("📋 Final table in text", figures)] if url else [R.heading(title, 3), *figures]
    try:
        await R.send_rich_message(bot, b["chat"], blocks, _fallback_html(title, lines),
                                  strict_transport=True)
    except (TelegramError, asyncio.TimeoutError):
        logger.info("HitFest final notice unavailable; canonical result remains", exc_info=True)


async def publish(bot, b):
    # One canonical pinned centre; in dual modes the latest separate live card
    # alone carries the shot keyboard. Setup and final controls stay on centre.
    chat = b["chat"]
    markup = keyboard(b)
    dual = b["status"] == "active" and _live_mode(b["state"]) != "minimal"
    blocks, fallback = _battle_centre_view(b) if dual else render(b)
    centre_markup = None if dual else markup
    mid = b["score"]
    if mid:
        try:
            if not await R.edit_rich_message(bot, chat, mid, blocks,
                                             reply_markup=centre_markup, fallback_text=fallback):
                await bot.edit_message_text(fallback, chat_id=chat, message_id=mid,
                                            parse_mode="HTML", reply_markup=centre_markup,
                                            disable_web_page_preview=True)
        except BadRequest as exc:
            low = str(exc).lower()
            if "not modified" in low:
                pass
            elif "not found" in low or "can't be edited" in low:
                mid = None   # message gone — re-post below
            else:
                raise
    if not mid:
        msg = await R.send_rich_message(bot, chat, blocks, fallback, reply_markup=centre_markup)
        if not S.message_ids(b, score_message=msg.message_id):
            return
        b["score"] = msg.message_id
    # Auto-pin the canonical message and drive the prediction / post-battle polls.
    # Both mutate state and both are fully guarded — a pin or poll failure here
    # must never stop the battle.
    state_dirty = False
    state_dirty |= await _sync_pins(bot, b)
    state_dirty |= await _sync_polls(bot, b)
    values = {"rendered_revision": b["revision"]}
    if dual:
        current = await _publish_live_card(bot, b, markup)
        if current is None:
            return  # optimistic revision lost; never start an unpublished timer
        values["control_message"] = current
        b["control"] = current
    elif b["status"] != "active" and b["state"].get("message_mode"):
        await _retire_live_keyboard(bot, b["chat"], b.get("control"), b["score"])
        values["control_message"] = None
        b["control"] = None
        if b["status"] == "completed" and _live_mode(b["state"]) != "minimal":
            await _publish_final_notice(bot, b)
            state_dirty = True
    pred = b["state"].get("prediction_poll") or {}
    if b["status"] in E.TERMINAL and pred.get("poll_id") and not pred.get("closed"):
        values["rendered_revision"] = -1  # retry even after the slot is released
    if state_dirty:
        values["state_json"] = json.dumps(b["state"])
    if b["status"] == "active":
        # Start the delivery timer only now that usable controls are published,
        # and commit the delivery's identity (battle/round/participant/sequence/
        # revision/deadline/authorized manager) alongside it (Topic 14).
        now = int(time.time())
        deadline = b["deadline"] or _delivery_deadline(b["state"], now)
        b["state"]["delivery"] = E.delivery_ticket(
            b["state"], b["id"], b["revision"], deadline)
        values["deadline"] = deadline
        values["state_json"] = json.dumps(b["state"])
    S.message_ids(b, **values)


async def show(bot,b):
    if b:
        try:
            await publish(bot,b)
        except (TelegramError, asyncio.TimeoutError):
            logger.warning("HitFest display failed; sweeper will retry",exc_info=True)


async def command(update,context):
    chat = update.effective_chat.id
    if not allowed(chat):
        await update.effective_message.reply_text("HitFest is disabled or unavailable in this chat. Use /hitfest in a group when enabled.")
        return
    async with lock(chat):
        b = S.load(chat=chat)
        if b:
            # A battle is already live in this group — reopen/link it, never
            # spawn a second lobby.
            await show(context.bot,b)
            return
        creator = registered(update.effective_user)
        if not creator or protected(chat):
            await update.effective_message.reply_text("Register first, and wait until the current protected game ends.")
            return
        busy = cmu_busy(creator["user"])
        if busy is not None:
            await update.effective_message.reply_text(_busy_text(busy))
            return
        creator["join_reply_id"] = getattr(update.effective_message, "message_id", None)
        b = S.create(chat,update.effective_user.id,creator)
        if b is S.TOURNAMENT_SLOT_BUSY:
            await update.effective_message.reply_text("A HitSix tournament is active in this group. Wait for it to finish, or use /htlive.")
            return
        b = b or S.load(chat=chat)
        if not b:
            await update.effective_message.reply_text("Finish your current match before starting HitFest.")
            return
        await show(context.bot, b)


def _records_text(chat):
    """Compact HitFest records board for the Records button (alert ≤200 chars)."""
    _catch_up(chat)
    top = S.record_leaders(chat)
    if not top:
        return "No completed HitFest battles yet."
    rows = [f'{i}. {t["name"]} — {t["wins"]}W/{t["played"]} (best {t["best"]})'
            for i, t in enumerate(top, 1)]
    return ("🏏 HITFEST RECORDS\n" + "\n".join(rows))[:200]


def _replay_text(b):
    """Highlights recap for the Replay button (alert ≤200 chars)."""
    s = b["state"]
    head = f'🎬 HITFEST #{b["id"]} REPLAY'
    ordered = E.standings(s)
    if ordered and ordered[0][0] == 1:
        champ = ordered[0][1]
        head += f'\n🏆 {champ["name"]} — {E.total(champ)}'
    bits = [a["label"] for a in D.round_achievements(s)[-4:]]
    if s.get("last"):
        bits.append(s["last"])
    body = "\n".join(bits) if bits else "No highlights recorded."
    return (head + "\n" + body)[:200]


def _share_text(b):
    """A compact, forwardable final-result summary for the Share button."""
    s = b["state"]
    medals = {1: "🥇", 2: "🥈", 3: "🥉"}
    rows = [f'{medals.get(r, f"{r}.")} {html.escape(p["name"])} — {E.total(p)}/{p["wickets"]}'
            for r, p in E.standings(s)[:5]]
    return f'<b>🏆 HITFEST #{b["id"]} — FINAL</b>\n' + "\n".join(rows)


async def _open_format_vote(bot, b):
    """Topic 37: open the single community 'what format next?' poll, once. A
    duplicate tap is a no-op (the poll is already open or was skipped). Persisted
    via ``message_ids`` (no revision bump) so a stale final message keeps working.
    """
    s = b["state"]
    if s.get("format_poll"):
        return False
    spec = P.format_vote_spec(b["id"], [(k, d["label"]) for k, d in M.menu_modes()])
    if not spec:
        s["format_poll"] = dict(skipped="too_few")
        S.message_ids(b, state_json=json.dumps(s))
        return False
    try:
        msg = await bot.send_poll(b["chat"], spec["question"], spec["options"],
                                  is_anonymous=True, allows_multiple_answers=False)
        s["format_poll"] = dict(poll_id=msg.poll.id, msg=msg.message_id,
                                keys=spec["option_keys"])
    except TelegramError:
        logger.info("HitFest format vote failed", exc_info=True)
        s["format_poll"] = dict(skipped="error")
    S.message_ids(b, state_json=json.dumps(s))
    return True


async def _resolve_format_vote(bot, b):
    """Close the format poll (if open) and return the winning format key from the
    aggregate counts, else None. Idempotent — resolves at most once."""
    s = b["state"]
    fp = s.get("format_poll")
    if not fp or not fp.get("poll_id"):
        return None
    if fp.get("resolved"):
        return fp.get("winner")
    poll = await _stop_poll_safe(bot, b["chat"], fp.get("msg"))
    if poll is None:
        return None
    _finish_poll(b, fp, poll)
    S.message_ids(b, state_json=json.dumps(s))
    return fp.get("winner")


async def _do_rematch(context, q, b, uid):
    """Topic 37: open ONE fresh rematch lobby (new battle id). No previous
    participant is auto-joined and no match lock is auto-acquired — everyone,
    including the tapper, must explicitly Join. Duplicate lobbies are prevented by
    the one-live-battle-per-group slot; global protection is honoured."""
    chat = b["chat"]
    state = b["state"]
    live = S.load(chat=chat)
    if live:
        if live["state"].get("rematch_of") == b["id"]:
            await q.answer("🔁 Rematch already started below.")
        else:
            await q.answer("Another game is active — finish it first.", show_alert=True)
        return
    if protected(chat):
        await q.answer("Another game is active — finish it first.", show_alert=True)
        return
    # Seed the next format from a resolved community vote, else the same format.
    voted = await _resolve_format_vote(context.bot, b)
    fp = state.get("format_poll") or {}
    if fp.get("poll_id") and not fp.get("resolved"):
        await q.answer("Could not close the format vote. Try again.")
        return
    fmt = voted if (voted and M.is_enabled(voted)) else state.get("format")
    params = M.params(fmt) if fmt else None
    if not params:
        fmt, params = "super_over", M.params("super_over")
    mode, overs = params
    ranked = bool(state.get("ranked")) and M.ranked_eligible(fmt)
    # Carry the condition for Casual only; Ranked re-draws from the controlled
    # ranked-safe subset at the new battle's start.
    condition = None if ranked else state.get("condition")
    newb, err = S.rematch(b, uid, deadline=int(time.time()) + reg_seconds(),
                          format_key=fmt, mode=mode, overs=overs,
                          condition=condition, ranked=ranked)
    if not newb:
        msg = ("Another game is active — finish it first." if err == "busy"
               else "Couldn't start a rematch right now.")
        await q.answer(msg, show_alert=True)
        return
    await show(context.bot, newb)
    await q.answer("🔁 Rematch lobby opened — everyone tap Join!")


async def callback(update,context):
    q = update.callback_query
    try:
        _,bid,revision,action = q.data.split(":")
        bid,revision = int(bid),int(revision)
    except (ValueError,AttributeError):
        await q.answer("Invalid control",show_alert=True)
        return
    chat = update.effective_chat.id
    uid = q.from_user.id
    if not allowed(chat):
        await q.answer("HitFest disabled.",show_alert=True)
        return
    async with lock(chat):
        b = S.load(battle_id=bid)
        # The canonical message carries the buttons; accept a stale control
        # message too so battles mid-flight across a deploy keep working.
        valid = q.message and q.message.message_id in {b["score"], b.get("control")} if b else False
        if not b or b["chat"] != chat or not valid:
            await q.answer("This control is no longer valid.",show_alert=True)
            return
        state,status = b["state"],b["status"]
        if status == "active" and _live_mode(state) != "minimal":
            if not b.get("control") or q.message.message_id != b["control"]:
                await q.answer("Old control. Use the latest delivery message.", show_alert=True)
                return
        if action == "rules":
            await q.answer(RULES_SHORT, show_alert=True)
            return
        # ── Final-screen actions (Topic 24). Public reads (records/replay) and
        # share/close are handled here, before the turn gates, so they work on
        # the deadline-0 completed message. Rematch is the post-battle poll.
        if action == "records":
            await q.answer(_records_text(chat), show_alert=True)
            return
        if action == "replay":
            # Topic 36: open the paginated replay (page 0 = numbered highlights,
            # later pages = the committed ball-by-ball log) as a fresh owner-locked
            # message — re-displayed from stored evidence, never re-simulated.
            blocks, fallback, markup = _replay_view(chat, uid, bid, 0)
            await R.send_rich_message(context.bot, chat, blocks, fallback, reply_markup=markup)
            await q.answer("Replay opened below.")
            return
        if action == "vote_format":
            # Topic 37: open the single community "what format next?" poll. One
            # poll only — a duplicate tap links to the open poll, never opens a
            # second. Spectators may vote; the aggregate seeds the rematch default.
            await _open_format_vote(context.bot, b)
            await q.answer("🗳️ Vote in the format poll below.")
            return
        if action == "rematch":
            await _do_rematch(context, q, b, uid)
            return
        if action == "share":
            if state.get("shared"):
                await q.answer("Already shared above.")
                return
            try:
                await context.bot.send_message(chat, _share_text(b), parse_mode="HTML",
                                               disable_web_page_preview=True)
            except TelegramError:
                logger.info("HitFest share failed", exc_info=True)
                await q.answer("Could not share. Try again.")
                return
            state["shared"] = True
            S.message_ids(b, state_json=json.dumps(state))
            await q.answer("Shared.")
            return
        if action == "close":
            is_admin = False
            try:
                member = await context.bot.get_chat_member(chat, uid)
                is_admin = member.status in ("administrator", "creator")
            except TelegramError:
                pass
            if uid != state.get("owner") and not is_admin:
                await q.answer("🔒 Only the host or an admin can close this.", show_alert=True)
                return
            state["closed"] = True
            pin = state.get("pin")
            if pin and pin.get("pinned") and not pin.get("cleaned"):
                pin["cleanup_at"] = int(time.time())          # retire the pin now
            S.save(b)                                         # hides buttons on re-render
            await _pin_cleanup(context.bot, S.load(battle_id=bid))
            await q.answer("Closed.")
            await show(context.bot, S.load(battle_id=bid))
            return
        if status == "active" and uid != E.active(state)["tg"]:
            await q.answer("🔒 These batting controls belong to "+E.active(state)["name"],show_alert=True)
            return
        if status in ("setup","registration") and action not in ("join","leave") and uid != state["owner"]:
            await q.answer("🔒 Only the battle creator can do this.",show_alert=True)
            return
        if status not in ("registration","ready_check","prediction") and revision != b["revision"]:
            await q.answer("Old control. Use the latest buttons.",show_alert=True)
            return
        now = int(time.time())
        if not b["deadline"] or now >= b["deadline"]:
            await q.answer("This turn or lobby has expired.",show_alert=True)
            return
        _major_gif = None
        if status == "setup" and action.startswith("fmt_"):
            key = action[4:]
            if not M.is_enabled(key) or (state.get("ranked") and not M.ranked_eligible(key)):
                await q.answer("That format isn't available.",show_alert=True)
                return
            if protected(chat):
                await q.answer("Another game is active.",show_alert=True)
                return
            mode, overs = M.params(key)
            state.update(format=key, mode=mode, overs=overs)
            # Open registration for the configured window (admin-editable, 90s default).
            ok=S.save(b,"registration",now+reg_seconds())
        elif status == "setup" and action in ("ranked","casual"):
            # Ranked/Casual is a config flag on the one battle, never a new lobby.
            state["ranked"] = (action == "ranked")
            if state["ranked"]:
                state.pop("shot_seconds", None)
            ok=S.save(b)
        elif status == "setup" and action == "cond":
            # Topic 34: Casual only — cycle the optional battle condition
            # (🎲 Random → the eight). Ranked conditions are controlled at start.
            if state.get("ranked"):
                await q.answer("Ranked conditions are controlled at start.",show_alert=True)
                return
            cycle = ["random"] + list(COND.ORDER)
            cur = state.get("condition") or "random"
            state["condition"] = cycle[(cycle.index(cur)+1)%len(cycle)] if cur in cycle else "random"
            ok=S.save(b)
        elif status in ("ready_check","prediction") and action=="order":
            # Reorder your OWN trio before the first delivery (cycle, not reroll).
            p = next((x for x in state["players"] if x["tg"]==uid), None)
            if not p or not p.get("trio"):
                await q.answer("You're not batting in this battle.",show_alert=True)
                return
            order = p.get("order") or [0,1,2]
            p["order"] = order[1:]+order[:1]
            p["superstar"] = p["trio"][p["order"][0]]
            ok=S.save(b)
        elif status in ("ready_check","prediction") and action=="ready":
            p = next((x for x in state["players"] if x["tg"]==uid), None)
            if not p:
                await q.answer("You're not in this battle.",show_alert=True)
                return
            p["ready_set"]=True
            ok=S.save(b)
        elif status in ("setup","registration") and action=="cancel":
            ok=S.save(b,"cancelled",0)
        elif status=="registration" and action=="join":
            p=registered(q.from_user)
            if not p:
                await q.answer("Register as a CMU manager first.",show_alert=True)
                return
            if any(x["tg"]==uid for x in state["players"]):
                await q.answer("You're already in this battle.",show_alert=True)
                return
            if len(state["players"])>=max_participants():
                await q.answer("This battle is full.",show_alert=True)
                return
            busy = cmu_busy(p["user"])
            if busy is not None:
                await q.answer(_busy_text(busy),show_alert=True)
                return
            p["joined_at"]=now
            state["players"].append(p)
            # Auto-start the moment the lobby fills, if play can run.
            if len(state["players"])>=max_participants() and not protected(chat):
                ok=S.save(b, "reg_closed", now, joining=p["user"])
            else:
                ok=S.save(b, joining=p["user"])
        elif status=="registration" and action=="leave":
            leaving = next((p for p in state["players"] if p["tg"]==uid), None)
            if not leaving:
                await q.answer("You're not in this battle.",show_alert=True)
                return
            state["players"]=[p for p in state["players"] if p["tg"]!=uid]
            if not state["players"]:
                # Host (and everyone) gone — close the lobby, free the slot.
                ok=S.save(b,"cancelled",0)
            else:
                if uid==state.get("owner"):
                    # Host left: hand the lobby to the next participant.
                    state["owner"]=state["players"][0]["tg"]
                ok=S.save(b)
        elif status=="registration" and action=="start":
            if uid != state.get("owner"):
                await q.answer("🔒 Only the host can start the battle.",show_alert=True)
                return
            if len(state["players"])<2 or protected(chat):
                await q.answer("Need two players and no protected game.",show_alert=True)
                return
            ok=S.begin(b,now)
        elif status=="active" and action=="double" and E.double_available(state):
            state["double"]=True
            E.active(state)["double_used"]=True
            ok=S.save(b)
        elif status=="active" and action.startswith("card_"):
            # Topic 35: arm a power card for this manager's NEXT ball (does not
            # play the ball). Ownership/revision/deadline validated above, so only
            # the active batter reaches here and a stale button is rejected — that,
            # plus the one-shot ledger in activate(), prevents duplicate activation.
            if not state.get("power_cards"):
                await q.answer("Power cards aren't enabled here.",show_alert=True)
                return
            key=action[5:]
            cs=E.active(state).setdefault("cards", PWR.new_state())
            if not PWR.activate(cs, key, round_idx=state["round"]):
                await q.answer("Can't activate that card now.",show_alert=True)
                return
            ok=S.save(b)
            await q.answer(f"{PWR.label(key)} armed — {PWR.description(key)}",show_alert=True)
            if ok and S.load(battle_id=bid):
                await show(context.bot, S.load(battle_id=bid))
            return
        elif status=="active" and action in [f"shot{i}" for i in range(len(E.SHOTS))]:
            # Steps 1–3 (ownership, battle+revision, deadline) are validated
            # above. Spectators and admins are rejected by the ownership guard —
            # only the authorised manager reaches here. Resolve + persist exactly
            # this one delivery (steps 4–9); publish commits the next (step 10).
            E.simulate(state,E.SHOTS[int(action[4:])], source="manual")
            # Major-event GIF (Topic 21, config-gated): detect from the over
            # BEFORE advance clears it; fired after the canonical card updates.
            _achs = D.over_achievements(state["over"])
            if any(a["kind"] == "total_destruction" for a in _achs):
                _major_gif = "total_destruction"
            elif any(a["kind"] == "six_hat_trick" for a in _achs):
                _major_gif = "six_hat_trick"
            elif state["over"] and state["over"][-1].get("outcome") == "wicket":
                _major_gif = "wicket"
            # Over complete → next manager. Otherwise reset the clock to 0 so the
            # NEXT delivery gets a fresh per-ball timer stamped at publish — a
            # played ball never leaves a whole-over timer running.
            ok=S.advance(b,now) if E.over_done(state) else S.save(b,"active",0)
        else:
            await q.answer("Control no longer available.",show_alert=True)
            return
        await q.answer("Updated" if ok else "State changed; use latest controls.")
        await show(context.bot,S.load(battle_id=bid))
        if _major_gif:
            await _fire_major_gif(context, chat, _major_gif)


# Phases the sweeper owns while the group still hosts a live battle.
_LIVE = ("setup", "registration", "reg_closed", "allocation", "ready_check",
         "prediction", "batting_order", "active", "round_done",
         "interrupted", "recovery")


def _downtime_grace(b):
    """Topic 42 — verified-downtime detection + per-incident deduplication.

    Returns True when this battle's elapsed deadline lapsed while the bot was
    DOWN — i.e. the deadline predates this process boot (``_BOOT_AT``) — and no
    recovery allowance has yet been applied for this downtime incident. It then
    marks the committed state as graced for the current boot, so the allowance is
    granted exactly ONCE per verified downtime incident (persistent, since the
    caller saves state; re-granted only on a genuinely new process start), never
    once per battle and never twice within one outage. The caller restores the
    fresh timer and persists the state.

    Returns False for an ordinary live-play timeout (a deadline that expired
    AFTER boot — a real AFK miss, which must still be auto-played) and for an
    incident already graced."""
    state = b["state"]
    deadline = b["deadline"]
    if not deadline or deadline >= _BOOT_AT:
        return False                               # expired during live play
    if state.get("recovered_for_boot") == _BOOT_AT:
        return False                               # already graced this incident
    state["recovered_for_boot"] = _BOOT_AT
    return True


def _sweep_one(bid):
    b = S.load(battle_id=bid)
    if not b:
        return None
    now = int(time.time())
    st = b["status"]
    from services.hitfest_migration import is_legacy
    if st in _LIVE and is_legacy(b["state"]):
        # Topic 44 — migration policy. A legacy (pre-2.0, schema v<2) battle still
        # in live play predates the 2.0 engine's structures (single-aggregate
        # batter, three-wicket round) and CANNOT be driven under 2.0 rules without
        # reinterpreting its ruleset — which the contract forbids. So it is safely
        # CANCELLED (never reinterpreted as a two-wicket Super Over), which frees
        # the match slot and schedules pin cleanup. Completed legacy records are
        # terminal (not in _LIVE) and are left untouched. An operator who must
        # instead let such a battle finish pins its own ruleset first (see
        # services/hitfest_migration.py); by default none run under 2.0.
        if S.save(b, "cancelled", 0):
            RECV.record("cancelled_stale", b,
                        f"legacy pre-2.0 ruleset migration (v={b['state'].get('v')}, {st})")
    elif st in _LIVE and not allowed(b["chat"]):
        S.save(b, "cancelled", 0)
    elif st in ("active", "round_done") and not E.active_state_ok(b["state"]):
        # Topic 42: the committed live-play state is structurally incomplete
        # (e.g. a partially-written record discovered on restart). Route it to
        # interrupted — surfaced for admin recovery via the Topic-38 queue —
        # rather than looping on an exception or inventing a result.
        if S.transition(b, "interrupted", 0):
            RECV.record("interrupted", b, f"{st}: incomplete committed state")
    elif st in ("setup", "registration") and now >= b["deadline"]:
        # Registration timed out: auto-start into the lifecycle if it can, else close.
        if st == "registration" and len(b["state"]["players"]) >= 2 and not protected(b["chat"]):
            S.begin(b, now)
        else:
            S.save(b, "cancelled", 0)
    elif st in ("reg_closed", "allocation"):
        if st == "allocation":
            state = b["state"]
            default = E.shot_seconds({"shot_seconds": _cfg("hitfest.shot_seconds", E.SHOT_SECONDS)})
            if state.get("ranked") or "shot_seconds" not in state:
                state["shot_seconds"] = default
            mode = _cfg("hitfest.message_mode", "live")
            state.setdefault("message_mode", mode if mode in ("live", "compact", "minimal") else "live")
        S.next_phase(b, now)                       # instant preparation phases
    elif st == "batting_order":
        if not protected(b["chat"]):               # hold live play off a protected game
            S.next_phase(b, now)
    elif st in ("ready_check", "prediction") and now >= b["deadline"]:
        # Topic 42: if this manager-/spectator-facing window elapsed entirely
        # while the bot was DOWN, restore ONE fresh full window for this incident
        # rather than skipping it — nobody could ready up or predict during the
        # outage. Ordinary elapsed windows just advance.
        if _downtime_grace(b):
            if S.save(b, st, now + E.PHASE_SECONDS[st]):
                RECV.record("boot_grace", b, f"{st}: fresh window (incident {_BOOT_AT})")
        else:
            S.next_phase(b, now)                   # timed holding windows elapsed
    elif st == "active" and b["deadline"] and now >= b["deadline"]:
        state = b["state"]
        # Topic 42: a shot clock that expired before this process booted lapsed
        # during DOWNTIME, not live play — grant ONE fresh full shot timer for
        # this incident (deduplicated by the boot id) and re-stamp it at the next
        # publish (deadline 0 → fresh window once usable controls are restored),
        # so a returning manager keeps control of the delivery and is never
        # charged a timeout miss for server downtime. Resume is from the last
        # committed delivery; nothing already committed is replayed.
        if _downtime_grace(b):
            if S.save(b, "active", 0):
                RECV.record("boot_grace", b, f"active: fresh shot clock (incident {_BOOT_AT})")
        else:
            # A missed delivery during live play: auto-play ONLY this ball
            # (marked auto-played) and continue — never auto-play the rest of the
            # over for one miss.
            p = E.active(state)
            if E.autoplay_left(p) == 0:
                p["forfeited"] = True
                p["forfeit_reason"] = "autoplay_limit"
                S.advance(b, now)
            else:
                E.auto_delivery(state, source="timeout")
                if E.over_done(state):
                    S.advance(b, now)
                else:
                    S.save(b, "active", 0)
    elif st in ("results", "rewarding", "awards"):
        S.next_phase(b, now)                       # async reward/award tail
    elif st == "completed" and b["progression_pending"]:
        S._post_complete(b)
    elif st == "interrupted":
        S.transition(b, "recovery", 0)
    elif st == "recovery":
        # Resume live play if it had already started; otherwise close safely. A
        # fresh per-delivery timer is stamped at publish (deadline 0 → re-stamp).
        if E.active_state_ok(b["state"]):
            if S.transition(b, "active", 0):
                RECV.record("recovered", b, "recovery → active (resumed)")
        else:
            if S.save(b, "cancelled", 0):
                RECV.record("cancelled_stale", b, "recovery → cancelled (invalid or unstarted)")
    return S.load(battle_id=bid)


async def _drain_admin_actions(context, limit=8):
    """Topic 38: the bot sweeper is the EXCLUSIVE executor of queued admin actions.
    Atomically claim each one, perform its battle-state mutation (DB) and its
    Telegram side-effect under the per-chat lock, and record the execution status.
    The website only ever writes queue rows — it never calls Telegram and never
    releases an active lock itself. Transient failures re-queue within the action's
    bounded retry budget; invalidated/refused actions are marked failed."""
    for _ in range(limit):
        action = await asyncio.to_thread(ADM.claim_next)
        if not action:
            return
        try:
            async with lock(action["chat_id"]):
                status, result, fx = await asyncio.to_thread(ADM.apply, action)
                bot = context.bot
                if fx.get("stop_poll"):
                    nb = await asyncio.to_thread(S.load, battle_id=action["battle_id"])
                    if not (nb and await _close_poll(bot, nb, fx["stop_poll"]) and
                            S.message_ids(nb, state_json=json.dumps(nb["state"]), rendered_revision=-1)):
                        status, result = "retry", "poll closure pending"
                if fx.get("unpin"):
                    try:
                        await bot.unpin_chat_message(action["chat_id"], message_id=fx["unpin"])
                    except TelegramError:
                        logger.info("HitFest admin unpin failed", exc_info=True)
                if fx.get("reshow"):
                    nb = await asyncio.to_thread(S.load, battle_id=action["battle_id"])
                    if nb:
                        await show(bot, nb)
            if status == "retry":
                await asyncio.to_thread(ADM.requeue, action["id"], result, action["attempts"])
            else:
                await asyncio.to_thread(ADM.record, action["id"], status, result, action["attempts"])
        except Exception:
            logger.exception("HitFest admin action %s failed", action.get("id"))
            await asyncio.to_thread(ADM.requeue, action["id"], "executor exception", action["attempts"])


async def sweep(context):
    # All database calls run off the Telegram event loop. Keep the per-chat
    # asyncio lock across the transaction and display to serialize callbacks.
    # Topic 38: drain the admin-action queue first (cheap claim query) so queued
    # operations run promptly even while battles are otherwise idle.
    await _drain_admin_actions(context)
    now = time.monotonic()
    if now < context.bot_data.get('hitfest_idle_until', 0):
        return
    due = await asyncio.to_thread(S.due)
    if not due:
        context.bot_data['hitfest_idle_until'] = now + 8
        return
    for bid in due:
        try:
            b = await asyncio.to_thread(S.load, battle_id=bid)
            if not b:
                continue
            async with lock(b["chat"]):
                b = await asyncio.to_thread(_sweep_one, bid)
                if b and b["rendered"] != b["revision"]:
                    await show(context.bot, b)
                # Champion GIF (Topic 21, config-gated): fire ONCE at completion.
                if (b and b["status"] == "completed" and event_gifs_enabled()
                        and not b["state"].get("champ_gif")):
                    await _fire_major_gif(context, b["chat"], "champion")
                    b["state"]["champ_gif"] = True
                    await asyncio.to_thread(S.message_ids, b,
                                            state_json=json.dumps(b["state"]))
                # Retire the result pin once the retain window elapses (Topic 17).
                if b and b["status"] in E.TERMINAL:
                    await _pin_cleanup(context.bot, b)
        except Exception:
            logger.exception("HitFest recovery failed for %s", bid)


async def cancel(update,context):
    chat=update.effective_chat.id
    async with lock(chat):
        b=S.load(chat=chat)
        if not b or b["status"] in E.COMPETITIVE_DONE or b["status"] in ("cancelled","expired"):
            await update.effective_message.reply_text("No cancellable HitFest battle.")
            return
        uid=update.effective_user.id
        member=await context.bot.get_chat_member(chat,uid)
        if uid!=b["state"]["owner"] and member.status not in ("administrator","creator"):
            await update.effective_message.reply_text("Only the creator or a group admin can cancel.")
            return
        S.save(b,"cancelled",0)
        await show(context.bot,S.load(battle_id=b["id"]))


async def hittime(update, context):
    chat = update.effective_chat.id
    msg = update.effective_message
    if not allowed(chat):
        return
    async with lock(chat):
        b = S.load(chat=chat)
        default = E.shot_seconds({"shot_seconds": _cfg("hitfest.shot_seconds", E.SHOT_SECONDS)})
        if not context.args:
            current = E.shot_seconds(b["state"]) if b and "shot_seconds" in b["state"] else default
            await msg.reply_text(f"⏱ HitFest shot clock: {current}s · /hittime 10–60 or /hittime reset")
            return
        if not b or b["status"] not in ("setup", "registration") or b["state"].get("ranked"):
            await msg.reply_text("Timer changes are allowed only before a Casual battle starts.")
            return
        uid = update.effective_user.id
        if uid != b["state"]["owner"]:
            member = await context.bot.get_chat_member(chat, uid)
            if member.status not in ("administrator", "creator"):
                await msg.reply_text("Only the host or an admin can change the timer.")
                return
        try:
            if len(context.args) != 1:
                raise ValueError()
            value = default if context.args[0].lower() == "reset" else int(context.args[0])
            if not 10 <= value <= 60:
                raise ValueError()
        except ValueError:
            await msg.reply_text("Use /hittime 10–60 or /hittime reset.")
            return
        b["state"]["shot_seconds"] = value
        if S.save(b):
            await show(context.bot, S.load(battle_id=b["id"]))
            await msg.reply_text(f"✅ HitFest shot clock set to {value}s.")
        else:
            await msg.reply_text("Lobby changed; try again.")


async def rules(update,context):
    await update.effective_message.reply_text("HitFest: 1/2/3/5 overs, one manager at a time, a preparation timer then 40s per delivery (Casual configurable; five automatic attempts maximum), two wickets per round, six legal balls. Highest credited runs wins. Real 92+ OVR cricketers with minimal rating advantage; tactical Super Over V4 mechanics with a high (≈70%) attacking-shot boundary reference. Street: nine-run hits, one Double Trouble (10+ doubles, below 10 halves), Swing Ball in round 2 for 3/5 overs, Powerplay in round 1 for 5 overs. Top three CXP subject to caps and at least half the legal balls played manually.")


# ── Records / career / rivalry screens (Topics 26–28) ────────────────────────
# Read-only, owner-navigated screens served from the INDEXED manager-stat table
# (never a history() scan). Ownership rides in the callback data via the shared
# button_access owner tag ("hfr:u<tg>:…"), so only the command requester can
# navigate — enforced by button_access before the handler and re-checked here.
# Records belong to the stable internal manager id; unsupported figures show an
# honest "not yet tracked" state rather than being fabricated.

_esc = html.escape
_METRIC_LIST = ST.PRIMARY_METRICS + ST.MORE_METRICS          # stable index order
_WIN = [("a", "all", "All-time"), ("t", "today", "Today"), ("w", "week", "This week"),
        ("m", "month", "This month"), ("s", "season", "This season"),
        ("p", "prev_season", "Last season")]
_MODEF = [("_", None, "All modes"), ("c", "classic", "Classic"), ("s", "street", "Street")]
_RANKF = [("_", None, "Ranked + Casual"), ("r", 1, "Ranked"), ("c", 0, "Casual")]
_PAGE = 5
# Expandable career sections (Topic 27) → (code, label).
_SECTIONS = [("o", "Overview"), ("b", "Batting"), ("f", "Formats"), ("t", "Shots"),
             ("p", "Pace vs Spin"), ("r", "Rivalries"), ("a", "Achievements"),
             ("h", "History"), ("k", "Ranked")]


def _cycle(seq, code):
    codes = [c for c, *_ in seq]
    return codes[(codes.index(code) + 1) % len(codes)] if code in codes else codes[0]


def _look(seq, code, idx):
    for row in seq:
        if row[0] == code:
            return row[idx]
    return seq[0][idx]


def _flags_decode(flags):
    flags = (flags or "a__x") + "a__x"
    return flags[0], flags[1], flags[2], flags[3]


def _flags_filters(flags):
    w, mo, rk, mn = _flags_decode(flags)
    return dict(window=_look(_WIN, w, 1), mode=_look(_MODEF, mo, 1),
                ranked=_look(_RANKF, rk, 1), manual_only=(mn == "m"))


def _scope_line(flags):
    w, mo, rk, mn = _flags_decode(flags)
    bits = [_look(_WIN, w, 2), _look(_MODEF, mo, 2), _look(_RANKF, rk, 2)]
    if mn == "m":
        bits.append("Manual only")
    return " · ".join(b for b in bits if b)


def _fmt_value(metric, value):
    spec = ST.METRICS.get(metric, {})
    if spec.get("agg") in ("rate", "avg_ratio"):
        return (f'{value:.1f}%' if spec.get("pct") else f'{value:.1f}')
    return f'{int(value):,}'


def _hfr(owner_tg, *parts):
    return BA.tag_owner("hfr:", owner_tg) + ":" + ":".join(str(p) for p in parts)


def _two_line(blocks, lines, text, *, head=None):
    if head:
        blocks.append(R.heading(text, head))
    else:
        blocks.append(R.paragraph(text))
    lines.append(text)


# ── Records Centre (Topic 26) ────────────────────────────────────────────────

def _records_view(chat, owner_tg, metric_idx, flags, offset):
    metric_idx = max(0, min(metric_idx, len(_METRIC_LIST) - 1))
    metric = _METRIC_LIST[metric_idx]
    rows, has_more = S.leaderboard(metric, chat=chat, limit=_PAGE, offset=offset,
                                   **_flags_filters(flags))
    label = ST.metric_label(metric)
    scope = _scope_line(flags)
    blocks, lines = [], []
    _two_line(blocks, lines, "🔥 HITFEST RECORDS", head=3)
    _two_line(blocks, lines, _esc(scope))
    _two_line(blocks, lines, _esc(label.upper()), head=4)
    if rows:
        titles = S.equipped_titles(chat, [r["manager_id"] for r in rows])
        for i, r in enumerate(rows, offset + 1):
            t = titles.get(r["manager_id"])
            suffix = f'  🎖 {t}' if t else ""
            _two_line(blocks, lines, _esc(
                f'{i}. {r["name"]} — {_fmt_value(metric, r["value"])}{suffix}'))
    else:
        _two_line(blocks, lines, "No qualifying managers yet.")

    def mb(idx):
        tick = " ✓" if idx == metric_idx else ""
        return InlineKeyboardButton(ST.metric_label(_METRIC_LIST[idx]) + tick,
                                    callback_data=_hfr(owner_tg, "r", idx, flags, 0))
    kb = [[mb(0), mb(1), mb(2)], [mb(3), mb(4), mb(5)],
          [InlineKeyboardButton("📑 More Records", callback_data=_hfr(owner_tg, "m", metric_idx, flags, 0))]]
    nav = []
    if offset > 0:
        nav.append(InlineKeyboardButton("‹ Prev",
                   callback_data=_hfr(owner_tg, "r", metric_idx, flags, max(0, offset - _PAGE))))
    nav.append(InlineKeyboardButton("⚙ Filters", callback_data=_hfr(owner_tg, "f", metric_idx, flags, offset)))
    if has_more:
        nav.append(InlineKeyboardButton("Next ›", callback_data=_hfr(owner_tg, "r", metric_idx, flags, offset + _PAGE)))
    kb.append(nav)
    return blocks, "\n".join(lines), InlineKeyboardMarkup(kb)


def _more_records_view(chat, owner_tg, metric_idx, flags):
    blocks = [R.heading("📑 MORE RECORDS", 3), R.paragraph("Choose a record to rank by.")]
    kb, buf = [], []
    for i in range(len(ST.PRIMARY_METRICS), len(_METRIC_LIST)):
        buf.append(InlineKeyboardButton(ST.metric_label(_METRIC_LIST[i]),
                   callback_data=_hfr(owner_tg, "r", i, flags, 0)))
        if len(buf) == 2:
            kb.append(buf); buf = []
    if buf:
        kb.append(buf)
    kb.append([InlineKeyboardButton("‹ Back", callback_data=_hfr(owner_tg, "r", metric_idx, flags, 0))])
    return blocks, "📑 MORE RECORDS", InlineKeyboardMarkup(kb)


def _filters_view(chat, owner_tg, metric_idx, flags, offset):
    w, mo, rk, mn = _flags_decode(flags)
    blocks = [R.heading("⚙ RECORD FILTERS", 3),
              R.paragraph("Tap to change a filter; it re-ranks immediately.")]
    kb = [
        [InlineKeyboardButton("⏱ " + _look(_WIN, w, 2) + " ›",
         callback_data=_hfr(owner_tg, "r", metric_idx, _cycle(_WIN, w) + mo + rk + mn, 0))],
        [InlineKeyboardButton("🏟 " + _look(_MODEF, mo, 2) + " ›",
         callback_data=_hfr(owner_tg, "r", metric_idx, w + _cycle(_MODEF, mo) + rk + mn, 0))],
        [InlineKeyboardButton("🏆 " + _look(_RANKF, rk, 2) + " ›",
         callback_data=_hfr(owner_tg, "r", metric_idx, w + mo + _cycle(_RANKF, rk) + mn, 0))],
        [InlineKeyboardButton("🖐 Manual only: " + ("ON" if mn == "m" else "OFF"),
         callback_data=_hfr(owner_tg, "r", metric_idx, w + mo + rk + ("x" if mn == "m" else "m"), 0))],
        [InlineKeyboardButton("‹ Back to records",
         callback_data=_hfr(owner_tg, "r", metric_idx, flags, offset))],
    ]
    return blocks, "⚙ RECORD FILTERS", InlineKeyboardMarkup(kb)


async def records(update, context):
    chat = update.effective_chat.id
    if not allowed(chat):
        return
    _catch_up(chat)
    blocks, fallback, markup = _records_view(chat, update.effective_user.id, 0, "a__x", 0)
    await R.send_rich_message(context.bot, chat, blocks, fallback, reply_markup=markup)


def _catch_up(chat):
    """One-time lazy backfill of completed battles missing from the fact table;
    cheap no-op once caught up. Never blocks the command."""
    try:
        S.backfill(chat)
    except Exception:
        logger.exception("HitFest stat backfill failed for chat %s", chat)


# ── Manager resolution (stable internal id) ──────────────────────────────────

def _lookup_user(telegram_id=None, username=None):
    """Resolve a (manager_id=User.id, tg_id, label) from a Telegram id or an
    @username, safely. Returns None when unknown."""
    from database import get_session
    from models import User
    s = get_session()
    try:
        row = None
        if telegram_id is not None:
            row = s.query(User).filter_by(telegram_id=telegram_id).first()
        elif username:
            u = username.lstrip("@").strip()
            if u:
                from sqlalchemy import func as _f
                row = s.query(User).filter(_f.lower(User.username) == u.lower()).first()
        if not row:
            return None
        label = ("@" + row.username) if row.username else (row.first_name or f"Manager {row.id}")
        return row.id, row.telegram_id, label
    finally:
        s.close()


def _resolve_manager(update):
    """Who the /hitstats or /hitvs target is: an @username arg, a replied-to user,
    or the requester themselves. Returns (manager_id, tg_id, label) or None."""
    msg = update.effective_message
    args = (msg.text or "").split()[1:] if msg and msg.text else []
    reply = getattr(msg, "reply_to_message", None)
    if args and args[0].startswith("@"):
        return _lookup_user(username=args[0])
    if reply and getattr(reply, "from_user", None):
        return _lookup_user(telegram_id=reply.from_user.id)
    return _lookup_user(telegram_id=update.effective_user.id)


# ── Career profile (Topic 27) ────────────────────────────────────────────────

def _medal_emoji(rank):
    return {1: "🥇", 2: "🥈", 3: "🥉"}.get(rank, (f"{rank}th" if rank else "—"))


def _rate(num, den):
    return f'{(num / den):.1f}' if den else "—"


def _title(card):
    if card["played"] >= 50 and card["win_rate"] >= 30:
        return "LEGEND · Boundary Emperor"
    if card["played"] >= 20:
        return "VETERAN"
    if card["played"] >= 5:
        return "CHALLENGER"
    return "ROOKIE"


def _profile_sections_kb(owner_tg, mid, active):
    kb, buf = [], []
    for code, lbl in _SECTIONS:
        mark = "• " if code == active else ""
        buf.append(InlineKeyboardButton(mark + lbl, callback_data=_hfr(owner_tg, "p", mid, code)))
        if len(buf) == 3:
            kb.append(buf); buf = []
    if buf:
        kb.append(buf)
    return InlineKeyboardMarkup(kb)


def _profile_view(chat, owner_tg, mid, section):
    card = S.career(mid, chat)
    if not card:
        blocks = [R.heading("👑 HITFEST CAREER", 3),
                  R.paragraph("No HitFest record for that manager yet.")]
        return blocks, "👑 HITFEST CAREER\nNo HitFest record for that manager yet.", \
            InlineKeyboardMarkup([])
    blocks, lines = [], []
    _two_line(blocks, lines, "👑 HITFEST CAREER", head=3)
    _two_line(blocks, lines, _esc(card["name"]), head=4)
    equipped = S.get_equipped_title(mid, chat)
    _two_line(blocks, lines, _esc((f'🎖 {equipped}  ·  ' if equipped else "") + _title(card)))
    detail = _profile_detail(chat, mid, section, card)
    for row in detail:
        _two_line(blocks, lines, row if row.startswith("<") else _esc(row))
    return blocks, "\n".join(lines), _profile_sections_kb(owner_tg, mid, section)


def _profile_detail(chat, mid, section, card):
    """Lines for one expandable section. Everything is read from stored evidence;
    unsupported competitive records are shown as an honest 'not yet tracked'."""
    if section == "o":
        form = " ".join(_medal_emoji(r["rank"]) for r in card["recent"]) or "—"
        return [f'Battles: {card["played"]}', f'Wins: {card["wins"]}  ·  Win rate: {card["win_rate"]}%',
                f'Podiums: {card["podiums"]} ({card["podium_rate"]}%)',
                f'Career runs: {card["credited_runs"]:,}',
                f'Sixes: {card["sixes"]:,}  ·  Fours: {card["fours"]:,}  ·  Nines: {card["nines"]:,}',
                f'Best over: {card["best_over"]}  ·  CXP earned: {card["cxp"]:,}',
                f'RECENT FORM: {form}']
    if section == "b":
        sr = card["strike_rate"]
        avg = card["average"]
        raw = card["raw_runs"]
        return [f'Raw batting runs: {raw:,}' if raw is not None else "Raw batting runs: —",
                f'Credited runs: {card["credited_runs"]:,}',
                f'Balls faced: {card["balls_faced"]:,}  (wides excluded)',
                f'Strike rate: {sr if sr is not None else "—"}'
                + (f'  ({card["rate_balls"]} recorded balls)' if card["rate_balls"] else ""),
                f'Average: {avg if avg is not None else "—"}'
                + ("  ·  not out" if card["not_out_career"] else ""),
                f'Boundaries: {card["boundaries"]:,}  ·  Best over: {card["best_over"]}',
                f'36-run overs: {card["over36"]}  ·  Six-six overs: {card["six_sixes_overs"]}',
                f'Longest six streak: {card["longest_six_streak"]}  ·  '
                f'boundary streak: {card["longest_boundary_streak"]}']
    if section == "f":
        fb = S.format_breakdown(mid, chat)
        if not fb:
            return ["No format data yet."]
        lbl = {k: M.get(k)["label"] if M.get(k) else k for k in {r["format"] for r in fb}}
        return [f'{lbl.get(r["format"], r["format"])}: {r["played"]} played · '
                f'{r["wins"]} wins · {r["runs"]:,} runs' for r in fb]
    if section in ("t", "p"):
        states = [b["state"] for b in (S.load(battle_id=bid) for bid in
                  S.manager_battle_ids(mid, chat, limit=50)) if b]
        sp = ST.tactical_splits(states, mid)
        if section == "t":
            if not sp["shots"]:
                return ["No shot data yet."]
            rows = sorted(sp["shots"].items(), key=lambda kv: -kv[1]["runs"])
            return [f'{name}: {v["runs"]} runs off {v["balls"]} balls · '
                    f'{v["boundaries"]} boundaries · {v["outs"]} out' for name, v in rows[:8]]
        pace, spin = sp["pace"], sp["spin"]
        man, auto = sp["manual"], sp["auto"]
        return [f'vs Pace: {pace["runs"]} runs / {pace["balls"]} balls (SR {_rate(pace["runs"]*100, pace["balls"])})',
                f'vs Spin: {spin["runs"]} runs / {spin["balls"]} balls (SR {_rate(spin["runs"]*100, spin["balls"])})',
                f'Manual: {man["runs"]} runs / {man["balls"]} balls',
                f'Auto-play: {auto["runs"]} runs / {auto["balls"]} balls']
    if section == "r":
        rivals = S.top_rivals(mid, chat, limit=6)
        if not rivals:
            return ["No rivalries yet — play some shared battles."]
        return [f'{rv["name"]}: {rv["shared"]} shared · finished above {rv["above"]}, '
                f'level {rv["level"]}, below {rv["below"]}' for rv in rivals]
    if section == "a":
        unlocked = S.unlocked_achievements(mid)
        bits = [f'Titles unlocked: {len(unlocked)}/{len(ACH.ACHIEVEMENTS)}']
        if unlocked:
            for key in ACH.ORDER:
                if key in unlocked:
                    bits.append(f'{ACH.label(key)} — “{ACH.title(key)}”')
        else:
            bits.append("No titles yet — see /hittitles for goals.")
        bits += [f'🥇 {card["golds"]}  🥈 {card["silvers"]}  🥉 {card["bronzes"]}',
                 '(Equip a title with /hittitles — cosmetic only.)']
        return bits
    if section == "h":
        ids = S.manager_battle_ids(mid, chat, limit=10)
        if not ids:
            return ["No battles yet."]
        out = []
        for r in S._battle_rows(chat, ids):
            if r["manager_id"] != mid:
                continue
            out.append((r["completed_at"], f'{_medal_emoji(r["rank"])} #{r["battle_id"]} — '
                        f'{r["credited_runs"]} runs'))
        out.sort(key=lambda x: -x[0])
        return [t for _, t in out[:10]] or ["No battles yet."]
    if section == "k":
        profile = S.ranked_profile(mid, chat)
        if not profile:
            return ["Unrated — complete an eligible Ranked battle."]
        return [f'{profile["division"]} · {profile["rp"]} RP',
                f'Ladder rank: #{profile["rank"]} of {profile["total"]}',
                f'Ranked battles: {profile["ranked_battles"]} · Peak: {profile["peak_rp"]} RP']
    return ["—"]


async def profile(update, context):
    chat = update.effective_chat.id
    if not allowed(chat):
        return
    _catch_up(chat)
    tgt = _resolve_manager(update)
    if not tgt:
        await update.effective_message.reply_text("No HitFest record for that manager yet.")
        return
    mid, _tg, _label = tgt
    blocks, fallback, markup = _profile_view(chat, update.effective_user.id, mid, "o")
    await R.send_rich_message(context.bot, chat, blocks, fallback, reply_markup=markup)


# ── Rivalry (Topic 28) ───────────────────────────────────────────────────────

def _rivalry_view(chat, owner_tg, a_id, b_id):
    h = S.head_to_head(a_id, b_id, chat)
    an = h.get("a_name") or f"Manager {a_id}"
    bn = h.get("b_name") or f"Manager {b_id}"
    blocks, lines = [], []
    _two_line(blocks, lines, "⚔️ HITFEST RIVALRY", head=3)
    _two_line(blocks, lines, _esc(f'{an}  vs  {bn}'), head=4)
    if not h.get("shared"):
        _two_line(blocks, lines, "No shared battles yet.")
        return blocks, "\n".join(lines), InlineKeyboardMarkup([])
    form = " ".join({"a": "🔵", "b": "🔴", "=": "⚪"}.get(x, "·") for x in h["recent"])
    for row in [
        f'Shared battles: {h["shared"]}',
        f'Finished above: {an} {h["a_above"]} — {h["b_above"]} {bn}  (level {h["level"]})',
        f'Outright battle wins: {an} {h["a_wins"]} — {h["b_wins"]} {bn}',
        f'Runs: {h["a_runs"]:,} — {h["b_runs"]:,}',
        f'Sixes: {h["a_sixes"]} — {h["b_sixes"]}  ·  Fours: {h["a_fours"]} — {h["b_fours"]}',
        f'Best score: {h["a_best"]} — {h["b_best"]}',
        f'Podiums: {h["a_podiums"]} — {h["b_podiums"]}',
        f'Avg finish: {h["a_avg_pos"]} — {h["b_avg_pos"]}  (lower is better)',
        f'Recent H2H: {form}  ({an} 🔵 · {bn} 🔴)',
    ]:
        _two_line(blocks, lines, _esc(row))
    return blocks, "\n".join(lines), InlineKeyboardMarkup([])


async def rivalry(update, context):
    chat = update.effective_chat.id
    if not allowed(chat):
        return
    _catch_up(chat)
    me = _lookup_user(telegram_id=update.effective_user.id)
    if not me:
        await update.effective_message.reply_text("Register first to compare rivalries.")
        return
    msg = update.effective_message
    args = (msg.text or "").split()[1:]
    reply = getattr(msg, "reply_to_message", None)
    other = None
    if args and args[0].startswith("@"):
        other = _lookup_user(username=args[0])
    elif reply and getattr(reply, "from_user", None):
        other = _lookup_user(telegram_id=reply.from_user.id)
    if not other:
        await msg.reply_text("Usage: /hitvs @username  (or reply to their message).")
        return
    if other[0] == me[0]:
        await msg.reply_text("Pick a different manager to compare against.")
        return
    blocks, fallback, markup = _rivalry_view(chat, update.effective_user.id, me[0], other[0])
    await R.send_rich_message(context.bot, chat, blocks, fallback, reply_markup=markup)


# ── Ranked HitFest: RP + divisions (Topic 29) ────────────────────────────────

_RANK_PAGE = 10
_DIV_EMOJI = {"Bronze": "🥉", "Silver": "🥈", "Gold": "🥇", "Diamond": "💎",
              "Master": "🔱", "Legend": "🌟", "Immortal": "👑"}


def _self_manager(owner_tg):
    """The internal manager id of the person who ran the command, or None."""
    me = _lookup_user(telegram_id=owner_tg)
    return me[0] if me else None


def _ranked_view(chat, owner_tg, offset):
    blocks, lines = [], []
    _two_line(blocks, lines, "🏆 HITFEST RANKED", head=3)
    mid = _self_manager(owner_tg)
    card = S.ranked_profile(mid, chat) if mid else None
    if card:
        emoji = _DIV_EMOJI.get(card["division"], "•")
        state = "Provisional" if card["provisional"] else "Established"
        _two_line(blocks, lines, _esc(
            f'You: {emoji} {card["division"]} · {card["rp"]} RP · '
            f'#{card["rank"]}/{card["total"]} · {state}'), head=4)
        extra = f'Peak {card["peak_rp"]} RP · {card["ranked_battles"]} ranked battles'
        if card["next_floor"] is not None:
            extra += f' · {card["next_floor"] - card["rp"]} RP to next division'
        _two_line(blocks, lines, _esc(extra))
    else:
        _two_line(blocks, lines, "Play a ranked Classic battle to earn RP.", head=4)
    _two_line(blocks, lines, "LADDER", head=4)
    rows, has_more = S.ranked_leaderboard(chat, limit=_RANK_PAGE, offset=offset)
    if rows:
        for i, r in enumerate(rows, offset + 1):
            emoji = _DIV_EMOJI.get(r["division"], "•")
            star = "✦" if r["provisional"] else ""
            _two_line(blocks, lines, _esc(
                f'{i}. {r["name"]} — {emoji} {r["division"]} {r["rp"]} RP{star}'))
    else:
        _two_line(blocks, lines, "No ranked managers yet.")
    _two_line(blocks, lines, "✦ = provisional rating")
    nav = []
    if offset > 0:
        nav.append(InlineKeyboardButton("‹ Prev",
                   callback_data=_hfr(owner_tg, "rk", max(0, offset - _RANK_PAGE))))
    if has_more:
        nav.append(InlineKeyboardButton("Next ›",
                   callback_data=_hfr(owner_tg, "rk", offset + _RANK_PAGE)))
    markup = InlineKeyboardMarkup([nav]) if nav else InlineKeyboardMarkup([])
    return blocks, "\n".join(lines), markup


async def ranked(update, context):
    chat = update.effective_chat.id
    if not allowed(chat):
        return
    _catch_up(chat)
    blocks, fallback, markup = _ranked_view(chat, update.effective_user.id, 0)
    await R.send_rich_message(context.bot, chat, blocks, fallback, reply_markup=markup)


# ── Highlights & replay (Topic 36) ───────────────────────────────────────────
# A paginated, owner-locked `hfr:` screen that re-displays a completed battle's
# committed evidence — page 0 is the numbered highlights, later pages are the
# ball-by-ball log, N per page. Nothing is re-simulated: every line is read
# straight from the stored deliveries, so the group is never flooded with
# per-delivery posts.
_REPLAY_PAGE = 10


def _replay_view(chat, owner_tg, bid, page):
    b = S.load(battle_id=bid)
    if not b or (chat is not None and b["chat"] != chat):
        return ([R.heading("🎬 HITFEST REPLAY", 3),
                 R.paragraph("That battle's replay isn't available here.")],
                "🎬 HITFEST REPLAY\nThat battle's replay isn't available here.",
                InlineKeyboardMarkup([]))
    s = b["state"]
    balls = HL.replay_balls(s)
    pages = 1 + ((len(balls) + _REPLAY_PAGE - 1) // _REPLAY_PAGE)   # page 0 = highlights
    page = max(0, min(int(page), pages - 1))
    blocks, lines = [], []
    _two_line(blocks, lines, f'🎬 HITFEST #{b["id"]} REPLAY', head=3)
    if page == 0:
        reel = HL.highlights(s)
        _two_line(blocks, lines, "MATCH HIGHLIGHTS", head=4)
        if reel:
            for i, line in enumerate(reel, 1):
                _two_line(blocks, lines, _esc(f'{i}. {line}'))
        else:
            _two_line(blocks, lines, "No highlights recorded.")
        _two_line(blocks, lines, _esc(
            f'Ball-by-ball replay follows ({len(balls)} deliveries).'))
    else:
        start = (page - 1) * _REPLAY_PAGE
        chunk = balls[start:start + _REPLAY_PAGE]
        _two_line(blocks, lines, _esc(f'BALL-BY-BALL · {start + 1}–{start + len(chunk)}'), head=4)
        for r in chunk:
            _two_line(blocks, lines, _esc(HL.ball_line(r)))
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("‹ Prev", callback_data=_hfr(owner_tg, "rp", bid, page - 1)))
    if page < pages - 1:
        nav.append(InlineKeyboardButton("Next ›", callback_data=_hfr(owner_tg, "rp", bid, page + 1)))
    markup = InlineKeyboardMarkup([nav]) if nav else InlineKeyboardMarkup([])
    return blocks, "\n".join(lines), markup


async def replay(update, context):
    """`/hitreplay [id]` — open the paginated replay of a completed battle
    (the chat's latest completed battle when no id is given)."""
    chat = update.effective_chat.id
    if not allowed(chat):
        return
    bid = None
    if context.args:
        try:
            bid = int(context.args[0])
        except (ValueError, TypeError):
            bid = None
    b = S.load(battle_id=bid) if bid is not None else S.latest_completed(chat)
    if not b or b["chat"] != chat or b["status"] != "completed":
        await context.bot.send_message(chat, "No completed HitFest battle to replay yet.")
        return
    blocks, fallback, markup = _replay_view(chat, update.effective_user.id, b["id"], 0)
    await R.send_rich_message(context.bot, chat, blocks, fallback, reply_markup=markup)


# ── Achievements & career titles (Topic 30) ──────────────────────────────────

def _titles_view(chat, owner_tg):
    """The requester's unlocked achievements, with equip buttons (owner-locked).
    Titles are cosmetic only — equipping one changes display, never gameplay."""
    blocks, lines = [], []
    _two_line(blocks, lines, "🎖 HITFEST TITLES", head=3)
    mid = _self_manager(owner_tg)
    if mid is None:
        _two_line(blocks, lines, "Play a HitFest battle to start earning titles.")
        return blocks, "\n".join(lines), InlineKeyboardMarkup([])
    unlocked = S.unlocked_achievements(mid)
    equipped = S.get_equipped_title(mid, chat)
    _two_line(blocks, lines, _esc(f'Equipped: {equipped or "none"}'), head=4)
    kb = []
    if unlocked:
        _two_line(blocks, lines, f'UNLOCKED ({len(unlocked)}/{len(ACH.ACHIEVEMENTS)})', head=4)
        buf = []
        for idx, key in enumerate(ACH.ORDER):
            if key not in unlocked:
                continue
            t = ACH.title(key)
            _two_line(blocks, lines, _esc(f'• {ACH.label(key)} — “{t}”'))
            mark = "✓ " if equipped == t else ""
            buf.append(InlineKeyboardButton(mark + t, callback_data=_hfr(owner_tg, "ti", "e", idx)))
            if len(buf) == 2:
                kb.append(buf); buf = []
        if buf:
            kb.append(buf)
        if equipped:
            kb.append([InlineKeyboardButton("✖ Unequip title", callback_data=_hfr(owner_tg, "ti", "x", 0))])
    else:
        _two_line(blocks, lines, "No titles unlocked yet. Keep batting!")
    # A short "next to chase" hint from the locked set (honest, evidence-based).
    locked = [k for k in ACH.ORDER if k not in unlocked]
    if locked:
        _two_line(blocks, lines, "TO UNLOCK", head=4)
        for key in locked[:4]:
            _two_line(blocks, lines, _esc(f'🔒 {ACH.label(key)} — {ACH.description(key)}'))
    return blocks, "\n".join(lines), InlineKeyboardMarkup(kb)


async def titles(update, context):
    chat = update.effective_chat.id
    if not allowed(chat):
        return
    _catch_up(chat)
    blocks, fallback, markup = _titles_view(chat, update.effective_user.id)
    await R.send_rich_message(context.bot, chat, blocks, fallback, reply_markup=markup)


# ── Daily & weekly challenges (Topic 31) ─────────────────────────────────────

def _bar(progress, target):
    target = max(1, int(target))
    filled = max(0, min(10, round(10 * progress / target)))
    return "█" * filled + "░" * (10 - filled)


def _challenges_view(chat, owner_tg):
    blocks, lines = [], []
    _two_line(blocks, lines, "🎯 HITFEST CHALLENGES", head=3)
    mid = _self_manager(owner_tg)
    if mid is None:
        _two_line(blocks, lines, "Play a HitFest battle to start challenges.")
        return blocks, "\n".join(lines), InlineKeyboardMarkup([])
    board = S.challenge_board(mid, chat)
    for kind, head in (("daily", "☀️ DAILY"), ("weekly", "📆 WEEKLY")):
        rows = [c for c in board if c["kind"] == kind]
        if not rows:
            continue
        _two_line(blocks, lines, head, head=4)
        for c in rows:
            done = "✅" if c["claimed"] else ("✔" if c["progress"] >= c["target"] else "")
            _two_line(blocks, lines, _esc(
                f'{c["label"]}  {done}'))
            _two_line(blocks, lines, _esc(
                f'  {_bar(c["progress"], c["target"])} {min(c["progress"], c["target"])}/{c["target"]} · +{c["reward"]} CXP'))
    _two_line(blocks, lines, "Rewards credit automatically (daily CXP caps apply).")
    return blocks, "\n".join(lines), InlineKeyboardMarkup([])


async def challenges(update, context):
    chat = update.effective_chat.id
    if not allowed(chat):
        return
    _catch_up(chat)
    blocks, fallback, markup = _challenges_view(chat, update.effective_user.id)
    await R.send_rich_message(context.bot, chat, blocks, fallback, reply_markup=markup)


# ── Weekly championship (Topic 32) ───────────────────────────────────────────

_AWARD_LABEL = {"six_machine": "🚀 Six Machine", "best_over": "🎯 Best Over",
                "best_predictor": "🔮 Best Predictor", "peoples_champion": "🎉 People's Champion"}


def _champions_view(chat, owner_tg):
    # Lazily finalize any finished weeks (idempotent, read-only over the fact
    # table — weekly resets never erase career statistics).
    try:
        S.finalize_week(chat)
    except Exception:
        logger.exception("HitFest finalize_week failed for chat %s", chat)
    blocks, lines = [], []
    _two_line(blocks, lines, "🏆 HITFEST WEEKLY CHAMPIONSHIP", head=3)
    live, monday = S.current_week_standings(chat)
    _two_line(blocks, lines, _esc(f'This week (from {monday})'), head=4)
    if live:
        for i, r in enumerate(live, 1):
            _two_line(blocks, lines, _esc(f'{i}. {r["name"]} — {r["score"]:.1f} pts'))
    else:
        _two_line(blocks, lines, "No ranked performances yet this week.")
    wk, rows, awards = S.latest_championship(chat)
    if wk:
        _two_line(blocks, lines, _esc(f'Last week ({wk}) champion'), head=4)
        champ = next((r for r in rows if r["rank"] == 1), None)
        if champ:
            _two_line(blocks, lines, _esc(f'👑 {champ["name"]} — {champ["score"]:.1f} pts'))
        for key, a in awards.items():
            lbl = _AWARD_LABEL.get(key)
            if lbl and isinstance(a, dict):
                _two_line(blocks, lines, _esc(f'{lbl}: {a.get("name")} ({a.get("detail")})'))
    hof = S.hall_of_fame(chat, limit=8)
    if hof:
        _two_line(blocks, lines, "HALL OF FAME", head=4)
        for h in hof:
            _two_line(blocks, lines, _esc(f'{h["week_key"]} — 👑 {h["name"]} ({h["score"]:.1f})'))
    _two_line(blocks, lines, "Best 10 ranked performances per week · career stats never reset.")
    return blocks, "\n".join(lines), InlineKeyboardMarkup([])


async def champions(update, context):
    chat = update.effective_chat.id
    if not allowed(chat):
        return
    _catch_up(chat)
    blocks, fallback, markup = _champions_view(chat, update.effective_user.id)
    await R.send_rich_message(context.bot, chat, blocks, fallback, reply_markup=markup)


# ── Spectator prediction statistics (Topic 33) ───────────────────────────────

async def poll_answer(update, context):
    """Record a vote on the HitFest winner-prediction poll (Topic 33). Scoped:
    ``record_prediction`` ignores every poll that isn't a known, open HitFest
    prediction poll, so other polls in the group are unaffected. The last vote
    before the poll closes wins; an empty answer (retraction) clears it."""
    pa = getattr(update, "poll_answer", None)
    if not pa or not getattr(pa, "user", None):
        return
    try:
        S.record_prediction(pa.poll_id, pa.user.id, list(pa.option_ids or []))
    except Exception:
        logger.exception("HitFest poll_answer record failed")


def _predict_stats_view(chat, target_tg, label):
    data = S.prediction_stats_for(target_tg, chat)
    blocks, lines = [], []
    _two_line(blocks, lines, "🔮 HITFEST PREDICTIONS", head=3)
    _two_line(blocks, lines, _esc(label), head=4)
    if not data:
        _two_line(blocks, lines, "No resolved predictions yet. Vote in a battle poll!")
        return blocks, "\n".join(lines), InlineKeyboardMarkup([])
    for row in [
        f'Predictions: {data["total"]}  ·  Correct: {data["correct"]}  ·  '
        f'Wrong: {data["incorrect"]}',
        f'Accuracy: {data["accuracy"]}%',
        f'Current streak: {data["current_streak"]}  ·  Best streak: {data["best_streak"]}',
        f'Correct against the crowd: {data["unpopular_correct"]}',
    ]:
        _two_line(blocks, lines, _esc(row))
    if data.get("most_supported_name"):
        _two_line(blocks, lines, _esc(
            f'Most backed: {data["most_supported_name"]} '
            f'({data["most_supported_count"]} times)'))
    wk, se = data.get("weekly"), data.get("seasonal")
    if wk:
        _two_line(blocks, lines, _esc(f'Weekly predictor rank: #{wk["rank"]}/{wk["total"]}'))
    if se:
        _two_line(blocks, lines, _esc(f'Seasonal predictor rank: #{se["rank"]}/{se["total"]}'))
    _two_line(blocks, lines, "Final votes at poll close count — no wagering, ever.")
    return blocks, "\n".join(lines), InlineKeyboardMarkup([])


async def predict_stats(update, context):
    chat = update.effective_chat.id
    if not allowed(chat):
        return
    _catch_up(chat)
    # Self, an @username, or a replied-to user — resolve to their Telegram id.
    msg = update.effective_message
    args = (msg.text or "").split()[1:] if msg and msg.text else []
    reply = getattr(msg, "reply_to_message", None)
    target_tg, label = update.effective_user.id, "Your predictions"
    if args and args[0].startswith("@"):
        found = _lookup_user(username=args[0])
        if not found:
            await msg.reply_text("No such manager.")
            return
        target_tg, label = found[1], f'{args[0]}'
    elif reply and getattr(reply, "from_user", None):
        target_tg = reply.from_user.id
        label = reply.from_user.first_name or "Their predictions"
    blocks, fallback, markup = _predict_stats_view(chat, target_tg, label)
    await R.send_rich_message(context.bot, chat, blocks, fallback, reply_markup=markup)


def _titles_equip(chat, owner_tg, action, idx):
    """Apply an equip/unequip action, then re-render. Returns (view, alert)."""
    mid = _self_manager(owner_tg)
    alert = None
    if mid is not None:
        if action == "x":
            S.equip_title(mid, chat, None)
            alert = "Title unequipped."
        elif action == "e" and 0 <= idx < len(ACH.ORDER):
            key = ACH.ORDER[idx]
            if S.equip_title(mid, chat, ACH.title(key)):
                alert = f'Equipped “{ACH.title(key)}”.'
            else:
                alert = "You haven't unlocked that title yet."
    return _titles_view(chat, owner_tg), alert


# ── Shared hfr: callback dispatcher (owner-locked) ───────────────────────────

async def records_callback(update, context):
    q = update.callback_query
    owner, rest = BA.split_owner("hfr:", q.data, separator=":")
    if owner is not None and q.from_user.id != owner:
        await q.answer("That screen isn't yours — run the command for your own.", show_alert=True)
        return
    chat = q.message.chat_id if q.message else None
    if not allowed(chat):
        await q.answer("HitFest disabled.", show_alert=True)
        return
    parts = rest.split(":") if rest else []
    screen = parts[0] if parts else "r"
    alert = None
    try:
        if screen in ("r", "m", "f"):
            metric_idx, flags, offset = int(parts[1]), parts[2], int(parts[3])
            if screen == "r":
                view = _records_view(chat, owner, metric_idx, flags, offset)
            elif screen == "m":
                view = _more_records_view(chat, owner, metric_idx, flags)
            else:
                view = _filters_view(chat, owner, metric_idx, flags, offset)
        elif screen == "p":
            view = _profile_view(chat, owner, int(parts[1]), parts[2])
        elif screen == "rk":
            view = _ranked_view(chat, owner, int(parts[1]))
        elif screen == "rp":
            view = _replay_view(chat, owner, int(parts[1]), int(parts[2]))
        elif screen == "ti":
            view, alert = _titles_equip(chat, owner, parts[1], int(parts[2]))
        else:
            await q.answer()
            return
    except Exception:
        logger.exception("HitFest records callback failed: %r", q.data)
        await q.answer("Couldn't load that screen.")
        return
    await q.answer(alert, show_alert=bool(alert))
    await R.edit_rich(q, view[0], view[1], reply_markup=view[2])


def register(app):
    app.add_handler(MessageHandler(filters.ChatType.GROUPS & filters.UpdateType.MESSAGE, _remember_group_message), group=91)
    app.add_handler(CommandHandler(["hitfest","batbattle","hitlive"],command,filters=filters.ChatType.GROUPS))
    app.add_handler(CommandHandler("hitcancel",cancel,filters=filters.ChatType.GROUPS))
    app.add_handler(CommandHandler("hitrules",rules,filters=filters.ChatType.GROUPS))
    app.add_handler(CommandHandler("hittime",hittime,filters=filters.ChatType.GROUPS))
    app.add_handler(CommandHandler(["hitrecords","hittop"],records,filters=filters.ChatType.GROUPS))
    app.add_handler(CommandHandler("hitstats",profile,filters=filters.ChatType.GROUPS))
    app.add_handler(CommandHandler("hitvs",rivalry,filters=filters.ChatType.GROUPS))
    app.add_handler(CommandHandler("hitranked",ranked,filters=filters.ChatType.GROUPS))
    app.add_handler(CommandHandler("hittitles",titles,filters=filters.ChatType.GROUPS))
    app.add_handler(CommandHandler("hitchallenges",challenges,filters=filters.ChatType.GROUPS))
    app.add_handler(CommandHandler(["hitchampions","hitweekly"],champions,filters=filters.ChatType.GROUPS))
    app.add_handler(CommandHandler("hitpredictstats",predict_stats,filters=filters.ChatType.GROUPS))
    app.add_handler(CommandHandler("hitreplay",replay,filters=filters.ChatType.GROUPS))
    app.add_handler(CallbackQueryHandler(callback,pattern=r"^hf:"))
    app.add_handler(CallbackQueryHandler(records_callback,pattern=r"^hfr:"))
    # Records spectator predictions on the HitFest winner poll only (the handler
    # ignores every other poll); needs "poll_answer" in the bot's allowed_updates.
    app.add_handler(PollAnswerHandler(poll_answer))
    if app.job_queue:
        app.job_queue.run_repeating(sweep,interval=2,first=2,name="hitfest_sweep")
