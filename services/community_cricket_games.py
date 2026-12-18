"""Cricket knowledge modes. Questions are snapshots of recorded CMU data or
dated ICC tournament facts; live state never relies on an external API.
"""
from collections import Counter, defaultdict
from datetime import timedelta
import json
import random

from services.community_answer_service import key, name_variants

TYPES = ("statduel", "journey", "knowledgecup")
LABELS = dict(zip(TYPES, ("Cricket Stat Duel", "Career Journey", "Cricket Knowledge Cup")))
CUP_ROUNDS = 5
CUP_LOBBY = 30
CUP_CAP = 20

# Past event winners/runner-ups, not changing all-time records.
# ICC men's ODI World Cup 2023 review pack and T20 WC history (see guide).
ODI = [(1975,"West Indies","Australia"), (1979,"West Indies","England"),
       (1983,"India","West Indies"), (1987,"Australia","England"),
       (1992,"Pakistan","England"), (1996,"Sri Lanka","Australia"),
       (1999,"Australia","Pakistan"), (2003,"Australia","India"),
       (2007,"Australia","Sri Lanka"), (2011,"India","Sri Lanka"),
       (2015,"Australia","New Zealand"), (2019,"England","New Zealand"),
       (2023,"Australia","India")]
T20 = [(2007,"India","Pakistan"), (2009,"Pakistan","Sri Lanka"),
       (2010,"England","Australia"), (2012,"West Indies","Sri Lanka"),
       (2014,"Sri Lanka","India"), (2016,"West Indies","England"),
       (2021,"Australia","New Zealand"), (2022,"England","Pakistan"),
       (2024,"India","South Africa")]
COUNTRIES = sorted({c for _, *countries in ODI + T20 for c in countries})
LETTERS = "ABCD"


def _config(cfg, game_type):
    return cfg.get("games", {}).get(game_type, {})


def _choices(names, correct):
    options = list(names)
    random.shuffle(options)
    return [{"letter": LETTERS[i], "name": n} for i,n in enumerate(options)], LETTERS[options.index(correct)]


def _payload(cfg, game_type, question, answer, difficulty=None):
    gcfg = _config(cfg, game_type)
    return dict(game_type=game_type, question=question, answer=answer,
                duration=max(10, min(120, int(gcfg.get("duration", 30)))),
                reward=max(0, int(gcfg.get("reward", 25))),
                max_attempts=1, difficulty=difficulty)


def stat_duel(session, cfg, difficulty=None):
    """Compare aggregate /gstats counters across editions of named cricketers.
    A snapshot freezes both numbers; ties/zero-sample pairs never appear."""
    from sqlalchemy import func
    from models import Player, PlayerGameStats
    from services.player_service import not_career
    metrics = [("runs", "career runs", "bat_inns"),
               ("sixes", "career sixes", "bat_inns"),
               ("wickets_taken", "career wickets", "bowl_inns")]
    random.shuffle(metrics)
    difficulty = difficulty if difficulty in ("easy","medium","hard") else "medium"
    for metric, label, innings in metrics:
        row_value = func.sum(getattr(PlayerGameStats, metric))
        row_innings = func.sum(getattr(PlayerGameStats, innings))
        q = session.query(Player.name, Player.country, row_value, row_innings).join(
            PlayerGameStats, PlayerGameStats.player_id == Player.id)
        raw = not_career(q).group_by(Player.name, Player.country).order_by(
            Player.name, Player.country).all()
        # Merge spelling/punctuation variants only for the same country.
        # Apply eligibility after the merge; a small alias can carry many runs.
        combined = {}
        for name, country, value, count in raw:
            if not name or not country:
                continue
            identity = (key(name), key(country))
            if not all(identity):
                continue
            total = combined.setdefault(identity, [name, country, 0, 0])
            total[2] += int(value or 0)
            total[3] += int(count or 0)
        pool = sorted((row for row in combined.values() if row[2] > 0 and row[3] >= 5),
                      key=lambda row: row[2])
        # Bounded scan: sample near or distant ranks without storing O(n²) pairs.
        pairs = []
        for i,a in enumerate(pool):
            indices = range(i+1, len(pool))
            for j in random.sample(indices, min(len(indices), 24)):
                b = pool[j]
                if key(a[0]) == key(b[0]) or a[2] == b[2]:
                    continue
                gap = (b[2] - a[2]) / b[2]
                if (difficulty == "hard" and gap <= .15 or
                    difficulty == "medium" and .15 < gap <= .40 or
                    difficulty == "easy" and gap > .40):
                    pairs.append((a,b))
        if not pairs:
            continue
        a,b = random.choice(pairs)
        names = [f"{r[0]} ({r[1]})" for r in (a,b)]
        opts, letter = _choices(names, names[1])
        reveal = f"{b[0]} — {b[2]:,}; {a[0]} — {a[2]:,} ({label})"
        return _payload(cfg, "statduel",
                        dict(prompt=f"Who has more {label} in CMU?",
                             options=opts, scope="CMU /gstats • all recorded modes, versions combined"),
                        dict(letter=letter, name=reveal, accept=[letter, b[0], names[1]]),
                        difficulty)
    return None


def career_journey(session, cfg, difficulty=None):
    """Find a unique franchise-season history from a single CMU league series.
    Only recorded match appearances, never auction ownership or assumed squads."""
    from models import LeagueSeries, LeagueSeason
    from services import league_season_service as LS
    # Prefer the largest series but bound work and never combine competitions.
    series = session.query(LeagueSeries).order_by(LeagueSeries.id.desc()).limit(12).all()
    random.shuffle(series)
    for league in series:
        seasons = (session.query(LeagueSeason).filter_by(series_id=league.id)
                   .order_by(LeagueSeason.season_no.desc()).limit(12).all())
        if len(seasons) < 2:
            continue
        paths, names = defaultdict(lambda: defaultdict(set)), {}
        for season in reversed(seasons):
            for row in LS.season_rows(session, season):
                if not row.name or not (row.team_name or "").strip() or not row.matches:
                    continue
                identity = key(row.name)
                names.setdefault(identity, row.name)
                paths[identity][season.season_no].add(row.team_name.strip())
        signatures = {ident: tuple((s, tuple(sorted(teams, key=str.casefold)))
                                  for s,teams in sorted(path.items()))
                      for ident,path in paths.items()}
        count = Counter(signatures.values())
        candidates = [i for i,p in signatures.items() if len(p)>=2 and count[p]==1
                      and len({t for _,teams in p for t in teams})>=2]
        if len(names) < 4 or not candidates:
            continue
        ident = random.choice(candidates)
        decoys = random.sample([i for i in names if i != ident], 3)
        opts, letter = _choices([names[i] for i in [ident,*decoys]], names[ident])
        journey = [{"season": s, "team": " / ".join(teams)} for s,teams in signatures[ident]]
        return _payload(cfg, "journey",
                        dict(prompt="Which cricketer followed this recorded journey?",
                             scope=f"{league.name} • CMU recorded appearances",
                             journey=journey, options=opts),
                        dict(letter=letter, name=names[ident], accept=[letter,*name_variants(names[ident])]))
    return None


def knowledge_questions():
    """Generate an original bank of stable, dated ICC questions with sources."""
    questions = []
    for fmt, records in (("ODI", ODI), ("T20", T20)):
        for year,winner,runner in records:
            for role, correct in (("won",winner),("finished runner-up at",runner)):
                opts, letter = _choices([correct,*random.sample([c for c in COUNTRIES if c != correct],3)],correct)
                questions.append(dict(prompt=f"Which team {role} the {year} men's {fmt} World Cup?",
                                      options=opts, letter=letter, answer=correct,
                                      topic=f"{fmt} World Cup {year}"))
    return questions


def knowledge_cup(session, cfg, difficulty=None):
    gcfg = _config(cfg, "knowledgecup")
    bank = knowledge_questions()
    # Do not ask winner and runner-up from the same edition in the same cup.
    chosen=[]
    random.shuffle(bank)
    for q in bank:
        if q["topic"] not in {x["topic"] for x in chosen}:
            chosen.append(q)
        if len(chosen) == CUP_ROUNDS:
            break
    payload = _payload(cfg, "knowledgecup",
        dict(stage="lobby", round=0, total=CUP_ROUNDS, score=[0,0], teams=[0,0]),
        dict(rounds=chosen, round_seconds=max(10,min(90,int(gcfg.get("duration",20))))))
    payload["duration"] = CUP_LOBBY
    return payload


def generate(session, game_type, cfg, difficulty=None):
    return {"statduel":stat_duel, "journey":career_journey,
            "knowledgecup":knowledge_cup}[game_type](session,cfg,difficulty)


def _read(value):
    return json.loads(value or "{}")


def _parts(session, game):
    from models import CommunityGameParticipant
    return session.query(CommunityGameParticipant).filter_by(game_id=game.id).all()


def cup_action(session, game, user, action, round_no, now):
    """Caller holds game row lock. Return a private acknowledgement.
    Each member gets a single sealed choice per question."""
    from services import community_game_service as G
    q = _read(game.question_json)
    if game.status != "active" or now >= game.deadline:
        return "This window has closed."
    parts = _parts(session, game)
    part = next((p for p in parts if p.user_id == user.id),None)
    if action == "join":
        if q["stage"] != "lobby":
            return "Registration has closed."
        if part:
            return f"Already registered: Team {'Blue' if _read(part.data_json)['team']==0 else 'Gold'}."
        if len(parts) >= CUP_CAP:
            return "The cup is full."
        team = 0 if q["teams"][0] <= q["teams"][1] else 1
        part=G.get_or_create_participant(session,game,user.id,user.telegram_id,now)
        part.data_json=json.dumps(dict(team=team,votes={},correct=0))
        q["teams"][team]+=1
        game.question_json=json.dumps(q)
        return f"Joined Team {'Blue' if team==0 else 'Gold'}."
    if q["stage"] != "question" or q["round"] != round_no or not part:
        return "Join the lobby first, or use the current question."
    if action not in LETTERS or len(action)!=1:
        return "Invalid choice."
    data=_read(part.data_json)
    r=str(round_no)
    if r in data["votes"]:
        return "Your answer is already locked."
    data["votes"][r]=action
    part.data_json=json.dumps(data)
    part.attempts+=1
    return "Answer locked. Results appear when time expires."


def advance_cup(session, game, now):
    """Advance the locked, due game exactly once. Durable stage + sealed votes.
    One point per team if anyone on that team answered correctly; each member
    on the winning team must personally answer at least one question correctly
    to earn a capped, idempotent CXP award."""
    from services import community_game_service as G
    q,private=_read(game.question_json),_read(game.answer_json)
    parts=_parts(session, game)
    if game.status!="active" or now<game.deadline:
        return None
    if q["stage"]=="lobby" and min(q["teams"])==0:
        G.cancel_game(session,game,now)
        return dict(done=True, text="Knowledge Cup cancelled: both teams need a player.")
    last=""
    if q["stage"]=="question":
        answered=private["rounds"][q["round"]-1]
        point=[0,0]
        for p in parts:
            d=_read(p.data_json)
            if d["votes"].get(str(q["round"]))==answered["letter"]:
                d["correct"]+=1
                p.data_json=json.dumps(d)
                point[d["team"]]=1
        q["score"]=[a+b for a,b in zip(q["score"],point)]
        last=f"Round {q['round']}: {answered['answer']} • Blue +{point[0]} | Gold +{point[1]}"
    if q["round"]>=len(private["rounds"]):
        game.status="closed"; game.closed_at=now; game.revealed=True
        q["stage"]="finished"
        winner = None if q["score"][0]==q["score"][1] else int(q["score"][1]>q["score"][0])
        for p in parts:
            d=_read(p.data_json)
            won=winner is not None and d["team"]==winner and d["correct"]>0
            p.is_winner=won
            if won:
                G.record_win(session,game,p.user_id,p.telegram_id,None,now=now,
                             event_key=f"cup_win:{game.id}:{p.user_id}")
            else:
                G._bump_stat(session,p.user_id,game.game_type,won=False,now=now)
        q["winner"]="Draw" if winner is None else ["Blue","Gold"][winner]
        mvp=max(((_read(p.data_json)["correct"],p.telegram_id) for p in parts),default=(0,0))
        q["top_correct"]=mvp[0]
        game.question_json=json.dumps(q)
        G.mark_inactive(game.chat_id)
        return dict(done=True, text=last, question=q)
    q["stage"]="question"; q["round"]+=1
    current=private["rounds"][q["round"]-1]
    q.update(prompt=current["prompt"],options=current["options"],previous=last)
    game.question_json=json.dumps(q)
    game.started_at=game.started_at or now
    game.deadline=now+timedelta(seconds=private["round_seconds"])
    return dict(done=False, question=q, delay=private["round_seconds"])
