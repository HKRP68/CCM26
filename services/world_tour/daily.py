"""The chase of the day: one target, one attempt, the same for every captain.

No squad is needed. A great side is lent to everybody and the board ranks the
balls left, so a captain who joined this morning can beat one with eleven legends.
"""
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
#: Both sides are moved to this level, so a day is about the chase.
_LEVEL = 86


def _chase(bat, bowl, target, wickets, pitch, title, overs=5, level=_LEVEL):
    return dict(bat=bat, bowl=bowl, target=target, wickets=wickets, pitch=pitch, title=title,
                overs=overs, level=level)


CHASES = (
    _chase("t20-ind07", "t20-pak09", 45, 5, "Hard", "Five overs at the Wanderers"),
    _chase("t20-wi16", "t20-eng22", 53, 5, "Flat", "Remember the name"),
    _chase("t20-aus21", "t20-ind24", 43, 4, "Bouncy", "Under the Sydney lights"),
    _chase("t20-sl14", "t20-ind07", 39, 5, "Dusty", "One for Sanga and Mahela"),
    _chase("t20-ned09", "t20-eng22", 45, 6, "Green", "Orange at Lord's"),
    _chase("t20-eng22", "t20-pak09", 44, 4, "Dry", "Sam and Ben finish it"),
    _chase("t20-afg16", "t20-wi16", 41, 5, "Dusty", "The night in Nagpur"),
    _chase("t20-pak09", "t20-sl14", 42, 5, "Even", "Afridi's evening"),
    _chase("t20-ind24", "t20-aus21", 47, 5, "Even", "Ghosts of Ahmedabad"),
    _chase("t20-all", "t20-ind24", 49, 4, "Hard", "Legends against champions"),
    _chase("t20-aus21", "t20-wi16", 50, 5, "Flat", "Nowhere to hide"),
)
_DAY_ONE = datetime(2026, 12, 31, tzinfo=IST).date()


def number(now=None):
    """Day 1 is 31 December 2026. A day starts at midnight, India time."""
    now = now or datetime.now(IST)
    if now.tzinfo is None:
        raise ValueError("The daily chase needs an aware time.")
    return (now.astimezone(IST).date() - _DAY_ONE).days + 1


def chase(day):
    return CHASES[day % len(CHASES)]
