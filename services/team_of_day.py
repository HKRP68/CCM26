"""Team of the Day: the best eleven of a match day, posted after its results.

The same points and the same eleven (one keeper, four batters, two all-rounders,
four bowlers) as the Team of the Tournament, from one day only. Its captain is
the Player of the Day of the results picture, so the two never disagree.
"""
from html import escape
from types import SimpleNamespace

from models import TournamentMatch, TournamentTeam
from services import match_days, team_of_tournament as TT

ROLES = {"bat": "🏏", "wk": "🧤", "ar": "⚡", "bowl": "🎯"}


def pick(session, tour, day):
    """``[SimpleNamespace(row, player, role, captain)]``: eleven, or nobody when fewer have played."""
    from services.tournament_recap import impact
    ids = {f.id for f in match_days.fixtures(session, tour, TournamentMatch.match_day == day.day_no, TournamentMatch.status == "completed")}
    rows = [SimpleNamespace(**dict(r, team_name=r["team"])) for r in impact(session, tour, ids)] if ids else []
    rows.sort(key=lambda r: -r.points)
    xi = TT.choose(session, rows)
    return xi if len(xi) == 11 else []


def crowd_of(xi):
    """``(team, how many)`` of the team with most players in it, or None when no team stands out."""
    count = {}
    for c in xi:
        count[c.row.team_name] = count.get(c.row.team_name, 0) + 1
    most = sorted(count.items(), key=lambda kv: -kv[1])
    return most[0] if most and most[0][1] > 2 and (len(most) == 1 or most[0][1] > most[1][1]) else None


def caption(session, tour, day, xi):
    short = {t.name: t.short_name or t.name for t in session.query(TournamentTeam).filter_by(tournament_id=tour.id)}
    lead, best = next(c for c in xi if c.captain), crowd_of(xi)
    out = [f"🌟 <b>Team of the Day {day.day_no}</b> · {escape(tour.name or '')}", ""]
    out += [f"{ROLES[c.role]} {escape(c.row.name or 'Player')}{' (C)' if c.captain else ''} <i>{escape(short.get(c.row.team_name, c.row.team_name or ''))}</i> {escape(' & '.join(c.row.bits))}" for c in xi]
    out += ["", f"👑 Player of the Day: <b>{escape(lead.row.name or 'Player')}</b>, {round(lead.row.points)} points"]
    if best:
        out.append(f"💪 Most players in it: {escape(best[0] or '')}, {best[1]}")
    return "\n".join(out)


def picture(session, tour, day, xi):
    from services.s7 import eleven
    return eleven.picture(session, tour, day, xi) or TT.render_image(tour, xi, f"TEAM OF THE DAY {day.day_no}")


def posts(session, tour, day):
    from services.tournament_watch import Post
    if not tour.news_chat:
        return []
    xi = pick(session, tour, day)
    return [Post(chat_id=tour.news_chat, text=caption(session, tour, day, xi), photo=picture(session, tour, day, xi), kind="team_of_day")] if xi else []
