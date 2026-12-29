"""Who is at home, so that every team goes home, away, home, away.

An even number of home matches is not enough: a plain double round robin gives
every team as many as the others, but some of them seven or fourteen in a row.
This decides the home sides of a whole league at once, in the order the matches
are played, and never touches who meets whom or when.

* Two teams that meet twice are at home once each, always.
* After that a team changes between home and away with every match wherever the
  fixtures allow it, so with two matches a day it has one of each.
* What is ``fixed`` (played, or already told to the teams) stays, and the rest
  is arranged around it.

Pure Python, no database, and the same answer for the same fixtures every time.
"""
from collections import defaultdict, deque
from itertools import combinations

BIG = 24                # teams; beyond that the slow last polish is left out
UNEVEN = 10 ** 6  # as many home as away matches comes before everything else


def _cost(sides):
    """How badly one team's row of home (True) and away (False) matches reads."""
    total, run, ahead, last = 0, 0, 0, None
    for side in sides:
        run = run + 1 if side == last else 1
        last = side
        if run > 1:
            total += 10 * (run - 1) ** 2        # a pair is all right, three are not
        ahead += 1 if side else -1
        if abs(ahead) > 2:
            total += 5 * (abs(ahead) - 2)       # nor is home, home, away again and again
    return total + UNEVEN * max(0, abs(ahead) - 1) ** 2


def longest(sides, only=None):
    """The most matches in a row on one side: any, or ``only`` home (True) or away (False)."""
    best, run, last = 0, 0, None
    for side in sides:
        run = run + 1 if side == last else 1
        last = side
        if only is None or side == only:
            best = max(best, run)
    return best


def arrange(games):
    """The home side of every game: ``{key: team}``.

    ``games`` are in playing order, each ``(key, team, team, home, fixed, day)``.
    ``home`` is today's home side and must be one of the two teams; ``day`` is
    None when the league has no match days.
    """
    games = list(games)
    pairs = defaultdict(list)
    for i, (_, a, b, *_) in enumerate(games):
        pairs[frozenset((a, b))].append(i)
    # One yes-or-no question a pair: who is at home first. ``home`` holds the
    # answer to start from; turning a question turns all its games.
    home, question, open_ = [g[3] for g in games], [0] * len(games), []
    other = lambda i, team: games[i][2] if team == games[i][1] else games[i][1]
    for q, legs in enumerate(pairs.values()):
        known = [k for k, i in enumerate(legs) if games[i][4]]
        start = known[-1] if known else 0
        for k, i in enumerate(legs):
            question[i] = q
            if not games[i][4]:
                host = home[legs[start]]
                home[i] = host if (k - start) % 2 == 0 else other(legs[start], host)
        if not known:
            open_.append(q)
    legs_of = list(pairs.values())
    rows = defaultdict(list)
    for i, (_, a, b, *_) in enumerate(games):
        rows[a].append(i)
        rows[b].append(i)

    of_team = defaultdict(list)
    for q in open_:
        for t in games[legs_of[q][0]][1:3]:
            of_team[t].append(q)
    big = len(rows) > BIG
    same_day = {t: [k for k, (i, j) in enumerate(zip(row, row[1:])) if games[i][5] is not None and games[i][5] == games[j][5]]
                for t, row in rows.items()}
    teams_of, seen = {q: games[legs_of[q][0]][1:3] for q in open_}, {}

    def improved(turned, moves):
        """Turn pairs round for as long as that helps. Returns the cost."""
        def side(t):
            sides = tuple([(home[i] == t) != turned[question[i]] for i in rows[t]])
            if sides not in seen:
                seen[sides] = _cost(sides)
            return seen[sides] + 8 * sum(sides[k] == sides[k + 1] for k in same_day[t])
        state, changed, clock, again = {t: side(t) for t in rows}, dict.fromkeys(rows, 1), 1, True
        tried = [0] * len(moves)
        while again:
            again = False
            for n, move in enumerate(moves):
                teams = {t for q in move for t in teams_of[q]}
                if tried[n] >= max(changed[t] for t in teams):
                    continue                    # nothing new since it was tried
                tried[n] = clock
                was = sum(state[t] for t in teams)
                if not was:
                    continue
                for q in move:
                    turned[q] = not turned[q]
                now = {t: side(t) for t in teams}
                if sum(now.values()) < was:
                    state.update(now)
                    clock += 1
                    changed.update(dict.fromkeys(teams, clock))
                    again = True
                else:
                    for q in move:
                        turned[q] = not turned[q]
        return sum(state.values())

    def even_out(turned):
        """Hand home matches on, from team to team, until home and away differ by one at most.

        Only pairs with an odd number of matches count: the others are even as they are.
        """
        single = {t: [q for q in own if len(legs_of[q]) % 2] for t, own in of_team.items()}
        host = lambda q: home[legs_of[q][0]] if not turned[q] else other(legs_of[q][0], home[legs_of[q][0]])
        ahead = {t: sum(1 if (home[i] == t) != turned[question[i]] else -1 for i in row) for t, row in rows.items()}

        def chain(start):
            came, line = {start: None}, deque([start])
            while line:
                here = line.popleft()
                if ahead[here] < 0 and ahead[start] - ahead[here] > 2:
                    ahead[start], ahead[here] = ahead[start] - 2, ahead[here] + 2
                    while came[here] is not None:
                        q = came[here]
                        turned[q] = not turned[q]
                        here = next(t for t in teams_of[q] if t != here)
                    return True
                for q in single.get(here, ()):
                    if host(q) == here:
                        there = next(t for t in teams_of[q] if t != here)
                        if there not in came:
                            came[there] = q
                            line.append(there)
            return False
        while any(chain(t) for t in sorted(rows, key=lambda t: -ahead[t]) if ahead[t] > 0):
            pass

    def linked(links):
        """Follow "the next match is on the other side" from match to match."""
        above, flip = list(range(len(legs_of))), [False] * len(legs_of)

        def top(q):
            turn = False
            while above[q] != q:
                turn ^= flip[q]
                q = above[q]
            return q, turn
        shut = next((q for q in range(len(legs_of)) if q not in may_turn), None)
        for q in range(len(legs_of)):          # everything fixed hangs together, unturned
            if q not in may_turn and q != shut:
                above[q] = shut
        for t, i, j in links:
            (x, fx), (y, fy) = top(question[i]), top(question[j])
            if x != y:
                if x == shut:
                    x, y = y, x
                above[x], flip[x] = y, fx ^ fy ^ ((home[i] == t) == (home[j] == t))
        return [top(q)[1] for q in range(len(legs_of))]

    may_turn = set(open_)
    links = [(t, i, j) for t, row in rows.items() for i, j in zip(row, row[1:])]
    forward, back = sorted(links, key=lambda x: (x[2], x[1])), sorted(links, key=lambda x: (-x[1], -x[2]))
    days_first = sorted(forward, key=lambda x: games[x[1]][5] is None or games[x[1]][5] != games[x[2]][5])
    starts = [[False] * len(legs_of), linked(forward)] + ([] if big else [linked(back), linked(days_first)])
    ones = [(q,) for q in open_]
    best = min((improved(turned, ones), n, turned) for n, turned in enumerate(starts))[2]
    even_out(best)
    # Two pairs that share a team, turned together, also move a home match along.
    twos = [] if big else sorted({tuple(sorted(two)) for own in of_team.values() for two in combinations(own, 2)})
    improved(best, ones + twos)
    return {g[0]: other(i, home[i]) if best[question[i]] else home[i] for i, g in enumerate(games)}


def spread(rounds):
    """The same rounds of ``(home, away)`` pairs with the home sides arranged."""
    games = [((r, p), a, b, a, False, None) for r, pairs in enumerate(rounds) for p, (a, b) in enumerate(pairs)]
    home = arrange(games)
    return [[(a, b) if home[r, p] == a else (b, a) for p, (a, b) in enumerate(pairs)] for r, pairs in enumerate(rounds)]
