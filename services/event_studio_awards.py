"""Tournament award rewards, settled once from the official honour snapshot.

An award is decided by the same snapshot the Honour Board publishes, so a reward can
never disagree with the record players are shown. Each award pays at most one bundle
per participant, keyed by its own reward source, so the existing uniqueness on
``studio_competition_rewards`` makes settlement idempotent however often finalization
runs.

The player awards -- the caps, MVP, Player of the Final, Winning Captain -- name a
player, and the bundle is paid to the manager whose franchise that player appeared for.
"""

from sqlalchemy import select

from models_events import StudioContribution, StudioFixtureResult, StudioStarClaim
from services import event_studio_items as inventory
from services.event_studio_rules import TIERS, integer

# Every award, in seniority order: an exclusive event pays only the first one won.
# The value says which part of the honour snapshot decides it.
AWARDS = {
    "champion": ("Champion", "team"),
    "runner_up": ("Runner-up", "team"),
    "qualified": ("Playoff qualification", "progress"),
    # Paid for staying in the tournament to the end. Conduct is Fair Play's job, so
    # this one does not ask whether any fixture was actually contested.
    "completion": ("Tournament completion", "progress"),
    "mvp": ("MVP", "player_of_tournament"),
    "orange_cap": ("Orange Cap", "runs"),
    "purple_cap": ("Purple Cap", "wickets"),
    "player_of_final": ("Player of the Final", "player_of_final"),
    "winning_captain": ("Winning Captain", "winning_captain"),
    "most_sixes": ("Most Sixes", "sixes"),
    "most_fours": ("Most Fours", "fours"),
    "all_objectives": ("All objectives completed", "progress"),
    "fair_play": ("Fair Play", "progress"),
}
# The awards read straight off the snapshot's player rankings.
PLAYER_AWARDS = {key: field for key, (_, field) in AWARDS.items()
                 if field not in ("team", "progress")}
MAX_AMOUNT = 1_000_000


def configured(config):
    """The award bundles this event pays, keyed by award."""
    rows = config.get("awards") or {}
    return {key: row for key, row in rows.items()
            if any(row.get(tier) for tier in TIERS) or any(row.get(tier + "_items") for tier in TIERS)}


def enabled(config):
    return bool(configured(config))


def source(key):
    return f"award:{key}"


def validate(config):
    rows = config.get("awards") or {}
    if not isinstance(rows, dict):
        raise ValueError("Tournament awards must be an object keyed by award.")
    if type(config.get("awards_exclusive", False)) is not bool:
        raise ValueError("Choose whether tournament awards are cumulative or exclusive.")
    for key, row in rows.items():
        if key not in AWARDS:
            raise ValueError(f"Unsupported tournament award {key}.")
        if not isinstance(row, dict) or set(row) - {*TIERS, *(tier + "_items" for tier in TIERS)}:
            raise ValueError(f"{key}: unsupported award fields.")
        for tier in TIERS:
            bundle = row.get(tier) or {}
            if not isinstance(bundle, dict):
                raise ValueError(f"{key}: each award track must be an asset bundle.")
            from services.event_studio_rules import ASSETS
            for asset, amount in bundle.items():
                if asset not in ASSETS:
                    raise ValueError(f"{key}: unsupported award asset {asset}.")
                integer(amount, f"{key} {tier} {asset}", 0, MAX_AMOUNT)
            inventory.validate_items(row.get(tier + "_items", []))
        for asset in (row.get("free") or {}):
            # Diamond is a membership benefit, so it may never pay less than Free.
            if (row.get("diamond") or {}).get(asset, 0) < row["free"][asset]:
                raise ValueError(f"{key}: Diamond must award at least the Free {asset}.")
    if not rows:
        return
    if config.get("kind") != "live" or config.get("objective_scope") != "tournament":
        raise ValueError("Tournament awards require a Live Event with tournament objectives.")
    if not (config.get("competition") or {}).get("honour_board"):
        raise ValueError("Tournament awards are decided by the Honour Board. Enable it first.")


def liability(config):
    """The most the awards can pay in wallet assets. A Solo room decides its own awards,
    so every player could win them."""
    from services.event_studio_rules import ASSETS, TIERS as TRACKS
    total = {}
    for asset in ASSETS:
        peaks = [max((row.get(tier) or {}).get(asset, 0) for tier in TRACKS) for row in configured(config).values()]
        total[asset] = config["max_users"] * ((max if config.get("awards_exclusive") else sum)(peaks) if peaks else 0)
    return total


def _names(config):
    return {key: team["name"] for key, team in config["snapshot"].items()}


def _player_winners(config, snapshot):
    """Team keys credited with each player award, from the snapshot's own rankings."""
    by_name = {name: key for key, name in _names(config).items()}
    awards = snapshot.get("awards") or {}
    return {key: {row.get("team_key") or by_name.get(row.get("team")) for row in awards.get(field, [])}
            for key, field in PLAYER_AWARDS.items()}


def won(db, config, entrant, snapshot, rows):
    """The awards this participant has earned, in seniority order."""
    team = entrant.team_key
    players = _player_winners(config, snapshot)
    earned = []
    for key in AWARDS:
        if key in players:
            if team in players[key]:
                earned.append(key)
            continue
        if key == "champion" and snapshot.get("champion") == team:
            earned.append(key)
        elif key == "runner_up" and snapshot.get("runner_up_key") == team:
            earned.append(key)
        elif key == "qualified" and _reached_playoffs(config, team, rows):
            earned.append(key)
        elif key == "completion":
            # settle() only runs once the room has finished, so every human
            # participant still holding a seat has completed it.
            earned.append(key)
        elif key == "all_objectives" and _claimed_everything(db, config, entrant):
            earned.append(key)
        elif key == "fair_play" and _played(db, entrant) and not _offended(db, entrant, rows):
            earned.append(key)
    return earned


def _reached_playoffs(config, team, rows):
    stages = {key: row["stage"] for key, row in
              {item["key"]: item for item in config["fixtures"]}.items()}
    return any(stages.get(fixture.fixture_key) == "playoff" and team in (fixture.home, fixture.away)
               for fixture, _ in rows)


def _played(db, entrant):
    return db.scalar(select(StudioContribution.participant_id)
                     .filter_by(participant_id=entrant.id).limit(1)) is not None


def _claimed_everything(db, config, entrant):
    from services import event_studio_objectives as goals
    wanted = {row["id"] for row in goals.active_rows(config)}
    if not wanted:
        return False
    claimed = set(db.scalars(select(StudioStarClaim.objective_id).where(
        StudioStarClaim.participant_id == entrant.id, StudioStarClaim.claimed_at.is_not(None))))
    return wanted <= claimed


def _offended(db, entrant, rows):
    """Whether this manager forfeited or failed to appear for a fixture."""
    team = entrant.team_key
    for _, result in rows:
        if result is not None and (result.detail or {}).get("offender") == team:
            return True
    return False


def bundle(config, entrant, key, tier):
    """The assets one award pays, with its frozen pack and card items resolved."""
    row = (config.get("awards") or {}).get(key) or {}
    return inventory.bundle_for(config, entrant, source(key), row, tier)


def settle(db, config, entrant, snapshot, rows, tier, grant):
    """Pay this participant's awards. ``grant(source, assets, tier)`` records one."""
    paid = configured(config)
    if not paid:
        return []
    earned = [key for key in won(db, config, entrant, snapshot, rows) if key in paid]
    if config.get("awards_exclusive") and earned:
        earned = earned[:1]
    for key in earned:
        grant(source(key), bundle(config, entrant, key, tier), tier)
    return earned
