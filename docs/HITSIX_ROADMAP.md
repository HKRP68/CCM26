# HITSIX — Road to Legend

## Phase 1 (implemented)
- Enabled automatically after deployment and additive schema initialization. No environment configuration is needed. Optional emergency override: HITSIX_DAILY_ENABLED=0.
- /hitsix [anchor|balanced|aggressive|destruction] — default balanced. One official over per Telegram identity per UTC day. Six legal balls or two wickets; no extras in this first version.
- /hitcareer — global personal career, best, boundaries, wickets and daily streak.
- /hitday — originating group's daily top ten, tied totals share displayed rank.
- /hitcareertop — originating group's all-time top ten.
- /hittrain [approach] — unrestricted practice, no writes.
- All group/supergroup commands require existing CMU registration, but not official-GC membership. No private chat support in this stage. Existing /profile and /hittop remain unchanged.
- Server-side random outcomes, unique global daily key, durable result replay, no reroll across groups or process restarts. A day is UTC, not user/device timezone. Result contributes to its first group only.
- No changes to CMU wallets, HitFest gameplay, CXP, RP, roster or HT. No token minting.
- Rule weights are provisional and intentionally simple; validate balance before launch.
- No standalone bot, Mini App or new database connection yet. The table is isolated in current database. Can migrate independently later.
- Feature switch defaults on. No external API or scheduler needed.

## Phase 2 (this PR)
- /hitpitch previews the shared UTC daily pitch/bowling challenge and four approach probabilities before using the official attempt.
- Six versioned conditions: Flat Track, Swing Assault, Spin Trap, Short-Ball Storm, Yorker Lockdown and Under the Lights. All users face the same daily condition; each approach has different risk and scoring weights. Actual results remain server-random.
- /hittrain uses today's challenge and provides feedback without saving any result or awarding XP.
- Career XP is derived from immutable official stats: 10 per official day + 1 per run + 2 per six + 1 per four. This applies retroactively to Phase 1; XP is not a wallet, not HT and not a performance boost.
- Existing daily attempts cannot be rerolled. If Phase 1 attempts already exist on deployment day, keep classic rules for that entire UTC day. Deploy with one active bot worker to avoid old/new rule overlap.
- No new tables, environment variables, scheduler, or currency integration. V2 conditions and weights are versioned and must not be changed in place. Daily rules remain six legal balls or two wickets, without extras.
- Approach weights are provisional; validate long-run balance before introducing attributes or ranked incentives.

## Later phases (not implemented)
3. Career attributes, levels, achievements, designations, records and profile V2.
4. Consensual duels, expiry, persistent challenge state, rivalry records; no HT.
5. Clubs, group wars, membership and anti-switch rules.
6. Cross-group leagues and championships with comparable scoring and qualification.
7. HT only for verified eligible Ranked HitFest podiums; transactional ledger, global caps, anti-collusion, pending settlement, confirmed purchases and cosmetics.
8. Standalone Mini App, signed Telegram initData, backend API, 3:2 Telegram card, Profile V2, store, wallet, fair play. Decide service/database split before deployment.


## Phase 2.5 — local tournament beta
Commands: /hitleague (help); /hitleague survival 16; /hitleague pvp 3 2;
 /hitleague relay 3 2; /hitleague king 3 4; /hitleague triple 3 3;
 /hitleague swiss 3 8; /hitleague league 3 4; /hitleague knockout 3 8.
Team format arguments: managers/team, number of teams. Register with /htjoin
(for Survival), /htjoin 1 etc. for team selection. /htleave before start.
A group administrator creates the tournament. Host /htstart once full,
/htcancel; /htlive, /httable, /htrecord [event_id].
- A: survival 4–64, half eliminated, equal prepared AI bowling, cutoff tie-break
  and a two-person human-controlled final. Repeated unresolved ties advance
  together or yield shared champions.
- B: two teams 2–11 managers each; registration order maps opposing roles.
  Equal full innings quotas, six legal balls or two wickets per manager, no
  early chase finish or extras in this first version.
- C: king queue, each challenger once; relay is equal-quota team PvP with
  cumulative scores (no probability-changing momentum yet).
- D: triple six-leg rotation; Swiss 4/8 teams, exact pairing minimizes rematches.
- E: single round robin + seeded top-four playoffs, Swiss + top-four playoffs,
  and knockout. Standings use points, aggregate run difference, runs, team ID
  for deterministic seeding (not NRR). Tied elimination fixtures replay up to
  three times, then a tied final shares its result or event ends unresolved.
- Shared versioned JSON state, PostgreSQL row lock, persisted shot/bowling
  choices, one-use delivery sequence, ownership validation, no pending selection
  in public cards. 40s committed clock, five automatic selections per manager per
  event, sixth abandons event instead of fabricating a result. Registration
  expires after 15 min. /htlive restores current controls.
- Tournament joins use existing CMU user busy checks; existing HitFest lock
  readers also see local tournament slots. Entrants stay reserved for the whole
  event. HitFest and local tournaments share a PostgreSQL advisory lock for
  group admission. Verify concurrency with other existing CMU start paths.
- Local beta: no actual elite cricketer allocation, captain ordering, substitutes,
  toss, persistent team identity, automated calendar, per-manager stats
  materialization or full replay UI yet. All users have the same probabilities.
  No HT, XP, RP, CXP, coins, gems or roster writes.
- F: /hitleague franchise 3 4, /htcaptain <team>, /htjoin to consent to
  the draft, /htstart to initiate snake draft, /htpick <ID> (or reply) by
  the current captain. Final pick starts the league. No auction purse, trading,
  or forced recruitment. /hitleague worldcup 3 4 creates a host-group event;
  /htcupjoin <event_id> from each originating group; /htcupleave <event_id>
  before registration closes. The first member must be
  a group administrator. All matches run in the host group, with membership
  checked on start. No automatic qualifiers or mirrored cross-chat fixtures
  yet. Group and franchise squads are event-scoped, not persistent clubs.
- No new environment variable. Additive table on boot. Test all modes,
  concurrent callbacks, restart/timeout, old HitFest admission and rich display
  before deploying. Database row locking requires PostgreSQL for production.


## Phase 2.5G — CIPL-style admin website
- Existing admin navigation: HitSix Tournaments, /hitsix-tournaments and
  /hitsix-tournaments/<id>. Uses existing admin login and CSRF protection.
- Create any of the ten modes by name, select a known host group and a
  registered Telegram group administrator, choose team size/count and
  registration duration. Bot verifies host authority and announces the event.
- Configure rules before any entrant/invitation, rename event-scoped teams,
  invite managers through target-owned Telegram buttons, revoke invitations,
  remove or move consenting registered managers, and order eligible squads.
  World Cup still requires originating group registration.
- Website start/cancel, pause/resume, republish current controls, extend the
  open registration clock, commissioner franchise picks (audited), manual or
  scheduled fixture/round release, and future numbered fixture plans. Future
  plans are fixture-number based, not fixed pairing IDs; replays consume a
  number. All times UTC. A past planned time waits for explicit release.
- Read-only live scores, standings, upcoming pairings, completed fixture
  records, manager stats computed from committed deliveries, last 100 balls,
  and website action receipts. Hidden selections are not rendered.
- Web actions are queued in a separate additive table; bot alone executes
  mutations and Telegram publishing. Revision guards prevent stale writes.
  Abandoned claims are marked uncertain, not blindly retried. Admin log
  records requests; queue receipts record execution outcome.
- No new environment configuration, no forced enrollment, no wallet rewards
  or manual score fabrication. Actual batting/bowling and consent remain in
  Telegram. No full public Mini App, fixed-pairing scheduler, roster transfer
  during play, substitutions or controlled-result simulation in this beta.
