"""Draw the CIPL broadcast board samples: ``python3 -m tools.cipl_card_samples OUT``.

The matches are made up; the figures in each add up.
"""

import sys
from pathlib import Path

from services.cipl_card_image import render

MI, CSK = {"a": "#0b57b7", "ac": "MI", "an": "Mumbai Indians"}, {"b": "#f7c81e", "bc": "CSK", "bn": "Chennai Super Kings"}
SAMPLES = {
    "1-first-innings": {
        **MI, **CSK, "i": 1, "t": "IPL · 1st innings", "k": "Powerplay", "s": "41/1", "o": 5, "n": 20,
        "r": [186, "10.25"], "bat": [["Rohit Sharma", 22, 14, ""], ["Tilak Varma", 12, 8, ""]],
        "ps": [27, 12], "bowl": [["Pathirana", 0, 13, "1"], ["Khaleel Ahmed", 0, 22, "2"]],
        "lw": "Ryan Rickelton 5 (2)",
        "l": ["1", "4", "0", "6", "1", "1"], "lr": 13, "or": [8, 6, 14, 13], "ow": [0, 1, 0, 0]},
    "2-chase": {
        **MI, **CSK, "i": 2, "t": "IPL · 2nd innings", "k": "", "s": "143/4", "o": 16, "n": 20,
        "bs": ["186/6", "20"], "c": [44, 30, "8.80", "9.53"],
        "bat": [["Suryakumar Yadav", 52, 31, "FIFTY"], ["Hardik Pandya", 18, 7, ""]],
        "ps": [29, 12], "bowl": [["Pathirana", 1, 27, "3"], ["Ravindra Jadeja", 2, 31, "4"]],
        "lw": "Naman Dhir 9 (8)",
        "l": ["4", "1", "6", "0", "2", "1"], "lr": 14, "w": 64,
        "or": [8, 6, 14, 13, 9, 7, 11, 5, 12, 10, 6, 9, 4, 15, 14],
        "ow": [0, 1, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 1, 0, 0]},
    "3-last-over": {
        "a": "#f7c81e", "ac": "CSK", "an": "Chennai Super Kings",
        "b": "#0b57b7", "bc": "MI", "bn": "Mumbai Indians", "i": 2, "t": "IPL · 2nd innings",
        "k": "Last over", "hot": True, "s": "163/7", "o": 20, "n": 20, "bs": ["172/8", "20"],
        "c": [10, 6, "10.00", "8.58"], "bat": [["MS Dhoni", 31, 16, ""], ["Noor Ahmad", 6, 3, ""]],
        "ps": [6, 3], "bowl": [["Jasprit Bumrah", 3, 28, "4"], ["Trent Boult", 1, 34, "3"]],
        "lw": "Jamie Overton 12 (7)",
        "l": ["6", "Wd", "1", "W", "4", "0", "2"], "lr": 14, "w": 41,
        "or": [6, 9, 4, 11, 12, 10, 7, 8, 3, 9, 10, 6, 13, 5, 8, 12, 7, 9, 14],
        "ow": [0, 0, 2, 0, 0, 0, 1, 0, 1, 0, 0, 1, 0, 1, 0, 0, 0, 0, 1]},
    "4-first-ball": {
        "a": "#e6207e", "ac": "SIX", "an": "Sydney Sixers",
        "b": "#0a7a48", "bc": "STA", "bn": "Melbourne Stars", "i": 1, "t": "BBL · 1st innings",
        "k": "Powerplay", "s": "0/0", "o": 1, "n": 20, "r": [None, "0.00"],
        "bat": [["Josh Philippe", 0, 0, ""], ["Steve Smith", 0, 0, ""]],
        "ps": None, "bowl": [], "l": [], "lr": 0, "or": [], "ow": []},
}


def main(out):
    folder = Path(out)
    folder.mkdir(parents=True, exist_ok=True)
    for name, view in SAMPLES.items():
        assert sum(view["or"]) == int(view["s"].split("/")[0]), name
        render(view).save(folder / f"{name}.png")


if __name__ == "__main__":
    main(sys.argv[1])
