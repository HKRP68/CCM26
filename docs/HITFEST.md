# CMU HitFest (preview)
Set HITFEST_ENABLED=1 and enable Community Arena with an official group to opt in. Restart the bot. /hitfest or /batbattle creates a setup, /hitcancel cancels, /hitrules explains scoring, /hitstats and /hittop show completed results. No DMs. Default off.

Classic and Street are separate rulesets; Street is an adaptation, not official ISPL. 1/2/3/5 overs, 2–10 registered users, 30 seconds per turn. Equal synthetic AI and batter ratings. Three wickets ends an innings. Street: approximately 10–15% of sixes become nines, optional Double Trouble on one normal over (>=10 doubles, <10 floors half), Swing Ball on round 2 of 3/5-over games, Powerplay on round 1 of 5-over games. Automatic deliveries after timeout; a maximum of twelve extras per over protects turn progression. Top three share podium slots when tied; CXP only for >=50% manual legal deliveries; max five credited battles per day plus existing CXP caps.

Scores are isolated. One live battle per group. Existing protected matches and community games block creation/start, and automatic Community Arena games skip active HitFest. Callback ownership and revision enforced in handler; only lobby join/leave are open. Creator/group admin may cancel, but cannot bat for another manager.

Preview limitations: no website admin configuration, own-roster mode, player database bowling names, per-format record views, achievements or advanced scorecard export. Timer starts after the turn controls are published; slow message updates within an over may still reduce available manual time. The rich scorecard includes standings, and buttons are in a separate native control message. Review and test on staging before enabling.

## HitFest 2.0 — lifecycle and engine (topics 1–4)

HitFest 2.0 adds a persistent, validated, idempotent **lifecycle state machine**
and real-player engine changes. Existing (v1) records and the preview flow are
preserved; status codes are kept short (the DB column is `String(16)`) and old
codes are reused where they map (`active` = live battle, `rewarding` = reward
distribution, `completed` = terminal).

Lifecycle: `setup → registration → reg_closed → allocation → ready_check →
prediction → batting_order → active → round_done → results → rewarding → awards
→ completed`, with `cancelled`, `expired`, `interrupted` and `recovery`. Every
move is checked against a declared transition table (`hitfest_engine.ALLOWED`),
is idempotent (a self-stay is a no-op success), and goes through the optimistic
`revision` lock. Prediction voting closes before the batting order is frozen
(participants + ruleset snapshot). Reaching `results` is **competitive
completion**: the one-live-battle-per-group slot (which gates global match
protection) is released there so normal CMU / Community Arena can resume, while
the reward/award tail runs asynchronously, keyed by battle id.

Engine: **two wickets per round** and six legal balls; real **92+ OVR** active,
non-career CMU cricketers allocated as batting superstars and elite AI bowlers
(`hitfest_players`, deterministic per battle, shortfall reported with a safe
synthetic fallback); deliveries resolved through **tactical Super Over V4**
(`hitfest_ball`) with a conditional **≈70%** attacking-shot boundary reference;
ratings are **compressed** toward a neutral band so the better card wins only
marginally more (equal opportunity, minimal rating advantage). Rewards/stats
remain idempotent (CXP ledger event keys).

Deferred to later topics (phases are minimal safe placeholders for now): the
full command surface (`/hitlive`, `/hitstats @user`, `/hitrecords`, `/hitvs`,
`/hithistory`, `/hitprofile`, `/hitachievements`, `/hitrank`, `/hitseason`,
`/hitchallenges`, `/hitpredictstats`, `/hitreplay`, `/hitrank`, `/hitdebug`, …),
spectator-prediction mechanics and stats, ready-check interaction, community
awards content, batting-order tactics and website admin configuration. No new
commands are registered in this pass.

## HitFest 2.0 — menu, modes, registration, match protection (topics 5–8)

**Main menu (topic 5).** `/hitfest` opens exactly one branded setup card — title
`🔥 CMU HITFEST`, tagline *One over. Maximum destruction.*, four format buttons,
a `🏆 Ranked` / `🎮 Casual` toggle and `📖 Rules` / `❌ Cancel` — with all buttons
as **native inline keyboards outside the message text**. Ranked/Casual is a
config flag (`state["ranked"]`) on the single battle, never a second lobby. If a
battle is already live in the group, `/hitfest` reopens/links it instead of
creating a duplicate.

**Game modes (topic 6).** `services/hitfest_modes.py` is a declarative registry:
each mode maps a stable key to the engine params (`mode` ∈ classic/street,
`overs` = rounds) plus policy fields. The four built-ins are enabled —
⚡ Super Over (classic/1), 💥 Power Bash (classic/2), 🔥 Boundary Blitz
(classic/3, rotating order), 🛣 Street Mayhem (street/5, an inspired arcade
adaptation). Ten experimental modes (Last Man Standing, Knockout, King of the
Hill, Duo, Target Crusher, Rivalry, Six or Nothing, Mega, Solo Practice,
Surprise) are **declared but disabled** until validated, so they never appear in
the menu or start a battle.

**Registration (topic 7).** The creator is **auto-enrolled** as the first
participant (so the host holds the match-protection claim immediately). The
lobby card updates **in place** on every join/leave — host, `Participants n/max`,
a countdown (no per-second edits), and a numbered participant list. Window and
cap are admin-editable via community config (`hitfest.registration_seconds`,
default 90, min 15; `hitfest.max_participants`, default 10, min 2). Joins dedupe
and validate a registered CMU user; the lobby **auto-starts** the moment it
fills, the host may start early (min 2), and expiry auto-starts if ≥2 else
cancels. If the host leaves, **ownership transfers** to the next participant;
the last leaver cancels the lobby. Leaving releases the lock automatically
(the participant is removed from the battle row).

**Global match protection (topic 8) — mandatory one-game mutual exclusion.**
The lock is **implicit in the battle row**, with no separate reservation table:
a manager is locked exactly while they are a participant of a battle that still
holds its group slot (`active_slot` non-null, freed at `results`).
`services/hitfest_lock.py` is the sole sanctioned coupling and every lookup
**fails open**. Two fail-open hooks in `handlers/match.py` enforce it:
`_active_match_for_user(..., include_hitfest=follows include_events)` makes every
gameplay start-gate (challenge, vsbot, wpm, lpmulti, cdraft, cipl, play-super-over,
Live Events) treat a HitFest participant as busy, while `roster_lock` (which
passes neither flag) stays free — HitFest bats with allocated superstars, not the
user's squad, so roster/shop/trait edits remain available. `_active_match_in_chat`
adds **group protection** (new group CMU matches are blocked while a HitFest
battle runs in that chat). Forward protection in `handlers/hitfest.py` rejects a
CMU-busy user at create/join. The saved-match **revive** bypass is patched to
refuse a HitFest-locked captain. MiniApp matches launch through Telegram commands
that already route via `_active_match_for_user`, so they need no separate patch.
Presentation is now **one canonical message** carrying the rich card and its
native keyboard, edited in place (a legacy `control_message` id is still
tolerated for battles mid-flight across a deploy).

Known limitation: without a unique DB lock row, two simultaneous starts could in
theory both pass the busy check — a pre-existing property of the infer-from-rows
design, mitigated by the per-chat asyncio lock and the optimistic revision lock.
