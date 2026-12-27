"""A club's shirt sponsor, its targets and what it is worth. Plain rules; ``club_coaches.fold`` applies them.

The sponsors are invented: no real company is named.
"""
from collections import namedtuple

LAKH, CRORE = 100_000, 10_000_000
Offer = namedtuple("Offer", "key title match win playoff about")
#: About equal for a club that wins half its matches and has an even chance of the playoffs.
OFFERS = (
    Offer("safe", "Safe", 5 * LAKH, 0, 0, "The same after every match, win or lose."),
    Offer("win", "Winner", 2 * LAKH, 6 * LAKH, 0, "Little for a match, a lot for a win."),
    Offer("stage", "Big stage", 3 * LAKH, 0, CRORE, "Less for a match, and 1 crore when you reach the playoffs."),
)
SPONSORS = {
    "safe": ("Stumpline Bank", "Maiden Over Insurance", "Longon Foods", "Pavilion End Homes", "Crease Line Cement"),
    "win": ("Sixer Cola", "Yorker Motors", "Doosra Tyres", "Bouncer Gym", "Hat-trick Energy"),
    "stage": ("Boundary Rope Telecom", "Golden Arm Airways", "Super Over Studios", "Toss Up Games", "Floodlight Mobiles"),
}
Target = namedtuple("Target", "key title need bonus")
TARGETS = (
    Target("run", "Win three in a row", 3, 30 * LAKH),
    Target("home", "Win four home matches", 4, 30 * LAKH),
    Target("crowd", "30,000 fans at home", 30_000, 20 * LAKH),
    Target("playoffs", "Reach the playoffs", 1, 50 * LAKH),
    Target("title", "Win the title", 1, 2 * CRORE),
)
#: What makes a club valuable, on top of its purse and the price of its coaches.
WORTH = dict(win=40 * LAKH, fan=400, title=5 * CRORE)
SEATS, MOST_SEATS = 40_000, 60_000
MORE_SEATS, STAND = 5_000, 40 * LAKH        # what a new stand brings and costs. It stays for the next seasons
PITCHES = (50 * LAKH, CRORE)                # the first and the second new pitch of a season


def offers(team_id):
    """The three offers a club has: a name that stays the same for each club."""
    return [dict(offer._asdict(), name=SPONSORS[offer.key][(team_id + n) % 5]) for n, offer in enumerate(OFFERS)]


def sponsor(team_id, key, name=None):
    """What this club was offered. ``name``: the number of the name on a shirt that came along from last season."""
    deal = next((o for o in offers(team_id) if o["key"] == key), None)
    return dict(deal, name=SPONSORS[key][name], kept=True) if deal and name is not None else deal


def may_sign(club):
    """One sponsor for a season. One that stayed from last season can be changed until the first match begins."""
    return club.sponsor is None or bool(club.sponsor.get("kept")) and not club.form and not club.on_now


def pays(deal, res, first_playoff):
    return deal["match"] + (deal["win"] if res == 1 else 0) + (deal["playoff"] if first_playoff else 0)


def count(marks, res, home, came, playoff, final):
    """``marks`` after one more match: how far each target is. A tie doesn't end a run."""
    marks["now"] = marks.get("now", 0) + 1 if res == 1 else 0 if res == -1 else marks.get("now", 0)
    marks["run"] = max(marks.get("run", 0), marks["now"])
    marks["home"] = marks.get("home", 0) + (home and res == 1)
    marks["crowd"] = max(marks.get("crowd", 0), came or 0)
    marks["playoffs"] = max(marks.get("playoffs", 0), int(playoff))
    marks["title"] = max(marks.get("title", 0), int(final and res == 1))


def value(club):
    """What a club is worth: purse, coaches, new stands, the fans it draws, its wins and a title."""
    fans = sum(club.crowds) / len(club.crowds) if club.crowds else 0
    return round(club.purse + sum(s.price for s in club.staff) + (club.seats - SEATS) // MORE_SEATS * STAND + fans * WORTH["fan"] + club.form.count(1) * WORTH["win"] + club.marks.get("title", 0) * WORTH["title"])
