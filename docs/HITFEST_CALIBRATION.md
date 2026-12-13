# HitFest 2.0 — simulation calibration results (Topic 45)

These are **measured** results from running the deterministic calibration
harness, not estimates. Reproduce them with:

```
python -m tools.hitfest_calibration          # full (n=4000/cell delivery, 3000/cell over)
python -m tools.hitfest_calibration --fast    # quick look (smaller samples)
```

The harness (`tools/hitfest_calibration.py`) is **pure** — it drives
`services.hitfest_ball.resolve` (the Arcade preset → the shared Super Over V4
engine) with real-shaped card dicts and needs no database. It changes no
probability or engine code; it only measures. Seed `20260420`.

Run recorded below: `model=so-tactics-v4`, `boundary_reference=70.0`,
`n_delivery/cell=4000`, `n_over/cell=3000`.

## 1. Delivery cells — suitable attacking shot, 92 v 92, neutral confidence

Per pitch × bowl type (boundary rate is per legal ball):

| Pitch | Type | Bdry/legal | 4s | 6s | Wicket | Dot | Extra | Avg runs |
|-------|------|-----------:|----:|----:|-------:|----:|------:|---------:|
| Flat  | pace | 68.1% | 29.6% | 37.5% |  7.6% | 5.9% | 2.4% | 3.72 |
| Flat  | spin | 67.8% | 33.7% | 33.1% |  7.7% | 4.8% | 2.7% | 3.63 |
| Green | pace | 64.6% | 26.6% | 36.0% | 10.0% | 5.3% | 4.6% | 3.52 |
| Green | spin | 62.3% | 30.2% | 30.2% |  8.6% | 6.5% | 4.4% | 3.35 |
| Dusty | pace | 67.0% | 28.3% | 37.1% |  8.4% | 5.5% | 3.7% | 3.64 |
| Dusty | spin | 60.5% | 29.4% | 29.8% |  9.8% | 6.0% | 3.5% | 3.30 |
| Hard  | pace | 66.5% | 28.1% | 37.0% |  8.3% | 5.9% | 3.2% | 3.63 |
| Hard  | spin | 68.0% | 33.1% | 33.8% |  7.3% | 4.7% | 2.7% | 3.65 |
| Dead  | pace | 69.5% | 29.6% | 38.9% |  5.5% | 5.8% | 2.6% | 3.81 |
| Dead  | spin | 70.3% | 33.4% | 36.1% |  6.2% | 4.6% | 2.6% | 3.78 |

The conditional boundary rate sits in the high 60s on favourable decks and
tapers on bowler-friendly surfaces (Green/Dusty spin ≈ 60–62%) — exactly the
*conditional* behaviour the 70% reference describes, not a flat guarantee.

## 2. Suitable vs unsuitable shot (Flat, 96 v 96, neutral)

| Shot | Bdry/legal | Dot | Avg runs |
|------|-----------:|----:|---------:|
| pace suitable   | 67.7% |  5.4% | 3.71 |
| pace unsuitable | 28.8% | 25.2% | 1.92 |
| spin suitable   | 69.2% |  4.9% | 3.68 |
| spin unsuitable | 26.6% | 27.7% | 1.83 |

Wrong shots carry real risk: boundaries more than halve and dots jump ~5× — no
boundary entitlement.

## 3. Rating advantage (Flat, spin, suitable, neutral) — ratings matter little

| Matchup | Bdry/legal | Avg runs |
|---------|-----------:|---------:|
| bat 92 vs bowl 92  | 68.2% | 3.66 |
| bat 92 vs bowl 100 | 69.0% | 3.69 |
| bat 100 vs bowl 92 | 70.2% | 3.75 |

An 8-point OVR swing moves the boundary rate ~2 points: a 92 can beat a 100.

## 4. Confidence (Flat, pace, suitable, 96 v 96)

| Confidence | Bdry/legal | Wicket | Avg runs |
|------------|-----------:|-------:|---------:|
| neutral | 68.6% | 6.9% | 3.76 |
| in-form | 68.5% | 6.1% | 3.76 |

Confidence nudges risk (a slightly lower wicket rate in form) without inflating
the boundary rate.

## 5. Over-level (6 legal balls / 2-wicket cap) — suitable attack, 96 v 96

| Pitch | Type | Avg over | Perfect over | Two-wkt collapse | Wkts/over |
|-------|------|---------:|-------------:|-----------------:|----------:|
| Flat  | pace | 22.39 |  9.6% | 4.8% | 0.42 |
| Flat  | spin | 21.97 | 10.6% | 5.1% | 0.43 |
| Green | pace | 21.45 |  7.1% | 7.8% | 0.56 |
| Green | spin | 20.75 |  6.3% | 4.6% | 0.45 |
| Dusty | pace | 22.00 |  9.4% | 5.8% | 0.49 |
| Dusty | spin | 20.14 |  5.7% | 8.1% | 0.53 |
| Hard  | pace | 22.10 |  9.3% | 5.1% | 0.45 |
| Hard  | spin | 21.78 |  9.7% | 5.3% | 0.44 |
| Dead  | pace | 22.70 | 10.1% | 3.1% | 0.34 |
| Dead  | spin | 22.67 | 11.4% | 3.4% | 0.35 |

Perfect overs (6 boundaries) occur ~6–11% of the time and two-wicket collapses
~3–8% — both happen, neither dominates, and no over is scripted.

## 6. 70% conditional boundary reference — final large sampling (n = 16000)

Suitable attack, favourable deck, ≈equal ratings:

- **per delivery = 65.5%**, **per legal ball = 66.8%** (conditional target ~70%).
- Outcome distribution (share): `0: 0.054, 1: 0.104, 2: 0.074, 3: 0.009,
  4: 0.284, 6: 0.368, W: 0.074, extra: 0.032` — sums to 1.000, all RUN_TARGET
  weights ≥ 0, six-share 0.37 so there is **no forced six / scripted result**.

The measured rate lands just below the 70% *conditional design reference*, which
is expected: 70% is the target for the most favourable cell, and even that cell
carries genuine wicket/dot risk. It is not asserted as a guaranteed outcome.

## 7. First/last batting fairness

Two managers facing the **same** prepared ball draw from the **same**
distribution with independent outcomes:

- manager A avg_runs 3.772, bdry/legal 68.6%
- manager B avg_runs 3.668, bdry/legal 66.3%
- |Δ avg_runs| = 0.104

The prepared bowling challenge is built once per round and indexed by legal balls
bowled, so extras never shift a manager's Nth legal ball, and per-round order
rotation (batting-last shared across rounds) is covered by a dedicated unit test
(`tests/test_hitfest.py`, Topic 23). The symmetry above confirms neither position
has a built-in scoring edge.

## Honest limitations

- These are **simulation** measurements of the ball engine, run from this
  harness; there is **no live Telegram client** here, so presentation/poll/pin
  behaviour is proven by FakeBot/unit tests, not live-client screenshots.
- 70% is a **conditional** reference, not a guaranteed rate; the harness reports
  the actual measured value rather than forcing it.
- Pitch/bowl-type cells use representative real-shaped cards; exact production
  rates vary with the specific 92+ cards allocated, but the *shape* (explosive,
  rating-insensitive, risk-bearing, unscripted) is stable across the cells above.
