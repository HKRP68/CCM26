"""Role names used by Franchise Auction squad rules."""

BATTING_ROLE = "Batsman"
BATTING_ALIASES = ("bat", "batsman", "batsmen", "batter", "batters")


def canonical_role(role):
    """Use one role for batting aliases and preserve other category names."""
    if role and role.strip(" ").lower() in BATTING_ALIASES:
        return BATTING_ROLE
    return role
