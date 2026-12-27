"""Read-only, paginated Management room for /ctour, with rich and HTML twins."""
from html import escape
from math import ceil
from services import rich_message as R
from services import cl_tournament_view as V
from services import tournament_service, tournament_dynamics as TD
from services import tournament_dynamics_config as C
from services.tournament_webapp import _team_dynamics_payload

PAGE_SIZE = 5
SORTS = {"morale": "Morale", "unity": "Unity", "cpi": "CPI",
         "momentum": "Momentum", "reputation": "Reputation", "fans": "Fans"}


def _text(value):
    return "—" if value is None else str(value)


def _signed(value):
    return f"{value:+d}"


def load(session, tour, viewer=None, page=1, metric="morale", team_id=None):
    """Only tournament-scoped rows; rank unknown club stats last."""
    metric = metric if metric in SORTS else "morale"
    data = {"enabled": TD.is_enabled(session, tour.id), "metric": metric,
            "page": 1, "pages": 1, "rows": [], "selected": None, "count": 0}
    if not data["enabled"]:
        return data
    data["power"] = bool(C.get_config(session)["match_power_enabled"])
    rows = []
    for team in V.teams(session, tour.id):
        row = _team_dynamics_payload(session, team)
        row.update(id=team.id, name=team.name or "Team",
                   challenge_team_id=team.challenge_team_id,
                   mine=viewer is not None and tournament_service.is_team_member(team, viewer),
                   form=" ".join(reversed(V.team_form(session, tour.id, team.id))))
        rows.append(row)
    rows.sort(key=lambda r: (r[metric] is None, -(r[metric] or 0), r["name"].casefold(), r["id"]))
    for index, row in enumerate(rows, 1):
        row["rank"] = index
    pages = max(1, ceil(len(rows) / PAGE_SIZE))
    page = max(1, min(int(page or 1), pages))
    data.update(page=page, pages=pages, count=len(rows),
                rows=rows[(page-1)*PAGE_SIZE:page*PAGE_SIZE],
                selected=next((r for r in rows if r["id"] == team_id), None))
    # Detailed captain history is fetched only for teams shown on this page.
    from models import CaptainMatchPerformance, ChallengeTeam
    from services.captain_broadcast_branding import designated_captain
    visible = data["rows"] + ([data["selected"]] if data["selected"] else [])
    for row in visible:
        perf = (session.query(CaptainMatchPerformance)
                .filter_by(tournament_team_id=row["id"], evidence_available=True)
                .order_by(CaptainMatchPerformance.seq.desc(), CaptainMatchPerformance.id.desc())
                .limit(5).all())
        franchise = session.get(ChallengeTeam, row["challenge_team_id"]) if row["challenge_team_id"] else None
        captain = designated_captain(session, franchise)
        row["designated_captain"] = captain.name if captain else None
        row["captain"] = perf[0].captain_name if perf else None
        row["captain_scores"] = " · ".join(str(round(p.contribution_norm)) for p in reversed(perf))
        row["modifier"] = TD._small_team_nudge(row["morale"], row["unity"], C.match_power(C.get_config(session), tour.dynamics_strength))
    return data


def _name(row):
    return row["name"] + (" ★" if row["mine"] else "")


def _lines(row, power):
    review = row["last_review"]
    return [
        ("🔥 Morale", f'{V._dyn_meter(row["morale"])} {row["morale"]}/100 · {V._morale_word(row["morale"])}'),
        ("🤝 Unity", f'{V._dyn_meter(row["unity"])} {row["unity"]}/100 · {V._unity_word(row["unity"])}'),
        ("🧠 CPI", f'{row["cpi"]}/100 · {V._cpi_word(row["cpi"])}'),
        ("📈 Momentum", V._momentum_text(row["momentum"])),
        ("⭐ Reputation", f'{_text(row["reputation"])} · {row["reputation_tier"] or "—"}'),
        ("👥 Fans", V._fans_text(row["fans"])),
        ("🏏 Recent form", row["form"] or "No results yet"),
        ("👑 Designated captain (Challenge Data)", row["designated_captain"] or "Not designated"),
        ("🏏 Last recorded captain", row["captain"] or "No match performance recorded yet"),
        ("📊 Captain contribution (last 5)", row["captain_scores"] or "—"),
        ("⚡ Morale + unity rating nudge", f'{row["modifier"]:+.2f}' if power else "Off"),
        ("📝 Captain review", (f'{review["score"]}/100 · {review["summary"] or ""}'
                               if review and review["evidence_available"] and review["score"] is not None
                               else "No live tactical review available")),
    ]


def _legend(power):
    return ("M = Morale · U = Unity · CPI = Captain Performance Index · Mom = Momentum. "
            "★ = your team. Reputation, fans and campaign momentum are prestige/reporting only. "
            + ("Match effects on." if power else "Tracking only — match effects off."))


def html(tour, data):
    head = f'📊 <b>{escape(tour.name)}</b> — Team Management'
    if not data["enabled"]:
        return head + "\n\nThe advanced team-management system is off for this tournament right now."
    if not data["rows"]:
        return head + "\n\nNo teams yet."
    selected = data["selected"]
    if selected:
        out = [head, f'<b>{escape(_name(selected))}</b>']
        out.extend(f'<b>{escape(k)}</b>: {escape(v)}' for k,v in _lines(selected, data["power"]))
        return "\n".join(out) + "\n\n" + escape(_legend(data["power"]))
    out = [head, f'<b>Sorted by {SORTS[data["metric"]]}</b> · Page {data["page"]}/{data["pages"]}',
           "<code> #   M   U CPI  Mom</code>"]
    for row in data["rows"]:
        line = f'{row["rank"]:2d} {row["morale"]:3d} {row["unity"]:3d} {row["cpi"]:3d} {row["momentum"]:+4d}'
        out.extend([f'<b>{escape(_name(row))}</b>', f'<code>{line}</code>',
                    f'⭐ {_text(row["reputation"])} · 👥 {V._fans_text(row["fans"])}'])
    out.extend(["", escape(_legend(data["power"])), "Tap a team below to expand its profile."])
    return "\n".join(out)


def blocks(tour, data):
    result = [R.heading(f"📊 {tour.name}", size=2), R.paragraph(R.bold("Team Management"))]
    if not data["enabled"]:
        return result + [R.paragraph("The advanced team-management system is off for this tournament right now.")]
    if not data["rows"]:
        return result + [R.paragraph("No teams yet.")]
    if data["selected"]:
        row = data["selected"]
        result.append(R.heading(_name(row), size=3))
        result.extend(R.paragraph([R.bold(k), ": ", v]) for k,v in _lines(row,data["power"]))
    else:
        result.append(R.paragraph(f'Sorted by {SORTS[data["metric"]]} · Page {data["page"]}/{data["pages"]} · {data["count"]} teams'))
        labels = ("#", "Team", "M", "U", "CPI", "Mom", "Rep", "Fans")
        cells = [[R.cell(R.bold(label), header=True) for label in labels]]
        for row in data["rows"]:
            values = (row["rank"], _name(row), row["morale"], row["unity"], row["cpi"],
                      _signed(row["momentum"]), _text(row["reputation"]), V._fans_text(row["fans"]))
            cells.append([R.cell(str(v), align="left" if i == 1 else "right") for i,v in enumerate(values)])
        result.append(R.table(cells, bordered=True, striped=True, compact=True))
        result.append(R.heading("Expand a team", size=3))
        for row in data["rows"]:
            result.append(R.details(R.bold(_name(row)),
                          [R.paragraph([R.bold(k), ": ", v]) for k,v in _lines(row,data["power"])]))
    result.append(R.paragraph(R.italic(_legend(data["power"]))))
    return result


def keyboard(tour, data, base):
    from telegram import InlineKeyboardButton as B, InlineKeyboardMarkup
    rows = [list(row) for row in base.inline_keyboard]
    if not data["enabled"] or not data["rows"]:
        return base
    page, metric = data["page"], data["metric"]
    def btn(label, p=page, m=metric, team=0):
        return B(label, callback_data=f"ctv_management_{tour.id}_{p}_{m}_{team}")
    if data["selected"]:
        rows.insert(0,[btn("◀ Back to management table")])
    else:
        teams = [btn(("★ " if r["mine"] else "") + r["name"][:40] + " ▸", team=r["id"]) for r in data["rows"]]
        sort = [btn(("● " if key == metric else "") + name, 1, key) for key,name in SORTS.items()]
        nav = []
        if page > 1:
            nav.append(btn("◀ Previous", page-1))
        nav.append(btn(f"↻ {page}/{data['pages']}"))
        if page < data["pages"]:
            nav.append(btn("Next ▶",page+1))
        rows = [teams[i:i+2] for i in range(0,len(teams),2)] + [nav] + [sort[i:i+3] for i in range(0,len(sort),3)] + rows
    return InlineKeyboardMarkup(rows)
