"""The day's picture: what is to play when it opens, what happened when it ends.

``render(session, tour, day, "open" | "close")`` gives the picture: a JPEG in the
Season 7 design for a tournament that wears it (``services.s7.day``), otherwise
a PNG in the bot's dark-navy card style (``services.xi_image``). The watch posts
it (``services.match_days``) and the website previews the same picture.
"""
import io
import logging

from models import TournamentMatch, TournamentTeam
from services import match_days
from utils.tournament_time import format_ist

logger = logging.getLogger(__name__)

W, SIDE, HEAD = 1080, 40, 176
ROW, GAP, TITLE, LINE = 96, 12, 58, 46
MOST_MATCHES, MOST_ROWS, MOST_NOTES = 16, 12, 10
CARD, EDGE, GREEN, RED = (28, 33, 52), (70, 80, 110), (74, 222, 128), (248, 113, 113)


class _Pen:
    """Text that always fits its place, in characters the font really has."""

    def __init__(self, image):
        from PIL import ImageDraw
        from services import xi_image
        self.image, self.draw, self.x = image, ImageDraw.Draw(image), xi_image

    def text(self, x, y, text, size, fill, *, width=None, anchor="lm", display=False):
        from services.s7.brand import latin
        text = latin(str(text)) or "—"
        font = self.x._font(size, display=display)
        while width and size > 14 and self.x._text_w(self.draw, text, font) > width:
            size -= 1
            font = self.x._font(size, display=display)
        if width and self.x._text_w(self.draw, text, font) > width:
            while len(text) > 1 and self.x._text_w(self.draw, text + "…", font) > width:
                text = text[:-1]
            text = text.rstrip() + "…"
        self.draw.text((x, y), text, fill=fill, font=font, anchor=anchor)
        return self.x._text_w(self.draw, text, font)

    def box(self, y, high, outline=EDGE, fill=CARD):
        self.draw.rounded_rectangle([SIDE, y, W - SIDE, y + high], radius=14, fill=fill, outline=outline, width=2)

    def title(self, y, text):
        self.text(SIDE, y + 34, text.upper(), 30, self.x._ACCENT, display=True, width=W - 2 * SIDE)
        return y + TITLE

    def crest(self, png, name, cx, cy, size=60):
        from PIL import Image
        if png:
            try:
                art = Image.open(io.BytesIO(png)).convert("RGBA")
                art.thumbnail((size, size))
                self.image.paste(art, (cx - art.width // 2, cy - art.height // 2), art)
                return
            except Exception:
                logger.debug("crest of %s could not be drawn", name, exc_info=True)
        half = size // 2
        self.draw.ellipse([cx - half, cy - half, cx + half, cy + half], fill=(44, 52, 82), outline=EDGE, width=2)
        letters = "".join(p[0] for p in str(name).split()[:3]).upper()
        self.text(cx, cy, letters or "?", 24, self.x._WHITE, anchor="mm", display=True, width=size - 12)


def _score(runs, wickets, balls):
    if runs is None:
        return ""
    text = f"{runs}" if wickets is None or wickets >= 10 else f"{runs}/{wickets}"
    return text + (f" ({balls // 6}.{balls % 6})" if balls else "")


def verdict(fx, teams):
    """"won by 26 runs": the winner is already gold, so it is not named again."""
    text = (fx.result_text or "Completed").replace("(simulated)", "").strip()
    winner = teams.get(fx.winner_team_id)
    if winner and winner.name and text.startswith(winner.name + " "):
        text = text[len(winner.name):].strip()
    return text or "Completed"


def _match(pen, y, fx, teams, crests, outcome):
    from services.bracket_image import STAGE_LABEL
    x, done = pen.x, fx.status == "completed"
    pen.box(y, ROW, outline=x._GOLD if outcome and done else EDGE)
    middle, half = W // 2, 150
    for side, tid, slot, runs, wickets, balls in (
            (0, fx.team1_id, fx.slot1_label, fx.inn1_runs, fx.inn1_wickets, fx.inn1_balls),
            (1, fx.team2_id, fx.slot2_label, fx.inn2_runs, fx.inn2_wickets, fx.inn2_balls)):
        team = teams.get(tid)
        name = team.name if team else slot or "To be decided"
        cx = SIDE + 48 if side == 0 else W - SIDE - 48
        pen.crest(crests.get(tid), name, cx, y + ROW // 2)
        tx, anchor = (SIDE + 92, "lm") if side == 0 else (W - SIDE - 92, "rm")
        won = outcome and done and tid and fx.winner_team_id == tid
        room = middle - half - SIDE - 92
        second = _score(runs, wickets, balls) if outcome and done else (
            ("home" if fx.home_team_id == tid else "away") if not outcome and tid and fx.home_team_id else "")
        pen.text(tx, y + (34 if second else ROW // 2), name, 27,
                 x._GOLD if won else x._WHITE if team else x._MUTED, width=room, anchor=anchor)
        if second:
            mark = 0
            if second in ("home", "away"):      # with its mark, a house or a plane
                from services.s7 import brand
                mark = 30
                (brand.house if second == "home" else brand.plane)(pen.image, tx + (11 if side == 0 else -11), y + 69, 22, x._ACCENT if second == "home" else x._MUTED)
            pen.text(tx + (mark if side == 0 else -mark), y + 69, second, 21, x._GOLD if won else x._MUTED, width=room - mark, anchor=anchor)
    place = (f"M{fx.match_no}" if fx.match_no else "") + (
        f" · {STAGE_LABEL.get(fx.stage, 'Playoff')}" if match_days._is_playoff(fx)
        else f" · Round {fx.round_no}" if fx.round_no else "")
    if outcome:
        if done and fx.is_simulated:
            place += " · simulated"
        if done:
            pen.text(middle, y + 30, place, 18, x._MUTED, anchor="mm", width=2 * half - 16)
            pen.text(middle, y + 62, verdict(fx, teams), 22, x._WHITE, anchor="mm", width=2 * half - 16)
        else:
            pen.text(middle, y + 30, place, 18, x._MUTED, anchor="mm", width=2 * half - 16)
            pen.text(middle, y + 62, "being played" if fx.status == "live" else "not played yet", 20, RED,
                     anchor="mm", width=2 * half - 16)
        return
    pen.text(middle, y + 24, place, 18, x._MUTED, anchor="mm", width=2 * half - 16)
    pen.text(middle, y + 48, "VS", 28, x._ACCENT, anchor="mm", display=True)
    where = " · ".join(v for v in ((fx.pitch_type or "").strip(), (fx.venue or "").strip()) if v)
    if where:
        pen.text(middle, y + 76, where, 18, GREEN, anchor="mm", width=2 * half - 16)


def _injuries(session, tour, teams, today):
    """``[(team id, [(player, matches still to miss)])]`` for the teams playing today."""
    from services import injury_service
    playing, out = {tid for f in today for tid in (f.team1_id, f.team2_id) if tid}, {}
    for row in injury_service.active_injuries(session, tour.id):
        if row.tournament_team_id in playing and row.tournament_team_id in teams:
            out.setdefault(row.tournament_team_id, []).append((row.player_name, row.matches_remaining))
    return sorted(out.items(), key=lambda each: teams[each[0]].name or "")


def _tables(session, tour, today):
    from services import tournament_service
    if not any(not match_days._is_playoff(f) for f in today):
        return []
    return [(group.name if group is not None else "Points table", rows[:MOST_ROWS])
            for group, rows in tournament_service.standings_tables(session, tour) if rows]


def facts(session, tour, day, kind="open"):
    """Everything either design shows of the day."""
    from services.tournament_recap import best_player
    outcome = kind == "close"
    today = match_days.fixtures(session, tour, TournamentMatch.match_day == day.day_no)
    teams = {t.id: t for t in session.query(TournamentTeam).filter_by(tournament_id=tour.id)}
    return dict(
        day=day, days=match_days.days(session, tour)[-1].day_no, outcome=outcome, today=today,
        shown=today[:MOST_MATCHES], teams=teams, rounds=match_days._rounds_text(today),
        tables=_tables(session, tour, today) if outcome else [],
        star=best_player(session, tour, {f.id for f in today if f.status == "completed"}) if outcome else None,
        late=[] if outcome else match_days.fixtures(
            session, tour, TournamentMatch.match_day < day.day_no, TournamentMatch.status == "scheduled"),
        hurt=[] if outcome else _injuries(session, tour, teams, today))


def render(session, tour, day, kind="open"):
    try:
        from PIL import Image
    except ImportError:
        logger.error("PIL not available")
        return None
    from services.s7 import day as season7
    found = facts(session, tour, day, kind)
    drawn = season7.picture(session, tour, found)
    if drawn:
        return drawn
    from services.card_identity import team_logo_png
    from services.xi_image import _ACCENT, _GOLD, _HEADER_BG, _MUTED, _WHITE, _gradient_bg

    outcome, today, teams, shown = (found[key] for key in ("outcome", "today", "teams", "shown"))
    tables, star, total = found["tables"], found["star"], found["days"]
    crests = {tid: team_logo_png(session, tournament_team_id=tid, tournament_id=tour.id, team_name=teams[tid].name)
              for tid in {t for f in shown for t in (f.team1_id, f.team2_id)} if tid in teams}
    notes = []
    if found["late"]:
        notes.append(("Still to play from earlier days", [
            (f"M{f.match_no} · Day {f.match_day}",
             " vs ".join(teams[t].name if t in teams else "TBD" for t in (f.team1_id, f.team2_id)))
            for f in found["late"]]))
    if found["hurt"]:
        notes.append(("Injured (matches still to miss)", [
            (teams[tid].name or "—", ", ".join(f"{name} ({left})" for name, left in players))
            for tid, players in found["hurt"]]))

    high = (HEAD + 26 + len(shown) * (ROW + GAP) + (40 if len(today) > len(shown) else 0)
            + (112 if star else 0) + sum(TITLE + len(rows) * LINE + 16 for _t, rows in notes)
            + sum(TITLE + 40 + len(rows) * LINE + 16 for _t, rows in tables) + 40)
    image = Image.new("RGB", (W, high))
    image.paste(_gradient_bg(W, high))
    pen = _Pen(image)

    played = sum(f.status == "completed" for f in today)
    pen.draw.rectangle([0, 0, W, HEAD], fill=_HEADER_BG)
    pen.draw.line([(0, HEAD), (W, HEAD)], fill=_GOLD if outcome else _ACCENT, width=3)
    wide = pen.text(SIDE, 62, f"DAY {day.day_no}", 92, _WHITE, display=True)
    pen.text(SIDE + wide + 24, 46, f"of {total}", 26, _MUTED)
    state = ("COMPLETE" if today and played == len(today) else f"{played} OF {len(today)} PLAYED") if outcome else "MATCHES"
    pen.text(SIDE + wide + 24, 80, state, 36, _GOLD if outcome else _ACCENT, display=True)
    pen.text(W - SIDE, 46, tour.name or "Tournament", 28, _WHITE, anchor="rm", width=470)
    pen.text(W - SIDE, 82, found["rounds"], 24, _ACCENT, anchor="rm", width=470)
    pen.text(SIDE, 140, format_ist(day.opens_at) + "   to   " + format_ist(day.closes_at), 24, _MUTED, width=W - 2 * SIDE)

    y = HEAD + 26
    for fx in shown:
        _match(pen, y, fx, teams, crests, outcome)
        y += ROW + GAP
    if len(today) > len(shown):
        pen.text(W // 2, y + 14, f"and {len(today) - len(shown)} more matches", 22, _MUTED, anchor="mm")
        y += 40
    if star:
        name, team, points, line = star
        pen.box(y + 4, 92, outline=_GOLD, fill=(48, 40, 10))
        pen.text(SIDE + 24, y + 30, "PLAYER OF THE DAY", 24, _GOLD, display=True)
        pen.text(SIDE + 24, y + 66, name + (f" · {team}" if team else ""), 28, _WHITE, width=600)
        pen.text(W - SIDE - 24, y + 34, f"{points} pts", 28, _GOLD, anchor="rm", display=True)
        pen.text(W - SIDE - 24, y + 68, line, 22, _MUTED, anchor="rm", width=330)
        y += 112
    for title, rows in notes:
        y = pen.title(y, title)
        for left, right in rows:
            pen.text(SIDE + 10, y + LINE // 2, left or " ", 22, _WHITE if left else _MUTED, width=330)
            pen.text(SIDE + 360, y + LINE // 2, right, 22, _MUTED, width=W - 2 * SIDE - 370)
            pen.draw.line([(SIDE, y + LINE), (W - SIDE, y + LINE)], fill=(44, 52, 78), width=1)
            y += LINE
        y += 16
    columns = (("P", 620), ("W", 690), ("L", 760), ("PTS", 850), ("NRR", W - SIDE - 14))
    for title, rows in tables:
        y = pen.title(y, title)
        for label, at in columns:
            pen.text(at, y + 16, label, 20, _MUTED, anchor="rm")
        y += 40
        for place, team in enumerate(rows, 1):
            if place % 2:
                pen.draw.rectangle([SIDE, y, W - SIDE, y + LINE], fill=(24, 29, 46))
            middle = y + LINE // 2
            pen.text(SIDE + 34, middle, place, 22, _GOLD if place == 1 else _MUTED, anchor="rm")
            pen.text(SIDE + 54, middle, team.name or "—", 23, _WHITE, width=480)
            for value, at in zip((team.played or 0, team.won or 0, team.lost or 0), (620, 690, 760)):
                pen.text(at, middle, value, 22, _MUTED, anchor="rm")
            pen.text(850, middle, f"{team.points or 0:g}", 24, _GOLD, anchor="rm")
            pen.text(W - SIDE - 14, middle, f"{team._nrr or 0:+.3f}", 21, _MUTED, anchor="rm")
            y += LINE
        y += 16
    out = io.BytesIO()
    image.save(out, format="PNG", optimize=True)
    return out.getvalue()
