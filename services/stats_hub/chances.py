"""How likely each side was to win, ball by ball. An estimate, not a record.

One formula for both innings, so there is no jump at the change of innings:

* ``par`` is what a first innings was expected to make before this match: the
  game engine's own band for the pitch, blended with the first innings of the
  *earlier* matches of the tournament. Later results never change it.
* ``engine.dls`` says what share of an innings is left for the balls and
  wickets in hand, so runs still to come are ``par`` times that share.
* An innings of ``par`` runs varies by ``SPREAD`` of itself, less as it is used
  up. The chance is the normal probability of ending ahead.

The engine's chase model isn't used here because it knows nothing about a first
innings. Matches longer than twenty overs a side are not estimated.
"""
import math

SPREAD = 0.18     # one standard deviation of a full innings, as a share of par
PRIOR = 6         # how many matches the pitch's own band counts for
DEFAULT_PAR = 170 # twenty overs on a pitch nobody has recorded
CLOSE = 1.5       # pressure from here up counts as "under pressure"


def _phi(z):
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


def share(balls, wickets):
    """What part of a twenty-over innings is left, 1.0 being all of it."""
    from engine import dls
    return dls.resource_pct(max(0, balls) / 6, min(9, max(0, wickets)), 20) / 100 if wickets < 10 else 0.0


def par(pitch, balls, earlier):
    """Expected first-innings total, from the pitch and earlier totals only."""
    from services.score_projection import _pitch_band
    whole = share(balls, 0)
    band = _pitch_band(pitch)
    if band:
        prior = (band["par_low"] + band["par_high"]) / 2 * whole
    elif len(earlier) >= 3:
        prior = sum(earlier) / len(earlier)
    else:
        prior = DEFAULT_PAR * whole
    return (PRIOR * prior + sum(earlier)) / (PRIOR + len(earlier))


class Model:
    """Chances for one match of ``balls`` a side."""

    def __init__(self, balls, par_total):
        self.balls, self.par = balls, max(20.0, par_total)
        self.whole, self.sd = share(balls, 0) or 1.0, SPREAD * max(20.0, par_total)
        self.usual = self.swing(1, 0, 0, balls, None) or 1.0

    def chance(self, innings, runs, wickets, left, target):
        """The batting side's chance of winning from here; a tie counts as half."""
        part = share(left, wickets) / self.whole
        more = self.par * part
        if innings == 1:
            return _phi((runs + more - self.par) / math.sqrt(self.sd ** 2 * part + self.sd ** 2))
        if runs >= target:
            return 1.0
        if part <= 0:
            return 0.5 if runs == target - 1 else 0.0
        return _phi((runs + more - target + 0.5) / (self.sd * math.sqrt(part)))

    def swing(self, innings, runs, wickets, left, target):
        """What is riding on the next ball: a six against a wicket."""
        return (self.chance(innings, runs + 6, wickets, left - 1, target)
                - self.chance(innings, runs, wickets + 1, left - 1, target))

    def pressure(self, innings, runs, wickets, left, target):
        """1.0 is the first ball of a match; 2.0 has twice as much riding on it."""
        return self.swing(innings, runs, wickets, left, target) / self.usual
