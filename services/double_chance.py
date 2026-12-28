"""Top 8 Double Chance Playoffs (``knockout_type`` ``top8_double_chance``).

The first four of the league lose one match and still play on; fifth to eighth are
out with their first defeat. Nine matches::

    Qualifier 1   1st v 4th   winner to Semifinal 1, loser to Knockout 1
    Qualifier 2   2nd v 3rd   winner to Semifinal 2, loser to Knockout 2
    Eliminator 1  5th v 8th   winner to Knockout 1
    Eliminator 2  6th v 7th   winner to Knockout 2
    Knockout 1    loser of Q1 v winner of E1    winner to Semifinal 2
    Knockout 2    loser of Q2 v winner of E2    winner to Semifinal 1
    Semifinal 1   winner of Q1 v winner of K2
    Semifinal 2   winner of Q2 v winner of K1
    Final         at a neutral venue

Until the final the team that finished higher in the league is at home, on its own
pitch and in its own stadium. The places in the league stay the seeds throughout.
Each match has a stage of its own, so nothing here touches the other formats.
"""

TYPE = "top8_double_chance"
NAME = "Top 8 Double Chance Playoffs"
TEAMS, TWICE = 8, 4         # who qualifies; how many of them may lose once

#: ``(stage, round, first side, second side, winner to, loser to)``. A side is a place in the
#: league, or ``W``/``L`` with the match it comes from.
MATCHES = (
    ("qualifier_1", 1, 1, 4, "semifinal_1", "knockout_1"),
    ("qualifier_2", 1, 2, 3, "semifinal_2", "knockout_2"),
    ("eliminator_1", 1, 5, 8, "knockout_1", None),
    ("eliminator_2", 1, 6, 7, "knockout_2", None),
    ("knockout_1", 2, "L qualifier_1", "W eliminator_1", "semifinal_2", None),
    ("knockout_2", 2, "L qualifier_2", "W eliminator_2", "semifinal_1", None),
    ("semifinal_1", 3, "W qualifier_1", "W knockout_2", "final", None),
    ("semifinal_2", 3, "W qualifier_2", "W knockout_1", "final", None),
    ("final", 4, "W semifinal_1", "W semifinal_2", None, None),
)
#: The stages only this format has. In all of them the higher seed is at home.
HOME_STAGES = tuple(row[0] for row in MATCHES if row[0] != "final")
LABEL = {stage: stage.replace("_", " ").title() for stage in HOME_STAGES}

#: The first round from top to bottom in a drawn bracket: each Qualifier on the outside, beside its Eliminator.
DRAWN = ("qualifier_1", "eliminator_1", "eliminator_2", "qualifier_2")

WORDS = ("The top eight qualify, and the top four can lose once. 1st v 4th and 2nd v 3rd are the Qualifiers: the winners go to the "
         "semi-finals, the losers get a second chance in the Knockouts. 5th v 8th and 6th v 7th are the Eliminators: the losers are out, the "
         "winners go on to the Knockouts. The Knockout winners take the other two semi-final places. The team that finished higher in the "
         "table plays at home. The final is at a neutral ground.")


def drawn(fixtures):
    """One round in the order it is drawn, so that few lines cross."""
    return sorted(fixtures, key=lambda f: DRAWN.index(f.stage) if f.stage in DRAWN else 0)


def side_words(side):
    """``Loser Qualifier 1``: how a place that is still open is shown."""
    who, stage = side.split()
    return f"{'Winner' if who == 'W' else 'Loser'} {LABEL[stage]}"


def slot_of(target_stage, source_stage, won):
    """Which side of ``target_stage`` this result fills: 1, 2, or None when it is not of this format."""
    side = f"{'W' if won else 'L'} {source_stage}"
    row = next((row for row in MATCHES if row[0] == target_stage), None)
    return row[2:4].index(side) + 1 if row and source_stage in LABEL and side in row[2:4] else None


def seeds(session, tournament_id):
    """``{team id: place in the league}``, as the first round was drawn."""
    from models import TournamentMatch as F
    first = {stage: (a, b) for stage, number, a, b, _w, _l in MATCHES if number == 1}
    out = {}
    for stage, one, two in session.query(F.stage, F.team1_id, F.team2_id).filter(F.tournament_id == int(tournament_id), F.stage.in_(first)):
        out.update(zip((one, two), first[stage]))
    out.pop(None, None)
    return out


def neutral(tour, fixture):
    return tour is not None and tour.knockout_type == TYPE and fixture.stage == "final"


def waiting(fixture):
    """A match of this format whose home team can't be known yet."""
    return fixture.stage in HOME_STAGES and not (fixture.team1_id and fixture.team2_id)


def home_side(session, tour, fixture):
    """The home team of a playoff: ``(is this format's rule, team id or None)``."""
    if neutral(tour, fixture):
        return True, None
    if fixture.stage not in HOME_STAGES:
        return False, None
    if waiting(fixture):
        return True, None
    place = seeds(session, fixture.tournament_id)
    return True, min((fixture.team1_id, fixture.team2_id), key=lambda team: place.get(team, 99))


def build(session, tournament_id, teams, make, first_no):
    """The nine matches from the final table, best first. ``make`` stores one."""
    if len(teams) < TEAMS:
        raise ValueError(f"The {NAME} need at least {TEAMS} teams.")
    made = {}
    for n, (stage, number, one, two, _w, _l) in enumerate(MATCHES):
        known = isinstance(one, int)
        made[stage] = make(session, tournament_id, stage, number, first_no + n,
                           t1=teams[one - 1].id if known else None, t2=teams[two - 1].id if known else None,
                           label1=f"#{one}" if known else side_words(one), label2=f"#{two}" if known else side_words(two))
    for stage, _n, _a, _b, winner, loser in MATCHES:
        made[stage].feeds_winner_to_id = made[winner].id if winner else None
        made[stage].feeds_loser_to_id = made[loser].id if loser else None
    return list(made.values())
