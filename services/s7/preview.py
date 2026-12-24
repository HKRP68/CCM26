"""Every Season 7 card with made-up scores, for the admin page and the samples."""

import base64
import html

from services.s7 import board, brand as B, milestone, summary


def _sides(sides):
    return (list(sides) + [B.franchise("Kochi Tuskers Kerala"), B.franchise("Atlético Kolkata Thunderbolts")])[:2]


def summary_view(sides=(), tournament="CMU Season 7"):
    a, b = _sides(sides)
    bat = lambda name, runs, balls, out=True, **more: dict(name=name, runs=runs, balls=balls, out=out, **more)
    bowl = lambda name, wickets, runs, overs="4.0", **more: dict(name=name, wickets=wickets, runs=runs, overs=overs, **more)
    view = summary.from_payload(None, dict(
        inn1_team="One", inn1_runs=186, inn1_wickets=6, inn1_overs="20.0", inn2_team="Two", inn2_runs=172, inn2_wickets=8, inn2_overs="20.0",
        winner_name=a.name, win_margin_text="won by 14 runs", match_no=24, stadium="Sample Stadium", pitch_type="Green",
        tournament_name=tournament, potm_name="Sanju Samson", potm_team="One", potm_stats="74* (41)",
        top_per_team={
            "inn1": {"batters": [bat("Sanju Samson", 74, 41, False), bat("Jos Buttler", 46, 29), bat("Shimron Hetmyer", 31, 16), bat("Axar Patel", 18, 11, impact=True)],
                     "bowlers": [bowl("Varun Chakaravarthy", 2, 24), bowl("Mitchell Starc", 2, 41), bowl("Sunil Narine", 1, 29), bowl("Harshit Rana", 1, 38)]},
            "inn2": {"batters": [bat("Phil Salt", 58, 34), bat("Shreyas Iyer", 39, 31), bat("Andre Russell", 33, 15), bat("Rinku Singh", 21, 14, False)],
                     "bowlers": [bowl("Trent Boult", 3, 28), bowl("Yuzvendra Chahal", 2, 31), bowl("Avesh Khan", 2, 36), bowl("Axar Patel", 1, 30, impact=True)]}}))
    a, b = B.apart(a, b)
    view["innings"][0].update(who=a, other=b)
    view["innings"][1].update(who=b, other=a)
    view["star"]["who"] = a
    return view


def board_view(sides=()):
    a, b = _sides(sides)
    player = lambda name, runs, balls, fours, sixes, rating: {"n": name, "r": runs, "b": balls, "4": fours, "6": sixes, "rt": rating}
    bowler = lambda name, wickets, runs, balls, dots, rating, style: {
        "n": name, "w": wickets, "r": runs, "b": balls, "d": dots, "rt": rating, "st": style, "m": 0}
    return {"i": 2, "t": "", "turn": board.BAT, "o": 15, "n": 20, "a": [b.code, b.name], "b": [a.code, a.name], "s": [128, 4], "tag": "",
            "bat": [player("Shreyas Iyer", 39, 28, 3, 2, 88), player("Andre Russell", 12, 6, 0, 1, 86)], "ps": [31, 17],
            "bowl": [bowler("Trent Boult", 2, 17, 12, 7, 89, "Left-arm Fast"), bowler("Yuzvendra Chahal", 1, 31, 24, 8, 87, "Right-arm Leg Spin")], "now": True,
            "pitch": "Green", "x": 5, "l": ["1", "4", "0", "6", "W", "2"], "crr": "9.14", "w": 46, "p": None, "par": 171,
            "or": [7, 12, 5, 14, 9, 11, 6, 8, 10, 4, 12, 9, 8, 13], "ow": [0, 0, 1, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1],
            "gor": [6, 9, 8, 11, 5, 13, 7, 9, 8, 10, 12, 6, 9, 11, 8, 12, 10, 14, 9, 9], "inn1": [186, 6, "20"],
            "out": ["Phil Salt", "119/4", "13.5"], "c": {"need": 59, "balls": 36, "rrr": "9.83", "target": 187, "then": [124, 3]}}


def cards(sides=(), tournament="CMU Season 7"):
    a, b = _sides(sides)
    yield "Match summary", summary.draw(summary_view(sides, tournament))
    yield "Milestone", milestone.draw(milestone.moment("century", dict(
        player="Sanju Samson", runs=101, balls=48, fours=9, sixes=7, score="186/3", overs="18.4", opponent=b.name, venue="Sample Stadium"), a))
    yield "Tournament milestone", milestone.draw_season(dict(
        who=a, number="500", unit="RUNS", name="SANJU SAMSON", tag="FIRST THIS SEASON", foot=f"{B.latin(tournament)}  ·  MOST RUNS: 1ST".upper(),
        tiles=[("INNINGS", 11), ("AVERAGE", "62.5"), ("STRIKE RATE", "158"), ("BEST", "104*")]))
    yield "Match Approach board", board.draw_live(board_view(sides), b, a)


def summary_png(sides, tournament):
    return B.png(summary.draw(summary_view(sides, tournament)))


def page(sides, tournament):
    """All of them on one page, pictures included, so a sandboxed frame can show it."""
    shown = "".join(f"<h2>{html.escape(name)}</h2><img alt='{html.escape(name)}' src='data:image/jpeg;base64,"
                    f"{base64.b64encode(B.jpeg(image, 84)).decode()}'>" for name, image in cards(sides, tournament))
    return ("<!DOCTYPE html><html lang='en'><meta charset='utf-8'><meta name='viewport' content='width=device-width'>"
            "<title>CMU Season 7 graphics</title><style>body{margin:0;padding:16px;background:#020320;color:#fff;"
            "font:600 16px system-ui,sans-serif}h2{font-size:18px;margin:20px 0 8px;color:#7af3fd}img{width:100%;height:auto;display:block}"
            f"</style><p>Sample scores and players.</p>{shown}</html>")
