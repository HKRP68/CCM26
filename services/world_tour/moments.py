"""Great moments: the last overs of a famous match, handed to you.

The score and the target are the real ones where ``year`` is set. The other side is the
nearest one on this tour, and ``note`` says so. A moment
without a year never happened. Both sides are lent, so nobody needs a squad.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Moment:
    id: str
    title: str
    year: int                   # 0 for a match that never was
    you: str                    # stage ids
    them: str
    chase: bool                 # True: you bat. False: you have the ball
    target: int
    score: int
    wickets: int
    balls: int
    pair: tuple                 # at the crease, the one on strike first
    story: str
    after: str                  # what really happened, told when it is over
    note: str = ""
    levels: tuple = (88, 88)    # both sides, moved to these
    grade: int = 2              # 1 easy to 4 very hard, from tools/calibrate_world_tour.py

    @property
    def need(self):
        return self.target - self.score


MOMENTS = (
    Moment("jo07", "The last over at the Wanderers", 2007, "t20-ind07", "t20-pak09", False,
           158, 145, 9, 6, ("Misbah-ul-Haq", "Mohammad Amir"),
           "The first World T20 final. Pakistan need 13 from the last over with one wicket left, "
           "and Misbah is on strike.",
           "Joginder Sharma bowled it. Misbah hit a six, then scooped the next ball to short fine "
           "leg. India won by 5 runs.", "Pakistan's side here is the one of 2009.",
           levels=(86, 91), grade=1),
    Moment("remember16", "Four sixes", 2016, "t20-wi16", "t20-eng22", True,
           156, 137, 6, 6, ("Carlos Brathwaite", "Marlon Samuels"),
           "The World T20 final in Kolkata. West Indies need 19 from the last over. Samuels has "
           "made a great fifty, but Brathwaite is on strike.",
           "Brathwaite hit the first four balls for six.", "England's side here is the one of 2022.",
           levels=(91, 86), grade=3),
    Moment("ind24", "30 from 30", 2024, "t20-ind24", "odi-sa99", False,
           177, 147, 4, 30, ("Jacques Kallis", "Lance Klusener"),
           "The World Cup final in Barbados. South Africa need 30 from 30 balls with six wickets "
           "in hand. Everybody has given the match away except you.",
           "Bumrah, Arshdeep and Pandya gave away 22 in the last five overs. India won by 7 runs.",
           "The South Africans here are those of 1999.",
           levels=(97, 78), grade=4),
    Moment("wade21", "Wade's evening", 2021, "t20-aus21", "t20-pak09", True,
           177, 155, 5, 12, ("Matthew Wade", "Marcus Stoinis"),
           "The World Cup semi-final in Dubai. Australia need 22 from two overs against the best "
           "attack of the tournament.",
           "Wade hit three sixes in a row and won it with an over to spare.",
           "Pakistan's side here is the one of 2009.", grade=3),
    Moment("ned09", "Orange at Lord's", 2009, "t20-ned09", "t20-eng22", True,
           163, 156, 6, 6, ("Ryan ten Doeschate", "Edgar Schiferli"),
           "The opening night of the World T20. The Netherlands need 7 from the last over to beat "
           "England at Lord's.",
           "They won it off the last ball, with an overthrow.", "England's side here is the one of 2022.",
           levels=(83, 91), grade=1),
    Moment("sa99", "One run from the final", 1999, "odi-sa99", "odi-aus07", True,
           214, 205, 9, 6, ("Lance Klusener", "Allan Donald"),
           "The World Cup semi-final at Edgbaston. South Africa need 9 from the last over with the "
           "last pair in, and Klusener is on strike.",
           "Klusener hit the first two balls for four. Then came the run-out, and a tie that sent "
           "Australia through.", "Australia's side here is the one of 2007.",
           levels=(92, 84), grade=3),
    Moment("all8", "Eight to defend", 0, "t20-all", "t20-ind24", False,
           181, 173, 6, 6, ("Hardik Pandya", "Axar Patel"),
           "It never happened. India 2024 need 8 from the last over, and you can give the ball to "
           "Malinga, Bumrah or Narine.", "", grade=3),
    Moment("ind36", "Thirty-six from twelve", 0, "t20-ind24", "t20-all", True,
           201, 165, 4, 12, ("Suryakumar Yadav", "Hardik Pandya"),
           "It never happened. 36 from two overs against the All-Time XI.", "",
           levels=(94, 86), grade=4),
    Moment("afg24", "Rashid against the big men", 0, "t20-afg16", "t20-wi16", False,
           161, 137, 5, 12, ("Andre Russell", "Darren Sammy"),
           "It never happened. West Indies need 24 from two overs, Russell is in, and Rashid Khan "
           "has the ball if you want.", "",
           levels=(84, 92)),
    Moment("sl38", "Mahela's last chase", 0, "t20-sl14", "t20-ind07", True,
           168, 130, 4, 24, ("Mahela Jayawardene", "Angelo Mathews"),
           "It never happened. 38 from four overs on a dusty Colombo evening.", ""),
)
GRADES = {1: "Kind", 2: "Even", 3: "Hard", 4: "Very hard"}
BY_ID = {m.id: m for m in MOMENTS}
