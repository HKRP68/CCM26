"""/sim — instant auto-simulated match (your XI vs an auto-generated Sim XI).

Formats: T10, ISPL (street cricket — see services/ispl_rules.py), T20
(default), a custom 1-50 overs (21 and up play as an ODI
on the Conditions Engine, at that length), ``/sim ODI`` (50 overs) and
``/sim Test`` (five days of 90 overs; ``/sim Test 40`` plays 40 a day). The
long formats run on the Conditions Engine via services.sim_long — real grounds,
weather, new balls, sessions, follow-ons, declarations and draws — while the
short ones keep services.sim_match.

Unlike /wpm and /cm (interactive, ball-by-ball via the Mini App), /sim resolves a
whole match server-side and posts the scorecard, a winner announcement, and the
ball-by-ball commentary as a JSON file. Team setup is automatic:
  - batting order = the one you saved with /sbo; highest batting rating to
    lowest if you never saved one
  - only Bowlers + All-rounders bowl (rotated, no consecutive overs)

/sim runs on a cooldown (``config.SIM_COOLDOWN``, 4 hours; admin-overridable per
command and reduced by paid tiers). Replying to another player sims your XI
against theirs, and that is a CHALLENGE: it spends the cooldown for both sides,
so a player who is still on cooldown cannot be challenged. The clock is only
started once a match has actually been simulated, so a rejected command (no
squad, invalid XI, opponent on cooldown) never costs anyone their sim.
"""

import html
import io
import json
import logging
import random
from datetime import datetime, timedelta

from sqlalchemy import func
from telegram import Update, InputFile
from telegram.ext import ContextTypes

from config import SIM_COOLDOWN
from database import get_session
from models import Player, User, UserStats
from handlers.lineup import _get_ordered_roster, validate_xi
from services.cooldown_service import check_cooldown, format_remaining
from services.telegram_user_service import sync_telegram_user
from services.config_service import get_config
from services.commentary_service import build_commentary_picker
from services.sim_match import (
    simulate_match, render_innings_card, render_result, render_match_summary_image,
)
from services.match_formats import resolve_format, get_format, custom_format
from engine import pitch_registry
from services.ground_conditions import list_pitches, get_pitch_meta
from services.sim_team import append_distinct_base_players, distinct_base_players
from services import fiveday_rules, sim_long
from services.player_service import not_career

logger = logging.getLogger(__name__)

# /sim plays any length from 1 to 50 overs. 1-20 run on the short-format
# simulator (services.sim_match); 21-50 are ODIs on the Conditions Engine
# (services.sim_long), which is the same split the interactive modes use.
MAX_OVERS = 50


def _player_to_dict(p):
    return {
        # Carried so the summary card can find the Player of the Match's
        # portrait; the engine itself never looks at it.
        "id": p.id,
        "name": p.name,
        "rating": p.rating,
        "bat_rating": p.bat_rating or p.rating,
        "bowl_rating": p.bowl_rating or 0,
        "category": p.category,
        "bowl_style": p.bowl_style,
        "bowl_hand": p.bowl_hand,
        "bat_hand": p.bat_hand,
    }


def _build_bot_xi(session, avg_rating):
    """Assemble a balanced 11 from the player pool near the user's avg rating."""
    lo, hi = max(40, avg_rating - 8), min(100, avg_rating + 8)

    def pick(category, n):
        q = (not_career(session.query(Player))
             .filter(Player.category == category, Player.is_active == True,
                     Player.rating.between(lo, hi))
             .order_by(func.random()).limit(n).all())
        if len(q) < n:  # widen the band if the pool is thin
            q = (not_career(session.query(Player))
                 .filter(Player.category == category, Player.is_active == True)
                 .order_by(func.random()).limit(n).all())
        return q

    rows = distinct_base_players(
        pick("Batsman", 4) + pick("Wicket Keeper", 1)
        + pick("All-rounder", 2) + pick("Bowler", 4)
    )

    if len(rows) < 11:
        near_pool = (not_career(session.query(Player))
                     .filter(Player.is_active == True, Player.rating.between(lo, hi))
                     .order_by(func.random()).limit(64).all())
        append_distinct_base_players(rows, near_pool)

    if len(rows) < 11:
        full_pool = (not_career(session.query(Player))
                     .filter(Player.is_active == True)
                     .order_by(func.random()).limit(128).all())
        append_distinct_base_players(rows, full_pool)

    return [_player_to_dict(p) for p in rows[:11] if p]


def _team_display_name(user, fallback="User XI"):
    if not user:
        return fallback
    if user.team_name:
        return user.team_name
    if user.username:
        return f"@{user.username}"
    if user.first_name:
        return f"{user.first_name}'s XI"
    return fallback


def _stats_row(session, user_id):
    """The user's UserStats row, created on first use so the cooldown has
    somewhere to live."""
    stats = (session.query(UserStats)
             .filter(UserStats.user_id == user_id).first())
    if not stats:
        stats = UserStats(user_id=user_id)
        session.add(stats)
        session.flush()
    return stats


def sim_cooldown_state(session, user):
    """``(stats, ready, remaining_seconds, cooldown_seconds)`` for ``user``.

    A read-only look at the clock, used to answer early with a friendly message.
    It is NOT what makes the cooldown hold — see ``claim_sim_slot``.

    The cooldown comes from ``get_user_cooldown`` rather than the constant, so
    an admin override on the website and the caller's subscription-tier
    reduction both apply — the same ladder /claim and /gspin sit on.
    """
    from services.command_config_service import get_user_cooldown
    stats = _stats_row(session, user.id)
    cooldown = get_user_cooldown(session, user, "sim", SIM_COOLDOWN)
    ready, remaining = check_cooldown(stats, "last_sim", cooldown)
    return stats, ready, remaining, cooldown


def claim_sim_slot(session, user_id, cooldown, now):
    """Take ``user_id``'s /sim slot with a conditional UPDATE. True if we got it.

    The gate above is a read followed much later by a write, and the bot runs
    handlers concurrently (``BOT_CONCURRENT_UPDATES``, 16 by default), so two
    /sim commands from the same player can both pass it before either records
    anything — two whole matches for one cooldown. The UPDATE only matches a row
    whose clock has actually run out, so whoever's statement lands first owns the
    slot and the loser matches no row. Same layering the ad and pack claims use.

    Does not commit: the caller commits once every slot a sim needs (both sides
    of a challenge) has been claimed, so a half-claimed challenge rolls back
    whole.
    """
    from sqlalchemy import or_
    cutoff = now - timedelta(seconds=cooldown)
    return bool(session.query(UserStats)
                .filter(UserStats.user_id == user_id,
                        or_(UserStats.last_sim.is_(None),
                            UserStats.last_sim <= cutoff))
                .update({UserStats.last_sim: now}, synchronize_session=False))


def _release_sim_slots(session, claimed):
    """Hand back slots claimed for a sim that then failed to run.

    ``claimed`` is [(user_id, previous_last_sim), ...]. Best effort: a player
    should not lose four hours because the render crashed, but neither should a
    failure here mask the original error.
    """
    if not claimed:
        return
    try:
        session.rollback()
        for user_id, previous in claimed:
            (session.query(UserStats)
             .filter(UserStats.user_id == user_id)
             .update({UserStats.last_sim: previous}, synchronize_session=False))
        session.commit()
    except Exception:
        session.rollback()
        logger.exception("sim cooldown release failed")


def _reply_target_user(session, update):
    message = getattr(update, "effective_message", None) or getattr(update, "message", None)
    reply = getattr(message, "reply_to_message", None) if message is not None else None
    tg_user = getattr(reply, "from_user", None) if reply is not None else None
    if tg_user is None or getattr(tg_user, "is_bot", False):
        return None
    return sync_telegram_user(session, tg_user)


def _xi_from_roster(session, user_id, roster):
    """The user's top 11 as engine dicts, in their saved batting order.

    ``roster`` is in ``order_position`` order, so a line-up saved with /sbo is
    already correct and is stamped ``order_locked`` — that marker is what stops
    ``services.sim_match`` from re-sorting it by batting rating. Without a saved
    order the XI gets that rating sort here instead, which is the same line-up
    /sim used to build for everyone.
    """
    from services import batting_order_service as bos
    return bos.ordered_xi_dicts(
        session, user_id, [_player_to_dict(p) for _, p in roster[:11]])


def _parse_format(args):
    """Resolve the /sim argument into a format config.

    Accepts a format name (T10 / ISPL / T20 / ODI / Test) or a custom over count from
    1 to :data:`MAX_OVERS`, defaulting to T20. A count of 21 or more plays
    under ODI rules on the Conditions Engine — the same rule the interactive
    modes use (``services.match_formats.ball_format_for_overs``) — so one over
    count never means two different engines. ``Test`` may be followed by the
    overs in a day. Returns (fmt_dict, error).
    """
    if not args:
        return get_format("T20"), None
    token = args[0]
    fk = resolve_format(token)
    if fk == "Test" and len(args) > 1 and str(args[1]).isdigit():
        if int(args[1]) not in fiveday_rules.PACE:
            days = ", ".join(map(str, fiveday_rules.PACE))
            return None, f"A Test day can be {days} overs."
        return {**get_format("Test"), "overs": int(args[1])}, None
    if fk:
        return get_format(fk), None
    try:
        n = int(token)
    except (ValueError, TypeError):
        return None, "Use a format (T10, ISPL, T20, ODI, Test) or a number of overs."
    if n < 1 or n > MAX_OVERS:
        return None, f"Overs must be between 1 and {MAX_OVERS}."
    from services.match_formats import is_medium_format
    if is_medium_format(n):
        # The long game, at the length asked for. ``label`` stays "ODI" because
        # that is the key services.sim_long resolves its engine config from.
        return {**get_format("ODI"), "overs": n}, None
    return custom_format(n), None


async def sim_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    progress = None
    fmt, err = _parse_format(context.args)
    if err:
        await update.message.reply_text(
            f"❌ {err}\nUsage: <code>/sim [T10|ISPL|T20|ODI|Test | overs 1-{MAX_OVERS}]</code>"
            "\n<code>/sim Test 40</code> plays 40 overs a day (30, 40, 50, 60 or 90).",
            parse_mode="HTML")
        return
    overs = fmt["overs"]
    long_format = bool(fmt.get("long_format"))
    fmt_banner = (f"Test (5 days, {overs or fiveday_rules.FULL_DAY} overs a day)"
                  if fmt["label"] == "Test" else f"{fmt['label']} ({overs} ov)")

    # Acknowledge the command before the heavier DB reads, match simulation, and
    # image rendering so users get an immediate bot reply in busy chats.
    try:
        progress = await update.message.reply_text(
            f"🏏 <b>SIM MATCH</b> — {fmt_banner}\n"
            "⚡ <i>Setting up teams…</i>",
            parse_mode="HTML")
    except Exception:
        progress = None

    # ---- All DB work + the simulation happen up front, so we don't hold a
    # pooled connection while delivering Telegram messages. ----
    session = get_session()
    claimed = []          # cooldown slots taken; handed back if the sim fails
    try:
        from services.command_config_service import is_command_enabled, get_disabled_message
        if not is_command_enabled(session, "sim"):
            if progress:
                await progress.edit_text(get_disabled_message(session, "sim"), parse_mode="HTML")
            else:
                await update.message.reply_text(
                    get_disabled_message(session, "sim"), parse_mode="HTML")
            return

        user = sync_telegram_user(session, update.effective_user)
        if not user:
            if progress:
                await progress.edit_text("❌ Do /debut first!")
            else:
                await update.message.reply_text("❌ Do /debut first!")
            return

        async def say(text):
            """Reply through the progress message when we managed to post one."""
            if progress:
                try:
                    await progress.edit_text(text, parse_mode="HTML")
                    return
                except Exception:
                    pass
            await update.message.reply_text(text, parse_mode="HTML")

        # ── Cooldown gate (checked before the heavy roster reads) ──
        stats, ready, remaining, cooldown = sim_cooldown_state(session, user)
        if not ready:
            await say(
                f"⏳ <b>/sim is cooling down.</b>\n"
                f"Your next simulation is ready in <b>{format_remaining(remaining)}</b>.\n\n"
                f"<i>One sim every {format_remaining(cooldown)} — paid tiers get it "
                f"back sooner. Meanwhile: /wpm and /cm play out ball by ball, and "
                f"/vsbot is always open.</i>")
            return

        roster = _get_ordered_roster(session, user.id)
        session.commit()
        if len(roster) < 11:
            text = (
                f"❌ You need 11 players to simulate a match (you have {len(roster)}).\n"
                f"Build a squad with /claim, /buypl or /buypack, then /autobuild.")
            if progress:
                await progress.edit_text(text)
            else:
                await update.message.reply_text(text)
            return

        valid, errors = validate_xi(roster)
        if not valid:
            text = ("❌ Your Playing XI is invalid:\n• " + "\n• ".join(errors)
                    + "\n\nFix it with /pxi, /swap or /autobuild.")
            if progress:
                await progress.edit_text(text, parse_mode="HTML")
            else:
                await update.message.reply_text(text, parse_mode="HTML")
            return

        user_xi = _xi_from_roster(session, user.id, roster)
        team_name = _team_display_name(user, "Your XI")

        opponent = _reply_target_user(session, update)
        if opponent and opponent.id == user.id:
            if progress:
                await progress.edit_text("❌ Reply to another real user to sim your XI vs their XI.")
            else:
                await update.message.reply_text("❌ Reply to another real user to sim your XI vs their XI.")
            return

        opponent_stats = None
        if opponent:
            # A challenge spends the opponent's sim as well as yours, so they
            # have to be off cooldown too — nobody gets their /sim burned by
            # someone else's reply, and nobody can be challenged on repeat.
            opponent_stats, opp_ready, opp_remaining, opp_cooldown = \
                sim_cooldown_state(session, opponent)
            if not opp_ready:
                await say(
                    f"⏳ <b>{_team_display_name(opponent)} is still on /sim cooldown.</b>\n"
                    f"They can be challenged again in <b>{format_remaining(opp_remaining)}</b>.\n\n"
                    f"<i>A challenge sim spends both players' cooldowns, so it "
                    f"needs both of you ready. Send /sim on its own to play the "
                    f"Sim XI instead.</i>")
                return
            opponent_roster = _get_ordered_roster(session, opponent.id)
            if len(opponent_roster) < 11:
                text = (f"❌ {_team_display_name(opponent)} needs 11 players to simulate "
                        f"(they have {len(opponent_roster)}).")
                if progress:
                    await progress.edit_text(text)
                else:
                    await update.message.reply_text(text)
                return
            opp_valid, opp_errors = validate_xi(opponent_roster)
            if not opp_valid:
                text = (f"❌ {_team_display_name(opponent)}'s Playing XI is invalid:\n• "
                        + "\n• ".join(opp_errors))
                if progress:
                    await progress.edit_text(text, parse_mode="HTML")
                else:
                    await update.message.reply_text(text, parse_mode="HTML")
                return
            opponent_xi = _xi_from_roster(session, opponent.id, opponent_roster)
            opponent_name = _team_display_name(opponent, "Opponent XI")
        else:
            avg_rating = round(sum(p.rating for _, p in roster[:11]) / 11)
            opponent_xi = _build_bot_xi(session, avg_rating)
            if len(opponent_xi) < 11:
                if progress:
                    await progress.edit_text(
                        "⚠️ Couldn't assemble an opponent from the player pool. Try again later.")
                else:
                    await update.message.reply_text(
                        "⚠️ Couldn't assemble an opponent from the player pool. Try again later.")
                return
            opponent_name = "🤖 Sim XI"

        pitches = list_pitches() or list(pitch_registry.SELECTABLE)
        pitch = random.choice(pitches)
        pitch_meta = get_pitch_meta(pitch)
        toss_winner = random.choice([team_name, opponent_name])
        toss_decision = random.choice(["bat", "bowl"])

        commentary = build_commentary_picker(session)

        # Everything is valid — take the cooldown slots BEFORE simulating. The
        # gate above is only a friendly early answer; this conditional UPDATE is
        # what actually holds, and it has to land before the expensive work so a
        # second /sim racing this one loses rather than getting a free match.
        # Both sides of a challenge are claimed in one transaction, so a
        # half-claimed challenge rolls back whole.
        now = datetime.utcnow()
        prev_self = stats.last_sim
        prev_opp = opponent_stats.last_sim if opponent_stats is not None else None
        if not claim_sim_slot(session, user.id, cooldown, now):
            session.rollback()
            await say("⏳ <b>That sim just went through on another message.</b>\n"
                      "<i>Give it a moment, then check /sim again.</i>")
            return
        claimed = [(user.id, prev_self)]
        if opponent is not None:
            if not claim_sim_slot(session, opponent.id, opp_cooldown, now):
                session.rollback()          # gives the caller's slot back too
                await say(
                    f"⏳ <b>{_team_display_name(opponent)} just used their sim.</b>\n"
                    "<i>Nobody was charged. Try again once they are ready.</i>")
                return
            claimed.append((opponent.id, prev_opp))
        session.commit()

        if opponent_stats is None:
            cooldown_note = f"⏳ Next /sim in <b>{format_remaining(cooldown)}</b>"
        elif opp_cooldown == cooldown:
            cooldown_note = (
                f"⏳ Next /sim for both sides in <b>{format_remaining(cooldown)}</b>")
        else:
            # Different membership tiers, different clocks — quote each side its
            # own rather than telling one of them somebody else's time.
            cooldown_note = (
                f"⏳ Next /sim: you in <b>{format_remaining(cooldown)}</b>, "
                f"{html.escape(opponent_name)} in "
                f"<b>{format_remaining(opp_cooldown)}</b>")

        if long_format:
            long_res = sim_long.simulate_long_match(
                user_xi, opponent_xi, team_name, opponent_name, fmt["label"],
                pitch=pitch, overs=overs)
            pitch_desc = pitch_meta.get("description", "")
            potm_name = long_res.get("potm")
            potm_team = long_res.get("potm_team")
            potm_id = next(
                (p.get("id") for p in list(user_xi) + list(opponent_xi)
                 if isinstance(p, dict) and p.get("name") == potm_name), None)
            # Map the innings back to the owning user by name, as below. ODIs
            # get the poster with a conditions strip; Tests the tall card with
            # all four innings and the day-by-day timeline.
            bats_first_is_user = long_res["innings"][0]["team"] == team_name
            opponent_id = getattr(opponent, "id", None)
            summary_bytes = sim_long.render_long_summary_image(
                long_res,
                text_settings=get_config().get("scorecard_text_settings"),
                inn1_user_id=user.id if bats_first_is_user else opponent_id,
                inn2_user_id=opponent_id if bats_first_is_user else user.id,
                potm_player_id=potm_id)
            long_messages = (
                [sim_long.render_long_innings_card(long_res, inn)
                 for inn in long_res["innings"]]
                + [t for t in (sim_long.render_stumps(long_res),) if t]
                + [f"{sim_long.render_long_result(long_res)}\n\n{cooldown_note}"])
            long_setup = sim_long.render_match_setup(long_res, pitch_desc)
            feed_payload = sim_long.long_feed_payload(
                long_res, team_name, opponent_name, pitch_desc)
        else:
            match = simulate_match(user_xi, opponent_xi, overs, pitch,
                                   team_name, opponent_name, toss_winner=toss_winner,
                                   toss_decision=toss_decision, commentary=commentary,
                                   fmt=fmt)

            # Pre-render everything while the session is alive.
            card1 = render_innings_card(match["innings1"])
            card2 = render_innings_card(match["innings2"])
            result_text = render_result(match)
            cfg = get_config()
            # Who batted first depends on the toss, so map the innings back to the
            # owning user by name rather than assuming an order — branding the two
            # sides the wrong way round is worse than not branding them.
            bats_first_is_user = (match["innings1"]["batting_team"] == team_name)
            opponent_id = getattr(opponent, "id", None)
            # A portrait is a flourish; the match is not. Anything unexpected in an
            # XI entry costs the photo, never the card.
            potm_id = next(
                (p.get("id") for p in list(user_xi) + list(opponent_xi)
                 if isinstance(p, dict) and p.get("name") == match.get("potm")), None)
            potm_team = next(
                (side for xi, side in ((user_xi, team_name),
                                       (opponent_xi, opponent_name))
                 if any(isinstance(p, dict) and p.get("name") == match.get("potm")
                        for p in xi or [])), None)
            summary_bytes = render_match_summary_image(
                match,
                text_settings=cfg.get("scorecard_text_settings"),
                stadium=f"SIM • {pitch} pitch",
                inn1_user_id=user.id if bats_first_is_user else opponent_id,
                inn2_user_id=opponent_id if bats_first_is_user else user.id,
                potm_player_id=potm_id,
            )
            match_intro = [match["toss"]["text"]] + match["innings1"].get("innings_intro", [])
            feed_payload = {
                "format": match["format"],
                "overs": overs,
                "pitch": pitch,
                "pitch_description": pitch_meta.get("description", ""),
                "toss": match["toss"],
                "match_intro": match_intro,
                "teams": {"home": team_name, "away": opponent_name},
                "result": match["result"]["text"],
                "player_of_the_match": match["potm"],
                "innings": [
                    {
                        "innings": match["innings1"]["innings"],
                        "batting_team": match["innings1"]["batting_team"],
                        "bowling_team": match["innings1"]["bowling_team"],
                        "openers": match["innings1"].get("openers", []),
                        "opening_striker": match["innings1"].get("opening_striker", ""),
                        "opening_bowler": match["innings1"].get("opening_bowler", ""),
                        "innings_intro": match["innings1"].get("innings_intro", []),
                        "score": f"{match['innings1']['runs']}/{match['innings1']['wickets']}",
                        "overs": match["innings1"]["overs"],
                        "over_summaries": match["innings1"].get("over_summaries", []),
                    },
                    {
                        "innings": match["innings2"]["innings"],
                        "batting_team": match["innings2"]["batting_team"],
                        "bowling_team": match["innings2"]["bowling_team"],
                        "openers": match["innings2"].get("openers", []),
                        "opening_striker": match["innings2"].get("opening_striker", ""),
                        "opening_bowler": match["innings2"].get("opening_bowler", ""),
                        "innings_intro": match["innings2"].get("innings_intro", []),
                        "score": f"{match['innings2']['runs']}/{match['innings2']['wickets']}",
                        "overs": match["innings2"]["overs"],
                        "over_summaries": match["innings2"].get("over_summaries", []),
                    },
                ],
                "commentary": match["commentary_feed"],
                "note": "/sim is a friendly simulation and does not update player batting or bowling stats.",
            }
    except Exception:
        logger.exception("sim_handler preparation failed")
        # The slots were taken but no match reached the player — hand them back
        # rather than charging four hours for our own failure.
        _release_sim_slots(session, claimed)
        if progress:
            try:
                await progress.edit_text("⚠️ Couldn't start the simulation. Try again.")
            except Exception:
                await update.message.reply_text("⚠️ Couldn't start the simulation. Try again.")
        else:
            await update.message.reply_text("⚠️ Couldn't start the simulation. Try again.")
        return
    finally:
        session.close()

    if long_format:
        await _deliver_long(update, context, progress, long_setup, long_messages,
                            summary_bytes, potm_id, potm_name, potm_team, feed_payload)
        return

    # ---- Suspense + delivery (no DB connection held) ----
    try:
        if progress:
            try:
                await progress.edit_text(
                    f"🏏 <b>SIM MATCH</b> — {match['format']} ({overs} ov)\n"
                    f"🪙 {match['toss']['text']}\n"
                    f"📍 <b>{pitch}</b> — <i>{pitch_meta.get('description', '')}</i>\n\n"
                    "🏁 <b>Match Ended!</b>",
                    parse_mode="HTML")
            except Exception:
                pass
        else:
            await update.message.reply_text(
                f"🏏 <b>SIM MATCH</b> — {match['format']} ({overs} ov)\n"
                f"🪙 {match['toss']['text']}\n"
                f"📍 <b>{pitch}</b> — <i>{pitch_meta.get('description', '')}</i>\n\n"
                "🏁 <b>Match Ended!</b>",
                parse_mode="HTML")

        await update.message.reply_text(card1, parse_mode="HTML")
        await update.message.reply_text(card2, parse_mode="HTML")
        await update.message.reply_text(f"{result_text}\n\n{cooldown_note}",
                                        parse_mode="HTML")

        if summary_bytes:
            photo = io.BytesIO(summary_bytes)
            photo.name = f"sim_summary_{update.effective_user.id}.png"
            photo.seek(0)
            await update.message.reply_photo(
                photo=InputFile(photo, filename=photo.name),
                caption="🖼️ Match Summary")
            # The winner's own collectible card, right under the summary whose
            # POTM strip names them.
            from services import scorecard_delivery as _sd
            await _sd.send_potm_card(
                context.bot, update.effective_chat.id,
                player_id=potm_id, name=match.get("potm"), team=potm_team)

        buf = io.BytesIO(json.dumps(feed_payload, indent=2, ensure_ascii=False).encode("utf-8"))
        buf.seek(0)
        await update.message.reply_document(
            InputFile(buf, filename=f"sim_commentary_{update.effective_user.id}.json"),
            caption="📜 Ball-by-ball commentary (JSON)")
    except Exception:
        logger.exception("sim_handler delivery failed")


async def _deliver_long(update, context, progress, setup_text, messages,
                        summary_bytes, potm_id, potm_name, potm_team, feed_payload):
    """Send an ODI / Test: setup, innings cards, close of play, result, extras."""
    try:
        header = setup_text + "\n\n🏁 <b>Match Ended!</b>"
        sent = False
        if progress:
            try:
                await progress.edit_text(header, parse_mode="HTML")
                sent = True
            except Exception:
                pass
        if not sent:
            await update.message.reply_text(header, parse_mode="HTML")

        for text in messages:
            await update.message.reply_text(text, parse_mode="HTML")

        if summary_bytes:
            photo = io.BytesIO(summary_bytes)
            photo.name = f"sim_summary_{update.effective_user.id}.png"
            photo.seek(0)
            await update.message.reply_photo(
                photo=InputFile(photo, filename=photo.name),
                caption="🖼️ Match Summary")
        if potm_name:
            from services import scorecard_delivery as _sd
            await _sd.send_potm_card(
                context.bot, update.effective_chat.id,
                player_id=potm_id, name=potm_name, team=potm_team)

        buf = io.BytesIO(json.dumps(feed_payload, indent=2, ensure_ascii=False).encode("utf-8"))
        buf.seek(0)
        await update.message.reply_document(
            InputFile(buf, filename=f"sim_commentary_{update.effective_user.id}.json"),
            caption="📜 Ball-by-ball commentary (JSON)")
    except Exception:
        logger.exception("sim_handler long-format delivery failed")


# ── /rsim — bot admins give a player their /sim back ─────────────────────

def reset_sim_cooldown(session, user_id):
    """Clear ``user_id``'s /sim clock. True if a cooldown was actually running.

    Only ``last_sim`` is touched — the website's reset button clears every
    cooldown at once; this is the scalpel. Does not commit.
    """
    from services.command_config_service import get_user_cooldown
    stats = (session.query(UserStats)
             .filter(UserStats.user_id == user_id).first())
    if stats is None or stats.last_sim is None:
        return False
    user = session.get(User, user_id)
    cooldown = get_user_cooldown(session, user, "sim", SIM_COOLDOWN) if user else SIM_COOLDOWN
    ready, _ = check_cooldown(stats, "last_sim", cooldown)
    stats.last_sim = None
    return not ready


_RSIM_USAGE = ("🛡️ <b>/rsim</b> — reset a player's /sim cooldown (bot admins)\n\n"
               "<code>/rsim &lt;telegram_id&gt;</code>\n"
               "or reply to the player's message with <code>/rsim</code>")


async def rsim_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    from services.admin_ids import is_admin
    if not is_admin(getattr(update.effective_user, "id", None)):
        return  # Silent for non-admins, like /grant.

    args = list(context.args or [])
    session = get_session()
    try:
        if args:
            try:
                tg_id = int(str(args[0]).strip())
            except ValueError:
                await update.message.reply_text(
                    "⚠️ The argument must be a numeric Telegram ID.\n\n" + _RSIM_USAGE,
                    parse_mode="HTML")
                return
            target = session.query(User).filter(User.telegram_id == tg_id).first()
            if target is None:
                await update.message.reply_text(
                    f"⚠️ No user with Telegram ID <code>{tg_id}</code> "
                    "(they must /debut first).", parse_mode="HTML")
                return
        else:
            target = _reply_target_user(session, update)
            if target is None:
                await update.message.reply_text(_RSIM_USAGE, parse_mode="HTML")
                return

        name = html.escape(_team_display_name(target, f"#{target.id}"))
        tg = target.telegram_id
        if not reset_sim_cooldown(session, target.id):
            session.commit()
            await update.message.reply_text(
                f"ℹ️ {name} (<code>{tg}</code>) is already off /sim cooldown.",
                parse_mode="HTML")
            return
        try:
            from services.activity_service import log_activity
            log_activity(session, target.id, "admin_reset", "Admin reset /sim cooldown")
        except Exception:
            logger.exception("rsim: activity log failed")
        session.commit()
        await update.message.reply_text(
            f"✅ /sim cooldown reset for {name} (<code>{tg}</code>) — they can sim now.",
            parse_mode="HTML")
    except Exception:
        session.rollback()
        logger.exception("rsim_handler failed")
        await update.message.reply_text("⚠️ Couldn't reset the cooldown. Try again.")
    finally:
        session.close()
