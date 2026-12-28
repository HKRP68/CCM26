"""A club's season on one picture, and every club by what it is worth.

The Mini App opens both at any time. When the final is over the table goes to
the group (``after_match``) and each owner gets their report (``coach_desk``).
"""
from html import escape

from services import club_business as Biz, club_coaches as C


def _side(session, tour, team):
    from services.s7 import link
    return link.side(session, team.name, code=team.short_name, tournament_team_id=team.id, tournament_id=tour.id)


def _short(rupees):
    value, unit = C.money(rupees).split()
    return f"{value} {'CR' if unit == 'Cr' else 'L'}"


def _frame(tour, words, right):
    from services.s7 import brand, link
    return dict(under=f"{brand.latin(tour.name, 'Tournament')}  ·  {words}".upper(), seven=link.enabled(tour), right=right)


def ranked(w):
    """``[(value, club)]``, the most valuable first."""
    return sorted(((Biz.value(club), club) for club in w.clubs.values()), key=lambda row: (-row[0], row[1].team.name))


def report(session, tour, team_id):
    """``(JPEG bytes, words)`` about one club, or None where clubs have no money or it hasn't played."""
    from models import TournamentTeam
    from services.s7 import brand as B, club_report
    from services.stats_hub import views
    from services.stats_hub.owner_news import ordinal
    w, team = C.world(session, tour.id) if tour else None, session.get(TournamentTeam, team_id)
    if w is None or team_id not in w.clubs or team is None:
        return None
    x, club = views.team(session, tour, team_id), w.clubs[team_id]
    if x is None or not x["record"]["m"]:
        return None
    record, stands, room = x["record"], x["stands"], x["room"]
    place = "CHAMPIONS" if club.marks.get("title") else f"{ordinal(stands['place'])} OF {stands['of']}".upper() if stands["place"] else f"{record['m']} PLAYED"
    people = [(f"{title}", B.latin(best["name"], "Player"), f"{best['v']} {unit}", note(best)) for title, rows, unit, note in (
        ("MOST RUNS", x["batters"], "RUNS", lambda p: f"SR {p['sr']:.0f}" if p["sr"] else ""), ("MOST WICKETS", x["bowlers"], "WKTS", lambda p: f"ECON {p['econ']:.2f}" if p["econ"] is not None else "")) for best in rows[:1]]
    if room and room["captain"]:
        people.append(("CAPTAIN", B.latin(room["captain"], "Player"), f"{room['cpi']} / 100", f"MORALE {room['morale']}"))
    head = next((s for s in club.staff if s.kind == "head"), None)
    if head:
        people.append(("HEAD COACH", B.latin(head.name, "Coach"), f"{head.stars} STAR" + ("" if head.stars == 1 else "S"), f"{len(club.staff)} IN THE STAFF"))
    earned, spent = (sum(b["amount"] for b in club.book if b["what"] != "season" and (b["amount"] > 0) is up) for up in (True, False))
    order = [c.team.id for _v, c in ranked(w)]
    high = x["scoring"]["high"]
    view = dict(_frame(tour, B.latin(team.name, "Team"), place), who=_side(session, tour, team), people=people, done=[t.title.upper() for t in Biz.TARGETS if t.key in club.done],
                facts=[("WON, LOST", f"{record['w']} - {record['l']}", ""), ("POINTS", stands["points"], ""), ("HIGHEST TOTAL", high if high is not None else "–", ""),
                       ("AVERAGE CROWD", f"{round(sum(club.crowds) / len(club.crowds)):,}" if club.crowds else "–", "")],
                money=[("EARNED", _short(earned), ""), ("SPENT", _short(-spent), ""), ("PURSE", _short(club.purse), ""), ("CLUB VALUE", _short(Biz.value(club)), f"{ordinal(order.index(team_id) + 1)} of {len(order)}")])
    words = f"📒 <b>{escape(team.name)}: season report</b>\n{escape(tour.name)}\n\n{record['w']} won, {record['l']} lost. The club is worth <b>{C.money(Biz.value(club))}</b>, {ordinal(order.index(team_id) + 1)} of {len(order)}."
    return B.jpeg(club_report.report_card(view)), words


def values(session, tour):
    """``(JPEG bytes, words)``: every club by its value, or None where clubs have no money."""
    from services.s7 import brand as B, club_report
    w = C.world(session, tour.id) if tour else None
    if w is None or not any(club.form for club in w.clubs.values()):
        return None
    rows = ranked(w)
    crowds = [(max(club.crowds), club) for _v, club in rows if club.crowds]
    fans, full = max(crowds, key=lambda c: c[0]) if crowds else (0, None)
    average = lambda club: round(sum(club.crowds) / len(club.crowds)) if club.crowds else 0
    view = dict(_frame(tour, "THE RICHEST CLUBS", f"{len(rows)} CLUBS"),
                facts=[("ALL CLUBS TOGETHER", _short(sum(v for v, _c in rows)), ""), ("BIGGEST CROWD", f"{fans:,}", B.latin(full.team.name) if full else ""),
                       ("TARGETS REACHED", sum(len(c.done) for _v, c in rows), "")],
                rows=[dict(who=_side(session, tour, c.team), won=c.form.count(1), fans=f"{average(c):,}", purse=_short(c.purse), value=_short(v)) for v, c in rows])
    words = "\n".join(["💼 <b>The richest clubs</b>", escape(tour.name), "", *(f"{n}. {escape(c.team.name)}: {C.money(v)}" for n, (v, c) in enumerate(rows[:5], 1)),
                       "", "Purse, coaches, fans, wins and the title count."])
    return B.jpeg(club_report.value_card(view)), words
