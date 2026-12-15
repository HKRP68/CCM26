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
