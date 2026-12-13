"""HitFest 2.0 — Telegram poll specs & resolution (Topic 18).

Pure helpers: no Telegram, no database, no state mutation. The handler turns a
spec into a real ``bot.send_poll`` and feeds the aggregate option counts from
``bot.stop_poll`` back into :func:`resolve`.

Design decisions (confirmed this batch):
  * **Aggregate-at-close.** The crowd's champion is read ONCE, from the
    aggregate per-option ``voter_count`` at poll close — no per-user vote
    tracking. Per-user prediction statistics would need the bot to receive
    ``poll_answer`` updates (``allowed_updates`` in ``bot.py``), a bot-wide
    change that is intentionally out of scope; the poll is therefore anonymous.
  * **Never late predictions.** The handler stops the poll before the first
    competitive delivery, so a closed poll's counts are final.
  * **No betting / wagering** — a prediction poll only, mapped to manager names.

Telegram limits honoured here: a poll needs 2–10 options and each option is at
most 100 characters. A lobby outside 2–10 managers is **not** pollable
(``prediction_spec`` returns ``None``); the handler reports that in the card
rather than sending an invalid or oversized poll.
"""

# Telegram allows 2..10 poll options. HitFest's default max lobby is 10, so a
# full standard lobby maps one option per manager with no truncation needed.
MIN_OPTIONS = 2
MAX_OPTIONS = 10
OPTION_CHARS = 100          # Telegram per-option text limit
QUESTION_CHARS = 300        # Telegram poll-question limit


def _option_label(name):
    name = (name or "Manager").strip() or "Manager"
    return name[:OPTION_CHARS]


def prediction_spec(state, battle_id):
    """Winner-prediction poll spec, or ``None`` when the lobby can't be polled.

    Returns ``{question, options, option_tgs}`` where ``options[i]`` is the
    manager-name label a voter sees and ``option_tgs[i]`` is that manager's
    Telegram id (the option→manager map the handler persists). Duplicate
    participants (defensive) collapse to one option.
    """
    players = state.get("players") or []
    options, option_tgs, seen = [], [], set()
    for p in players:
        tg = p.get("tg")
        if tg in seen:
            continue
        seen.add(tg)
        options.append(_option_label(p.get("name")))
        option_tgs.append(tg)
    if not (MIN_OPTIONS <= len(options) <= MAX_OPTIONS):
        return None
    question = f"🔮 WHO WILL WIN HITFEST #{battle_id}?"[:QUESTION_CHARS]
    return dict(question=question, options=options, option_tgs=option_tgs)


def resolve(option_tgs, counts):
    """Resolve the crowd's champion from aggregate per-option vote counts.

    ``counts[i]`` is the ``voter_count`` of ``option_tgs[i]`` at close. Returns
    ``{winner_tgs, top, counts}``; a tie yields every top manager (``winner_tgs``
    is a list), and zero votes yields no winner (empty list) — never a fabricated
    pick.
    """
    counts = [int(c or 0) for c in (counts or [])]
    option_tgs = list(option_tgs or [])
    n = min(len(option_tgs), len(counts))
    option_tgs, counts = option_tgs[:n], counts[:n]
    top = max(counts) if counts else 0
    winners = [tg for tg, c in zip(option_tgs, counts) if c == top] if top > 0 else []
    return dict(winner_tgs=winners, top=top, counts=counts)


def post_battle_spec(state, battle_id):
    """The single optional post-battle community poll (rematch). Not mapped to
    managers; left open for the community (no close/scoring). One poll only — the
    documented default of exactly one pre-battle and one post-battle poll."""
    question = f"🔁 Rematch HitFest #{battle_id}?"[:QUESTION_CHARS]
    return dict(question=question,
                options=["🔥 Yes — run it back!", "✋ No — we're done"],
                option_tgs=[])


def format_vote_spec(battle_id, formats):
    """Topic 37 'Vote Format' community poll — which format to run the rematch in.

    ``formats`` is an ordered list of ``(key, label)`` for the enabled modes; the
    poll options map 1:1 to ``option_keys`` so a resolved vote seeds the rematch
    default. ``None`` when there aren't enough options for a valid Telegram poll.
    """
    formats = list(formats or [])[:MAX_OPTIONS]
    if len(formats) < MIN_OPTIONS:
        return None
    return dict(question=f"🗳️ Which format next? (HitFest #{battle_id})"[:QUESTION_CHARS],
                options=[_option_label(lbl) for _, lbl in formats],
                option_keys=[k for k, _ in formats])
