"""The Player of the Match card of a Season 7 match."""

import asyncio
import html
import io
import logging

from services import cipl_card_image as league
from services.s7 import board, brand as B, flat as F, link
from services.warmups import label

logger = logging.getLogger(__name__)
STAGE, FACTS = 560, 146


def _facts(image, y, who, title, cells):
    """One leaning plate of figures, each over its own word."""
    B.bar(image, F.EDGE - 4, y + 10, F.W - 40, y + FACTS - 6, F.PLATE, slip=30)
    B.bar(image, F.EDGE - 4, y + 10, F.EDGE + 244, y + FACTS - 6, B.FROST, slip=30)
    B.bar(image, F.EDGE - 4, y + 10, F.EDGE + 10, y + FACTS - 6, B.bright(who.colour, 90), slip=30)
    B.lean(image, F.EDGE + 142, y + 92, title, "figure", 50, B.NAVY, anchor="m", width=190)
    left = F.EDGE + 270
    step = (F.W - 40 - left) / len(cells)
    for i, (word, value) in enumerate(cells):
        x = left + step * (i + .5)
        B.lean(image, x + 8, y + 80, value, "figure", 66, B.WHITE, anchor="m", width=step - 14)
        B.lean(image, x, y + 122, word, "name", 32, B.STRIP, anchor="m", width=step - 10)


def draw(view):
    who, bat, bowl = view["who"], view["bat"], view["bowl"]
    height = STAGE + 10 + FACTS * sum(1 for r in (bat, bowl) if r) + 6 + F.TURN + 62
    image = F.ground(height)
    # The player's side: their team's ice, cut at the mark's angle.
    slip = 130
    B.shape(image, [(0, 0), (640, 0), (640 - slip, STAGE), (0, STAGE)], B.coat(who, 640, STAGE, 31))
    B.bar(image, 640 - slip, 0, 652 - slip, STAGE, B.WHITE, slip=slip)
    B.shape(image, [(566, STAGE - 84), (F.W, STAGE - 152), (F.W, STAGE - 134)], B.PINK)
    if view.get("face") is not None:
        B.place(image, view["face"], (10, 30, 560, STAGE), foot=True)
        B.crest(image, who, (14, 14, 164, 144))
    else:
        B.crest(image, who, (34, 50, 540, STAGE - 50))
    B.mark(image, F.W - 30, 20, 108, anchor="r")
    B.lean(image, 684, 76, "PLAYER OF", "figure", 62, B.WHITE)
    B.lean(image, 672, 130, "THE MATCH", "figure", 62, B.STRIP)
    middle, room = 930, 590
    first, _, last = view["name"].upper().rpartition(" ")
    if first:
        B.lean(image, middle + 14, 196, first, "name", 50, B.STRIP, anchor="m", width=room)
    B.lean(image, middle, 272, last, "figure", 88, B.WHITE, anchor="m", width=room, floor=.45)
    lead = view["lead"]
    B.lean(image, middle - 20, 440, lead[0], "figure", 200, B.WHITE, anchor="m", width=560, texture=B.ice(560, 260, F.WHITE_ICE, cell=80, seed=4))
    B.shape(image, [(556, STAGE - 74), (F.W, STAGE - 74), (F.W, STAGE), (538, STAGE)], B.NAVY)
    B.row(image, 912, STAGE - 22, [(lead[1], "figure", 46, B.WHITE), (view["for"], "name", 40, B.STRIP)], anchor="m", gap=18, slant=True)
    y = STAGE + 4
    if bat:
        rate = f"{bat['r'] * 100 / bat['b']:.1f}" if bat["b"] else "–"
        _facts(image, y, who, "BATTING", [("RUNS", f"{bat['r']}{'*' if bat['no'] else ''}"), ("BALLS", bat["b"]), ("SIXES", bat["6"]), ("FOURS", bat["4"]), ("STRIKE RATE", rate)])
        y += FACTS
    if bowl:
        rate = f"{bowl['r'] * 6 / bowl['b']:.1f}" if bowl["b"] else "–"
        _facts(image, y, who, "BOWLING", [("WICKETS", bowl["w"]), ("RUNS", bowl["r"]), ("OVERS", league._overs(bowl["b"])), ("DOTS", bowl["d"]), ("ECONOMY", rate)])
        y += FACTS
    F.banner(image, y + 12, view["result"], view["won"], marks=False)
    F.white(image, height - 62, 62, view["where"])
    return image


# ── From a finished match ────────────────────────────────────────────

def view_of(session, state, result, best):
    """The drawn values, from the pick the bot already made (``_cipl_potm_select``)."""
    raw_bat, raw_bowl = best.get("bat") or {}, best.get("bowl") or {}
    get = lambda row, key: int(row.get(key) or 0)
    bat = {"r": get(raw_bat, "runs"), "b": get(raw_bat, "balls"), "4": get(raw_bat, "fours"), "6": get(raw_bat, "sixes"), "no": not raw_bat.get("out")} if get(raw_bat, "balls") else None
    bowl = {key: get(raw_bowl, word) for key, word in (("w", "wickets"), ("r", "runs"), ("b", "balls"), ("d", "dots"))} if get(raw_bowl, "balls") else None
    team = str(best.get("team") or "")
    names = [str(state.get(k) or "") for k in ("inn1_bat_team", "bat_team_name")]
    other = next((n for n in names if n and n != team), "")
    who = link.side(session, team or names[0], tournament_id=board.look(state))
    # The bigger of the two efforts leads: a wicket counts for about 25 runs.
    batted = bat and (not bowl or bat["r"] >= bowl["w"] * 25)
    lead = ((str(bat["r"]), ("NOT OUT " if bat["no"] else "") + f"OFF {bat['b']} BALLS") if batted
            else (f"{bowl['w']}/{bowl['r']}", f"IN {league._overs(bowl['b'])} OVERS") if bowl else ("0", ""))
    margin = B.latin(result.get("margin_text")) or f"won by {result.get('margin')} {result.get('margin_type')}"
    said = "MATCH TIED" if result.get("tie") else f"{B.latin(result.get('winner'))} {margin}"
    tour = B.latin(best.get("tournament")) or "CMU Season 7"
    winner = None if result.get("tie") else who if B._plain(result.get("winner")) == B._plain(team) else link.side(session, result.get("winner"), tournament_id=board.look(state))
    return {"who": who, "won": winner, "name": B.latin(best.get("name"), "Player"), "face": link.portrait(session, player_id=best.get("player_id"), name=best.get("name"), who=who, tournament_id=board.look(state)),
            "bat": bat, "bowl": bowl, "lead": lead, "for": f"FOR {who.code}" + (f" V {B.side(other).code}" if other else ""), "result": said.upper(),
            "where": "  ·  ".join(filter(None, (tour, B.latin(state.get("stadium")), label(state) or (f"Match {state['match_id']}" if state.get("match_id") else ""))))}


def _picture(state, result, best):
    """JPEG bytes, or None when this match keeps the player's usual card."""
    from services.scorecard_delivery import _potm_card_enabled
    if not best or not board.applies(state) or not link.uses(board.look(state), read=True) or not _potm_card_enabled():
        return None
    from models import Tournament
    from services import card_identity
    from services.tg_storage_service import local_assets_only
    session = card_identity.open_session()
    try:
        tour = session.get(Tournament, int(board.look(state)))
        with local_assets_only():
            return B.jpeg(draw(view_of(session, state, result, {**best, "tournament": getattr(tour, "name", "")})))
    finally:
        session.close()


def caption(best):
    return (f"🏅 <b>{html.escape(str(best.get('name') or 'Player of the Match'))}</b>"
            f"{' — ' + html.escape(str(best['team'])) if best.get('team') else ''}\n❄️ Player of the Match")


async def announce(bot, chat_id, state, result, best):
    """Post the card. False when the match keeps the usual one, or it failed."""
    from services.scorecard_delivery import send_photo_with_retry
    try:
        data = await asyncio.to_thread(_picture, state, result, best)
    except Exception:
        logger.exception("S7 player of the match card failed for match %s", state.get("match_id"))
        return False
    return bool(data and await send_photo_with_retry(bot, chat_id, lambda: io.BytesIO(data), caption=caption(best)))


async def after_match(bot, chat_id, state, result, best):
    """The award, both innings' scorecards and, after the final, the champions. False when no S7 award went out."""
    from services.s7 import playoffs, scorecard
    awarded = await announce(bot, chat_id, state, result, best)
    try:
        await scorecard.announce(bot, chat_id, state)
    except Exception:
        logger.exception("S7 scorecards failed for match %s", state.get("match_id"))
    if state.get("tournament_id"):
        try:
            await playoffs.announce(bot, chat_id, state["match_id"])
        except Exception:
            logger.exception("S7 champions card failed for match %s", state.get("match_id"))
    return awarded
