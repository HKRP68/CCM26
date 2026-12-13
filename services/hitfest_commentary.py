"""HitFest 2.0 — contextual commentary library (Topic 21).

Pure, offline, deterministic: no Telegram, no database, no external AI API. A
large bank of factual, entertaining, **non-abusive** one-liners keyed by event
kind. Selection is deterministic in the committed delivery sequence so a given
committed ball always renders the same line — the one canonical message never
thrashes and there is no duplicate processing.

Optional CMU GIFs for MAJOR events are handled by the handler via the shared,
cooldown-protected :func:`services.event_media_service.fire_event_media`; this
module is text only.
"""

# Lines may reference {scorer}, {bowler}, {manager}, {rival}, {runs}, {balls},
# {n}, {record} — all optional; missing placeholders degrade gracefully.
COMMENTARY = {
    "six": [
        "🚀 {scorer} has sent that into another postcode!",
        "💥 Cricket has left the chat!",
        "🔥 Maximum! {scorer} is dealing only in sixes.",
        "🛰 That has gone into orbit — SIX!",
        "💣 {scorer} clears the rope like it owes them money.",
        "🎆 Launched! The crowd is on its feet.",
    ],
    "four": [
        "🏏 FOUR! {scorer} finds the gap perfectly.",
        "✨ Beautifully timed — races away to the fence.",
        "📏 Four more. {scorer} is middling everything.",
        "🔨 Cracked away — not a fielder in sight.",
        "🎯 Placement over power — classy four.",
    ],
    "nine": [
        "🎆 NINE! Street rules, pure carnage from {scorer}!",
        "💥 A NINE?! {scorer} is playing a different sport.",
        "🤯 Nine runs off one ball — only in HitFest!",
    ],
    "wicket": [
        "💀 All that confidence, gone in one delivery!",
        "☝️ Got him! {scorer} has to walk back.",
        "🧱 Timber! The stumps are rearranged.",
        "😵 Huge wicket — {bowler} strikes at the worst time.",
        "🪦 And that is the end of that little cameo.",
    ],
    "dot": [
        "⚫ Dot ball. The pressure keeps building.",
        "🧤 No run — tidy stuff from {bowler}.",
        "⛔ Beaten! Nothing off that one.",
        "😤 A maiden intention — {bowler} holds firm.",
    ],
    "extra": [
        "➕ Extra runs — every single one counts tonight.",
        "🎁 A gift from the bowler, bonus runs on offer.",
        "📨 Wayward — and the batting side will take it.",
    ],
    "free_hit": [
        "🆓 FREE HIT — swing for the hills, nothing to lose!",
        "🎯 Can't be bowled or caught out here. Go big!",
        "🪂 A free one coming up — time to cash in.",
    ],
    "boundary_streak": [
        "🔥 Boundary after boundary! {bowler} is having a nightmare!",
        "🌋 The boundaries keep coming — {scorer} is unstoppable!",
        "⚡ Back-to-back-to-back — absolute carnage!",
        "🚨 Someone stop {scorer} — this is getting silly!",
    ],
    "personal_best": [
        "📈 That is a new personal best for {scorer}!",
        "🏅 {scorer} has never scored this many — a career-best knock!",
        "⭐ New heights! {scorer} tops their own record.",
    ],
    "rivalry": [
        "🤺 {manager} answers {rival} — this one is personal!",
        "🔥 The rivalry heats up: {manager} chasing down {rival}!",
        "😠 {manager} is not letting {rival} have the last word.",
    ],
    "record": [
        "📚 Record books, meet {scorer}!",
        "🏆 A HitFest record tumbles tonight!",
        "🧨 History made — that is a new all-time mark!",
    ],
    "final_ball": [
        "⏱ Final ball — everything rides on this delivery!",
        "🎬 Last chance: {manager} needs something special.",
        "🫣 One ball left. Hold your breath.",
    ],
    "new_leader": [
        "👑 {manager} has taken over the stadium!",
        "🚨 New leader! {manager} surges to the summit.",
        "📊 Reshuffle at the top — {manager} leads the way.",
    ],
    "perfect_over": [
        "💯 A PERFECT over — nothing wasted!",
        "🔥 Flawless from {manager} — maximum damage done.",
        "🎯 Textbook destruction — the perfect over!",
    ],
}


class _SafeDict(dict):
    def __missing__(self, key):          # leave unknown placeholders readable
        return ""


def _fmt(template, fields):
    try:
        return template.format_map(_SafeDict(fields or {})).replace("  ", " ").strip()
    except Exception:
        return template


def kinds():
    return tuple(COMMENTARY.keys())


def line(kind, seq=0, **fields):
    """A deterministic commentary line for ``kind`` (empty for an unknown kind).

    ``seq`` is the committed delivery sequence (or any stable integer): the same
    ``(kind, seq)`` always returns the same phrase, so re-rendering the one
    canonical message never changes the line. ``fields`` fill the placeholders.
    """
    bank = COMMENTARY.get(kind)
    if not bank:
        return ""
    return _fmt(bank[int(seq) % len(bank)], fields)
