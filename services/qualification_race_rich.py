"""Native Telegram Rich Text layout for /ctqual.

Pure presentation of the shared race payload. Controls stay in the external
InlineKeyboardMarkup; native details only collapse/expand static content.
"""
import logging

from services import rich_message as R

logger = logging.getLogger(__name__)
STATUS = {
    "Qualified": "✅",
    "Controls own fate": "🎯",
    "Needs other results": "🤝",
    "Eliminated": "❌",
    "Still open": "⏳",
}


def _table(headers, rows, *, caption=None, right=(), center=()):
    def align(i):
        return "center" if i in center else "right" if i in right else "left"
    cells = [[R.cell(R.bold(h), header=True, align=align(i))
              for i, h in enumerate(headers)]]
    cells.extend([R.cell(value, align=align(i)) for i, value in enumerate(row)]
                 for row in rows)
    return R.table(cells, bordered=True, striped=True, compact=True, caption=caption)


def _points(value):
    return "—" if value is None else f"{value:g}"


def _short(row):
    return (row.get("short_name") or row["name"])[:18]


def _standings(data):
    selected = (data.get("detail") or {}).get("team", {}).get("id")
    cutoffs = {n for _, n in data["cutoffs"]}
    rows = []
    for row in data["table"][:20]:
        team = _short(row)
        name = R.bold("● " + team) if row["id"] == selected else team
        rank = str(row["rank"])
        if row["rank"] in cutoffs:
            rank = R.bold(rank)
        rows.append([rank, name, str(row["played"]), str(row["won"]),
                     str(row["lost"]), f"{row['tied']}/{row['no_result']}",
                     R.bold(_points(row["points"])), _points(row["max_points"]),
                     f"{row['nrr']:+.3f}"])
    return _table(("#", "TEAM", "P", "W", "L", "T/NR", "PTS", "MAX", "NRR"),
                  rows, right=(2,3,4,5,6,7,8), center=(0,))


def _names(data):
    return {row["id"]: _short(row) for row in data["table"]}


def _outcome(fixture, outcome, names):
    if outcome in ("team1", "team2"):
        return names.get(fixture[outcome], "TBD") + " win"
    return "Tie" if outcome == "tie" else "No result"


def _expanded(data):
    detail = data["detail"]
    team = detail["team"]
    names = _names(data)
    fixtures = {f["id"]: f for f in data["fixture_rows"]}
    blocks = [R.heading(team["name"], size=3),
              R.paragraph([R.bold(f"#{team['rank']}"), "  ·  ",
                           R.bold(f"{_points(team['points'])} pts"), "  ·  ",
                           f"Max {_points(team['max_points'])}  ·  {team['remaining']} left  ·  ",
                           f"NRR {team['nrr']:+.3f}"])]
    # The takeaway stays above the collapsible sections.
    if not detail["cutoffs"]:
        blocks.append(R.paragraph(R.italic("No supported cutoff is confirmed.")))
    for c in detail["cutoffs"]:
        status = c["status"]
        blocks.append(R.paragraph([R.bold(f"Top {c['cutoff']} · {c['label']}"),
                                   "\n", R.bold(f"{STATUS.get(status, '⏳')} {status}")]))
        if c.get("best") is not None:
            blocks.append(R.paragraph(f"Final rank bounds: {c['best']}–{c['worst']}"))
        wins = c.get("wins")
        if wins is not None and wins > 0:
            blocks.append(R.paragraph([R.bold(f"{wins} more win{'s' if wins != 1 else ''}"),
                                       " guarantee this cutoff regardless of rival results."]))
        if c.get("method"):
            blocks.append(R.footer(c["method"]))
    blocks.append(R.paragraph([R.bold("NRR · "), "Equal points may need the configured ",
                               "tiebreakers. Unknown scorecards stay unresolved. ",
                               "Use What If in the Mini App for conditional score targets."]))
    paths = []
    for c in detail["cutoffs"]:
        options = [p for p in c.get("paths", []) if p]
        if not options:
            continue
        paths.append(R.heading(f"Top {c['cutoff']} · {c['label']}", size=4))
        for index, path in enumerate(options[:3]):
            runs = [R.bold("OR"), "\n"] if index else []
            for i, condition in enumerate(path):
                if i:
                    runs.extend(["\n", R.bold("AND"), "  "])
                f = fixtures[condition["fixture_id"]]
                runs.append(f"M{f['match_no']} · {_outcome(f, condition['outcome'], names)}")
            paths.append(R.paragraph(runs))
    if paths:
        paths.append(R.footer("Each path is sufficient; alternatives are not exhaustive."))
        blocks.append(R.details(R.bold("🎯 What we need · verified paths"), paths, is_open=True))

    own = {f["id"] for f in detail["fixtures"]}
    for title, cases, limit in (
        ("🏏 Our possible results", [r for r in detail["rivals"] if r["fixture_id"] in own], 4),
        ("🤝 Who to support", [r for r in detail["rivals"] if r["fixture_id"] not in own], 6),
    ):
        if not cases:
            if title.startswith("🤝"):
                blocks.append(R.paragraph(R.italic("No rival result with a changed point-rank bound was identified.")))
            continue
        sub = []
        for r in cases[:limit]:
            f = fixtures[r["fixture_id"]]
            sub.append(R.paragraph([R.bold(f"M{f['match_no']} · {r['fixture']}"), f" · {r['cutoff']}"]))
            sub.append(_table(("RESULT", "RANK", "STATUS"),
                [[_outcome(f, c["outcome"], names), f"{c['best']}–{c['worst']}", c["status"]]
                 for c in r["cases"]], center=(1,)))
            if len(r["helpful"]) < len(r["cases"]):
                sub.append(R.paragraph([R.bold("Better bounds: "),
                     " OR ".join(_outcome(f, o, names) for o in r["helpful"])]))
        if len(cases) > limit:
            sub.append(R.footer(f"{len(cases)-limit} more cutoff/fixture scenarios in the Mini App."))
        sub.append(R.footer("Rank bounds are conditional, not predicted match results."))
        blocks.append(R.details(R.bold(f"{title} ({len(cases)})"), sub))

    if detail["fixtures"]:
        rows = []
        for f in detail["fixtures"][:24]:
            other = f["team2"] if f["team1"] == team["id"] else f["team1"]
            rows.append([f"M{f['match_no']}", names.get(other, "TBD"),
                         "● Live" if f["status"] == "live" else "Remaining"])
        sub = [_table(("MATCH", "OPPONENT", "STATUS"), rows)]
        if len(detail["fixtures"]) > 24:
            sub.append(R.footer("Full fixture list in the Mini App."))
        blocks.append(R.details(R.bold(f"🗓 Remaining fixtures ({team['remaining']})"), sub))
    return blocks


def _live(data):
    live = data.get("live") or []
    if not live:
        return []
    blocks = [R.heading("● Live projection", size=4),
              R.paragraph(R.italic("Not an official result."))]
    cases = (data.get("detail") or {}).get("rivals", [])
    names = _names(data)
    fixtures = {f["id"]: f for f in data["fixture_rows"]}
    for row in live[:3]:
        blocks.append(R.paragraph([R.bold(f"{row.get('batting') or 'Batting'} "
                          f"{row.get('runs')}/{row.get('wickets')}"),
                          f" · {row.get('overs', '—')} overs"]))
        info = []
        if row.get("target") is not None:
            info.append(f"Target {row['target']}")
        if row.get("legal_balls_remaining") is not None:
            info.append(f"{row['legal_balls_remaining']} legal balls left")
        if info:
            blocks.append(R.paragraph(" · ".join(info)))
        f = fixtures.get(row["fixture_id"])
        if f:
            for case in [x for x in cases if x["fixture_id"] == row["fixture_id"]][:2]:
                blocks.append(R.paragraph([R.bold(case["cutoff"] + ": "),
                    " · ".join(f"If {_outcome(f, c['outcome'], names)} → {c['best']}–{c['worst']}"
                               for c in case["cases"][:2])]))
    if len(live) > 3:
        blocks.append(R.footer(f"{len(live)-3} more live matches in the Mini App."))
    return blocks


def blocks(data, picker=False):
    """Build explicit native blocks; never infer layout from padded HTML."""
    try:
        result = [R.heading("🏁 Qualification Race", size=2),
                  R.paragraph([R.bold(data["name"]), " · ", data["stage"]]),
                  R.paragraph(" · ".join(f"Top {n} → {label}" for label, n in data["cutoffs"])
                              or "Configured qualification path unavailable.")]
        if data.get("reason"):
            result.append(R.paragraph(R.italic(data["reason"])))
        # Expanded team status comes before the table on mobile.
        if data.get("detail"):
            expanded = _expanded(data)
            # Put live and table before lengthy collapsed sections, but keep
            # the selected team's headline and key conclusions at the top.
            first = next((i for i, b in enumerate(expanded) if b["type"] == "details"), len(expanded))
            result.extend(expanded[:first])
            result.extend(_live(data))
            result.append(R.details(R.bold("📊 Official standings"), [_standings(data)]))
            result.extend(expanded[first:])
        else:
            result.append(_standings(data))
            result.extend(_live(data))
            result.append(R.paragraph("Select the matching team below." if picker else
                                      "Select any team below to view its qualification paths."))
        if len(data["table"]) > 20:
            result.append(R.footer("First 20 teams shown; every team remains selectable."))
        result.append(R.footer("PTS = official · MAX = highest attainable · T/NR = ties / no-results"))
        result.append(R.footer(f"Official snapshot · {data['updated'][:19]} UTC"))
        return result
    except Exception:
        logger.exception("Could not build native qualification race blocks")
        return None


def picker_blocks(title, text):
    return [R.heading("🏁 Qualification Race", size=2), R.heading(title, size=3), R.paragraph(text)]


def closed_blocks():
    return [R.heading("🏁 Qualification Race", size=2), R.paragraph("Qualification Race closed.")]
