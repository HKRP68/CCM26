# Strict Challenge League and medical workload V3 (draft)

Scope approved: the first Strict Tournament Mode proposal, plus fitness/energy/sharpness,
acute and accumulated workload, Medical Decisions V3, progressive disciplinary
system, and the additional medical/rotation/fair-play features. No training
centre, staffing, manager reliability score, or new paid advantages.

## Included in this draft increment

* Opt-in **Workload-based injury risk** setting on Challenge League creation and
  management. Existing injuries must also be enabled. Existing tournaments are
  unchanged unless opted in.
* Seven-day read-only match-history workload; 1h/24h/72h/7d totals, fitness, energy,
  sharpness and rating-penalty policy. Current post-match roll uses returning
  players' workload and weighted victim selection. Fresh reserves retain normal
  risk. No changes to ratings, current mid-match chance, or recovery duration yet.
* Pure daily participation and progressive disciplinary policy (not wired into
  scheduling or user restrictions). Explicit fault required. No points deducted.
* Unit tests for policy calculations. No production deployment or activation.

## Required before full release

1. Persist one obligation per tournament/team/local matchday and its due fixture
   IDs, timezone and deadline; handle odd-team byes, stage changes and late
   releases. Add admin settings and deadline warnings using tournament_watch.
   Credit actual fixture completion, not a launch, and treat admin simulations
   as explicit administrative resolution, not human activity.
2. Connect verified opponent evidence, leave/technical exemptions, audit/review,
   idempotent yellow/final warning/red restriction progression, automatic unlock.
   Keep manually issued restrictions separate and do not punish co-owners without
   documented responsibility. Preserve existing /touronly access to official games.
3. At actual launch, snapshot workload and apply bounded temporary rating
   penalties, never change catalogue ratings. Recheck saved XIs and substitutions.
   Carry snapshots through RCL and Super Overs. Exclude synthetic/manual results
   and reconcile corrections; no duplicate medical rolls.
4. Introduce medical conditions (warning, fatigue, playable niggle, mandatory
   medical substitution, serious injury, gradual return), safe workload limits
   and captain decisions. Implement hybrid time + missed-match recovery, medical
   history/recurrence, legal XI protection, and manual clearance audit. Reconcile
   all direct active-injury queries before changing their semantics.
5. Telegram rich-text activity and fitness/medical/rotation commands, with
   invoker-only controls, and corresponding admin/Mini App views. Add squad
   depth by role, rotation planner, congestion index, playoff recovery windows,
   controlled emergency replacements, fair play award, weekly medical bulletin,
   and optional evidence-based AI medical summaries.
6. Integration tests: concurrent completion, idempotent retry, delayed recovery,
   owner/co-owner, stale buttons, pause/resume/reset, manual results, standings,
   playoff transitions, and old seasons. Calibrate probabilities on simulated
   schedules before activating.

## Limits

Workload uses Match.created_at as a conservative proxy for start, not a precise
delivery clock. Historical zero-ball lines are ambiguous and ignored; missing
evidence does not invent fatigue. Only the post-match roll consumes the current
profiles. Fitness, energy and sharpness are internal game-balancing scores,
not medical measurements. The policy does not yet enforce a rest requirement
or daily obligations. Tests have been added but require execution in CI.
