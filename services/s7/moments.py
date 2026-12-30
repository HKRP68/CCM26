"""The Season 7 card for an in-match milestone, drawn when it is about to be sent."""

from services.s7 import brand, link, milestone

#: Moments about one person, who may have a portrait.
PERSONAL = ("fifty", "century", "three_fer", "five_fer", "hattrick")


def drawer(tournament_id, event, fields):
    """A blocking function giving the card's bytes, or None when there is none."""
    if event not in milestone.MOMENTS or not tournament_id:
        return None

    def draw():
        if not link.uses(tournament_id, read=True):
            return None
        from database import get_session
        from services.tg_storage_service import local_assets_only
        session = get_session()
        try:
            with local_assets_only():
                who = link.side(session, fields.get("team"), tournament_id=tournament_id)
                face = link.portrait(session, player_id=fields.get("player_id"), name=fields.get("player"), who=who, tournament_id=tournament_id) if event in PERSONAL else None
        finally:
            session.close()
        return brand.jpeg(milestone.draw(milestone.moment(event, fields, who, face)))
    return draw
