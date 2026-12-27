"""Draw the Season 7 graphics with made-up scores: ``python3 -m tools.s7_samples OUT``."""

import copy
import sys
from pathlib import Path

from services import cipl_card_image as league, cipl_match as cm, score_projection
from services.s7 import award, board, brand, caps, day, matchday, milestone, playoffs, preview, scorecard, summary
from tools import cipl_card_samples as played


HOW = {"Ravindra Jadeja": "Left-arm Orthodox", "Khaleel Ahmed": "Left-arm Fast", "Noor Ahmad": "Left-arm Wrist Spin", "Sam Curran": "Left-arm Medium",
       "Nandre Burger": "Left-arm Fast", "Riyan Parag": "Right-arm Off Spin", "Sandeep Sharma": "Right-arm Medium"}


def boards(seed=6, first="Kochi Tuskers Kerala", second="Atlético Kolkata Thunderbolts"):
    """The approach board through one match, played by the real engine."""
    names = {"CSK": first, "RR": second}

    def dressed(view, draw):
        sides = [brand.side(names[view[which][0]]) for which in "ab"]
        for which, who in zip("ab", sides):
            view[which] = [who.code, who.name]
        view["bowl"] = [{**p, "st": HOW.get(p["n"], p["st"])} for p in view["bowl"]]
        return draw(view, *sides)

    def live(state, turn):
        held, state = played.random.getstate(), copy.deepcopy(state)
        if turn != league.BOWLER:
            played.pick_bowler(state)
        ahead = score_projection.project_first_innings(state) or {}
        played.random.setstate(held)
        view = league.live_view(state, turn, colours=("#000000",) * 2, win=score_projection.chase_win_chance(state),
                                projected=ahead.get("expected"), par=score_projection.pitch_par(state))
        return dressed(board._attributes(state, view), board.draw_live)
    state = played.new_match(seed, "CSK", "RR", "Dusty")
    yield "4-approach-first-ball", live(state, league.BAT)
    played.play(state, 5)
    yield "4-approach-first-innings", live(state, league.BOWLER)
    played.play(state)
    yield "4-approach-innings-break", dressed(
        {**board._attributes(state, league.innings_view(state, colours=("#000000",) * 2, title="End of the 1st innings")), "or": state["over_runs"], "ow": state["over_wkts"]}, board.draw_innings)
    cm.end_first_innings(state)
    played.play(state, 14)
    if not cm.is_innings_over(state):
        yield "4-approach-chase", live(state, league.BAT)


def samples():
    yield "1-match-summary", summary.draw(preview.summary_view())
    side = brand.franchise
    common = dict(score="142/3", overs="15.2", run_rate="9.26", team_wickets=3, venue="Greenfield Stadium")
    yield "2-milestone-fifty", milestone.draw(milestone.moment("fifty", dict(
        common, player="Sanju Samson", runs=52, balls=29, fours=5, sixes=3, opponent="Atlético Kolkata Thunderbolts"), side("Kochi Tuskers Kerala")))
    yield "2-milestone-century", milestone.draw(milestone.moment("century", dict(
        common, player="Abhishek Sharma", runs=101, balls=48, fours=9, sixes=7, opponent="Trichy Titans"), side("Gujarati Sherrs")))
    yield "2-milestone-five-wickets", milestone.draw(milestone.moment("five_fer", dict(
        common, player="Varun Chakaravarthy", wickets=5, runs_conceded=19, bowling_overs="4.0", economy="4.75", opponent="Bihar Babuaans"), side("Tamil Nadu Dragons")))
    yield "2-milestone-hat-trick", milestone.draw(milestone.moment("hattrick", dict(
        common, player="Arshdeep Singh", wickets=3, runs_conceded=22, bowling_overs="3.4", economy="6.00", opponent="Hyderabad Lions"), side("Bihar Babuaans")))
    yield "2-milestone-partnership", milestone.draw(milestone.moment("partnership_100", dict(
        common, partnership=104, batter1="Virat Kohli", batter1_runs=61, batter1_balls=38, batter2="Suryakumar Yadav", batter2_runs=43,
        batter2_balls=22, opponent="Lucknow Nawabs"), side("Hastinapur Yodha")))
    yield "2-milestone-team-200", milestone.draw(milestone.moment("team_200", dict(
        common, score="203/4", overs="18.5", run_rate="10.78", team_wickets=4, opponent="Dehradun Blaze"), side("Vindhya Imperials")))
    yield "3-tournament-milestone-runs", milestone.draw_season(dict(
        who=side("Kochi Tuskers Kerala"), number="500", unit="RUNS", name="SANJU SAMSON", tag="1ST TO GET THERE",
        tiles=[("INNINGS", 11), ("AVERAGE", "62.50"), ("STRIKE RATE", "158"), ("BEST", "104*")], foot="CMU SEASON 7  ·  MOST RUNS: 1ST"))
    yield "3-tournament-milestone-sixes", milestone.draw_season(dict(
        who=None, number="1,000", unit="SIXES", name="CMU SEASON 7", tag="", tiles=[("MATCHES", 71), ("RUNS", "24,812"), ("WICKETS", 903), ("SIXES A MATCH", "14.1")],
        foot="HIT BY LIAM LIVINGSTONE  ·  LOS REYES JAIPUR"))
    yield from boards()
    yield "5-player-of-the-match", award.draw(preview.award_view())
    yield "6-day-fixtures", day.draw(preview.day_view())
    yield "6-day-results", day.draw(preview.day_view(done=True))
    yield "6-match-day", matchday.draw(preview.matchday_view())
    yield "6-the-final", matchday.draw(preview.matchday_view(final=True))
    yield "9-orange-cap", caps.draw(preview.caps_view("orange"))
    yield "9-purple-cap", caps.draw(preview.caps_view("purple"))
    yield "7-playoffs", playoffs.draw(preview.bracket_view())
    yield "7-champions", playoffs.draw_champions(preview.champions_view())
    yield from scorecards()


def scorecards(seed=6, first="Kochi Tuskers Kerala", second="Atlético Kolkata Thunderbolts"):
    """The four scorecards of one match."""
    state = played.new_match(seed, "CSK", "RR", "Dusty")
    played.play(state)
    cm.end_first_innings(state)
    played.play(state)
    state.update(tournament_id=1, match_id=1)
    for key in ("bat_team_name", "bowl_team_name", "inn1_bat_team", "inn1_bowl_team"):
        state[key] = first if state[key].startswith("C") else second
    for card in scorecard.cards(state):
        draw = scorecard.draw_batting if card["card_type"] == "batting" else scorecard.draw_bowling
        yield f"8-{card['card_type']}-{card['innings']}", draw(scorecard.view_of(None, card["card_type"], card["payload"]))


def main(out):
    folder = Path(out)
    folder.mkdir(parents=True, exist_ok=True)
    for name, image in samples():
        image.save(folder / f"{name}.png")


if __name__ == "__main__":
    main(*sys.argv[1:])
