"""The playoff bracket that fills in, and the champions card, for a Season 7 tournament."""

import asyncio
import html
import io
import logging

from PIL import ImageDraw

from services.s7 import brand as B, frozen as K, link, winter as I

logger = logging.getLogger(__name__)
MOST_ROUNDS, MOST_IN_ROUND = 4, 8       # a larger bracket keeps the plain picture
CARD, HEAD = 186, 262                   # a match with its label; the space above the bracket


# ── The bracket ──────────────────────────────────────────────────────

def _line(image, points, lit, loser=False):
    points = [(I.px(x), I.px(y)) for x, y in points]
    d = ImageDraw.Draw(image)
    if loser:
        d.line(points, fill=(74, 108, 176), width=I.px(2.5), joint="curve")
        return
    if lit:
        d.line(points, fill=(18, 92, 196), width=I.px(11), joint="curve")
    d.line(points, fill=(150, 236, 255) if lit else (64, 110, 190), width=I.px(4.5), joint="curve")


def _match(image, x, y, wide, m):
    """One match: its name, then both sides on glass. ``y`` is the top of the label."""
    I.lean(image, x + 8, y + 28, m["label"], "figure", 33, K.AQUA, width=wide - 10)
    top = y + 40
    I.glass(image, (x, top, x + wide, top + CARD - 40), rime=False, corner=16)
    I.shape(image, [(x + 14, top + 73), (x + wide - 14, top + 73), (x + wide - 14, top + 74.6), (x + 14, top + 74.6)], (150, 205, 250), 90)
    for slot, (who, words, score, won) in enumerate(m["sides"]):
        base = top + 53 + 73 * slot
        if who is None:
            I.flake(image, x + 40, base - 15, 14)
            I.write(image, x + 74, base - 2, words, "text", 34, K.LOW, width=wide - 92)
            continue
        lost = m["done"] and not won
        if won:
            I.shape(image, [(x + 9, base - 40), (x + 17, base - 40), (x + 13, base + 8), (x + 5, base + 8)], K.AQUA)
        B.crest(image, who, tuple(I.px(v) for v in (x + 18, base - 46, x + 82, base + 14)))
        used = I.write(image, x + wide - 16, base, score, "figure", 40, K.LOW if lost else B.WHITE, anchor="rs") if score else 0
        I.write(image, x + 94, base, who.code, "figure", 42, K.LOW if lost else B.WHITE, width=wide - 94 - used - 26)


def draw(view):
    rounds, lines, champion = view["rounds"], view["lines"], view["champion"]
    n, tallest = len(rounds), max(map(len, rounds))
    gap, step = (64, CARD + 44) if n < 4 else (40, CARD + 30)
    wide = min(380, (I.W - 2 * K.SIDE - gap * (n - 1)) / n)
    left = (I.W - wide * n - gap * (n - 1)) / 2
    room = max(tallest * step, 780 if champion else 640)
    height = min(I.H, HEAD + room + 60)
    image = I.ground(height)
    I.lean(image, 46, 104, "PLAYOFFS", "figure", 96, B.WHITE)
    I.lean(image, 34, 158, view["title"], "name", 46, K.AQUA, width=620)
    B.mark(image, I.px(I.W - 40), I.px(32), I.px(132), anchor="r")
    at = {}
    for c, column in enumerate(rounds):
        x, tall = left + c * (wide + gap), room / len(column)
        for i, m in enumerate(column):
            middle = HEAD + tall * (i + .5) - 20
            if c == n - 1 and len(column) == 1:
                # The final hangs under the cup and, once won, above its winner.
                middle = HEAD + (room * .5 if champion else room * .58)
            at[m["id"]] = (x, middle - CARD / 2, c)
    lane = HEAD - 26
    for source, target, slot, lit, loser in sorted(lines, key=lambda each: not each[4]):
        if source not in at or target not in at:
            continue
        (sx, sy, sc), (tx, ty, tc) = at[source], at[target]
        x1, y1, y2 = sx + wide, sy + 40 + 73, ty + 40 + 36 + 73 * slot
        half = x1 + gap / 2 + (-6 if loser else 6)
        if tc - sc > 1:             # over the round it skips
            far = tx - gap / 2
            _line(image, [(x1, y1), (half, y1), (half, lane), (far, lane), (far, y2), (tx, y2)], lit, loser)
        else:
            _line(image, [(x1, y1), (half, y1), (half, y2), (tx, y2)], lit, loser)
    for column in rounds:
        for m in column:
            _match(image, *at[m["id"]][:2], wide, m)
    last = rounds[-1]
    if len(last) == 1 and last[0]["final"]:
        x, y, _ = at[last[0]["id"]]
        middle = x + wide / 2
        I.thing(image, "trophy", middle, max(y - 262, 172 if n > 1 else 150), 262)
        if champion:
            I.stage(image, (middle - 130, y + CARD + 34, middle + 130, y + CARD + 244), champion)
            I.lean(image, middle, y + CARD + 296, "CHAMPIONS", "figure", 56, K.AQUA, anchor="m", width=wide)
    return image


def view_of(session, tour):
    """The drawn values, or None when there is no bracket or it is too large."""
    from models import TournamentTeam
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
        for fx in columns[number]:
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
            slots = (by_id[target].team1_id, by_id[target].team2_id)
            if team and team in slots:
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
    I.glass(image, (x0, y, x1, y + 168))
    middle, room = (x0 + x1) / 2, x1 - x0 - 36
    I.lean(image, middle, y + 46, title, "figure", 36, K.AQUA, anchor="m", width=room)
    I.lean(image, middle, y + 104, value, "figure", 62, B.WHITE, anchor="m", width=room)
    I.write(image, middle, y + 148, name, "text", 34, K.SHARP, anchor="ms", width=room)


def draw_champions(view):
    who = view["who"]
    image = I.ground(1500)
    B.mark(image, I.px(K.MIDDLE), I.px(24), I.px(104), anchor="m")
    I.thing(image, "champions", K.MIDDLE, 108, 245)
    I.stage(image, (56, 372, 770, 872), who)
    I.thing(image, "trophy", 1016, 336, 566)
    town, name = who.lines
    if town:
        I.lean(image, K.MIDDLE + 10, 938, town, "name", 56, K.AQUA, anchor="m", width=1100)
    I.lean(image, K.MIDDLE, 1034, name, "figure", 116, B.WHITE, anchor="m", width=1160)
    y = 1070
    tiles, wide = view["tiles"], (I.W - 2 * K.SIDE - K.GAP * (len(view["tiles"]) - 1)) / len(view["tiles"])
    for i, tile in enumerate(tiles):
        x = K.SIDE + i * (wide + K.GAP)
        _tile(image, x, x + wide, y, *tile)
    y += 168 + K.GAP
    a, b = view["final"]
    I.glass(image, (K.SIDE, y, K.RIGHT, y + 96))
    I.row(image, K.MIDDLE, y + 67, [("THE FINAL", "figure", 38, K.AQUA), (a[0], "name", 46, K.SHARP), (a[1], "figure", 60, B.WHITE), ("V", "name", 40, K.LOW),
                                    (b[0], "name", 46, K.SHARP), (b[1], "figure", 60, B.WHITE)], gap=20, anchor="m")
    y += 96 + K.GAP
    K._foot(image, y, view["result"], who)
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
        return champions(session, tour) if tour is not None else None
    finally:
        session.close()


async def announce(bot, chat_id, match_id):
    """The champions card, right after the final that decided the title."""
    from services.scorecard_delivery import send_photo_with_retry
    made = await asyncio.to_thread(_after, match_id)
    if made:
        await send_photo_with_retry(bot, chat_id, lambda: io.BytesIO(made[0]), caption=made[1])
