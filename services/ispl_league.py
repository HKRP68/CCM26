"""The ISPL franchise league, and the six built-in squads it starts with.

**Challenge Data runs this league.** Add teams and players to the ISPL league
on the admin Challenge Data page and ``/cispl`` plays with those, exactly like
every other Challenge League (``handlers.challenge.inline_squad_cards`` makes
the choice). The six squads below are only the fallback, for an ISPL league
that has no teams yet.

``/cispl`` is a Challenge League match played under the ISPL street rules
(``services/ispl_rules.py``). Everything about the flow — the team picker, the
Playing XI picker, the rulebook, the engine conversion, Player of the Match,
global player stats — is the ordinary Challenge League flow; only two things
are special:

* the match plays ten overs under the street rules, and
* until an admin adds teams, six franchise squads are **assembled here**.

**Why the fallback squads are not database rows.** Every other Challenge League is
configured in the admin panel: a ``ChallengeLeague`` row, its ``ChallengeTeam``
rows, and a ``ChallengePlayer`` row per squad member. ISPL ships with the game,
so waiting for an operator to hand-build six squads would mean ``/cispl``
answers "No players are configured" on a fresh deployment. ``/cdraft`` already
solved this: its drafted cards wear a ``ChallengePlayer``'s surface
(``services.cdraft_service.DraftCard``) and the whole league flow runs on them
without a single throwaway row. ISPL franchises do the same.

**The squads are stable.** A franchise is drawn with a seed derived from its
own name, so Mumbai's squad is Mumbai's squad every time the same catalogue is
read — a player who learns a franchise has learned something that lasts. The
six are drawn together and never share a player, so the league divides the
catalogue the way a real one divides a player pool. Add cards to the catalogue
and the squads are redrawn; that is the one thing that moves them, and it is
the same thing that moves ``/cdraft``'s pool.

**The franchise names.** The competition's real six cities are Mumbai,
Chennai, Bengaluru, Kolkata, Hyderabad and Srinagar. The nicknames below are
CMU's own: the real franchise names are third-party brands, and the sources
available did not agree on their exact spellings, so inventing a near-miss
would have been worse than naming them ourselves. They are one list, in one
place, if an operator would rather use the real ones.
"""

import hashlib
import json
import logging

logger = logging.getLogger(__name__)

#: The Challenge League key ``/cispl`` resolves to, and the display name.
LEAGUE_KEY = "ispl"
LEAGUE_NAME = "ISPL"

#: Overs a side. Fixed by the rulebook (§26) — an ISPL match is never
#: any other length, however the command was typed.
OVERS = 10

TEAM_NAMES = [
    "Mumbai Gullies",
    "Chennai Streets",
    "Bengaluru Tapeballers",
    "Kolkata Alleys",
    "Hyderabad Sixers",
    "Srinagar Chinars",
]

#: name → (short code, emoji). The codes are what the team picker's buttons
#: show, so they have to be short and unambiguous.
TEAM_META = {
    "Mumbai Gullies": ("MUG", "🔵"),
    "Chennai Streets": ("CHS", "🟡"),
    "Bengaluru Tapeballers": ("BTB", "🔴"),
    "Kolkata Alleys": ("KOA", "🟣"),
    "Hyderabad Sixers": ("HYS", "🟠"),
    "Srinagar Chinars": ("SRC", "🟢"),
}

# ── Squad shape ───────────────────────────────────────────────────────────
#
# Fourteen per franchise: an XI plus three to cover the Impact Player and a
# captain who wants a different balance. The role counts are what a legal
# street XI needs — a keeper, and five bowling options for ten overs at two
# overs a bowler (§30) — with enough spare in each role that no franchise is
# forced into an illegal XI.

ROLE_BATSMAN = "Batsman"
ROLE_KEEPER = "Wicket Keeper"
ROLE_ALLROUNDER = "All-rounder"
ROLE_BOWLER = "Bowler"

SQUAD_SHAPE = (
    (ROLE_BATSMAN, 5),
    (ROLE_KEEPER, 2),
    (ROLE_ALLROUNDER, 3),
    (ROLE_BOWLER, 4),
)

SQUAD_SIZE = sum(n for _role, n in SQUAD_SHAPE)

#: Changing this redraws every squad. It exists so a retune of the draw can be
#: rolled out deliberately rather than by accident.
DRAW_SALT = "ispl-2024"


def _seed(*parts):
    """A stable integer seed from text — ``hash()`` is salted per process."""
    digest = hashlib.sha256("\x1f".join(str(p) for p in parts).encode()).digest()
    return int.from_bytes(digest[:8], "big")


def _rating(entry):
    try:
        return int(entry.get("rating") or 0)
    except (TypeError, ValueError):
        return 0


def _role_of(entry):
    """The catalogue's role for a card, normalised to this module's four.

    An unknown or missing category is a batsman: it is the role with the least
    to go wrong — a batsman who cannot bowl never breaks a bowling quota.
    """
    category = str((entry or {}).get("category") or "").strip()
    for role in (ROLE_KEEPER, ROLE_ALLROUNDER, ROLE_BOWLER, ROLE_BATSMAN):
        if category == role:
            return role
    lowered = category.casefold()
    if "keep" in lowered:
        return ROLE_KEEPER
    if "all" in lowered:
        return ROLE_ALLROUNDER
    if "bowl" in lowered:
        return ROLE_BOWLER
    return ROLE_BATSMAN


def _banded_pick(rng, candidates, count):
    """``count`` cards spread across ``candidates``' rating ladder.

    Splitting the ladder into ``count`` bands and drawing one from each gives
    every franchise a top card, a few in the middle and some journeymen —
    rather than one franchise taking the first eleven names and the last taking
    whatever is left. Returns fewer than ``count`` only when the pool itself is
    short, which the caller reports instead of papering over.
    """
    if count <= 0 or not candidates:
        return []
    ordered = sorted(candidates, key=lambda e: (-_rating(e), str(e.get("name") or "")))
    if len(ordered) <= count:
        return list(ordered)
    picked, used = [], set()
    width = len(ordered) / float(count)
    for band in range(count):
        lo = int(band * width)
        hi = max(lo + 1, int((band + 1) * width))
        window = [i for i in range(lo, min(hi, len(ordered))) if i not in used]
        if not window:
            window = [i for i in range(len(ordered)) if i not in used]
            if not window:
                break
        choice = rng.choice(window)
        used.add(choice)
        picked.append(ordered[choice])
    return picked


def build_squads(pool=None, teams=None):
    """``{team name: [card dict]}`` — the whole league, drawn together.

    Drawn together because the franchises must not share a player: a catalogue
    is a finite pool and a league divides it. Teams are drawn in a fixed order
    with their own seeds, so adding a team to the end of ``TEAM_NAMES`` does not
    reshuffle the ones before it.
    """
    if pool is None:
        from services import player_cache
        pool = player_cache.get_all_active()
    teams = list(teams or TEAM_NAMES)

    # One usable card per cricketer: the catalogue holds several editions of the
    # same player, and a franchise fielding three of them is a franchise
    # fielding one player three times. The highest-rated edition wins.
    best = {}
    for entry in (pool or []):
        if not entry or _rating(entry) <= 0:
            continue
        if entry.get("is_active") is False:
            continue
        key = str(entry.get("name") or "").casefold()
        if not key:
            continue
        if key not in best or _rating(entry) > _rating(best[key]):
            best[key] = entry

    by_role = {role: [] for role, _n in SQUAD_SHAPE}
    for entry in best.values():
        by_role[_role_of(entry)].append(entry)

    import random

    squads, taken = {}, set()
    for team in teams:
        rng = random.Random(_seed(DRAW_SALT, team))
        squad = []
        for role, count in SQUAD_SHAPE:
            available = [e for e in by_role[role] if int(e["id"]) not in taken]
            chosen = _banded_pick(rng, available, count)
            if len(chosen) < count:
                # The catalogue cannot fill this role for this franchise. Fall
                # back to any role rather than hand out a short squad, and say
                # so — a short squad fails much later, in the XI picker, where
                # the cause is invisible.
                spare = [e for e in best.values()
                         if int(e["id"]) not in taken
                         and int(e["id"]) not in {int(c["id"]) for c in chosen}]
                chosen += _banded_pick(rng, spare, count - len(chosen))
                logger.warning(
                    "ispl: the catalogue is short of %s for %s — %d of %d filled "
                    "from other roles", role, team, len(chosen), count)
            for entry in chosen:
                taken.add(int(entry["id"]))
            squad.extend(chosen)
        squads[team] = [squad_card(entry) for entry in squad]
    return squads


def squad_card(entry):
    """The subset of a catalogue card a franchise squad needs, JSON-safe.

    Kept plain so a whole squad can sit on a draft in ``bot_data`` and be
    logged or diffed, exactly as ``/cdraft``'s pool cards are.
    """
    return {
        "id": int(entry["id"]),
        "name": str(entry.get("name") or "Player"),
        "country": entry.get("country") or "",
        "category": _role_of(entry),
        "rating": _rating(entry),
        "bat_rating": int(entry.get("bat_rating") or 0),
        "bowl_rating": int(entry.get("bowl_rating") or 0),
        "bat_hand": entry.get("bat_hand") or "Right",
        "bowl_hand": entry.get("bowl_hand") or "Right",
        "bowl_style": entry.get("bowl_style") or "",
    }


class SquadCard:
    """A franchise squad member, wearing a ``ChallengePlayer``'s clothes.

    The same shim ``/cdraft`` uses (``services.cdraft_service.DraftCard``):
    everything downstream of squad selection reads a member's ratings, role and
    handedness out of a ``details_json`` blob, so presenting that surface here
    runs the whole Challenge League flow on a squad that has no database rows.

    ``id`` is the real ``Player.id``, so the engine's ``roster_id`` and
    ``player_id`` both land on the master card and Player of the Match and
    global player stats are recorded exactly as in any other match.
    """

    __slots__ = ("id", "name", "country", "details_json", "is_overseas",
                 "source_player_id", "sort_order")

    def __init__(self, data, sort_order=0):
        self.id = int(data["id"])
        self.name = str(data.get("name") or "Player")
        self.country = data.get("country") or ""
        self.source_player_id = self.id
        self.sort_order = int(sort_order)
        # Street cricket is a domestic competition: nobody is an overseas
        # player, so the XI rules' overseas limits stay wide open.
        self.is_overseas = False
        self.details_json = json.dumps({
            "name": self.name,
            "category": data.get("category") or ROLE_BATSMAN,
            "rating": int(data.get("rating") or 0),
            "bat_rating": int(data.get("bat_rating") or 0),
            "bowl_rating": int(data.get("bowl_rating") or 0),
            "bat_hand": data.get("bat_hand") or "Right",
            "bowl_hand": data.get("bowl_hand") or "Right",
            "bowl_style": data.get("bowl_style") or "",
            "country": self.country,
            "source_player_id": self.id,
        })

    def __repr__(self):  # pragma: no cover - debugging aid
        return f"<ISPL SquadCard {self.id} {self.name}>"


# ── What the Challenge League flow calls ──────────────────────────────────

def is_ispl_league(league_key) -> bool:
    return str(league_key or "").strip().lower() == LEAGUE_KEY


def is_ispl_row(league) -> bool:
    """Is this ``ChallengeLeague`` row the ISPL one? (Same key the flow uses.)"""
    from handlers.challenge import normalize_challenge_league
    return is_ispl_league(normalize_challenge_league(
        getattr(league, "short_code", None) or getattr(league, "name", None)))


def squads_for_draft(draft):
    """The league's squads, drawn once and cached on the draft.

    Cached because both captains pick from it, a re-render reads it again, and
    the Impact Player bench reads it after that — all of which must see the
    same fourteen names. A draft that outlives a catalogue change keeps the
    squads it started with, which is the only honest answer: a match cannot
    change its squads halfway through selection.
    """
    cached = (draft or {}).get("ispl_squads")
    if cached:
        return cached
    squads = build_squads()
    if draft is not None:
        draft["ispl_squads"] = squads
    return squads


def squad_cards(draft, side):
    """``side``'s franchise squad as ``ChallengePlayer`` look-alikes.

    This is what ``handlers.challenge._query_team_players`` hands to the
    Playing XI picker in place of a league team's rows. An unknown team name
    (a draft from before a rename) returns nothing, which the picker already
    reports as a team with no players.
    """
    from handlers.challenge import _side_team_name

    team = _side_team_name(draft, side)
    squad = (squads_for_draft(draft) or {}).get(team)
    if not squad:
        return []
    return [SquadCard(card, sort_order=i) for i, card in enumerate(squad)]


def team_code(team_name):
    return TEAM_META.get((team_name or "").strip(), ("", ""))[0]


def team_emoji(team_name):
    return TEAM_META.get((team_name or "").strip(), ("", "🎾"))[1]


# ── The one database row ISPL needs ───────────────────────────────────────
#
# This row is also what an admin opens on the Challenge Data page to give the
# league its own teams.
#
# Everything above works without the database: /cispl resolves through the
# built-in league table, and the squads are assembled from the card catalogue.
# Tournaments are the exception. The tournament system attaches a competition
# to a ``ChallengeLeague`` ROW (``Tournament.league_id``) and dispatches a
# league's tournament commands from that row's own ``tournament_command`` /
# ``fixtures_command`` columns, so without a row there is nowhere to hang an
# ISPL tournament and no ``/ispltour`` to open it.
#
# So ISPL gets exactly ONE row, and no team rows are seeded. ``_league_teams`` already
# falls back to ``BUILT_IN_CHALLENGE_TEAMS`` for a league with no teams of its
# own, and ``TournamentTeam`` stores participants by NAME, so the franchises
# need nothing in the database either — the row exists only to give the
# tournament system something to point at.

#: The commands the row publishes. The tournament system derives its view
#: commands (``/ispltourtable``, ``/ispltourstats`` …) from the first.
TOURNAMENT_COMMAND = "ispltour"
FIXTURES_COMMAND = "isplfixtures"


def ensure_league(session):
    """The ISPL ``ChallengeLeague`` row, created if it is not there yet.

    Idempotent, and safe to call on every boot. Never commits — the caller owns
    the transaction. Returns the row, or None if it could not be provisioned
    (which is not fatal: everything except tournaments works without it).
    """
    from sqlalchemy import func, or_
    from models import ChallengeLeague
    try:
        # By short code too: an admin may rename the league, and a second row
        # would then split its teams from its tournaments.
        row = (session.query(ChallengeLeague)
               .filter(or_(ChallengeLeague.name == LEAGUE_NAME,
                           func.upper(ChallengeLeague.short_code) == LEAGUE_NAME))
               .order_by(ChallengeLeague.id).first())
        if row is not None:
            # An operator may have renamed the commands or turned the league
            # off; that is their call, so nothing here overwrites them.
            return row
        from services.draft_service import _ensure_default_mode
        mode = _ensure_default_mode(session)
        row = ChallengeLeague(
            mode_id=mode.id,
            name=LEAGUE_NAME,
            short_code=LEAGUE_NAME,
            command=f"c{LEAGUE_KEY}",
            tournament_command=TOURNAMENT_COMMAND,
            fixtures_command=FIXTURES_COMMAND,
            sort_order=50,
            is_active=True,
            # Street cricket is domestic: no overseas limits to apply.
            overseas_rule_mode="off", min_overseas=0, max_overseas=11,
            match_format=LEAGUE_NAME,
        )
        session.add(row)
        session.flush()
        logger.info("ispl: provisioned the ISPL challenge league row (id=%s)",
                    row.id)
        return row
    except Exception:
        logger.exception("ispl: could not provision the ISPL league row")
        return None
