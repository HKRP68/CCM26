"""Server-side selection rules shared by CIPL and official event checkpoints."""

from engine.approach_modifiers import BATTING_APPROACHES, BOWLING_APPROACHES
from services import cipl_match
from services import ispl_rules
from services.match_state_store import (
    A_PICK_BAT_APPROACH, A_PICK_BOWL_APPROACH, A_PICK_CIPL_BOWLER, A_PICK_CIPL_NEW_BATSMAN,
    A_PICK_F50_OVER, A_PICK_F50_BOWLER, A_PICK_TAPE_OVER, A_PICK_BATTING_PP,
)

PICK_BOWLER = "bowler"
PICK_BOWL_APPROACH = "bowl_approach"
PICK_BAT_APPROACH = "bat_approach"
PICK_NEW_BATSMAN = "new_batsman"
# ISPL special-over decisions (services/ispl_rules.py).
PICK_F50_OVER = "f50_over"        # value: 0 = decline, else the over (6/7/8)
PICK_F50_BOWLER = "f50_bowler"    # value: roster id of the challenged bowler
PICK_TAPE_OVER = "tape_over"      # value: 0 = no, 1 = bowl this over with the tape ball
PICK_BATTING_PP = "batting_pp"    # value: 0 = no, 1 = take the batting powerplay now

PICK_ACTION = {
    PICK_BOWLER: A_PICK_CIPL_BOWLER,
    PICK_BOWL_APPROACH: A_PICK_BOWL_APPROACH,
    PICK_BAT_APPROACH: A_PICK_BAT_APPROACH,
    PICK_NEW_BATSMAN: A_PICK_CIPL_NEW_BATSMAN,
    PICK_F50_OVER: A_PICK_F50_OVER,
    PICK_F50_BOWLER: A_PICK_F50_BOWLER,
    PICK_TAPE_OVER: A_PICK_TAPE_OVER,
    PICK_BATTING_PP: A_PICK_BATTING_PP,
}
ALREADY_CHOSEN = {
    PICK_BOWLER: "Bowler already chosen.",
    PICK_BOWL_APPROACH: "Already chosen.",
    PICK_BAT_APPROACH: "Already chosen.",
    PICK_NEW_BATSMAN: "The new batsman is already in.",
    PICK_F50_OVER: "The 50-50 over is already set.",
    PICK_F50_BOWLER: "The 50-50 bowler is already set.",
    PICK_TAPE_OVER: "Already chosen.",
    PICK_BATTING_PP: "Already chosen.",
}
PICK_FIELD = {
    PICK_BOWLER: "current_bowler",
    PICK_BOWL_APPROACH: "bowling_approach",
    PICK_BAT_APPROACH: "batting_approach",
}
#: Which captain owns each ISPL decision — "bat" or "bowl".
ISPL_PICK_SIDE = {
    PICK_F50_OVER: "bat",
    PICK_F50_BOWLER: "bat",
    PICK_TAPE_OVER: "bowl",
    PICK_BATTING_PP: "bat",
}


def validate(state, next_action, kind, value):
    """Return the selected player or Approach key for the current turn."""
    if kind not in PICK_ACTION or type(value) is not int:
        raise ValueError("Invalid selection.")
    if next_action != PICK_ACTION[kind]:
        raise ValueError(ALREADY_CHOSEN[kind])
    if (kind != PICK_NEW_BATSMAN and cipl_match.odi_approach.is_v2(state)
            and cipl_match.awaiting_new_batsman(state)):
        raise ValueError("The over is already in progress.")
    if kind == PICK_BOWLER:
        for player in cipl_match.eligible_bowlers(state):
            if player["roster_id"] == value:
                return player
        raise ValueError("That bowler isn't eligible for this over.")
    if kind == PICK_NEW_BATSMAN:
        if not cipl_match.needs_new_batsman(state):
            raise ValueError(ALREADY_CHOSEN[kind])
        for player in cipl_match.available_batsmen(state):
            if player["roster_id"] == value:
                return player
        raise ValueError("That batsman isn't available.")
    if kind == PICK_F50_OVER:
        if value == 0:
            return 0                      # declined — over 8 is forced
        if value not in ispl_rules.fifty50_selectable_overs(state):
            raise ValueError("That over can no longer carry the 50-50.")
        return value
    if kind == PICK_F50_BOWLER:
        for player in ispl_rules.fifty50_eligible_bowlers(state):
            if player["roster_id"] == value:
                return player
        raise ValueError("That bowler can't be challenged for the 50-50 over.")
    if kind == PICK_TAPE_OVER:
        if value not in (0, 1):
            raise ValueError("Invalid selection.")
        due = ispl_rules.tape_due(state)
        if due is None:
            raise ValueError(ALREADY_CHOSEN[kind])
        if due == "forced" and value == 0:
            raise ValueError("You must bowl your tape-ball over now.")
        return value
    if kind == PICK_BATTING_PP:
        if value not in (0, 1):
            raise ValueError("Invalid selection.")
        due = ispl_rules.batting_pp_due(state)
        if due is None:
            raise ValueError(ALREADY_CHOSEN[kind])
        if due == "forced" and value == 0:
            raise ValueError("This is the last over you can take the batting powerplay.")
        return value
    options = BOWLING_APPROACHES if kind == PICK_BOWL_APPROACH else BATTING_APPROACHES
    if not 0 <= value < len(options):
        raise ValueError("Invalid approach.")
    return options[value][0]


def apply(state, kind, selected):
    """Apply a validated choice before the match advances to its next turn."""
    if kind == PICK_NEW_BATSMAN:
        return cipl_match.bring_in_batsman(state, selected["roster_id"])
    if kind == PICK_F50_OVER:
        if selected == 0:
            # Declined: over 8 becomes a compulsory 50-50 and the batting
            # captain gets no bowler choice (§59b-iii).
            state["fifty50"] = ispl_rules.declined_fifty50(state)
        else:
            state["fifty50"] = {
                "over": int(selected), "target": ispl_rules.FIFTY50_MIN_TARGET,
                "bowler_rid": None, "bowler_name": None,
                "forced": False, "resolved": False,
            }
        return
    if kind == PICK_F50_BOWLER:
        f50 = dict(state.get("fifty50") or {})
        f50["bowler_rid"] = selected["roster_id"]
        f50["bowler_name"] = selected.get("name")
        state["fifty50"] = f50
        return
    if kind == PICK_TAPE_OVER:
        if selected:
            overs = list(state.get("tape_overs") or [])
            now = ispl_rules.current_over(state)
            if now not in overs:
                overs.append(now)
            state["tape_overs"] = sorted(overs)
        else:
            # Recorded as considered-and-declined for this over so the prompt
            # is not repeated; tape_due() keys off the over number.
            state.setdefault("tape_declined", [])
            if ispl_rules.current_over(state) not in state["tape_declined"]:
                state["tape_declined"].append(ispl_rules.current_over(state))
        return
    if kind == PICK_BATTING_PP:
        if selected:
            state["batting_pp"] = ispl_rules.current_over(state)
        else:
            state.setdefault("batting_pp_declined", [])
            if ispl_rules.current_over(state) not in state["batting_pp_declined"]:
                state["batting_pp_declined"].append(ispl_rules.current_over(state))
        return
    state[PICK_FIELD[kind]] = selected


def human_picks_batsman(state):
    """Only stop for an incoming-batter pick when a human bats against AI."""
    bot = state.get("bot_user_id")
    return bool(state.get("is_bot_match") and (bot is None or state["bat_team_id"] != bot))
