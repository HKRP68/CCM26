"""Everything a finished match recorded, in rows any question can be asked of.

A ``Side`` is one team in one match, a ``Line`` one player in one match and a
``Ball`` one delivery. They are built once from a tournament's ``Book`` (the
same scorecards every other page reads) and kept with it, so a new, corrected
or removed result rebuilds them.

``None`` always means "not recorded". It is never turned into a zero.
"""
from collections import Counter
import hashlib
import re
import threading

from services.stats_hub import book as B, chances, room
from services.stats_hub.book import norm, num

_LOCK = threading.Lock()
MOST = 2        # tournaments with every ball as a row, 25 MB each for the biggest
_latest = []    # their books, the last one asked for at the end
KNOCKOUT = lambda stage: stage not in B.LEAGUE_STAGES


def slug(text):
    """A name as it is written in an address: ``Los Reyes`` is ``losreyes``."""
    plain = re.sub(r"[^a-z0-9]", "", norm(text))
    return plain[:40] or "x" + hashlib.sha1(norm(text).encode()).hexdigest()[:10]


class Row:
    __slots__ = ()

    def __init__(self, **given):
        for name in self.__slots__:
            setattr(self, name, given.get(name))


class Side(Row):
    """One team in one match."""
    __slots__ = ("book", "match", "team", "opp", "first", "r", "w", "b", "res", "real", "lines", "balls", "against",
                 "toss", "chose", "manager", "manager_key", "swapped", "impact", "impact_known", "low", "high", "par", "other")


class Line(Row):
    """One player in one match."""
    __slots__ = ("side", "key", "pid", "name", "rating", "role", "gender", "hand", "style", "pos", "captain", "impact", "potm",
                 "batted", "r", "b", "s4", "s6", "out", "to30", "to50", "to100", "dots", "six", "wpa_bat", "press_r", "press_b",
                 "bowled", "w", "rc", "bb", "wdots", "c4", "c6", "extras", "maidens", "wpa_bowl", "press_w",
                 "ct", "kct", "st", "ro", "drops", "wpa_field", "keeper")


class Ball(Row):
    """One delivery, with the score before it."""
    __slots__ = ("side", "bl", "wl", "innings", "over", "nth", "phase", "legal", "runs", "faced", "conceded", "total", "extra",
                 "wicket", "credited", "victim", "how", "drop", "dropper", "catcher", "r0", "w0", "b0", "left", "p0", "p1",
                 "press", "brat", "wrat", "opener", "spell", "batr")


class Facts:
    def __init__(self, book):
        self.book, self.sides, self.lines, self.balls = book, [], [], []
        self.total = len(book.matches)      # finished matches
        self.with_balls = set()             # fixture ids recorded ball by ball
        self.modelled = set()               # ... that have a win estimate
        self.left_out = 0                   # two fixtures naming the same game


def read(session, tour):
    """The tournament's facts, built with its book and thrown away with it."""
    B.signature(session, tour)  # a kept answer must know which tables it came from
    book = B.read(session, tour)
    held = getattr(book, "facts", None)
    last = _latest[-1:]
    if held is None or not last or last[0] is not book:
        with _LOCK:
            held = getattr(book, "facts", None)
            if held is None:
                with room.heavy:
                    held = book.facts = build(session, book)
            _latest[:] = [b for b in _latest if b.id != book.id] + [book]  # a new result makes a new book
            _drop(MOST)
    return held


def _drop(most):
    while len(_latest) > most:
        _latest.pop(0).facts = None


def forget(most):
    """Keep the rows of only the ``most`` tournaments asked about last."""
    with _LOCK:
        _drop(most)


def build(session, book):
    from models import Player, User
    from services import tournament_service as TS
    out = Facts(book)
    seen = Counter(m.match_id for m in book.matches if m.match_id is not None)
    matches = [m for m in book.matches if m.kind != "no_result" and m.lines and (m.match_id is None or seen[m.match_id] == 1)]
    out.left_out = sum(1 for m in book.matches if m.match_id is not None and seen[m.match_id] > 1)
    pids = {l.get("player_id") for m in matches for l in m.lines if l.get("player_id")} | {p["pid"] for p in book.players.values() if p["pid"]}
    people = {p.id: p for p in session.query(Player.id, Player.gender, Player.bat_hand, Player.bowl_style, Player.category).filter(Player.id.in_(pids or {0}))}
    users = {u for m in matches for l in m.lines for u in [l.get("user_id")] if isinstance(u, int)}
    names = {u.id: f"@{u.username}" if u.username else u.first_name for u in
             session.query(User.id, User.username, User.first_name).filter(User.id.in_(users or {0}))}
    awards = TS._summary_awards(session, [(m.match_id, m.lines) for m in matches])
    earlier, called = [], {}
    for match in matches:
        sides = _sides(book, match, names, people, TS._recorded_potm(match.lines) or awards.get(match.match_id))
        if sides is None:
            continue
        out.sides += sides
        for side in sides:
            out.lines += side.lines
        if match.balls:
            if _balls(out, match, sides, list(earlier)):
                out.modelled.add(match.id)
            out.with_balls.add(match.id)
        for side in sides:  # one person keeps one name, the one last written down
            if side.manager_key and (side.manager.startswith("@") or side.manager_key not in called):
                called[side.manager_key] = side.manager
        opening = next((s for s in sides if s.first), None)
        if opening is not None and opening.r is not None and not match.simulated:
            earlier.append(opening.r)
    for side in out.sides:
        side.manager = called.get(side.manager_key)
    return out


def _word(value):
    text = str(value or "").strip()
    return text or None


def _sides(book, match, users, people, award):
    if match.t1 is None or match.t2 is None:
        return None
    context = next((l["match_evidence"] for l in match.lines if isinstance(l.get("match_evidence"), dict)), {})
    swapped = {norm(h.get("team")) for h in context.get("captain_handovers") or () if isinstance(h, dict)}
    opened = next((l.get("team_name") for l in match.lines if l.get("batting_first") is True), None)
    opened = opened or next((b.get("team") for b in match.balls if b.get("innings") == 1), None)
    began = B.side_of(match, opened) or match.t1
    used = {(str(e.get("in_roster_id")), str(e.get("user_id"))) for e in context.get("impact_players") or () if isinstance(e, dict)}
    sides = []
    for team, runs, wickets, balls in ((match.t1, match.r1, match.w1, match.b1), (match.t2, match.r2, match.w2, match.b2)):
        side = Side(book=book, match=match, team=team, opp=B.other(match, team), first=team is began, r=runs, w=wickets, b=balls,
                    res=B.outcome(match, team), real=not match.simulated, lines=[], balls=[], against=[], swapped=norm(team["name"]) in swapped,
                    impact_known="impact_players" in context)
        mine = [l for l in match.lines if B.side_of(match, l.get("team_name")) is team]
        uid = next((l.get("user_id") for l in mine if l.get("user_id") is not None), None)
        winner = context.get("toss_winner_user_id")
        if winner is not None and str(winner) in (context.get("team_by_user") or {}):
            side.toss = str(winner) == str(uid)
            side.chose = _word(context.get("toss_decision")) if side.toss else None
        if side.real and uid is not None and not side.swapped:
            label = _word(((context.get("managers") or {}).get(str(uid)) or {}).get("manager"))
            if not label or label.lstrip("@").isdigit():
                label = users.get(uid)
            side.manager = label or f"Unnamed manager ({team['name']})"
            side.manager_key = hashlib.sha1(f"manager {uid}".encode()).hexdigest()[:10]
        for raw in mine:
            key = B.player_key(raw)
            row = book.players.get(key) or {}
            known = people.get(raw.get("player_id") or row.get("pid"))
            get = lambda field: getattr(known, field, None)
            rating = raw.get("rating")
            line = Line(
                side=side, key=key, pid=raw.get("player_id") or row.get("pid"), name=raw.get("name") or "Player",
                rating=rating if isinstance(rating, (int, float)) else None, role=_word(raw.get("role")) or _word(get("category")),
                gender=_word(raw.get("gender")) or _word(get("gender")), hand=(_word(raw.get("bat_hand")) or _word(get("bat_hand"))),
                style=_word(raw.get("bowling_style")) or _word(get("bowl_style")),
                pos=raw["batting_position"] if isinstance(raw.get("batting_position"), int) else None, captain=bool(raw.get("was_captain")),
                impact=(bool(raw.get("impact_player")) or (str(raw.get("roster_id")), str(raw.get("user_id"))) in used) if side.impact_known or raw.get("impact_player") else None,
                batted=bool(raw.get("batted")), r=num(raw.get("bat_runs")), b=num(raw.get("bat_balls")), s4=num(raw.get("bat_fours")),
                s6=num(raw.get("bat_sixes")), out=bool(raw.get("bat_out")), to50=raw.get("balls_to_50"), to100=raw.get("balls_to_100"),
                bowled=bool(raw.get("bowled")), w=num(raw.get("bowl_wickets")), rc=num(raw.get("bowl_runs")), bb=num(raw.get("bowl_balls")))
            line.keeper = "keeper" in str(line.role or "").lower().replace(" ", "")
            line.gender = line.gender.capitalize() if line.gender else None
            line.hand = {"r": "Right", "l": "Left"}.get(str(line.hand or "")[:1].lower())
            side.lines.append(line)
        side.impact = [l for l in side.lines if l.impact]
        sides.append(side)
    sides[0].other, sides[1].other = sides[1], sides[0]
    if award and award.get("name"):
        found = [l for s in sides for l, raw in zip(s.lines, [x for x in match.lines if B.side_of(match, x.get("team_name")) is s.team])
                 if norm(l.name) == norm(award["name"]) and (not award.get("team") or norm(award["team"]) == norm(s.team["name"]))
                 and (award.get("roster_id") is None or str(award["roster_id"]) == str(raw.get("roster_id")))
                 and (award.get("player_id") is None or str(award["player_id"]) == str(raw.get("player_id")))]
        for s in sides:
            for l in s.lines:
                l.potm = len(found) == 1 and l is found[0]
    return sides


def _balls(out, match, sides, earlier):
    """Fold the deliveries in; ``True`` when the match also has a win estimate."""
    detail = next((l["record_detail"] for l in match.lines if isinstance(l.get("record_detail"), dict)), {})
    starts, six = detail.get("innings_starts") or {}, match.ball_format != "The100"
    per = 6 if six else 5
    length = num(detail.get("overs") or out.book.overs) * per
    ids, named = {}, {}
    for side in sides:
        raws = [x for x in match.lines if B.side_of(match, x.get("team_name")) is side.team]
        for line, raw in zip(side.lines, raws):
            if raw.get("roster_id") is not None:
                ids[side.team["id"], str(raw["roster_id"])] = line
            named.setdefault((side.team["id"], norm(line.name)), []).append(line)

    def find(side, rid, name):
        hit = ids.get((side.team["id"], str(rid))) if rid is not None else None
        options = named.get((side.team["id"], norm(name)), ())
        return hit or (options[0] if len(options) == 1 else None)
    whole = lambda n: bool((starts.get(str(n)) or {}).get("complete"))
    model = None
    if whole(1) and 30 <= length <= 120:
        model = chances.Model(length, chances.par(match.pitch, length, earlier))
    for side in sides:
        for line in side.lines:  # recorded from here on, so a nought is a real one
            line.ct = line.kct = line.st = line.ro = line.drops = 0
            line.wpa_field = 0.0
            if line.batted:
                line.dots, line.six, line.press_r, line.press_b, line.wpa_bat = 0, 0, 0, 0, 0.0
            if line.bowled:
                line.wdots = line.c4 = line.c6 = line.extras = line.maidens = line.press_w = 0
                line.wpa_bowl = 0.0
    if any("dropped_catch" not in b for b in match.balls):
        for side in sides:
            for line in side.lines:
                line.drops = None
    state, target, in_over, so_far, estimated = {}, None, {}, {}, False
    for raw in match.balls:
        innings = raw.get("innings")
        if innings not in (1, 2):  # a Super Over decides a tie; it is not part of the figures
            continue
        side = next((s for s in sides if norm(s.team["name"]) == norm(raw.get("team"))), None)
        if side is None:
            continue
        r0, w0, b0 = state.get(innings, (0, 0, 0))
        legal, total, wicket = bool(raw.get("legal")), num(raw.get("team_runs")), bool(raw.get("wicket"))
        batter, bowler = find(side, raw.get("rid"), raw.get("batter")), find(side.other, raw.get("bid"), raw.get("bowler"))
        known = whole(innings)
        ball = Ball(side=side, bl=batter, wl=bowler, innings=innings, phase=B.SHORT.get(raw.get("phase")), legal=legal, runs=num(raw.get("bat_runs")),
                    faced=num(raw.get("faced")), conceded=num(raw.get("conceded")), total=total, extra=raw.get("extra_type"), wicket=wicket,
                    credited=bool(raw.get("bowler_wicket")), drop=bool(raw["dropped_catch"]) if "dropped_catch" in raw else None,
                    brat=raw.get("batter_rating"), wrat=raw.get("bowler_rating"), opener=known and innings == 1 and legal and b0 == 0,
                    spell=raw.get("spell_first_legal_ball"), over=raw["over"] if isinstance(raw.get("over"), int) else b0 // per + 1 if known else None,
                    nth=b0 % per + 1 if known else None)
        if known:
            ball.r0, ball.w0, ball.b0, ball.left = r0, w0, b0, length - b0
        if wicket:
            ball.how = B.dismissal(raw.get("how"))
            ball.victim = find(side, raw.get("dismissed_rid"), raw["dismissed_batter"]) if raw.get("dismissed_batter") else batter
            ball.catcher = find(side.other, raw.get("fielder_rid"), raw.get("fielder")) if raw.get("fielder") else None
        if ball.drop:
            ball.dropper = find(side.other, raw.get("drop_fielder_rid"), raw.get("drop_fielder")) if raw.get("drop_fielder") else None
        state[innings] = (r0 + total, w0 + wicket, b0 + legal)
        if model and known and (innings == 1 or target):
            after = (r0 + total, w0 + wicket, length - b0 - legal)
            ball.p0, ball.p1 = model.chance(innings, r0, w0, length - b0, target), model.chance(innings, *after, target)
            ball.press = model.pressure(innings, r0, w0, length - b0, target)
            estimated = True
        side.balls.append(ball)
        side.other.against.append(ball)
        out.balls.append(ball)
        _credit(ball, so_far)
        if six and known and bowler:
            spell = in_over.setdefault((innings, ball.over), [set(), 0, 0])
            spell[0].add(id(bowler)); spell[1] += legal; spell[2] += ball.conceded
            if legal and spell[1] == 6 and not spell[2] and len(spell[0]) == 1:
                bowler.maidens = (bowler.maidens or 0) + 1
        if innings == 1:
            target = state[1][0] + 1
    for credit in match.fielding:
        side = next((s for s in sides if norm(s.team["name"]) == norm(credit.get("team"))), None)
        line = find(side, None, credit.get("name")) if side else None
        if line is not None:
            line.ct += num(credit.get("catches")) + num(credit.get("keeper_catches"))
            line.kct += num(credit.get("keeper_catches"))
            line.st += num(credit.get("stumpings"))
            line.ro += sum(num(credit.get(k)) for k in ("direct_runouts", "assisted_runouts", "unclassified_runouts"))
    for ball in side_balls(sides):
        if ball.dropper is not None and ball.dropper.drops is not None:
            ball.dropper.drops += 1
    for side in sides:
        track = [b for b in side.balls if b.p1 is not None]
        mine = [b.p1 for b in track] + [1 - b.p1 for b in side.against if b.p1 is not None]
        if mine:
            side.low, side.high = min(mine), max(mine)
        side.par = model.par if model else None
        for line in side.lines:
            if line.wpa_bat is not None and not estimated:
                line.wpa_bat = line.press_r = line.press_b = None
            if line.wpa_bowl is not None and not estimated:
                line.wpa_bowl = line.press_w = None
            if not estimated:
                line.wpa_field = None
    for n, side in ((1, next((s for s in sides if s.first), sides[0])), (2, next((s for s in sides if not s.first), sides[1]))):
        if whole(n) or state.get(n, (0, 0, 0)) == (num(side.r), num(side.w), num(side.b)):
            continue
        for line in side.lines:  # only part of the innings was recorded: its totals aren't known
            line.dots = line.six = line.to30 = line.press_r = line.press_b = line.wpa_bat = None
        for line in side.other.lines:
            line.wdots = line.c4 = line.c6 = line.extras = line.maidens = line.press_w = line.wpa_bowl = None
    return estimated


def side_balls(sides):
    return [ball for side in sides for ball in side.balls]


def _credit(ball, so_far):
    """One delivery into the figures of the players who took part in it."""
    batter, bowler, runs = ball.bl, ball.wl, ball.runs
    change = ball.p1 - ball.p0 if ball.p1 is not None else None
    tight = ball.press is not None and ball.press >= chances.CLOSE
    run_out = ball.wicket and ball.how == "Run out"
    if batter:
        done = so_far.setdefault(id(batter), [0, 0])
        ball.batr = done[0]
        if batter.dots is not None:
            batter.dots += int(ball.faced and not runs)
            if done[1] < 6:
                batter.six += runs
            if done[0] < 30 <= done[0] + runs:
                batter.to30 = done[1] + ball.faced
            if tight:
                batter.press_r += runs
                batter.press_b += ball.faced
        done[0] += runs
        done[1] += ball.faced
    if bowler and bowler.wdots is not None:
        bowler.wdots += int(ball.legal and not ball.conceded)
        bowler.c4 += int(runs == 4)
        bowler.c6 += int(runs == 6)
        bowler.extras += max(0, ball.conceded - runs)
        bowler.press_w += int(tight and ball.credited)
    if change is None:
        return
    # A wide is the bowler's doing alone. A run-out belongs to the batter who is
    # out and the fielder who is named, not to the bowler.
    victim = ball.victim if run_out else batter
    if victim and victim.wpa_bat is not None and (ball.wicket or ball.extra != "wide"):
        victim.wpa_bat += change
    if run_out:
        if ball.catcher and ball.catcher.wpa_field is not None:
            ball.catcher.wpa_field -= change
    elif bowler and bowler.wpa_bowl is not None:
        bowler.wpa_bowl -= change
