"""/pitchstats — what the surfaces actually did, in matches people played.

``tools/pitch_calibration`` answers "what does the engine produce when it plays
itself", and ``/matchhelp`` shows what each pitch is *designed* to do. Neither
answers the question a captain standing at the toss actually has: on this
surface, in real matches, how many runs is an over worth, how often does a
wicket fall, is it better to bat or chase, and which approach is earning.

Counts ``/letsplay`` and Challenge League (``/cipl``, ``/c<league>``) only,
tournament fixtures included — see ``services.pitch_stats``. Practice matches
against the AI captain are excluded.

Every surface opens with the answer: bat or bowl first, going by results, and
only when there are enough of them to mean it. The numbers behind it follow.

  🏟 Overview   every surface, one block each
  📍 A pitch    the totals that win, phase splits and the toss record
  🎯 Approaches every intent and plan rated per six balls, plus the pairings

Overview and pitch show **one match length at a time**, 20 overs unless another
is picked: the average of a 5-over and a 50-over total describes neither. They
share the mode and tournament filters too. The approach rollup knows neither
length nor tournament, so that view offers only the mode.

The card is ordinary HTML text, not a rich message, on purpose
(``tests/test_compact_command_text.py``).
"""

import html
import logging

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ContextTypes

from database import get_session
from engine import pitch_registry
from engine.approach_modifiers import BATTING_APPROACHES, BOWLING_APPROACHES
from services import pitch_stats
from services.button_timeout import schedule_button_timeout
from services.match_formats import ODI_OVERS, ball_format_for_overs, extract_overs_arg

logger = logging.getLogger(__name__)

CB = "pst"            # callback namespace
SEP = "|"             # not "_": pitch names and mode keys both contain none,
                      # but a separator that cannot appear in them is cheaper to
                      # reason about than one that happens not to today.

VIEW_HOME = "home"
VIEW_PITCH = "pitch"
VIEW_APPROACH = "app"

MODE_ALL = "all"
SCOPE_ALL = "all"
SCOPE_TOUR = "tour"

# One marker per pitch family, so a surface added to the registry gets an icon
# without a second table to keep in step.
_FAMILY_ICON = {"turn": "🟫", "seam": "🟩", "bounce": "🟦",
                "true": "⬜️", "road": "🟨"}

_BAT_LABEL = {k: (e, l) for k, e, l in BATTING_APPROACHES}
_BOWL_LABEL = {k: (e, l) for k, e, l in BOWLING_APPROACHES}

_PHASE_ORDER = ("all",) + pitch_stats.PHASES
_PHASE_BUTTON = {"all": "All", "powerplay": "PP", "middle": "Mid", "death": "Death"}


# ════════════════════════════════════════════════════════════════════
# Formatting helpers
# ════════════════════════════════════════════════════════════════════

def _esc(text):
    """Escape for Telegram's HTML mode.

    ``quote=False`` on purpose: nothing here is an attribute value, and the
    default would turn every apostrophe in a pitch's description into a literal
    "&#x27;" on the card.
    """
    return html.escape(str(text), quote=False)


def _icon(pitch):
    return _FAMILY_ICON.get(pitch_registry.profile(pitch).family, "🏟")


def _num(value, places=2, dash="—"):
    return dash if value is None else f"{value:.{places}f}"


def _pct(value, dash="—"):
    return dash if value is None else f"{value:.0f}%"


def _plural(n, one, many=None):
    return f"{n:,} {one if n == 1 else many or one + 's'}"


def _verdict_tag(verdict):
    """How the measured average sits against the designed par band."""
    return {"in": "✅ as designed",
            "under": "🔻 below par",
            "over": "🔺 above par"}.get(verdict, "")


def _edge_line(row):
    """Bat or bowl first, going by results: the line every surface opens with."""
    decided, wins = row["decided"], row["bat_first_wins"]
    if not decided:
        return "🪙 No decided matches yet"
    edge = pitch_stats.toss_edge(row)
    if edge is None:
        return (f"🪙 <b>Too early to say</b>: batting first won {wins} of {decided}, "
                f"chasing {decided - wins}")
    share = round(row["bat_first_win_pct"])
    first, second = f"{share}%", f"{100 - share}%"       # always adds up to 100
    of = f"of {decided:,}"
    if edge == "bat":
        return f"🪙 <b>Bat first</b>: that side won {first} {of}"
    if edge == "bowl":
        return f"🪙 <b>Bowl first</b>: chasing won {second} {of}"
    return f"🪙 <b>No clear edge</b>: batting first won {first} {of}, chasing {second}"


def _length_of(session, mode, scope, length):
    """The length to show: the one asked for, else 20 overs, else the most played."""
    if length:
        return length
    played = [key for key, _ in pitch_stats.lengths(
        session, None if mode == MODE_ALL else mode, scope == SCOPE_TOUR)]
    if not played or pitch_stats.LENGTH_T20 in played:
        return pitch_stats.LENGTH_T20
    return played[0]


def _filter_words(mode, scope):
    words = ("Lets Play + Challenge League" if mode == MODE_ALL
             else pitch_stats.MODE_LABELS.get(mode, mode))
    return _esc(words) + (" · tournament matches only" if scope == SCOPE_TOUR else "")


def _empty_text(mode, scope, length):
    return (
        f"🏟 <b>PITCH STATS</b> · {pitch_stats.length_label(length)}\n"
        f"<i>{_filter_words(mode, scope)}</i>\n\n"
        "No completed matches for this filter yet. Try another one below.\n\n"
        "Counts completed matches between two players in Lets Play and Challenge "
        "League. Practice, abandoned and force-ended matches are excluded.\n\n"
        "/matchhelp pitches explains each surface."
    )


# ════════════════════════════════════════════════════════════════════
# Views
# ════════════════════════════════════════════════════════════════════

def _home_text(session, mode, scope, length):
    filters = (None if mode == MODE_ALL else mode, scope == SCOPE_TOUR, length)
    rows = pitch_stats.overview(session, *filters)
    if not rows:
        return _empty_text(mode, scope, length)

    matches, balls = pitch_stats.totals(session, *filters)
    out = [f"🏟 <b>PITCH STATS</b> · {pitch_stats.length_label(length)}",
           f"<i>{_filter_words(mode, scope)}\n"
           f"{_plural(matches, 'match', 'matches')}, {balls:,} legal balls</i>"]
    for row in rows:
        pitch = row["pitch"]
        out.append(
            f"\n{_icon(pitch)} <b>{_esc(pitch)}</b> · "
            f"{_plural(row['matches'], 'match', 'matches')}"
            f"\n{_edge_line(row)}"
            f"\n1st innings avg <b>{_num(row['avg_first'], 0)}</b> · "
            f"RPO {_num(row['rpo'])} · WPO {_num(row['wpo'])}")
    out.append(
        "\n<i>RPO: runs per 6 balls. WPO: wickets per 6 balls. "
        "Tap a pitch for the totals that win there.</i>")
    return "\n".join(out)


def _band_words(low, high):
    if low is None:
        return f"Up to {high}"
    return f"{low}+" if high is None else f"{low}-{high}"


def _pitch_text(session, pitch, mode, scope, length):
    detail = pitch_stats.pitch_detail(
        session, pitch, None if mode == MODE_ALL else mode, scope == SCOPE_TOUR, length)
    profile = pitch_registry.profile(pitch)
    head = (f"{_icon(pitch)} <b>{_esc(profile.name)}</b> · "
            f"{pitch_stats.length_label(length)}\n<i>{_esc(profile.blurb)}</i>")
    if not detail:
        return (f"{head}\n<i>{_filter_words(mode, scope)}</i>\n\n"
                "No matches recorded on this surface for the current filter yet.")

    out = [head,
           f"<i>{_filter_words(mode, scope)} · "
           f"{_plural(detail['matches'], 'match', 'matches')}</i>",
           "", _edge_line(detail)]
    if detail["aim_for"]:
        out.append(f"🎯 <b>Batting first, aim for {detail['aim_for']}+</b>")
    if detail["ties"]:
        out.append(f"<i>{_plural(detail['ties'], 'tie')} not counted</i>")

    avg = detail["avg_first"]
    if avg is not None:
        out.append(f"\n🏏 <b>1st innings</b>\nAverage <b>{avg:.0f}</b> · "
                   f"high {detail['high_first']} · low {detail['low_first']}")
        band = detail["par_band"]
        if band:
            out.append(f"Par {band[0]}-{band[1]} · {_verdict_tag(detail['par_verdict'])}")
    if detail["score_bands"]:
        out.append("\n🛡 <b>How often a total won</b>")
        for low, high, wins, played in detail["score_bands"]:
            out.append(f"{_band_words(low, high)}: <b>{_pct(wins / played * 100)}</b> "
                       f"({wins} of {played})")

    out.append(f"\n⏱ <b>Runs and wickets per over</b>\n"
               f"Whole match: <b>{_num(detail['rpo'])}</b> · {_num(detail['wpo'])} wkts")
    for phase in pitch_stats.PHASES:
        row = detail["phases"][phase]
        if row["balls"]:
            out.append(f"{pitch_stats.PHASE_LABELS[phase]}: <b>{_num(row['rpo'])}</b> · "
                       f"{_num(row['wpo'])} wkts")

    toss, night = detail["toss"], pitch_registry.toss_call(pitch, "Night")
    out.append(f"\n🪙 <b>Toss</b>\nUsual tip: {toss['book_call']} first"
               + ("" if night == toss["book_call"] else f", {night} first at night"))
    if toss["recorded"]:
        out.append(f"Winners chose to bat {toss['chose_bat']}, "
                   f"to bowl {toss['chose_bowl']}")
        if toss["followed_win_pct"] is not None:
            out.append(f"Followed the tip: won {_pct(toss['followed_win_pct'])} "
                       f"({_plural(toss['followed'], 'match', 'matches')})")
        if toss["against_win_pct"] is not None:
            out.append(f"Went against it: won {_pct(toss['against_win_pct'])} "
                       f"({_plural(toss['against'], 'match', 'matches')})")

    out.append(f"\n<i>{_esc(profile.character)}</i>")
    return "\n".join(out)


def _approach_text(session, pitch, mode, phase):
    real_mode = None if mode == MODE_ALL else mode
    real_phase = None if phase == "all" else phase
    batting, bowling, pairs = pitch_stats.approach_table(
        session, pitch=pitch, mode=real_mode, phase=real_phase)

    where = _esc(pitch) if pitch else "every surface"
    when = "all phases" if phase == "all" else pitch_stats.PHASE_LABELS[phase]
    head = [f"🎯 <b>APPROACHES</b> — {where}",
            f"<i>{_filter_words(mode, SCOPE_ALL)} · {when}\n"
            "All match lengths together, rated per six balls</i>"]
    if not batting:
        head.append("\nNo overs recorded for this filter yet.")
        return "\n".join(head)

    total_overs = sum(r["overs"] for r in batting)
    head.append(f"<i>{total_overs:,} overs of real match data</i>")

    head.append("\n🏏 <b>Batting intent</b>  <i>(runs/over · wkts/over · overs)</i>")
    for row in batting:
        emoji, label = _BAT_LABEL.get(row["approach"], ("•", row["approach"]))
        head.append(f"{emoji} <b>{_esc(label)}</b> — "
                    f"{_num(row['rpo'])} · {_num(row['wpo'])} · {row['overs']}")

    head.append("\n🎳 <b>Bowling plan</b>  <i>(economy · wkts/over · overs)</i>")
    for row in bowling:
        emoji, label = _BOWL_LABEL.get(row["approach"], ("•", row["approach"]))
        head.append(f"{emoji} <b>{_esc(label)}</b> — "
                    f"{_num(row['rpo'])} · {_num(row['wpo'])} · {row['overs']}")

    # Pairings are the only view that can say a pick is good *against a
    # specific reply*, which is the whole point of a simultaneous-move game.
    judged = [p for p in pairs if p["overs"] >= MIN_PAIR_OVERS]
    if judged:
        head.append(f"\n⚔️ <b>Pairings</b> <i>({MIN_PAIR_OVERS}+ overs)</i>")
        # Both picks make the cell, so these are named for the over they
        # produced rather than credited to one captain: an intent of Defensive
        # is the cheapest over on the board no matter what was bowled at it.
        head.append("Most productive over: " + _pair_line(judged[0]))
        head.append("Cheapest over: "
                    + _pair_line(min(judged, key=lambda p: p["rpo"])))
        head.append("Most wickets: "
                    + _pair_line(max(judged, key=lambda p: p["wpo"] or 0)))
    else:
        head.append(f"\n<i>No pairing has reached {MIN_PAIR_OVERS} overs yet — "
                    "the head-to-head grid needs a bigger sample to mean "
                    "anything.</i>")
    head.append("\n<i>This is what players actually did, not what the engine "
                "says they should. /matchhelp duel explains the picks.</i>")
    return "\n".join(head)


# A pairing is 1 of 25 cells; below this many overs the run rate is noise, and
# printing "Ultra vs Variation: 24.0 rpo" off two overs is worse than silence.
MIN_PAIR_OVERS = 8


def _pair_line(pair):
    bat, bowl = pair["pair"]
    b_emoji, b_label = _BAT_LABEL.get(bat, ("•", bat))
    w_emoji, w_label = _BOWL_LABEL.get(bowl, ("•", bowl))
    return (f"{b_emoji} {_esc(b_label)} vs {w_emoji} {_esc(w_label)}"
            f" — <b>{_num(pair['rpo'])}</b> rpo · {_num(pair['wpo'])} wkts/over "
            f"<i>({pair['overs']} ov)</i>")


# ════════════════════════════════════════════════════════════════════
# Keyboard
# ════════════════════════════════════════════════════════════════════

def _cb(view, owner, mode, scope, arg="", length=""):
    return SEP.join((CB, view, str(owner), mode, scope, arg, length))


#: Lengths offered as buttons. Custom matches run from 1 to 50 overs, and most
#: of those lengths have been played once.
MAX_LENGTH_BUTTONS = 4


def _keyboard(session, view, owner, mode, scope, arg="", length=""):
    rows = []
    real_mode, tour_only = None if mode == MODE_ALL else mode, scope == SCOPE_TOUR
    approaches = view == VIEW_APPROACH
    here, _, phase = arg.partition(":")
    phase = phase or "all"

    def button(label, on, to_view=view, to_mode=mode, to_scope=scope, to_arg=arg,
               to_length=length):
        return InlineKeyboardButton(label + ("•" if on else ""), callback_data=_cb(
            to_view, owner, to_mode, to_scope, to_arg, to_length))

    # Surfaces that have data, so the keyboard never offers an empty page. From
    # the approaches, a surface narrows that view instead of leaving it.
    played = (pitch_stats.played_pitches(session, real_mode) if approaches else
              pitch_stats.played_pitches(session, real_mode, tour_only, length))
    # Named, not icon-only: two pairs of surfaces share a family icon
    # (Dusty/Dry are both turners, Even/Hard both true tracks), and a row of
    # seven squares where two pairs look identical is a guessing game.
    pitches = [button(f"{_icon(p)} {p}", view != VIEW_HOME and here == p,
                      to_view=VIEW_APPROACH if approaches else VIEW_PITCH,
                      to_arg=f"{p}:{phase}" if approaches else p) for p in played]
    if approaches and here:
        pitches.append(button("All pitches", False, to_arg=f":{phase}"))
    rows += [pitches[n:n + 3] for n in range(0, len(pitches), 3)]

    if approaches:
        rows.append([button(_PHASE_BUTTON[p], p == phase, to_arg=f"{here}:{p}")
                     for p in _PHASE_ORDER])

    rows.append([
        button("🏟 Overview", view == VIEW_HOME, to_view=VIEW_HOME, to_arg=""),
        button("🎯 Approaches", approaches, to_view=VIEW_APPROACH,
               to_arg=f"{here if view != VIEW_HOME else ''}:{phase}"),
    ])

    if not approaches:
        keys = [key for key, _ in pitch_stats.lengths(session, real_mode, tour_only)]
        shown = keys[:MAX_LENGTH_BUTTONS]
        if length in keys and length not in shown:
            shown[-1] = length
        if shown and shown != [length]:
            rows.append([button(pitch_stats.length_label(key), key == length,
                                to_length=key) for key in shown])

    rows.append([button(label, mode == key, to_mode=key) for key, label in (
        (MODE_ALL, "Both"), (pitch_stats.MODE_LETSPLAY, "Lets Play"),
        (pitch_stats.MODE_CHALLENGE, "League"))])

    last = []
    if not approaches:
        last.append(button("📋 All matches" if tour_only else "🏆 Tournaments only", False,
                           to_scope=SCOPE_ALL if tour_only else SCOPE_TOUR))
    last.append(button("❌ Close", False, to_view="close", to_arg=""))
    rows.append(last)
    return InlineKeyboardMarkup(rows)


def _render(session, view, owner, mode, scope, arg="", length=""):
    """``(text, keyboard)`` for one view."""
    length = _length_of(session, mode, scope, length)
    if view == VIEW_PITCH and arg:
        text = _pitch_text(session, arg, mode, scope, length)
    elif view == VIEW_APPROACH:
        pitch, _, phase = arg.partition(":")
        text = _approach_text(session, pitch or None, mode, phase or "all")
    else:
        view, arg = VIEW_HOME, ""
        text = _home_text(session, mode, scope, length)
    return text, _keyboard(session, view, owner, mode, scope, arg, length)


# ════════════════════════════════════════════════════════════════════
# Handlers
# ════════════════════════════════════════════════════════════════════

_ARG_ALIASES = {"approach": VIEW_APPROACH, "approaches": VIEW_APPROACH,
                "duel": VIEW_APPROACH, "app": VIEW_APPROACH}


def _pitch_named(token):
    """The surface a word means: its name, or a start only one of them has."""
    found = [p for p in pitch_registry.PITCHES if p.lower().startswith(token)]
    return found[0] if len(found) == 1 else None


def _length_named(token):
    """The length key a word means, or ``None``: odi, hundred, t10, 10, 10ov."""
    if token in ("hundred", "the100", "100"):
        return pitch_stats.length_key("The100", 20)
    if token == "odi":
        return pitch_stats.length_key("ODI", ODI_OVERS)
    overs, _rest, _error = extract_overs_arg([token])
    return pitch_stats.length_key(ball_format_for_overs(overs), overs) if overs else None


def _parse_args(args):
    """``(view, arg, mode, length, words nobody knows)`` from a typed command."""
    pitch, approaches, mode, length, unknown = "", False, MODE_ALL, "", []
    for raw in args or []:
        token = str(raw).strip().lower()
        if token in ("lp", "letsplay"):
            mode = pitch_stats.MODE_LETSPLAY
        elif token in ("cl", "cipl", "league", "challenge"):
            mode = pitch_stats.MODE_CHALLENGE
        elif token in _ARG_ALIASES:
            approaches = True
        elif token and _length_named(token):
            length = _length_named(token)
        elif token and _pitch_named(token):
            pitch = _pitch_named(token)
        elif token:
            unknown.append(str(raw))
    if approaches:
        return VIEW_APPROACH, f"{pitch}:all", mode, length, unknown
    return VIEW_PITCH if pitch else VIEW_HOME, pitch, mode, length, unknown


async def pitchstats_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/pitchstats [pitch] [approaches] [lp|cl] [t10|odi|…] — real pitch numbers."""
    tg = update.effective_user
    view, arg, mode, length, unknown = _parse_args(context.args)

    session = get_session()
    try:
        text, keyboard = _render(session, view, tg.id, mode, SCOPE_ALL, arg, length)
    except Exception:
        logger.exception("/pitchstats failed")
        await update.message.reply_text("⚠️ Could not load pitch stats.")
        return
    finally:
        session.close()
    if unknown:
        text = (f"❓ I don't know “{_esc(' '.join(unknown)[:40])}”. "
                f"Pitches: {', '.join(pitch_registry.PITCHES)}.\n\n{text}")

    sent = await update.message.reply_text(
        text, parse_mode="HTML", reply_markup=keyboard,
        disable_web_page_preview=True)
    try:
        schedule_button_timeout(context, sent.chat_id, sent.message_id,
                                delay_seconds=600)
    except Exception:
        pass


async def pitchstats_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """``pst|<view>|<owner>|<mode>|<scope>|<arg>|<length>``

    Cards sent before lengths existed have no last part.
    """
    q = update.callback_query
    try:
        _, view, owner, mode, scope, arg, *rest = q.data.split(SEP)
        length = rest[0] if rest else ""
        owner_tg = int(owner)
    except (IndexError, ValueError):
        await q.answer("Invalid")
        return
    if q.from_user.id != owner_tg:
        await q.answer("Open your own with /pitchstats", show_alert=True)
        return

    if view == "close":
        await q.answer("Closed")
        try:
            await q.edit_message_text(
                "🏟 <i>Pitch stats closed. /pitchstats anytime.</i>",
                parse_mode="HTML")
        except Exception:
            pass
        return

    session = get_session()
    try:
        text, keyboard = _render(session, view, owner_tg, mode, scope, arg, length)
    except Exception:
        logger.exception("/pitchstats callback failed (%s)", q.data)
        await q.answer("⚠️ Could not load that view.", show_alert=True)
        return
    finally:
        session.close()
    await q.answer()
    try:
        await q.edit_message_text(text, parse_mode="HTML", reply_markup=keyboard,
                                  disable_web_page_preview=True)
    except Exception:
        # Telegram rejects an edit that changes nothing — tapping the view you
        # are already on is not an error worth logging.
        pass
