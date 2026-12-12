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
awards content, batting-order tactics, single-canonical-message presentation and
website admin configuration. No new commands are registered in this pass.
