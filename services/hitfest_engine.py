"""Pure HitFest state transitions. Never writes official match data."""
import math
import random

FORMATS = (1, 2, 3, 5)
# Supported HitFest controls — every one maps to a real engine ShotType /
# bowling_service.AVAILABLE_SHOTS. Flick is included (Topic 12) so a Yorker has a
# cricketingly suitable answer.
SHOTS = ("Defend", "Drive", "Cut", "Pull", "Flick", "Sweep", "Loft", "Slog")
# ── Ball-by-ball turn timing (Topic 14) ──────────────────────────────────────
# Each committed deadline is a per-DELIVERY clock, never a whole-over one: a
# single missed ball auto-plays only that ball, not the rest of the over.
READY_SECONDS = 30      # ready check
PREP_SECONDS = 40       # turn preparation — the first ball of a manager's over
SHOT_SECONDS = 40       # manual shot selection, every subsequent delivery
TURN_SECONDS = 30       # legacy per-over fallback for v1/v2 records (no innings)
# After this many CONSECUTIVE timeout misses a manager is AFK; the sweeper may
# fast-forward their remaining deliveries (still one ball at a time, each marked
# auto-played) instead of waiting a full shot clock. Configurable by the caller.
AFK_MISSES = 3
MAX_AUTOPLAY = 5


def shot_seconds(state):
    try:
        return max(10, min(60, int(state.get("shot_seconds", SHOT_SECONDS))))
    except (TypeError, ValueError):
        return SHOT_SECONDS


def autoplay_used(p):
    # Count attempts, including extras and historical voluntary auto-play.
    return max(int(p.get("timeouts", 0)), sum(1 for d in p.get("deliveries", [])
               if d.get("auto") or d.get("source") in ("auto", "timeout") or d.get("manual") is False))


def autoplay_left(p):
    return max(0, MAX_AUTOPLAY - autoplay_used(p))

MAX_PARTICIPANTS = 10
# HitFest 2.0: two wickets per round (was three in the preview).
WICKET_LIMIT = 2
# The preview ("legacy", schema v<2) used a three-wicket single-aggregate round.
# A 2.0 battle NEVER reinterprets a legacy three-wicket round as a two-wicket
# Super Over: legacy in-flight battles are not driven by this engine (the
# migration policy cancels them — see services/hitfest_migration.py), and a
# battle that pins an explicit state["wicket_limit"] is read back exactly.
LEGACY_WICKET_LIMIT = 3
MAX_EXTRA_DELIVERIES = 12
LEGAL_BALLS = 6
# v4 (Topic 23) adds per-round batting-order rotation and a legal-ball-indexed
# bowling-challenge pointer; readers tolerate older records (<4 keep their
# recorded order and total-delivery pointer).
SCHEMA_VERSION = 4
DEFAULT_PITCH = "Flat"

# ── HitFest 2.0 lifecycle state machine ──────────────────────────────────────
# Persistent, validated, idempotent transitions. Status codes are all <=16
# chars (the DB column is String(16)); the preview codes "setup",
# "registration", "active", "rewarding", "completed", "cancelled" are retained
# so pre-2.0 records stay valid. "active" is LIVE BATTLE, "rewarding" is REWARD
# DISTRIBUTION, "completed" is the terminal REMATCH-OR-CLOSED state. Reaching
# "results" is competitive completion: the global match-protection slot is freed
# there while the reward/award tail runs asynchronously, keyed by battle id.
LIFECYCLE = (
    "setup", "registration", "reg_closed", "allocation", "ready_check",
    "prediction", "batting_order", "active", "round_done", "results",
    "rewarding", "awards", "completed",
)
TERMINAL = ("completed", "cancelled", "expired")
ALLOWED = {
    "setup": {"registration", "cancelled"},
    "registration": {"reg_closed", "cancelled", "expired"},
    "reg_closed": {"allocation", "cancelled"},
    "allocation": {"ready_check", "cancelled"},
    "ready_check": {"prediction", "cancelled", "expired"},
    "prediction": {"batting_order", "cancelled"},
    "batting_order": {"active", "cancelled"},
    "active": {"active", "round_done", "results", "interrupted", "cancelled"},
    "round_done": {"active", "results", "interrupted", "cancelled"},
    "results": {"rewarding"},
    "rewarding": {"awards", "completed"},
    "awards": {"completed"},
    "interrupted": {"recovery", "cancelled"},
    "recovery": {"active", "results", "cancelled"},
    # Terminal states accept no outgoing transition.
    "completed": set(), "cancelled": set(), "expired": set(),
}
# Phases that free the global match-protection slot (competitive play is over).
COMPETITIVE_DONE = ("results", "rewarding", "awards", "completed")
# Async tail the sweeper keeps driving even after the slot is freed.
ASYNC_TAIL = ("results", "rewarding", "awards")


def can_transition(frm, to):
    """True when ``frm → to`` is a declared move, or an idempotent self-stay."""
    if frm == to:
        return True
    return to in ALLOWED.get(frm, set())


def participant(tg_id, user_id, name, joined_at=None):
    import time as _t
    # runs/balls/wickets/fours/sixes/nines are the manager's AGGREGATE across all
    # rounds (what standings, rewards and stats read). trio/order/rounds and the
    # transient state["innings"] carry the per-batsman Super Over detail (Topic
    # 13); superstar mirrors trio[0] for back-compat and the compact header.
    # manual = legal balls the manager played by choosing a shot themselves
    # (ranked rewards require enough of these); missed = CONSECUTIVE timeout
    # misses (drives AFK handling, reset by any manual shot); timeouts = the
    # cumulative count, so manual and automatic performance stay distinguishable.
    return dict(tg=tg_id, user=user_id, name=name, runs=0, bonus=0,
                balls=0, wickets=0, fours=0, sixes=0, nines=0, manual=0,
                missed=0, timeouts=0,
                deliveries=[], double_used=False, best_over=0, superstar=None,
                trio=None, order=None, rounds=[],
                joined_at=int(joined_at if joined_at is not None else _t.time()))


def total(p):
    return p["runs"] + p["bonus"]


def ranking_key(p):
    return (bool(p.get("forfeited")), -total(p), p["wickets"], -p["sixes"])


def standings(state):
    result = []
    previous = None
    rank = 0
    for i, p in enumerate(sorted(state["players"], key=ranking_key), 1):
        key = ranking_key(p)
        if key != previous:
            rank = max(4, i) if p.get("forfeited") else i
        result.append((rank, p))
        previous = key
    return result


def active(state):
    return state["players"][state["index"]]


def active_state_ok(state):
    """Topic 42: a cheap structural sanity check on a battle the sweeper is about
    to drive as live play. Returns False when the committed state is incomplete —
    the sweeper then routes the battle to ``interrupted`` (surfaced for admin
    recovery) rather than crashing on every tick or inventing a result. Tolerant
    of v1/v2 legacy records (which keep no ``innings``) and never raises."""
    try:
        players = state.get("players")
        if not isinstance(players, list) or not players:
            return False
        index = state.get("index")
        if not isinstance(index, int) or not (0 <= index < len(players)):
            return False
        if not isinstance(state.get("round"), int) or state["round"] < 0:
            return False
        if not isinstance(state.get("over"), list):
            return False
        return state.get("started") is not None
    except Exception:
        return False


def over_kind(state):
    if state["mode"] != "street":
        return "Normal"
    if state["overs"] == 5 and state["round"] == 0:
        return "Powerplay"
    if state["overs"] >= 3 and state["round"] == 1:
        return "Swing Ball"
    return "Normal"


def double_available(state):
    p = active(state)
    return (state["mode"] == "street" and not p["double_used"]
            and not state["over"] and over_kind(state) == "Normal")


def double_adjustment(runs):
    return runs if runs >= 10 else runs // 2 - runs


def allocate(state, seed):
    """SUPERSTAR ALLOCATION (Topics 9 + 13) — give each manager a real 92+ OVR
    batting **trio** (striker, non-striker, reserve; distinct real cricketers)
    and prepare the round's real 92+ AI bowlers. Deterministic for ``seed`` so
    recovery/re-render never reshuffle; the card snapshots persist in state so a
    later database rating edit cannot change a historical record.

    Real players only: if the 92+ pool cannot supply a valid trio-per-manager or
    the round bowlers, allocation is **blocked** (engine ``"blocked"`` + a
    shortfall report) and the lifecycle surfaces the configuration problem rather
    than ever allocating below 92. Idempotent.
    """
    from services import hitfest_players as P
    from services import hitfest_conditions as COND
    n_players = len(state["players"])
    n_rounds = state.get("overs", 1)
    # Topic 34: a battle condition may bias the 92+ bowler pick (pace/spin/death).
    # The bias never relaxes 92+ and never blocks allocation (pick_bowlers tops up
    # from the full 92+ pool), so the elite-pool guarantee is unchanged.
    role_bias = COND.effects(state.get("condition")).get("bowler_bias")
    trios, trio_short = P.pick_trios(n_players, seed)
    bowlers, bowl_short = P.pick_bowlers(max(1, n_rounds), seed, role_bias=role_bias)
    shortfall = {"trio": trio_short, "bowl": bowl_short}
    state["alloc_shortfall"] = shortfall
    state["alloc_seed"] = seed
    if trio_short or bowl_short or len(trios) < n_players or not bowlers:
        state["engine"] = "blocked"
        return "blocked", shortfall
    for i, p in enumerate(state["players"]):
        p["trio"] = trios[i]
        p["order"] = [0, 1, 2]           # striker, non-striker, reserve (reorderable)
        p["superstar"] = trios[i][0]     # display / back-compat
    state["bowlers"] = bowlers
    state["engine"] = "v4"
    return "v4", shortfall


def alloc_blocked(state):
    """True when the elite-pool allocation could not be satisfied (real players
    only). The caller cancels the battle and reports the configuration problem."""
    return state.get("engine") == "blocked"


def shortfall_report(state):
    """Admin-facing one-liner describing the 92+ pool shortfall, or ``None``."""
    sf = state.get("alloc_shortfall") or {}
    needs = []
    if sf.get("trio"):
        needs.append(f'{sf["trio"]} more distinct 92+ batting cricketer(s)')
    if sf.get("bowl"):
        needs.append(f'{sf["bowl"]} more 92+ bowler(s)')
    if not needs:
        return None
    return ("HitFest needs a larger elite pool: " + ", ".join(needs)
            + ". Add eligible 92+ OVR players, then start a new battle.")


# Holding windows for the pre-play phases (Topic 14 default ready check 30s).
PHASE_SECONDS = {"ready_check": READY_SECONDS, "prediction": 20}


def delivery_ticket(state, battle_id, revision, deadline):
    """Build the committed identity of the next delivery (Topic 14).

    Every delivery is uniquely identified by: battle id, round id, participant
    (the manager's DB user id), delivery sequence (battle-wide monotonic),
    state revision the controls were published at, the committed deadline, and
    the authorised manager (their Telegram id — the only id allowed to bat this
    delivery). Persisted in ``state["delivery"]`` when the controls go live so a
    shot can be validated against exactly the delivery it answered.
    """
    p = active(state)
    return dict(battle=battle_id, round=state.get("round", 0),
                participant=p.get("user"), manager=p.get("tg"),
                seq=state.get("delivery_seq", 0) + 1,
                revision=revision, deadline=deadline)


def is_afk(p, limit=AFK_MISSES):
    """True when a manager has missed ``limit`` consecutive deliveries to the
    clock (any manual shot resets the streak)."""
    return p.get("missed", 0) >= max(1, int(limit))


def set_batting_order(state):
    """Fair, randomised round-1 manager order (Topic 23). Seeded from the battle's
    allocation seed so Ranked is reproducible and auditable, and the order is
    persisted in state. Subsequent rounds rotate this base order (``finish_turn``)
    so batting-last — and knowing the live target last — is shared equally and no
    paid boost or reroll can bias it. Returns the ordered names."""
    seed = state.get("alloc_seed")
    rng = random.Random(seed) if seed is not None else random
    rng.shuffle(state["players"])
    return [p["name"] for p in state["players"]]


def order_rotated(state):
    """True when per-round batting-order rotation applies (v4+ records only)."""
    return int(state.get("v", 1)) >= SCHEMA_VERSION


def freeze(state):
    """Snapshot the final participants and ruleset as an immutable record once
    prediction voting has closed, before live play begins."""
    state["frozen"] = dict(
        players=[dict(tg=p["tg"], user=p["user"], name=p["name"]) for p in state["players"]],
        mode=state.get("mode"), overs=state.get("overs"),
        pitch=state.get("pitch", DEFAULT_PITCH), engine=state.get("engine", "legacy"),
        shot_seconds=shot_seconds(state), message_mode=state.get("message_mode", "minimal"))
    return state["frozen"]


def community_awards(state):
    """COMMUNITY AWARDS — PLACEHOLDER (awards topic): no extra accolades yet.
    Idempotent marker so the async tail can advance safely."""
    state["community_awards_done"] = True
    return state


# ── Per-round innings (Topic 13: proper Super Over, 3 batsmen) ────────────────

def _new_innings(p):
    """A fresh Super Over innings for one manager's trio: three batsmen, strike
    and non-strike set, the reserve waiting. Each round is a fresh innings."""
    order = p.get("order") or [0, 1, 2]
    bat = [dict(i=idx, runs=0, balls=0, fours=0, sixes=0, out=False, how=None)
           for idx in order]
    return dict(strike=0, non_strike=(1 if len(bat) > 1 else 0), next_in=2,
                bat=bat, legal=0, extras=0, runs=0, wkts=0)


def _striker_entry(state):
    inn = state.get("innings")
    return inn["bat"][inn["strike"]] if inn else None


def striker_card(state):
    """The live striker's real card for the active manager, or ``None``."""
    p = active(state)
    inn = state.get("innings")
    trio = p.get("trio")
    if not inn or not trio:
        return p.get("superstar")
    return trio[inn["bat"][inn["strike"]]["i"]]


def nonstriker_card(state):
    p = active(state)
    inn = state.get("innings")
    trio = p.get("trio")
    if not inn or not trio or inn["strike"] == inn["non_strike"]:
        return None
    return trio[inn["bat"][inn["non_strike"]]["i"]]


def _bowling_kind(style):
    """A BowlingType name for the prepared schedule (legacy-compatible); derived
    from the real bowler's style, never a fictional bowler."""
    from services.bowling_service import is_spinner
    return "LEG_SPIN" if is_spinner(style) else "FAST_RIGHT"


def start(state, now):
    # Keep the frozen batting (manager) order as the play order; only a direct
    # preview start (no lifecycle) shuffles.
    if not state.get("frozen"):
        random.shuffle(state["players"])
    state.update(round=0, index=0, over=[], double=False, started=now,
                 v=SCHEMA_VERSION)
    # Topic 44: self-documenting ruleset pin. A 2.0 battle records the ruleset it
    # ran under, so the record is read back under exactly those rules even if the
    # engine's defaults change later. over_done honours state["wicket_limit"] when
    # present. Legacy (preview) records carry no pin and are never driven here.
    state["wicket_limit"] = WICKET_LIMIT
    state["legal_balls"] = LEGAL_BALLS
    state["ruleset_v"] = SCHEMA_VERSION
    state.setdefault("engine", "legacy")
    # Topic 34: a committed battle condition sets the effective pitch for the
    # whole battle (one source of truth — allocate/start/resolve all read
    # state["pitch"]) and may bias the prepared pace lengths. The condition was
    # chosen + persisted before allocation; applying its pitch here keeps the
    # record self-contained. No condition → the default flat deck, unchanged.
    from services import hitfest_conditions as COND
    from services import super_over_auto_choices as C
    from services.bowling_service import get_delivery_options
    eff = COND.effects(state.get("condition"))
    if eff.get("pitch"):
        state["pitch"] = eff["pitch"]
    state.setdefault("pitch", DEFAULT_PITCH)
    pitch = state.get("pitch", DEFAULT_PITCH)
    length_bias = eff.get("lengths")
    length_p = eff.get("length_p", 0.0)
    cond_rng = random.Random(f"{state.get('alloc_seed')}:cond:sched")
    bowlers = state.get("bowlers") or []
    # One prepared bowling challenge per round, built from the REAL 92+ bowler for
    # that round. Every manager in the round faces the same prepared sequence
    # (equivalent challenge); outcomes stay independent. Persisted, so a later DB
    # edit cannot change the record.
    schedule = []
    for i in range(state["overs"]):
        bowler = bowlers[i % len(bowlers)] if bowlers else None
        style = (bowler or {}).get("bowl_style", "Medium Pacer")
        hand = (bowler or {}).get("bowl_hand", "Right")
        name = (bowler or {}).get("name", "AI Bowler")
        # Valid pace lengths for this bowler, for the optional condition bias
        # (spinners use variations, not lengths, so the length bias is skipped).
        opts = get_delivery_options(style, hand)
        valid_lengths = [] if opts.get("is_spinner") else list(opts.get("lengths") or [])
        bias_here = [ln for ln in (length_bias or ()) if ln in valid_lengths]
        balls, hist = [], []
        for _ in range(6 + MAX_EXTRA_DELIVERIES):
            v, l = C.choose_delivery(style, hand, pitch, hist)
            # Bounded, deterministic length bias: with probability ``length_p``
            # steer this ball toward one of the condition's preferred lengths.
            if bias_here and length_p and cond_rng.random() < length_p:
                l = cond_rng.choice(bias_here)
            balls.append([v, l])
            hist.append(dict(legal=True, runs=0, variation=v, length=l))
        schedule.append(dict(kind=_bowling_kind(style), name=name, style=style,
                             hand=hand, bowler=bowler, balls=balls))
    state["schedule"] = schedule
    # Topic 36: stamp the probability model version once (replay evidence). The
    # per-round bowler identity lives in the schedule; the per-ball striker form
    # (conf) is stored on each delivery — together enough to replay without
    # re-simulating.
    from services import hitfest_arcade as _ARC
    state["model"] = _ARC.TACTICAL_MODEL
    # Topic 35: when the isolated Arcade power-card ruleset is active for this
    # battle (config-enabled + Casual — the service set state["power_cards"]),
    # give every manager the equal card hand. Standard battles never set the flag
    # and so never enter the card path.
    if state.get("power_cards"):
        from services import hitfest_powercards as PC
        for p in state["players"]:
            p.setdefault("cards", PC.new_state())
    # Open the first manager's innings for round 0.
    if state.get("engine") == "v4" and active(state).get("trio"):
        state["innings"] = _new_innings(active(state))
    else:
        state["innings"] = None


def round_bowler(state):
    """The real bowler card prepared for the current round, or ``None``."""
    sched = state.get("schedule") or []
    if not sched:
        return (state.get("bowlers") or [None])[0]
    return sched[state["round"] % len(sched)].get("bowler")


def next_delivery(state):
    schedule = state["schedule"][state["round"]]
    balls = schedule["balls"]
    # Topic 23 (v4): index the prepared challenge by LEGAL balls bowled, so an
    # extra (wide/no-ball) never shifts the subsequent legal-ball challenge and a
    # re-bowl re-faces the same prepared delivery — each manager's Nth legal ball
    # faces the same prepared ball. Older records keep the total-delivery pointer.
    if int(state.get("v", 1)) >= SCHEMA_VERSION:
        idx = sum(1 for d in state["over"] if d.get("legal"))
    else:
        idx = len(state["over"])
    return balls[min(idx, len(balls) - 1)]


def _extra_streak(state):
    return len(state["over"]) - sum(d["legal"] for d in state["over"])


def _free_hit(p):
    free_hit = False
    for d in p["deliveries"]:
        if d["outcome"] == "noball":
            free_hit = True
        elif d["legal"]:
            free_hit = False
    return free_hit


def _free_hit_over(over):
    """Free-hit status within the CURRENT innings only (a no-ball at the end of
    one round must not leak a free hit into the next round's first ball)."""
    free_hit = False
    for d in over:
        if d["outcome"] == "noball":
            free_hit = True
        elif d["legal"]:
            free_hit = False
    return free_hit


def _maybe_nine(state, outcome, runs):
    """Street flavour: a slice of sixes become nines (shared by both engines)."""
    if outcome == "6" and state.get("mode") == "street":
        if random.random() < 0.125:
            return "9", 9
    return outcome, runs


def _apply_delivery(state, p, *, outcome, runs, legal, manual, shot,
                    is_wicket=None, is_four=None, is_six=None, is_nine=None,
                    variation=None, length=None, off_bat=True, batter=None,
                    how=None, source=None, card=None, raw_runs=None, conf=None):
    """Commit one resolved delivery to the over, the manager aggregate and — when
    a Super Over innings is live (Topic 13) — the striker's scorecard, extras,
    strike rotation and dismissal/replacement.

    Flags default to the outcome-string reading used by the legacy preview, so
    both engines share one scoring tail and interoperate on the same records.
    The manager aggregates (``runs``/``balls``/``wickets``/…) are kept so
    standings, rewards and stats are unchanged.
    """
    is_wicket = (outcome == "wicket") if is_wicket is None else is_wicket
    is_four = (outcome == "4") if is_four is None else is_four
    is_six = (outcome == "6") if is_six is None else is_six
    is_nine = (outcome == "9") if is_nine is None else is_nine
    # source: "manual" (the manager chose), "auto" (they pressed Auto play) or
    # "timeout" (the shot clock expired — a missed delivery). Only "manual"
    # counts as participation; only "timeout" is a miss for AFK purposes.
    if source is None:
        source = "manual" if manual else "auto"
    manual = (source == "manual")
    inn = state.get("innings")
    if batter is None:
        batter = (inn["bat"][inn["strike"]]["i"] if inn else p["wickets"])
    state["delivery_seq"] = state.get("delivery_seq", 0) + 1
    # The committed total includes the penalty. Only completed running
    # runs change ends, and only the bat portion belongs to the striker.
    running = runs if legal else max(0, runs - 1)
    bat_runs = running if off_bat and outcome != "wide" else 0
    delivery = dict(outcome=outcome, runs=runs, bat_runs=bat_runs, legal=legal, manual=manual,
                    shot=shot, batter=batter, round=state["round"],
                    seq=state["delivery_seq"], source=source,
                    auto=(source != "manual"))
    if variation is not None:
        delivery["variation"] = variation
    if length is not None:
        delivery["length"] = length
    # Topic 35: record which power card(s) fired and the pre-card run value, so
    # modified scoring is separable from the raw outcome in records and replay.
    if card:
        delivery["card"] = list(card)
    if raw_runs is not None and raw_runs != runs:
        delivery["raw_runs"] = int(raw_runs)
    # Topic 36: the striker's form going into the ball (the confidence evidence
    # HitFest feeds the engine), stored so replay is self-contained.
    if conf is not None:
        delivery["conf"] = conf
    p["deliveries"].append(delivery)
    # Miss streak: a timeout extends it, a manual shot clears it. The Auto-play
    # button (a deliberate choice) leaves the streak untouched.
    if source == "timeout":
        p["missed"] = p.get("missed", 0) + 1
        p["timeouts"] = p.get("timeouts", 0) + 1
    elif source == "manual":
        p["missed"] = 0
    state["over"].append(delivery)
    # Manager aggregate (across every round + batsman) — unchanged contract.
    p["runs"] += runs
    p["balls"] += int(legal)
    p["manual"] += int(manual and legal)
    p["wickets"] += int(is_wicket)
    p["fours"] += int(is_four)
    p["sixes"] += int(is_six)
    p["nines"] += int(is_nine)
    # Per-innings Super Over bookkeeping.
    if inn is not None:
        inn["runs"] += runs
        inn["legal"] += int(legal)
        se = inn["bat"][inn["strike"]]
        se["balls"] += int(legal)
        se["runs"] += bat_runs
        se["fours"] += int(is_four)
        se["sixes"] += int(is_six)
        inn["extras"] += runs - bat_runs
        if is_wicket:
            se["out"] = True
            se["how"] = how or "out"
            inn["wkts"] += 1
            nxt = inn["next_in"]
            if nxt < len(inn["bat"]):         # reserve replaces the striker
                inn["strike"] = nxt
                inn["next_in"] = nxt + 1
        elif running % 2 == 1:         # odd runs rotate strike
            inn["strike"], inn["non_strike"] = inn["non_strike"], inn["strike"]
    return delivery


def _round_summary(p, inn, rnd):
    trio = p.get("trio") or []
    return dict(round=rnd, runs=inn["runs"], wkts=inn["wkts"], extras=inn["extras"],
                bat=[dict(name=(trio[e["i"]]["name"] if e["i"] < len(trio) else "—"),
                          version=(trio[e["i"]].get("version") if e["i"] < len(trio) else None),
                          runs=e["runs"], balls=e["balls"], fours=e["fours"],
                          sixes=e["sixes"], out=e["out"], how=e["how"])
                     for e in inn["bat"]])


def batter_totals(p):
    """A manager's per-batsman totals aggregated across every round-innings
    (Topic 13 individual scorecards), best score first. Empty for v1/v2 records
    that kept no per-batsman detail."""
    agg = {}
    for r in (p.get("rounds") or []):
        for e in r["bat"]:
            t = agg.setdefault(e["name"], dict(name=e["name"], version=e.get("version"),
                                               runs=0, balls=0, fours=0, sixes=0, out=False))
            t["runs"] += e["runs"]
            t["balls"] += e["balls"]
            t["fours"] += e["fours"]
            t["sixes"] += e["sixes"]
            t["out"] = t["out"] or e["out"]
    return sorted(agg.values(), key=lambda t: (-t["runs"], t["balls"]))


def bowling_figures(state):
    """Per-round AI bowling figures aggregated across every manager who faced the
    same prepared challenge that round: ``[{round, name, balls, runs, wkts}]``."""
    sched = state.get("schedule") or []
    figs = {}
    for p in state["players"]:
        for r in (p.get("rounds") or []):
            f = figs.setdefault(r["round"], dict(round=r["round"], balls=0, runs=0, wkts=0))
            # legal balls bowled to this manager that round + runs conceded + wkts
            f["runs"] += r["runs"]
            f["wkts"] += r["wkts"]
            f["balls"] += sum(e["balls"] for e in r["bat"])
    for rnd, f in figs.items():
        f["name"] = (sched[rnd % len(sched)].get("name") if sched else "AI Bowler")
    return [figs[k] for k in sorted(figs)]


def simulate(state, shot, manual=True, source=None):
    """Resolve one HitFest delivery. Routes real deliveries through the Super
    Over V4 ball engine when the battle was allocated real 92+ players; otherwise
    uses the synthetic preview engine. Both share ``_apply_delivery``.

    ``source`` records how the shot was chosen ("manual", "auto" or "timeout");
    it defaults from ``manual`` so existing callers keep working."""
    if source is None:
        source = "manual" if manual else "auto"
    manual = (source == "manual")
    if (state.get("engine") == "v4" and state.get("bowlers")
            and active(state).get("trio") and state.get("innings")):
        return _resolve_v4(state, shot, manual, source)
    return _simulate_legacy(state, shot, manual, source)


def _simulate_legacy(state, shot, manual=True, source="manual"):
    from cricket_simulation_engine import (Batsman, Bowler, BowlingType, CricketSimulationEngine,
                                           MatchState, PitchType, ShotType)
    p = active(state)
    schedule = state["schedule"][state["round"]]
    kind = over_kind(state)
    bowler = Bowler(schedule["name"], 94 if kind == "Swing Ball" else 86 if kind == "Powerplay" else 90,
                    "Bowler", bowling_type=BowlingType[schedule["kind"]])
    recent = [d for d in p["deliveries"] if d["batter"] == p["wickets"] and d["legal"]]
    bat = Batsman("Batter " + str(p["wickets"] + 1), 90, "Batsman",
                  balls_faced=len(recent), runs_scored=sum(d["runs"] for d in recent),
                  recent_balls=[d["runs"] for d in recent][-10:])
    free_hit = _free_hit(p)
    match = MatchState(total_overs=state["overs"], current_over=state["round"],
                       current_ball=sum(d["legal"] for d in state["over"]),
                       runs_scored=p["runs"], wickets_lost=p["wickets"], free_hit=free_hit)
    variation, length = next_delivery(state)
    result = CricketSimulationEngine(PitchType.FLAT).simulate_ball(
        bowler, bat, ShotType(shot), variation=variation, length=length,
        match_state=match, on_free_hit=free_hit)
    outcome = result["outcome"]
    # Bound pathological extra streaks without fabricating a scoring ball:
    # after twelve extras, resolve the next delivery as a legal dot.
    if _extra_streak(state) >= MAX_EXTRA_DELIVERIES and result["is_extra"]:
        outcome = "dot"
    runs = 0 if outcome in ("dot", "wicket") else int(result["runs"])
    if outcome == "6" and state["mode"] == "street":
        chance = max(0.10, min(0.15, 0.125 + 0.025 * result.get("delta", 0)))
        if random.random() < chance:
            outcome, runs = "9", 9
    legal = outcome not in ("wide", "noball")
    return _apply_delivery(state, p, outcome=outcome, runs=runs, legal=legal,
                           manual=manual, shot=shot, source=source)


def _resolve_v4(state, shot, manual=True, source="manual"):
    """Resolve one delivery for the current STRIKER through tactical Super Over
    V4 with the conditional 70% attacking-shot boundary reference and real 92+
    players (compressed ratings → minimal influence). The bowling challenge is
    the round's prepared, shared sequence, so every manager faces an equivalent
    delivery with an independent outcome."""
    from services import hitfest_ball as B
    p = active(state)
    inn = state["innings"]
    se = inn["bat"][inn["strike"]]
    batter_card = p["trio"][se["i"]]
    bowler_card = round_bowler(state) or (state["bowlers"] or [{}])[0]
    pitch = state.get("pitch", DEFAULT_PITCH)
    over = state["over"]
    history = [dict(legal=d["legal"], runs=d["runs"], batter=d.get("batter"),
                    variation=d.get("variation"), length=d.get("length")) for d in over]
    # Prepared, shared delivery for this round (identical challenge per manager).
    variation, length = next_delivery(state)
    # Bound pathological extra streaks: force a legal dot after twelve extras.
    if _extra_streak(state) >= MAX_EXTRA_DELIVERIES:
        return _apply_delivery(state, p, outcome="dot", runs=0, legal=True,
                               off_bat=True, manual=manual, shot=shot,
                               variation=variation, length=length, source=source)
    # Striker's own balls/runs this innings drive confidence (a new batter does
    # not inherit a hot hand): use the per-batter scorecard, not the manager total.
    repeat = 1
    for d in reversed(over):
        if (d.get("variation"), d.get("length")) == (variation, length):
            repeat += 1
        else:
            break
    from services import hitfest_conditions as COND
    oc = B.resolve(
        batter_card, bowler_card, pitch, shot=shot, variation=variation, length=length,
        legal=inn["legal"], runs=inn["runs"], wickets=inn["wkts"],
        balls_faced=se["balls"], batter_runs=se["runs"],
        free_hit=_free_hit_over(over), delivery_repeat=repeat,
        history=history, striker_key=se["i"],
        boundary_reference=COND.boundary_reference(state.get("condition")))
    # Topic 35: apply any armed/pending power card to the ALREADY-sampled outcome
    # (never re-sampling the engine). Records the pre-card value as raw_runs and
    # which card fired, so modified scoring is separable from raw.
    card_fired, raw_runs = [], int(oc.get("runs") or 0)
    if state.get("power_cards"):
        from services import hitfest_powercards as PC
        cs = p.setdefault("cards", PC.new_state())
        crng = random.Random(f"{state.get('alloc_seed')}:card:{state.get('delivery_seq', 0)}")
        oc, card_fired, raw_runs = PC.apply(cs, oc, round_idx=state["round"], rng=crng)
    t = oc.get("type")
    runs = int(oc.get("runs") or 0)
    is_wicket = bool(oc.get("batter_out")) or t == "wicket"
    how = oc.get("wicket_type") or oc.get("how")
    off_bat = True
    if t == "extra":
        et = (oc.get("extra_type") or "").lower()
        if "wide" in et:
            outcome, legal, off_bat = "wide", False, False
        elif "no" in et and "ball" in et:
            outcome, legal, off_bat = "noball", False, True
        else:  # leg bye / bye: a legal delivery, runs not off the bat
            outcome, legal, off_bat = "lb", True, False
    elif t == "wicket":
        outcome, legal, runs = "wicket", True, runs
    else:  # run
        legal = True
        outcome = {0: "dot", 4: "4", 6: "6"}.get(runs, str(runs))
    outcome, runs = _maybe_nine(state, outcome, runs)
    boundary = str(runs) if outcome == "noball" else outcome
    if not legal:
        runs += 1
        raw_runs += 1
    return _apply_delivery(
        state, p, outcome=outcome, runs=runs, legal=legal, manual=manual, shot=shot,
        is_wicket=is_wicket, is_four=(boundary == "4"), is_six=(boundary == "6"),
        is_nine=(outcome == "9"), variation=variation, length=length,
        off_bat=off_bat, batter=se["i"], how=how, source=source,
        card=card_fired, raw_runs=raw_runs, conf=f'{se["runs"]}/{se["balls"]}')


def over_done(state):
    # Topic 44: honour an explicit pinned ruleset when present (a 2.0 battle pins
    # it at start), so a record is read back under exactly the rules it ran under
    # and a legacy three-wicket round is never silently treated as two-wicket. A
    # bare/pre-pin state keeps the 2.0 default (WICKET_LIMIT) unchanged.
    wl = int(state.get("wicket_limit") or WICKET_LIMIT)
    lb = int(state.get("legal_balls") or LEGAL_BALLS)
    inn = state.get("innings")
    if inn is not None:
        return inn["legal"] >= lb or inn["wkts"] >= wl
    # v1/v2 records (no innings): the original single-over reading.
    return sum(d["legal"] for d in state["over"]) >= lb or active(state)["wickets"] >= wl


def finish_turn(state):
    """Close the active manager's round-innings and move to the next batter.

    Each round is a fresh Super Over innings; every manager bats every round, and
    nobody is stopped for overtaking the leader (highest-score competition). The
    manager aggregate already holds the folded runs/wickets; here we snapshot the
    round scorecard and open the next innings."""
    p = active(state)
    inn = state.get("innings")
    runs = inn["runs"] if inn is not None else sum(d["runs"] for d in state["over"])
    p["best_over"] = max(p["best_over"], runs)
    if state["double"] and not p.get("forfeited"):
        p["bonus"] += double_adjustment(runs)
    state["last"] = f'{p["name"]}: {runs} runs' + (" · Forfeited" if p.get("forfeited") else (f' ({double_adjustment(runs):+d} Double Trouble)' if state["double"] else ""))
    if inn is not None:
        summary = _round_summary(p, inn, state["round"])
        summary["adjustment"] = double_adjustment(runs) if state["double"] and not p.get("forfeited") else 0
        if p.get("forfeited"):
            summary["forfeited"] = True
        p.setdefault("rounds", []).append(summary)
    state["last_turn"] = dict(name=p["name"], round=state["round"], runs=runs,
                              wickets=inn["wkts"] if inn is not None else sum(d.get("outcome") == "wicket" for d in state["over"]),
                              balls=sum(bool(d.get("legal")) for d in state["over"]),
                              total=total(p), forfeited=bool(p.get("forfeited")),
                              timeline=" · ".join({"dot":"•", "wicket":"W", "wide":"WD", "noball":"NB"}.get(d.get("outcome"), str(d.get("outcome", ""))) for d in state["over"]))
    state["over"] = []
    state["double"] = False
    state["innings"] = None
    # Skip forfeited managers in all future rounds without adding fake balls,
    # wickets or round summaries. The current partial innings stays recorded.
    while True:
        state["index"] += 1
        if state["index"] >= len(state["players"]):
            state["index"] = 0
            state["round"] += 1
            if order_rotated(state) and len(state["players"]) > 1:
                state["players"] = state["players"][1:] + state["players"][:1]
        if state["round"] >= state["overs"]:
            return False
        if not active(state).get("forfeited"):
            break
    # Open the next manager's fresh innings for this round.
    if state.get("engine") == "v4" and active(state).get("trio"):
        state["innings"] = _new_innings(active(state))
    return True


def _auto_shot(state):
    """Pick a cricketingly suitable attacking shot for the prepared delivery so an
    auto-played ball is sensible, not random. Falls back safely."""
    try:
        variation, length = next_delivery(state)
        from services import hitfest_tactics as T
        style = (round_bowler(state) or {}).get("bowl_style")
        for s in T.suitable_shots(variation, length, style):
            if s in SHOTS:
                return s
    except Exception:
        pass
    return random.choice(("Drive", "Cut", "Pull"))


def auto_delivery(state, source="timeout"):
    """Resolve exactly ONE delivery for the active manager without them choosing
    a shot (Topic 14). Used when the shot clock expires: auto-play only the
    missed ball, mark it auto-played, and let the over continue ball-by-ball —
    never auto-play the whole over for a single miss."""
    return simulate(state, _auto_shot(state), manual=False, source=source)


def auto_over(state, source="auto"):
    """Voluntary 'Auto play over' — the active manager's own choice to let the
    rest of their over resolve automatically. Marked source="auto" (not a miss,
    not manual participation), so it never counts toward AFK or ranked credit."""
    while not over_done(state):
        simulate(state, _auto_shot(state), manual=False, source=source)


# Ranked rewards require at least this fraction of a manager's faced legal balls
# to have been played manually (Topic 14): a battle auto-played to the clock or by
# an AFK manager earns nothing, so leaderboards reward real participation.
MANUAL_FRACTION = 0.5


def manual_ok(p, min_manual_fraction=MANUAL_FRACTION):
    """True when the manager played enough of their legal balls themselves."""
    return not p.get("forfeited") and bool(p["balls"]) and p.get("manual", 0) >= min_manual_fraction * p["balls"]


def reward_plan(state, min_manual_fraction=MANUAL_FRACTION):
    # Shared ranks split occupied podium slots. Ranked credit requires sufficient
    # MANUAL participation — an all-auto / timed-out innings is not rewarded.
    ordered = standings(state)
    result = {}
    awards = {1: 100, 2: 60, 3: 30}
    for rank in sorted({r for r, _ in ordered}):
        group = [p for r, p in ordered if r == rank]
        amount = sum(awards.get(i, 0) for i in range(rank, rank + len(group))) // len(group)
        for p in group:
            if amount and manual_ok(p, min_manual_fraction):
                result[p["user"]] = amount
    return result
