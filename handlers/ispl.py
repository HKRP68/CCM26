"""/ispl and /isplbot — ISPL street cricket (T10), CMU's flagship short format.

Ten overs a side, a maximum of two per bowler, and the three special overs of
the ISPL Cricketing Rulebook 2024 on top of the ordinary Approach match:

  • **The 50-50 over** (§59b) — at the strategic timeout after over 5 the
    batting captain challenges an eligible opposition bowler to one of overs
    6, 7 or 8. Score 16 or more in it and the side gains half the over's runs;
    fall short and it loses half. Either way it is team extras — nobody's
    personal figures move. Decline and over 8 becomes a compulsory 50-50.
  • **The tape-ball over** (§59a) — the bowling side must bowl one, and may
    bowl two. The tape ball comes off the pitch quicker. Never the 50-50 over.
  • **Nine street runs** (§59c) — a ball hit clean over the fence into the
    crowd is worth nine, to the batter.
  • **The tactical power-play** (§55) — overs 1-2 are the bowling power-play;
    the batting captain takes one more in overs 3-9, compulsory by over 9.

Neither command is a new match engine. Both are the Lets Play flow with the
street rules switched on, so the invitation, the roster checks, the pitch, the
toss, the lineup cards, the over-by-over board, the Mini App bridge, saving
and resuming all behave exactly as they do in /letsplay and /lpbot:

  /ispl [@user]   → handlers.letsplay.letsplay_handler(street=True)
  /isplbot [chat|app]
                  → handlers.lpbot.lpbot_handler(street=True)

The rules themselves live in ``services/ispl_rules.py`` (one source of truth
for the tunables and the flow), the AI's choices in ``services/ispl_ai.py``,
the per-ball and per-over effects in ``services/cipl_match.py``, and the
captains' three decision screens in ``handlers/cipl_play.py``.

Like /lpbot, an /isplbot match is unranked practice. An /ispl match between
two players is a Lets Play match and counts exactly as one.
"""

import logging

from telegram import Update
from telegram.ext import ContextTypes

logger = logging.getLogger(__name__)


async def ispl_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/ispl — invite another player to an ISPL street-cricket T10."""
    from handlers.letsplay import letsplay_handler
    await letsplay_handler(update, context, street=True)


async def isplbot_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/isplbot — ISPL street cricket against the AI captain (unranked)."""
    from handlers.lpbot import lpbot_handler
    await lpbot_handler(update, context, street=True)
