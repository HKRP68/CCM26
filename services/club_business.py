"""A club's shirt sponsor, its targets, shop, fans, physio and what it is worth. Plain rules; ``club_coaches.fold`` applies them.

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
    Target("five", "Win five in a row", 5, 50 * LAKH),
    Target("home", "Win four home matches", 4, 30 * LAKH),
    Target("away", "Win four away matches", 4, 30 * LAKH),
    Target("crowd", "30,000 fans at home", 30_000, 20 * LAKH),
    Target("playoffs", "Reach the playoffs", 1, 50 * LAKH),
    Target("title", "Win the title", 1, 2 * CRORE),
)
#: What makes a club valuable, on top of its purse and the price of its coaches.
WORTH = dict(win=40 * LAKH, fan=400, title=5 * CRORE)
SEATS, MOST_SEATS = 40_000, 60_000
MORE_SEATS, STAND = 5_000, 40 * LAKH        # what a new stand brings and costs. It stays for the next seasons
PITCHES = (50 * LAKH, CRORE)                # the first and the second new pitch of a season

# ── Fans, and what they buy ──────────────────────────────────────────

FANS, FEWEST = 40_000, 20_000               # every season starts with these; ``tournament_dynamics`` moves them
#: (fans, bonus): once a season each, when a club has that many.
CROWDS = ((50_000, 10 * LAKH), (75_000, 20 * LAKH), (100_000, 30 * LAKH), (150_000, 50 * LAKH))
#: What an owner can add. ``price`` once, from ``need`` fans on. ``fan``: rupees each fan spends after a match, half as
#: much again after a win; ``win``: the same, but only after a win; ``visitor``: rupees from everyone at a home match; ``home``
#: and ``match``: the same sum after every home match, after every match. ``shop`` is for one season, ``ground`` stays for the next ones.
Item = namedtuple("Item", "key kind title about price need fan win visitor home match", defaults=(0, 0, 0, 0, 0, 0, 0))
ITEMS = (
    Item("flags", "shop", "Flags and wristbands", "Cheap to start. Every fan buys a little.", 10 * LAKH, fan=1.5),
    Item("caps", "shop", "Caps", "Your badge on every head.", 20 * LAKH, fan=2.5),
    Item("shirts", "shop", "Team shirts", "The best seller. Worth most when you start early.", 40 * LAKH, fan=5),
    Item("bats", "shop", "Signed bats", "Sold only after a win. Good for a winning team.", 30 * LAKH, win=8),
    Item("club", "shop", "Club TV", "Fans pay to see the dressing room.", 50 * LAKH, need=80_000, fan=5),
    Item("food", "ground", "Food court", "Everyone at a home match buys something.", 30 * LAKH, visitor=15),
    Item("tours", "ground", "Museum and tours", "The same after every match, home or away.", 25 * LAKH, match=2 * LAKH),
    Item("boxes", "ground", "VIP boxes", "Companies pay for every home match, full ground or not.", 75 * LAKH, home=9 * LAKH),
    Item("name", "ground", "Stadium name", "A company puts its name on your ground. It costs you nothing.", need=60_000, home=4 * LAKH),
)
ITEM = {item.key: item for item in ITEMS}


def earns(item, fans, res, came, playoff=False):
    """What one item brings after a match, in whole thousands. ``came``: the crowd of a home match, None away."""
    spent = fans * item.fan * (1.5 if res == 1 else 1) + (fans * item.win if res == 1 else 0)
    if came is not None:
        spent += came * item.visitor + item.home
    return round((spent * (1.5 if playoff and item.kind == "shop" else 1) + item.match) / 1000) * 1000


def guess(fans, res, rivalry=False):
    """Fans after a match, where the tournament doesn't count them (``tournament_dynamics`` is off)."""
    return max(FEWEST, fans + {1: 8_000 if rivalry else 5_000, -1: -2_000}.get(res, 0))


# ── Physios ──────────────────────────────────────────────────────────

#: Real cricket physios; the stars are for the game, not a judgement. One club each.
PHYSIOS = {name: n for n, names in (
    (3, "Andrew Leipus, John Gloster, Patrick Farhart, Nitin Patel, Errol Alcott, Alex Kountouris"),
    (2, "Kamlesh Jain, Ashish Kaushik, Yogesh Parmar, Akanksha Satyavanshi, Evan Speechly, Tommy Simsek, Kirk Russell"),
    (1, "Craig de Weymarn, Ben Langley, Theo Kapakoulakis, Craig Govender, Cliffe Deacon, Tracy Fernandes, Anuja Dalvi"),
) for name in names.split(", ")}
CARE = {1: (20 * LAKH, 2 * LAKH), 2: (40 * LAKH, 4 * LAKH), 3: (70 * LAKH, 6 * LAKH)}      # price, and fee after a home match
FEWER = .15             # injuries, for each star
SHORTER = 2             # stars from which a layoff of two matches or more is one match shorter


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
    marks["five"] = marks["run"]
    marks["home"] = marks.get("home", 0) + (home and res == 1)
    marks["away"] = marks.get("away", 0) + (not home and res == 1)
    marks["crowd"] = max(marks.get("crowd", 0), came or 0)
    marks["playoffs"] = max(marks.get("playoffs", 0), int(playoff))
    marks["title"] = max(marks.get("title", 0), int(final and res == 1))


def value(club):
    """What a club is worth: purse, coaches, physio, all that was built at the ground, the fans it draws, its wins and a title."""
    fans = sum(club.crowds) / len(club.crowds) if club.crowds else 0
    return round(club.purse + sum(s.price for s in club.staff) + (club.seats - SEATS) // MORE_SEATS * STAND + sum(ITEM[key].price for key in club.shop if ITEM[key].kind == "ground") + (club.physio.price if club.physio else 0) + fans * WORTH["fan"] + club.form.count(1) * WORTH["win"] + club.marks.get("title", 0) * WORTH["title"])
