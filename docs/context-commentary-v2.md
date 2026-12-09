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

## MiniApp and external AI extension

The existing authorized Arena serializer adds an optional `contextCommentary` object with up to 30 verified lines and a cached `aiRecap`. A collapsible Match story panel uses textContent, never injects HTML, and leaves original commentary, sounds, turn handling and playback untouched. Old/incomplete streams hide the panel. Applies to existing Arena live and archived state where evidence reconciles; separate official-event and Super Over paths may have no feed. No new public endpoint.

Optional external AI is a **constrained editor**, not a free-text generator. It chooses a broadcast heading and an optional earlier significant moment from a verified sequence. Only event categories and scoreboard counts are sent to the model. The response is validated as two exact indexes, then rendered from the current verified lines. It cannot supply any displayed score, name, or free-form claim. This is intentionally narrower than unrestricted LLM commentary.

Run the separate worker on a shared **local** persistent volume (same host; do not use SQLite WAL on a network filesystem). On both web/bot and worker set:
```env
CMU_CONTEXT_COMMENTARY_V2=1
CMU_AI_COMMENTARY=1
CMU_COMMENTARY_QUEUE_PATH=/shared/commentary/jobs.sqlite
```
Only on worker set `OPENAI_API_KEY` and `CMU_COMMENTARY_MODEL` (an available Chat Completions model supporting JSON object output). Create the shared parent directory with restricted permissions and run:
```sh
python -m services.commentary_ai
```
The web/bot has no API key requirement and never makes a provider call; local SQLite access uses a 20 ms lock timeout, fails open, and has bounded rows. Worker limits: 128 cached/queued rows, 30 minute expiry, 60 attempts/hour, at least ten seconds between attempts, no automatic retries. If the worker is down, full or incompatible, normal contextual commentary still works. AI recaps are as-of the selected event and displayed only when that exact context is observed; pinned Telegram recaps appear on existing refreshes only, no new messages. Use a single shared worker/database on one host. Separate remote deployment requires an independently designed authenticated event transport; this branch does not create one.

Tests: `python -m pytest -q tests/test_context_commentary.py tests/test_commentary_ai.py tests/test_live_match_centre.py`. No provider call, full repository tests or deployment verified in this session. Keep flags off until staging validates access controls, shared-volume permissions, latency, replay, mobile UI and provider billing. AI can be disabled independently with `CMU_AI_COMMENTARY=0`. Audio and free-form verified generation remain out of scope.

## V2.3 expressive composition and tournament context
Set CMU_AI_NARRATION=1 on both queue producer and worker, and CMU_COMMENTARY_STYLE=broadcast|energetic|analyst|storytelling|hinglish. The AI selects verified clause ordering and approved transitions. Hinglish mixes Hindi transitions with English facts. Arbitrary LLM prose is not auto-published; numerical matching alone cannot verify semantic claims. Tournament story uses existing conditional points projections, never recalculates NRR or asserts qualification. No extra provider call, database query or gameplay modifier. Tests added, not run against full repository.

## Independent Intelligence Lab foundation
Run `python -m services.intelligence_lab_export --interval 120` in a separate process with explicitly provisioned read-only `CMU_LAB_READ_DATABASE_URL`, `CMU_LAB_SERIES_IDS` (comma-separated active public series IDs) and `CMU_LAB_SNAPSHOT` (local output path). Configure the same snapshot path on the standalone site, not database credentials. Atomically transfer exported JSON to the site if using different hosts (operator-provisioned authenticated transport; not implemented here). `gunicorn -w 2 -b 0.0.0.0:8000 services.intelligence_lab:app` serves the website, read-only snapshot API and bounded analyst. Configure a separate Telegram bot's Menu Button/Main Mini App in BotFather with the site's HTTPS URL. No private accounts, wallet or gameplay actions; public data only. Main bot is not required for serving the last snapshot.
Lab includes linked seasons, published fixtures, canonical standings, basic batting/bowling Statsguru, archived player scorecard lines, current public CIPL match snapshots, reconciled commentary where enabled, series H2H and unambiguous recorded career totals, bounded question intents and opt-in browser English speech (device-dependent; not AI TTS). The site polls only while Live is visible, shows snapshot age, and does not promise per-ball freshness. The exporter refreshes at least 60 seconds apart; use a read replica and monitor load. Data is explicitly simulated cricket. Source coverage varies; no private Live Events or unlinked tournaments are exported. No new public routes in main app.
Remaining: fully general verified AI prose, full historical event replay, all /statstour selectors, sophisticated AI analyst/scouting/qualification, independent authenticated cross-host synchronization and returning Lab history/AI output into all bot surfaces, genuine multilingual TTS. This commit is a foundation, not complete V3. Validate published data scope, read-only credentials, exporter performance and cross-host deployment before opening site. No provider, browser, or full repository test run in this session.

Lab integration extension: the exporter also reads/enqueues cached AI recaps through the existing optional shared local commentary queue (no provider call), publishes archived significant commentary where original innings totals and delivery counts reconcile, and exposes standings/fixture recap analyst intents. These are bounded highlights, not full historical replay or mathematically complete qualification predictions. The Lab cannot call the main bot or mutate it. Use the same commentary queue configuration for the exporter only if it can access the worker's local volume; otherwise local stories continue. No new external request from public visitor questions.

Optional interactive AI analyst: `CMU_LAB_AI=1` and `CMU_LAB_AI_QUEUE_PATH=/shared/commentary/lab-intents.sqlite` on Lab web and a dedicated worker; worker only also receives `OPENAI_API_KEY` and `CMU_COMMENTARY_MODEL`. Start `python -m services.intelligence_lab_ai`. Do not share the queue database with commentary. Explicit user opt-in sends only their question to OpenAI, no source database records; the worker selects a validated query intent, the Lab computes from its selected snapshot. Separate 20-attempt/hour budget, 64 rows, 30-minute expiry, immediate deterministic fallback, no bot calls. It is not a general LLM analyst and cannot answer unsupported phase/fielding/prediction questions. Worker removes processed question text from queue; pending/failed work expires. Use local shared volume or provision a separate authenticated remote transport. Tests added, provider and browser not executed.

## Tournament-only token-saving policy (supersedes earlier AI configuration)
External AI is restricted to committed official CIPL tournament fixtures, normal six-ball overs, the last six scheduled overs of each innings (T20 15–20, ODI 45–50, T10 5–10). Earlier all-outs/finishes have fewer or no eligible overs. The Hundred, Super Overs, rain-revised quotas, unverified/partial evidence, practice, official Live Events without a bound CIPL fixture, and non-tournament play remain local. Local commentary is instant on every supported recorded delivery. The optional worker selects one validated stylistic clause per delivery in a single over request; no arbitrary prose, names or private data sent. It may finish after the over; the next normal refresh displays the cached enrichment. No guarantee of retroactive Telegram edits or full final-over enrichment if the match is already closed.

Use the same persistent local queue path and existing worker start command `python -m services.commentary_ai`. On worker and producer set `CMU_CONTEXT_COMMENTARY_V2=1`, `CMU_AI_COMMENTARY=1`, `CMU_COMMENTARY_QUEUE_PATH=/shared/commentary/jobs.sqlite`, `CMU_COMMENTARY_TOKEN_BUDGET=4500000`. Set an authorized compatible OpenAI key and model only on worker. Stop the old Lab AI worker and redeploy all old commentary processes; legacy per-event and Lab AI paths are disabled in code, including stale flags. Existing cached older recap jobs are ignored. No automatic retries or provider fallback, no requests from MiniApp refresh, Lab visits or archive reads. The worker uses one persistent unique row per match/innings/over; six per innings maximum, even on restart; 60 attempts per hour, maximum 128 pending, stale pending jobs expire after ten minutes. Do not delete the ledger or run multiple independent queue files. Each attempt reserves 1,800 tokens, provider output capped at 160, prompt body limited to 1,500 bytes. Charge reported total_tokens when available, otherwise retain reservation; pause before estimated lifetime usage exceeds 4.5M (configurable up to 5M). This is a conservative application estimate, not a provider-enforced billing cap: third-party quota/account usage or other applications may differ. No API call performed in development. Preserve the existing persistent DB across restarts and monitor actual provider usage. Headings are built from recorded player names and actual delivery outcomes, with legacy unknown illegal delivery type labeled EXTRA. Tests added for windows, missing scope, cache and token accounting; full integration requires staging.

The Arena and public tournament live snapshots expose up to 108 recent current-innings lines (bounded at 18 events × 6 overs), label cache-enriched deliveries, and hide internal evidence fingerprints. The model's analytical option is rendered locally with exact score/chase arithmetic, no additional tokens. Historical innings and final Telegram pin refreshes still depend on existing match surfaces; no provider call for replay.

## Custom OpenAI-compatible API endpoint (commentary worker only)

Optional `OPENAI_BASE_URL` configures the destination for tournament commentary requests. When unset, the default is `https://api.openai.com/v1`. For an operator-authorized compatible gateway, set the HTTPS base ending in `/v1` (not the full `/chat/completions` URL and not an Anthropic endpoint). Example of the supplied gateway configuration, whose legitimacy, models, JSON support, billing and availability have not been independently verified:

```env
OPENAI_BASE_URL=https://api.tokenn.pro/v1
OPENAI_API_KEY=<your authorized gateway credential>
CMU_COMMENTARY_MODEL=<exact model ID supported by the gateway>
```

Set these only on the commentary worker. Do not mix an official OpenAI credential with a third-party endpoint. Use trusted providers and credentials authorized for your use; the worker sends the configured bearer credential and compact recorded match facts to the configured endpoint. Startup rejects invalid/empty base URLs before queue claims. Requests require HTTPS and reject redirects; no automatic retry, endpoint fallback or provider switching. The gateway must support Chat Completions, JSON-object response format and max_completion_tokens. No compatibility request or token consumption occurred during implementation. Unknown or invalid usage keeps the existing conservative reservation; gateway-reported usage may differ from actual account quota. Last-six-overs, official-tournament eligibility, persistent queue, twelve-attempt maximum and 4.5M default budget remain unchanged.

Tests: `python -m pytest -q tests/test_tournament_commentary.py tests/test_commentary_ai.py`. The new HTTP tests use mocked responses and fake credentials, never a real provider request.
