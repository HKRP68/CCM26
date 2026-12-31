"""CMU Heritage: the champions of the CMU Cup, season by season, as sides to beat.

Every eleven, result and figure is from the owner's archive of the finals (seasons 1 to 6).
The ratings are the ones the cards had in the final and are never moved. Where the archive
gives only the overall rating, the other half of an all-rounder and the bowling style come
from the bot's own card. Not in the archive, so chosen here: how each side captains
(``persona``), the one trait of the star of the final, and the two extra star goals.

A new champion is a new entry at the end of ``CHAPTERS``; it opens for everybody who has
beaten the ones before it.
"""
from dataclasses import dataclass

from services.world_tour import teams as T


@dataclass(frozen=True)
class Chapter:
    season: int
    title: str
    stage: T.Stage
    final: str                          # who they beat, and how
    venue: str
    star: str                           # the player of the final
    manager: str
    captain: str = ""                   # only where the archive knows
    impact: str = ""


def _chapter(season, title, name, code, ground, persona, stars, xi, story, **facts):
    rows = T._side(xi)
    level = round((sum(sorted((int(r[2]) for r in rows), reverse=True)[:6]) / 6
                   + sum(sorted((int(r[3]) for r in rows), reverse=True)[:5]) / 5) / 2)
    stage = T.Stage(f"cmu-s{season}", "t20", f"{name} S{season}", code, level, "Even", ground, persona, "hard",
                    story, stars, rows, heritage=True)
    return Chapter(season, title, stage, **facts)


CHAPTERS = (
    _chapter(1, "The Beginning", "Pir Panchal Strikers", "PPS", "The Oval", "tactician",
             (("batter", 72), ("big_win", (13, 6))), """
             Ishan Kishan*; w; 86; 33; L;
             Jonny Bairstow; w; 85; 33; M;
             Rohit Sharma; b; 93; 43; O; bat_power_hitter
             Travis Head*; b; 91; 43; O;
             Glenn Maxwell; a; 88; 89; O;
             Danni Wyatt; b; 86; 43; O;
             Cameron Green; a; 85; 81; M;
             Scott Boland; l; 40; 86; F;
             Arshdeep Singh*; l; 40; 86; -F;
             Mohammed Siraj; l; 40; 88; M;
             Kuldeep Yadav*; l; 40; 87; -L;""",
             "Pir Panchal won five of nine league games, then swept the Eliminator, Qualifier 2 and the "
             "final to lift the first CMU Cup.",
             final="Beat Lucknow Nawabs by 13 runs", venue="M.A. Chidambaram Stadium",
             star="Rohit Sharma, 72* (35) in the final and 516 runs that season", manager="Racemic Visibility"),
    _chapter(2, "The Dynasty", "Pir Panchal Strikers", "PPS", "Narendra Modi Stadium", "aggressor",
             (("sixes", 10), ("big_win", (38, 7))), """
             Ishan Kishan*; w; 86; 33; L;
             Devon Conway*; w; 87; 35; M; bat_anchor
             Rohit Sharma; b; 93; 43; O;
             Travis Head*; b; 91; 43; O;
             Glenn Maxwell; a; 88; 89; O;
             Shakib Al Hasan*; a; 89; 89; -S;
             Shafali Verma; b; 85; 43; O;
             Deepti Sharma*; a; 82; 85; O;
             Mohammed Siraj; l; 40; 88; M;
             Scott Boland; l; 40; 86; F;
             Umesh Yadav; l; 40; 83; F;""",
             "Kishan, Conway and Rohit each passed fifty in the final as Pir Panchal posted 246/2 and "
             "retained the cup.",
             final="Beat Los Reyes Jaipur by 38 runs", venue="Eden Gardens",
             star="Devon Conway, 87 (48) in the final and 1,123 runs that season", manager="Racemic Visibility"),
    _chapter(3, "The Revolution", "Atlético de Kolkata", "ATK", "The Oval", "tactician",
             (("bowler", 3), ("restrict", 171)), """
             Sanju Samson; w; 87; 36; O; bat_anchor
             Phil Salt; w; 86; 36; M;
             Shubman Gill; b; 93; 33; O;
             Sai Sudharsan*; b; 83; 43; L;
             Natalie Sciver-Brunt; a; 88; 82; M;
             Shafali Verma; b; 85; 43; O;
             Jitesh Sharma; w; 82; 36; O;
             Deepak Chahar; l; 42; 83; M;
             Keshav Maharaj; l; 40; 90; -S;
             Rashid Khan; l; 41; 92; L;
             Mohammed Siraj; l; 40; 88; M;""",
             "After both sides made 172, Mohammed Siraj took two wickets in two balls for no runs, and Phil "
             "Salt settled the Super Over with a first-ball single.",
             final="Beat Delhi Demons in a Super Over (1/0 to 0/2)", venue="M.A. Chidambaram Stadium",
             star="Sanju Samson, 82* (55) in the final and 562 runs that season", manager="Rhythm"),
    _chapter(4, "The Rise of Vindhya", "Vindhya Imperials", "VIM", "Rawalpindi Cricket Stadium", "tactician",
             (("batter", 94), ("big_win", (30, 8))), """
             Shikhar Dhawan*; b; 91; 33; O;
             Faf du Plessis; b; 91; 35; L;
             Ben Stokes*; a; 94; 88; M; bat_clutch
             Natalie Sciver-Brunt; a; 88; 82; M;
             Shai Hope; w; 87; 36; M;
             Shakib Al Hasan*; a; 89; 89; -S;
             Nitish Kumar Reddy; a; 80; 80; -S;
             Ravichandran Ashwin; a; 80; 93; O;
             Trent Boult; l; 40; 95; -F;
             Mustafizur Rahman*; l; 40; 86; -M;
             Renuka Singh; l; 40; 84; M;""",
             "Vindhya won 15 of 20 league games, then chased 187 in 17 overs to claim their first title.",
             final="Beat Los Reyes Jaipur by 8 wickets", venue="Sydney Cricket Ground",
             star="Ben Stokes, 94* (51) in the final and 644 runs that season", manager="Kural"),
    _chapter(5, "The Second Crown", "Vindhya Imperials", "VIM", "Eden Gardens", "aggressor",
             (("batter", 100), ("big_win", (39, 7))), """
             Rahmanullah Gurbaz; w; 84; 31; O;
             Quinton de Kock*; w; 91; 36; M; bat_power_hitter
             Faf du Plessis; b; 91; 35; L;
             Chamari Athapaththu*; a; 88; 83; O;
             Shakib Al Hasan*; a; 89; 89; -S;
             Sophia Dunkley; a; 84; 77; L;
             Ruturaj Gaikwad; b; 84; 35; O;
             Nitish Kumar Reddy; a; 82; 82; -S;
             Matheesha Pathirana; l; 40; 87; F;
             Renuka Singh; l; 40; 84; M;
             Varun Chakaravarthy; l; 40; 87; L;""",
             "Gurbaz and de Kock both hit unbeaten centuries in a 222-run opening stand that secured "
             "Vindhya's second straight title.",
             final="Beat Tamil Dragon by 39 runs", venue="Adelaide Oval",
             star="Quinton de Kock, 122* (61) in the final and 1,921 runs that season", manager="Kural",
             impact="Trent Boult came in for Rahmanullah Gurbaz at the innings break"),
    _chapter(6, "The Sherrs Era", "Gujarati Sherrs", "GJS", "Eden Gardens", "tactician",
             (("wkts_lost", 5), ("restrict", 160)), """
             Devon Conway*; w; 89; 35; M; bat_anchor
             Suzie Bates; a; 94; 49; M;
             Nicholas Pooran*; w; 89; 36; O;
             Rassie van der Dussen; b; 87; 35; L;
             Ashleigh Gardner; a; 90; 87; O;
             Marcus Stoinis; a; 86; 82; M;
             Evin Lewis*; b; 83; 36; O;
             Tabraiz Shamsi; l; 52; 86; -L;
             Stuart Broad*; l; 48; 94; M;
             Shamar Joseph*; l; 40; 85; F;
             James Anderson*; l; 45; 95; M;""",
             "After 36 league matches, the Sherrs chased 185 with two balls to spare to win their first CMU Cup.",
             final="Beat Los Reyes Jaipur by 5 wickets", venue="Sheikh Zayed Cricket Stadium",
             star="Devon Conway, 63 (46) in the final and 1,549 runs that season", manager="Meet",
             captain="Suzie Bates", impact="Ryan Rickelton came in for Devon Conway late in the chase"),
)
BY_ID = {c.stage.id: c for c in CHAPTERS}
STAGES = tuple(c.stage for c in CHAPTERS)


def beaten(progress):
    """How many champions in a row, from Season 1 on."""
    return (progress.get("heritage") or {}).get("won", 0)


def stars_of(progress, sid):
    return ((progress.get("heritage") or {}).get("stars") or {}).get(sid, [False] * 3)


def star_count(progress):
    return sum(sum(got) for got in ((progress.get("heritage") or {}).get("stars") or {}).values())


def is_open(progress, sid):
    return sid in BY_ID and STAGES.index(BY_ID[sid].stage) <= beaten(progress)
