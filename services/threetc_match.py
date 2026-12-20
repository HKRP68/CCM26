"""3-Team Cricket (3TC) — engine core.

A faithful-but-simplified take on the "3TC" format first played professionally
in South Africa (the 2020 Solidarity Cup): three teams in ONE match. This module
implements the **simplified sequential** variant chosen for the bot:

  * The match is three innings. Each team bats exactly ONE innings of ``overs``
    overs (or until all out), while the OTHER TWO teams share the bowling.
  * Within a batting innings the two bowling teams alternate overs. With an even
    over count they bowl an equal share; with an odd count the first-named
    bowling team bowls the extra over.
  * The team with the most runs wins. Ties break on fewest wickets lost, then on
    balls faced (a team that reached the same score in fewer balls ranks higher).

The over-by-over play itself is the existing Challenge League ("CIPL") *approach*
game: each over the bowling captain picks a bowler and a bowling approach, the
batting captain picks a batting approach, and :func:`services.cipl_match.simulate_over`
resolves the over. This module is a thin ORCHESTRATION layer over that engine:
for each innings it keeps one CIPL-style "view" state (batting team as the bat
side, the currently-bowling team as the bowl side) and swaps the bowl side in and
out at over boundaries, so each bowling team keeps its own bowlers, figures and
consecutive-over rule.

Design constraints:
  * Pure Python. No telegram, no DB, no I/O. The caller (a handler) converts
    league/roster squads into the engine's player-dict form (see
    :func:`services.cipl_match.cp_to_player_dict`) and persists the state through
    the normal ``match_state_store``; everything here operates on plain dicts and
    is JSON-serialisable so it round-trips through that store unchanged.
  * Deterministic from ``rng_seed`` — the same seed and the same sequence of
    picks reproduce the same match, exactly like the two-sided engine.
"""

import contextlib
import logging

from engine import match_random
from engine.sim.rng import SimRng
from services import cipl_match as cm
from services.match_state_store import (
    A_COMPLETED,
    A_PICK_BAT_APPROACH,
    A_PICK_BOWL_APPROACH,
    A_PICK_CIPL_BOWLER,
    A_PICK_CIPL_NEW_BATSMAN,
)

logger = logging.getLogger(__name__)

MODE = "threetc"
NUM_TEAMS = 3

# next_action pointers.
#
# 3TC deliberately REUSES the Challenge League approach actions rather than
# minting its own, because the per-over turn is the identical state machine:
# bowler → bowling approach → batting approach → simulate. Sharing them is what
# lets ``services.cipl_picks.validate`` / ``apply`` drive a 3TC over unchanged —
# it dispatches on ``next_action``.
#
# This is safe because the MODE, not the action, is the discriminator: every
# Challenge League entry point gates on ``cipl_play.is_cipl_state`` (i.e.
# ``state["mode"] == "cipl_approach"``), so a 3TC row — ``mode == "threetc"`` —
# is skipped by CIPL's resume, heartbeat and pause machinery even though the
# pointers now read the same.
A_PICK_BOWLER = A_PICK_CIPL_BOWLER
A_PICK_NEW_BATSMAN = A_PICK_CIPL_NEW_BATSMAN
# The innings transition is 3TC's own: two more innings may follow, which the
# two-sided break action cannot express.
A_INNINGS_BREAK = "INNINGS_3TC_BREAK"

SQUAD_LEAGUE = "league"
SQUAD_ROSTER = "roster"


# ════════════════════════════════════════════════════════════════════
# Deterministic RNG
# ════════════════════════════════════════════════════════════════════

@contextlib.contextmanager
def seeded(state, label, *parts):
    """Make one engine call reproducible from the match seed.

    Everything a simulated over draws goes through ``engine.match_random``, the
    task-local RNG: the build-time draws (innings variance, drama preset), the
    engine's own context draws, and — since ``engine/pressure_engine.py`` was
    moved onto it — the wicket-cluster rolls that used to read the process-wide
    stdlib ``random`` directly. Those rolls were the reason an identical state
    once replayed to a different score: they answered to however much entropy
    the process happened to have consumed beforehand.

    Binding the RNG here rather than reseeding the stdlib module is what makes
    this safe under load. ``_run_over`` simulates in a worker thread, so several
    matches can be mid-over at once; a ``ContextVar`` is per-task, while seeding
    and restoring a shared generator lets one match consume another's stream and
    lets either restore clobber the other's progress.
    """
    key = "/".join(str(p) for p in (state["rng_seed"], label, *parts))
    with match_random.use(SimRng(key)):
        yield


# ════════════════════════════════════════════════════════════════════
# Rotation helpers
# ════════════════════════════════════════════════════════════════════

def bowl_pair_for(bat_idx):
    """The two bowling-team indices for a batting team, in rotation order.

    The pair is the next two teams after ``bat_idx`` cyclically, so across the
    whole match every team bowls in exactly two innings and the workload is
    balanced:  bat 0 → [1, 2],  bat 1 → [2, 0],  bat 2 → [0, 1].
    """
    return [(bat_idx + 1) % NUM_TEAMS, (bat_idx + 2) % NUM_TEAMS]


def bowling_team_for_over(pair, over_number):
    """Which team of ``pair`` bowls the given 1-based over number.

    Teams alternate: over 1 → pair[0], over 2 → pair[1], over 3 → pair[0], …
    """
    return pair[(over_number - 1) % 2]


def overs_for_bowling_teams(overs):
    """``(first_team_overs, second_team_overs)`` for an innings of ``overs``.

    The first-named bowling team bowls the extra over when ``overs`` is odd.
    """
    first = (overs + 1) // 2
    second = overs // 2
    return first, second


# ════════════════════════════════════════════════════════════════════
# Team + state construction
# ════════════════════════════════════════════════════════════════════

def build_team(idx, team_id, user_tg, name, xi, *, bench=None, code="",
               emoji="🏏", squad_source=SQUAD_ROSTER):
    """One team's record inside a 3TC match.

    ``xi``/``bench`` are already-converted engine player dicts (the same shape
    :func:`services.cipl_match.cp_to_player_dict` returns, or a /letsplay roster
    dict). The ``bat_*`` fields are the team's final batting line, filled when
    their innings ends.
    """
    return {
        "idx": idx,
        "team_id": team_id,
        "user_tg": user_tg,
        "name": name,
        "code": code,
        "emoji": emoji or "🏏",
        "squad_source": squad_source,
        "xi": list(xi),
        "bench": list(bench or []),
        # Final batting line (set by _finalize_innings).
        "batted": False,
        "bat_runs": 0,
        "bat_wickets": 0,
        "bat_balls": 0,
        "bat_overs": "0.0",
    }


def build_threetc_state(match_id, overs, teams, chat_id, *, bat_order=None,
                        ball_format="T20", pitch_type="Hard", stadium=None,
                        conditions=None, is_private=False, rng_seed=None):
    """Build the initial 3TC super-state.

    ``teams`` is a list of exactly three team dicts from :func:`build_team`.
    ``bat_order`` is the batting order as a list of team indices (defaults to
    ``[0, 1, 2]``); a toss/creator choice can reorder it. The per-innings CIPL
    view states are created lazily by :func:`start_innings`.
    """
    if len(teams) != NUM_TEAMS:
        raise ValueError(f"3TC needs exactly {NUM_TEAMS} teams, got {len(teams)}")
    order = list(bat_order) if bat_order is not None else list(range(NUM_TEAMS))
    if sorted(order) != list(range(NUM_TEAMS)):
        raise ValueError(f"bat_order must be a permutation of 0..{NUM_TEAMS - 1}")
    if rng_seed is None:
        import random
        rng_seed = random.SystemRandom().randrange(1 << 62)
    return {
        "mode": MODE,
        "match_id": match_id,
        "overs": int(overs),
        "ball_format": ball_format if ball_format in cm.FORMAT_SPECS else "T20",
        "teams": teams,
        "bat_order": order,
        "current_innings": 0,          # 0-based index into bat_order
        # The live CIPL view state for the innings in progress (None between
        # innings and before the match starts). Previous innings' finished views
        # are archived in ``innings_archive`` keyed by batting team idx.
        "view": None,
        "innings_archive": {},
        "chat_id": chat_id,
        "is_private": is_private,
        "pitch_type": pitch_type or "Hard",
        "stadium": stadium,
        "conditions": conditions,
        "rng_seed": rng_seed,
        "engine_version": cm.ENGINE_VERSION,
        "status": "in_progress",
        "winner_team_idx": None,
        "result_text": None,
        "standings": [],
        "next_action": A_PICK_BOWLER,
    }


# ════════════════════════════════════════════════════════════════════
# Innings lifecycle
# ════════════════════════════════════════════════════════════════════

def current_bat_idx(state):
    """Team index batting in the current innings, or None once the match ends."""
    i = state["current_innings"]
    if i >= len(state["bat_order"]):
        return None
    return state["bat_order"][i]


def _team(state, idx):
    return state["teams"][idx]


def _fresh_bowl_pool(team):
    """A brand-new bowling snapshot for a team's XI (start of its bowling stint)."""
    return {
        "xi": list(team["xi"]),
        "bench": list(team["bench"]),
        "stats": {str(p["roster_id"]): cm._new_bowl_stat() for p in team["xi"]},
        "prev_bowler_rid": None,
        "spell_rid": None,
        "spell_units": 0,
        # The approach-repeat penalty is this captain's own: cipl_match's
        # approach_context reads bowl_repeat/last_bowl_approach to price
        # predictability, so the two bowling captains must not share one run.
        "bowl_repeat": 0,
        "last_bowl_approach": None,
        "identity": {
            "team_id": team["team_id"],
            "user_tg": team["user_tg"],
            "name": team["name"],
            "code": team["code"],
            "emoji": team["emoji"],
        },
    }


def start_innings(state):
    """Create the CIPL view state for the innings that is about to begin.

    Sets up the batting team as the bat side and the first bowling team of the
    pair as the bowl side, and records the bowling pair + per-team bowling pools
    on the view so :func:`set_bowling_team_for_current_over` can swap them in.
    Returns the new view, or None if the match is over.
    """
    bat_idx = current_bat_idx(state)
    if bat_idx is None:
        return None
    bat = _team(state, bat_idx)
    pair = bowl_pair_for(bat_idx)

    # Per-team bowling pools for THIS innings (fresh figures each innings).
    pools = {str(idx): _fresh_bowl_pool(_team(state, idx)) for idx in pair}
    first_pool = pools[str(pair[0])]

    # Pin both RNG sources for the build so the innings variance / drama preset
    # drawn here are reproducible from the match seed. See seeded().
    with seeded(state, "3tc-build", bat_idx):
        view = cm.build_cipl_state(
            match_id=state["match_id"],
            overs=state["overs"],
            bat_user_id=bat["team_id"],
            bowl_user_id=first_pool["identity"]["team_id"],
            bat_user_tg=bat["user_tg"],
            bowl_user_tg=first_pool["identity"]["user_tg"],
            bat_xi=bat["xi"],
            bowl_xi=first_pool["xi"],
            bat_team_name=bat["name"],
            bowl_team_name=first_pool["identity"]["name"],
            chat_id=state["chat_id"],
            pitch_type=state["pitch_type"],
            is_private=state["is_private"],
            stadium=state["stadium"],
            bat_team_code=bat["code"],
            bowl_team_code=first_pool["identity"]["code"],
            bat_team_emoji=bat["emoji"],
            bowl_team_emoji=first_pool["identity"]["emoji"],
            conditions=state["conditions"],
            ball_format=state["ball_format"],
            bat_bench=bat["bench"],
            bowl_bench=first_pool["bench"],
            rng_seed=_innings_seed(state, bat_idx),
        )
    view["threetc"] = {
        "bat_idx": bat_idx,
        "pair": pair,
        "bowl_now": pair[0],
        "pools": pools,
    }
    # The view's bowl side already mirrors pools[pair[0]]; keep them in sync.
    _load_bowling_team(view, pair[0])
    state["view"] = view
    state["next_action"] = A_PICK_BOWLER
    return view


def _innings_seed(state, bat_idx):
    """A per-innings child seed so each innings is independent yet reproducible."""
    return (int(state["rng_seed"]) ^ (0x9E3779B97F4A7C15 * (bat_idx + 1))) & ((1 << 62) - 1)


def _snapshot_bowling_team(view):
    """Save the view's current bowl-side figures back into its team pool."""
    tc = view["threetc"]
    pool = tc["pools"][str(tc["bowl_now"])]
    pool["xi"] = view["bowl_xi"]
    pool["bench"] = view.get("bowl_bench", [])
    pool["stats"] = view["bowl_stats"]
    pool["prev_bowler_rid"] = view.get("prev_bowler_rid")
    pool["spell_rid"] = view.get("spell_rid")
    pool["spell_units"] = view.get("spell_units", 0)
    pool["bowl_repeat"] = int(view.get("bowl_repeat") or 0)
    pool["last_bowl_approach"] = view.get("last_bowl_approach")


def _load_bowling_team(view, team_idx):
    """Make ``team_idx`` the view's bowl side, restoring its saved figures."""
    tc = view["threetc"]
    pool = tc["pools"][str(team_idx)]
    ident = pool["identity"]
    view["bowl_xi"] = pool["xi"]
    view["bowl_bench"] = pool["bench"]
    view["bowl_stats"] = pool["stats"]
    view["prev_bowler_rid"] = pool["prev_bowler_rid"]
    view["spell_rid"] = pool["spell_rid"]
    view["spell_units"] = pool["spell_units"]
    # .get for a state saved before these were pooled.
    view["bowl_repeat"] = int(pool.get("bowl_repeat") or 0)
    view["last_bowl_approach"] = pool.get("last_bowl_approach")
    view["bowl_team_id"] = ident["team_id"]
    view["bowl_user_tg"] = ident["user_tg"]
    view["bowl_team_name"] = ident["name"]
    view["bowl_team_code"] = ident["code"]
    view["bowl_team_emoji"] = ident["emoji"]
    view["current_bowler"] = None
    tc["bowl_now"] = team_idx


def set_bowling_team_for_current_over(state):
    """Ensure the view's bowl side is the team due to bowl the current over.

    Call this at the start of every over (before the bowling captain picks a
    bowler). Swaps the bowl side when the alternation hands the over to the other
    bowling team, preserving each team's figures and consecutive-over rule.
    Returns the team index now bowling.
    """
    view = state["view"]
    tc = view["threetc"]
    due = bowling_team_for_over(tc["pair"], view["current_over"])
    if due != tc["bowl_now"]:
        _snapshot_bowling_team(view)
        _load_bowling_team(view, due)
    return tc["bowl_now"]


def bowling_captain_tg(state):
    """Telegram id of the captain who must act for the current over's bowling."""
    view = state["view"]
    return _team(state, view["threetc"]["bowl_now"])["user_tg"]


def batting_captain_tg(state):
    view = state["view"]
    return _team(state, view["threetc"]["bat_idx"])["user_tg"]


def play_over(state, bowler, bat_approach, bowl_approach, **sim_kwargs):
    """Resolve one over of the current innings.

    ``bowler`` is the engine player dict the bowling captain picked (must be in
    the *current* bowling team's XI). The approaches are the strings the two
    captains chose. Returns the :func:`cipl_match.simulate_over` summary. If the
    innings ends, the batting team's line is finalised and the match either
    advances to the next innings or completes.
    """
    view = state["view"]
    view["current_bowler"] = bowler
    view["batting_approach"] = bat_approach
    view["bowling_approach"] = bowl_approach
    bat_idx = view["threetc"]["bat_idx"]
    over_no = view["current_over"]
    # Pin both RNG sources for this over so it replays identically. The per-ball
    # outcomes already derive their own SimRng from rng_seed inside
    # simulate_over; this covers everything else, the stdlib-random
    # wicket-cluster rolls in engine/pressure_engine.py above all. Keyed by the
    # over being bowled, so a paused over resumes on the same stream.
    with seeded(state, "3tc-over", bat_idx, over_no):
        summary = cm.simulate_over(view, **sim_kwargs)
    # A pause (wicket pick / per-delivery reveal) returns without ending the over.
    if isinstance(summary, dict) and (summary.get("paused") or summary.get("delivery_paused")):
        return summary
    if cm.is_innings_over(view):
        _finalize_innings(state)
    else:
        set_bowling_team_for_current_over(state)
        state["next_action"] = A_PICK_BOWLER
    return summary


def bring_in_batsman(state, roster_id=None):
    """Delegate to the engine to walk in the next batter after a wicket."""
    cm.bring_in_batsman(state["view"], roster_id=roster_id)
    state["next_action"] = A_PICK_BOWLER


def _finalize_innings(state):
    """Record the batting team's line and move to the next innings or the result."""
    view = state["view"]
    bat_idx = view["threetc"]["bat_idx"]
    bat = _team(state, bat_idx)
    bat["batted"] = True
    bat["bat_runs"] = view["total_runs"]
    bat["bat_wickets"] = view["total_wickets"]
    bat["bat_balls"] = cm.balls_bowled(view)
    bat["bat_overs"] = cm.format_overs(view)
    # Snapshot the final bowl-side figures too, then archive the whole view.
    _snapshot_bowling_team(view)
    state["innings_archive"][str(bat_idx)] = view
    state["view"] = None
    state["current_innings"] += 1
    if current_bat_idx(state) is None:
        _complete_match(state)
    else:
        state["next_action"] = A_INNINGS_BREAK


def team_lines(state):
    """Every team's batting line, in BATTING order, for a card.

    Each entry is ``{"idx", "name", "emoji", "code", "batted", "runs",
    "wickets", "overs", "balls", "is_batting"}``. A team that has not batted
    yet carries zeros with ``batted`` False, so one renderer serves the innings
    break and the final result.
    """
    live = state.get("view") or {}
    live_idx = (live.get("threetc") or {}).get("bat_idx")
    out = []
    for idx in state["bat_order"]:
        t = _team(state, idx)
        batting_now = (idx == live_idx)
        out.append({
            "idx": idx,
            "name": t["name"],
            "emoji": t["emoji"],
            "code": t["code"],
            "batted": bool(t["batted"]),
            "is_batting": batting_now,
            # A team mid-innings shows its live score, not its (empty) record.
            "runs": live.get("total_runs", 0) if batting_now else t["bat_runs"],
            "wickets": live.get("total_wickets", 0) if batting_now else t["bat_wickets"],
            "balls": cm.balls_bowled(live) if batting_now else t["bat_balls"],
            "overs": cm.format_overs(live) if batting_now else t["bat_overs"],
        })
    return out


def innings_break_card_data(state):
    """What the innings-break card needs: lines so far, and who is up next.

    Returns ``{"lines", "next_bat_idx", "next_bat_name", "innings_no",
    "total_innings"}``; ``next_bat_idx`` is None when the match is over.
    """
    nxt = current_bat_idx(state)
    return {
        "lines": team_lines(state),
        "next_bat_idx": nxt,
        "next_bat_name": _team(state, nxt)["name"] if nxt is not None else None,
        "innings_no": state["current_innings"] + 1,
        "total_innings": NUM_TEAMS,
    }


# ════════════════════════════════════════════════════════════════════
# Result
# ════════════════════════════════════════════════════════════════════

def compute_standings(state):
    """Teams ranked best-first by (most runs, fewest wickets, fewest balls).

    Returns a list of ``(team_idx, rank)`` plus the sortable key, so callers can
    render a table and detect ties. Only teams that have batted are ranked with
    real figures; a team yet to bat sorts last.
    """
    def key(idx):
        t = _team(state, idx)
        if not t["batted"]:
            return (-1, 1 << 30, 1 << 30)
        # Higher runs better → negate; fewer wickets better; fewer balls better.
        return (t["bat_runs"], -t["bat_wickets"], -t["bat_balls"])

    ranked = sorted(range(NUM_TEAMS), key=key, reverse=True)
    return ranked


def _complete_match(state):
    ranked = compute_standings(state)
    state["standings"] = ranked
    teams = state["teams"]
    top = ranked[0]
    # A genuine tie: identical runs AND wickets AND balls as the runner-up.
    a, b = _team(state, ranked[0]), _team(state, ranked[1])
    tied = (a["bat_runs"], a["bat_wickets"], a["bat_balls"]) == \
           (b["bat_runs"], b["bat_wickets"], b["bat_balls"])
    state["status"] = "completed"
    state["next_action"] = A_COMPLETED
    if tied:
        state["winner_team_idx"] = None
        names = " & ".join(teams[i]["name"] for i in ranked
                           if (_team(state, i)["bat_runs"], _team(state, i)["bat_wickets"],
                               _team(state, i)["bat_balls"]) ==
                              (a["bat_runs"], a["bat_wickets"], a["bat_balls"]))
        state["result_text"] = f"Tied — {names} finished level."
    else:
        state["winner_team_idx"] = top
        win = teams[top]
        margin = win["bat_runs"] - b["bat_runs"]
        runner = teams[ranked[1]]["name"]
        # compute_standings ranks on (most runs, fewest wickets, fewest balls),
        # so a win on equal runs was decided further down that list. Saying
        # "0 runs clear" of a side you are level with explains nothing — name
        # the tiebreak that actually settled it.
        if margin > 0:
            decided = (f"{margin} run{'s' if margin != 1 else ''} clear of "
                       f"{runner}")
        elif a["bat_wickets"] != b["bat_wickets"]:
            decided = (f"level with {runner} on {win['bat_runs']}, ahead on "
                       f"wickets lost ({a['bat_wickets']} to "
                       f"{b['bat_wickets']})")
        else:
            decided = (f"level with {runner} on {win['bat_runs']} for "
                       f"{a['bat_wickets']}, ahead on balls used "
                       f"({a['bat_balls']} to {b['bat_balls']})")
        state["result_text"] = (
            f"{win['name']} win 3TC with {win['bat_runs']}/{win['bat_wickets']} "
            f"— {decided}."
        )
    return state


def is_completed(state):
    return state.get("status") == "completed"
