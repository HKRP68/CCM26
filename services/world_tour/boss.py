"""The boss of the week: one very strong side, ten overs, the same for everybody.

You bring your own XI and bat first. Three attempts, the best one counts, and the
board starts again on Monday at midnight, India time.
"""
from datetime import datetime, timedelta

from services.world_tour import teams as T
from services.world_tour.daily import IST

OVERS, TRIES, LEVEL = 10, 3, 92


def _boss(sid, name, code, pitch, ground, persona, story, names, level=LEVEL):
    rows = {}
    for stage in T.STAGES:              # a T20 line first, then ODI, then Test
        for line in stage.xi:
            rows.setdefault(line[0].rstrip("*"), line)
    return T.Stage(sid, "t20", name, code, level, pitch, ground, persona, "hard", story, (),
                   tuple(rows[n.strip()] for n in names.split(",")), boss=True)


BOSSES = (
    _boss("boss-six", "The Six Machine", "SIX", "Flat", "Eden Gardens", "maverick",
          "They have never seen a boundary rope they liked.",
          "Chris Gayle, Jos Buttler, AB de Villiers, Glenn Maxwell, Liam Livingstone, Andre Russell, "
          "Yusuf Pathan, Carlos Brathwaite, Sunil Narine, Rashid Khan, Lasith Malinga"),
    _boss("boss-fast", "The Fast Men", "FAST", "Bouncy", "Wanderers Stadium", "aggressor",
          "Marshall, Akram, Steyn and McGrath on a quick pitch. Good luck.",
          "Adam Gilchrist, Matthew Hayden, Ricky Ponting, Viv Richards, Jacques Kallis, Ben Stokes, "
          "Andrew Flintoff, Malcolm Marshall, Wasim Akram, Dale Steyn, Glenn McGrath"),
    _boss("boss-spin", "The Spin Web", "SPIN", "Dry", "M.A. Chidambaram Stadium", "tactician",
          "Every ball turns, and Murali and Warne bowl in pairs.",
          "Sanath Jayasuriya, Tillakaratne Dilshan, Virat Kohli, Aravinda de Silva, Kumar Sangakkara, "
          "Yuvraj Singh, Ravindra Jadeja, Sunil Narine, Rashid Khan, Shane Warne, Muttiah Muralitharan", 88),
    _boss("boss-left", "The Left-Handers", "LEFT", "Hard", "Kensington Oval", "aggressor",
          "Eleven of them, and every plan you know is the wrong way round.",
          "Chris Gayle, Matthew Hayden, Brian Lara, Garfield Sobers, Yuvraj Singh, Adam Gilchrist, "
          "Ben Stokes, Ravindra Jadeja, Wasim Akram, Mitchell Starc, Rangana Herath"),
    _boss("boss-capt", "The Captains", "CAPT", "Even", "Lord's Cricket Ground", "tactician",
          "All of them led their country. Nobody here panics.",
          "Rohit Sharma, Graeme Smith, Virat Kohli, Ricky Ponting, Clive Lloyd, MS Dhoni, "
          "Shahid Afridi, Imran Khan, Kapil Dev, Pat Cummins, Rashid Khan"),
    _boss("boss-all", "The Immortals", "BEST", "Even", "Narendra Modi Stadium", "tactician",
          "The best eleven this tour can put together.",
          "Sachin Tendulkar, Chris Gayle, Virat Kohli, Viv Richards, AB de Villiers, MS Dhoni, "
          "Andre Russell, Wasim Akram, Shane Warne, Muttiah Muralitharan, Jasprit Bumrah"),
)
BY_NAME = {b.name: b for b in BOSSES}
_WEEK_ONE = datetime(2026, 12, 28, tzinfo=IST).date()


def number(now=None):
    """Week 1 began on Monday 28 December 2026."""
    now = (now or datetime.now(IST)).astimezone(IST)
    return (now.date() - _WEEK_ONE).days // 7 + 1


def of(week):
    return BOSSES[(week - 1) % len(BOSSES)]


def days_left(now=None):
    """Days left in this week, today included."""
    return 7 - (now or datetime.now(IST)).astimezone(IST).weekday()


def ends(week):
    return _WEEK_ONE + timedelta(days=7 * week - 1)
