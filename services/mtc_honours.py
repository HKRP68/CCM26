"""The Honours Board: great Test innings and spells, kept forever by ground.

The marks scale with the format (``mtest_rules``), because a side averages about
35 runs in a Mini Test innings. A true hundred or five-for is gold anywhere.
"""

from services import mtest_rules as R


def earned(state):
    """Honours in a finished match, as plain dicts. Pure."""
    f, out = R.spec(state["fmt"]), []
    for inn in state["archive"]:
        bat, bowl = state["teams"][inn["bat"]], state["teams"][inn["bowl"]]
        for kind, team, opponent, xi, stats in (
                ("bat", bat, bowl, inn["batting_order"], inn["bat_stats"]),
                ("bowl", bowl, bat, inn["bowl_xi"], inn["bowl_stats"])):
            for p in xi:
                s = stats.get(str(p["roster_id"])) or {}
                figure = int(s.get("runs" if kind == "bat" else "wickets") or 0)
                if figure < f["honour_runs" if kind == "bat" else "honour_wickets"]:
                    continue
                out.append(dict(
                    innings=inn["n"], kind=kind, player_name=str(p["name"])[:150],
                    user_id=team["user_id"], opponent=str(opponent["name"])[:100],
                    figure=figure, detail=int(s.get("balls" if kind == "bat" else "runs") or 0),
                    not_out=kind == "bat" and not s.get("out"),
                    gold=figure >= (100 if kind == "bat" else 5)))
    return out


def figures(h):
    """``62* (28)`` or ``4/11`` for a row or an :func:`earned` dict."""
    get = h.get if isinstance(h, dict) else lambda k: getattr(h, k)
    if get("kind") == "bat":
        return f"{get('figure')}{'*' if get('not_out') else ''} ({get('detail')})"
    return f"{get('figure')}/{get('detail')}"


def record(session, match_id, state):
    """Write the match's honours. Returns the lines for the result card."""
    from models import MtcHonour
    ground = str(state.get("stadium") or "Neutral Venue")[:120]
    lines = []
    for h in earned(state):
        session.add(MtcHonour(match_id=match_id, ground=ground, fmt=state["fmt"], **h))
        lines.append(f"{'🥇 ' if h['gold'] else ''}{h['player_name']} {figures(h)} "
                     f"joins the Honours Board at {ground}")
    session.flush()
    return lines


def grounds(session, limit=12):
    """``[(ground, honours)]``, most decorated first."""
    from sqlalchemy import func
    from models import MtcHonour
    count = func.count(MtcHonour.id)
    return [tuple(r) for r in session.query(MtcHonour.ground, count)
            .group_by(MtcHonour.ground).order_by(count.desc(), MtcHonour.ground).limit(limit)]


def find_ground(session, text):
    """The board whose name matches ``text``: exact first, then containing it."""
    names = [g for g, _ in grounds(session, limit=1000)]
    want = text.strip().lower()
    return (next((g for g in names if g.lower() == want), None)
            or next((g for g in names if want in g.lower()), None))


def board(session, ground, kind, limit=8):
    """One side of a ground's board: gold first, then the biggest figures."""
    from models import MtcHonour as H
    return (session.query(H).filter(H.ground == ground, H.kind == kind)
            .order_by(H.gold.desc(), H.figure.desc(), H.detail.asc(), H.id.asc())
            .limit(limit).all())
