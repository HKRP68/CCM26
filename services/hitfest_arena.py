"""HitFest 2.0 — LIVE BATTLE CENTRE view-model (Topic 15).

Pure: no Telegram, no database, no state mutation. Every number the broadcast
renderer shows is computed here from ONE battle snapshot (``state`` at a single
authoritative revision), so the native rich blocks and the HTML fallback always
read identical figures. The engine's aggregation helpers (``total``,
``batter_totals``, ``bowling_figures``, ``round_bowler``, ``next_delivery``) are
read-only inputs; this module never changes scoring or probabilities.

Scoreboard model (Topic 15.3):
  * Round innings score = runs/wickets in cricket over notation (``0.4`` = four
    legal balls). Wickets reset each round.
  * Manager total aggregates completed rounds + current runs (``E.total``).
  * Previous-rounds total = rounds strictly before the current round index, so
    ``previous + round == total`` holds mid-innings (the 62 + 24 = 86 example).
  * The six legal-ball slots use an unambiguous legend; wides/no-balls show in
    chronological position WITHOUT consuming a legal slot; ``○`` = unplayed.
"""
from services import hitfest_engine as E

# Legal-ball legend (Topic 15.3). Extras (WD/NB) are rendered separately and do
# not occupy a legal slot; ``○`` marks an unplayed legal ball.
UNPLAYED = "○"
BOUNDARY_WORD = {"4": "four", "6": "six", "9": "nine"}
BOUNDARY_PLURAL = {"4": "FOURS", "6": "SIXES", "9": "NINES"}
BOUNDARY_EMOJI = {"4": "🏏", "6": "💥", "9": "🎆"}


def ruleset(s):
    """Human ruleset label (Classic/Street); length is independent of it."""
    return (s.get("mode") or "classic").title()


def is_one_over_classic(s):
    """A single-round Classic game hides round totals and Street bonus data."""
    return int(s.get("overs", 1)) == 1 and (s.get("mode") or "classic") == "classic"


def over_notation(legal):
    """``0.4`` style over.ball notation for a count of legal balls."""
    legal = max(0, int(legal or 0))
    return f"{legal // 6}.{legal % 6}"


def _active_player(s):
    players = s.get("players") or []
    idx = s.get("index", 0)
    return players[idx] if 0 <= idx < len(players) else None


def manager_round_runs(p, s):
    """Runs a manager has in the CURRENT round: the live innings for the batting
    manager, the recorded round summary for one who has already batted it, else
    0 (not yet batted this round)."""
    rnd = s.get("round", 0)
    if p is _active_player(s) and s.get("innings") is not None:
        return s["innings"]["runs"]
    for r in (p.get("rounds") or []):
        if r.get("round", 0) == rnd:
            return r.get("runs", 0)
    return 0


def round_scores(s):
    """``{tg: {prev, round, total}}`` — previous-rounds, current-round and
    cumulative totals, with ``prev + round == total`` for the live manager."""
    rnd = s.get("round", 0)
    out = {}
    for p in (s.get("players") or []):
        prev = sum(r.get("runs", 0) for r in (p.get("rounds") or [])
                   if r.get("round", 0) < rnd)
        prev += p.get("bonus", 0) - sum(r.get("adjustment", 0) for r in p.get("rounds", []) if r.get("round") == rnd)
        out[p["tg"]] = dict(prev=prev, round=manager_round_runs(p, s),
                            total=E.total(p))
    return out


def round_best(s):
    """``(name, runs)`` of the best score in the CURRENT round, or ``("—", 0)``."""
    best = None
    for p in (s.get("players") or []):
        r = manager_round_runs(p, s)
        if best is None or r > best[1]:
            best = (p["name"], r)
    return best or ("—", 0)


def overall_leader(s):
    """``(name, total)`` of the cumulative leader, or ``("—", 0)``."""
    best = None
    for p in (s.get("players") or []):
        t = E.total(p)
        if best is None or t > best[1]:
            best = (p["name"], t)
    return best or ("—", 0)


def lead_intel(s, p):
    """Round vs overall lead picture for manager ``p`` (kept distinct, Topic 15.5).

    ``*_to_overtake`` is the runs needed to go clear of the best OTHER manager
    (round and overall separately); ``balls_left`` is legal balls remaining in
    the innings. Never asserts a win and never caps a total at 36 — extras and
    Street rules allow more.
    """
    inn = s.get("innings")
    my_round = manager_round_runs(p, s)
    my_total = E.total(p)
    others = [q for q in (s.get("players") or []) if q is not p]
    r_best = max((manager_round_runs(q, s) for q in others), default=0)
    o_best = max((E.total(q) for q in others), default=0)
    return dict(
        balls_left=max(0, E.LEGAL_BALLS - (inn["legal"] if inn else 0)),
        round_to_overtake=max(0, r_best - my_round + 1),
        overall_to_overtake=max(0, o_best - my_total + 1),
        round_leads=my_round >= r_best,
        overall_leads=my_total >= o_best,
    )


def lead_line(s, p):
    """Compact first-screen lead intelligence string, e.g.
    ``Round lead: 7 off 2 · Overall lead: 9 off 2`` (or ``leads`` when top)."""
    intel = lead_intel(s, p)
    k = intel["balls_left"]

    def part(label, need, leads):
        if leads and need == 0:
            return f"{label}: leads"
        return f"{label}: {need} off {k}"
    return f'{part("Round lead", intel["round_to_overtake"], intel["round_leads"])}' \
           f' · {part("Overall lead", intel["overall_to_overtake"], intel["overall_leads"])}'


def _legal_glyph(d):
    o = d.get("outcome")
    if o == "wicket":
        g = "W"
    elif o == "lb":                       # leg bye — a legal ball, runs off the body
        g = f'LB{d.get("runs", 0)}'
    else:
        r = d.get("runs", 0)
        g = {0: "0", 4: "4", 6: "6", 9: "9"}.get(r, str(r))
    return g + ("ᵃ" if d.get("auto") else "")


def _extra_glyph(d):
    o = d.get("outcome")
    base = "WD" if o == "wide" else "NB" if o == "noball" else str(o).upper()
    runs = d.get("runs", 0)
    if runs > 1:                          # penalty 1 + runs off the delivery
        base += f"+{runs - 1}"
    return base + ("ᵃ" if d.get("auto") else "")


def timeline_parts(s):
    """The over strip: one glyph per committed delivery in chronological order,
    extras shown in place without consuming a slot, padded with ``○`` to the six
    legal slots (Topic 15.3)."""
    parts, legal = [], 0
    for d in (s.get("over") or []):
        if d.get("legal"):
            parts.append(_legal_glyph(d))
            legal += 1
        else:
            parts.append(_extra_glyph(d))
    parts += [UNPLAYED] * max(0, E.LEGAL_BALLS - legal)
    return parts


def timeline(s):
    return " · ".join(timeline_parts(s))


def free_hit_now(s):
    """True when the NEXT delivery is a free hit (a no-ball in the current over)."""
    try:
        return E._free_hit_over(s.get("over") or [])
    except Exception:
        return False


def round_progress(s):
    """``R1 ✓ | R2 ✓ | R3 LIVE | R4 — | R5 —`` for the current round index."""
    rnd, overs = s.get("round", 0), int(s.get("overs", 1))
    out = []
    for i in range(overs):
        out.append(f"R{i+1} ✓" if i < rnd else
                   f"R{i+1} LIVE" if i == rnd else f"R{i+1} —")
    return " | ".join(out)


def _batter_name(s, p, idx):
    trio = p.get("trio") or []
    if idx is not None and 0 <= idx < len(trio):
        return trio[idx].get("name", "Batter")
    return "Batter"


def _batter_rb(s, idx):
    inn = s.get("innings")
    if not inn:
        return None
    for e in inn["bat"]:
        if e["i"] == idx:
            return e["runs"], e["balls"]
    return None


def _streak(over, outcome):
    """Count the contiguous run of the SAME boundary at the end of the over —
    only the evidence supports a streak claim."""
    n = 0
    for d in reversed(over):
        if d.get("legal") and d.get("outcome") == outcome:
            n += 1
        else:
            break
    return n


def headline(s):
    """Factual, evidence-based commentary for the LAST committed delivery, or
    ``None`` before the first ball of the over. Returns
    ``{kind, text, milestone}`` — ``milestone`` marks a boundary/wicket the
    renderer may set apart as a pullquote. No streak is claimed beyond what the
    committed deliveries show.
    """
    over = s.get("over") or []
    if not over:
        return None
    p = _active_player(s)
    if p is None:
        return None
    last = over[-1]
    o = last.get("outcome")
    prefix = "⏳ Auto-played — " if last.get("auto") else ""
    scorer = _batter_name(s, p, last.get("batter"))
    rb = _batter_rb(s, last.get("batter"))
    reach = f" reaches {rb[0]} ({rb[1]})" if rb else ""
    if o in BOUNDARY_WORD:
        word = BOUNDARY_WORD[o]
        n = _streak(over, o)
        if n >= 2:
            text = f"🚀 {n} CONSECUTIVE {BOUNDARY_PLURAL[o]} — {scorer}{reach}!"
        else:
            text = f"{BOUNDARY_EMOJI[o]} {word.upper()}! {scorer}{reach}."
        return dict(kind="boundary", text=prefix + text, milestone=True)
    if o == "wicket":
        how = last.get("how") or "out"
        incoming = None
        inn = s.get("innings")
        if inn is not None:
            st = inn["bat"][inn["strike"]]
            if not st["out"]:
                incoming = _batter_name(s, p, st["i"])
        tail = f" {incoming} enters." if incoming else ""
        rbw = f" {rb[0]} ({rb[1]})" if rb else ""
        return dict(kind="wicket",
                    text=f"{prefix}☝️ WICKET — {scorer}{rbw} ({how}).{tail}",
                    milestone=True)
    if o in ("wide", "noball", "lb"):
        label = {"wide": "WIDE", "noball": "NO BALL", "lb": "LEG BYE"}[o]
        fh = " · FREE HIT next" if o == "noball" else ""
        return dict(kind="extra",
                    text=f"{prefix}{label} +{last.get('runs', 0)}{fh}",
                    milestone=False)
    r = last.get("runs", 0)
    text = "Dot ball." if r == 0 else f"{scorer} takes {r}{reach}."
    return dict(kind="run", text=prefix + text, milestone=False)
