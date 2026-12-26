"""How a team does when something happens: "when they lose three early wickets".

Every condition is checked against each of the team's matches and answers yes,
no or not known. Not batting, being left out and scoring nought are three
different things. Matches where a condition isn't known are counted apart.
"""
from collections import Counter
import re

from services.stats_hub import facts as F
from services.stats_hub.book import num, rate
from services.stats_hub.guru import Wrong
from services.stats_hub.reports import RES, game, rival, score, table
from services.stats_hub.reports_teams import covered, margin, phases

MOST = 8
#: What can be asked: ``key: (label, what it needs)``.
CONDITIONS = dict(
    fails=("Player bats and scores at most", ("player", "number")), scores=("Player scores at least", ("player", "number")), takes=("Player takes at least this many wickets", ("player", "number")),
    without=("Player is not in the team", ("player",)), plays=("Player is in the team", ("player",)), notbat=("Player is in the team but does not bat", ("player",)),
    captain=("Captain scores at least", ("number",)), topfails=("Highest-rated batter scores at most", ("number",)), noopener=("Usual opener does not open", ()),
    early=("Loses at least this many powerplay wickets", ("number",)), total=("Scores at least", ("number",)), under=("Scores at most", ("number",)), concedes=("Concedes at most", ("number",)),
    first=("Bats first", ()), chases=("Chases", ()), toss=("Wins the toss", ()), knockout=("Plays a knockout match", ()))


def _parse(text):
    parts = str(text)[:120].split(":")
    if parts[0] not in CONDITIONS:
        raise Wrong("Choose conditions from the list.")
    needs = CONDITIONS[parts[0]][1]
    if len(parts) != len(needs) + 1:
        raise Wrong("Fill in every part of the condition.")
    who = number = None
    for need, value in zip(needs, parts[1:]):
        if need == "player":
            if not re.fullmatch(r"[rpn][0-9a-f]{1,24}", value):
                raise Wrong("Choose a player from the list.")
            who = value
        else:
            if not value.isdigit() or len(value) > 3:
                raise Wrong("Use a whole number up to 999.")
            number = int(value)
    return parts[0], who, number


def _usual_opener(sides):
    """The player who batted in the first two places most often, if anyone did so twice."""
    held = Counter(l.key for s in sides for l in s.lines if l.pos in (1, 2))
    best = held.most_common(1)
    return best[0][0] if best and best[0][1] >= 2 else None


def _check(kind, who, number, side, opener):
    """``True``, ``False`` or ``None`` when the match can't say."""
    line = next((l for l in side.lines if l.key == who), None) if who else None
    if kind in ("fails", "scores"):
        if line is None or not line.batted:
            return False  # not batting is not a score of nought
        return line.r <= number if kind == "fails" else line.r >= number
    if kind == "takes":
        return line is not None and line.bowled and line.w >= number
    if kind == "without":
        return line is None if len(side.lines) >= 11 else None
    if kind == "plays":
        return line is not None if len(side.lines) >= 11 or line else None
    if kind == "notbat":
        return line is not None and not line.batted
    if kind == "captain":
        lead = next((l for l in side.lines if l.captain), None)
        return None if lead is None else lead.batted and lead.r >= number
    if kind == "topfails":
        rated = [l for l in side.lines if l.batted and l.rating is not None]
        if not rated:
            return None
        most = max(l.rating for l in rated)
        return all(l.r <= number for l in rated if l.rating == most)
    if kind == "noopener":
        opened = {l.key for l in side.lines if l.pos in (1, 2)}
        return None if opener is None or not opened else opener not in opened
    if kind == "early":
        lost = phases(side)["pp"][1]
        return True if side.balls and lost >= number else False if covered(side) else None
    if kind in ("total", "under", "concedes"):
        value = side.other.r if kind == "concedes" else side.r
        return None if value is None else value >= number if kind == "total" else value <= number
    if kind == "toss":
        return side.toss
    if kind == "knockout":
        return F.KNOCKOUT(side.match.stage)
    return side.first if kind == "first" else not side.first


def _words(kind, who, number, names, opener):
    text = CONDITIONS[kind][0]
    if who:
        text = text.replace("Player", names.get(who, "Player"), 1)
    if kind == "noopener" and opener:
        text = f"{names[opener]}, the usual opener, does not open"
    if kind == "takes":
        return text.replace("this many wickets", f"{number} wicket{'' if number == 1 else 's'}")
    return text.replace("this many", str(number)) if "this many" in text else f"{text} {number}" if number is not None else text


def _summary(label, sides):
    r = Counter(s.res for s in sides)
    runs, balls = sum(num(s.r) for s in sides), sum(num(s.b) for s in sides)
    return [label, len(sides), r["W"], r["L"], r["T"], rate(r["W"], len(sides), 100, 1) if sides else None, rate(runs, len(sides), 1, 1) if sides else None, rate(runs, balls, 6)]


def report(session, tour, team_id, asked):
    """The team's record when every condition holds, against every other match."""
    data = F.read(session, tour)
    if team_id not in data.book.teams:
        return None
    if not 1 <= len(asked) <= MOST:
        raise Wrong(f"Choose between one and {MOST} conditions.")
    wanted = [_parse(a) for a in asked]
    sides = sorted((s for s in data.sides if s.team["id"] == team_id), key=lambda s: (s.match.date or "", s.match.id))
    names = {l.key: l.name for s in sides for l in s.lines}
    if any(who and who not in names for _k, who, _n in wanted):
        raise Wrong("That player has not appeared for this team.")
    opener = _usual_opener(sides)
    yes, no, unknown = [], [], []
    for s in sides:
        found = [_check(*w, s, opener) for w in wanted]
        (no if False in found else unknown if None in found else yes).append(s)
    said = [_words(*w, names, opener) for w in wanted]
    heads = ["", "Matches", "Won", "Lost", "Tied", "Win %", "Average score", "Run rate"]
    parts = [table("With and without", heads, [_summary("When it happens", yes), _summary("Every other match", no)], sort=5),
             table("Matches where it happened", ["Match", "Against", "Batted", "Scored", "Conceded", "Result", "By"],
                   ([game(s), rival(s), "First" if s.first else "Second", score(s), score(s.other), RES.get(s.res), (margin(s) or margin(s.other) or ("",))[0]] for s in yes))]
    notes = []
    if unknown:
        notes.append(f"{len(unknown)} {'match' if len(unknown) == 1 else 'matches'} did not record enough to tell, and {'is' if len(unknown) == 1 else 'are'} in neither group.")
    if len(yes) < 5:
        notes.append("Fewer than five matches: this shows what happened, not a pattern to rely on.")
    return dict(team=data.book.teams[team_id]["name"], conditions=said, parts=parts, notes=notes, matches=len(sides))


def options(session, tour):
    """The conditions and each team's players, for the form."""
    data = F.read(session, tour)
    teams = {}
    for l in data.lines:
        teams.setdefault(l.side.team["id"], {})[l.key] = l.name
    return dict(conditions=[dict(key=k, label=label, needs=list(needs)) for k, (label, needs) in CONDITIONS.items()], most=MOST,
                teams=[dict(id=i, name=data.book.teams[i]["name"], players=sorted(v.items(), key=lambda kv: kv[1].casefold())) for i, v in teams.items() if i in data.book.teams])
