# CMU Emoji Studio V3

Owner-only private chat. /emojistudio (or /emojipack v3) opens the dashboard.
Existing V2 packs and ZIP publishing stay available.

## Changing an emoji
/emojimap → category → slot → Change emoji. Reply to the bot's ForceReply
prompt with exactly one custom emoji. Confirm Save & apply.
Alternatively reply to any custom emoji with /emojimap delivery:six, or use
/emojimap delivery:six NUMERIC_ID. /emojitest delivery:six shows the current
rendering. /emojireset delivery:six removes only that override; /emojireset
opens the reset-all confirmation. /emojihistory shows recent history and
permits restoration. The last 200 changes are persisted. Confirmation
tokens expire after 10 minutes and are tied to the requesting owner and bot.
Imported overrides take priority over existing published packs. Changes apply
to the existing CIPL delivery, tactics and franchise rendering surfaces.
Other semantic slots are stored but have no new renderer in this PR.
No existing Telegram sticker artwork is edited or deleted by mapping.

## Import
/emojiimport https://t.me/addemoji/PACK imports custom emoji IDs and sends a JSON
inventory. /emojiimport list, /emojiimport remove PACK, /emojiimport capture
(reply to one custom emoji) are supported. Verify IDs using Telegram before
assigning; no upload. Imported emoji use remains subject to Telegram eligibility
and any limitations on rendering. Use the existing plain gameplay fallback.

## Publishing
/emojistudio → Publish packs → choose PNG/TGS/WEBM and queue or direct.
Queue all defaults is also available. Direct mode uses multipart create, while
queued animation mode sends one file at a time and persists Telegram file IDs.
A job executes one bounded step per scheduler tick (10 seconds), using a
durable SQLAlchemy ledger and fenced lease. Cooldown timestamps are persisted
and honored across restarts. A lease expires after six minutes; create
recovery checks the deterministic pack name before doing anything else.
A crash between Telegram accepting a single upload and committing its
checkpoint may repeat that upload; a set is not recreated blindly.
The queue does not auto-enable newly synced packs. Enable from V2 when ready.
/emojiqueue shows progress and cooldown, /emojipause and /emojiresume control
future steps (an in-flight step finishes). Failed jobs can be explicitly retried.
Direct creation may still encounter Telegram restrictions; use queued mode.
Only built-in artwork is supported by V3 queue; use V2 for ZIP imports.
V2/legacy creation is blocked while V3 jobs are pending or cooling down.
No automatic deletion, overwrite, or format switching.

## Deployment and validation
Two additive tables register through models_cmu_emoji; existing database init
creates missing tables on deployment. No production DB changes are performed
by this PR itself. The existing PTB JobQueue is required. If it is disabled,
queue processing will not occur. Existing local lock coordinates with V2
within one bot process; V3's durable lease coordinates multiple V3 workers.
Regression tests use temporary SQLite and mocked Telegram, not Neon.
