"""Draw the CIPL scoreboard samples: ``python3 -m tools.cipl_card_samples OUT``.

Matches are played by the real engine with made-up ratings, so every figure on
a sample is one the bot could show. ``seed`` picks the match.
"""

import copy
import random
import sys
from pathlib import Path

from services import cipl_card_image as card, cipl_match as cm, score_projection

TEAMS = {
    "CSK": ("Chennai Super Kings", "#f7c81e", [
        ("Ruturaj Gaikwad", 87, 20), ("Rachin Ravindra", 84, 74), ("Shivam Dube", 85, 66), ("Dewald Brevis", 85, 50),
        ("Ravindra Jadeja", 82, 86), ("MS Dhoni", 84, 20), ("Sam Curran", 78, 82), ("Jamie Overton", 74, 81),
        ("Noor Ahmad", 40, 88), ("Khaleel Ahmed", 30, 83), ("Matheesha Pathirana", 28, 87)]),
    "RR": ("Rajasthan Royals", "#ea1a85", [
        ("Yashasvi Jaiswal", 89, 40), ("Vaibhav Suryavanshi", 89, 30), ("Riyan Parag", 84, 72), ("Dhruv Jurel", 82, 20),
        ("Shimron Hetmyer", 84, 20), ("Donovan Ferreira", 81, 60), ("Wanindu Hasaranga", 72, 87), ("Jofra Archer", 62, 88),
        ("Ravi Bishnoi", 40, 86), ("Sandeep Sharma", 30, 84), ("Nandre Burger", 28, 86)]),
}


def eleven(code, base):
    rows = []
    for i, (name, bat, bowl) in enumerate(TEAMS[code][2]):
        kind = "Bowler" if bowl > bat + 8 else "All-rounder" if bowl >= 72 else "Wicket Keeper" if name in ("MS Dhoni", "Dhruv Jurel") else "Batsman"
        spin = name in {"Ravindra Jadeja", "Noor Ahmad", "Wanindu Hasaranga", "Ravi Bishnoi", "Rachin Ravindra"}
        rows.append({"roster_id": base + i, "player_id": base + i, "name": name, "category": kind, "country": "India",
                     "rating": max(bat, bowl), "bat_rating": bat, "bowl_rating": bowl, "bat_hand": "Right",
                     "bowl_hand": "Right", "bowl_style": "Leg Spin" if spin else "Fast", "traits": []})
    return rows


def new_match(seed, first, second, pitch):
    random.seed(seed)
    return cm.build_cipl_state(
        match_id=seed, overs=20, bat_user_id=1, bowl_user_id=2, bat_user_tg=1, bowl_user_tg=2,
        bat_xi=eleven(first, 100), bowl_xi=eleven(second, 200), bat_team_name=TEAMS[first][0],
        bowl_team_name=TEAMS[second][0], chat_id=1, pitch_type=pitch, bat_team_code=first,
        bowl_team_code=second, rng_seed=seed)


def pick_bowler(state):
    options = [p for p in cm.eligible_bowlers(state) if p["bowl_rating"] >= 72] or cm.eligible_bowlers(state)
    state["current_bowler"] = random.choice(options[:5])


def play(state, overs=None):
    while not cm.is_innings_over(state) and (overs is None or len(state["over_runs"]) < overs):
        pick_bowler(state)
        state["bowling_approach"], state["batting_approach"] = "balanced", random.choice(("balanced", "aggressive"))
        cm.simulate_over(state)


def colours(state):
    return [TEAMS[state["bat_team_code"]][1], TEAMS[state["bowl_team_code"]][1]]


def live(state, turn):
    """The board for one pick. The match itself is left as it was."""
    held, state = random.getstate(), copy.deepcopy(state)
    if turn != card.BOWLER:
        pick_bowler(state)
    ahead = score_projection.project_first_innings(state) or {}
    random.setstate(held)
    return card.render_live(card.live_view(
        state, turn, colours=colours(state), win=score_projection.chase_win_chance(state),
        projected=ahead.get("expected"), par=score_projection.pitch_par(state)))


def samples(seed):
    state = new_match(seed, "CSK", "RR", "Dusty")
    yield "1-first-ball", live(state, card.BAT)
    play(state, 5)
    yield "2-first-innings", live(state, card.BOWLER)
    play(state)
    yield "3-innings-card", card.render_innings(card.innings_view(state, colours=colours(state), title="1st innings"))
    cm.end_first_innings(state)
    play(state, 14)
    if not cm.is_innings_over(state):
        yield "4-chase", live(state, card.BAT)
    play(state, 19)
    if not cm.is_innings_over(state):
        yield "5-last-over", live(state, card.BOWLER)


def main(out, seed=6):
    folder = Path(out)
    folder.mkdir(parents=True, exist_ok=True)
    # A run can skip a picture; do not leave another match's in its place.
    for name in ("1-first-ball", "2-first-innings", "3-innings-card", "4-chase", "5-last-over"):
        (folder / f"{name}.png").unlink(missing_ok=True)
    for name, image in samples(int(seed)):
        image.save(folder / f"{name}.png")


if __name__ == "__main__":
    main(*sys.argv[1:])
