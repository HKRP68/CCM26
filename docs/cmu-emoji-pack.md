# CMU owner emoji pack

Run `/emojipack` in the bot's private chat. Explicit owners in `OWNER_IDS`
or `BOT_OWNER_IDS` take precedence. If neither variable yields any valid owner
IDs, the existing explicit environment bot-admin allowlist is used instead
(`BOT_ADMIN_IDS`, `ADMIN_IDS`, `ADMIN_USER_IDS`, `SUDO_USERS`, or a positive
`ADMIN_CHAT_ID`). Maintenance-bypass users, approval reviewers and group admins
without explicit environment authorization cannot use this command. No bot
token is requested.

- Preview: built-in sheet before publishing; custom-emoji HTML preview after sync.
- Publish all 33 → Confirm publish: generates built-in static artwork, creates one
  set with all 33 entries, and stores the IDs. No per-sticker manual upload.
- To use the original CMU_CCM26_Verified_Delivery_Emojis.zip instead, send that
  ZIP as a document (not extracted) and reply to it with
  `/emojipack publish confirm`. The built-in and original artwork are alternatives.
- `/emojipack sync`: retrieves IDs without creating a set.
- `/emojipack export`: downloads the persisted key-to-ID JSON.
- Existing sets are never overwritten, deleted, reordered, or extended by this
  manager. If a timeout occurs, sync before retrying. The deterministic V2 pack
  name avoids duplicating the earlier standalone uploader's V1 pack.
- The 33 outcomes are the previously selected 25 core + 8 extended ODI labels.
  Rare ODI variants outside that manifest continue to use ordinary text.

The Bot API requires 1–50 initial stickers, a bot-suffixed pack name and valid
emoji associations. Unique standard emoji anchors are deliberately used to map
IDs even if a set is reordered. Do not edit the set's title or emoji associations
manually. A same-anchor artwork replacement is not detectable by this sync.
A full, validated map is stored per bot ID in the additive cmu_emoji_packs table.
Telegram Premium ownership is required for custom entities in ordinary chats
unless the bot has another eligible mechanism. Preview falls back to plain
labels when entities are rejected; text labels remain visible on unsupported
clients. The pack manager does not change scoring, existing match messages,
or automatically enable emoji rendering in gameplay. Future display adapters
can use services.cmu_emoji_pack.render_delivery with a loaded registry.

Offline test command: `python -m pytest -q tests/test_cmu_emoji_pack.py`.
Live publication/eligibility needs an owner-initiated test after deployment.
