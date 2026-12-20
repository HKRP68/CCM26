# CMU Emoji Studio V2

Open the bot's private chat and use /emojipack → Emoji Studio V2 (or /emojipack studio).
The original 33-delivery pack and its registry are unchanged. Studio adds 200 designs
across ten new sets, including two rating sets (50–75 and 76–100). The default animated
sets are Events, Tactics and Milestones (TGS). All ten support selecting PNG, TGS or WEBM.
Each pack uses a deterministic name per format. Existing sets are never overwritten.
Bulk publication creates missing sets sequentially, syncs IDs after each success and stops
on Telegram transport errors. New Studio sets are disabled until enabled explicitly.
Original delivery behavior is unchanged. Sync selects a variant; enable/disable affects
the bot's rendering, not the Telegram user's installed packs.

Original franchise artwork is not included: built-in designs are color-coded monograms.
Use a ZIP of exact root-level key filenames with one extension per pack. Export filenames
from the pack menu, send the ZIP, then reply /emojipack studio publish PACK FORMAT confirm.
FORMAT is static, animated or video. ZIP limits, image dimensions, animation size/duration
and WEBM metadata are validated locally; Telegram remains the final validator. ffmpeg
with VP9 and ffprobe are needed for WEBM creation/validation; the main Dockerfile includes
them. The TGS generator creates a 1.5s looping vector pulse, not hand-authored fireworks.
Preview shows labels before publication and actual custom emoji IDs after sync. Disabled
or missing packs retain legacy visuals.

Gameplay integration in this PR: CIPL/Challenge League shared approach cards, delivery
strip (enabled Events replaces four/six/wicket/wide/NB only), batting/bowling team caption
monograms, tactic button icons/colors. Native-rich rejection retains normal HTML;
styled buttons fall back to ordinary buttons on definite rejection only. No scoring,
callback routing, match state or existing records are changed. Other packs are publishable
and individually enabled/disabled, but economy, milestone announcements, player ratings,
traits, weather, tournament, HitFest and Super Over surfaces still need explicit adapters.

Run python -m pytest -q tests/test_cmu_emoji_studio.py tests/test_cmu_emoji_pack.py.
Live Telegram acceptance and animation playback require a smoke test after deployment.

Animated and video assets are pre-uploaded via uploadStickerFile before the set is
created with file IDs. Failed uploads identify the catalog key and API stage;
known Telegram error codes are reported without exposing bot tokens or HTTP URLs.
No partial set is created when an asset fails to upload. Sync before retrying an
uncertain create outcome. WEBM is an explicit alternate format, not a silent fallback.

### Rate limits
Studio honors Telegram RetryAfter on lookup, upload, create and verify, with a
one-second margin and a maximum 30-minute automatic wait budget per pack (12 retries per API call).
A longer cooldown is reported explicitly instead of repeatedly hitting Telegram.
Successfully uploaded animated/video file IDs are cached by bot, owner, pack,
format, item and SHA-256 artwork digest for up to 24 hours within the current
bot process (bounded cache; not durable across restarts). Retry the same format
and artwork to reuse them. Previous versions did not save intermediate IDs,
so uploads made before this update cannot be recovered. The studio never
automatically retries ambiguous timeouts or switches formats. Sync before
retrying an uncertain creation result.
