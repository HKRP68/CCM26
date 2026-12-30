"""A whole match day in the Season 7 look: what is to play, or how it went.

``services.match_day_card`` gathers the figures for every design; this draws
them for a tournament that wears this one.
"""

import logging

from services.s7 import brand as B, flat as F, link

logger = logging.getLogger(__name__)
W, EDGE = F.W, F.EDGE
HEAD, MATCH, TITLE, LINE, STAR, FOOT = 236, 112, 62, 62, 150, 62
SLIP, HALF = 26, 140            # the lean of a match row; half its middle plate
LONG, INK = 40, (40, 66, 116)


# ── The bands ────────────────────────────────────────────────────────

def _head(image, view):
    """DAY 2 on ice, the season's mark on the night, what the day holds on the strip."""
    done = view["outcome"]
    if view.get("warmup"):
        return _warmup_head(image, view)
    B.shape(image, [(0, 0), (630, 0), (590, 166), (0, 166)], B.ice(630, 166, (B.SKY, B.BLUE, (0, 66, 170), (4, 30, 110)), cell=120, seed=11))
    B.bar(image, 590, 0, 602, 166, B.WHITE, slip=40)
    used = B.lean(image, 40, 136, f"DAY {view['day']}", "figure", 140, B.WHITE, width=360, texture=B.ice(460, 200, F.WHITE_ICE, cell=70, seed=4))
    x = 40 + used + 26
    B.lean(image, x + 12, 76, f"OF {view['days']}", "name", 48, B.STRIP, width=580 - x)
    B.lean(image, x, 132, "RESULTS" if done else "FIXTURES", "figure", 52, B.WHITE, width=572 - x)
    B.mark(image, W - 34, 12, 142, anchor="r")
    B.lean(image, 646, 74, "OPENS", "name", 34, B.STRIP)
    B.lean(image, 728, 74, view["opens"], "figure", 36, B.WHITE, width=186)
    B.lean(image, 635, 128, "CLOSES", "name", 34, B.STRIP)
    B.lean(image, 717, 128, view["closes"], "figure", 36, B.WHITE, width=186)
    B.shape(image, [(0, 166), (W, 166), (W, 222), (0, 222)], B.STRIP)
    B.shape(image, [(0, 222), (W * .46, 222), (W * .44, 228), (0, 228)], B.PINK)
    B.lean(image, 38, 210, view["rounds"], "figure", 44, B.NAVY, width=420)
    B.lean(image, W - 40, 210, view["said"], "figure", 44, B.NAVY, anchor="r", width=760)


def _warmup_head(image, view):
    """WARM-UP MATCHES: no day and no hours, they are played before the first one."""
    B.shape(image, [(0, 0), (770, 0), (730, 166), (0, 166)], B.ice(770, 166, (B.SKY, B.BLUE, (0, 66, 170), (4, 30, 110)), cell=120, seed=11))
    B.bar(image, 730, 0, 742, 166, B.WHITE, slip=40)
    B.lean(image, 40, 136, "WARM-UP", "figure", 140, B.WHITE, width=430, texture=B.ice(520, 200, F.WHITE_ICE, cell=70, seed=4))
    B.lean(image, 500, 76, "BEFORE DAY 1", "name", 48, B.STRIP, width=210)
    B.lean(image, 488, 132, "MATCHES", "figure", 52, B.WHITE, width=220)
    B.mark(image, W - 34, 12, 142, anchor="r")
    B.shape(image, [(0, 166), (W, 166), (W, 222), (0, 222)], B.STRIP)
    B.shape(image, [(0, 222), (W * .46, 222), (W * .44, 228), (0, 228)], B.PINK)
    B.lean(image, 38, 210, view["rounds"], "figure", 44, B.NAVY, width=640)
    B.lean(image, W - 40, 210, view["said"], "figure", 44, B.NAVY, anchor="r", width=420)


def _side(image, y, who, words, score, state, home, right):
    """One side of a match on its own ice. ``state``: won, lost or open. ``home``: at home, away or None."""
    tall, inner = MATCH - 8, W / 2 - HALF
    x0, x1 = (EDGE - 14, inner) if not right else (W - inner, W - EDGE - 12)
    wide = int(x1 - x0) + SLIP
    if who is None:
        B.bar(image, x0, y, x1, y + tall, F.PLATE, slip=SLIP)
        B.lean(image, (x0 + x1) / 2 + 8, y + 66, words, "name", 42, B.SOFT, anchor="m", width=inner - 80)
        return
    B.bar(image, x0, y, x1, y + tall, B.coat(who, wide, tall, 53 if right else 51, turn=-1 if right else 1), slip=SLIP)
    ink = B.on(who.colour)
    if state == "lost":
        B.bar(image, x0, y, x1, y + tall, B.NAVY, 168, slip=SLIP)
        ink = B.SOFT
    crest = 122
    cx = x1 - crest - 4 if right else x0 + 22
    B.crest(image, who, (int(cx), y + 4, int(cx + crest), y + tall - 4), shade=state != "lost")
    at, anchor = (cx - 12, "r") if right else (cx + crest + 14, "l")
    room = (at - x0 - 44) if right else (x1 - at - 14)
    if score:
        runs, overs = score
        spot, side = (x0 + 44, "l") if right else (x1 - 14, "r")
        used = B.lean(image, spot, y + 66, runs, "figure", 60, ink, anchor=side)
        if overs:
            used = max(used, B.lean(image, spot - (0 if right else 8), y + 95, overs, "name", 28, ink, anchor=side))
        room -= used + 14
    if home is not None:
        B.ground_mark(image, x0 + 52 if right else x1 - 26, y + tall / 2, home)
        room -= 46 if right else 58
    town, name = who.lines
    if town:
        B.lean(image, at + (0 if right else 8), y + 38, town, "name", 33, ink, width=room, anchor=anchor, floor=.5)
    B.lean(image, at, y + 82, name, "figure", 50, ink, width=room, anchor=anchor, floor=.4)


def _match(image, y, m):
    for right, (who, words, score, state, home) in enumerate(m["sides"]):
        _side(image, y, who, words, score, state, home, bool(right))
    tall, middle = MATCH - 8, W / 2
    B.bar(image, middle - HALF - 5, y, middle + HALF - 21, y + tall, B.FROST, slip=SLIP)
    B.lean(image, middle + 9, y + 32, m["place"], "name", 29, B.BLUE, anchor="m", width=220)
    B.lean(image, middle, y + 72, m["words"], "figure", 44, B.RED if m["open"] else B.NAVY, anchor="m", width=220)
    if m["under"]:
        B.lean(image, middle - 9, y + 97, m["under"], "name", 25, INK, anchor="m", width=228)


def _title(image, y, words, columns=()):
    B.strip(image, EDGE, y, W - EDGE - 14, y + 52, "", fill=B.STRIP)
    B.lean(image, EDGE + 34, y + 39, words, "figure", 40, B.NAVY, width=700)
    for x, head in columns:
        B.lean(image, x, y + 38, head, "name", 32, B.NAVY, anchor="r")
    return y + TITLE


def _star(image, y, star):
    """The player of the day beside their portrait, or their side's logo."""
    who, tall = star["who"], STAR - 12
    B.bar(image, EDGE - 4, y, W - 44, y + tall, B.FROST, slip=30)
    B.bar(image, EDGE - 4, y, 250, y + tall, B.coat(who, 300, tall, 31) if who else B.ice(300, tall, seed=31), slip=30)
    if star["face"]:
        B.place(image, star["face"], (50, y, 252, y + tall), foot=True, shade=False)
    elif who:
        B.crest(image, who, (56, y + 6, 246, y + tall - 6))
    B.lean(image, 300, y + 44, "PLAYER OF THE DAY", "name", 36, B.BLUE)
    used = B.lean(image, W - 84, y + 104, star["points"], "figure", 84, B.NAVY, anchor="r")
    B.lean(image, W - 60, y + 38, "POINTS", "name", 30, B.BLUE, anchor="r")
    left = W - 84 - used - 30
    long = B.lean(image, left, y + 104, star["line"], "figure", 44, INK, anchor="r", width=330)
    B.lean(image, 290, y + 104, star["name"], "figure", 62, B.NAVY, width=left - long - 320, floor=.4)


def _notes(image, y, title, rows):
    """Lines of ``(sides, first words, the rest)`` on leaning plates."""
    y = _title(image, y, title)
    for sides, first, rest in rows:
        B.bar(image, EDGE, y, W - EDGE - 14, y + LINE - 6, F.PLATE, slip=14)
        x = EDGE + 18
        for who in sides:
            B.bar(image, x - 18, y, x + 66, y + LINE - 6, B.coat(who, 100, LINE - 6, 77), slip=14)
            B.crest(image, who, (int(x), y + 2, int(x + 62), y + LINE - 8), shade=False)
            x += 84
        x += 14
        if first:
            x += B.lean(image, x, y + 41, first, "name", 38, B.STRIP, width=430) + 26
        B.write(image, x, y + 40, rest, "text", 34, B.WHITE, width=W - EDGE - 50 - x)
        y += LINE
    return y + 12


COLUMNS = ((770, "P"), (850, "W"), (930, "L"), (1080, "NRR"), (1210, "PTS"))


def _table(image, y, title, rows):
    y = _title(image, y, title, COLUMNS)
    for n, (who, place, values) in enumerate(rows):
        bottom, slip = y + LINE - 6, 12
        B.bar(image, EDGE, y, W - EDGE - 14, bottom, B.PALE if n == 0 else B.FROST if n % 2 == 0 else (218, 233, 250), slip=slip)
        B.bar(image, EDGE, y, EDGE + 62, bottom, B.NAVY, slip=slip)
        B.lean(image, EDGE + 36, y + 42, place, "figure", 38, B.WHITE, anchor="m", width=48)
        B.bar(image, EDGE + 62, y, EDGE + 158, bottom, B.coat(who, 120, LINE - 6, 77), slip=slip)
        B.crest(image, who, (EDGE + 76, y + 2, EDGE + 158, bottom - 2), shade=False)
        B.write(image, EDGE + 184, y + 42, B.latin(who.name, who.code).upper(), "name", 40, B.NAVY, width=500)
        for (x, head), value in zip(COLUMNS, values):
            last = head == "PTS"
            B.write(image, x, y + 43, value, "figure", 44 if last else 36, B.NAVY if last else INK, anchor="rs")
        y += LINE
    return y + 12


def _legend(image, y):
    """What the two marks beside the names are, at the ends of the last line."""
    B.ground_mark(image, 44, y + FOOT / 2, True, 36)
    B.lean(image, 72, y + 45, "HOME", "name", 34, B.NAVY)
    B.ground_mark(image, W - 44, y + FOOT / 2, False, 36)
    B.lean(image, W - 74, y + 45, "AWAY", "name", 34, B.NAVY, anchor="r")


def draw(view):
    height = (HEAD + len(view["matches"]) * MATCH + (LONG if view["more"] else 0) + 6 + (STAR if view["star"] else 0)
              + sum(TITLE + LINE * len(rows) + 12 for _t, rows in (*view["notes"], *view["tables"])) + FOOT)
    image = F.ground(height, 19)
    _head(image, view)
    y = HEAD + 2
    for m in view["matches"]:
        _match(image, y, m)
        y += MATCH
    if view["more"]:
        B.lean(image, W / 2, y + 30, view["more"], "name", 32, B.SOFT, anchor="m")
        y += LONG
    y += 4
    if view["star"]:
        _star(image, y, view["star"])
        y += STAR
    for title, rows in view["notes"]:
        y = _notes(image, y, title, rows)
    for title, rows in view["tables"]:
        y = _table(image, y, title, rows)
    F.white(image, height - FOOT, FOOT, view["foot"])
    if any(side[-1] is not None for m in view["matches"] for side in m["sides"]):
        _legend(image, height - FOOT)
    return image


# ── The figures ──────────────────────────────────────────────────────

def _upper(text, fallback=""):
    return B.latin(text, fallback).upper()


def view_of(session, tour, facts):
    """The drawn values from what ``match_day_card.facts`` gathered."""
    from services.bracket_image import STAGE_LABEL
    from services.match_day_card import MOST_NOTES, verdict
    from services.match_days import _is_playoff
    from utils.tournament_time import format_ist
    done, teams, day = facts["outcome"], facts["teams"], facts["day"]
    sides = {}

    def side(tid):
        if tid not in teams:
            return None
        if tid not in sides:
            sides[tid] = link.side(session, teams[tid].name, tournament_team_id=tid, tournament_id=tour.id)
        return sides[tid]

    def score(runs, wickets, balls):
        if runs is None:
            return None
        return (f"{runs}" if wickets is None or wickets >= 10 else f"{runs}/{wickets}",
                f"{balls // 6}.{balls % 6} OVERS" if balls else "")

    matches = []
    for fx in facts["shown"]:
        played = done and fx.status == "completed"
        a, b = side(fx.team1_id), side(fx.team2_id)
        pair = []
        for who, tid, words, runs, wickets, balls in (
                (a, fx.team1_id, fx.slot1_label, fx.inn1_runs, fx.inn1_wickets, fx.inn1_balls),
                (b, fx.team2_id, fx.slot2_label, fx.inn2_runs, fx.inn2_wickets, fx.inn2_balls)):
            state = "open" if not played or not fx.winner_team_id else "won" if tid == fx.winner_team_id else "lost"
            pair.append((who, _upper(words, "TO BE DECIDED"), score(runs, wickets, balls) if played else None, state,
                         tid == fx.home_team_id if fx.home_team_id and not done else None))
        label = STAGE_LABEL.get(fx.stage, "Playoff") if _is_playoff(fx) else f"Round {fx.round_no}" if fx.round_no else ""
        place = "  ·  ".join(filter(None, (f"MATCH {fx.match_no}" if fx.match_no else "", "RIVALRY" if fx.rivalry else _upper(label))))
        if played:
            words, under = _upper(verdict(fx, teams)), "SIMULATED" if fx.is_simulated else ""
        elif done:
            words, under = "BEING PLAYED" if fx.status == "live" else "NOT PLAYED", ""
        else:
            words = "V"
            under = "  ·  ".join(filter(None, (f"{_upper(fx.pitch_type)} PITCH" if fx.pitch_type else "", _upper(fx.venue))))
        matches.append(dict(sides=pair, place=place, words=words, under=under, open=done and not played and fx.status != "live"))

    star = None
    if facts["star"]:
        name, team, points, line = facts["star"]
        tid = next((t.id for t in teams.values() if t.name == team), None)
        star = dict(name=_upper(name, "PLAYER"), who=side(tid), points=str(points), line=B.latin(line), face=link.portrait(session, name=name, who=side(tid), tournament_id=tour.id))
    notes = []
    if facts["late"]:
        notes.append(("STILL TO PLAY FROM EARLIER DAYS", [
            ([s for s in (side(fx.team1_id), side(fx.team2_id)) if s], f"DAY {fx.match_day}  ·  MATCH {fx.match_no}",
             " v ".join(B.latin(teams[t].name) if t in teams else "To be decided" for t in (fx.team1_id, fx.team2_id))) for fx in facts["late"]]))
    if facts["hurt"]:
        notes.append(("INJURED  ·  MATCHES STILL TO MISS", [
            ([side(tid)], "", "  ·  ".join(f"{B.latin(name, 'Player')} ({left})" for name, left in players)) for tid, players in facts["hurt"]]))
    notes = [(title, rows[:MOST_NOTES] + ([([], "", f"and {len(rows) - MOST_NOTES} more")] if len(rows) > MOST_NOTES else []))
             for title, rows in notes]
    tables = [(_upper(title), [(side(t.id), str(n), (str(t.played or 0), str(t.won or 0), str(t.lost or 0), f"{t._nrr or 0:+.2f}", f"{t.points or 0:g}"))
                               for n, t in enumerate(rows, 1)]) for title, rows in facts["tables"]]
    today, count = facts["today"], sum(fx.status == "completed" for fx in facts["today"])
    said = (f"{count} OF {len(today)} PLAYED" if count < len(today) else "DAY COMPLETE") if done else (
        f"{len(today)} MATCH{'ES' if len(today) != 1 else ''}")
    return dict(day=day.day_no, days=facts["days"], outcome=done, rounds=_upper(facts["rounds"]), said=said,
                opens=format_ist(day.opens_at, "%d %b, %H:%M").upper().replace(" IST", ""), closes=format_ist(day.closes_at, "%d %b, %H:%M").upper().replace(" IST", ""),
                matches=matches, more=f"AND {len(today) - len(matches)} MORE" if len(today) > len(matches) else "",
                star=star, notes=notes, tables=tables, foot=f"{_upper(tour.name, 'CMU SEASON 7')}  ·  ALL TIMES IST")


def warmups(session, tour, rows, teams):
    """JPEG bytes of the warm-up matches, or None when the tournament doesn't wear this design."""
    if not link.enabled(tour) or not rows:
        return None
    from services.match_day_card import verdict
    from services.tg_storage_service import local_assets_only
    with local_assets_only():
        matches = []
        for w in rows:
            pair, played = [], w.status == "completed"
            for tid, runs, wickets, balls in ((w.team1_id, w.inn1_runs, w.inn1_wickets, w.inn1_balls), (w.team2_id, w.inn2_runs, w.inn2_wickets, w.inn2_balls)):
                who = link.side(session, teams[tid].name, tournament_team_id=tid, tournament_id=tour.id) if tid in teams else None
                score = (f"{runs}" if wickets is None or wickets >= 10 else f"{runs}/{wickets}", f"{(balls or 0) // 6}.{(balls or 0) % 6} OVERS") if played and runs is not None else None
                state = "open" if not played or not w.winner_team_id else "won" if tid == w.winner_team_id else "lost"
                pair.append((who, "?", score, state, None if played else tid == w.home_team_id))
            where = teams[w.home_team_id].home_stadium if w.home_team_id in teams else ""
            matches.append(dict(sides=pair, place=f"WARM-UP {w.no}", words=_upper(verdict(w, teams)) if played else "V", under="" if played else _upper(where), open=False))
        view = dict(warmup=True, outcome=False, rounds="COUNT FOR NOTHING", said=f"{len(rows)} MATCH{'ES' if len(rows) != 1 else ''}", matches=matches, more="", star=None,
                    notes=[], tables=[], foot=_upper(tour.name, "CMU SEASON 7"))
        return B.jpeg(draw(view))


def picture(session, tour, facts):
    """JPEG bytes, or None when the plain card should be used."""
    if not link.enabled(tour):
        return None
    try:
        from services.tg_storage_service import local_assets_only
        with local_assets_only():
            return B.jpeg(draw(view_of(session, tour, facts)))
    except Exception:
        logger.exception("S7 day card failed for tournament %s", tour.id)
        return None
