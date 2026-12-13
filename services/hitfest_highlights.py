"""HitFest 2.0 — highlights & replay evidence (Topic 36).

Pure: builds a numbered highlights reel from a completed battle's **committed**
evidence only (per-manager delivery logs + round summaries + final standings), and
exposes the committed ball-by-ball log for a paginated replay that **re-displays
historical outcomes without re-simulating anything**. No Telegram, no database, no
state mutation; nothing here is fed back to the ball engine.

Every line is supported by stored data — consecutive-six bursts, both-wickets-lost
overs, Perfect 36 / six-sixes overs, a decisive final-ball boundary, the biggest
over, and the crowned champion with the victory margin. Unsupported drama is
omitted, never invented.
"""

MAX_HIGHLIGHTS = 8
SIX_BURST_MIN = 3               # consecutive sixes that count as "berserk"


def _max_consecutive_sixes(deliveries):
    best = run = 0
    for d in deliveries or []:
        if not d.get("legal"):
            continue                       # extras neither extend nor break
        if d.get("outcome") == "6":
            run += 1
            best = max(best, run)
        else:
            run = 0
    return best


def _round_bowler_name(state, rnd):
    sched = state.get("schedule") or []
    if sched and 0 <= rnd < len(sched):
        return (sched[rnd] or {}).get("name")
    return None


def _six_sixes_round(p, rnd_summary):
    return sum(int(e.get("sixes") or 0) for e in rnd_summary.get("bat", [])) == 6


def highlights(state, *, limit=MAX_HIGHLIGHTS):
    """An ordered list of highlight strings from committed evidence (no numbers;
    the caller enumerates). Deterministic and evidence-gated."""
    players = state.get("players") or []
    items = []

    # Per-manager committed feats, in play order then by round.
    for p in players:
        name = p.get("name") or "?"
        burst = _max_consecutive_sixes(p.get("deliveries"))
        if burst >= SIX_BURST_MIN:
            items.append((0, f"{name} goes berserk — {burst} consecutive sixes."))
        for r in (p.get("rounds") or []):
            rnd = int(r.get("round", 0))
            runs, wkts = int(r.get("runs") or 0), int(r.get("wkts") or 0)
            if runs == 36 and _six_sixes_round(p, r):
                items.append((1, f"Perfect 36 — {name} hits six sixes."))
            elif runs == 36:
                items.append((1, f"{name} smashes 36 off the over."))
            if wkts >= 2:
                bowler = _round_bowler_name(state, rnd)
                if bowler:
                    items.append((2, f"{bowler} strikes twice — {name} loses both wickets."))
                else:
                    items.append((2, f"{name} loses both wickets in the over."))

    # A decisive final-ball boundary (clutch).
    aw = _match_awards(state)
    if aw.get("clutch"):
        who = ", ".join(aw["clutch"]["who"])
        items.append((3, f"Ice cold — {who} finishes with a final-ball boundary."))
    # The biggest single over, if not already told as a 36.
    if aw.get("best_over") and aw["best_over"]["detail"] != "36 runs":
        who = ", ".join(aw["best_over"]["who"])
        items.append((3, f"Biggest over — {who} ({aw['best_over']['detail']})."))

    # The champion + margin (always last), from committed standings.
    champ_line = _champion_line(state)
    out = [t for _, t in sorted(items, key=lambda x: x[0])][:max(0, limit - 1)]
    if champ_line:
        out.append(champ_line)
    return out


def _match_awards(state):
    from services import hitfest_drama as D
    try:
        return D.match_awards(state)
    except Exception:
        return {}


def _champion_line(state):
    from services import hitfest_engine as E
    ordered = E.standings(state)
    if not ordered:
        return None
    rank1 = [p for rk, p in ordered if rk == 1]
    if len(rank1) == 1:
        champ = rank1[0]
        runner = next((E.total(p) for rk, p in ordered if rk > 1), None)
        if runner is not None:
            margin = max(0, E.total(champ) - runner)
            if not margin:
                return f"Champion crowned — {champ['name']} wins on the tie-break."
            unit = "run" if margin == 1 else "runs"
            return f"Champion crowned — {champ['name']} wins by {margin} {unit}."
        return f"Champion crowned — {champ['name']} wins."
    if rank1:
        who = ", ".join(p["name"] for p in rank1)
        return f"Honours shared — {who} finish level at the top."
    return None


# ── Replay (historical outcomes, never re-simulated) ─────────────────────────

def replay_balls(state):
    """Every committed legal/extra delivery across the battle, in order, as plain
    display rows — read straight from the stored logs, never recomputed. Each row:
    ``{round, seq, batter, bowler, shot, variation, length, outcome, runs,
    raw_runs, source, card, conf}``."""
    players = state.get("players") or []
    rows = []
    for p in players:
        trio = p.get("trio") or []
        for d in (p.get("deliveries") or []):
            rnd = int(d.get("round") or 0)
            bi = d.get("batter")
            batter = None
            if isinstance(bi, int) and 0 <= bi < len(trio):
                batter = (trio[bi] or {}).get("name")
            rows.append(dict(
                manager=p.get("name"), round=rnd, seq=int(d.get("seq") or 0),
                batter=batter or p.get("name"),
                bowler=_round_bowler_name(state, rnd),
                shot=d.get("shot"), variation=d.get("variation"),
                length=d.get("length"), outcome=d.get("outcome"),
                runs=int(d.get("runs") or 0), raw_runs=d.get("raw_runs"),
                source=d.get("source"), card=d.get("card"), conf=d.get("conf")))
    rows.sort(key=lambda r: r["seq"])
    return rows


def ball_line(r):
    """A compact one-line rendering of one replay row (display only)."""
    sym = {"dot": "•", "wicket": "W", "wide": "Wd", "noball": "Nb", "lb": "lb"}
    face = sym.get(r["outcome"], r["outcome"])
    bits = [f'R{r["round"]+1}', f'{r["batter"]}', f'{face}']
    if r.get("variation") or r.get("length"):
        bits.append("/".join(x for x in (r.get("variation"), r.get("length")) if x))
    if r.get("shot"):
        bits.append(f'→ {r["shot"]}')
    if r.get("card"):
        bits.append("🃏" + "+".join(r["card"]))
    if r.get("source") and r["source"] != "manual":
        bits.append(f'({r["source"]})')
    return " · ".join(str(b) for b in bits)
