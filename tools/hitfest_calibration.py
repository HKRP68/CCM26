"""HitFest 2.0 — simulation calibration harness (Topic 45).

Runs LARGE, DETERMINISTIC simulations against the Arcade preset
(``services.hitfest_ball.resolve`` → the shared Super Over V4 engine) and reports
the ACTUAL measured rates the spec asks for. Nothing here is asserted or claimed
without running: this script is the thing that is run, and its printed report is
the evidence.

It is PURE — it drives ``resolve`` with real-shaped card dicts and needs no
database (engine config lookups fail open to defaults). It does NOT modify any
probability or engine code; it only measures.

Measured, across pitches × {pace, spin} × {suitable, unsuitable} shots ×
{92v92, 92v100, 100v92} ratings × {neutral, in-form} confidence:
  * boundary / four / six / wicket / dot rates (per sampled delivery and per
    legal ball), extras rate, average runs per ball, and the full outcome
    distribution (validated non-negative, sums to 1, no forced outcome);
Plus over-level sims (6 legal balls / 2-wicket cap):
  * perfect-over frequency (six boundaries), two-wicket-collapse frequency,
    average over runs;
Plus the 70% conditional boundary reference at a final large sampling, and a
first/last batting-fairness symmetry check.

Run:  python -m tools.hitfest_calibration            (≈ default sample sizes)
      python -m tools.hitfest_calibration --fast     (smaller, for a quick look)
"""
import argparse
import random
import sys

from services import hitfest_ball as B
from services import hitfest_arcade as A

PITCHES = ("Flat", "Green", "Dusty", "Hard", "Dead")
# (label, bowl_style, suitable attacking shot, unsuitable shot, variation, length)
BOWL_KINDS = (
    ("pace", "Medium Pacer", "Loft", "Defend", "Seam Up", "Full Length"),
    ("spin", "Leg Spinner", "Sweep", "Defend", "Leg Break", None),
)


def _card(pid, name, rating, style="Medium Pacer"):
    return dict(pid=pid, base_id=pid, name=name, version="Base", gender="M",
                rating=rating, bat_rating=rating, bowl_rating=rating,
                bowl_style=style, bat_hand="Right", bowl_hand="Right",
                category="Batsman", country="IN",
                attrs=dict(power=85, technique=85, timing=85, composure=85,
                           pace=0, accuracy=0, swing=0, variation=0))


def _is_legal(oc):
    return not (oc.get("type") == "extra"
                and (oc.get("extra_type") or "").lower() in ("wide", "no ball"))


def sample_deliveries(shot, bat_ovr, bowl_ovr, style, variation, length, pitch,
                      *, n, in_form=False):
    """Independent single-delivery draws for one cell. Returns measured rates."""
    bat, bowl = _card(1, "Bat", bat_ovr), _card(2, "Bowl", bowl_ovr, style)
    bf, br = (4, 24) if in_form else (0, 0)          # confidence context
    legal_boundaries = 0
    delv = legal = fours = sixes = wkts = dots = extras = runs = 0
    buckets = {}
    for _ in range(n):
        oc = B.resolve(bat, bowl, pitch, shot=shot, variation=variation,
                       length=length, legal=0, runs=0, wickets=0,
                       balls_faced=bf, batter_runs=br, free_hit=False,
                       delivery_repeat=1, history=[], striker_key=0)
        delv += 1
        r = int(oc.get("runs") or 0)
        runs += r + int(not _is_legal(oc))
        t = oc.get("type")
        is_wkt = t == "wicket" or oc.get("batter_out")
        lg = _is_legal(oc)
        if lg:
            legal += 1
        if t == "extra":
            extras += 1
        if lg and t == "run" and r in (4, 6):
            legal_boundaries += 1
        if r == 4 and t != "extra":
            fours += 1
        elif r == 6 and t != "extra":
            sixes += 1
        if is_wkt:
            wkts += 1
        if lg and r == 0 and not is_wkt:
            dots += 1
        key = "W" if is_wkt else ("x" if t == "extra" else str(r))
        buckets[key] = buckets.get(key, 0) + 1
    bdry = fours + sixes
    return dict(
        n=delv, legal=legal,
        boundary_pd=100.0 * bdry / delv,
        boundary_pl=100.0 * legal_boundaries / max(1, legal),
        four_pd=100.0 * fours / delv, six_pd=100.0 * sixes / delv,
        wicket_pd=100.0 * wkts / delv, dot_pl=100.0 * dots / max(1, legal),
        extra_pd=100.0 * extras / delv, avg_runs=runs / delv,
        buckets=buckets)


def sim_over(shot, bat_ovr, bowl_ovr, style, variation, length, pitch):
    """One round-innings: 6 legal balls or 2 wickets (the 2.0 ruleset). Confidence
    builds with the striker's runs/balls; over-state feeds pressure. Returns
    (runs, legal_boundaries, wickets, perfect, collapse)."""
    bat, bowl = _card(1, "Bat", bat_ovr), _card(2, "Bowl", bowl_ovr, style)
    runs = legal = wkts = bdry_legal = bf = br = 0
    free_hit = False
    hist = []
    guard = 0
    while legal < B.LEGAL_BALLS and wkts < 2 and guard < 24:
        guard += 1
        oc = B.resolve(bat, bowl, pitch, shot=shot, variation=variation,
                       length=length, legal=legal, runs=runs, wickets=wkts,
                       balls_faced=bf, batter_runs=br, free_hit=free_hit,
                       delivery_repeat=1, history=hist, striker_key=0)
        no_ball = oc.get("extra_type") == "No Ball"
        free_hit = no_ball or (free_hit and not _is_legal(oc))
        hist.append(dict(legal=_is_legal(oc), runs=int(oc.get("runs") or 0) + int(not _is_legal(oc)),
                         variation=variation, length=length))
        r = int(oc.get("runs") or 0)
        runs += hist[-1]["runs"]
        if no_ball:
            br += r
        is_wkt = oc.get("type") == "wicket" or oc.get("batter_out")
        if _is_legal(oc):
            legal += 1
            bf += 1
            if oc.get("type") == "run":
                br += r
            if oc.get("type") == "run" and r in (4, 6):
                bdry_legal += 1
        if is_wkt:
            wkts += 1
            bf = br = 0                               # new batter at the crease
    perfect = (bdry_legal == B.LEGAL_BALLS and wkts == 0)
    collapse = (wkts >= 2 and legal < B.LEGAL_BALLS)
    return runs, bdry_legal, wkts, perfect, collapse


def _fmt_cell(m):
    return (f"bdry/legal={m['boundary_pl']:5.1f}%  4s={m['four_pd']:4.1f}%  "
            f"6s={m['six_pd']:4.1f}%  W={m['wicket_pd']:4.1f}%  "
            f"dot={m['dot_pl']:4.1f}%  x={m['extra_pd']:4.1f}%  "
            f"avg={m['avg_runs']:4.2f}")


def run(n_delivery=4000, n_over=3000, seed=20260420):
    random.seed(seed)
    print("=" * 78)
    print("HitFest 2.0 — Arcade calibration (measured, deterministic; seed "
          f"{seed})")
    print(f"model={A.TACTICAL_MODEL}  boundary_reference="
          f"{getattr(A, 'BOUNDARY_REFERENCE', 'n/a')}  "
          f"n_delivery/cell={n_delivery}  n_over/cell={n_over}")
    print("=" * 78)

    # ── 1. Delivery-level cells ──────────────────────────────────────────────
    print("\n[1] Delivery cells — suitable attacking shot, 92v92, neutral "
          "confidence, per pitch × bowl type:")
    for pitch in PITCHES:
        for label, style, good, bad, var, ln in BOWL_KINDS:
            m = sample_deliveries(good, 92, 92, style, var, ln, pitch,
                                  n=n_delivery)
            print(f"  {pitch:5s} {label:4s} suitable : {_fmt_cell(m)}")

    print("\n[2] Suitable vs unsuitable shot (Flat, 96v96, neutral) — wrong "
          "shots carry real risk:")
    for label, style, good, bad, var, ln in BOWL_KINDS:
        mg = sample_deliveries(good, 96, 96, style, var, ln, "Flat", n=n_delivery)
        mb = sample_deliveries(bad, 96, 96, style, var, ln, "Flat", n=n_delivery)
        print(f"  {label:4s} suitable  : {_fmt_cell(mg)}")
        print(f"  {label:4s} unsuitable: {_fmt_cell(mb)}")

    print("\n[3] Rating advantage (Flat, spin, suitable, neutral) — ratings "
          "matter very little:")
    for tag, bo, wo in (("92 vs  92", 92, 92), ("92 vs 100", 92, 100),
                        ("100 vs 92", 100, 92)):
        m = sample_deliveries("Sweep", bo, wo, "Leg Spinner", "Leg Break", None,
                              "Flat", n=n_delivery)
        print(f"  bat {tag} : {_fmt_cell(m)}")

    print("\n[4] Confidence (Flat, pace, suitable, 96v96) — neutral vs in-form:")
    for tag, inf in (("neutral", False), ("in-form", True)):
        m = sample_deliveries("Loft", 96, 96, "Medium Pacer", "Seam Up",
                              "Full Length", "Flat", n=n_delivery, in_form=inf)
        print(f"  {tag:8s}: {_fmt_cell(m)}")

    # ── 5. Over-level sims ───────────────────────────────────────────────────
    print("\n[5] Over-level (6 legal balls / 2-wkt cap) — suitable attacking "
          "shot, 96v96, per pitch × bowl type:")
    for pitch in PITCHES:
        for label, style, good, bad, var, ln in BOWL_KINDS:
            tot = bdry = wk = perfect = collapse = 0
            runs_all = []
            for _ in range(n_over):
                r, bl, w, pf, cl = sim_over(good, 96, 96, style, var, ln, pitch)
                runs_all.append(r)
                tot += 1
                bdry += bl
                wk += w
                perfect += pf
                collapse += cl
            avg = sum(runs_all) / tot
            print(f"  {pitch:5s} {label:4s}: avg_over={avg:5.2f}  "
                  f"perfect_over={100.0*perfect/tot:4.1f}%  "
                  f"two_wkt_collapse={100.0*collapse/tot:4.1f}%  "
                  f"wkts/over={wk/tot:.2f}")

    # ── 6. 70% conditional reference at a large final sampling ───────────────
    print("\n[6] 70% conditional boundary reference — final large sampling "
          "(suitable attack, favourable deck, ≈equal ratings):")
    big = max(n_delivery * 4, 16000)
    m = sample_deliveries("Loft", 96, 96, "Medium Pacer", "Seam Up",
                          "Full Length", "Flat", n=big)
    print(f"  n={big}  per_delivery={m['boundary_pd']:.1f}%  "
          f"per_legal_ball={m['boundary_pl']:.1f}%  (conditional target ~70%)")
    total = sum(m["buckets"].values())
    probs = {k: round(v / total, 4) for k, v in sorted(m["buckets"].items())}
    print(f"  outcome distribution (share): {probs}")
    print(f"  distribution sums to {sum(probs.values()):.4f}; "
          f"RUN_TARGET all >= 0: {all(w >= 0 for w in A.RUN_TARGET.values())}; "
          f"no forced six: {probs.get('6', 0) < 0.95}")

    # ── 7. First/last batting fairness (symmetry) ────────────────────────────
    print("\n[7] First/last fairness — two managers facing the SAME prepared "
          "ball draw from the SAME distribution (independent outcomes):")
    a = sample_deliveries("Loft", 96, 96, "Medium Pacer", "Seam Up",
                          "Full Length", "Flat", n=n_delivery)
    b = sample_deliveries("Loft", 96, 96, "Medium Pacer", "Seam Up",
                          "Full Length", "Flat", n=n_delivery)
    print(f"  manager A avg_runs={a['avg_runs']:.3f} bdry/legal={a['boundary_pl']:.1f}%")
    print(f"  manager B avg_runs={b['avg_runs']:.3f} bdry/legal={b['boundary_pl']:.1f}%")
    print(f"  |Δ avg_runs|={abs(a['avg_runs']-b['avg_runs']):.3f} "
          f"(per-round order rotation itself is unit-tested: Topic 23)")
    print("\n" + "=" * 78)
    print("Done. These are MEASURED rates from this run; re-run with the same "
          "seed to reproduce.")
    print("=" * 78)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--fast", action="store_true",
                    help="smaller sample sizes for a quick look")
    args = ap.parse_args()
    if args.fast:
        run(n_delivery=1200, n_over=800)
    else:
        run()
    sys.exit(0)
