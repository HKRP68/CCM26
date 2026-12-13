"""HitFest 2.0 game-mode registry (Topic 6).

A small, declarative registry so modes own their own parameters and policy
without branching logic scattered across the engine. Each entry maps a stable
key to the engine parameters already supported (``mode`` ∈ classic/street,
``overs`` = number of Super Over rounds) plus declared policy fields that later
topics fill in. Built-in formats are enabled; experimental modes are declared
but **disabled** until validated, so they never appear in the menu or start a
battle by accident.

Standard HitFest (every built-in) is six legal balls and two wickets per round
(⇒ three elite batsmen), AI-controlled elite bowling, highest score wins.
"""

# key → declaration. `menu` is the branded button label; `mode`/`overs` are the
# engine params; policy fields are declared for later topics and default to the
# Super Over rules shared by all built-ins.
_BASE = dict(wickets=2, legal_balls=6, batsmen=3, cumulative=True,
             scoring="runs", elimination=None, tie="countback", reward="podium",
             ranking="runs", arcade=False, rotate_order=False, enabled=False)


def _mode(**kw):
    d = dict(_BASE)
    d.update(kw)
    return d


MODES = {
    # ── Built-in formats (enabled) ──────────────────────────────────────
    "super_over": _mode(label="⚡ Super Over", menu="⚡ Super Over — 1 Over",
                        tagline="One over. Maximum destruction.",
                        mode="classic", overs=1, enabled=True),
    "power_bash": _mode(label="💥 Power Bash", menu="💥 Power Bash — 2 Overs",
                        mode="classic", overs=2, enabled=True),
    "boundary_blitz": _mode(label="🔥 Boundary Blitz", menu="🔥 Boundary Blitz — 3 Overs",
                            mode="classic", overs=3, rotate_order=True, enabled=True),
    "street_mayhem": _mode(label="🛣 Street Mayhem", menu="🛣 Street Mayhem — 5 Overs",
                           mode="street", overs=5, arcade=True, enabled=True),
    # ── Experimental modes (declared, disabled until validated) ─────────
    "last_man_standing": _mode(label="Last Man Standing", mode="classic", overs=1,
                               elimination="per_round"),
    "knockout": _mode(label="Knockout Battle", mode="classic", overs=1,
                      elimination="bracket"),
    "king_of_the_hill": _mode(label="King of the Hill", mode="classic", overs=1,
                              elimination="challenger"),
    "duo": _mode(label="Duo Battle", mode="classic", overs=2, scoring="pair"),
    "target_crusher": _mode(label="Target Crusher", mode="classic", overs=1,
                            scoring="target"),
    "rivalry": _mode(label="Rivalry Battle", mode="classic", overs=1, ranking="h2h"),
    "six_or_nothing": _mode(label="Six or Nothing", mode="street", overs=1,
                            scoring="boundaries_only"),
    "mega": _mode(label="Mega HitFest", mode="classic", overs=3, cumulative=True),
    "solo_practice": _mode(label="Solo Practice", mode="classic", overs=1,
                           reward=None, ranking=None),
    "surprise": _mode(label="Surprise Battle", mode="classic", overs=1),
}

# Order of enabled built-ins in the /hitfest menu.
MENU_ORDER = ("super_over", "power_bash", "boundary_blitz", "street_mayhem")

# Formats that count toward ranked RP (Topic 29): the standardized Classic
# formats only. Street Mayhem uses arcade power mechanics and every experimental
# mode is disabled, so neither earns RP — they still play and count in general
# records, just not on the ranked ladder (ranked needs standardized rules).
RANKED_FORMATS = ("super_over", "power_bash", "boundary_blitz")


def get(key):
    """The mode declaration for ``key``, or ``None``."""
    return MODES.get(key)


def is_enabled(key):
    return bool((MODES.get(key) or {}).get("enabled"))


def menu_modes():
    """``(key, decl)`` pairs for the enabled built-in formats, in menu order."""
    return [(k, MODES[k]) for k in MENU_ORDER if is_enabled(k)]


def params(key):
    """``(mode, overs)`` engine parameters for an enabled mode, else ``None``."""
    decl = MODES.get(key)
    if not decl or not decl.get("enabled"):
        return None
    return decl["mode"], decl["overs"]


def ranked_eligible(key):
    """Whether a format counts toward ranked RP (standardized Classic only)."""
    return key in RANKED_FORMATS
