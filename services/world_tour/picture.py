"""The drawn scorecard of a finished match, by the cards every other match uses."""
from services.world_tour import game as G, teams as T


def render(g):
    """PNG bytes, or ``None`` when the card can not be drawn."""
    from services.sim_long import render_long_summary_image, summary_image_kwargs
    card = G.result_card(g)
    if card is None or not card["innings"]:
        return None
    if g["fmt"] != "t20":
        return render_long_summary_image(card)
    if len(card["innings"]) != 2:
        return None                     # a daily chase has one innings to show
    from services.match_summary_card import generate_match_summary
    kwargs = summary_image_kwargs(dict(card, format="ODI"))
    kwargs.update(overs_total=T.FORMATS["t20"]["overs"], header_left="WORLD TOUR",
                  tagline="25 SIDES|THREE CUPS|WORLD TOUR")
    return generate_match_summary(**kwargs, stadium=g["ground"], pitch_type=g["pitch"])
