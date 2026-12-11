Use `/superover @username` (alias `/pso`) in a group, or reply to a friend's
message with `/superover`. The invited player has 30 seconds to accept or decline.
Both players need a valid Playing XI from their own roster; the XI is checked
again when the invitation is accepted.

For league squads, reply to your opponent in a group with `/sipl`, `/sbbl`,
`/sint`, or `/s<league short code>` for an active admin-created league (for
example `/ssa20`). Select league teams, the pitch and the toss as usual, then
each captain picks five different players: three batters in batting order
(two openers and a backup), plus two bowlers. Only the nominated batters bat,
and each innings uses one of the two nominated bowlers. A tied Super Over
offers the unused bowler next; the two-player pool is reused once both have
bowled. There is no full XI or second batter selection: play starts once both
captains confirm their five-player squads.
The toss winner chooses to bat or bowl. You do not need a personal
roster for this mode. Every league uses six legal balls per Super Over innings,
including leagues whose regular matches use the Hundred format. Extra overs
or multi-league arguments are not accepted by these shortcuts.

A random toss decides who bats first and a random pitch is announced. Each
captain selects three batters and one bowler from their XI. Play then follows
the existing interactive Super Over: delivery, length where applicable, and
shot choices, six legal balls or two wickets per innings, no-balls, free hits,
run outs, and the existing tie/replay rules. Traits remain active.

This is a standalone unranked game, with no main innings to play first and no
tournament result. It awards no ranked points, rivalry progress, regular match
rewards, quest progress, career player statistics or lifetime win/loss counters.
The result and its actual Super Over innings are saved as an unranked scorecard.

`/superover cancel` or `/endmatch` cancels your practice game without a fine.
`/resume` can re-show missing buttons while the Super Over is running. The game
expires after 20 minutes. Invitations and games use the normal per-chat and
per-user busy guards. Only the invited captain can accept, and only participants
can cancel. Results and scorecards retain the Unranked label.

All newly started standalone Super Overs use the same V2 ball engine as
interactive tournament ties, including shot suitability, repeated-length
predictability, softened execution variance, reduced settling penalties and
shot-aware commentary. No change to unranked status, selection or rewards.

New Super Overs now pin V3, including league shortcuts and personal-roster
practice. V3 retains V2 and adds a conditional 60% reference boundary target
for suitable attacking shots. See docs/super-over-boundaries-v3.md. The target
is not a guaranteed rate on every ball or a forced result.
