# Paid AI runtime control

In the main bot's private chat, a configured owner (or explicitly configured bot admin if no owner IDs exist) can use:

- `/aioff` — pause all external AI on the shared queue, retire pending and running jobs.
- `/aion` — resume future AI jobs without restarting the worker.
- `/aistatus` — show runtime and deployment flags.
- `/aicontrol [on|off|status]` — equivalent.

The switch persists in the existing CMU_COMMENTARY_QUEUE_PATH SQLite ledger. All producers and workers must use that same persistent ledger, as required by the existing queue architecture. Independent deployments with independent queue files are not controlled by this command. Existing environment flags remain authoritative; ON cannot override a disabled or unconfigured deployment. No credentials or budget history are changed.

The worker still starts while paused. Both enqueue/claim and provider dispatch check the switch. Previously dispatched requests may still incur charges; old work is retired rather than replayed, and existing completed records are retained. The local commentary, simulated bot opponents, match engine, scorecards and tournament statistics do not require paid AI. The public Lab's separate provider route is already disabled in code.

Deploy the updated bot and any separately running AI worker together. Verify with /aistatus and a controlled off/on check before relying on the switch.


## Commentary-only mode

`/aicommentary` (or `/aicontrol commentary`) enables only paid commentary for the final two scheduled overs of each eligible official tournament innings (19–20 in T20). Each completed over, or a terminal partial over in that window, uses the existing single batched request for separate reactions to recorded deliveries. Local ball-by-ball text remains immediate for the entire match; generated reactions appear when ready, not as one paid request per ball. A complete T20 match can make up to four commentary calls in this mode, subject to existing evidence, quota and budget checks.

The Director queue, CMU GPT, specialist assistants, AI match reports and AI statistics are disabled. Narrowing the mode retires out-of-window queued/running commentary and Director work without resetting charges. Cached earlier-over AI reactions are not rendered in this mode. Already sent provider calls may still be charged. Previously posted Telegram messages are not erased. `/aion` restores the previous full feature set and existing six-over window; `/aioff` disables all paid AI. The mode uses the original persistent ledger row (value 2) and is retained on restart. Update bot and all workers together.
