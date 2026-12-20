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
  risk. Balanced workload mode now reduces automatic post-match and new mid-match
  injury rates, softens fatigue and permits automatic time-based recovery.
  No changes to permanent catalogue ratings or manual injury duration.
* Opt-in persisted daily activity monitor in IST, one released fixture per day;
  /ctactivity and admin /ctstrict confirm/excuse. Verified fault required; third
  confirmed team offence restricts the responsible manager using the existing
  access guard, without overwriting manual locks. No points deducted.
* /ctfitness [team or own player] shows current fitness, energy, sharpness and
  workload using actual scorecard evidence. /ctactivity, /ctfitness and /ctstrict
  use native rich tables, expandable workload details and full HTML fallbacks.
* Unit tests for policy calculations. No production deployment or activation.

## Balanced workload and fast injury recovery

- Opt-in workload mode only: full T20 bowling spell costs about 5 energy points; acute fatigue fades over 3h, smaller accumulated fatigue over 12h. Rolling workload totals and sharpness remain intact.
- Fresh-team post-match risk is 35% of the configured reference (12% → 4% actual); a short turnaround adds at most 20% to the multiplier and substantial fatigue adds more. Explicit 0 and 100 are preserved. New mid-match chance uses 40% of ordinary configured values (5% → 2%).
- Automatic post-match injuries use a 90/9/1 minor/strain/serious ladder before injury-type limits: one match for minor/strain, up to two for serious. Existing and new automatic workload-mode injuries recover after the remaining missed matches OR 1h/2h/4h from creation, whichever happens first. The watch persists timed clearance (normally within two minutes) and announces recovery; match completion also checks. Manual injuries and disabled workload mode retain existing rules.
- /ctfitness uses actual percentages rather than traffic-light symbols, with missing evidence shown as a dash and injured players explicitly labelled. /ctinjuries shows the possible return time. All numbers are game balance, not clinical advice.

## Team daily match centre

- /cttoday detects the viewer's owner/co-owner franchises in active strict Challenge League tournaments. Use /cttoday TEAM or /cttoday #TOUR TEAM to inspect another team; ambiguous selections are resolved with buttons. The /ctour hub links to the same personal view.
- The report uses the actual stored daily snapshot and current fixture release/stage eligibility, not the entire schedule. It distinguishes open, live, completed, withdrawn and currently locked fixtures, including explicit no-matchday and bye states. No later release is silently added to the daily quota. A completed quota makes remaining fixtures optional.
- Owner-locked Refresh, Close, fixture pagination and play instructions use native rich messages with separate inline keyboards. Only a current manager may tag an eligible opponent in the configured tournament group; each tap revalidates the day and fixture, uses the existing per-team 60-second /tagteam cooldown and contacts only that opponent. The normal tournament command still starts the match; no automatic game creation or acceptance.

## Daily schedule and deadline alerts

- /ctschedule [#TOUR] shows all daily obligations and expandable eligible fixture lists. /cttoday, /ctactivity and the main /ctour, /ctfixtures and /cttable views show the stored daily deadline and current tracked round/batch deadline separately. No fixture-specific due time is invented.
- The existing tournament watch posts a schedule when a matchday snapshot exists, in the configured announcement group (set with /tsetchat; no automatic daily notices until a group is configured). Pending teams receive manager mentions and best-effort DMs, then six-hour and two-hour reminders only while pending. Persisted markers prevent duplicate scheduling; no alert is sent merely for reading a command. Delivery is best effort (bot must be able to message each manager), not proof of receipt or fault. Existing round deadline alerts remain unchanged.

## Interactive discipline administration

- /ctstrict opens a native rich, owner-locked admin panel. Choose a tournament, view pending reviews, warnings/history, restricted managers or today, then select the case and manager, reason and confirm. /ctstrict help retains advanced command syntax. Panels expire after 15 minutes; stale buttons cannot mutate an updated decision.
- Website: Tournaments → Manage → Disciplinary Centre. Review cases and enter a custom evidence/exemption note; the decision is audited with the signed-in web admin identity. Both surfaces use the same service and revision check.
- The watch posts a group reminder for unfinished daily obligations during the last two hours before midnight IST; a persisted marker prevents repeat reminders. No automatic fault inference or points deduction.

## Required before full release

1. Extend daily monitoring with configurable timezone/target and opponent
   coordination evidence. Validate stage changes, pause/resume and concurrent
   watch workers. Current default: IST, one match, minimum six hours.
2. Add direct private warning delivery and automated evidence capture, and test
   the existing admin review UI, group reminder and strict restrictions on every
   Telegram/Mini App game launch.
3. At actual launch, snapshot workload and apply bounded temporary rating
   penalties, never change catalogue ratings. Recheck saved XIs and substitutions.
   Carry snapshots through RCL and Super Overs. Exclude synthetic/manual results
   and reconcile corrections; no duplicate medical rolls.
4. Introduce medical conditions (warning, fatigue, playable niggle, mandatory
   medical substitution, serious injury, gradual return), safe workload limits
   and captain decisions. Extend the existing faster time-or-match recovery to
   gradual return and medical history/recurrence, with legal XI protection and
   manual clearance audit.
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
not medical measurements. No hard rest requirement is enforced. Daily obligations are monitored; fault
must be explicitly confirmed by a bot admin. Tests require execution in CI.
