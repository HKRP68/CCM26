# Global player catalogue synchronization

The master Player.id identifies a specific card edition. Standard application ORM
edits (including single edits, CSV overrides, gender import and bulk buy
restrictions) refresh linked current Challenge Data and applicable current
display labels in the same transaction. The new revision table is created by the
normal init_db missing-table inventory. Processes check that single revision
on demand at most every 30 seconds; existing catalogue cache TTL remains as
fallback. No periodic whole-table reload was added.

Publishing/trading auction or draft squads uses master ID rather than the
mutable display name and refreshes the current roster profile. Acquisition
prices, roster IDs, tier, pick order and competition metadata are retained.
Auction setup queued lots and unpicked setup draft entries are refreshed;
ongoing auctions/drafts retain their contractual snapshots. Existing base
prices and tiers are not recalculated automatically. Completed auction records,
finished season archives, live/paused match state, original scorecards, rewards
and evidence are not rewritten. New matches read the refreshed roster.

Same-name editions remain separate. Name collisions on a constrained roster
or draft pool must roll back rather than merge cards. Unlinked custom players
are not matched by name. Raw SQL and ORM bulk statements outside covered
application paths do not fire before_flush; use the application update path.
Already-open Telegram messages and images cannot be globally edited in place.

Before production rollout: run tests/test_player_catalogue_sync.py,
tests/test_missing_player_recovery.py, the auction/draft publish suites and
PostgreSQL concurrency tests; confirm the revision table exists and check
multi-process cache refresh. Tests were added but not executed by the connector.
