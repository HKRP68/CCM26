"""One tournament's cricket, worked out from its saved scorecards.

A ``Book`` is built from the rows ``/tournamentstats`` already reads
(``TournamentPlayerStats`` and ``TournamentMatch.scorecard_json``) and through
the same helpers, so the bot and the Mini App cannot show different numbers.
What it adds comes from the ball-by-ball evidence stored with a scorecard:
phases, match-ups, dismissals, partnerships. A match without that evidence
still counts everywhere else, and a share such as the dot-ball percentage is
measured only over the balls that were recorded.

``read`` caches books. A small signature query notices a new, edited or removed
result, so a finished match shows up within a few seconds.
"""
from collections import OrderedDict, defaultdict
import hashlib
import json
import logging
import pickle
import threading
import time
from types import SimpleNamespace
import zlib

from sqlalchemy.orm import defer

from services import scorecard_lines
from services.stats_hub import room

logger = logging.getLogger(__name__)

VISIBLE = ("active", "paused", "completed")
PHASES = ("powerplay", "middle", "death")
SHORT = {"powerplay": "pp", "middle": "mid", "death": "dth"}
LEAGUE_STAGES = ("league", "group")
MAX_BOOKS = 10
SIGNATURE_TTL = 4

_LOCK = threading.Lock()
_BOOKS = OrderedDict()
_BUILDING = {}


def norm(value):
    return " ".join(str(value or "").split()).casefold()


def num(value):
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError, OverflowError):
        return 0


def rate(top, bottom, factor=1, digits=2):
    return round(factor * top / bottom, digits) if bottom else None


def overs(balls):
    return f"{num(balls) // 6}.{num(balls) % 6}"


def player_key(source):
    """A short, URL-safe name for ``tournament_service.player_identity``."""
    from services.tournament_service import player_identity
    kind, value = player_identity(source)
    if kind == "n":
        return "n" + hashlib.sha1(norm(value).encode()).hexdigest()[:12]
    return f"{kind}{value}"


def short_name(name):
    words = [w for w in str(name or "").split() if w]
    if len(words) >= 2:
        return "".join(w[0] for w in words[:4]).upper()
    return (str(name or "") or "?")[:3].upper()


# ── Which tournaments may be shown ───────────────────────────────────

def visible(session, tournament_id):
    """The tournament, or ``None`` when it is a draft, cancelled or missing."""
    from models import Tournament
    tour = session.get(Tournament, int(tournament_id))
    return tour if tour is not None and (tour.status or "").lower() in VISIBLE else None


def visible_query(session):
    from models import Tournament
    return session.query(Tournament).filter(Tournament.status.in_(VISIBLE))


# ── Recorded deliveries, kept small ──────────────────────────────────

class Balls:
    """A match's deliveries, packed until they are read.

    Unpacked they take about forty times the room, and a small server has no
    space for several seasons of that. The latest ``OPEN`` matches stay
    unpacked, so going back to one costs nothing extra.
    They are for reading only: a change to one would be lost.
    """
    __slots__ = ("packed", "count")
    OPEN = 12
    _open, _lock = OrderedDict(), threading.Lock()

    def __init__(self, rows):
        self.count, self.packed = len(rows), zlib.compress(pickle.dumps(rows, 5), 1)

    def rows(self):
        with self._lock:
            held = self._open.get(self)
            if held is not None:
                self._open.move_to_end(self)
                return held
        held = pickle.loads(zlib.decompress(self.packed))  # our own bytes, never anyone else's
        with self._lock:
            self._open[self] = held
            while len(self._open) > self.OPEN:
                self._open.popitem(last=False)
        return held

    @classmethod
    def close(cls):
        with cls._lock:
            cls._open.clear()

    def __len__(self):
        return self.count

    def __iter__(self):
        return iter(self.rows())

    def __getitem__(self, at):
        return self.rows()[at]


# ── Reading one match ────────────────────────────────────────────────

def _lines(raw, match_id):
    try:
        data = json.loads(raw) if raw else []
    except (TypeError, ValueError):
        logger.warning("tournament match %s has an unreadable scorecard", match_id)
        return []
    return [row for row in data if isinstance(row, dict)] if isinstance(data, list) else []


def _plain(fx):
    """The row's values without its session: a book outlives the request that built it."""
    return SimpleNamespace(**{c.key: getattr(fx, c.key) for c in fx.__mapper__.column_attrs if c.key != "scorecard_json"})


def _match(fx, teams, raw=None):
    from services.record_telemetry import analyse
    lines = _lines(fx.scorecard_json if raw is None else raw, fx.id)
    detail = next((row["record_detail"] for row in lines
                   if isinstance(row.get("record_detail"), dict)), None)
    try:
        evidence = analyse(detail, lines=lines)
    except (KeyError, TypeError, ValueError, AttributeError):
        logger.warning("tournament match %s has unreadable delivery evidence", fx.id)
        evidence = {}
    balls = [] if evidence.get("invalid_reason") else [
        b for b in evidence.get("deliveries") or [] if isinstance(b, dict)]
    t1, t2 = teams.get(fx.team1_id), teams.get(fx.team2_id)
    winner = fx.winner_team_id if fx.winner_team_id in teams else None
    kind = fx.result_type or ("win" if winner else "tie")
    names = {t["id"]: norm(t["name"]) for t in (t1, t2) if t}
    # For the totals: these lines keep the hat-tricks only the deliveries can prove.
    short = scorecard_lines._short(lines)
    for line in lines:  # ``balls`` keeps them, packed; a whole season unpacked is over 100 MB
        if isinstance(line.get("record_detail"), dict) and "deliveries" in line["record_detail"]:
            line["record_detail"] = {k: v for k, v in line["record_detail"].items() if k != "deliveries"}
    potm = next((row["match_potm"] for row in lines
                 if isinstance(row.get("match_potm"), dict) and row["match_potm"].get("name")), None)
    return SimpleNamespace(
        id=fx.id, match_id=fx.match_id, no=fx.match_no, round=fx.round_no, stage=fx.stage or "league",
        date=fx.completed_at.isoformat() if fx.completed_at else None,
        t1=t1, t2=t2, winner=winner, kind=kind, result=fx.result_text,
        venue=fx.venue, home=fx.home_team_id,
        pitch=next((row["played_pitch"] for row in lines if row.get("played_pitch")), None) or fx.pitch_type,
        r1=fx.inn1_runs, w1=fx.inn1_wickets, b1=fx.inn1_balls,
        r2=fx.inn2_runs, w2=fx.inn2_wickets, b2=fx.inn2_balls,
        simulated=bool(fx.is_simulated), lines=scorecard_lines.shared(lines), short=scorecard_lines.shared(short), balls=Balls(balls) if balls else [], names=names,
        stands=[] if not balls else scorecard_lines.shared(evidence.get("partnerships") or []),
        fielding=[] if not balls else scorecard_lines.shared(evidence.get("fielding") or []),
        ball_format=(detail or {}).get("ball_format"), potm=potm, fixture=_plain(fx))


def side_of(match, team_name):
    """The match's team dict that ``team_name`` names, or ``None``."""
    wanted = norm(team_name)
    return next((t for t in (match.t1, match.t2) if t and norm(t["name"]) == wanted), None)


def other(match, team):
    if team is None:
        return None
    return match.t2 if match.t1 and match.t1["id"] == team["id"] else match.t1


def outcome(match, team):
    """W, L, T or NR for one side."""
    if match.kind == "no_result":
        return "NR"
    if not match.winner:
        return "T"
    return "W" if team and match.winner == team["id"] else "L"


# ── The metrics each player carries ──────────────────────────────────

# key: (label, group, unit, better, needs). ``better`` is 1 for more, -1 for
# less, 0 for a figure that is not a ranking. ``needs`` names the qualification
# a rate must meet before it is ranked.
METRICS = OrderedDict([
    ("m", ("Matches", "General", "", 0, None)),
    ("mvp", ("MVP points", "Impact", "pts", 1, None)),
    ("mvp_bat", ("Batting impact", "Impact", "pts", 1, None)),
    ("mvp_bowl", ("Bowling impact", "Impact", "pts", 1, None)),
    ("potm", ("Player of the Match awards", "Impact", "awards", 1, None)),
    ("r", ("Runs", "Batting", "runs", 1, None)),
    ("bi", ("Innings", "Batting", "inns", 0, None)),
    ("b", ("Balls faced", "Batting", "balls", 0, None)),
    ("no", ("Not outs", "Batting", "", 1, None)),
    ("hs", ("Highest score", "Batting", "", 1, None)),
    ("avg", ("Batting average", "Batting", "avg", 1, "out")),
    ("sr", ("Batting strike rate", "Batting", "SR", 1, "bat")),
    ("f50", ("Fifties", "Batting", "50s", 1, None)),
    ("f100", ("Hundreds", "Batting", "100s", 1, None)),
    ("s4", ("Fours", "Batting", "4s", 1, None)),
    ("s6", ("Sixes", "Batting", "6s", 1, None)),
    ("dk", ("Ducks", "Batting", "ducks", 0, None)),
    ("bdp", ("Runs in boundaries", "Batting", "%", 1, "bat")),
    ("bpb", ("Balls per boundary", "Batting", "balls", -1, "bat")),
    ("dtp", ("Dot balls faced", "Batting", "%", -1, "bat")),
    ("sr_pp", ("Powerplay strike rate", "Batting", "SR", 1, "b_pp")),
    ("sr_mid", ("Middle-overs strike rate", "Batting", "SR", 1, "b_mid")),
    ("sr_dth", ("Death strike rate", "Batting", "SR", 1, "b_dth")),
    ("w", ("Wickets", "Bowling", "wkts", 1, None)),
    ("wi", ("Bowling innings", "Bowling", "inns", 0, None)),
    ("bb", ("Balls bowled", "Bowling", "balls", 0, None)),
    ("rc", ("Runs conceded", "Bowling", "runs", 0, None)),
    ("econ", ("Economy", "Bowling", "econ", -1, "bowl")),
    ("bavg", ("Bowling average", "Bowling", "avg", -1, "wkt")),
    ("bsr", ("Bowling strike rate", "Bowling", "balls/wkt", -1, "wkt")),
    ("bf", ("Best figures", "Bowling", "", 1, None)),
    ("w3", ("3 and 4-wicket hauls", "Bowling", "hauls", 1, None)),
    ("w5", ("5-wicket hauls", "Bowling", "hauls", 1, None)),
    ("ht", ("Hat-tricks", "Bowling", "", 1, None)),
    ("wdp", ("Dot balls bowled", "Bowling", "%", 1, "bowl")),
    ("ec_pp", ("Powerplay economy", "Bowling", "econ", -1, "w_pp")),
    ("ec_mid", ("Middle-overs economy", "Bowling", "econ", -1, "w_mid")),
    ("ec_dth", ("Death economy", "Bowling", "econ", -1, "w_dth")),
    ("ct", ("Catches", "Fielding", "catches", 1, None)),
    ("st", ("Stumpings", "Fielding", "", 1, None)),
    ("ro", ("Run-outs", "Fielding", "", 1, None)),
])


def metric_list():
    return [dict(key=k, label=v[0], group=v[1], unit=v[2], better=v[3], needs=v[4])
            for k, v in METRICS.items()]


def base_figures(row):
    """The figures any stored stat row carries, live or archived."""
    get = lambda name: getattr(row, name, None)
    runs, balls, outs = num(get("bat_runs")), num(get("bat_balls")), num(get("bat_outs"))
    wkts, conceded, bowled = num(get("bowl_wickets")), num(get("bowl_runs")), num(get("bowl_balls"))
    fours, sixes, innings = num(get("bat_fours")), num(get("bat_sixes")), num(get("bat_innings"))
    best_runs = get("best_bowl_runs")
    has_figure = best_runs is not None and best_runs >= 0
    return dict(
        m=num(get("matches")), bi=innings, r=runs, b=balls, no=max(0, innings - outs), out=outs,
        hs=num(get("highest_score")) if innings else None, hsn=bool(get("highest_score_not_out")),
        avg=rate(runs, outs), sr=rate(runs, balls, 100), s4=fours, s6=sixes,
        f50=get("fifties"), f100=get("hundreds"), dk=get("ducks"),
        bdp=rate(4 * fours + 6 * sixes, runs, 100, 1), bpb=rate(balls, fours + sixes, 1, 1),
        wi=num(get("bowl_innings")), bb=bowled, w=wkts, rc=conceded,
        econ=rate(conceded, bowled, 6), bavg=rate(conceded, wkts), bsr=rate(bowled, wkts, 1, 1),
        bf=f"{num(get('best_bowl_wickets'))}/{best_runs}" if has_figure else None,
        # One sortable number for best figures: wickets first, then fewer runs.
        bfv=num(get("best_bowl_wickets")) * 1000 - best_runs if has_figure else None,
        w3=get("three_fers"), w5=get("five_fers"), ht=get("hattricks"), potm=get("potm"))


# ── Building ─────────────────────────────────────────────────────────

def season_colour(name):
    """The Season 7 package's colour for one of its sides, when nobody chose another."""
    from services.s7 import brand
    try:
        found = brand.franchise(name)
    except (OSError, ValueError, KeyError):
        return None
    return "#%02x%02x%02x" % tuple(found.colour[:3]) if found else None


def _teams(session, tour):
    from models import ChallengeTeam, TournamentTeam
    from services.card_identity import team_colour
    from services.stats_hub import dbcache
    out = OrderedDict()
    rows = session.query(TournamentTeam).filter_by(tournament_id=tour.id).order_by(TournamentTeam.sort_order, TournamentTeam.id).all()
    linked = [row.challenge_team_id for row in rows if row.challenge_team_id]
    # Colours and results look these up one by one; now they are already here.
    dbcache.keep(session, *rows, *(session.query(ChallengeTeam).filter(ChallengeTeam.id.in_(linked)) if linked else ()))
    letsplay = (tour.kind or "") == "letsplay"
    for row in rows:
        out[row.id] = dict(
            id=row.id, name=row.name, short=row.short_name or short_name(row.name),
            colour=team_colour(session, tournament_team_id=row.id, tournament_id=tour.id,
                               team_name=row.name) or season_colour(row.name),
            logo=f"/media/team/{row.id}.png", stadium=row.home_stadium,
            # In a Let's Play tournament the team already is its player.
            manager=None if letsplay else row.owner_name)
    return out


def _identities(session, rows):
    from models import ChallengePlayer, Player
    rosters = {r.roster_id for r in rows if r.player_id is None and r.roster_id is not None}
    linked = {}
    if rosters:
        linked = dict(session.query(ChallengePlayer.id, ChallengePlayer.source_player_id)
                      .filter(ChallengePlayer.id.in_(rosters)))
    ids = {r.player_id for r in rows if r.player_id} | {v for v in linked.values() if v}
    found = {}
    if ids:
        from services.player_art import with_face
        faced = with_face(session)
        for p in session.query(Player).filter(Player.id.in_(ids)):
            found[p.id] = dict(pid=p.id, role=p.category, country=p.country, version=p.version,
                               ovr=p.rating, bat=p.bat_rating, bowl=p.bowl_rating,
                               hand=p.bat_hand, style=p.bowl_style, face=faced(p.id, p.name, p.image_url))
    return linked, found


def build(session, tour):
    from models import TournamentMatch
    from services import tournament_mvp, tournament_service as TS
    teams = _teams(session, tour)
    by_name = {norm(t["name"]): t for t in teams.values()}
    completed = (session.query(TournamentMatch)
                 .filter_by(tournament_id=tour.id, status="completed")
                 .order_by(TournamentMatch.completed_at, TournamentMatch.match_no, TournamentMatch.id)
                 .options(defer(TournamentMatch.scorecard_json)).all())
    matches = [_match(fx, teams, raw) for fx, raw in zip(completed, scorecard_lines.texts(session, completed))]

    cards = [(m.match_id, m.__dict__.pop("short")) for m in matches if m.lines]
    rows = TS._stat_rows(session, tour.id)
    if rows:
        rows = TS.recover_detailed_player_stats(session, rows, cards)
    else:
        rows = [SimpleNamespace(**acc) for acc in
                TS._aggregate_player_stats(cards, TS._summary_awards(session, cards)).values()]
    linked, people = _identities(session, rows)
    impact = {player_key(vars(r)): r for r in tournament_mvp.mvp_rows(session, tour.id)}

    players = OrderedDict()
    for row in rows:
        key = player_key(dict(roster_id=row.roster_id, player_id=row.player_id, name=row.name))
        team = by_name.get(norm(row.team_name))
        master = row.player_id or linked.get(row.roster_id)
        points = impact.get(key)
        players[key] = dict(
            base_figures(row), key=key, name=row.name or "Player", team=row.team_name,
            tid=team["id"] if team else None, **(people.get(master) or dict(pid=None, face=False)),
            mvp=points.points if points else 0, mvp_bat=round(points.bat_points, 1) if points else 0,
            mvp_bowl=round(points.bowl_points, 1) if points else 0,
            mvp_result=points.result_points if points else 0,
            mvp_award=points.award_points if points else 0, wins=points.wins if points else 0)

    book = SimpleNamespace(
        id=tour.id, name=tour.name, kind=TS.tournament_kind(tour), teams=teams, by_name=by_name,
        matches=matches, players=players, built=time.time(),
        min_bat=num(tour.min_balls_for_sr), min_bowl=num(tour.min_balls_for_econ),
        overs=tour.overs or 20, bat_log=defaultdict(list), bowl_log=defaultdict(list),
        duels={}, exits=defaultdict(lambda: defaultdict(int)), takes=defaultdict(lambda: defaultdict(int)),
        styles=defaultdict(lambda: defaultdict(lambda: [0, 0, 0, 0])))
    _logs(book)
    _ball_by_ball(book)
    return book


def _logs(book):
    for match in book.matches:
        for line in match.lines:
            key = player_key(line)
            team = side_of(match, line.get("team_name"))
            context = dict(key=key, name=line.get("name") or "Player", team=line.get("team_name"),
                           tid=team["id"] if team else None, match=match, opp=other(match, team),
                           res=outcome(match, team) if team else None)
            if line.get("batted"):
                book.bat_log[key].append(dict(
                    context, r=num(line.get("bat_runs")), b=num(line.get("bat_balls")),
                    s4=num(line.get("bat_fours")), s6=num(line.get("bat_sixes")),
                    out=bool(line.get("bat_out")),
                    to50=line.get("balls_to_50"), to100=line.get("balls_to_100")))
            if line.get("bowled"):
                book.bowl_log[key].append(dict(
                    context, w=num(line.get("bowl_wickets")), rc=num(line.get("bowl_runs")),
                    b=num(line.get("bowl_balls"))))


HOW = (("caught behind", "Caught behind"), ("caught and bowled", "Caught & bowled"),
       ("c & b", "Caught & bowled"), ("c&b", "Caught & bowled"), ("caught", "Caught"),
       ("stump", "Stumped"), ("run out", "Run out"), ("lbw", "LBW"), ("hit", "Hit wicket"),
       ("bowled", "Bowled"))


def dismissal(how):
    text = str(how or "").lower()
    return next((label for needle, label in HOW if needle in text), "Other")


def pace_or_spin(style):
    text = str(style or "").lower()
    if any(w in text for w in ("spin", "off", "leg", "orthodox", "chinaman", "wrist", "slow")):
        return "Spin"
    if any(w in text for w in ("fast", "medium", "pace", "seam", "swing")):
        return "Pace"
    return None


def finder(match):
    """Who a delivery's names and roster numbers mean, as player keys."""
    ids, names = {}, defaultdict(set)
    for line in match.lines:
        key = player_key(line)
        if line.get("roster_id") is not None:
            ids[str(line["roster_id"])] = key
        names[(norm(line.get("name")), norm(line.get("team_name")))].add(key)

    def find(rid, name, team):
        if rid is not None and str(rid) in ids:
            return ids[str(rid)]
        options = names.get((norm(name), norm(team)), ())
        return next(iter(options)) if len(options) == 1 else None
    return find


def _ball_by_ball(book):
    """Fold recorded deliveries into phases, duels, dismissals and dot balls."""
    bat = defaultdict(lambda: defaultdict(int))
    bowl = defaultdict(lambda: defaultdict(int))
    field = defaultdict(lambda: defaultdict(int))
    for match in book.matches:
        if not match.balls:
            continue
        find = finder(match)
        for ball in match.balls:
            batter = find(ball.get("rid"), ball.get("batter"), ball.get("team"))
            bowler = find(ball.get("bid"), ball.get("bowler"), ball.get("opponent"))
            phase = SHORT.get(ball.get("phase"))
            faced, legal = num(ball.get("faced")), int(bool(ball.get("legal")))
            runs, conceded = num(ball.get("bat_runs")), num(ball.get("conceded"))
            wicket = bool(ball.get("wicket"))
            credited = bool(ball.get("bowler_wicket"))
            victim = batter
            if wicket and ball.get("dismissed_batter"):
                victim = find(ball.get("dismissed_rid"), ball["dismissed_batter"], ball.get("team"))
            how = dismissal(ball.get("how")) if wicket else None
            if batter:
                row = bat[batter]
                row["b"] += faced
                row["dots"] += int(faced and not runs)
                if phase:
                    row[f"r_{phase}"] += runs
                    row[f"b_{phase}"] += faced
                style = pace_or_spin(ball.get("bowler_style"))
                if style:
                    cell = book.styles[batter][style]
                    cell[0] += runs
                    cell[1] += faced
                    cell[2] += int(credited and victim == batter)
                    cell[3] += int(faced and not runs)
            if bowler:
                row = bowl[bowler]
                row["b"] += legal
                row["dots"] += int(legal and not conceded)
                if phase:
                    row[f"r_{phase}"] += conceded
                    row[f"b_{phase}"] += legal
                    row[f"w_{phase}"] += int(credited)
                if credited:
                    book.takes[bowler][how] += 1
            if batter and bowler:
                duel = book.duels.setdefault((batter, bowler), dict(r=0, b=0, w=0, s4=0, s6=0, dots=0))
                duel["r"] += runs
                duel["b"] += faced
                duel["w"] += int(credited and victim == batter)
                duel["s4"] += int(runs == 4)
                duel["s6"] += int(runs == 6)
                duel["dots"] += int(faced and not runs)
            if wicket and victim:
                book.exits[victim][how] += 1
        for credit in match.fielding:
            key = find(None, credit.get("name"), credit.get("team"))
            if key:
                field[key]["ct"] += num(credit.get("catches")) + num(credit.get("keeper_catches"))
                field[key]["st"] += num(credit.get("stumpings"))
                field[key]["ro"] += sum(num(credit.get(k)) for k in
                                        ("direct_runouts", "assisted_runouts", "unclassified_runouts"))
    recorded = any(m.balls for m in book.matches)
    for key, player in book.players.items():
        b, w = bat.get(key, {}), bowl.get(key, {})
        player["dtp"] = rate(b.get("dots", 0), b.get("b", 0), 100, 1)
        player["wdp"] = rate(w.get("dots", 0), w.get("b", 0), 100, 1)
        for phase in SHORT.values():
            player[f"r_{phase}"], player[f"b_{phase}"] = b.get(f"r_{phase}", 0), b.get(f"b_{phase}", 0)
            player[f"sr_{phase}"] = rate(b.get(f"r_{phase}", 0), b.get(f"b_{phase}", 0), 100)
            player[f"w_{phase}"], player[f"wr_{phase}"] = w.get(f"b_{phase}", 0), w.get(f"r_{phase}", 0)
            player[f"wk_{phase}"] = w.get(f"w_{phase}", 0)
            player[f"ec_{phase}"] = rate(w.get(f"r_{phase}", 0), w.get(f"b_{phase}", 0), 6)
        for name in ("ct", "st", "ro"):
            player[name] = field[key][name] if recorded else None


# ── Cache ────────────────────────────────────────────────────────────

def signature(session, tour):
    from sqlalchemy import func
    from models import TournamentMatch, TournamentPlayerStats, TournamentTeam
    M, T, P = TournamentMatch, TournamentTeam, TournamentPlayerStats
    results = session.query(
        func.count(M.id), func.max(M.id), func.max(M.completed_at), func.sum(M.inn1_runs),
        func.sum(M.inn2_runs), func.sum(M.inn1_wickets), func.sum(M.inn2_wickets), func.sum(M.winner_team_id)
    ).filter(M.tournament_id == tour.id, M.status == "completed").one()
    totals = session.query(func.count(P.id), func.max(P.id), func.sum(P.bat_runs), func.sum(P.bowl_wickets)
                           ).filter(P.tournament_id == tour.id).one()
    names = tuple(session.query(T.id, T.name, T.short_name, T.logo_url)
                  .filter(T.tournament_id == tour.id).order_by(T.id).all())
    return (tour.status, tour.name, tour.min_balls_for_sr, tour.min_balls_for_econ,
            tuple(results), tuple(totals), tuple(tuple(n) for n in names))


def read(session, tour):
    """The tournament's book, rebuilt only when its results have changed."""
    scope = (str(session.get_bind().url), tour.id)
    now = time.monotonic()
    with _LOCK:
        held = _BOOKS.get(scope)
        if held and now - held[1] < SIGNATURE_TTL:
            _BOOKS.move_to_end(scope)
            return held[0]
        gate = _BUILDING.setdefault(scope, threading.Lock())
    with gate:
        with _LOCK:
            held = _BOOKS.get(scope)
        if held and time.monotonic() - held[1] < SIGNATURE_TTL:
            return held[0]
        from services import player_art
        mark = signature(session, tour), player_art.index(session).mark      # new artwork: other faces
        if held and held[2] == mark:
            book = held[0]
        else:
            with room.heavy:
                book = build(session, tour)
        with _LOCK:
            _BOOKS[scope] = (book, time.monotonic(), mark)
            _BOOKS.move_to_end(scope)
            while len(_BOOKS) > MAX_BOOKS:
                old, _ = _BOOKS.popitem(last=False)
                _BUILDING.pop(old, None)
        return book


def forget(most):
    """Keep only the ``most`` tournaments looked at last."""
    with _LOCK:
        while len(_BOOKS) > most:
            _BOOKS.popitem(last=False)


def clear():
    with _LOCK:
        _BOOKS.clear()
        _BUILDING.clear()
    Balls.close()
