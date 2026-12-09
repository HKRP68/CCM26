# Context-Aware Commentary V2 — first release (P0 subset)

Enable the new deterministic commentary in the existing pinned tournament Live Match Centre with `CMU_CONTEXT_COMMENTARY_V2=1`. Default off. Revert or unset to restore existing rendering. No separate messages, API credentials, database migrations, changes to delivery odds, or simulation RNG. Existing admin packs and archives stay untouched. The existing pinned-message scheduling and access rules are retained.

The pure engine reads the selected innings' version-1 recorded delivery stream, checks contiguous sequence and inning order, legal/wicket types, score and legal-ball reconciliation and complete start evidence. It keys batter memory on roster IDs, tracks dot/wicket/boundary sequences, stands, milestones, drops, five-fors and late chase equations. Only the current checkpoint uses the current target; earlier lines do not inherit revised targets. It renders from recorded values and never declares an official result. Missing or contradictory evidence suppresses the new panel; older commentary remains. Super Over pins suppress the regular-innings story. The feed is capped at 2,000 events and 30 returned lines (six by default). No general event identity/revision store yet: this is a projection of the current supplied snapshot, not an external committed-event transport.

## Reference audit
- CricVox `8b364dc`: prompt architecture reviewed, selective context and event categories from documentation; original deterministic implementation here.
- AI Cricket Commentator `c6ceefd`: commentary_generator.py, episodic memory and selective retrieval; use structured match facts rather than vector search.
- CricketIQ `ce46913`: agent/verify.py, numeric verification limitations; deterministic fact rendering here.
- CricStudio Voice `a69e26a`: commentary/ai.ts, compact scorecard facts and fallback.
- AWS GenAI Sports Commentary `a2d97b4`: repository tree inspected; event-driven separation is a future design reference, not adopted code.

No third-party source, templates or assets copied; complete licence/source audit still needed before reuse.

## Validation
`python -m pytest -q tests/test_context_commentary.py tests/test_live_match_centre.py tests/test_commentary_sequence.py tests/test_record_telemetry.py`

Tests added; not executed in this session because the execution environment cannot clone the repo. No latency or full seeded parity benchmark claimed. Keep flag off until CI and replay validation.

## Remaining
P0 full parity audit, exact extra type/free hit/format-specific narratives and verified dismissal identity, canonical source/revision identifiers; P1 shared API, archived replay, dedicated MiniApp/Intelligence Lab and other gameplay surfaces; P2 independent optional AI worker with strict verification; P3 voice/languages. No LLM, TTS, forecasts or new probability modifiers in this slice. No claims of complete format or command coverage.
