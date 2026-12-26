"""Draw the Lets Play scoreboard sample: ``python3 -m tools.letsplay_card_sample OUT [seed]``.

The match is played by the real engine with made-up squads and ratings.
"""

import random
import sys
import time

from services import cipl_card_image as board, cipl_match as cm, letsplay_card_image as card, score_projection
from tools import cipl_card_samples as made


def best(state):
    """The most telling figures so far, a wicket counted as 22 runs."""
    found = []
    for xi, bats, bowls in ((state["bat_xi"], state["bat_stats"], state.get("inn1_bowl_stats") or {}),
                            (state["bowl_xi"], state.get("inn1_bat_stats") or {}, state["bowl_stats"])):
        for player in xi:
            bat, bowl = (rows.get(str(player["roster_id"])) or {} for rows in (bats, bowls))
            found.append((bat.get("runs", 0), player["name"], f"{bat.get('runs', 0)} ({bat.get('balls', 0)})"))
            found.append((bowl.get("wickets", 0) * 22, player["name"], f"{bowl.get('wickets', 0)}/{bowl.get('runs', 0)}"))
    value, name, figures = max(found)
    return [board._latin(name), figures] if value else None


def sample(seed=19):
    made.TEAMS["CSK"] = ("Thunder Kings", "#1f6feb", made.TEAMS["CSK"][2])
    made.TEAMS["RR"] = ("Royal Strikers", "#d61f45", made.TEAMS["RR"][2])
    state = made.new_match(seed, "CSK", "RR", "Dusty")
    made.play(state)
    cm.end_first_innings(state)
    made.play(state, 15)
    made.pick_bowler(state)
    code = {"CSK": "TK", "RR": "RS"}
    view = board.live_view(state, card.BAT, colours=made.colours(state), win=score_projection.chase_win_chance(state))
    view["a"][0], view["b"][0] = code[view["a"][0]], code[view["b"][0]]
    return {**view, "best": best(state)}


def main(out, seed=19):
    random.seed(int(seed))
    view = sample(int(seed))
    start = time.time()
    card.render_live(view).save(out)
    print(view, round(time.time() - start, 2))


if __name__ == "__main__":
    main(*sys.argv[1:])
