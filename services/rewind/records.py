"""Public records and private progress, derived from committed results only."""
from collections import Counter
import json

from sqlalchemy import case, func, select

from models_rewind import RewindEntry as Entry, RewindGame as Game
from services.rewind import game as G, store


def calendar(db, tg):
    return {day: (outcome or "Playing") for day, outcome in db.execute(
        select(Entry.day, Entry.outcome).where(Entry.tg == tg))}


def leaderboard(db, day):
    if day not in G.DAYS:
        raise G.RuleError("Choose a day from 1 to 10.")
    return db.execute(select(Entry.name, Entry.metric, Entry.runs, Entry.outcome)
                      .where(Entry.day == day, Entry.outcome.isnot(None), Entry.metric.isnot(None))
                      .order_by(Entry.metric.desc(), Entry.runs.desc(), Entry.wickets,
                                Entry.tg).limit(10)).all()


def hall(db, page=0):
    """Page all finishers, even those who only completed one chapter."""
    if not 0 <= page <= 1_000_000:
        raise G.RuleError("Choose a valid Hall page.")
    total = func.count(Entry.day)
    wins = func.sum(case((Entry.outcome == "Won", 1), else_=0))
    latest = (select(Entry.tg.label("tg"), total.label("days"), wins.label("wins"),
                     func.max(Entry.day).label("last"))
              .where(Entry.outcome.isnot(None)).group_by(Entry.tg).subquery())
    return db.execute(select(Entry.name, latest.c.days, latest.c.wins)
                      .join(latest, (Entry.tg == latest.c.tg) & (Entry.day == latest.c.last))
                      .order_by(latest.c.days.desc(), latest.c.wins.desc(), Entry.tg)
                      .offset(page * 10).limit(11)).all()


def community(db):
    # A two-player game lights the tree once, even though both earn a medal.
    row = db.execute(select(func.count(func.distinct(Entry.game_id)),
                            func.count(func.distinct(Entry.tg)), func.max(Entry.runs))
                     .where(Entry.outcome.isnot(None))).one()
    finals = db.scalar(select(func.count()).select_from(Entry)
                       .where(Entry.day == 10, Entry.outcome == "Won"))
    best = leaderboard(db, 1)
    return dict(lights=row[0], captains=row[1], highest=row[2] or 0, finals=finals,
                opening=(f"{best[0].name} · {best[0].metric}" if best else "—"))


def wrapped(db, tg, now):
    p = store.player(db, tg)
    rows = db.execute(select(Entry, Game.state_json).join(Game)
                      .where(Entry.tg == tg, Entry.outcome.isnot(None))
                      .order_by(Entry.day)).all()
    if not rows:
        raise G.RuleError("Complete your first chapter to unlock your Wrapped card.")
    batting = Counter()
    final = "Unplayed"
    opener = None
    won, last_ball, runs, sixes = 0, 0, 0, 0
    for entry, payload in rows:
        g = json.loads(payload)
        side = 0 if entry.day == 9 or g["players"][0]["tg"] == tg else 1
        for innings in g["innings"]:
            if innings["side"] == side:
                for b in innings["bat"]:
                    batting[b["name"]] += b["runs"]
        runs += entry.runs
        sixes += entry.sixes
        won += entry.outcome == "Won"
        last_ball += bool(entry.last_ball)
        if entry.day == 1:
            opener = entry.runs
        elif entry.day == 10:
            final = f"{entry.outcome} · {entry.runs}/{entry.wickets}"
    rival = store.rival(db, p["uid"], now)
    title = ("Last-ball hero" if last_ball else "Chase master" if final.startswith("Won")
             else "Six hitter" if sixes >= 10 else "Legacy captain" if len(rows) == 10
             else "Rewind captain")
    top = batting.most_common(1)[0] if batting else None
    return dict(name=p["name"], title=title, days=len(rows), wins=won, last_ball=last_ball,
                runs=runs, sixes=sixes, opening=opener, final=final,
                rival=rival["name"] if rival else "—",
                mvp=f"{top[0]} · {top[1]}" if top and top[1] else "—")
