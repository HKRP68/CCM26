"""HitFest 2.0 optional Arcade power cards (Topic 35).

An **isolated experimental ruleset**, disabled by default and admin-enablable,
**never** available in Ranked. Six cards, each with a bounded, one-shot effect
applied to the **already-sampled** delivery outcome — the shared ball engine is
never asked to re-sample, so standard (power-cards-off) resolution is
byte-identical. Because a card can alter wickets / runs and so the battle result,
any battle in which a card was used is flagged ``modified`` and its stat rows are
**quarantined from every standard/ranked/championship record**.

Cards (equal allowance per participant, no paid advantages):

  * **Double Impact** (pre-ball) — the next scoring ball's runs are doubled,
    capped at :data:`DOUBLE_CAP`.
  * **Extra Life** (armed) — negate the next wicket, once (survive as a dot).
  * **Perfect Read** (pre-ball) — read the ball: the next scoring shot is bumped
    one run-bucket up (bounded single step).
  * **Power Surge** (pre-over) — for the rest of this over, a 1 or 2 off a scoring
    ball may be promoted to a four (bounded probability).
  * **Wild Card** (pre-ball) — a random *beneficial* bounded effect on the next
    ball (one of the above pre-ball effects, chosen deterministically).
  * **Ice Man** (pre-over) — cool under pressure: negate the first wicket in this
    over, once.

Pure: no Telegram, no database, no state mutation beyond the card-state dict it
is handed. Safe to unit test.
"""

ALLOWANCE_DEFAULT = 3            # max total activations per participant per battle
DOUBLE_CAP = 12                 # a doubled six is 12 — the bounded ceiling
SURGE_PROMOTE_P = 0.5           # bounded chance Power Surge lifts a 1/2 to a four

# key → (label, one-line description, timing). timing ∈ {"ball", "over"}.
CARDS = {
    "double_impact": ("💥 Double Impact", "Next scoring ball's runs doubled (max 12).", "ball"),
    "extra_life":    ("❤️ Extra Life", "Survive your next wicket, once.", "ball"),
    "perfect_read":  ("👁 Perfect Read", "Read it — next scoring shot bumps up one.", "ball"),
    "power_surge":   ("⚡ Power Surge", "This over: ones and twos may become fours.", "over"),
    "wild_card":     ("🎲 Wild Card", "A random beneficial boost on the next ball.", "ball"),
    "ice_man":       ("🧊 Ice Man", "Ice-cold: survive the first wicket this over.", "over"),
}
ORDER = ("double_impact", "extra_life", "perfect_read", "power_surge",
         "wild_card", "ice_man")

# The one-step run-bucket ladder used by Perfect Read / Wild Card (bounded).
_BUMP = {0: 1, 1: 2, 2: 4, 3: 4, 4: 6, 6: 6}


def label(card):
    return CARDS.get(card, (card, "", "ball"))[0]


def description(card):
    return CARDS.get(card, ("", "", "ball"))[1]


def timing(card):
    return CARDS.get(card, ("", "", "ball"))[2]


def is_card(card):
    return card in CARDS


def new_state():
    """A fresh per-manager card-state dict (the equal hand is all six, one-shot
    each, up to ``ALLOWANCE_DEFAULT`` total activations)."""
    return {"used": [], "pending": None, "armed_life": False,
            "surge_round": None, "iceman_round": None, "iceman_saved": False}


def remaining(cs, allowance=ALLOWANCE_DEFAULT):
    """How many more activations this participant may make."""
    return max(0, int(allowance) - len(cs.get("used") or []))


def can_activate(cs, card, *, allowance=ALLOWANCE_DEFAULT):
    """Whether ``card`` may be activated now: a real card, not already used
    (one-shot), and within the equal allowance. No duplicate activation."""
    if not is_card(card):
        return False
    used = cs.get("used") or []
    if cs.get("pending") and timing(card) == "ball" and card != "extra_life":
        return False
    if card in used:
        return False
    return len(used) < int(allowance)


def activate(cs, card, *, round_idx, allowance=ALLOWANCE_DEFAULT):
    """Arm ``card`` for ``cs`` (mutates ``cs``). Returns True on success, False if
    it cannot be activated (unknown / already used / allowance spent). One-shot:
    the card is added to ``used`` so it can never be activated twice."""
    if not can_activate(cs, card, allowance=allowance):
        return False
    if card == "extra_life":
        cs["armed_life"] = True
    elif card == "power_surge":
        cs["surge_round"] = int(round_idx)
    elif card == "ice_man":
        cs["iceman_round"] = int(round_idx)
        cs["iceman_saved"] = False
    else:                                   # pre-ball cards queue for the next ball
        cs["pending"] = card
    cs.setdefault("used", []).append(card)
    return True


def _bump_runs(runs):
    return _BUMP.get(int(runs), int(runs))


def apply(cs, oc, *, round_idx, rng):
    """Apply any armed/pending card effects to an already-sampled outcome ``oc``
    (a dict with ``type`` ∈ run/wicket/extra and ``runs``). Mutates ``cs`` to
    consume one-shot effects. Returns ``(modified_oc, fired, raw_runs)`` where
    ``fired`` is the list of card keys that took effect and ``raw_runs`` is the
    pre-card run value. Never re-samples the engine; never creates a wicket or an
    extra; only negates a wicket (Extra Life / Ice Man) or lifts runs within the
    documented bounds."""
    oc = dict(oc)
    raw_runs = int(oc.get("runs") or 0)
    fired = []
    is_wicket = (oc.get("type") == "wicket") or bool(oc.get("batter_out"))

    if is_wicket:
        # A pre-ball card queued for a ball that turned out to be a wicket is
        # spent (clear timing — it was declared for "the next ball").
        cs["pending"] = None
        if cs.get("armed_life"):
            cs["armed_life"] = False
            fired.append("extra_life")
            return _survive(oc), fired, raw_runs
        if cs.get("iceman_round") == round_idx and not cs.get("iceman_saved"):
            cs["iceman_saved"] = True
            fired.append("ice_man")
            return _survive(oc), fired, raw_runs
        return oc, fired, raw_runs

    if oc.get("type") != "run":
        # Extras etc. are untouched; a pre-ball card waits for a scoring ball?
        # No — it was declared for the next DELIVERY; an extra consumes it too,
        # except a wide/no-ball does not count as the ball. Keep pending through
        # a non-legal extra so the card still lands on the next real ball.
        if not oc.get("legal", True):
            pass                            # wide/no-ball: keep pending armed
        return oc, fired, raw_runs

    runs = raw_runs
    pending = cs.get("pending")
    if pending:
        cs["pending"] = None
        eff = pending
        if eff == "wild_card":
            eff = rng.choice(("double_impact", "perfect_read", "extra_life"))
        if eff == "double_impact" and runs > 0:
            runs = min(runs * 2, DOUBLE_CAP)
            fired.append(pending)
        elif eff == "perfect_read":
            bumped = _bump_runs(runs)
            if bumped != runs:
                runs = bumped
                fired.append(pending)
        elif eff == "extra_life":
            # Wild Card drew a defensive card on a non-wicket ball: arm it instead
            # of wasting it (still one-shot, already counted in ``used``).
            cs["armed_life"] = True
            fired.append(pending)

    if cs.get("surge_round") == round_idx and runs in (1, 2):
        if rng.random() < SURGE_PROMOTE_P:
            runs = 4
            if "power_surge" not in fired:
                fired.append("power_surge")

    if runs != raw_runs:
        oc["runs"] = runs
    return oc, fired, raw_runs


def _survive(oc):
    """Turn a sampled wicket into a survived dot (no run), clearing the dismissal
    flags so downstream bookkeeping does not record an out."""
    oc = dict(oc)
    if oc["type"] != "extra":
        oc["type"] = "run"
        oc["runs"] = 0
    oc["batter_out"] = False
    oc.pop("wicket_type", None)
    oc.pop("how", None)
    return oc


def battle_used_any(state):
    """True when any participant used a power card in this battle (→ the battle's
    records are ``modified`` and quarantined from standard stats)."""
    for p in state.get("players") or []:
        if (p.get("cards") or {}).get("used"):
            return True
    return False
