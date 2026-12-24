"""The Player of the Match card of a Season 7 match."""

import asyncio
import html
import io
import logging

from services.s7 import board as K, brand as B, link, winter as I

logger = logging.getLogger(__name__)
TALL = 1240


def _facts(image, y, title, cells):
    """One glass line of figures, each over its own word."""
    I.glass(image, (K.SIDE, y, K.RIGHT, y + 134))
    I.lean(image, K.SIDE + 34, y + 82, title, "figure", 46, K.AQUA)
    left = K.SIDE + 250
    step = (K.RIGHT - 24 - left) / len(cells)
    for i, (word, value) in enumerate(cells):
        x = left + step * (i + .5)
        I.write(image, x, y + 72, value, "figure", 62, B.WHITE, anchor="ms", width=step - 10)
        I.write(image, x, y + 112, word, "text", 31, K.SHARP, anchor="ms", width=step - 6)


def _stage(image, who, face):
    """Who it is about: their photo rising from the ice, or the side's logo in it."""
    corners = [(70, 190), (560, 190), (600, 230), (600, 700), (560, 740), (70, 740), (30, 700), (30, 230)]
    box = tuple(I.px(v) for v in (20, 180, 610, 750))
    from PIL import Image, ImageDraw, ImageFilter
    w, h = box[2] - box[0], box[3] - box[1]
    cover = Image.new("L", (w * 2, h * 2), 0)
    ImageDraw.Draw(cover).polygon([((I.px(x) - box[0]) * 2, (I.px(y) - box[1]) * 2) for x, y in corners], fill=255)
    cover = cover.resize((w, h), Image.Resampling.BOX)
    halo = Image.new("L", (w + 120, h + 120), 0)
    halo.paste(cover, (60, 60))
    halo = halo.resize((halo.width // 4, halo.height // 4)).filter(ImageFilter.GaussianBlur(9)).resize(halo.size, Image.Resampling.BICUBIC)
    image.paste((90, 200, 255), (box[0] - 60, box[1] - 60), halo.point(lambda v: v * 150 // 255))
    pane = Image.blend(B.coat(who, w, h, 19), Image.new("RGB", (w, h), B.DEEP), .42)
    light = Image.radial_gradient("L").resize((w, h)).point(lambda v: max(0, 120 - v))
    pane.paste((205, 235, 255), (0, 0), light)
    if face is not None:
        B.place(pane, face, (30, 20, w - 30, h), foot=True)
    else:
        B.crest(pane, who, (60, 60, w - 60, h - 60))
    image.paste(pane, box[:2], cover)
    for (x0, y0), (x1, y1) in zip(corners, corners[1:] + corners[:1]):
        ImageDraw.Draw(image).line([I.px(v) for v in (x0, y0, x1, y1)], fill=(226, 246, 255), width=I.px(7))
    for x, y in corners:
        r = I.px(3.5)
        ImageDraw.Draw(image).ellipse((I.px(x) - r, I.px(y) - r, I.px(x) + r, I.px(y) + r), fill=(226, 246, 255))


def draw(view):
    who, bat, bowl = view["who"], view["bat"], view["bowl"]
    rows = [r for r in (bat, bowl) if r]
    height = TALL - (0 if len(rows) == 2 else 152)
    image = I.ground(height)
    B.mark(image, I.px(I.W - 40), I.px(30), I.px(118), anchor="r")
    I.lean(image, 42, 92, "PLAYER OF", "figure", 72, B.WHITE)
    I.lean(image, 28, 154, "THE MATCH", "figure", 72, K.AQUA)
    _stage(image, who, view.get("face"))
    # Beside it: the name, then what they are remembered for in frozen figures.
    middle, room = 930, 600
    first, _, last = view["name"].upper().rpartition(" ")
    if first:
        I.lean(image, middle, 252, first, "name", 58, K.AQUA, anchor="m", width=room)
    I.lean(image, middle, 338, last, "figure", 100, B.WHITE, anchor="m", width=room, floor=.45)
    lead = view["lead"]
    I.figures(image, middle, 610, lead[0], room=580)
    I.lean(image, middle, 684, lead[1], "name", 54, B.WHITE, anchor="m", width=room)
    I.lean(image, middle, 734, view["for"], "name", 40, K.AQUA, anchor="m", width=room)
    y = 772
    if bat:
        rate = f"{bat['r'] * 100 / bat['b']:.1f}" if bat["b"] else "–"
        _facts(image, y, "BATTING", [("RUNS", f"{bat['r']}{'*' if bat['no'] else ''}"), ("BALLS", bat["b"]), ("SIXES", bat["6"]), ("FOURS", bat["4"]), ("STRIKE RATE", rate)])
        y += 134 + K.GAP
    if bowl:
        rate = f"{bowl['r'] * 6 / bowl['b']:.1f}" if bowl["b"] else "–"
        _facts(image, y, "BOWLING", [("WICKETS", bowl["w"]), ("RUNS", bowl["r"]), ("OVERS", K.league._overs(bowl["b"])), ("DOTS", bowl["d"]), ("ECONOMY", rate)])
        y += 134 + K.GAP
    K._foot(image, y, view["result"], view["won"])
    I.write(image, K.MIDDLE, y + 134, view["where"], "text", 32, K.SHARP, anchor="ms", width=I.W - 90)
    return image


# ── From a finished match ────────────────────────────────────────────

def view_of(session, state, result, best):
    """The drawn values, from the pick the bot already made (``_cipl_potm_select``)."""
    from services import cipl_card_image as league
    raw_bat, raw_bowl = best.get("bat") or {}, best.get("bowl") or {}
    get = lambda row, key: int(row.get(key) or 0)
    bat = {"r": get(raw_bat, "runs"), "b": get(raw_bat, "balls"), "4": get(raw_bat, "fours"), "6": get(raw_bat, "sixes"), "no": not raw_bat.get("out")} if get(raw_bat, "balls") else None
    bowl = {key: get(raw_bowl, word) for key, word in (("w", "wickets"), ("r", "runs"), ("b", "balls"), ("d", "dots"))} if get(raw_bowl, "balls") else None
    team = str(best.get("team") or "")
    names = [str(state.get(k) or "") for k in ("inn1_bat_team", "bat_team_name")]
    other = next((n for n in names if n and n != team), "")
    who = link.side(session, team or names[0], tournament_id=state.get("tournament_id"))
    # The bigger of the two efforts leads: a wicket counts for about 25 runs.
    batted = bat and (not bowl or bat["r"] >= bowl["w"] * 25)
    lead = ((str(bat["r"]), ("NOT OUT " if bat["no"] else "") + f"OFF {bat['b']} BALLS") if batted
            else (f"{bowl['w']}/{bowl['r']}", f"IN {league._overs(bowl['b'])} OVERS") if bowl else ("0", ""))
    margin = B.latin(result.get("margin_text")) or f"won by {result.get('margin')} {result.get('margin_type')}"
    said = "MATCH TIED" if result.get("tie") else f"{B.latin(result.get('winner'))} {margin}"
    tour = B.latin(best.get("tournament")) or "CMU Season 7"
    winner = None if result.get("tie") else who if B._plain(result.get("winner")) == B._plain(team) else link.side(session, result.get("winner"), tournament_id=state.get("tournament_id"))
    return {"who": who, "won": winner, "name": B.latin(best.get("name"), "Player"), "face": link.portrait(session, player_id=best.get("player_id"), name=best.get("name")),
            "bat": bat, "bowl": bowl, "lead": lead, "for": f"FOR {who.code}" + (f" V {B.side(other).code}" if other else ""), "result": said.upper(),
            "where": "  ·  ".join(filter(None, (tour, B.latin(state.get("stadium")), f"Match {state['match_id']}" if state.get("match_id") else "")))}


def _picture(state, result, best):
    """JPEG bytes, or None when this match keeps the player's usual card."""
    from services.scorecard_delivery import _potm_card_enabled
    if not best or not K.applies(state) or not link.uses(state["tournament_id"], read=True) or not _potm_card_enabled():
        return None
    from models import Tournament
    from services import card_identity
    from services.tg_storage_service import local_assets_only
    session = card_identity.open_session()
    try:
        tour = session.get(Tournament, int(state["tournament_id"]))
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
    """The award, then both innings' scorecards. False when no S7 award went out."""
    from services.s7 import scorecard
    awarded = await announce(bot, chat_id, state, result, best)
    try:
        await scorecard.announce(bot, chat_id, state)
    except Exception:
        logger.exception("S7 scorecards failed for match %s", state.get("match_id"))
    return awarded
