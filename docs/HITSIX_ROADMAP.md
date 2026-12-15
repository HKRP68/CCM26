# HITSIX — Road to Legend

## Phase 1 (this PR)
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

## Later phases (not implemented)
2. Daily challenge conditions, XP and more tactical decisions; training feedback.
3. Career attributes, levels, achievements, designations, records and profile V2.
4. Consensual duels, expiry, persistent challenge state, rivalry records; no HT.
5. Clubs, group wars, membership and anti-switch rules.
6. Cross-group leagues and championships with comparable scoring and qualification.
7. HT only for verified eligible Ranked HitFest podiums; transactional ledger, global caps, anti-collusion, pending settlement, confirmed purchases and cosmetics.
8. Standalone Mini App, signed Telegram initData, backend API, 3:2 Telegram card, Profile V2, store, wallet, fair play. Decide service/database split before deployment.
