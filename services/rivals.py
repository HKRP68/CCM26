"""Rivalry matches, and who to watch out for, from every season of the league.

A rivalry is a pair of teams of this tournament (``Tournament.rivals_json``).
Before the first match the bot finds them itself from how often the teams met,
how even and how close it was, and whether they met in a playoff; every team
gets at least one. The admin can change them on the Match days page. Their
fixtures carry ``rivalry``: a bigger crowd (``club_coaches.crowd``) and more fans
for the winner (``tournament_dynamics``). A finished match keeps what it had.

``Past`` answers the questions about earlier matches: two teams against each
other, and a player against one *user*, whichever team that user had then.
Results the bot simulated don't count, here as in the league's other records.
"""
from collections import Counter
from html import escape
import json
import logging
import re

from services.stats_hub import dbcache
from services.stats_hub.book import norm, num, rate

logger = logging.getLogger(__name__)
_KEPT = dbcache.Kept(3, seconds=600)
MOST = 2                    # rivals a team can have: more would be more income than the others get
BATTERS, BOWLERS = 2, 1     # to watch, of each team
RUNS, WICKETS, BALLS = 30, 2, 6         # fewer than these say nothing
PLAYOFF = lambda stage: (stage or "league") not in ("league", "group")
many = lambda n, one, more=None: f"{n:,} {one if n == 1 else more or one + 's'}"


# ── What happened before ─────────────────────────────────────────────

def _close(game):
    said = str(game.get("result") or "").casefold()
    by = re.search(r"by (\d+) (run|wicket)", said)
    return "super over" in said or bool(by) and int(by[1]) <= (10 if by[2] == "run" else 2)


def _compact(game):
    """One match with only what is asked of it here."""
    lines = [l for l in game.get("lines") or () if isinstance(l, dict)]
    evidence = next((l["match_evidence"] for l in lines if isinstance(l.get("match_evidence"), dict)), {})
    swapped = {norm(h.get("team")) for h in evidence.get("captain_handovers") or () if isinstance(h, dict)}
    a, b = norm(game.get("team1")), norm(game.get("team2"))
    users, men = {}, []
    for line in lines:
        side = norm(line.get("team_name"))
        if side not in (a, b):
            continue
        if line.get("user_id") is not None and side not in swapped:
            users.setdefault(side, line["user_id"])
        if line.get("batted") or line.get("bowled"):
            men.append((side, norm(line.get("name")), bool(line.get("batted")), num(line.get("bat_runs")), num(line.get("bat_balls")), bool(line.get("bat_out")),
                        bool(line.get("bowled")), num(line.get("bowl_wickets")), num(line.get("bowl_runs")), num(line.get("bowl_balls"))))
    duels = next((l["player_duels"] for l in lines if isinstance(l.get("player_duels"), list)), [])
    name = lambda who: norm(who.get("name") if isinstance(who, dict) else who)
    return dict(id=game.get("fixture_id"), season=game.get("season"), no=game.get("season_no"), tour=game.get("tour"), date=game.get("date"), stage=game.get("stage") or "league",
                a=a, b=b, winner=norm(game.get("winner")) if game.get("winner") else None, ra=game.get("runs1"), rb=game.get("runs2"), result=game.get("result"),
                close=_close(game), users=users, men=men,
                duels=[(name(d.get("batter")), name(d.get("bowler")), num(d.get("runs")), num(d.get("balls")), num(d.get("dismissals"))) for d in duels if isinstance(d, dict)])


def _read(session, tour):
    from services.stats_hub import archive, records, seasons
    scope = records.series_for(session, tour.id)
    found = archive._open(session, scope) if scope else None
    books = [found[0]] if found else [shown[0] for shown in (archive._alone(session, one.id) for one in seasons.like(session, tour)) if shown]
    out = []
    for shown in books:
        for game in shown.held_games(session):
            out.append(_compact(dict(game, tour=shown.where.get(game.get("season_id"), (None, None))[1])))
    return sorted(out, key=lambda g: (g["date"] or "", g["id"] or 0))


class Past:
    """Every finished match of the league, oldest first."""

    def __init__(self, session, tour):
        self.tour, self.games = tour.id, _KEPT.get((str(session.get_bind().url), tour.id), lambda: _read(session, tour))

    def between(self, one, two):
        pair = {norm(one), norm(two)}
        return [g for g in self.games if {g["a"], g["b"]} == pair and len(pair) == 2]

    def heat(self, one, two):
        """How much of a rivalry it is: 0 when they never met."""
        met = self.between(one, two)
        if not met:
            return 0
        won = Counter(g["winner"] for g in met)
        even = 1 - abs(won[norm(one)] - won[norm(two)]) / len(met)
        return round(len(met) * (.6 + .8 * even) + 1.5 * sum(g["close"] for g in met) + 2 * sum(PLAYOFF(g["stage"]) for g in met) + 2 * sum(g["stage"] == "final" for g in met), 3)

    def why(self, one, two):
        met = self.between(one, two)
        if not met:
            return "They have never met"
        won, close = Counter(g["winner"] for g in met), sum(g["close"] for g in met)
        first, second = sorted((won[norm(one)], won[norm(two)]), reverse=True)
        said = [many(len(met), "match", "matches"), f"{first}-{second}"] + ([many(close, "close finish", "close finishes")] if close else [])
        if any(g["stage"] == "final" for g in met):
            said.append("met in a final")
        elif any(PLAYOFF(g["stage"]) for g in met):
            said.append("met in the playoffs")
        return ", ".join(said)

    def players(self, *, users=(), team=None):
        """``{name: figures}`` of everyone who played against these users or this team, or of everyone."""
        out, foe = {}, norm(team) if team else None
        for g in self.games:
            for side, name, batted, r, b, gone, bowled, w, rc, bb in g["men"]:
                other = g["b"] if side == g["a"] else g["a"]
                if users and g["users"].get(other) not in users or foe and other != foe:
                    continue
                p = out.setdefault(name, dict(inns=0, r=0, b=0, out=0, m=0, w=0, rc=0, bb=0))
                if batted:
                    p["inns"] += 1; p["r"] += r; p["b"] += b; p["out"] += gone
                if bowled and bb:
                    p["m"] += 1; p["w"] += w; p["rc"] += rc; p["bb"] += bb
        return out


# ── Players to watch ─────────────────────────────────────────────────

def _gone(n):
    return f"out {many(n, 'time')}" if n else "never out"


def _bat(p):
    said = f"{many(p['r'], 'run')} in {many(p['inns'], 'innings', 'innings')}"
    return said, [f"strike rate {rate(p['r'], p['b'], 100, 0):.0f}" if p["b"] else None, _gone(p["out"])]


def _bowl(p):
    return f"{many(p['w'], 'wicket')} in {many(p['m'], 'match', 'matches')}", [f"economy {rate(p['rc'], p['bb'], 6, 1)}" if p["bb"] else None]


def squad(session, tour, team):
    """The players of a team who can play: ``{norm name: card}``."""
    from models import ChallengePlayer as P
    from services import injury_service
    if not team.challenge_team_id:
        return {}
    hurt = {norm(i.player_name) for i in injury_service.active_injuries(session, tour.id) if i.tournament_team_id == team.id} if injury_service.enabled_for(tour) else set()
    return {norm(p.name): p for p in session.query(P).filter_by(team_id=team.challenge_team_id) if norm(p.name) not in hurt}


def users(session, team):
    """The people who run a team, as saved matches name them."""
    from models import User
    from services.stats_hub.club import people
    who = list(people(team))
    return {i for (i,) in session.query(User.id).filter(User.telegram_id.in_(who))} if who else set()


def watch(session, tour, past, team, foe, *, batters=BATTERS, bowlers=BOWLERS, known=False):
    """Whom of ``team`` the users of ``foe`` should watch out for: first by what the player did against those users, in any
    season and for any team, then against the team ``foe``, then in all matches. ``known``: only the first two.

    ``[{name, pid, kind, line, more, against}]``; ``against``: user, team or None."""
    men, who = squad(session, tour, team), users(session, foe)
    sources = ([("user", past.players(users=who))] if who else []) + [("team", past.players(team=foe.name))] + ([] if known else [(None, past.players())])
    out, seen = [], set()
    for kind, most, words, worth in (("bat", batters, _bat, lambda p: p["r"] >= RUNS and (p["r"], p["r"] / max(1, p["b"]))),
                                     ("bowl", bowlers, _bowl, lambda p: p["w"] >= WICKETS and (p["w"], -p["rc"] / max(1, p["bb"])))):
        found = 0
        for against, figures in sources:
            for name in sorted((n for n, p in figures.items() if n in men and n not in seen and worth(p)), key=lambda n: (worth(figures[n]), n), reverse=True):
                if found == most:
                    break
                line, more = words(figures[name])
                seen.add(name); found += 1
                out.append(dict(name=men[name].name, pid=men[name].source_player_id, kind=kind, line=line, more=[m for m in more if m], against=against))
    return out


def battles(session, tour, past, a, b, most=2):
    """Batter against bowler of these two squads, ball by ball over all seasons: the ones that met most."""
    squads, totals = (squad(session, tour, a), squad(session, tour, b)), {}
    for g in past.games:
        for bat, bowl, r, balls, gone in g["duels"]:
            t = totals.setdefault((bat, bowl), [0, 0, 0])
            t[0] += r; t[1] += balls; t[2] += gone
    out = []
    for side, (ours, theirs) in ((a, squads), (b, squads[::-1])):
        found = sorted(((t[1] + 12 * t[2], bat, bowl, *t) for (bat, bowl), t in totals.items() if bat in ours and bowl in theirs and t[1] >= BALLS), reverse=True)
        out += [dict(bat=ours[bat].name, bowl=theirs[bowl].name, team=side.id, r=r, b=balls, out=gone, line=f"{many(r, 'run')} off {many(balls, 'ball')}, {_gone(gone)}")
                for _s, bat, bowl, r, balls, gone in found[:1]]
    return out[:most]


# ── Which pairs ──────────────────────────────────────────────────────

def _teams(session, tour):
    from models import TournamentTeam as T
    return {t.id: t for t in session.query(T).filter_by(tournament_id=tour.id).order_by(T.sort_order, T.id)}


def saved(tour):
    """``[{a, b, why}]``, or None while nobody has chosen."""
    if not tour.rivals_json:
        return None
    try:
        return [p for p in json.loads(tour.rivals_json) if isinstance(p, dict) and p.get("a") and p.get("b")]
    except (TypeError, ValueError):
        return []


def suggest(session, tour, past=None):
    """The hottest pairs, every team in one. With an odd number of teams one team has two.
    Empty when no two teams of this tournament have ever met."""
    past, teams = past or Past(session, tour), _teams(session, tour)
    ids = list(teams)
    heat = {(a, b): past.heat(teams[a].name, teams[b].name) for n, a in enumerate(ids) for b in ids[n + 1:]}
    if len(ids) < 2 or not any(heat.values()):
        return []
    free, pairs = set(ids), []
    ranked = sorted(heat, key=lambda pair: (-heat[pair], ids.index(pair[0]), ids.index(pair[1])))
    for a, b in ranked:         # those who never met come last, in the order of the list
        if a in free and b in free:
            pairs.append((a, b)); free -= {a, b}
    pairs += [next(pair for pair in ranked if left in pair and pair not in pairs) for left in free if len(ids) > 2]
    return [dict(a=a, b=b, why=past.why(teams[a].name, teams[b].name)) for a, b in pairs]


def choose(session, tour, pairs):
    """Save the rivalries and mark their unplayed matches. Raises ``ValueError`` with what is wrong."""
    teams, seen, count, clean = _teams(session, tour), set(), Counter(), []
    for p in pairs:
        a, b = p["a"], p["b"]
        if a not in teams or b not in teams or a == b:
            raise ValueError("Choose two different teams of this tournament.")
        if frozenset((a, b)) in seen:
            raise ValueError(f"{teams[a].name} and {teams[b].name} are rivals already.")
        seen.add(frozenset((a, b)))
        count.update((a, b))
        clean.append(dict(a=a, b=b, why=str(p.get("why") or "")[:120]))
    full = next((teams[i].name for i, n in count.items() if n > MOST), None)
    if full:
        raise ValueError(f"{full} would have more than {MOST} rivals.")
    tour.rivals_json = json.dumps(clean)
    return stamp(session, tour)


def stamp(session, tour):
    """Unplayed fixtures of the pairs are rivalry matches, a playoff between two rivals too. Returns how many there are."""
    from models import TournamentMatch as M
    pairs, marked = {frozenset((p["a"], p["b"])) for p in saved(tour) or ()}, 0
    if tour.rivals_json is None:
        return 0
    for f in session.query(M).filter(M.tournament_id == tour.id, M.status != "completed"):
        hot = frozenset((f.team1_id, f.team2_id)) in pairs
        marked += hot
        if bool(f.rivalry) != hot:
            f.rivalry = hot
    session.flush()
    return marked


def tend(session, tour):
    """From the bot's clock: find the rivalries once, before the first result, and mark new fixtures."""
    from models import TournamentMatch as M
    if tour.rivals_json is None:
        if session.query(M.id).filter_by(tournament_id=tour.id, status="completed").first() or not session.query(M.id).filter_by(tournament_id=tour.id).first():
            return 0
        tour.rivals_json = "[]"             # one look is enough, also when nobody ever met
        choose(session, tour, suggest(session, tour))
        return len(saved(tour))
    return stamp(session, tour) if saved(tour) else 0


# ── One rivalry, for the app, the card and the messages ──────────────

def record(past, a, b):
    """The matches of two teams: wins, the run of one side, and the latest ones."""
    met = past.between(a.name, b.name)[::-1]
    side = {norm(a.name): a.id, norm(b.name): b.id}
    won, first = Counter(side.get(g["winner"]) for g in met), side.get(met[0]["winner"]) if met else None
    run = next((n for n, g in enumerate(met) if side.get(g["winner"]) != first), len(met)) if first else 0
    return dict(met=len(met), won={a.id: won[a.id], b.id: won[b.id]}, level=won[None], run=run, runner=first, close=sum(g["close"] for g in met),
                playoffs=sum(PLAYOFF(g["stage"]) for g in met), form=[side.get(g["winner"]) for g in met[:5]],
                games=[dict(t=g["tour"], id=g["id"] if g["tour"] else None, season=g["season"], stage=g["stage"], date=g["date"], result=g["result"], winner=side.get(g["winner"]),
                            score={side[g["a"]]: g["ra"], side[g["b"]]: g["rb"]}) for g in met[:8]])


def lead(kept, a, b):
    """"Kochi lead 5-3"."""
    x, y = kept["won"][a.id], kept["won"][b.id]
    if not kept["met"]:
        return "First meeting"
    return f"Level at {x}-{y}" if x == y else f"{(a if x > y else b).name} lead {max(x, y)}-{min(x, y)}"


def view(session, tour, a, b, past=None):
    past = past or Past(session, tour)
    kept = record(past, a, b)
    return dict(kept, a=a.id, b=b.id, lead=lead(kept, a, b), hot=any({p["a"], p["b"]} == {a.id, b.id} for p in saved(tour) or ()),
                owners={t.id: t.owner_name for t in (a, b)}, watch={a.id: watch(session, tour, past, a, b), b.id: watch(session, tour, past, b, a)}, battles=battles(session, tour, past, a, b))


def board(session, tour):
    """All rivalries of a season for its page."""
    from models import TournamentMatch as M
    pairs, teams = saved(tour) or [], _teams(session, tour)
    if not pairs:
        return dict(rivals=[])
    past, out = Past(session, tour), []
    fixtures = session.query(M).filter(M.tournament_id == tour.id, M.rivalry.is_(True)).order_by(M.match_day, M.match_no, M.id).all()
    for p in pairs:
        a, b = teams.get(p["a"]), teams.get(p["b"])
        if a and b:
            kept = record(past, a, b)
            out.append(dict(a=a.id, b=b.id, met=kept["met"], won=kept["won"], lead=lead(kept, a, b), form=kept["form"],
                            left=[dict(id=f.id, no=f.match_no, day=f.match_day) for f in fixtures if {f.team1_id, f.team2_id} == {a.id, b.id} and f.status != "completed"]))
    return dict(rivals=out)


def against(row, foe):
    """Whom a figure is against, in public: the owner's name, else the team's."""
    return {"user": f"v {foe.owner_name or foe.name}", "team": f"v {foe.name}"}.get(row["against"], "in all matches")


def warnings(session, tour, past, team, foe):
    """For the owner of ``team``, in private: one batter and one bowler of ``foe`` who did well against them."""
    return [f"{r['name']}, {r['line']} against {'you' if r['against'] == 'user' else 'your team'}" for r in watch(session, tour, past, foe, team, batters=1, bowlers=1, known=True)]


# ── The post when its day opens ──────────────────────────────────────

def posts(session, tour, day):
    """One post for every rivalry match of a day that has just opened."""
    from models import TournamentMatch as M
    from services.tournament_watch import Post
    fixtures = [f for f in session.query(M).filter(M.tournament_id == tour.id, M.match_day == day.day_no, M.rivalry.is_(True), M.status == "scheduled").order_by(M.match_no) if f.team1_id and f.team2_id]
    if not fixtures or not tour.news_chat:
        return []
    from services.s7 import rivalry as card
    past, teams, out = Past(session, tour), _teams(session, tour), []
    for f in fixtures:
        a, b = teams[f.team1_id], teams[f.team2_id]
        found = view(session, tour, a, b, past)
        out.append(Post(chat_id=tour.news_chat, text=caption(tour, f, a, b, found), photo=card.picture(session, tour, f, a, b, found), kind="rivalry"))
    return out


def caption(tour, fixture, a, b, found):
    where = lambda t: " 🏠" if fixture.home_team_id == t.id else ""
    out = [f"🔥 <b>RIVALRY MATCH</b> · Match {fixture.match_no}" if not PLAYOFF(fixture.stage) else "🔥 <b>RIVALRY MATCH</b> · Playoffs",
           f"<b>{escape(a.name)}</b>{where(a)} v <b>{escape(b.name)}</b>{where(b)}", f"{escape(found['lead'])}" + (f" after {many(found['met'], 'match', 'matches')}" if found["met"] else "")]
    for team, foe in ((a, b), (b, a)):
        rows = found["watch"][team.id]
        if rows:
            out += ["", f"👀 <b>Watch out: {escape(team.name)}</b>"] + [f"{'🏏' if r['kind'] == 'bat' else '🎯'} {escape(r['name'])}: {r['line']} <i>{escape(against(r, foe))}</i>" for r in rows]
    if found["battles"]:
        out += ["", "⚔️ <b>Key battles</b>"] + [f"{escape(d['bat'])} v {escape(d['bowl'])}: {d['line']}" for d in found["battles"]]
    return "\n".join([*out, "", "🏟️ Bigger crowd, and extra fans for the winner."])
