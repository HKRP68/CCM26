"""The batting and bowling scorecards of a Season 7 match, in the frozen look.

They are drawn from the payload every match keeps for its scorecards
(``services/scorecard_delivery.py``), so /lastscorecard redraws them too.
"""

import asyncio
import html
import io
import logging

from services.cipl_card_image import _overs as overs_of
from services.s7 import board, brand as B, frozen as K, link, winter as I

logger = logging.getLogger(__name__)
START, FOOT = 506, 40


# ── What both cards share ────────────────────────────────────────────

def _head(image, view):
    """Both logos, the frozen score, and what the two sides were doing."""
    I.frame(image, 34, 34, view["who"])
    I.frame(image, I.W - 334, 34, view["other"], mirror=True)
    B.mark(image, I.px(K.MIDDLE), I.px(26), I.px(104), anchor="m")
    words = []
    for word, value in (("OVERS", view["overs"]), ("EXTRAS", view["extras"])):
        if value:
            words += [(word, "name", 40, K.AQUA), (value, "figure", 48, B.WHITE)]
    if view["out"]:
        words.append(("ALL OUT", "name", 40, K.WARM))
    if words:
        I.row(image, K.MIDDLE, 184, words, anchor="m")
    I.figures(image, K.MIDDLE, 460, view["score"], .92, room=640)
    for x, who, doing in ((184, view["who"], view["does"][0]), (I.W - 184, view["other"], view["does"][1])):
        I.lean(image, x, 330, who.code, "figure", 62, B.WHITE, anchor="m", width=240)
        I.lean(image, x, 374, doing, "name", 38, K.AQUA, anchor="m", width=250)
        if doing == view["side"]:
            I.shape(image, [(x - 62, 390), (x + 70, 390), (x + 66, 398), (x - 66, 398)], K.AQUA)


def _wickets_tall(view):
    rows = -(-len(view["fow"]) // 5)
    return 66 + 48 * rows + 14 if rows else 0


def _wickets(image, y, view):
    """The score at each wicket, five to a line."""
    tall = _wickets_tall(view)
    I.glass(image, (K.SIDE, y, K.RIGHT, y + tall))
    I.lean(image, K.SIDE + 30, y + 46, "FALL OF WICKETS", "figure", 38, K.AQUA)
    step = (K.RIGHT - K.SIDE - 60) / 5
    for i, (runs, when) in enumerate(view["fow"]):
        x, base = K.SIDE + 34 + (i % 5) * step, y + 100 + 48 * (i // 5)
        I.flake(image, x + 10, base - 14, 10)
        x += 32
        x += I.write(image, x, base, f"{runs}/{i + 1}", "figure", 42, B.WHITE) + 10
        I.write(image, x, base, when, "text", 32, K.SHARP)


# ── Batting ──────────────────────────────────────────────────────────

LINE = 84


def draw_batting(view):
    people, waiting = view["batters"], view["waiting"]
    rated = any(p["rt"] for p in people)
    table = 66 + LINE * len(people) + 8 + (56 if waiting else 0)
    height = START + table + K.GAP + (_wickets_tall(view) + K.GAP if view["fow"] else 0) + FOOT - K.GAP
    image = I.ground(max(height, 900))
    _head(image, view)
    I.glass(image, (K.SIDE, START, K.RIGHT, START + table))
    K._columns(image, START + 46, "BATTING", (((K.CHIP + 28, "OVR"),) if rated else ()) + K.BAT_AT)
    best = max((p["r"] for p in people), default=0)
    for i, p in enumerate(people):
        base = START + 66 + LINE * i + 42
        K._divide(image, base - 44)
        lit = p["r"] == best and best > 0
        if lit:
            I.shape(image, [(K.SIDE + 24, base - 32), (K.SIDE + 34, base - 32), (K.SIDE + 24, base + 32), (K.SIDE + 14, base + 32)], K.AQUA)
        room = K.ROOM if rated else K.ROOM + 90
        I.write(image, K.NAME, base, p["n"].upper(), "name", 47, B.WHITE, width=room)
        I.write(image, K.NAME, base + 31, p["how"], "text", 29, K.AQUA if p["no"] else K.SHARP, width=room)
        base += 14
        if rated:
            K._rating(image, K.CHIP, base, p["rt"])
        rate = f"{p['r'] * 100 / p['b']:.1f}" if p["b"] else "–"
        for n, ((x, _), value) in enumerate(zip(K.BAT_AT, (p["r"], p["b"], p["6"], p["4"], rate))):
            I.write(image, x, base + (3 if n == 0 else 0), value, "figure", 58 if n == 0 else 44, B.WHITE if n == 0 else K.SHARP, anchor="rs")
            if n == 0 and p["no"]:
                I.write(image, x + 3, base + 3, "*", "figure", 50, K.AQUA)
    if waiting:
        base = START + table - 24
        K._divide(image, base - 40)
        used = I.lean(image, K.SIDE + 30, base, "DID NOT BAT", "name", 34, K.LOW)
        I.write(image, K.SIDE + 48 + used, base, ", ".join(waiting), "text", 32, K.SHARP, width=K.RIGHT - K.SIDE - used - 84, floor=.8)
    if view["fow"]:
        _wickets(image, START + table + K.GAP, view)
    return image


# ── Bowling ──────────────────────────────────────────────────────────

def draw_bowling(view):
    people = view["bowlers"]
    rated, styled = any(p["rt"] for p in people), any(p["st"] for p in people)
    line = 100 if styled else 78
    table = 66 + line * len(people) + 6
    chart = 252 if view["or"] else 0
    height = START + table + K.GAP + (chart + K.GAP if chart else 0) + FOOT - K.GAP
    if height > I.H and chart:              # a long attack leaves no room for the chart
        height, chart = height - chart - K.GAP, 0
    image = I.ground(max(height, 900))
    _head(image, view)
    I.glass(image, (K.SIDE, START, K.RIGHT, START + table))
    K._columns(image, START + 46, "BOWLING", (((K.CHIP + 28, "OVR"),) if rated else ()) + K.BOWL_AT)
    best = max(((p["w"], -p["r"]) for p in people), default=(0, 0))
    for i, p in enumerate(people):
        base = START + 66 + line * i + (46 if styled else 54)
        K._divide(image, base - (48 if styled else 56))
        if (p["w"], -p["r"]) == best and best[0]:
            I.shape(image, [(K.SIDE + 26, base - 36), (K.SIDE + 36, base - 36), (K.SIDE + 24, base + (38 if styled else 4)), (K.SIDE + 14, base + (38 if styled else 4))], K.AQUA)
        room = K.ROOM if rated else K.ROOM + 90
        I.write(image, K.NAME, base, p["n"].upper(), "name", 52, B.WHITE, width=room)
        if styled:
            I.write(image, K.NAME, base + 36, p["st"] or "Bowler", "text", 31, K.AQUA, width=room)
            base += 16
        if rated:
            K._rating(image, K.CHIP, base, p["rt"])
        for n, ((x, _), value) in enumerate(zip(K.BOWL_AT, (p["o"], p["m"], p["r"], p["w"], p["d"], p["e"]))):
            I.write(image, x, base + (3 if n == 3 else 0), value, "figure", 60 if n == 3 else 46, B.WHITE if n == 3 else K.SHARP, anchor="rs")
    y = START + table + K.GAP
    if chart:
        K._overs(image, {"or": view["or"], "ow": view["ow"], "n": max(view["n"], len(view["or"]))}, None, None, y)
    return image


# ── From the stored values ───────────────────────────────────────────

def _whole(value):
    try:
        return int(float(value or 0))
    except (TypeError, ValueError):
        return 0


def _tidy(value):
    return str(value or "").strip().removesuffix(".0")


def view_of(session, card_type, data):
    """The drawn values of a stored batting or bowling payload."""
    batting = card_type == "batting"
    event = {"tournament_id": data.get("tournament_id")}
    mine = link.side(session, data.get("team_name") or "Team", **event,
                     **{k: data[k] for k in ("tournament_team_id", "challenge_team_id") if data.get(k)})
    theirs = link.side(session, data.get("opponent_name") or "Opponents", **event)
    mine, theirs = B.apart(mine, theirs)
    runs, wickets, overs = (_whole(data.get(k)) if i < 2 else _tidy(data.get(k)) for i, k in enumerate(
        ("total_runs", "total_wickets", "overs_str") if batting else ("opp_score", "opp_wickets", "opp_overs")))
    rows = data.get("over_runs") or []
    view = {
        "extras": "", "who": mine, "other": theirs, "does": ("BATTING", "BOWLING") if batting else ("BOWLING", "BATTING"),
        "side": "BATTING" if batting else "BOWLING", "score": f"{runs}/{wickets}", "overs": overs, "out": wickets >= 10,
        "or": [_whole(v) for v in rows], "ow": [_whole(v) for v in (data.get("over_wickets") or [0] * len(rows))], "n": _whole(data.get("overs_total")),
        "fow": [(_whole(f[1]), _tidy(f[2])) for f in data.get("fall_of_wickets") or [] if len(f) > 2][:10]}
    name = lambda p: B.latin(p.get("name"), "Player")
    if batting:
        went = [p for p in data.get("batsmen_rows") or [] if p.get("status") != "dnb"]
        view["batters"] = [{"n": name(p), "rt": _whole(p.get("rating")) if str(p.get("rating")).isdigit() else 0, "r": _whole(p.get("runs")), "b": _whole(p.get("balls")),
                            "4": _whole(p.get("fours")), "6": _whole(p.get("sixes")), "no": p.get("status") != "out",
                            "how": B.latin(p.get("dismissal"), "out" if p.get("status") == "out" else "not out")} for p in went][:12]
        view["waiting"] = [name(p) for p in data.get("batsmen_rows") or [] if p.get("status") == "dnb"]
        view["extras"] = str(_whole((data.get("extras_dict") or {}).get("total")))
    else:
        view["bowlers"] = [{"n": name(p), "rt": _whole(p.get("rating")) if str(p.get("rating")).isdigit() else 0, "st": B.latin(p.get("style")), "o": _tidy(p.get("overs")),
                            "m": _whole(p.get("maidens")), "r": _whole(p.get("runs_conceded")), "w": _whole(p.get("wickets")),
                            "d": _whole(p.get("dots")), "e": f"{float(p.get('economy') or 0):.1f}"} for p in data.get("bowlers_rows") or []][:11]
    return view


def generate(session, card_type, data):
    """JPEG bytes, or None when this match doesn't wear the design."""
    if not link.uses(data.get("tournament_id"), read=True):
        return None
    view = view_of(session, card_type, data)
    return B.jpeg((draw_batting if card_type == "batting" else draw_bowling)(view), 86)


# ── From a finished approach match ───────────────────────────────────

def _innings(state, first):
    """One innings of a finished match, as if it had only just ended."""
    if not first:
        return state
    from services import impact_player
    get = lambda key, default=None: state.get(f"inn1_{key}", default)
    order = impact_player.rebuild_batting_order(get("bat_xi") or [], (state.get("impact_players") or {}).get("usage") or {}, get("bat_team_id"))
    return {**state, "innings": 1, "batting_order": order, "bat_xi": get("bat_xi") or [], "bowl_xi": get("bowl_xi") or [],
            "bat_stats": get("bat_stats") or {}, "bowl_stats": get("bowl_stats") or {}, "fow": get("fow") or [],
            "total_runs": get("runs", 0), "total_wickets": get("wickets", 0), "bat_team_name": get("bat_team"), "bowl_team_name": get("bowl_team"),
            "bat_team_id": get("bat_team_id"), "bowl_team_id": get("bowl_team_id"),
            "over_runs": get("over_runs") or [], "over_wkts": get("over_wkts") or [], "current_bowler": None}


def cards(state):
    """Batting and bowling cards of both innings, ready for ``record_cards``."""
    from services import cipl_card_image as league, cipl_match as cm
    out = []
    for number in (1, 2):
        inn = _innings(state, number == 1)
        overs = str(state.get("inn1_overs") if number == 1 else cm.format_overs(state))
        rows, styles, attack = inn.get("bat_stats") or {}, board._styles(inn), []
        order = list(inn.get("batting_order") or [])
        order += [p for p in inn["bat_xi"] if p["roster_id"] not in {q["roster_id"] for q in order}
                  and (rows.get(str(p["roster_id"])) or {}).get("balls")]
        people = []
        for p in order:
            row, line = rows.get(str(p["roster_id"])) or {}, league._batter(inn, p)
            status = "out" if row.get("out") else "not_out" if row.get("balls") or row.get("batted") else "dnb"
            people.append(dict(name=line["n"], rating=line["rt"], runs=line["r"], balls=line["b"], fours=line["4"], sixes=line["6"], status=status,
                               strike_rate=round(line["r"] * 100 / line["b"], 1) if line["b"] else 0,
                               dismissal=(row.get("dismissal") or row.get("how_out") or "out") if status == "out" else "not out" if status == "not_out" else "did not bat"))
        for p in inn["bowl_xi"]:
            line = league._bowler(inn, p)
            if line["b"]:
                attack.append(dict(name=line["n"], rating=line["rt"], style=styles.get(line["n"], {}).get("st", ""), overs=overs_of(line["b"]),
                                   maidens=styles.get(line["n"], {}).get("m", 0), dots=line["d"], runs_conceded=line["r"], wickets=line["w"],
                                   economy=round(line["r"] * 6 / line["b"], 2), strike_rate=round(line["b"] / line["w"], 1) if line["w"] else None))
        bat, bowl = str(inn["bat_team_name"]), str(inn["bowl_team_name"])
        runs, wickets = int(inn["total_runs"] or 0), int(inn["total_wickets"] or 0)
        same = dict(fall_of_wickets=[(w, r, str(when)) for r, w, _, when in inn.get("fow") or []], is_first_innings=number == 1, match_title="MATCH",
                    stadium=state.get("stadium"), match_no=state.get("match_id"), tournament_id=state.get("tournament_id"),
                    over_runs=list(inn.get("over_runs") or []), over_wickets=list(inn.get("over_wkts") or []), overs_total=int(state.get("overs") or 20))
        extras = max(0, runs - sum(p["runs"] for p in people))
        out.append(dict(card_type="batting", innings=number, caption=f"🏏 <b>{html.escape(bat)}</b> — Batting Scorecard", payload=dict(
            same, team_name=bat, opponent_name=bowl, total_runs=runs, total_wickets=wickets, overs_str=overs, batsmen_rows=people,
            extras_dict=dict(total=extras, wd=0, nb=0, b=0, lb=0), target=int(state["inn1_runs"]) + 1 if number == 2 else None)))
        out.append(dict(card_type="bowling", innings=number, caption=f"🎳 <b>{html.escape(bowl)}</b> — Bowling Scorecard", payload=dict(
            same, team_name=bowl, opponent_name=bat, opp_score=runs, opp_wickets=wickets, opp_overs=overs, bowlers_rows=attack)))
    return out


def _made(state):
    """``(cards, pictures)`` for a finished match, or None when it isn't a Season 7 one."""
    if not board.applies(state) or not link.uses(state["tournament_id"], read=True):
        return None
    from services import scorecard_delivery as sd
    from services.tg_storage_service import local_assets_only
    found = cards(state)
    sd.record_cards(state["match_id"], state["chat_id"], found)
    with local_assets_only():
        return found, [sd.render_card(card["card_type"], card["payload"]) for card in found]


async def announce(bot, chat_id, state):
    """Post both innings' scorecards as one album. Returns the messages sent."""
    from telegram import InputMediaPhoto
    from services import scorecard_delivery as sd
    made = await asyncio.to_thread(_made, state)
    if not made:
        return []
    kept = [(card, data) for card, data in zip(*made) if data]
    if len(kept) < 2:
        return []
    sent = await bot.send_media_group(chat_id=chat_id, media=[
        InputMediaPhoto(media=io.BytesIO(data), caption=card["caption"], parse_mode="HTML") for card, data in kept])
    for (card, _), message in zip(kept, sent or []):
        if getattr(message, "photo", None):
            await asyncio.to_thread(sd.mark_delivered, state["match_id"], card["innings"], card["card_type"], file_id=message.photo[-1].file_id)
    return sent
