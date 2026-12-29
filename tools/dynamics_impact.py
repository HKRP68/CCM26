"""How much a happy team gains over an unhappy one of the same ability.

    python3 -m tools.dynamics_impact [MATCHES] [light normal strong extreme talk]
    python3 -m tools.dynamics_impact 1500 head bat pace spin field mental staff unpaid shaken

Both sides field the same eleven, so 50% is no effect at all. Matches are played
by the real engine, each side batting first half the time. 1,500 matches give a
result within about 2.5 points and take under a minute for each case.
"""

import logging
import random
import sys
from multiprocessing import Pool

from services import cipl_match as cm, club_coaches, tournament_dynamics as TD
from services.tournament_dynamics_config import DEFAULTS, match_power
from tools import cipl_card_samples as played

HAPPY = dict(morale=75, unity=68, cpi=65, fans=90000)
SAD = dict(morale=35, unity=45, cpi=40, fans=28000)
LEVEL = dict(morale=50, unity=50, cpi=50, fans=40000)
CASES = {
    "light": ("light", HAPPY, SAD), "normal": ("normal", HAPPY, SAD), "strong": ("strong", HAPPY, SAD),
    "extreme": ("strong", dict(morale=95, unity=95, cpi=90, fans=120000), dict(morale=8, unity=15, cpi=15, fans=20000)),
    # The talks should be a real choice: neither may simply be better.
    # A three-star coach of each kind, all six, and a club in trouble, against a club without any.
    **{kind: ("normal", dict(LEVEL, coaches={kind: 3 * worth}), LEVEL) for kind, worth in club_coaches.POWER.items()},
    "staff": ("normal", dict(LEVEL, coaches={kind: 3 * worth for kind, worth in club_coaches.POWER.items()}), LEVEL),
    "unpaid": ("normal", dict(LEVEL, coaches=dict(trouble=club_coaches.ANGRY)), LEVEL),
    "shaken": ("normal", dict(LEVEL, coaches=dict(trouble=club_coaches.SHAKEN)), LEVEL),
    "talk": ("strong", dict(LEVEL, talk="attack"), dict(LEVEL, talk="calm")),
}


def _side(xi, team, strength, home):
    """The figures ``build_match_snapshot`` would freeze, without a database."""
    mp, talk = match_power(DEFAULTS, strength), DEFAULTS["talks"].get(team.get("talk"), {})
    nudge = TD._small_team_nudge(team["morale"], team["unity"], mp) + (TD.crowd_bonus(team["fans"], mp) if home else 0)
    deltas = {p["roster_id"]: {key: nudge + mp["talk"] * talk.get(key, 0) for key in ("bat", "bowl")} for p in xi}
    band, coaches = TD._captaincy_band(team["cpi"], False, mp), team.get("coaches", {})
    TD.coach_deltas(xi, coaches, mp["coaches"], deltas)
    band["lean"] = min(1.0, band["lean"] + coaches.get("mental", 0) * mp["coaches"])
    return {"captain_roster_id": None, "captaincy_band": band, "fielding": coaches.get("field", 0) * mp["coaches"],
            "rating_deltas": TD.cap_rating_deltas(deltas, mp["combined_cap"], reserve=mp["captaincy_band_rating_equiv"])}


def play(job):
    """1 when the first team of the case wins, 0 when it loses, a half for a tie."""
    seed, name = job
    logging.disable(logging.CRITICAL)
    strength, one, two = CASES[name]
    first = seed % 2 == 0
    xis = [played.eleven("CSK", 100), played.eleven("CSK", 200)]
    sides = [_side(xis[0], one, strength, True), _side(xis[1], two, strength, False)]
    for xi, side in zip(xis, sides):
        TD.apply_snapshot_to_xi(xi, side)
    if not first:
        xis.reverse(), sides.reverse()
    random.seed(seed)
    state = cm.build_cipl_state(
        match_id=seed, overs=20, bat_user_id=1, bowl_user_id=2, bat_user_tg=1, bowl_user_tg=2, bat_xi=xis[0], bowl_xi=xis[1],
        bat_team_name="One", bowl_team_name="Two", chat_id=1, pitch_type="Flat", bat_team_code="A", bowl_team_code="B", rng_seed=seed)
    state["dynamics"] = {"enabled": True, "sides": sides}
    played.play(state)
    cm.end_first_innings(state)
    played.play(state)
    result = cm.compute_result(state)
    return .5 if result["tie"] else float((result["margin_type"] == "runs") == first)


def main(matches=1500, *names):
    with Pool(3) as pool:
        for name in names or ("light", "normal", "strong"):
            share = sum(pool.map(play, [(seed, name) for seed in range(int(matches))], chunksize=25)) / int(matches)
            print(f"{name:8} {100 * share:5.1f}% +/- {196 * (share * (1 - share) / int(matches)) ** .5:.1f}", flush=True)


if __name__ == "__main__":
    main(*sys.argv[1:])
