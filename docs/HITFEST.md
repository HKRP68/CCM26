# CMU HitFest 2.0 — "Unleash the Madness"

HitFest is an isolated, entertainment-first batting competition inside the CCM26
cricket bot. It runs turn-based elite-player batting battles in any Telegram
group, keeps its own records, and never affects normal CMU gameplay, standings or
the cricket records. This file is the **technical reference** (architecture,
lifecycle, every topic's design, operations); the **player-facing command guide**
is `docs/HITFEST_GUIDE.md`; the **measured probability calibration** is
`docs/HITFEST_CALIBRATION.md`.

> This document supersedes the original "preview" notes. Where an older section
> below describes preview behaviour (synthetic players, a three-wicket round, a
> separate control message), it is kept only as historical/topic context — the
> shipped 2.0 behaviour is: **real 92+ OVR cricketers only, two wickets per
> round, six legal balls, one canonical message with native buttons.**

## What it is (design contract)

Entertainment-first; all real batting/bowling players are **92+ OVR** CMU
cricketers with **minimal rating influence** (ratings are compressed toward a
narrow band, so identity ≠ advantage — see `docs/HITFEST_CALIBRATION.md` §3).
Standard HitFest uses **six legal balls and two wickets per round**, tactical
**Super Over V4** mechanics, and a **~70% conditional attacking-shot boundary
reference**. Presentation is one compact canonical Telegram message with native
inline buttons outside the text, proper callback ownership, and no duplicate
processing. State is persistent / atomic / versioned; rewards and statistics are
idempotent. HitFest is isolated from CMU **except** for global match protection
(a manager in a HitFest battle is "busy" to every CMU mode, and vice-versa).

## Pictures

`services/hitfest_card_image.py` builds four pictures (`live`, `turn`,
`cast`, `cover`) from battle state and draws them with `services/hitfest_theme.py`.
Views never hold the clock, so an unchanged card reuses Telegram's copy. Signing
and upload are shared with ISPL and 3TC (`ispl_card_image.link`,
`ispl_card_sender`). `hitfest.graphic_card` on the HitFest admin page turns them
off; it is on by default. Bump `VERSION` whenever the drawing changes. In
`minimal` mode only the line-up and the cover are pictures. The older
`podium_image` flag is read by nothing.

## Implementation phasing (independently reviewable)

All five implementation phases are **shipped** on the development branch:

1. **Core engine & lifecycle** (topics 1–13) — state machine, real 92+ trios,
   minimal ratings, Arcade V4 resolver, tactical shots, proper Super Over rules.
2. **Live presentation & engagement** (topics 14–24) — ball-by-ball turns, the
   Live Battle Centre renderer, rich text, pins, polls, spectators, drama,
   commentary, live intel, fair order, final podium.
3. **Statistics & records** (topics 25–28) — manager fact table, Records Centre,
   career profile, rivalry.
4. **Progression & competition** (topics 29–33) — Ranked RP, achievements/titles,
   daily/weekly challenges, weekly championship, prediction stats.
5. **Advanced & operational** (topics 34–45) — random conditions, (disabled)
   power cards, highlights/replay, rematch, web admin dashboard + bot-executed
   action queue, ownership/persistence/recovery/isolation hardening, migration &
   backward compatibility, and simulation calibration.

**Still DISABLED by default (not fully validated — do not enable without
review):**

- **Arcade power cards** (topic 35) — all six implemented but gated behind
  `hitfest.power_cards_enabled` (default **False**) and force-off in Ranked;
  power-card battles are recorded `modified=1` and quarantined from every
  standard/ranked/championship record. Standard resolution is byte-identical with
  the flag off.
- **Experimental modes** (topic 6), declared but `enabled=False`: Last Man
  Standing, Knockout Battle, King of the Hill, Duo Battle, Target Crusher,
  Rivalry Battle, Six or Nothing, Mega HitFest, Solo Practice, Surprise Battle.
  Only the four built-ins are selectable: **Super Over (1), Power Bash (2),
  Boundary Blitz (3), Street Mayhem (5, arcade).**

## Commands

`/hitfest` (alias `/batbattle`) open/create a battle · `/hitcancel` cancel ·
`/hitrules` rules · `/hitrecords` (alias `/hittop`) Records Centre · `/hitstats`
career profile · `/hitvs` rivalry · `/hitranked` ranked profile & leaderboard ·
`/hittitles` equip titles · `/hitchallenges` daily/weekly challenges ·
`/hitchampions` (alias `/hitweekly`) weekly championship · `/hitpredictstats`
prediction stats · `/hitreplay` replay. No DMs — group only. Full player-facing
descriptions are in `docs/HITFEST_GUIDE.md`.

## Deployment & configuration

- **Environment variable (the ONLY one HitFest reads):** `HITFEST_ENABLED` —
  set to `"1"` to allow HitFest; any other value (default `"0"`) disables it
  everywhere. There are **no other, undocumented HitFest environment variables**.
- **Gate (`handlers/hitfest.allowed(chat)`):** HitFest is available in every
  Telegram group/supergroup when `HITFEST_ENABLED == "1"`. No official group or
  Community Arena activation is required. HitFest group commands and callbacks
  are exempt from Force Official GC join; other CMU commands are unchanged.
  When the global switch is off, gameplay refuses and the sweeper cancels live
  battles (freeing their slots). Each group has its own lobby, rankings and records;
  manager-level match protection still spans all chats.
- **Config (`hitfest.*`, admin-editable via the web dashboard, topic 38):**
  registration/ready/timeout durations, max participants, formats, ranked/casual,
  rewards & CXP caps, poll/pin options, commentary/GIF frequency, conditions,
  challenges, championship, `power_cards_enabled` (default False), week timezone,
  AFK policy. The **92+ requirement is read-only and not editable**. Config
  changes never alter an ongoing battle's frozen ruleset.
- **Database:** ten isolated tables (auto-created via `create_all`):
  `hitfest_battles`, `hitfest_manager_stats`, `hitfest_manager_profiles`,
  `hitfest_ranked_events`, `hitfest_achievements`, `hitfest_challenges`,
  `hitfest_predictions`, `hitfest_championships`, `hitfest_admin_actions`,
  `hitfest_recovery_events`. On an **existing** database,
  `database._migrate_add_columns()` ALTER-adds the two fact-table columns added
  after the table first shipped (`hitfest_manager_stats.modified`,
  `hitfest_manager_stats.has_rounds`; both additive, safe defaults). No CMU table
  is changed.
- **`poll_answer` update:** per-user prediction stats need `poll_answer` in the
  bot's `allowed_updates` (added in `bot.py`); the scoped `PollAnswerHandler`
  records only HitFest prediction polls.
- **Rollout:** enable on staging first (`HITFEST_ENABLED=1`),
  restart the bot, run `python -m tools.hitfest_calibration`
  to confirm the probability shape, exercise a battle, then enable in production.

## Rollback

See the detailed, safe rollback steps in **"Migration & backward compatibility
(Topic 44)"** below. In short: set `HITFEST_ENABLED=0` to disable instantly;
HitFest's tables are isolated and its fact table is derived (rebuildable via
`hitfest_service.backfill`); legacy `state_json` is never modified; and reverting
the code is safe because the added columns are additive with defaults. No
destructive step is ever taken.

## Known limitations & risks

- **No live client here.** Poll/pin/button/web and cross-client visuals are
  proven by FakeBot/unit/route tests, not live-client screenshots; verify on a
  real client during staging.
- **70% is a conditional reference**, not a guaranteed rate — measured ~66–70%
  on the favourable cell and lower on bowler-friendly decks (by design;
  `docs/HITFEST_CALIBRATION.md`).
- **Ranked anti-exploit** cannot fully defeat determined alt-account collusion
  without identity signals the bot lacks (documented, topic 29); mitigated by
  eligibility gates, ledger idempotency and familiarity damping.
- **Power cards & experimental modes are unvalidated** and stay disabled.
- **Global match protection** has a theoretical simultaneous-start race (the
  same inference-based property the existing CMU design has); mitigated by the
  per-chat asyncio lock and the optimistic revision lock.
- **Pre-existing test failures** unrelated to HitFest: 5 in the Super Over suite
  (tournament-result recording / finalization latency), present on the base
  commit; HitFest's shared ball path is byte-unchanged.

## HitFest 2.0 — lifecycle and engine (topics 1–4)

HitFest 2.0 adds a persistent, validated, idempotent **lifecycle state machine**
and real-player engine changes. Existing (v1) records and the preview flow are
preserved; status codes are kept short (the DB column is `String(16)`) and old
codes are reused where they map (`active` = live battle, `rewarding` = reward
distribution, `completed` = terminal).

Lifecycle: `setup → registration → reg_closed → allocation → ready_check →
prediction → batting_order → active → round_done → results → rewarding → awards
→ completed`, with `cancelled`, `expired`, `interrupted` and `recovery`. Every
move is checked against a declared transition table (`hitfest_engine.ALLOWED`),
is idempotent (a self-stay is a no-op success), and goes through the optimistic
`revision` lock. Prediction voting closes before the batting order is frozen
(participants + ruleset snapshot). Reaching `results` is **competitive
completion**: the one-live-battle-per-group slot (which gates global match
protection) is released there so normal CMU / Community Arena can resume, while
the reward/award tail runs asynchronously, keyed by battle id.

Engine: **two wickets per round** and six legal balls; real **92+ OVR** active,
non-career CMU cricketers allocated as batting superstars and elite AI bowlers
(`hitfest_players`, deterministic per battle, shortfall reported with a safe
synthetic fallback); deliveries resolved through **tactical Super Over V4**
(`hitfest_ball`) with a conditional **≈70%** attacking-shot boundary reference;
ratings are **compressed** toward a neutral band so the better card wins only
marginally more (equal opportunity, minimal rating advantage). Rewards/stats
remain idempotent (CXP ledger event keys).

Deferred to later topics (phases are minimal safe placeholders for now): the
full command surface (`/hitlive`, `/hitstats @user`, `/hitrecords`, `/hitvs`,
`/hithistory`, `/hitprofile`, `/hitachievements`, `/hitrank`, `/hitseason`,
`/hitchallenges`, `/hitpredictstats`, `/hitreplay`, `/hitrank`, `/hitdebug`, …),
spectator-prediction mechanics and stats, ready-check interaction, community
awards content, batting-order tactics and website admin configuration. No new
commands are registered in this pass.

## HitFest 2.0 — menu, modes, registration, match protection (topics 5–8)

**Main menu (topic 5).** `/hitfest` opens exactly one branded setup card — title
`🔥 CMU HITFEST`, tagline *One over. Maximum destruction.*, four format buttons,
a `🏆 Ranked` / `🎮 Casual` toggle and `📖 Rules` / `❌ Cancel` — with all buttons
as **native inline keyboards outside the message text**. Ranked/Casual is a
config flag (`state["ranked"]`) on the single battle, never a second lobby. If a
battle is already live in the group, `/hitfest` reopens/links it instead of
creating a duplicate.

**Game modes (topic 6).** `services/hitfest_modes.py` is a declarative registry:
each mode maps a stable key to the engine params (`mode` ∈ classic/street,
`overs` = rounds) plus policy fields. The four built-ins are enabled —
⚡ Super Over (classic/1), 💥 Power Bash (classic/2), 🔥 Boundary Blitz
(classic/3, rotating order), 🛣 Street Mayhem (street/5, an inspired arcade
adaptation). Ten experimental modes (Last Man Standing, Knockout, King of the
Hill, Duo, Target Crusher, Rivalry, Six or Nothing, Mega, Solo Practice,
Surprise) are **declared but disabled** until validated, so they never appear in
the menu or start a battle.

**Registration (topic 7).** The creator is **auto-enrolled** as the first
participant (so the host holds the match-protection claim immediately). The
lobby card updates **in place** on every join/leave — host, `Participants n/max`,
a countdown (no per-second edits), and a numbered participant list. Window and
cap are admin-editable via community config (`hitfest.registration_seconds`,
default 90, min 15; `hitfest.max_participants`, default 10, min 2). Joins dedupe
and validate a registered CMU user; the lobby **auto-starts** the moment it
fills, the host may start early (min 2), and expiry auto-starts if ≥2 else
cancels. If the host leaves, **ownership transfers** to the next participant;
the last leaver cancels the lobby. Leaving releases the lock automatically
(the participant is removed from the battle row).

**Global match protection (topic 8) — mandatory one-game mutual exclusion.**
The lock is **implicit in the battle row**, with no separate reservation table:
a manager is locked exactly while they are a participant of a battle that still
holds its group slot (`active_slot` non-null, freed at `results`).
`services/hitfest_lock.py` is the sole sanctioned coupling and every lookup
**fails open**. Two fail-open hooks in `handlers/match.py` enforce it:
`_active_match_for_user(..., include_hitfest=follows include_events)` makes every
gameplay start-gate (challenge, vsbot, wpm, lpmulti, cdraft, cipl, play-super-over,
Live Events) treat a HitFest participant as busy, while `roster_lock` (which
passes neither flag) stays free — HitFest bats with allocated superstars, not the
user's squad, so roster/shop/trait edits remain available. `_active_match_in_chat`
adds **group protection** (new group CMU matches are blocked while a HitFest
battle runs in that chat). Forward protection in `handlers/hitfest.py` rejects a
CMU-busy user at create/join. The saved-match **revive** bypass is patched to
refuse a HitFest-locked captain. MiniApp matches launch through Telegram commands
that already route via `_active_match_for_user`, so they need no separate patch.
Presentation is now **one canonical message** carrying the rich card and its
native keyboard, edited in place (a legacy `control_message` id is still
tolerated for battles mid-flight across a deploy).

Known limitation: without a unique DB lock row, two simultaneous starts could in
theory both pass the busy check — a pre-existing property of the infer-from-rows
design, mitigated by the per-chat asyncio lock and the optimistic revision lock.

## HitFest 2.0 — elite pool, ratings, arcade engine, tactics, Super Over rules (topics 9–13)

**Elite player pool — always 92+ (topic 9).** Allocation draws only real, active,
non-career CMU cricketers rated 92+ (`services/hitfest_players.py`), male and
female, every edition (`version`), across batting/keeper/all-rounder/bowling
roles. Each manager gets a **trio** — striker, non-striker, reserve — of three
*distinct real cricketers* (`pick_trios`, deduped by canonical identity
`parent_player_id or id`; different managers may share a cricketer). The AI
bowler for each round is a real 92+ card. Card snapshots are persisted in
`state_json` at allocation, so a later database rating edit can never change a
historical record. No fictional players remain on the live path (the old
`"Batter N"`/`"AI Pace"`/`"AI Spin"` generators are gone). **If the pool can't
supply a valid trio-per-manager + round bowlers, allocation is blocked and the
battle is cancelled with an admin configuration message — HitFest never
allocates below 92** (the synthetic fallback from the preview is removed from
live play; the legacy resolver is retained only to read pre-2.0 records). Before
the first delivery a manager may reorder their own trio (`🔀 Batting Order`,
a reorder — not an unlimited reroll) and mark `✅ Ready`.

**Ratings matter very little (topic 10).** Real OVRs stay visible, but the value
handed to the ball engine is compressed toward a neutral band
(`hitfest_ball.compress_rating`, 92–100 → ~1-point spread) and the bat–bowl
differential is clamped to a ceiling (`MAX_RATING_GAP`), so a 92 batsman beats a
99 bowler through shot selection. HitFest passes **no traits and no confidence
object** to the engine (both would stack a second rating-like bonus; bare Player
cards carry no owned traits anyway), so the compressed, gap-clamped rating is the
only identity tilt. Original database ratings are never modified. A calibration
simulation confirms a 92-vs-99 matchup scores boundaries at essentially the same
rate as 96-vs-96.

**Super Over V4 Arcade preset (topic 11).** A named preset
(`services/hitfest_arcade.py`) layers the reusable V4 components (V3 boundary
boost at reference 70, V4 confidence, tactical effectiveness, delivery/length
matching, pitch mods, execution, free-hit, momentum/pressure, real styles,
commentary) via `probability_engine.calculate_outcome` — the official Super Over
handlers are never invoked, so no match record is written. For a *suitable
attacking shot in favourable conditions* a HitFest-local run-reshape mixes the
engine's run distribution toward the arcade reference (Six 40 / Four 30 / Single
10 / Double 6 / Dot 6, with Wicket 5 / Wide 2 / No Ball 1 in the full reference),
lifting the **combined boundary rate toward the 70% conditional target** without
ever forcing an outcome — it only reshapes which run a *scoring* ball is, never a
wicket, extra or free-hit result, and a wrong/defensive shot gets no lift (full
engine risk). The denominator is defined explicitly and measured **both** ways by
`tests/test_hitfest_arcade.py`: per sampled delivery and per legal ball (the 70%
target describes the per-legal-ball rate; measured ≈67–68%). Distributions are
normalised with no negative weights and no guaranteed six; wides/no-balls do not
consume a legal ball; free hits allow only a run out.

**Tactical cricket intelligence (topic 12).** Controls map to real engine shots
(`Flick` added for the Yorker). `services/hitfest_tactics.py` maps a delivery
(length/variation + bowler style) to its cricketingly suitable shots (Yorker →
Flick/Drive, Bouncer → Pull, Full toss → Loft/Slog, Short & wide → Cut, Full →
Drive/Loft, Leg spin → Sweep/Loft, Off spin → Sweep/Slog, Slower → Drive, Good →
Drive/Defend/Loft). This drives the control suitability hint and the arcade lift
condition only — it never forces a boundary, and the shared engine's shot/length
mods, shot-matchup and rating-duel risk classes still penalise a wrong shot. All
managers in a round face the same prepared challenge (one real bowler + one
prepared variation/length sequence) with independent outcomes.

**Proper Super Over cricket rules (topic 13).** Each round is a fresh Super Over
innings per manager: three nominated batsmen, **two wickets end the innings**,
six legal deliveries. Strike rotates on odd runs; wides/no-balls extend the over
(no legal ball consumed, no rotation); a dismissed striker is replaced by the
reserve; free-hit protection holds. Individual batter scorecards (runs, balls,
4s/6s, dismissal), per-round AI bowling figures and accurate legal-ball counts
are tracked and shown. Multi-over modes aggregate each manager's round scores;
every manager bats every round and nobody is stopped for overtaking the leader
(highest-score competition). State is schema `v=3`; the manager aggregate
(`total`/`standings`/`reward_plan`/stats) is unchanged, and v1/v2 records still
render through the legacy fields.

**Ball-by-ball turn system (topic 14).** Timing is per DELIVERY, never per over:
a ready check of 30s, a turn-preparation window of 20s for the first ball of a
manager's over, and a 15s manual shot clock for every subsequent delivery
(`E.READY_SECONDS`/`PREP_SECONDS`/`SHOT_SECONDS`). The delivery timer starts only
when usable controls are published — the committed deadline and the delivery's
identity are stamped together in `publish`. Every delivery carries a committed
ticket (`E.delivery_ticket` → `state["delivery"]`): battle id, round id,
participant (manager DB id), battle-wide delivery sequence, the state revision
the controls were published at, the committed deadline and the authorised
manager (Telegram id). A valid shot is processed in order — validate ownership,
battle + revision, deadline; then calculate, persist the delivery, update the
score, confidence and striker, update provisional standings, and publish the
next delivery's controls.

On timeout the sweeper auto-plays **only the missed delivery** (a sensible
suitable shot via `E.auto_delivery`), marks it auto-played (`source="timeout"`,
`auto=True`) and continues ball-by-ball — it never auto-plays the rest of the
over for a single miss. Each ball records its source (`manual` / `auto` /
`timeout`) and sequence, so manual and automatic performance stay
distinguishable (the over strip tags auto balls). Consecutive timeout misses are
counted per manager (`missed`, reset by any manual shot); after a configurable
threshold (`hitfest.afk_misses`, default 3) the manager is AFK and the sweeper
fast-forwards their remaining balls on a short clock (`hitfest.afk_seconds`),
still one ball at a time and each marked auto-played. The voluntary *Auto play
over* button is the manager's own choice — it is neither a miss nor manual
participation. Ranked rewards require sufficient manual participation
(`E.manual_ok`, ≥ half of faced legal balls): a battle played entirely to the
clock credits no one. Only the authorised manager can bat a delivery; spectators
and administrators are rejected by the ownership guard (admins may only cancel).

**LIVE BATTLE CENTRE renderer (topic 15).** `handlers/hitfest.render` emits a
compact broadcast-style card — one canonical pinned, editable message from lobby
through result, keyboard as native inline markup **below** the body (never in the
rich body). Built from `services/rich_message.py` blocks (`heading`, compact
`table`, `details`, `pullquote`, `divider`, `mention`), mirroring the CIPL play
card. A pure view-model, `services/hitfest_arena.py`, computes every number from
one authoritative state snapshot so the native blocks and the HTML fallback never
disagree. The first screen shows event id, ruleset (Classic/Street), overs, round
and round progress (`R1 ✓ | R2 LIVE | …`), the NOW BATTING line (round score
`runs/wkts (o.b)`, cumulative TOTAL, previous rounds, round best, overall leader),
the THIS OVER timeline (`6 · 6 · WD · 0 · ○ · ○` — legend `0/1/2/3/4/6/9/W`, `○`
unplayed, WD/NB in chronological position without consuming a legal slot), a
factual evidence-based headline (boundary streaks only when the deliveries show
them; wicket/extra/free-hit/auto states), the at-the-crease table (two batsmen,
reserve noted, striker `*`), the real AI bowler + committed next delivery with an
accurate deadline, and distinct round-vs-overall lead intelligence. Five
client-side expandable `details` sections (live standings, round-by-round, batting
trio & bowling figures, battle intelligence, predictions & highlights) stay
collapsed. One-over Classic hides round totals, progress and Street bonus. The
final screen shows a podium pullquote (never a premature winner) and a Rules-only
keyboard; records/replay live in the expandable sections. Presentation only — no
simulation, probability, lifecycle or scoring change. The native blocks degrade
to rich HTML via `rich_message_html.render`, then to a compact always-valid HTML
fallback carrying the same first-screen numbers; no second scoreboard is ever sent
on an edit failure. Rendered examples are unit/snapshot tests, **not live-client
screenshots** (no live Telegram client was available).

**Auto-pinned centre, polls, spectators & drama (topics 16–20).** Presentation
and engagement only — no probability, lifecycle or scoring change; the ball
engine still gets `so_confidence=None` and empty trait lists.

- *Rich text (16).* `publish` sends exactly ONE representation: a native rich
  edit, which degrades to rich HTML inside `rich_message`, else a single compact
  `edit_message_text(fallback)`; it re-posts only when the message is gone
  (not-found / can't-be-edited) and swallows transient errors for the sweeper to
  retry — it never emits two scorecards.
- *Pinned Live Battle Centre (17).* The one canonical message is silently pinned
  on first publish (`pin_chat_message(disable_notification=True)`), tracked in
  `state["pin"]`; a reconstructed message re-pins (old one unpinned); pin
  failures are logged and never block play, and pin attempts are bounded. On a
  terminal status `hitfest_service.save` schedules cleanup by reusing the
  `deadline` column (`hitfest.pin_retain_seconds`, default 300s; cancelled/
  expired lobbies promptly), `due()` keeps terminal+deadline>0 battles sweepable,
  and the sweeper's `_pin_cleanup` unpins ONLY the HitFest message (never a
  blanket unpin, so unrelated pins are safe), marks it cleaned and clears the
  deadline.
- *Polls (18, `services/hitfest_polls.py`).* One winner-prediction poll opens at
  the `prediction` phase (anonymous, single-choice, options = manager names) and
  is stopped before the first competitive delivery; the crowd pick is resolved
  from the aggregate per-option `voter_count` at close (`resolve`, ties → every
  top manager, no votes → no pick). A void battle cancels scoring. One optional
  post-battle community rematch poll is sent at completion
  (`hitfest.post_poll`, default on). Lobbies outside Telegram's 2..10 option
  range skip the poll with a reported reason. **Aggregate-at-close only** —
  per-user prediction stats would need the bot to receive `poll_answer` updates
  (`bot.py` `allowed_updates`), a bot-wide change left as a deferred prerequisite.
  No betting/wagering. Every poll call is guarded so a poll failure never blocks
  gameplay.
- *Spectators (19).* The card invites **native** Telegram reactions (🔥 🚀 🐐 😂 💀);
  the bot does not process or tally them — zero infra change, no gameplay effect,
  no locks. Spectators follow the pinned centre, see provisional standings and
  scorecards in the expandable sections, and predict/vote only through the native
  polls. They never hit a `hf:` gameplay callback, so ownership and the global
  match lock are untouched.
- *Drama engine (20, `services/hitfest_drama.py`).* Pure, evidence-based
  announcements + a displayed, bounded momentum badge (every manager starts
  neutral). `over_achievements` reads committed deliveries (On Fire, Six
  Hat-Trick, Total Destruction, Ice Cold); `round_achievements` reads completed
  round summaries (Personal Best, Untouchable, Double Disaster, provisional New
  Leader). Achievements needing information the committed record does not carry
  unambiguously (Comeback King, Giant Slayer, Record Breaker) are omitted rather
  than fabricated. Nothing is fed to the ball engine — no probability change —
  and lead changes stay provisional until all managers finish.

## HitFest 2.0 — commentary, live intel, fair order, final podium (topics 21–24)

Presentation + fairness around the one canonical pinned message. The shared ball
engine, the ~70% arcade calibration, scoring aggregation and reward amounts/caps
are **byte-unchanged** (`services/hitfest_ball.py`, `services/hitfest_arcade.py`,
`engine/super_over_boundaries.py`, `services/probability_engine.py` have no diff
in this batch); topic 24 only DISPLAYS the already-credited `state["rewards"]`.

- *Commentary (21, `services/hitfest_commentary.py`).* A pure, offline library
  `COMMENTARY = {kind: [phrases…]}` for every event kind (six, four, nine,
  wicket, dot, extra, free_hit, boundary_streak, personal_best, rivalry, record,
  final_ball, new_leader, perfect_over) — factual, entertaining, non-abusive, no
  external AI API. `line(kind, *, seq, **fields)` picks **deterministically** by
  the committed delivery `seq` (`bank[seq % len]`) so a given committed ball
  always renders the same line (no edit thrash, no duplicate processing), then
  `.format_map` with a missing-key-safe dict. An unknown kind → "". The active
  card shows one flavour line keyed by the last delivery; highlights reuse the
  same banks + the drama log.
- *Optional event GIFs (21).* `_fire_major_gif` reuses the shared, admin-
  configured `event_media_service.fire_event_media` and fires ONLY when
  `hitfest.event_gifs` is enabled (**default off**) AND the event is **major**
  (six hat-trick / total destruction → `six`; decisive wicket → `wicket`;
  champion at completion → `match_won`). The existing 8s cooldown + admin-row
  requirement prevent flooding; it is a silent no-op on error and is fired from
  `callback`/`sweep` (which hold `context`), never from `publish`. The champion
  GIF fires once, tracked by `state["champ_gif"]`.
- *Live battle intelligence (22, `services/hitfest_intel.py`).* Pure,
  display-only (never fed to the engine). `intel_lines(s, p, career)` emits only
  the applicable lines: lead-to-overtake overall (final-ball phrasing only when
  `balls_left == 1`, skipped when already leading); personal-best proximity;
  provisional top-three move; career-six milestone and all-time record (from the
  `career` context); and an explicitly **conditional** ceiling — "up to X more
  off K balls if every ball is a six/nine (extras could extend the innings)",
  **never** a "guaranteed"/"maximum". `headline_intel` is the single most
  relevant line for the live card; the full set is in the Battle-intelligence
  expandable. Career/record context is HitFest-history only (no CMU-career
  coupling), computed once at `batting_order` by `hitfest_service._career_context`
  (which may read the DB) into `state["career"]` and read purely thereafter.
- *Fair batting order (23, `services/hitfest_engine.py`, schema `v=4`).* Round 1
  is shuffled with a battle-seeded RNG (`alloc_seed`, reproducible/persistent);
  `finish_turn` rotates the manager order each round (`players[1:]+players[:1]`)
  so batting-last is shared and no one always knows the live target last
  (`order_rotated` gates this on `v>=SCHEMA_VERSION`, so in-flight pre-21 battles
  keep their recorded order). The prepared bowling schedule is now indexed by
  **legal balls bowled** (`sum(d["legal"] …)`) rather than total over length, so
  a wide/no-ball no longer shifts every subsequent legal-ball challenge — each
  manager's Nth legal ball faces the same prepared delivery regardless of extras,
  and a re-bowl re-faces the same prepared ball. Scoring/`standings`/rewards are
  keyed by identity and unaffected; the arcade calibration was re-run and the
  ~70% reference is unchanged.
- *Final results & podium (24).* `_render_result` renders the spec FINAL RESULTS
  layout: a champion pullquote, a medal/rank list (🥇🥈🥉 then `4.`…) with
  `runs/wkts (overs)`, **MATCH AWARDS** from the pure
  `hitfest_drama.match_awards` (Six Machine = most sixes; Best Strike Rate over a
  min-ball floor; Clutch Moment = a boundary off the last legal ball; Best Over =
  highest single-round score — ties list every winner, an award with no basis is
  omitted), and the **actually credited** CXP from `state["rewards"]` (idempotent
  ledger values; an uncredited manager shows no reward suffix). The final-screen
  keyboard carries real engagement buttons `[📊 Records][🎬 Replay]` /
  `[Share Result][Close]` (+`[📖 Rules]`); **Rematch stays the topic-18 post-battle
  poll** (no fake new-lobby button — keeps the topic-15 rule). In `callback` these
  actions are handled **before** the owner/revision/deadline gates (as `rules` is)
  so they work on the deadline-0 final message: `records`/`replay` answer public
  alerts, `share` posts ONE forwardable summary once (`state["shared"]`), and
  `close` (owner/admin) retires the pin immediately and marks `state["closed"]`
  without destroying the record message. An optional podium IMAGE is gated behind
  `hitfest.podium_image` (**default off**) and reported as a safe follow-up — the
  text podium is always shown and never blocks commit.

## HitFest 2.0 — manager statistics & records (topics 25–28)

Records belong to the **manager** — the stable internal `User.id` (`p["user"]`),
never the randomly-allocated cricketers — so cricketer allocation never affects
career continuity. The shared ball engine, the ~70% arcade calibration, scoring
aggregation and reward amounts are **byte-unchanged** (`hitfest_engine.py`,
`hitfest_ball.py`, `hitfest_arcade.py`, `super_over_boundaries.py`,
`probability_engine.py` have no diff in this batch); the stats layer only READS
committed evidence.

- *Fact table (25, `HitFestManagerStat` in `models_hitfest.py`).* One row per
  `(battle_id, manager_id)`, materialised idempotently at the `awards→completed`
  transition (delete-then-insert, so a rules/schema change re-materialises
  cleanly) and derived purely from the battle's committed `state_json`. Unique
  `(battle_id, manager_id)`; indexes on `manager_id`, `(chat_id, completed_at)`
  and `(manager_id, completed_at)`. A one-time lazy `backfill(chat)` catches up
  battles completed before the feature (cheap no-op once caught up).
- *Pure extraction (25, `services/hitfest_stats.py`).* `extract(battle)` returns
  the per-manager rows, honouring every accuracy rule: only `completed` battles;
  wides never count as balls faced; team extras (`extras_team`) separate from
  batter runs (`raw_runs`); Street multiplier (`street_bonus`) separate from raw;
  a **36-run over** (`over36`) distinct from **six actual sixes**
  (`six_sixes_overs`); **outright wins** (`outright_win`, sole rank 1) distinct
  from **shared top** (`shared_top`); zero-dismissal averages handled by the
  aggregation layer; longest six/boundary streaks, free-hit balls/runs (the legal
  ball after a no-ball) and final-ball runs reconstructed from the ordered
  delivery log. A `METRICS` registry declares each leaderboard metric's
  aggregation + qualification threshold (SR ≥ 60 balls, average ≥ 10 innings,
  win-rate ≥ 10 battles). `tactical_splits` gives shot / pace-vs-spin /
  per-AI-bowler / manual-vs-auto splits from a manager's loaded battles.
- *Indexed query layer (`hitfest_service`).* `leaderboard(metric, …)` is an
  indexed `GROUP BY manager_id` aggregate with SQL `LIMIT`/`OFFSET` (sum/max) or a
  qualify-then-slice over the small grouped result (rate/average) — it **never
  loads battle JSON**. `career(manager_id, chat)` returns the headline card +
  recent-form strip; `manager_battle_ids` bounds any per-manager detail to that
  manager's own battles; `format_breakdown`, `top_rivals`, `head_to_head` and
  `rivalry_preview` power the profile and rivalry screens. Time windows reuse the
  shared IST `day/week/month_start_utc`; seasons reuse `season_service`.
- *`/hitrecords` (26).* A compact leaderboard screen with a metric-button grid
  (`[Runs][Sixes][Fours]` / `[Wins][Best Over][Strike Rate]` / `[More Records]`)
  and a `[‹ Prev][⚙ Filters][Next ›]` nav row — native buttons outside the text.
  Filters: today/week/month/season/prev-season/all-time, Ranked/Casual, per-format,
  Street/Classic, manual-only — each a cheap indexed `WHERE`. `/hittop` aliases it.
- *`/hitstats` (27).* A manager career profile (requester, an `@username`, or a
  replied-to user): headline card + RECENT FORM medal strip, with expandable
  sections (Overview, Batting, Formats, Shots, Pace vs Spin, Rivalries,
  Achievements, History, Ranked). Figures the fact table does not support
  (ranked points, career rank, weekly/seasonal championships, title defenses) are
  shown as an honest **"not yet tracked"** state — never fabricated.
- *`/hitvs @username` (28).* Head-to-head over battles **both** managers played:
  shared battles, finishing above/level/below, **outright battle wins kept
  distinct from finishing above the rival**, runs, sixes, fours, best scores,
  podiums, average finishing position and recent H2H form. A compact rivalry
  preview is also snapshotted at `batting_order` (`state["rivalry_preview"]`) and
  shown on the live card when two established rivals meet (read-only).
- *Ownership (26–28).* All three screens use a dedicated `hfr:` callback
  namespace with the requester's Telegram id in a `button_access` owner tag
  (`hfr:u<tg>:…`), so only the command requester can navigate — enforced by
  `button_access` before the handler and re-checked inside it. Navigation is
  stateless (no DB write, no duplicate processing) and never acquires a lock or
  touches the battle lifecycle.

## HitFest 2.0 — ranked, achievements, challenges, weekly championship, predictions (topics 29–33)

The manager **progression & competition** layer on top of the Topic-25 fact
table. All records belong to the stable internal manager id; everything is
derived from committed battles (so it can be rebuilt). Six isolated tables in
`models_hitfest.py` — `HitFestManagerProfile`, `HitFestRankedEvent`,
`HitFestAchievement`, `HitFestChallenge`, `HitFestPrediction`,
`HitFestChampionship` — and **no** CMU table is touched. Processing attaches to
the idempotent `awards→completed` hook via `hitfest_service._post_complete`
(each step keyed by battle, fully guarded). The shared ball engine, the ~70%
arcade calibration and scoring are **byte-unchanged** this batch; all CXP rewards
still go through the capped, idempotent `community_xp_service.award_xp`.

- *Ranked HitFest (29).* `services/hitfest_ranking.py` is a pure multiplayer-Elo:
  each manager is scored pairwise vs every other by **finishing position**
  (shared finish = half), with a larger `K` while **provisional**, a mild bounded
  lobby-size scale and a **familiarity** damping factor; RP floored at 0.
  Divisions: Bronze 0 · Silver 500 · Gold 1000 · Diamond 1500 · Master 2000 ·
  Legend 2500 · Immortal 3000+. `apply_ranked` rates a battle only when it is
  completed, flagged `ranked`, in a **standardized Classic format**
  (`super_over`/`power_bash`/`boundary_blitz` — Street Mayhem and the disabled
  experimental modes are excluded from RP) and has **≥2 distinct managers who met
  the manual-participation bar** (AFK/auto managers earn nothing and are not
  counted as opponents). The `HitFestRankedEvent` ledger (unique
  `(battle,manager)`) makes it idempotent and gives an auditable RP history;
  familiarity shrinks repeat gains vs the same recent opponents, and Elo already
  drives beating a far-weaker opponent toward ≈0. `/hitranked` shows the
  requester's RP/division/ladder rank and the ladder. Validation is long-term
  **behavioural** (simulation), not fixed deltas.
- *Achievements & titles (30).* `services/hitfest_achievements.py` is a
  declarative registry (key → label, equippable title, predicate). Covers firsts,
  power-hitting milestones (Power Hitter 100 / Six Machine 500 sixes, Boundary
  Emperor 1000 boundaries), single-over feats (Perfect 36, Total Destruction),
  competitive (HitFest GOAT 100 wins, Ice Cold 10 final-ball wins, Unstoppable 5
  in a row, Veteran 500, Podium King 100, Rival Slayer), championship (Weekly /
  Seasonal) and prediction (Master Predictor / Crowd Favourite). `Ice Cold` uses a
  derived `final_ball_win` fact measure (`hitfest_stats` SCHEMA bumped to 2;
  `backfill` re-materialises stale-schema rows). `unlock_achievements` inserts any
  newly-met keys once (unique `(manager_id,key)`). Titles are **cosmetic only**
  (no gameplay advantage); `/hittitles` equips one (owner-locked `hfr:` screen),
  shown on `/hitstats` and `/hitrecords`.
- *Daily & weekly challenges (31).* `services/hitfest_challenges.py` declares
  daily/weekly challenges with a deterministic **rotating set per period**
  (`current_keys`). Progress is driven **only by committed battle evidence**
  (`metrics_from` a fact row + the fully-manual signal); `advance_challenges`
  increments each manager's active challenges, counting each battle at most once
  (`applied_battles` guard), and auto-credits the reward via `award_xp`
  (`hitfest-chal:{period}:{key}:{mgr}`) under the existing caps — a capped reward
  stays unclaimed to retry. `/hitchallenges` shows progress bars.
- *Weekly championship (32).* `services/hitfest_championship.py` scores each
  performance **normalized** (runs-per-ball rate + placement bonus, so a longer
  format can't dominate on total runs) and takes each manager's **best 10**
  eligible ranked performances per week. `finalize_week` is **lazy and
  idempotent** (on first access after a week boundary it finalizes every finished,
  not-yet-finalized week from the ranked fact rows into `HitFestChampionship`),
  reads the fact table only — **weekly resets never erase career statistics** —
  and records category winners (Six Machine, Best Over, Best Predictor, People's
  Champion). Week boundaries use a configurable IANA tz (`hitfest.week_tz`,
  default the shared IST week). `/hitchampions` (`/hitweekly`) shows the live
  week, last week's champion + awards, and a permanent Hall of Fame.
- *Spectator prediction statistics (33).* The winner-prediction poll is opened
  **non-anonymous** so per-user votes arrive as `poll_answer` updates (`bot.py`
  `allowed_updates` gains `"poll_answer"`). A scoped `PollAnswerHandler` records
  only the HitFest prediction poll into `HitFestPrediction` (the **last vote
  before close wins**; a retraction clears it) — every other poll is ignored.
  `resolve_predictions` runs at completion, marking each vote correct/incorrect
  vs the **actual champion** and flagging `unpopular` when the winner wasn't the
  crowd favourite; **cancelled/void battles never reach completion**, so their
  predictions stay unresolved and are excluded. `/hitpredictstats` (self,
  `@username` or reply) shows total/correct/accuracy, current & best streak,
  correct-against-the-crowd, most-backed manager and weekly/seasonal predictor
  rank. **No wagering/entry fee** anywhere.

## HitFest 2.0 — random battle conditions (topic 34)

Optional, shared, per-battle **conditions** that tilt how a round plays, all
through the existing bounded levers (`services/hitfest_conditions.py`, a pure
**versioned** registry — `CONDITIONS_VERSION`). The eight conditions and their
bounded effect:

- *Highway* — a flat road (`Flat` surface, boundaries flow).
- *Pocket Stadium* — short boundaries (`Hard` + a bounded boundary-reference lift).
- *Under the Lights* — dew; the ball skids on (`Flat`, mild batting tilt).
- *Pace Assault* — elite fast bowlers (`Green` + a 92+ **pace** bowler bias).
- *Spin Attack* — elite spinners (`Dusty` + a 92+ **spin** bias).
- *Yorker Challenge* — death specialists (a 92+ **death** bias + a yorker-length bias).
- *Full Toss Festival* — hittable lengths (fuller-length bias + a boundary lift).
- *Nightmare Over* — a brutal bowling challenge (`Green` + hard-length bias + lower
  boundary reference).

Every modifier is **bounded**: the pitch is one of the eight
`engine.pitch_registry` surfaces (reusing the capped `probability_engine.PITCH_MODS`
shifts); the per-ball boundary reference is clamped to `[60, 80]` around the arcade
default of 70; the length bias only *steers* the already-prepared shared schedule
with a bounded probability. A `bowler_bias` changes **which** 92+ bowlers are
picked — never the 92+ requirement, and it tops up from the full 92+ pool rather
than ever blocking allocation.

- *Fairness.* The condition is chosen and **persisted** at the allocation step
  (`state["condition"]` + `state["cond_v"]`), it sets the battle's `pitch` (one
  source of truth), and the round's bowling schedule is built **once and shared by
  every manager**, so all managers face the *equivalent* challenge. It is never
  re-rolled once committed (guarded by `cond_v`).
- *Ranked is controlled and versioned.* Ranked draws **deterministically** (seeded
  by the battle id) from `RANKED_SAFE` — the symmetric subset that **excludes**
  `nightmare_over` and `full_toss_festival` — and ignores any hand-picked menu
  value, so no one can select a favourable ranked condition. **Casual** supports
  all eight (a host menu pick that cycles 🎲 Random → the eight, or a seeded random
  draw). The committed condition shows on the lobby and the live card.

## HitFest 2.0 — optional Arcade power cards (topic 35)

An **isolated, experimental** ruleset (`services/hitfest_powercards.py`),
**disabled by default** (config `hitfest.power_cards_enabled`, admin-enablable
after validation) and **never active in Ranked**. Six cards, an equal allowance
per participant (`ALLOWANCE_DEFAULT`), no paid advantages:

- *💥 Double Impact* — the next scoring ball's runs are doubled (capped at 12).
- *❤️ Extra Life* — survive the next wicket, once.
- *👁 Perfect Read* — read the ball; the next scoring shot bumps up one bucket.
- *⚡ Power Surge* — for this over, a 1 or 2 may be promoted to a four.
- *🎲 Wild Card* — a random *beneficial* bounded effect on the next ball.
- *🧊 Ice Man* — survive the first wicket of this over, once.

Every effect is **bounded** and **one-shot**, and is applied to the
**already-sampled** delivery outcome — the shared ball engine is never asked to
re-sample, so standard (cards-off) resolution is **byte-identical**. Activation
has clear timing (a pre-ball card arms for the very next ball; a pre-over card
covers the current over) and is tracked persistently per manager in
`state["players"][i]["cards"]`. Duplicate activation is prevented twice over: the
one-shot `used` ledger in the model, and the revision-guarded, active-batter-only
button in the handler.

- *Separate records (no contamination).* Because a card can alter a wicket or the
  runs — and so the battle result — any battle in which a card was used is flagged
  `modified` on every one of its `HitFestManagerStat` rows (`hitfest_stats`
  `SCHEMA` bump + re-materialise). **Standard leaderboards, career, ranked RP and
  the weekly championship all exclude `modified` rows** (`_apply_filters` and
  `career()` add `modified == 0`; `apply_ranked` refuses a modified battle). So a
  power-card game never contaminates standard Super Over records; a future opt-in
  Arcade view can surface the modified rows on their own.

## Topic 36 — Highlights & replay

Replay re-displays a completed battle's **committed evidence**; it never
re-simulates. Each delivery already stores outcome/runs/legal/manual/shot/
batter(index)/round/seq/source/variation/length; Topic 36 adds the battle-level
probability-model stamp (`state["model"]`) and a per-delivery confidence snapshot
(`delivery["conf"]` = the striker's runs/balls going into the ball). Bowler
identity is recovered from `state["schedule"][round]`. Together these make the
stored log self-contained for replay.

- **`services/hitfest_highlights.py`** (pure): `highlights(state)` → an ordered,
  evidence-gated reel (consecutive-six bursts, both-wickets-lost overs with the
  bowler named, Perfect 36 / six-sixes, a decisive final-ball boundary, the
  biggest over, and the champion + victory margin — capped at `MAX_HIGHLIGHTS`).
  `replay_balls(state)` → every committed delivery as ordered display rows;
  `ball_line(row)` → a compact one-line rendering. Nothing is fabricated and
  nothing is recomputed.
- **Paginated replay screen** (`handlers/hitfest._replay_view`, `hfr:` screen
  `rp`): page 0 is the numbered highlights, later pages are the ball-by-ball log
  (`_REPLAY_PAGE` per page) with `[‹ Prev][Next ›]` native nav. Owner-locked and
  stateless (no DB write). The final card's `[🎬 Replay]` button opens it as a
  fresh owner-locked message instead of flooding the group with per-ball posts.
- **`/hitreplay [id]`** opens the replay of a completed battle (the chat's latest
  completed battle when no id is given), via the new one-row
  `hitfest_service.latest_completed(chat)` helper (never a `history()` scan).

## Topic 37 — Rematch system

The completed-battle keyboard is the confirmed layout, every button functional:

```
[🔁 Rematch]  [🗳️ Vote Format]
[📊 Records]  [🎬 Replay]
[📤 Share]    [❌ Close]
```

- **🗳️ Vote Format** opens the single community "which format next?" poll
  (`hitfest_polls.format_vote_spec` → options map 1:1 to format keys). One poll
  only — a duplicate tap never opens a second; persisted via `message_ids` (no
  revision bump) so a stale final message keeps working. Spectators may vote; the
  aggregate seeds the rematch default.
- **🔁 Rematch** opens **one** fresh lobby with a **new battle id** in
  `registration`. Duplicate lobbies are prevented atomically by the one-live-
  battle-per-group slot (`hitfest_service.rematch` → unique `active_slot`); a
  second tap answers "Rematch already started" and global protection is honoured.
  **No previous participant is auto-joined and no match lock is auto-acquired** —
  the new lobby starts with zero players, so everyone (including the tapper) must
  explicitly Join via the normal flow (with the global-availability check). The
  new battle back-points to its parent (`state["rematch_of"]`) and the parent is
  linked (`state["rematch_child"]`). Fresh random 92+ elite trios/bowlers are
  allocated at the new battle's allocation phase (seeded by its own id). A resolved
  format vote pre-selects that format (Casual also carries the previous condition;
  Ranked re-draws from the controlled ranked-safe subset at start).

## Topic 38 — Admin dashboard + bot-executed action queue

The web dashboard **never calls Telegram and never releases an active match
lock**. It only writes rows to a persistent queue; the bot sweeper is the
**exclusive executor** of the Telegram side, so the website can never compete
with the bot's render loop.

- **`models_hitfest.HitFestAdminAction`** (isolated table): chat/battle, action
  (`cancel`/`recover`/`rebuild`/`close_poll`/`reconcile_lock`), params, status
  (`queued`/`claimed`/`done`/`failed`), the battle `revision` at request time,
  `attempts`/`max_attempts`, timestamps, `result`, `requested_by` (audit).
- **`services/hitfest_admin.py`**: `enqueue` (web side; rejects unknown actions),
  `claim_next` (atomic `queued→claimed` conditional UPDATE guarded by id — two
  workers never run the same action; exhausted rows are marked failed), `record`,
  `requeue` (bounded retries → failed once the budget is spent), `pending`,
  `recent`, and `apply(action)` — the DB-only mutation that returns the Telegram
  side-effects (`stop_poll`/`unpin`/`reshow`). `apply` is **idempotent** (an
  action whose end-state already holds succeeds as a no-op) and
  **revision-validated** (a state-changing action is marked failed, not applied
  blindly, when the battle has moved past the requested revision).
  `reconcile_lock` releases the slot **only** when the battle is provably
  terminal/competitive-done (`hitfest_service.release_slot`), never an active one.
- **Bot executor**: `handlers/hitfest._drain_admin_actions` runs at the top of the
  2s `sweep` job — claims each action, applies it and performs its Telegram
  side-effect under the per-chat lock, and records the status; transient failures
  re-queue within the bounded budget.
- **Web** (`admin_hitfest.register_hitfest_admin`, wired in `admin.py`, nav link in
  `base.html`, template `templates/admin_hitfest.html`): Configuration (reads/
  writes the `hitfest.*` block via `community_config_service`; the 92+ requirement
  is read-only; config edits never alter a live battle's frozen ruleset),
  Monitoring (live battles, pending-render flag, queued/recent actions), and
  Admin actions (every sensitive action `login_required`, audited via `log_admin`,
  and **enqueue-only**), plus a read-only committed-delivery evidence view. The
  canonical `hitfest` config defaults now live in `community_config_service.DEFAULTS`.

## Restart & recovery (Topic 42)

HitFest is driven entirely by the persistent `state_json` + the 2s sweeper, so a
bot restart resumes a live battle automatically from the **last committed
delivery** — nothing committed is ever re-simulated. Topic 42 adds a
**verified-downtime grace** so a manager is never penalised for server downtime:

- A module boot marker `handlers/hitfest._BOOT_AT = int(time.time())` is the
  **incident id** for this process. `_downtime_grace(b)` treats a battle whose
  per-ball `deadline` **predates `_BOOT_AT`** as having lapsed *while the bot was
  down* (not during live play) and grants a single fresh full shot clock —
  deduplicated per incident via `state["recovered_for_boot"]` (one grace per
  verified downtime incident, re-granted only on a genuinely new boot, never twice
  within one outage, never once per battle).
- The fresh timer is re-stamped at the next `publish` (grace sets `deadline=0`),
  so the clean shot clock starts **only once usable controls are restored**. A
  deadline that lapsed *after* boot is an ordinary AFK miss and still auto-plays
  exactly one ball. The same one-per-incident grace restores an elapsed
  `ready_check`/`prediction` window that no one could act in during the outage.
- `hitfest_engine.active_state_ok(state)` is a cheap, tolerant structural check;
  an `active`/`round_done` battle whose committed state is incomplete is routed to
  `interrupted` (surfaced for admin recovery via the Topic-38 queue) rather than
  crashing or inventing a result.
- Every autonomous recovery decision is logged to the isolated, append-only
  `models_hitfest.HitFestRecoveryEvent` table via `services/hitfest_recovery.py`
  (`record`/`recent`; kinds boot_grace / interrupted / recovered /
  cancelled_stale), giving a persistent audit trail separate from the admin-action
  queue and the user economy ledger. Scores, wickets, batting order, player
  allocations, the prepared bowling schedule and the match reservation all come
  straight from the committed state, untouched.

## Global match protection / reservation (Topics 8, 41)

HitFest reuses CMU's existing inference-based one-game reservation — there is no
separate reservation table (adding one would be the redundant architecture the
design avoids). `handlers.match._active_match_for_user(session, uid, *,
include_events=True)` is **user-scoped** (spanning DMs, other groups and every
mode) and already folds in the live HitFest battle a manager is in (via
`include_hitfest` → `hitfest_lock.busy_shim`); `_active_match_in_chat` is the
per-chat twin. Every Telegram match-start gate consults it with
`include_events=True`, so a HitFest-locked manager is refused everywhere and a
CMU-busy manager cannot start/join HitFest. The Mini-App match-start endpoint
(`/api/webapp/match/init`) — the one CMU start surface outside those command
gates — adds a minimal, **fail-open** HitFest guard (refuse a manager in a live
HitFest battle, only on a genuine first start), so mutual exclusion holds across
modes, groups, DMs and the Mini-App. Raw per-delivery evidence lives in
`state_json` keyed by a monotonic `delivery_seq`; cosmetic message-id writes use
`hitfest_service.message_ids` (no revision bump → no render churn), keeping the
canonical message stable.

## CMU-bot isolation (Topic 43)

HitFest never affects normal CMU gameplay. It is gated by `allowed(chat)`
(`HITFEST_ENABLED` env + group chat); with
the flag off, `/hitfest` and every `hf:`/`hfr:` callback refuse, and the sweeper
cancels any live battle in a now-disabled chat (freeing the global slot). The sole
cross-mode coupling is global match protection, through two fail-open hooks in
`handlers/match.py` and `services/hitfest_lock.py` — a HitFest read error there
never raises into or wrongly busies a CMU gate. The shared ball engine
(`probability_engine.py`, `engine/super_over_boundaries.py`) and the arcade preset
(`services/hitfest_arcade.py`, `services/hitfest_ball.py`) are untouched by the
hardening batch; the CMU Super Over boundary reference stays 60.0 while HitFest's
~70% reference is isolated to its own arcade preset.

## Migration & backward compatibility (Topic 44)

HitFest shipped a *preview* before 2.0. The preview modelled each manager as a
single-aggregate batter (no per-batsman innings) and ran a **three-wicket**
round; 2.0 uses a three-batsman innings with strike rotation and a **two-wicket**
round. The models are structurally incompatible, so a preview battle cannot be
continued under the 2.0 engine without reinterpreting its ruleset — which is
forbidden. The persistent discriminator is the schema version pinned in
`state_json`:

- `v` **missing or `v < 2`** → a **legacy** (preview) record.
- `v >= 2` → a **HitFest 2.0** record (`hitfest_service.create` sets `v=2`;
  `hitfest_engine.start` sets `v=SCHEMA_VERSION` = 4).

**Self-documenting ruleset pin.** A 2.0 battle stamps `state["wicket_limit"]`,
`state["legal_balls"]` and `state["ruleset_v"]` at `start()`, and `over_done`
reads them back exactly, so the ruleset a record ran under is never silently
re-interpreted. A bare/pre-pin state keeps the 2.0 default (2 wickets / 6 legal
balls). `LEGACY_WICKET_LIMIT = 3` documents the preview round. **A historical
three-wicket battle is never treated as a two-wicket Super Over.**

**Completed legacy battles are preserved.** Their `state_json` is never rewritten.
Their trustworthy manager aggregates (credited runs, sixes/fours/nines,
boundaries, wins, podiums, best over) import into the fact table via
`hitfest_service.backfill`. Delivery/round-derived **advanced stats** (raw
batting runs, strike rate, boundary %) are **unavailable** for them — recorded by
a new fact column `has_rounds = 0` — and those metrics (`requires_rounds=True`)
exclude `has_rounds = 0` rows at the query layer rather than ranking a fabricated
zero. Missing shots, player identities and deliveries are never estimated.

**In-flight legacy battles are safely cancelled**, never driven under 2.0 rules.
The sweeper (`handlers/hitfest._sweep_one`) cancels any live-play battle with
`v < 2` (freeing the match slot, scheduling pin cleanup) and records a
`cancelled_stale` recovery event. `services/hitfest_migration.py` exposes the
same policy as an explicit, dry-runnable operation for an operator / the admin
dashboard: `legacy_inflight`, `cancel_legacy_inflight(dry_run=...)`,
`import_completed`, `classify` (Classic / Street / experimental / legacy split)
and `report`.

**Existing-database migration.** HitFest tables are otherwise created only by
`create_all` (fresh DBs), so a production database predating the fact-table
columns never received them. `database._migrate_add_columns()` now ALTER-adds
`hitfest_manager_stats.modified` and `hitfest_manager_stats.has_rounds` (both
additive, safe defaults); the fact table is re-materialised from committed
evidence regardless.

### Safe rollback

The migration takes no destructive or irreversible step, so rollback is
low-risk:

1. **Revert the code** by checking out the pre-Topic-44 commit. The extra
   `has_rounds` / `modified` columns are additive with safe defaults and are
   harmless to older code; they can be left in place.
2. **Rebuild the fact table** at any time — it is derived data. Delete its rows
   and call `hitfest_service.backfill(chat)` (or
   `hitfest_migration.import_completed(chat)`); materialisation is idempotent and
   reads only committed battle evidence.
3. **A wrongly-cancelled battle** leaves an auditable `cancelled_stale`
   `HitFestRecoveryEvent` row and its committed `state_json` intact, so the
   decision is traceable and the record is not lost.

No legacy `state_json` is ever modified, so the source of truth for every
completed record is preserved across the migration and any rollback.
