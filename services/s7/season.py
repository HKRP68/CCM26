"""Tournament milestones: 500 runs, 20 wickets, the season's 300th six.

Worked out from the official per-match figures, so nothing is stored. A total is
compared before and after one match, counting only matches finished before it, so
a late or repeated check gives the same answer.
"""

from dataclasses import dataclass, field
import html
import json
import logging

from services.s7 import brand, link, milestone

logger = logging.getLogger(__name__)
#: figure -> (word on the card, where it is announced, words for the leaderboard)
FIGURES = {
    "bat_runs": ("RUNS", (250, 500, 750, 1000, 1250, 1500), "MOST RUNS"),
    "bowl_wickets": ("WICKETS", (10, 20, 30, 40, 50), "MOST WICKETS"),
    "bat_sixes": ("SIXES", (25, 50, 75, 100), "MOST SIXES"),
}
SEASON_SIXES, SEASON_RUNS = 100, 5000
MOST = 4            # cards after one match


@dataclass
class Reached:
    number: int
    unit: str
    name: str
    team: str = ""
    player_id: int = None
    tag: str = ""
    tiles: list = field(default_factory=list)
    note: str = ""
    weight: float = 0


def ordinal(n):
    return f"{n}{'TH' if 10 <= n % 100 <= 20 else {1: 'ST', 2: 'ND', 3: 'RD'}.get(n % 10, 'TH')}"


def crossed(before, after, marks):
    """The highest mark passed going from ``before`` to ``after``, or None."""
    return max((m for m in marks if before < m <= after), default=None)


def _overs(balls):
    return f"{balls // 6}.{balls % 6}" if balls % 6 else str(balls // 6)


def _tiles(figure, total):
    get = lambda key: int(total.get(key) or 0)
    innings, outs = get("bat_innings"), get("bat_outs")
    if figure == "bowl_wickets":
        balls, runs, wickets = get("bowl_balls"), get("bowl_runs"), get("bowl_wickets")
        best = f"{get('best_bowl_wickets')}/{get('best_bowl_runs')}" if get("best_bowl_runs") >= 0 else ""
        return [("OVERS", _overs(balls)), ("AVERAGE", f"{runs / wickets:.1f}" if wickets else ""),
                ("ECONOMY", f"{runs * 6 / balls:.2f}" if balls else ""), ("BEST", best)]
    rate = f"{get('bat_runs') * 100 / get('bat_balls'):.0f}" if get("bat_balls") else ""
    if figure == "bat_sixes":
        return [("INNINGS", innings), ("RUNS", f"{get('bat_runs'):,}"), ("FOURS", get("bat_fours")), ("STRIKE RATE", rate)]
    best = f"{get('highest_score')}{'*' if total.get('highest_score_not_out') else ''}"
    return [("INNINGS", innings), ("AVERAGE", f"{get('bat_runs') / outs:.1f}" if outs else "–"), ("STRIKE RATE", rate), ("BEST", best)]


def reached(session, match_id):
    """``(tournament, [Reached, ...])`` for one finished match, biggest first."""
    from models import Tournament, TournamentMatch, TournamentPlayerContribution as Entry
    from services.tournament_player_incremental import merge_contribution
    fixture = session.query(TournamentMatch).filter_by(match_id=match_id, status="completed").first()
    tour = session.get(Tournament, fixture.tournament_id) if fixture else None
    if not link.enabled(tour):
        return tour, []
    when = lambda m: (m.completed_at is not None, m.completed_at, m.id)
    done = [m for m in session.query(TournamentMatch).filter_by(tournament_id=tour.id, status="completed")
            if m.id == fixture.id or when(m) < when(fixture)]
    earlier = {m.id for m in done} - {fixture.id}
    # Every player's total before this match, and what this match added.
    before, added = {}, {}
    for row in (session.query(Entry.fixture_id, Entry.identity_key, Entry.aggregate_json)
                .filter(Entry.tournament_id == tour.id).order_by(Entry.fixture_id)):
        if row.fixture_id == fixture.id:
            added[row.identity_key] = json.loads(row.aggregate_json)
        elif row.fixture_id in earlier:
            before[row.identity_key] = merge_contribution(before.get(row.identity_key), json.loads(row.aggregate_json))
    if not added:
        return tour, []
    held = {key: {f: int(total.get(f) or 0) for f in FIGURES} for key, total in before.items()}
    after = {key: merge_contribution(before.get(key), new) for key, new in added.items()}
    found = []
    for key, total in after.items():
        for figure, (unit, marks, board) in FIGURES.items():
            had, has = held.get(key, {}).get(figure, 0), int(total.get(figure) or 0)
            mark = crossed(had, has, marks)
            if not mark:
                continue
            already = sum(other[figure] >= mark for k, other in held.items() if k != key)
            others = [int(after[k].get(figure) or 0) if k in after else other[figure] for k, other in held.items() if k != key]
            others += [int(t.get(figure) or 0) for k, t in after.items() if k != key and k not in held]
            found.append(Reached(
                mark, unit, brand.latin(total.get("name"), "Player"), total.get("team_name") or "", total.get("player_id"),
                "FIRST THIS SEASON" if not already else f"{ordinal(already + 1)} THIS SEASON", _tiles(figure, total),
                f"{board}: {ordinal(1 + sum(o > has for o in others))}", mark / marks[-1] + (1 if not already else 0)))
    found += _whole(session, tour, done, fixture, held, added, before)
    return tour, sorted(found, key=lambda r: -r.weight)[:MOST]


def _whole(session, tour, done, fixture, held, added, before):
    """The season's own totals: sixes and runs by everybody."""
    sixes = sum(row["bat_sixes"] for row in held.values())
    new = sum(int(row.get("bat_sixes") or 0) for row in added.values())
    runs = lambda m: int(m.inn1_runs or 0) + int(m.inn2_runs or 0)
    scored = sum(runs(m) for m in done)
    tiles = [("MATCHES", len(done)), ("RUNS", f"{scored:,}"), ("SIXES", f"{sixes + new:,}"), ("SIXES A MATCH", f"{(sixes + new) / len(done):.1f}")]
    name, out = brand.latin(tour.name, "CMU Season 7"), []
    for unit, had, has, step in (("SIXES", sixes, sixes + new, SEASON_SIXES), ("RUNS", scored - runs(fixture), scored, SEASON_RUNS)):
        mark = has // step * step
        if had < mark:
            out.append(Reached(mark, unit, name, tag="BY EVERY TEAM", tiles=tiles, note="THE WHOLE SEASON", weight=1.6))
    return out


def picture(session, tour, item):
    """One milestone's card as JPEG bytes."""
    who = link.side(session, item.team, tournament_id=tour.id) if item.team else None
    face = link.portrait(session, player_id=item.player_id, name=item.name, who=who, tournament_id=tour.id) if who else None
    parts = [brand.latin(tour.name), item.note]
    return brand.jpeg(milestone.draw_season(dict(
        who=who, face=face, number=f"{item.number:,}", unit=item.unit, name=item.name.upper(), tag=item.tag, tiles=item.tiles,
        foot="  ·  ".join(filter(None, parts)).upper())))


def caption(tour, item):
    safe = lambda text: html.escape(str(text))
    if not item.team:
        return f"❄️ <b>{item.number:,} {item.unit.lower()}</b> in {safe(tour.name)}, by every team together."
    return (f"❄️ <b>{safe(item.name)}</b> ({safe(item.team)}) reaches <b>{item.number:,} {item.unit.lower()}</b> "
            f"in {safe(tour.name)}. {item.tag.capitalize()}.")


def _cards(match_id):
    """``(tournament id, key, [(picture, caption)])``, or None when there is nothing for the main bot to post."""
    from database import get_session
    from services.tg_storage_service import local_assets_only
    session = get_session()
    try:
        from models import TournamentMatch
        from services.stats_hub.after_match import handled, mark_of
        fixture = session.query(TournamentMatch).filter_by(match_id=match_id, status="completed").first()
        if fixture is None or handled(session, fixture.tournament_id):      # Stats HQ posts them
            return None
        tour, items = reached(session, match_id)
        if not items:
            return None
        with local_assets_only():
            return tour.id, f"hq:milestones:{mark_of(fixture)}", [(picture(session, tour, item), caption(tour, item)) for item in items]
    finally:
        session.close()


async def announce(bot, chat_id, match_id):
    """Post the tournament milestones a finished match brought up."""
    import asyncio
    from io import BytesIO
    from services.scorecard_delivery import send_photo_with_retry
    from services.stats_hub.after_match import from_main_bot
    made = await asyncio.to_thread(_cards, match_id)
    if not made:
        return

    async def send():
        return [sent for data, words in made[2]
                if (sent := await send_photo_with_retry(bot, chat_id, lambda data=data: BytesIO(data), caption=words))]
    await from_main_bot(made[0], made[1], chat_id, send)
