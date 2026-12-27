# Advanced Tournament Team Management & Captaincy System

A set of twelve inter-related "tournament dynamics" that make Challenge League
and Lets Play tournaments more strategic — team **morale**, **unity**, a fixed
**captain role bonus**, **captain performance** and a rolling **Captain
Performance Index (CPI)**, situational **captaincy factors**, **small-team
performance factors**, **club reputation**, a **fan base**, **campaign
momentum**, and a post-match **Captain Decision Review**.

It is built **on top of** the existing tournament and match systems — it does
not rewrite either — and it is **off by default**.

---

## 1. Turning it on

Two switches must both be on for anything to happen:

1. **Global master switch** — the single `tournament_dynamics_config` row
   (`enabled`), the kill-switch for the whole feature across every tournament.
2. **Per-tournament opt-in** — `Tournament.dynamics_enabled` on the specific
   tournament.

**From chat (recommended):** bot admins use the **`/dynamics`** command — no
database access needed:

- `/dynamics` — show the full status (master, each sub-flag, and per-tournament
  opt-in for every running tournament).
- `/dynamics on` / `/dynamics off` — the global master switch (creates the config
  row on first use).
- `/dynamics tour on [#id]` / `/dynamics tour off [#id]` — a tournament's opt-in
  (the `#id` is optional when only one tournament is running).
- `/dynamics sub <name> on|off` — a sub-system flag (`power`, `reputation`,
  `fans`, `review`, `letsplay`).

A safe rollout: `/dynamics on`, then `/dynamics tour on #<test-tournament>`,
play a few fixtures, and check the **📊 Management** tab before opting a live
tournament in. To stop everything instantly: `/dynamics off`.

`services.tournament_dynamics.is_enabled(session, tournament_id)` is the one
gate every surface checks (`master AND tournament.dynamics_enabled`). With
either off, behaviour is **byte-identical to before the feature existed**: no
rows are written, no caches move, no UI or payload changes, and the match engine
runs exactly as it did (regression-asserted in `tests/test_dynamics_integration.py`).

Sub-switches on the same config row (all default **on**) let an admin disable
parts without touching the rest:

| Flag | Governs |
|---|---|
| `match_power_enabled` | the in-match rating/ captaincy effect (systems 3,6,7) |
| `reputation_enabled` | Club Reputation (system 9) |
| `fans_enabled` | Fans (system 10) |
| `decision_review_enabled` | Captain Decision Review (system 12) |
| `letsplay_rep_fans_enabled` | whether Lets Play (single-user) clubs accrue Reputation/Fans |

Every tunable below lives in `services/tournament_dynamics_config.py`
(`DEFAULTS`), deep-merged over the row's `settings_json`, so all of it is
editable from config without a code change. The boolean **columns** are the
source of truth for the switches.

---

### How strongly it is felt

Website: tournament, **Team Management**, *How strongly it is felt in a match*
(`Tournament.dynamics_strength`). Tournaments from before this choice stay on
**Light**; new ones start on **Normal**. `STRENGTHS` in the config module holds
the values and `python3 -m tools.dynamics_impact` measures them.

| | Light | Normal | Strong |
|---|---|---|---|
| Morale and unity, at most | ±0.8 | ±2.0 | ±3.5 |
| Home crowd, at most (40,000 fans) | none | +0.6 | +1.0 |
| Team talk, batting / bowling | none | 1.0 / 0.7 | 1.5 / 1.05 |
| Captain form, per ball | ±4% | ±8% | ±12% |
| Limit for one player | 2 | 4 | 6 |
| Happy team's wins against an equal, unhappy one | about 50% | 59% | 64% |

The captain bonus is the same on every level.

### What captains see (`services/dressing_room.py`)

- **Before the toss:** morale, unity, captain bonus, home crowd and the total for
  both teams, with a **team talk** on Normal and Strong. Each captain picks one in
  secret and can change it until the match starts. It is frozen in the match
  snapshot as `sides[n]["talk"]`.
  - *Attack*: batting up, bowling down; morale moves 1.5 times as much.
  - *Stay calm*: bowling up, batting down; morale moves 0.6 times as much.
  - *Together*: nothing today; +3 unity afterwards.
- **After the match:** what moved for both teams, and why.
- **Season 7 match-day picture:** a *Team spirit* row.
- **The website's** Team Management panel (which also names teams without a
  captain: they get no captain bonus). The main bot's Mini App does not show it.
- **Stats HQ:** `/myclub`, `/spirit`, *My club* and the *Dressing room* views in
  its Mini App, and a private message to the owners after each match
  (see `docs/stats-bot.md`).

The sections below give the Light values.

---

## 2. Architecture (why it is safe)

Every system is an **append-only fact log keyed by `source_match_id`** plus a
**pure ordered fold** into cached values — the same shape as `recompute_standings`.

- **Idempotent**: a `UNIQUE` constraint per fact row means recording a fixture
  twice is a no-op.
- **Reversible / replay-safe**: deleting or replaying a fixture removes its fact
  rows and re-folds; the pure fold restores the exact earlier state. The
  `source_match_id` is the real `matches.id` for a ball-by-ball result, else the
  negative of the `TournamentMatch.id` for an abstract (manual / `/tsim`) one;
  reversal clears **both** keys so a sim-then-replay never double-counts.
- **Restart-safe**: caches are a pure function of the fact log, so a cold re-fold
  reproduces them identically.
- **Deterministic**: the in-match modifier is frozen into a snapshot at match
  start (`state["dynamics"]`), so a seeded replay reuses identical numbers.

Base player ratings and the printed `card_*` values are **never** mutated;
in-match effects are applied only to the engine's effective ratings for that one
match.

New tables: `tournament_team_dynamics_event`, `captain_match_performance`,
`captain_decision_review`, `club_profile`, `club_ledger`. New cache columns on
`tournament_teams`: `morale`, `unity`, `campaign_momentum`, `cpi`,
`captain_roster_id`, `captain_player_id`. New flag: `tournaments.dynamics_enabled`.

---

## 3. The in-match effect (bounded, capped at +2.0)

Two partitioned axes, charged against **one combined per-player budget**
(`match_power.combined_cap = 2.0` effective rating points for any one skill):

### Pinned rating adjustment (at match init)
Applied once to the effective XI (`apply_snapshot_to_xi`), preserving `card_*`:

- **Captain Role Bonus (fixed, system 3)** — not from any index, never persisted:
  - Batsman captain → **+1.0 Batting** to every Batsman (and Wicket Keeper) in the XI
  - Bowler captain → **+1.0 Bowling** to every Bowler in the XI
  - All-rounder captain → **+0.5 Batting and +0.5 Bowling** to **every** player
  (`match_power.captain_bonus`: `batsman_bat`, `bowler_bowl`, `allrounder_bat`,
  `allrounder_bowl`)
- **Small-Team Performance Factors (system 8)** — a small team-wide nudge from
  **morale + unity only**: magnitude up to `small_team_max = 0.8` points, weighted
  `small_team_morale_weight = 0.6` / `small_team_unity_weight = 0.4`.

`cap_rating_deltas` enforces the single combined cap: a player's positive delta
plus the reserved rating-equivalent of the captaincy band
(`captaincy_band_rating_equiv = 0.6`) never exceeds `combined_cap`.

### Situational per-ball hook (captaincy factors, system 6)
One narrow multiplier band (`captaincy_band = 0.04`, i.e. ±4%) on the batting
side's scoring outcomes, tilted by the captain's **CPI**, live **pressure**, and
whether it is a **knockout** — partitioned inputs from the rating axis, so no
double-apply. Weights: `captaincy_cpi_weight 0.4`, `captaincy_pressure_weight
0.3`, `captaincy_knockout_weight 0.3`. Pressure amplifies CPI (a composed captain
holds up, a poor one cracks). Frozen in the snapshot → replay-stable.

Reputation **never** affects match power. Fans do only as the home crowd, on
Normal and Strong. Reputation makes a club win fans 0.75 to 1.25 times as fast.

---

## 4. The persistent stats (folds)

### Team Morale (system 2) — `morale`, 3..97
Never pinned at the edges. Each match: recover toward neutral
(`recovery_fraction 0.08`), then a result swing (`win 7 / loss -7 / tie 1`,
forfeits muted) plus context — `streak_step 1.5` (cap 6), `heavy 3 / narrow 1.5`,
`knockout 4`, `upset 4`, `collapse -3`, `comeback 3`, and the captain's
contribution (`captain_perf_weight 0.06 × (contrib − 50)`). Swings have
**diminishing returns** near the edges (`diminishing_edge 0.4`).

### Team Unity (system 3) — `unity`, 5..97
**Separate from the runtime Team Chemistry system.** Recover toward neutral
(`0.04`); `play_together 1.5`; XI continuity vs the previous fixture
(`xi_continuity 3.0 × overlap`); a penalty per voluntary change beyond
`free_changes 2` (`change_penalty -0.7`, forced changes exempt); captain
continuity (`captain_retained 1.5` / `captain_changed -3.0`); and
`sustained_perf 1.5` / `poor_run -1.5`.

### Campaign Momentum (system 11) — `campaign_momentum`, −100..100
Recency-weighted recent record over the last `window 5` fixtures
(`recency_decay 0.72`), normalized by the **full** window so the *number* of
recent wins matters; opponent-strength tilt (`opponent_scale 0.3`),
`knockout_scale 1.3`. Distinct from the engine's ball-by-ball Match Momentum.

### Captain Performance (system 4/5) + CPI (system 6) — `cpi`, 0..100
Each ball-by-ball match, the captain's own line is normalized **role- and
format-fairly** to 0..100 (50 = par): a Bowler on wickets + economy, a Batsman /
Keeper on runs + strike rate, an All-rounder on the blend — a bowler is never
penalized for not batting. Reference points per format in `captain_perf`
(e.g. T20 `bat_runs_ref 30`, `bat_sr_ref 130`, `bowl_wkt_ref 1.5`,
`bowl_econ_ref 8.0`); knockouts count a little more (`knockout_weight 1.2`).
**CPI** is the recency-weighted fold of those lines (`recency_decay 0.7`) blended
with opponent-adjusted team result quality (`team_result_weight 0.25`). Abstract
results carry no captain evidence, so CPI holds neutral.

### Club Reputation (system 9) — slow, cross-tournament
Per-club (`club_key = challenge:<challenge_team_id>` / `letsplay:<user_tg_id>`),
persists across seasons. Small per-match deltas (`win 0.6 / loss -0.4`, `upset_win
0.8`, `playoff 2 / final 3 / runner_up 2.5 / title 6`), clamped to
`max_delta_per_match 1.5`; `/tsim` results are muted (`simulated_scale 0.3`).
Tiers: Unknown / Emerging / Established / Respected / Elite / Legendary.

### Fans (system 10) — anti-farming
`fans = base + taper_ref · (1 − e^(−cumulative_points / points_scale))`
(`base 1000`, `taper_ref 150000`, `points_scale 800`): built-in diminishing
returns and a ceiling. Signed points per result (`win 40`, `loss -15`, …),
streak reinforcement (`streak_bonus_pts 6`, cap 24), stage bonuses, and decline
only after `decay_after_losses 3`. **Only real, non-simulated, eligible official
results grow fans** — `/tsim`, replays, no-results and forfeits never do.

---

## 5. Captain Decision Review (system 12)

A **deterministic, rule-based** (no LLM) post-match tactical review of the
**human manager who actually controlled a side**, including through an accepted
handover — attribution is the validated controller who made each pick
(`handlers.cipl_play.submit_pick` → `captain_review.capture_decision`); bot picks
bypass that path and are excluded. It is **pure analytics and never alters the
match result**.

Each human pick (bowler, bowling/batting approach) is logged to
`state["decision_log"]` with its situation. Post-match, `build_review` scores
0..100 from four interpretable rules (weights/thresholds in the
`decision_review` config): frontline bowling at the **death**
(`death_bowling_weight 1.0`) and **powerplay** (`0.6`); **chase intent** vs the
required rate (`chase_intent_weight 1.0`, `high_rrr 9.0`, `wickets_in_hand_max
6`); and **wicket preservation** (`0.8`). A `frontline_rating 70` bowler counts
as frontline by rating; summary bands at `band_excellent 75 / band_good 60 /
band_fair 45`. One `captain_decision_review` row per side; the dominant
controller is resolved to a user for attribution. Abstract results record the
review as "unavailable".

---

## 6. Where it shows up

The `/ctour` Management room uses a native sortable leaderboard and collapsible team profiles when rich messages are supported. Five teams per page keep the view compact; sort by morale, unity, CPI, campaign momentum, reputation or fans. Team buttons open a detailed profile on both rich and legacy HTML clients, with back and page navigation. Profiles include recent form, latest recorded captain, last five captain contribution scores, morale/unity rating nudge and latest decision review. The view is read-only and uses the existing tournament opt-in and master flag.

- **`/ctour` → 📊 Management tab** (`cl_tournament_view.render_team_dynamics`):
  each team's morale/unity meter, CPI, momentum, reputation + tier, fans, and the
  previous match's review line. The tab appears only when the tournament opted in.
- **Mini App** (`tournament_webapp.tournament_payload`): top-level
  `dynamics_enabled` and a per-team `dynamics` object (stats, reputation/fans,
  `last_review`).
- **Post-match card**: a one-line "📝 Captain Review — <Team> NN/100" teaser.

---

## 7. Tests

`tests/test_dressing_room.py`: levels, crowd, talks, the message, the buttons,
injured players, comebacks, titles, and that rows written before
`FOLD_VERSION 2` still fold as they did.

`tests/test_tournament_dynamics_core.py` (formulas, cap, folds, reputation/fans),
`test_dynamics_postmatch.py` (abstract record/idempotency/reversal/result-types),
`test_dynamics_match_init.py` (snapshot application, bounded per-ball hook,
axis partition, seeded-replay determinism), `test_dynamics_realpost.py`
(captain perf + CPI + XI continuity from scorecards), `test_captain_review.py`
(scorer rules, attribution, determinism), `test_dynamics_ui.py` (view + payload
gating), and `test_dynamics_integration.py` (flag-off inert, season-scale re-fold
stability, full-reversal-to-pristine, combined-cap invariant).

Run with: `pip install -r requirements.txt --ignore-installed blinker`,
`pip install "pytest-asyncio<1"`, then `pytest --asyncio-mode=auto tests/test_dynamics_*.py
tests/test_captain_review.py`.
