# CMU pinned Live Match Centre

The complete Live Match Centre is the existing match-start pin, not a second
message or separate compact pin. Official tournament Challenge League / Lets
Play Approach matches use native Rich Text, with nine static expandable
sections and existing match controls in the external inline keyboard.

- Live Position Race: official points/rank/NRR and win-only overtakes versus
  equal-point tiebreaks.
- NRR Equation: actual first innings eligible legal balls, exact minimum chase
  winning score or full-quota defending margin, evaluated with the existing
  official-rank Projection. Both opponents' scenarios are visible. Different
  winning overshoots, early all-outs, rain-adjusted or unsupported formats can
  change the answer; no false universal impossibility claim is made.
- Qualification Impact: neutral 30,000 simulated finishes conditional on the
  two possible decisive match outcomes; unknown points ties stay unresolved.
- Batting/Bowling Analysis, Around the Grounds, Milestones & Records, Orange/
  Purple Cap Race, scoreboard-based Match Pressure, and Partnership Tracker.
  Cap totals are official, with current-match provisional increments explicitly
  labelled. No synthetic pressure score, hidden tactics, or gameplay feedback.
- Final Match Impact: official current table and movement since the last
  rendered live snapshot when the same stage remains available. Concurrent
  results may contribute; this is not a historical attribution log.

## Lifecycle

Start sends one rich card and pins that exact message ID. Normal completed
overs and saved wicket pauses queue updates after state persistence. The
innings-break transition refreshes the same pin. Super Over public score facts
also use it. A committed result requests refreshes of other active centres in
the same process/tournament; cross-process results are picked up on the next
over or manual refresh. The existing final/paused unpin policy is preserved,
but the card is first frozen as a terminal report. Resume creates the normal
replacement pin in the resumed chat; it does not edit the old saved match's pin.

The optional /livematch command is opponent-only, scoped to the current chat
and internal match ID. If there are multiple eligible matches it offers exact
ID commands. It refreshes and links/replies to the existing pin rather than
posting another centre. Spectators can read and expand the pinned information.
The original match action callbacks retain their existing permissions.

Updates use a single coalescing worker per match, detached public score facts,
bounded candidate ranking caches, no new database writes and no waits on
forecast/Telegram network work during normal over progression. No edit creates
a replacement message if Telegram refuses it. Pin permission failures leave
the existing announcement visible. Native rich edits use the shared renderer;
legacy servers get a compact HTML twin. Clients control whether an expanded
section remains expanded after an edit.

## Validation

Added tests/test_live_match_centre.py for native sections, legal ball equations,
points preview, conditional target formatting, simultaneous match isolation,
coalesced edits, final freeze and no replacement messages on edit failure.
Run together with the existing match message, saved match, Super Over and
qualification forecast tests. Full repository checkout was unavailable in the
authoring environment due to GitHub DNS, so tests and Telegram staging checks
are pending.
