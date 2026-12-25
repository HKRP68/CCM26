"""Who holds the Orange Cap and the Purple Cap, and who is behind them."""

from services.s7 import brand as B, flat as F, link

W, HALF = F.W, F.W / 2
HEAD, NAME, STAGE, WHO, ROW, FOOT = 124, 78, 330, 214, 70, 62
ORANGE, PURPLE = (255, 138, 28), (128, 58, 226)
CHASING = 3


def _holder(image, x0, x1, word, colour, cap):
    """One side of the card: the cap, whose it is, what they did, who is next."""
    y, who = HEAD, cap["who"]
    B.shape(image, [(x0, y), (x1, y), (x1, y + NAME), (x0, y + NAME)], colour)
    ink = B.on(colour)
    B.lean(image, (x0 + x1) / 2, y + 59, word, "figure", 62, ink, anchor="m", width=x1 - x0 - 60)
    y += NAME
    B.shape(image, [(x0, y), (x1, y), (x1, y + STAGE), (x0, y + STAGE)], B.coat(who, int(x1 - x0), STAGE, 31))
    if cap["face"] is not None:
        B.crest(image, who, (x0 + 16, y + 14, x0 + 156, y + 134))
        B.place(image, cap["face"], (x0 + 110, y + 10, x1 - 40, y + STAGE), foot=True)
    else:
        B.crest(image, who, (x0 + 50, y + 18, x1 - 50, y + STAGE - 18))
    y += STAGE
    B.shape(image, [(x0, y), (x1, y), (x1, y + WHO), (x0, y + WHO)], B.NAVY)
    B.shape(image, [(x0, y), (x1, y), (x1, y + 7), (x0, y + 7)], colour)
    used = B.lean(image, x1 - 34, y + 132, cap["figure"], "figure", 132, B.WHITE, anchor="r", width=230,
                  texture=B.ice(240, 170, F.WHITE_ICE, cell=80, seed=4))
    B.lean(image, x1 - 40, y + 178, cap["unit"], "name", 40, B.bright(colour, 150), anchor="r", width=230)
    first, _, last = cap["name"].upper().rpartition(" ")
    room = x1 - x0 - 34 - used - 60
    if first:
        B.lean(image, x0 + 46, y + 56, first, "name", 40, B.STRIP, width=room)
    B.lean(image, x0 + 34, y + 116, last, "figure", 66, B.WHITE, width=room, floor=.45)
    B.lean(image, x0 + 28, y + 156, who.code, "name", 38, B.STRIP, width=room)
    B.write(image, x0 + 26, y + 194, cap["line"], "text", 30, B.SOFT, width=x1 - x0 - 34 - max(used, 170) - 50)
    y += WHO + 8
    for place, (name, side, value) in enumerate(cap["next"], 2):
        B.bar(image, x0 + 16, y, x1 - 16, y + ROW - 8, F.PLATE, slip=14)
        B.bar(image, x0 + 16, y, x0 + 28, y + ROW - 8, B.bright(side.colour, 90), slip=14)
        B.lean(image, x0 + 62, y + 45, place, "figure", 38, B.STRIP, anchor="m")
        got = B.lean(image, x1 - 40, y + 47, value, "figure", 46, B.WHITE, anchor="r")
        code = B.write(image, x1 - 62 - max(got, 74), y + 43, side.code, "text", 30, B.SOFT, anchor="rs")
        B.write(image, x0 + 92, y + 46, name.upper(), "name", 44, B.WHITE, width=x1 - 62 - max(got, 74) - code - 22 - x0 - 92)
        y += ROW


def draw(view):
    caps = view["caps"]
    chasing = max(len(cap["next"]) for cap in caps)
    image = F.ground(HEAD + NAME + STAGE + WHO + 8 + ROW * chasing + 6 + FOOT)
    x = 24 + B.mark(image, 24, 14, 98)
    B.lean(image, x + 40, 88, view["title"], "figure", 76, B.WHITE, width=560)
    B.lean(image, W - 34, 82, view["when"], "name", 48, B.STRIP, anchor="r", width=300)
    for (word, colour, _), cap, (x0, x1) in zip(KINDS, caps, ((0, HALF), (HALF, W))):
        _holder(image, x0, x1, word, colour, cap)
    B.shape(image, [(HALF - 4, HEAD), (HALF + 4, HEAD), (HALF + 4, image.height - FOOT), (HALF - 4, image.height - FOOT)], B.WHITE)
    F.white(image, image.height - FOOT, FOOT, view["where"].upper())
    return image


#: word, colour, and the figure that decides it
KINDS = (("ORANGE CAP", ORANGE, "bat_runs"), ("PURPLE CAP", PURPLE, "bowl_wickets"))


def standing(session, tournament_id):
    """The leading run scorers and wicket takers, in the order the season's awards use."""
    from models import TournamentPlayerStats as P
    top = lambda figure, *order: (session.query(P).filter(P.tournament_id == tournament_id, figure > 0)
                                  .order_by(figure.desc(), *order, P.id).limit(1 + CHASING).all())
    return top(P.bat_runs, P.bat_sixes.desc()), top(P.bowl_wickets, P.bowl_runs)


def _line(row, figure):
    if figure == "bat_runs":
        rate = f"SR {row.bat_runs * 100 / row.bat_balls:.0f}" if row.bat_balls else ""
        return "  ·  ".join(filter(None, (f"{row.bat_innings or 0} INNINGS", rate, f"{row.bat_sixes or 0} SIXES")))
    rate = f"ECON {row.bowl_runs * 6 / row.bowl_balls:.2f}" if row.bowl_balls else ""
    return "  ·  ".join(filter(None, (f"{F.overs_of(row.bowl_balls or 0)} OVERS", rate)))


def view_of(session, tour, *, when="", over=False):
    """The drawn values, or None until somebody has a run and somebody a wicket."""
    lists = standing(session, tour.id)
    if not all(lists):
        return None
    sides = {}

    def side(name):
        if name not in sides:
            sides[name] = link.side(session, name, tournament_id=tour.id) if name else B.side("Team")
        return sides[name]
    caps = []
    for (_, _, figure), rows in zip(KINDS, lists):
        best = rows[0]
        caps.append(dict(who=side(best.team_name), name=B.latin(best.name, "Player"), figure=getattr(best, figure), line=_line(best, figure),
                         face=link.portrait(session, player_id=best.player_id, name=best.name),
                         unit="RUNS" if figure == "bat_runs" else "WICKETS" if best.bowl_wickets != 1 else "WICKET",
                         next=[(B.latin(r.name, "Player"), side(r.team_name), getattr(r, figure)) for r in rows[1:]]))
    return dict(caps=caps, title="CAP WINNERS" if over else "CAP HOLDERS", when=when.upper(), where=B.latin(tour.name, "CMU Season 7"))
