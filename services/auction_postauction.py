"""Post-auction report & grades (Phase 5).

Flag ``post_auction``. A **read-only** wrap-up once the auction has finished: a
per-franchise assessment with a **labelled-analytical** grade (A–F derived from
squad strength vs. the field and how well the squad meets its own rules), and a
season recap. It composes the existing squad report (`auction_squad_report`) and
the analytics reads (`auction_analytics`) — no new squad or price maths, and it
never changes auction state.

The grade is **explicitly analytical** — a reading of the numbers, not a verdict
on real-world quality — and the cards say so. It is meaningful only when the
auction is ``STATUS_COMPLETED``; before that each command returns a clear
"still running" note.

Formatters return ``(blocks, html_fallback)``.
"""

from __future__ import annotations

import html
import logging

from services import auction_analytics as AN
from services import auction_service as A
from services import auction_squad_report as SR
from services import rich_message as R
from services import squad_ratings

logger = logging.getLogger(__name__)

# Grade bands over the 0..100 analytical score.
_BANDS = [(85, "A"), (70, "B"), (55, "C"), (40, "D"), (0, "F")]


def _e(text):
    return html.escape(str(text if text is not None else ""))


def _money(season, lakh):
    return A.render_money(int(lakh or 0), getattr(season, "currency_label", None) or "₹")


def is_complete(season):
    return getattr(season, "status", None) == A.STATUS_COMPLETED


def _avg_ovr(data):
    """The squad's average OVR as a float, or None when nothing is rated."""
    raw = (data.get("averages") or {}).get("rating")
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def _letter(score):
    for floor, letter in _BANDS:
        if score >= floor:
            return letter
    return "F"


# ──────────────────────────────────────────────────────────────────────
# Grading — a labelled analytical reading, never a real-quality verdict
# ──────────────────────────────────────────────────────────────────────

def grade_franchise(session, season, team, *, field_avg=None):
    """A dict describing one franchise's analytical grade.

    ``field_avg`` is the mean squad OVR across the auction; pass it in to grade
    a whole field consistently (else it is computed from this team alone, which
    makes ``strength`` neutral).
    """
    data = SR.team_data(session, season, team)
    avg = _avg_ovr(data)
    gaps = data.get("gaps") or []
    warnings = data.get("warnings") or []
    dangers = sum(1 for w in warnings if w.get("level") == "danger")
    needed = int(data.get("needed") or 0)

    # Strength (0..60): the squad's average OVR against the field. With no field
    # to compare to, it sits at the neutral midpoint.
    if avg is None:
        strength = 30
    elif field_avg is None:
        strength = 30
    else:
        delta = avg - field_avg
        strength = 30 + max(-30, min(30, round(delta * 3)))

    # Completeness (0..40): meeting the squad's own rules.
    completeness = 40 - 10 * dangers - 6 * len(gaps) - (6 if needed else 0)
    completeness = max(0, min(40, completeness))

    score = max(0, min(100, strength + completeness))
    letter = _letter(score)

    reasons = []
    if avg is not None:
        reasons.append(f"avg OVR {avg:.1f}")
    if needed:
        reasons.append(f"{needed} short of the minimum squad")
    if gaps:
        reasons.append("needs " + ", ".join(f"{n} {role}" for role, n in gaps))
    if dangers:
        reasons.append(f"{dangers} rule warning(s)")
    if not reasons:
        reasons.append("all rules met")
    return {"team": team, "grade": letter, "score": score, "avg_ovr": avg,
            "count": int(data.get("count") or 0),
            "spend": int(data.get("contract_value") or 0),
            "overseas": int(data.get("overseas") or 0),
            "reasons": reasons, "summary_lines": SR.summary_lines(season, data)}


def _field_avg(grades_avgs):
    vals = [a for a in grades_avgs if a is not None]
    return (sum(vals) / len(vals)) if vals else None


def grade_all(session, season):
    """Every franchise graded against the shared field average, best first."""
    teams = A.franchises(session, season.id)
    # One pass for the field average, then grade each against it.
    avgs = []
    for team in teams:
        data = SR.team_data(session, season, team)
        avgs.append(_avg_ovr(data))
    field = _field_avg(avgs)
    graded = [grade_franchise(session, season, team, field_avg=field)
              for team in teams]
    graded.sort(key=lambda g: (-g["score"], -(g["avg_ovr"] or 0), g["team"].name))
    return graded


# ──────────────────────────────────────────────────────────────────────
# Formatters — (blocks, html_fallback)
# ──────────────────────────────────────────────────────────────────────

_STILL_RUNNING = ("The auction is still running — grades and the recap are "
                  "ready once it has finished.")


def _running_note(season, title):
    return ([R.heading(title, 3), R.paragraph(_STILL_RUNNING)],
            f"{title}\n\n{_STILL_RUNNING}")


def grades_block(session, season):
    """``/agrades`` — an analytical A–F grade per franchise."""
    title = f"🎓 {season.name} — franchise grades"
    if not is_complete(season):
        return _running_note(season, title)
    graded = grade_all(session, season)
    if not graded:
        note = "No franchises to grade."
        return [R.heading(title, 3), R.paragraph(note)], f"{title}\n\n{note}"

    blocks = [R.heading(title, 2)]
    html_lines = [f"🎓 <b>{_e(season.name)}</b> — franchise grades"]
    cells = [[R.cell("Team", header=True), R.cell("Grade", header=True),
              R.cell("OVR", header=True), R.cell("Squad", header=True),
              R.cell("Spent", header=True)]]
    for g in graded:
        ovr = f"{g['avg_ovr']:.1f}" if g["avg_ovr"] is not None else "—"
        cells.append([R.cell(g["team"].name), R.cell(g["grade"]), R.cell(ovr),
                      R.cell(str(g["count"])), R.cell(_money(season, g["spend"]))])
        html_lines.append(f"• <b>{_e(g['team'].name)}</b> — grade <b>{g['grade']}</b> "
                          f"(OVR {ovr}; {'; '.join(_e(r) for r in g['reasons'])})")
    blocks.append(R.table(cells, caption="Analytical grades"))
    foot = ("An analytical reading of squad strength vs. the field and the "
            "auction's own rules — not a verdict on real quality.")
    blocks.append(R.footer(foot))
    html_lines += ["", f"<i>{foot}</i>"]
    return blocks, "\n".join(html_lines)


def recap_block(session, season):
    """``/arecap`` — the season wrap-up: spend, headline buys, each squad."""
    title = f"🏁 {season.name} — auction recap"
    if not is_complete(season):
        return _running_note(season, title)

    board = AN.spend_leaderboard(session, season)
    dear = AN.most_expensive(session, season, n=3)
    sold = AN._sold(session, season)
    total_spent = sum(r["spent"] for r in board)

    blocks = [R.heading(title, 2)]
    html_lines = [f"🏁 <b>{_e(season.name)}</b> — auction recap"]

    lead = (f"{len(sold)} players sold for {_money(season, total_spent)} across "
            f"{len(board)} franchises.")
    blocks.append(R.paragraph(lead))
    html_lines += ["", lead]

    if dear:
        cells = [[R.cell("Top buys", header=True), R.cell("Franchise", header=True),
                  R.cell("Price", header=True)]]
        html_lines += ["", "💎 <b>Headline buys</b>"]
        for r in dear:
            cells.append([R.cell(r["name"]), R.cell(r["franchise"]),
                          R.cell(_money(season, r["price"]))])
            html_lines.append(f"• {_e(r['name'])} ({_e(r['franchise'])}) — "
                              f"{_e(_money(season, r['price']))}")
        blocks.append(R.table(cells, caption="Headline buys"))

    if board:
        cells = [[R.cell("Franchise", header=True), R.cell("Spent", header=True),
                  R.cell("Squad", header=True)]]
        html_lines += ["", "💸 <b>By franchise</b>"]
        for r in board:
            cells.append([R.cell(r["name"]), R.cell(_money(season, r["spent"])),
                          R.cell(str(r["squad"]))])
            html_lines.append(f"• {_e(r['name'])}: {_e(_money(season, r['spent']))} "
                              f"· {r['squad']} players")
        blocks.append(R.table(cells, caption="Spend by franchise"))

    blocks.append(R.footer("A read of this auction's own completed records."))
    html_lines += ["", "<i>A read of this auction's own completed records.</i>"]
    return blocks, "\n".join(html_lines)
