"""Mini Test cricket: the four-innings match, with no Telegram and no database.

Built like ``services.threetc_match``: a *super-state* holds the two teams, the
overs bank and finished innings, and wraps one ordinary Challenge League *view*
for the innings in progress. Pickers, over cards and ``simulate_over`` therefore
work on it unchanged, while ``mode == "mtest"`` keeps two-innings recovery code
away from it.

Everything is plain JSON data and reproducible from ``rng_seed``.
"""

import contextlib
import random

from engine import match_random
from engine.sim.rng import SimRng
from services import cipl_match as cm
from services import mtest_form as F
from services import mtest_rules as R
from services.match_state_store import (
    A_COMPLETED, A_PICK_BAT_APPROACH, A_PICK_BOWL_APPROACH, A_PICK_CIPL_BOWLER,
)

MODE = R.MODE

A_BREAK = "INNINGS_MTEST_BREAK"
A_FOLLOW_ON = "MTEST_FOLLOW_ON"

RUNS, WICKETS, INNINGS_WIN, DRAW, TIE = "runs", "wickets", "innings", "drawn", "tie"

#: What a finished innings keeps. The full view carries commentary and engine
#: scratch space that nothing reads again, and there are four of them to store.
_ARCHIVE_KEYS = ("total_runs", "total_wickets", "extras_total", "batting_order",
                 "bat_stats", "bowl_xi", "bowl_stats", "fow", "over_runs", "over_wkts",
                 "partnership_history", "next_batsman_idx", "overs")


@contextlib.contextmanager
def seeded(state, label, *parts):
    """Bind every draw inside to the match seed (see threetc_match.seeded)."""
    key = "/".join(str(p) for p in (state["rng_seed"], label, *parts))
    with match_random.use(SimRng(key)):
        yield


def build_team(team_id, user_id, user_tg, name, xi, *, code="", emoji="🏏", captain="",
               challenge_team_id=None):
    return {"team_id": team_id, "challenge_team_id": challenge_team_id, "user_id": user_id, "user_tg": user_tg, "name": name,
            "code": code or name[:3].upper(), "emoji": emoji or "🏏",
            "captain": captain or name, "xi": list(xi)}


def build_state(match_id, fmt, teams, chat_id, *, pitch_type="Hard", stadium=None,
                conditions=None, is_private=False, rng_seed=None):
    """``teams`` is ``[batting first, bowling first]``, after the toss."""
    if not R.known(fmt):
        raise ValueError(f"Unknown Test format {fmt!r}.")
    if len(teams) != 2 or any(len(t["xi"]) != 11 for t in teams):
        raise ValueError("A Test needs two teams of eleven.")
    if rng_seed is None:
        rng_seed = random.SystemRandom().randrange(1 << 62)
    if conditions:
        # Day cricket: evening dew has no place in it.
        conditions = {k: v for k, v in conditions.items() if not k.startswith("dew")}
    return {
        "mode": MODE, "match_id": match_id, "fmt": fmt, "overs": R.spec(fmt).get("overs"),
        "teams": list(teams), "chat_id": chat_id, "is_private": is_private,
        "pitch_type": pitch_type or "Hard", "stadium": stadium, "conditions": conditions,
        "rng_seed": rng_seed, "engine_version": cm.ENGINE_VERSION,
        "status": "in_progress",
        # Batting side of each innings. The follow-on rewrites the last two.
        "order": [0, 1, 0, 1], "innings_no": 1, "view": None, "archive": [],
        "overs_used": 0, "follow_on": None, "declared": [], "draw_called": None,
        "days": [], "result": None, "next_action": A_BREAK,
    }


# ── reading the match ────────────────────────────────────────────────

def is_completed(state):
    return state.get("status") == "completed"


def batting_idx(state):
    n = state["innings_no"]
    return state["order"][n - 1] if n <= R.INNINGS else None


def bowling_idx(state):
    return 1 - batting_idx(state)


def team(state, idx):
    return state["teams"][idx]


def overs_remaining(state):
    """Overs in the bank for innings that have not started."""
    return R.match_overs(state["fmt"]) - state["overs_used"]


def innings_overs(state):
    """Overs the innings about to start may last."""
    return (overs_remaining(state) if state["innings_no"] == R.INNINGS
            else state["overs"])


def total(state, idx):
    """A team's runs across the match, live innings included."""
    runs = sum(i["runs"] for i in state["archive"] if i["bat"] == idx)
    view = state.get("view")
    return runs + (view["total_runs"] if view and batting_idx(state) == idx else 0)


def lead(state, idx=None):
    """Runs the side is ahead by; negative when it trails."""
    idx = batting_idx(state) if idx is None else idx
    return total(state, idx) - total(state, 1 - idx)


def target(state):
    """Runs the last innings needs to win, or ``None`` before it."""
    if state["innings_no"] != R.INNINGS:
        return None
    idx = batting_idx(state)
    # Finished innings only: the chase itself is archived before it is settled.
    done = [i for i in state["archive"] if i["n"] < R.INNINGS]
    return sum(i["runs"] if i["bat"] != idx else -i["runs"] for i in done) + 1


def match_overs_bowled(state):
    view = state.get("view")
    return state["overs_used"] + (view["current_over"] - 1 if view else 0)


def situation(state):
    """One line saying where the match stands, from the batting side's view."""
    if is_completed(state):
        return state["result"]["text"]
    idx = batting_idx(state)
    name = team(state, idx)["code"]
    if state["innings_no"] == 1:
        return f"{name} batting first"
    if state["innings_no"] == R.INNINGS:
        need = target(state) - (state["view"]["total_runs"] if state["view"] else 0)
        if state["draw_called"] is not None:
            return f"{name} batting for the draw"
        return f"{name} need {max(0, need)} to win"
    gap = lead(state, idx)
    return (f"{name} lead by {gap}" if gap > 0 else
            f"{name} trail by {-gap}" if gap < 0 else "Scores level")


def innings_label(state, n=None):
    """``1st innings`` / ``2nd innings`` for that team, as a scoreboard says it."""
    n = n or state["innings_no"]
    idx = state["order"][n - 1]
    nth = sum(1 for i in state["order"][:n] if i == idx)
    return f"{'1st' if nth == 1 else '2nd'} innings"


# ── innings lifecycle ────────────────────────────────────────────────

def balls_faced(state, idx):
    """``{roster id: balls}`` a team has faced in finished innings."""
    out = {}
    for inn in state["archive"]:
        if inn["bat"] == idx:
            for rid, stat in inn["bat_stats"].items():
                out[rid] = out.get(rid, 0) + int(stat.get("balls") or 0)
    return out


def start_innings(state):
    """Open the next innings. Returns its view."""
    n = state["innings_no"]
    if state["view"] is not None or state["next_action"] != A_BREAK or n > R.INNINGS:
        raise ValueError("The next innings can't start now.")
    bat_i, bowl_i = batting_idx(state), bowling_idx(state)
    bat, bowl = team(state, bat_i), team(state, bowl_i)
    with seeded(state, "mtest-build", n):
        view = cm.build_cipl_state(
            match_id=state["match_id"], overs=innings_overs(state),
            bat_user_id=bat["team_id"], bowl_user_id=bowl["team_id"],
            bat_user_tg=bat["user_tg"], bowl_user_tg=bowl["user_tg"],
            bat_xi=list(bat["xi"]), bowl_xi=list(bowl["xi"]),
            bat_team_name=bat["name"], bowl_team_name=bowl["name"],
            chat_id=state["chat_id"], pitch_type=state["pitch_type"],
            is_private=state["is_private"], stadium=state["stadium"],
            bat_team_code=bat["code"], bowl_team_code=bowl["code"],
            bat_team_emoji=bat["emoji"], bowl_team_emoji=bowl["emoji"],
            conditions=state["conditions"],
            rng_seed=(state["rng_seed"] ^ (0x9E3779B97F4A7C15 * n)) & ((1 << 62) - 1))
    view["wicket_limit"] = R.spec(state["fmt"])["wickets"]
    view["mtest"] = {
        "fmt": state["fmt"], "innings": n, "draw": False, "new_ball_at": 0,
        "balls_before": state["overs_used"] * 6,
        "bat_before": balls_faced(state, bat_i),
    }
    F.open_innings(state, view, bat_i, bowl_i)
    if n == R.INNINGS:
        previous = state["archive"][-1]
        view.update(innings=2, target=target(state), inn1_runs=target(state) - 1,
                    inn1_wickets=previous["wickets"], inn1_overs=previous["overs"])
    state["view"] = view
    state["next_action"] = A_PICK_CIPL_BOWLER
    return view


def play_over(state, bowler, bat_approach, bowl_approach):
    """Bowl one over and move the match on. Returns the engine's summary."""
    view = state["view"]
    mt = view["mtest"]
    if mt["draw"] and bat_approach not in R.DRAW_APPROACHES:
        raise ValueError("Playing for the draw: choose Defensive or Rotate Strike.")
    view.update(current_bowler=bowler, batting_approach=bat_approach,
                bowling_approach=bowl_approach)
    before = match_overs_bowled(state)
    F.before_over(view)
    with seeded(state, "mtest-over", state["innings_no"], view["current_over"]):
        summary = cm.simulate_over(view)
    passed = mt["draw"] and view["total_runs"] >= target(state)
    F.after_over(view, bowler["roster_id"])
    if _record_days(state, before):
        F.overnight(view)
    if passed or cm.is_innings_over(view):
        close_innings(state)
    else:
        state["next_action"] = A_PICK_CIPL_BOWLER
    return summary


def _record_days(state, before):
    """Note close of play for each day this over completed. True if one was."""
    view = state["view"]
    done = R.days_done(state["fmt"], before + 1)
    for day in range(R.days_done(state["fmt"], before) + 1, done + 1):
        state["days"].append({
            "day": day, "code": team(state, batting_idx(state))["code"],
            "runs": view["total_runs"], "wickets": view["total_wickets"],
            "situation": situation(state)})
    return done > R.days_done(state["fmt"], before)


def _filed(state, view, declared=False):
    """An innings as the archive keeps it."""
    return dict(
        {k: view.get(k) for k in _ARCHIVE_KEYS},
        n=state["innings_no"], bat=batting_idx(state), bowl=bowling_idx(state),
        runs=view["total_runs"], wickets=view["total_wickets"], balls=cm.balls_bowled(view),
        overs=cm.format_overs(view), max_overs=view["overs"], declared=declared,
        all_out=view["total_wickets"] >= view["wicket_limit"])


def close_innings(state, *, declared=False, drew=None, rest=F.INNINGS_REST):
    """File the innings in progress and move on: next innings, choice or result.

    ``drew``: the side batting last can no longer win, so it saves the match
    unless it was bowled out. Left out, it is whether that captain called it.
    """
    view = state["view"]
    drew = view["mtest"]["draw"] if drew is None else drew
    n = state["innings_no"]
    used = -(-cm.balls_bowled(view) // 6)
    if view.get("partnership_balls") or view.get("partnership_runs"):
        order = view["batting_order"]
        view.setdefault("partnership_history", []).append({
            "wicket": view["total_wickets"] + 1, "notout": True,
            "batsman1": order[view["striker_idx"]]["name"],
            "batsman2": order[view["non_striker_idx"]]["name"],
            "runs": view.get("partnership_runs", 0), "balls": view.get("partnership_balls", 0)})
    state["archive"].append(_filed(state, view, declared))
    F.close_innings(state, view, batting_idx(state), bowling_idx(state), rest)
    if n == R.INNINGS:
        _settle_last(state, drew)
        return
    state["view"] = None
    state["overs_used"] += used
    state["innings_no"] += 1
    if n == 2 and R.follow_on_due(state["fmt"], lead(state, state["archive"][0]["bat"])):
        state["next_action"] = A_FOLLOW_ON
        return
    if n == 3:
        batted = state["archive"][2]["bat"]
        behind = -lead(state, batted)
        # Level at this point still needs one run, so the last innings is played.
        if behind > 0:
            finish(state, INNINGS_WIN, 1 - batted, behind)
            return
    state["next_action"] = A_BREAK


def _settle_last(state, drew):
    """Settle the last innings. The view is kept until the score is read."""
    inn = state["archive"][-1]
    chasing, short = inn["bat"], target(state) - 1 - state["view"]["total_runs"]
    state["overs_used"] += -(-inn["balls"] // 6)
    state["view"] = None
    if drew:
        # Shut out, a side can no longer win, but it hasn't lost from in front.
        if inn["all_out"] and short > 0:
            finish(state, RUNS, 1 - chasing, short)
        elif inn["all_out"] and short == 0:
            finish(state, TIE)
        else:
            finish(state, DRAW)
    elif short < 0:
        finish(state, WICKETS, chasing, R.spec(state["fmt"])["wickets"] - inn["wickets"])
    elif short == 0:
        finish(state, TIE)
    else:
        finish(state, RUNS, 1 - chasing, short)


def finish(state, kind, winner=None, margin=0):
    """End the match with this result."""
    if kind == DRAW:
        text = "Match drawn"
    elif kind == TIE:
        text = "Match tied"
    else:
        s = "" if margin == 1 else "s"
        how = {RUNS: f"{margin} run{s}", WICKETS: f"{margin} wicket{s}",
               INNINGS_WIN: f"an innings and {margin} run{s}"}[kind]
        text = f"{team(state, winner)['name']} win by {how}"
    state["view"] = None
    state["status"] = "completed"
    state["next_action"] = A_COMPLETED
    state["result"] = {"kind": kind, "winner": winner, "margin": margin, "text": text}


# ── captains' decisions ──────────────────────────────────────────────

def _open_decision(state):
    """No ball of this over has been bowled, so the innings can still turn."""
    return state["view"] is not None and state["next_action"] in (
        A_PICK_CIPL_BOWLER, A_PICK_BOWL_APPROACH, A_PICK_BAT_APPROACH)


def still_behind(state):
    """Runs the side batting third has yet to wipe off. Declaring before then can
    only lose by an innings, so it is never offered."""
    return max(0, -lead(state)) if state["innings_no"] == 3 and state["view"] else 0


def can_declare(state):
    return (_open_decision(state) and R.can_declare(state["view"])
            and not still_behind(state))


def why_no_declaration(state, when):
    """What to tell a captain who can't declare. ``when`` is when they could."""
    behind = still_behind(state)
    if behind:
        return (f"You still trail by {behind}: declaring now would lose by an innings. "
                "To give up the match, use /endmatch.")
    return f"You can declare {when}, in any innings but the last."


def declare(state):
    if not can_declare(state):
        raise ValueError(why_no_declaration(
            state, "between overs, after batting at least one over"))
    state["declared"].append(state["innings_no"])
    close_innings(state, declared=True)


def can_play_for_draw(state):
    return _open_decision(state) and R.can_play_for_draw(state["view"])


def play_for_draw(state):
    if not can_play_for_draw(state):
        raise ValueError(
            "You can only play for the draw in the last innings, with at least "
            f"{R.spec(state['fmt'])['draw_from']} overs left.")
    view = state["view"]
    view["mtest"]["draw"] = True
    view["target"] = None
    state["draw_called"] = view["current_over"]


def can_take_new_ball(state):
    return (state["view"] is not None and state["next_action"] == A_PICK_CIPL_BOWLER
            and R.can_take_new_ball(state["view"]))


def take_new_ball(state):
    if not can_take_new_ball(state):
        raise ValueError(f"A new ball is due after {R.NEW_BALL_AFTER} overs.")
    state["view"]["mtest"]["new_ball_at"] = cm.balls_bowled(state["view"])


def choose_follow_on(state, enforce):
    """The leading captain's call once the second innings has closed."""
    if state["next_action"] != A_FOLLOW_ON:
        raise ValueError("There is no follow-on decision to make.")
    leader = state["archive"][0]["bat"]
    state["follow_on"] = bool(enforce)
    if enforce:
        state["order"][2:] = [1 - leader, leader]
    state["next_action"] = A_BREAK


def actor_idx(state):
    """Which team's captain the match is waiting on."""
    action = state["next_action"]
    if is_completed(state):
        return None
    if action == A_FOLLOW_ON:
        return state["archive"][0]["bat"]
    if action in (A_PICK_CIPL_BOWLER, A_PICK_BOWL_APPROACH):
        return bowling_idx(state)
    return batting_idx(state)


def innings_played(state):
    """Every innings with a score, and the one a forfeit cut short."""
    return state["archive"] + ([state["cut_short"]] if state.get("cut_short") else [])


def forfeit(state, idx):
    """Team ``idx`` gives the match up; the other captain wins.

    The innings in progress is kept for the scoreboard. It counts for nothing.
    """
    winner = 1 - idx
    if state["view"] is not None and cm.balls_bowled(state["view"]):
        state["cut_short"] = _filed(state, state["view"])
    state["view"] = None
    state["status"] = "completed"
    state["next_action"] = A_COMPLETED
    state["result"] = {"kind": "forfeit", "winner": winner, "margin": 0,
                       "text": f"{team(state, winner)['name']} win by forfeit"}
