"""The playoff bracket that fills in, and the champions card, for a Season 7 tournament."""

import asyncio
import html
import io
import logging

from services.s7 import brand as B, flat as F, link

logger = logging.getLogger(__name__)
MOST_ROUNDS, MOST_IN_ROUND = 4, 8       # a larger bracket keeps the plain picture
CARD, HEAD, W = 186, 262, F.W          # a match with its label; the space above the bracket


# ── The bracket ──────────────────────────────────────────────────────

def _line(image, points, lit, loser=False):
    """One way through the bracket: white once somebody has gone along it."""
    fill, thick = ((60, 84, 140), 2) if loser else (B.WHITE, 6) if lit else ((36, 78, 160), 5)
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        (x0, x1), (y0, y1) = sorted((x0, x1)), sorted((y0, y1))
        half = thick / 2
        B.shape(image, [(x0 - half, y0 - half), (x1 + half, y0 - half), (x1 + half, y1 + half), (x0 - half, y1 + half)], fill)


def _match(image, x, y, wide, m):
    """One match: its name, then both sides on plates, the winner on white. ``y`` is the top of the label."""
    B.lean(image, x + 18, y + 30, m["label"], "name", 34, B.STRIP, width=wide - 24)
    for slot, (who, words, score, won) in enumerate(m["sides"]):
        top, slip = y + 40 + 73 * slot, 14
        B.bar(image, x, top, x + wide - slip, top + 67, B.FROST if won else F.PLATE, slip=slip)
        if who is None:
            B.bar(image, x, top, x + 10, top + 67, (60, 84, 140), slip=slip)
            B.write(image, x + 32, top + 45, words, "text", 34, B.SOFT, width=wide - 60)
            continue
        ink = B.NAVY if won else (122, 146, 190) if m["done"] else B.WHITE
        B.bar(image, x, top, x + 10, top + 67, B.bright(who.colour, 90), slip=slip)
        name, size = (x + 108, 42) if wide > 320 else (x + 80, 35)     # four rounds leave less room
        B.crest(image, who, (int(x + 22), top + 4, int(name - 8), top + 63))
        used = B.lean(image, x + wide - 24, top + 49, score, "figure", size, ink, anchor="r") if score else 0
        B.lean(image, name, top + 50, who.code, "figure", size + 2, ink, width=x + wide - 24 - used - 12 - name, floor=.45)


def draw(view):
    rounds, lines, champion = view["rounds"], view["lines"], view["champion"]
    n, tallest = len(rounds), max(map(len, rounds))
    gap, step = (64, CARD + 44) if n < 4 else (40, CARD + 30)
    side = F.EDGE - 4
    wide = min(380, (W - 2 * side - gap * (n - 1)) / n)
    left = (W - wide * n - gap * (n - 1)) / 2
    room = max(tallest * step, 790 if champion else 640)
    height = HEAD + room + 40
    image = F.ground(height)
    # The heading, on ice cut at the mark's angle.
    B.shape(image, [(0, 0), (840, 0), (800, 170), (0, 170)], B.coat(champion, 840, 170, 31) if champion else B.ice(840, 170, (B.SKY, B.BLUE, (0, 66, 170), (4, 30, 110)), cell=120, seed=11))
    B.bar(image, 800, 0, 810, 170, B.WHITE, slip=40)
    ink = B.on(champion.colour) if champion else B.WHITE
    B.lean(image, 44, 98, "PLAYOFFS", "figure", 96, ink)
    B.lean(image, 32, 148, view["title"], "name", 44, ink, width=700)
    B.mark(image, W - 60, 18, 134, anchor="r")
    at = {}
    for c, column in enumerate(rounds):
        x, tall = left + c * (wide + gap), room / len(column)
        for i, m in enumerate(column):
            middle = HEAD + tall * (i + .5) - 20
            if c == n - 1 and len(column) == 1:
                # The final hangs under the cup and, once won, above its winner.
                middle = HEAD + (room * .5 if champion else room * .58)
            at[m["id"]] = (x, middle - CARD / 2, c)
    lane = HEAD - 40
    for source, target, slot, lit, loser in sorted(lines, key=lambda each: not each[4]):
        if source not in at or target not in at:
            continue
        (sx, sy, sc), (tx, ty, tc) = at[source], at[target]
        x1, y1, y2 = sx + wide, sy + 40 + 70, ty + 40 + 33 + 73 * slot
        low = sy + CARD / 2 > HEAD + room / 2
        half = x1 + gap / 2 + (-8 if loser or low and 0 < sc < n - 2 else 6)
        if tc - sc > 1:             # over the round it skips
            far = tx - gap / 2
            over = HEAD + room + 8 if low else lane
            _line(image, [(x1, y1), (half, y1), (half, over), (far, over), (far, y2), (tx, y2)], lit, loser)
        else:
            _line(image, [(x1, y1), (half, y1), (half, y2), (tx, y2)], lit, loser)
    for column in rounds:
        for m in column:
            _match(image, *at[m["id"]][:2], wide, m)
    last = rounds[-1]
    if len(last) == 1 and last[0]["final"]:
        x, y, _ = at[last[0]["id"]]
        middle = x + wide / 2
        F.cup(image, middle, max(y - 244, 184), 236)
        if champion:
            top = y + CARD + 26
            B.bar(image, x, top, x + wide - 34, top + 232, B.coat(champion, int(wide), 232, 21), slip=34)
            B.crest(image, champion, (int(x + 40), int(top + 12), int(x + wide - 40), int(top + 220)))
            B.strip(image, x - 13, top + 232, x + wide - 47, top + 296, "CHAMPIONS", size=52)
    return image


def view_of(session, tour):
    """The drawn values, or None when there is no bracket or it is too large."""
    from models import TournamentTeam
    from services import double_chance
    from services.bracket_image import STAGE_LABEL, knockout_fixtures
    fixtures = knockout_fixtures(session, tour.id)
    columns = {}
    for fx in fixtures:
        columns.setdefault(int(fx.round_no or 1), []).append(fx)
    if not columns or len(columns) > MOST_ROUNDS or max(map(len, columns.values())) > MOST_IN_ROUND:
        return None
    teams = {t.id: link.side(session, t.name, tournament_team_id=t.id, tournament_id=tour.id)
             for t in session.query(TournamentTeam).filter_by(tournament_id=tour.id)}
    by_id, rounds, lines, waiting = {fx.id: fx for fx in fixtures}, [], [], {}
    for number in sorted(columns):
        column = []
        for fx in double_chance.drawn(columns[number]):
            done, sides = fx.status == "completed", []
            for team, label, runs, wickets in ((fx.team1_id, fx.slot1_label, fx.inn1_runs, fx.inn1_wickets), (fx.team2_id, fx.slot2_label, fx.inn2_runs, fx.inn2_wickets)):
                sides.append((teams.get(team), B.latin(label, "To be decided"), f"{runs}/{wickets}" if done and runs is not None else "",
                              bool(done and team and fx.winner_team_id == team)))
            label = STAGE_LABEL.get(fx.stage, str(fx.stage or "").replace("_", " ").title())
            column.append({"id": fx.id, "label": label.upper() + (f"  ·  M{fx.match_no}" if fx.match_no else ""), "sides": sides, "done": done, "final": fx.stage == "final"})
        rounds.append(column)
    for fx in fixtures:
        loser = (fx.team2_id if fx.winner_team_id == fx.team1_id else fx.team1_id) if fx.winner_team_id else None
        for target, team, lost in ((fx.feeds_winner_to_id, fx.winner_team_id, False), (fx.feeds_loser_to_id, loser, True)):
            if target not in by_id:
                continue
            own = double_chance.slot_of(by_id[target].stage, fx.stage, not lost)
            slots = (by_id[target].team1_id, by_id[target].team2_id)
            if own:
                slot = own - 1
            elif team and team in slots:
                slot = slots.index(team)
            else:                   # still open: the next place nobody holds
                free = [i for i, held in enumerate(slots) if held is None] or [0, 1]
                slot = free[waiting.get(target, 0) % len(free)]
                waiting[target] = waiting.get(target, 0) + 1
            lines.append((fx.id, target, slot, bool(team), lost))
    final = next((fx for fx in reversed(fixtures) if fx.stage == "final"), None)
    champion = teams.get(final.winner_team_id) if final is not None and final.status == "completed" else None
    return {"rounds": rounds, "lines": lines, "champion": champion, "title": B.latin(tour.name, "CMU Season 7").upper()}


def bracket(session, tour):
    """JPEG bytes, or None when the plain picture should be used."""
    if not link.enabled(tour):
        return None
    try:
        view = view_of(session, tour)
        return B.jpeg(draw(view)) if view else None
    except Exception:
        logger.exception("S7 bracket failed for tournament %s", tour.id)
        return None


# ── The champions ────────────────────────────────────────────────────

def _tile(image, x0, x1, y, title, name, value):
    """What the champions did, on a leaning plate."""
    slip = 34
    B.bar(image, x0, y, x1 - slip, y + 160, F.PLATE, slip=slip)
    B.bar(image, x0, y, x0 + 12, y + 160, B.STRIP, slip=slip)
    middle, room = (x0 + x1) / 2 + 6, x1 - x0 - 84
    B.lean(image, middle + 10, y + 44, title, "name", 36, B.STRIP, anchor="m", width=room)
    B.lean(image, middle, y + 102, value, "figure", 60, B.WHITE, anchor="m", width=room)
    B.lean(image, middle - 8, y + 144, name, "name", 36, B.SOFT, anchor="m", width=room)


def draw_champions(view):
    who = view["who"]
    stage, slip = 620, 150
    image = F.ground(stage + 170 + 12 + 160 + 12 + 96 + F.TURN)
    # Their own ice on the left, the cup on the right.
    B.shape(image, [(0, 0), (870, 0), (870 - slip, stage), (0, stage)], B.coat(who, 870, stage, 31))
    B.bar(image, 870 - slip, 0, 884 - slip, stage, B.WHITE, slip=slip)
    B.crest(image, who, (40, 30, 740, stage - 40))
    B.mark(image, W - 28, 18, 112, anchor="r")
    F.cup(image, 1036, 146, 452)
    # The word, across both.
    y = stage
    B.shape(image, [(0, y), (W, y), (W, y + 170), (0, y + 170)], B.NAVY)
    B.shape(image, [(0, y + 6), (W, y - 26), (W, y + 2)], B.PINK)
    town, name = who.lines
    B.lean(image, 40, y + 142, "CHAMPIONS", "figure", 150, B.WHITE, width=650, texture=B.ice(700, 200, F.WHITE_ICE, cell=80, seed=4))
    if town:
        B.lean(image, W - 26, y + 68, town, "name", 46, B.STRIP, anchor="r", width=500)
    B.lean(image, W - 40, y + 138, name, "figure", 80, B.WHITE, anchor="r", width=500, floor=.4)
    y += 170 + 12
    tiles = view["tiles"]
    wide = (W - 24) / len(tiles)
    for i, tile in enumerate(tiles):
        _tile(image, 12 + i * wide, 12 + (i + 1) * wide + 16, y, *tile)
    y += 160 + 12
    a, b = view["final"]
    B.shape(image, [(0, y), (W, y), (W, y + 96), (0, y + 96)], B.ice(W, 96, (B.PALE, B.WHITE, B.FROST, B.PALE), cell=130, seed=12))
    B.row(image, W / 2, y + 66, [("THE FINAL ", "name", 42, B.BLUE), (a[0], "figure", 46, B.NAVY), (a[1], "figure", 60, B.NAVY), (" V ", "name", 42, B.BLUE),
                                 (b[0], "figure", 46, B.NAVY), (b[1], "figure", 60, B.NAVY)], gap=14, anchor="m", slant=True)
    F.banner(image, y + 96, view["result"], who, marks=False)
    return image


def finals(session, tournament_id):
    """Its completed finals, oldest first."""
    from models import TournamentMatch as F
    return session.query(F).filter_by(tournament_id=tournament_id, stage="final", status="completed").order_by(F.match_no, F.id).all()


def champions_view(session, tour):
    """The drawn values, or None while the title is still open."""
    from models import TournamentMatch, TournamentPlayerStats as P
    from services.tournament_service import tournament_champion
    team = tournament_champion(session, tour.id)
    if team is None:
        return None
    final = [fx for fx in finals(session, tour.id) if fx.winner_team_id == team.id][-1]
    played = session.query(TournamentMatch).filter(TournamentMatch.tournament_id == tour.id, TournamentMatch.status == "completed",
                                                   (TournamentMatch.team1_id == team.id) | (TournamentMatch.team2_id == team.id)).all()
    won, lost = (sum(m.winner_team_id == team.id for m in played), sum(bool(m.winner_team_id) and m.winner_team_id != team.id for m in played))
    tiles = [("THIS SEASON", f"{len(played)} played", f"{won} WON, {lost} LOST")]
    for title, figure, unit in (("MOST RUNS", P.bat_runs, "RUNS"), ("MOST WICKETS", P.bowl_wickets, "WICKETS")):
        best = session.query(P).filter(P.tournament_id == tour.id, P.team_name == team.name, figure > 0).order_by(figure.desc(), P.name).first()
        if best:
            tiles.append((title, B.latin(best.name, "Player"), f"{getattr(best, figure.key)} {unit}"))
    from models import TournamentTeam
    sides = []
    for tid, runs, wickets in ((final.team1_id, final.inn1_runs, final.inn1_wickets), (final.team2_id, final.inn2_runs, final.inn2_wickets)):
        row = session.get(TournamentTeam, tid) if tid else None
        side = link.side(session, row.name, tournament_team_id=row.id, tournament_id=tour.id) if row else B.side("Team")
        sides.append((side.code, f"{runs}/{wickets}" if runs is not None else ""))
    result = B.latin(final.result_text) or f"{B.latin(team.name)} won the final"
    return {"who": link.side(session, team.name, tournament_team_id=team.id, tournament_id=tour.id), "tiles": tiles, "final": sides,
            "result": result.upper(), "team": team.name, "tournament": tour.name, "match_id": final.match_id, "fixture_id": final.id}


def champions(session, tour):
    """``(JPEG bytes, caption)``, or None."""
    if not link.enabled(tour):
        return None
    view = champions_view(session, tour)
    if view is None:
        return None
    from services.tg_storage_service import local_assets_only
    with local_assets_only():
        return B.jpeg(draw_champions(view)), f"🏆 <b>{html.escape(view['team'])}</b> are the champions of <b>{html.escape(view['tournament'])}</b>!"


def _after(match_id):
    from database import get_session
    from models import Tournament, TournamentMatch
    session = get_session()
    try:
        fixture = session.query(TournamentMatch).filter_by(match_id=match_id, status="completed", stage="final").first()
        tour = session.get(Tournament, fixture.tournament_id) if fixture is not None else None
        from services.stats_hub.after_match import handled, mark_of
        made = champions(session, tour) if tour is not None and not handled(session, tour.id) else None
        return (tour.id, f"hq:champions:{mark_of(fixture)}", *made) if made else None
    finally:
        session.close()


async def announce(bot, chat_id, match_id):
    """The champions card, right after the final that decided the title."""
    from services.scorecard_delivery import send_photo_with_retry
    made = await asyncio.to_thread(_after, match_id)
    if made:
        from services.stats_hub.after_match import from_main_bot
        tid, key, data, words = made
        await from_main_bot(tid, key, chat_id, lambda: send_photo_with_retry(bot, chat_id, lambda: io.BytesIO(data), caption=words))
