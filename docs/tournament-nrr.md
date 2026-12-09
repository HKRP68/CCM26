# Tournament NRR

The official table and qualification scenario calculator use cumulative runs divided by legal balls / 6, with the full allocated quota charged for an all-out innings. Actual scorecard balls are never overwritten. No-result matches and incomplete score evidence contribute no NRR. Super Over runs are outside regulation innings.

For Studio stages, carry.nrr_mode accepts reset, full, selected_results, or percentage. Full/selected-results points carry defaults to matching NRR carry; rank/manual/reset and percentage points default to reset unless explicitly configured. Percentage NRR carry weights runs and balls together. Previously frozen final tables and published qualifiers are not silently reseeded.

Use /tnrr #18 Lions or /tnrr #18 for a breakdown. Admin /tnrr rebuild 18 recalculates legacy standings; active Studio tables recalculate on read. Review frozen stages manually.

This change covers ordinary equal-quota limited-overs fixtures, including Season 6 T20. Historic rain/DLS-adjusted ODI records do not always persist revised quota/target metadata; full historical DLS correction requires a separate evidence migration. Do not treat ordinary quota fallback as verified DLS accounting. 
