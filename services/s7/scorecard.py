"""The batting and bowling scorecards of a Season 7 match, in the season's flat ice.

They are drawn from the payload every match keeps for its scorecards
(``services/scorecard_delivery.py``), so /lastscorecard redraws them too.
"""

import asyncio
import html
import io
import logging

from services.s7 import board, brand as B, flat as F, link

logger = logging.getLogger(__name__)
EDGE, WICKETS, WAITING = F.EDGE, 118, 50


# ── What both cards share ────────────────────────────────────────────

def _head(image, view):
    a, b = view["who"], view["other"]
    middle = [("OVERS", "name", 36, B.STRIP), (view["overs"] or "0", "figure", 42, B.WHITE)]
    if view["out"]:
        middle.append(("ALL OUT", "figure", 36, B.PINK))
    says = [[(who.code, "figure", 44, B.WHITE), (doing, "name", 38, B.STRIP)] for who, doing in zip((a, b), view["does"])]
    F.header(image, a, b, view["score"], middle, says)


def _wickets_tall(view):
    return 62 + 50 * -(-len(view["fow"]) // 5) + 10 if view["fow"] else 0


def _wickets(image, y, view):
    """The score at each wicket, five to a line."""
    B.shape(image, [(0, y), (F.W, y), (F.W, y + _wickets_tall(view)), (0, y + _wickets_tall(view))], B.DEEP)
    B.lean(image, EDGE + 10, y + 42, "FALL OF WICKETS", "name", 36, B.STRIP)
    step = (F.W - 2 * EDGE - 20) / 5
    for i, (runs, when) in enumerate(view["fow"]):
        x, base = EDGE + 12 + (i % 5) * step, y + 98 + 50 * (i // 5)
        B.shape(image, [(x + 9, base - 24), (x + 18, base - 15), (x + 9, base - 6), (x, base - 15)], B.RED)
        x += 30
        x += B.lean(image, x, base, f"{runs}/{i + 1}", "figure", 42, B.WHITE) + 12
        B.write(image, x, base, when, "text", 32, B.SOFT)


def _rate(view):
    """Runs an over, from the score and the overs as they are written."""
    whole, _, part = str(view["overs"] or "0").partition(".")
    try:
        balls = int(whole or 0) * 6 + int(part or 0)
        return f"{int(view['score'].split('/')[0]) * 6 / balls:.2f}" if balls else "–"
    except ValueError:
        return "–"


# ── Batting ──────────────────────────────────────────────────────────

def draw_batting(view):
    people, waiting = view["batters"], view["waiting"]
    rated = any(p["rt"] for p in people)
    image = F.ground(F.HEAD + F.TITLE + F.LINE * len(people) + (WAITING if waiting else 0) + 10 + _wickets_tall(view) + F.TURN)
    _head(image, view)
    y = F.titles(image, F.HEAD, "BATTING", F.BAT_AT, rated)
    best = max((p["r"] for p in people), default=0)
    for p in people:
        y = F.batter(image, y, p, view["who"], lit=p["r"] == best > 0, how=p["how"])
    if waiting:
        used = B.lean(image, EDGE + 10, y + 32, "DID NOT BAT", "name", 32, B.STRIP)
        B.write(image, EDGE + 28 + used, y + 31, ", ".join(waiting), "text", 30, B.SOFT, width=F.W - 2 * EDGE - used - 40, floor=.8)
        y += WAITING
    if view["fow"]:
        _wickets(image, y + 10, view)
    F.totals(image, image.height - F.TURN, (("EXTRAS", view["extras"] or "0"), ("RUN RATE", _rate(view))), view["score"])
    return image


# ── Bowling ──────────────────────────────────────────────────────────

def draw_bowling(view):
    people = view["bowlers"]
    rated = any(p["rt"] for p in people)
    image = F.ground(F.HEAD + F.TITLE + F.LINE * len(people) + 10 + (F.OVERS if view["or"] else 0) + F.TURN)
    _head(image, view)
    y = F.titles(image, F.HEAD, "BOWLING", F.BOWL_AT, rated)
    best = max(((p["w"], -p["r"]) for p in people), default=(0, 0))
    styled = any(p["st"] for p in people)
    for p in people:
        y = F.bowler(image, y, p if styled else {**p, "st": None}, view["who"], lit=(p["w"], -p["r"]) == best and best[0] > 0)
    if view["or"]:
        F.over_bars(image, {"a": [view["other"].code], "or": view["or"], "ow": view["ow"], "n": max(view["n"], len(view["or"]))}, view["other"], view["who"], y + 10)
    F.totals(image, image.height - F.TURN, ((f"{view['other'].code} RUN RATE", _rate(view)),), view["score"])
    return image


# ── From the stored values ───────────────────────────────────────────

def _whole(value):
    try:
        return int(float(value or 0))
    except (TypeError, ValueError):
        return 0


def _tidy(value):
    return str(value or "").strip().removesuffix(".0")


def _tournament(data):
    """The one the match is in, or the one a warm-up is for."""
    return data.get("tournament_id") or data.get("broadcast_tournament_id")


def view_of(session, card_type, data):
    """The drawn values of a stored batting or bowling payload."""
    batting = card_type == "batting"
    event = {"tournament_id": _tournament(data)}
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
    if not link.uses(_tournament(data), read=True):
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
    order = get("batting_order") or impact_player.rebuild_batting_order(get("bat_xi") or [], (state.get("impact_players") or {}).get("usage") or {}, get("bat_team_id"))
    return {**state, "innings": 1, "batting_order": order, "next_batsman_idx": get("next_batsman_idx"), "bat_xi": get("bat_xi") or [], "bowl_xi": get("bowl_xi") or [],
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
        people, entered = [], int(inn.get("next_batsman_idx") or 0)
        for place, p in enumerate(order):
            row, line = rows.get(str(p["roster_id"])) or {}, league._batter(inn, p)
            status = "out" if row.get("out") else "not_out" if row.get("balls") or row.get("batted") or place < entered else "dnb"
            people.append(dict(name=line["n"], rating=line["rt"], runs=line["r"], balls=line["b"], fours=line["4"], sixes=line["6"], status=status,
                               strike_rate=round(line["r"] * 100 / line["b"], 1) if line["b"] else 0,
                               dismissal=(row.get("dismissal") or row.get("how_out") or "out") if status == "out" else "not out" if status == "not_out" else "did not bat"))
        for p in inn["bowl_xi"]:
            line = league._bowler(inn, p)
            if line["b"]:
                attack.append(dict(name=line["n"], rating=line["rt"], style=styles.get(line["n"], {}).get("st", ""), overs=F.overs_of(line["b"]),
                                   maidens=styles.get(line["n"], {}).get("m", 0), dots=line["d"], runs_conceded=line["r"], wickets=line["w"],
                                   economy=round(line["r"] * 6 / line["b"], 2), strike_rate=round(line["b"] / line["w"], 1) if line["w"] else None))
        bat, bowl = str(inn["bat_team_name"]), str(inn["bowl_team_name"])
        runs, wickets = int(inn["total_runs"] or 0), int(inn["total_wickets"] or 0)
        same = dict(fall_of_wickets=[(w, r, str(when)) for r, w, _, when in inn.get("fow") or []], is_first_innings=number == 1, match_title="MATCH",
                    stadium=state.get("stadium"), match_no=state.get("match_id"), tournament_id=state.get("tournament_id"),
                    broadcast_tournament_id=board.look(state),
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
    if not board.applies(state) or not link.uses(board.look(state), read=True):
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
