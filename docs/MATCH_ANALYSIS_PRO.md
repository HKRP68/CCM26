# CMU Match Analysis Pro

The existing end-of-match HTML attachment is upgraded in place. The file remains
`MatchAnalysis<ID>.html` with its existing scorecards, charts, approach duel,
momentum, coaching and other recorded sections. It is self-contained and works
offline without a Web app, AI service, subscription or JavaScript dependency.

New sections:
- Match-defining moments: highest recorded scoring unit, most wickets in a
  recorded unit, and largest consecutive recorded chase-probability change
  when available.
- Player impact: descriptive batting runs + max(0, 20 × wickets + runs saved).
  Runs saved = innings runs per legal ball × balls bowled − runs conceded.
  The highest observed total in this match is normalized to 10. Only recorded
  appearances are ranked. Missing bowling-rate evidence is omitted, not
  fabricated. This is not an official player-of-the-match vote or player rating.
- Captaincy outcomes: batting/bowling approaches, recorded units, runs and
  wickets with mean runs per unit. Outcomes are descriptive and not proof of
  a causal tactical advantage.
- Section links jump to the available report content on mobile and desktop.

Only display new sections with sufficient data. Older matches may omit some
sections. The existing match engine, records, reward rules and attachment
filename are unchanged. No deployment or migration is required by this code
alone; deploy through the normal approved bot release process.
