"""Draw the Lets Play card duel: ``python3 -m tools.letsplay_duel_sample OUT.png [seed]``.

The match is played by the real engine with made-up squads and ratings.
"""

import random
import sys
import time

from services import cipl_card_image as board, cipl_match as cm, letsplay_duel_image as card, score_projection
from tools import cipl_card_samples as made

SQUADS = {
    "CSK": ("Thunder Kings", "#1f6feb", [
        ("Travis Head", 90, 60), ("Rohit Sharma", 89, 20), ("Suryakumar Yadav", 91, 20), ("Heinrich Klaasen", 90, 20),
        ("Hardik Pandya", 86, 84), ("Rinku Singh", 83, 30), ("Axar Patel", 78, 86), ("Marco Jansen", 72, 85),
        ("Rashid Khan", 66, 93), ("Jasprit Bumrah", 30, 95), ("Mohammed Siraj", 24, 86)]),
    "RR": ("Royal Strikers", "#d61f45", [
        ("Abhishek Sharma", 91, 60), ("Jos Buttler", 89, 20), ("Virat Kohli", 92, 20), ("Nicholas Pooran", 88, 20),
        ("Glenn Maxwell", 85, 76), ("Tristan Stubbs", 84, 30), ("Sam Curran", 77, 82), ("Mitchell Santner", 70, 86),
        ("Kagiso Rabada", 40, 90), ("Kuldeep Yadav", 28, 89), ("Trent Boult", 26, 88)]),
}
CODES = {"CSK": "TK", "RR": "RS"}


def hands(state):
    """Batters not yet in, and the other bowlers with overs left."""
    waiting = state["batting_order"][int(state["next_batsman_idx"]):]
    now = (state.get("current_bowler") or {}).get("roster_id")
    pool = []
    for player in state["bowl_xi"]:
        left = cm.quota_for(state, player) - (state["bowl_stats"].get(str(player["roster_id"])) or {}).get("balls", 0) // 6
        if player["roster_id"] != now and left > 0 and player["bowl_rating"] >= 60:
            pool.append([player["name"], player["bowl_rating"], left])
    return ([[p["name"], p["bat_rating"], None] for p in waiting],
            sorted(pool, key=lambda row: -row[1]))


def sample(seed=34, overs=15, turn=card.BAT):
    made.TEAMS.update(SQUADS)
    state = made.new_match(seed, "CSK", "RR", "Dusty")
    made.play(state)
    cm.end_first_innings(state)
    made.play(state, overs)
    made.pick_bowler(state)
    view = board.live_view(state, turn, colours=made.colours(state), win=score_projection.chase_win_chance(state))
    view["a"][0], view["b"][0] = CODES[view["a"][0]], CODES[view["b"][0]]
    view["hand"], view["pool"] = hands(state)
    return view


def main(out, seed=34):
    random.seed(int(seed))
    view = sample(int(seed))
    start = time.time()
    card.render_live(view).save(out)
    first, start = time.time() - start, time.time()
    card.render_live(view)
    print(view, round(first, 2), round(time.time() - start, 2))


if __name__ == "__main__":
    main(*sys.argv[1:])
