# Paid AI runtime control

In the main bot's private chat, a configured owner (or explicitly configured bot admin if no owner IDs exist) can use:

- `/aioff` — pause all external AI on the shared queue, retire pending and running jobs.
- `/aion` — resume future AI jobs without restarting the worker.
- `/aistatus` — show runtime and deployment flags.
- `/aicontrol [on|off|status]` — equivalent.

The switch persists in the existing CMU_COMMENTARY_QUEUE_PATH SQLite ledger. All producers and workers must use that same persistent ledger, as required by the existing queue architecture. Independent deployments with independent queue files are not controlled by this command. Existing environment flags remain authoritative; ON cannot override a disabled or unconfigured deployment. No credentials or budget history are changed.

The worker still starts while paused. Both enqueue/claim and provider dispatch check the switch. Previously dispatched requests may still incur charges; old work is retired rather than replayed, and existing completed records are retained. The local commentary, simulated bot opponents, match engine, scorecards and tournament statistics do not require paid AI. The public Lab's separate provider route is already disabled in code.

Deploy the updated bot and any separately running AI worker together. Verify with /aistatus and a controlled off/on check before relying on the switch.
