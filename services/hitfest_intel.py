"""HitFest 2.0 — live battle intelligence (Topic 22).

Pure and display-only: every line is derived from the committed state and is
**never** fed back into the ball engine, so nothing here manipulates probability.
Lines appear only when genuinely applicable. The achievable ceiling is always
phrased as an explicit *hypothetical* ("up to … if every ball clears the rope")
and notes that extras can extend the innings — never a guaranteed maximum, which
is the pitfall the topic names. Wickets, extras, Street nines and Double Trouble
are accounted for.

Career / all-time context is HitFest-only (passed in by the handler from HitFest
history); HitFest stays isolated — no CMU-career coupling.
"""
from services import hitfest_engine as E
from services import hitfest_arena as A

SIX = 6
FOUR = 4


def _max_ball(s):
    """Largest plausible single-ball score: a Street nine where nines are live,
    otherwise a six. Used only for the clearly-hypothetical ceiling."""
    if (s.get("mode") == "street"):
        return 9
    return SIX


def _best_prior_round(p, s):
    """The manager's best COMPLETED round score (their personal best to beat)."""
    best = 0
    rnd = s.get("round", 0)
    for r in (p.get("rounds") or []):
        if r.get("round", 0) != rnd:                 # exclude the live round
            best = max(best, r.get("runs", 0))
    return best


def _third_total(s):
    """The cumulative total currently holding provisional 3rd place, or None."""
    totals = sorted((E.total(q) for q in (s.get("players") or [])), reverse=True)
    return totals[2] if len(totals) >= 3 else None


def intel_lines(s, p, career=None):
    """Applicable live-intelligence lines for manager ``p`` (most useful first).

    ``career`` (optional) is ``{"sixes": {tg: n}, "best": {tg: r}, "record": R}``
    — HitFest-history tallies as of this battle, for the career-six and all-time
    record lines. Display-only.
    """
    lines = []
    intel = A.lead_intel(s, p)
    k = intel["balls_left"]
    cur_round = A.manager_round_runs(p, s)
    total = E.total(p)
    final_ball = (k == 1)

    # 1. Lead to overtake (overall), with final-ball phrasing when apt.
    if not intel["overall_leads"] and k > 0:
        need = intel["overall_to_overtake"]
        if final_ball:
            lines.append(f"🎯 Final ball: need {need} to take the overall lead.")
        else:
            lines.append(f"🎯 Need {need} from {k} ball{'s' if k != 1 else ''} to take the lead.")

    # 2. Personal-best proximity (this round vs the manager's best prior round).
    best = _best_prior_round(p, s)
    if best > 0 and cur_round < best and k > 0:
        if cur_round + FOUR >= best:
            lines.append(f"🏅 A boundary reaches your personal best ({best}).")
        elif cur_round + SIX == best:
            lines.append(f"🏅 A six will equal your personal best ({best}).")
        elif cur_round + SIX > best:
            lines.append(f"🏅 A six beats your personal best ({best}).")

    # 3. Provisional top-three move (never stated as final).
    third = _third_total(s)
    if third is not None and total < third and total + SIX > third and k > 0:
        shot = "four" if total + FOUR > third else "six"
        lines.append(f"📊 A {shot} moves you into the provisional top three.")

    # 4. Career-six milestone (exactly one six away), HitFest history.
    if career and k > 0:
        career_sixes = (career.get("sixes") or {}).get(str(p["tg"]), 0) + int(p.get("sixes", 0))
        step = 50
        next_milestone = ((career_sixes // step) + 1) * step
        if next_milestone - career_sixes == 1:
            lines.append(f"🚀 One more six reaches {next_milestone} career sixes.")

    # 5. All-time record proximity (HitFest history).
    if career and k > 0:
        record = career.get("record") or 0
        if record and total < record:
            need = record - total + 1               # runs needed to BREAK it
            if 1 <= need <= _max_ball(s):
                lines.append(f"🧨 {need} run{'s' if need != 1 else ''} from breaking the all-time record ({record}).")

    # 6. Hypothetical ceiling — explicitly not guaranteed (extras can extend).
    if k > 0:
        ceiling = k * _max_ball(s)
        word = "nine" if _max_ball(s) == 9 else "six"
        lines.append(f"📈 Up to {ceiling} more off {k} ball{'s' if k != 1 else ''} if every ball is a {word} (extras could extend the innings).")

    return lines


def headline_intel(s, p, career=None):
    """The single most-relevant intel line for the compact card, or ``''``."""
    lines = intel_lines(s, p, career)
    return lines[0] if lines else ""
