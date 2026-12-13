"""HitFest 2.0 — ranked rating mathematics (Topic 29).

Pure, DB-free. The service layer (``hitfest_service.apply_ranked``) builds the
inputs from committed fact rows + the RP ledger and persists the outputs; this
module only computes division bands and per-battle RP deltas, so the rating
algorithm can be validated by long-term behavioural simulation rather than by
asserting arbitrary fixed numbers.

Design (a fair multiplayer rating):
  * **Multiplayer Elo.** Every manager is scored pairwise against every other
    manager in the lobby. The pairwise *expected* result is the logistic of the
    RP difference; the *actual* result is 1 for finishing above the opponent,
    0.5 for a shared finish, 0 for finishing below (by FINISHING POSITION, not by
    outright battle win). A manager's delta is ``K · familiarity ·
    lobby_scale · mean_over_opponents(actual − expected)``.
  * **Provisional vs established.** A manager with fewer than
    ``PROVISIONAL_BATTLES`` ranked battles uses a larger ``K`` so a new rating
    converges quickly, then settles to the established ``K`` for stability.
  * **Lobby size.** A bigger lobby is a more informative result, so the delta is
    scaled up mildly (bounded), while the per-opponent mean keeps a huge lobby
    from paying out disproportionately.
  * **Anti-farming (familiarity).** The service passes a ``familiarity`` factor
    in ``(0, 1]`` that shrinks gains for a manager whose recent opponents are the
    same few people — so repeatedly beating one weak/colluding opponent tends to
    nothing. Elo itself already drives *beating a far-weaker opponent* toward a
    near-zero delta (expected ≈ 1), which this compounds.
  * **Floors.** RP never drops below ``RP_FLOOR``; the eligibility gates
    (Classic + ranked + manual + ≥2 distinct managers + completed + not already
    in the ledger) live in the service, not here.
"""

# ── Divisions (Topic 29) ──────────────────────────────────────────────────────
# (floor_inclusive, name). The last band has no ceiling.
DIVISIONS = [
    (0, "Bronze"),
    (500, "Silver"),
    (1000, "Gold"),
    (1500, "Diamond"),
    (2000, "Master"),
    (2500, "Legend"),
    (3000, "Immortal"),
]

RP_FLOOR = 0
START_RP = 0                       # a new manager enters at the Bronze floor and climbs
PROVISIONAL_BATTLES = 10           # ranked battles before a rating is "established"
K_PROVISIONAL = 64                 # fast convergence while provisional
K_ESTABLISHED = 24                 # steady once established
_LOBBY_SCALE_MAX = 1.3             # a big lobby moves RP a little more (bounded)
_LOBBY_SCALE_STEP = 0.05
_ELO_SCALE = 400.0                 # standard Elo logistic scale


def division(rp):
    """The division name for a rating."""
    rp = int(rp or 0)
    name = DIVISIONS[0][1]
    for floor, label in DIVISIONS:
        if rp >= floor:
            name = label
        else:
            break
    return name


def division_index(rp):
    """0-based band index (Bronze=0 … Immortal=6), for progress displays."""
    idx = 0
    for i, (floor, _label) in enumerate(DIVISIONS):
        if int(rp or 0) >= floor:
            idx = i
        else:
            break
    return idx


def next_division_floor(rp):
    """The RP needed to reach the next division, or ``None`` at the top band."""
    rp = int(rp or 0)
    for floor, _label in DIVISIONS:
        if rp < floor:
            return floor
    return None


def k_factor(provisional):
    return K_PROVISIONAL if provisional else K_ESTABLISHED


def _expected(rp_self, rp_other):
    return 1.0 / (1.0 + 10 ** ((rp_other - rp_self) / _ELO_SCALE))


def _lobby_scale(n):
    """Mild, bounded bonus for larger lobbies (n managers)."""
    if n <= 2:
        return 1.0
    return min(_LOBBY_SCALE_MAX, 1.0 + _LOBBY_SCALE_STEP * (n - 2))


def _actual(rank_self, rank_other):
    if rank_self < rank_other:     # a lower finishing position is better
        return 1.0
    if rank_self == rank_other:
        return 0.5                 # a shared finish counts as a half
    return 0.0


def rank_deltas(entries):
    """Per-manager RP deltas (ints) for one ranked battle.

    ``entries`` is a list of dicts, one per manager, each with:
      * ``manager_id``
      * ``rank``        — finishing position (1 = best; ties share a rank)
      * ``rp``          — current rating
      * ``provisional`` — bool (uses the larger K while True)
      * ``familiarity`` — float in (0, 1], the anti-farming damping (default 1.0)

    Returns ``{manager_id: delta_int}``. With fewer than two managers nobody is
    rated (``{}``) — a solo/duplicate lobby earns no RP.
    """
    uniq = []
    seen = set()
    for e in entries or []:
        mid = e.get("manager_id")
        if mid in seen:
            continue
        seen.add(mid)
        uniq.append(e)
    n = len(uniq)
    if n < 2:
        return {}
    scale = _lobby_scale(n)
    out = {}
    for i, e in enumerate(uniq):
        rp_i = int(e.get("rp") or 0)
        rank_i = int(e.get("rank") or 0)
        total = 0.0
        for j, f in enumerate(uniq):
            if i == j:
                continue
            exp = _expected(rp_i, int(f.get("rp") or 0))
            act = _actual(rank_i, int(f.get("rank") or 0))
            total += (act - exp)
        mean = total / (n - 1)
        k = k_factor(bool(e.get("provisional")))
        fam = e.get("familiarity")
        fam = 1.0 if fam is None else max(0.0, min(1.0, float(fam)))
        raw = k * fam * scale * mean
        # Round away from zero so a genuine (non-zero) edge always moves the
        # rating by at least a point until the ratings truly converge.
        delta = int(raw + (0.5 if raw >= 0 else -0.5))
        out[e.get("manager_id")] = delta
    return out


def apply_floor(rp):
    return max(RP_FLOOR, int(rp or 0))
