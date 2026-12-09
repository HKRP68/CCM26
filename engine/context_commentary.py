"""Evidence-only commentary over an already recorded innings.

No network, database access, global memory, match RNG, or mutation. Call only
with an authorized score snapshot. A partial or contradictory stream is not a
basis for absolute scores or milestone claims.
"""
from collections import defaultdict, deque
from dataclasses import dataclass
import os
import hashlib
import json

MAX_EVENTS = 2000
VERSION = "context-v2.1"


def enabled():
    return os.getenv("CMU_CONTEXT_COMMENTARY_V2", "").strip().lower() in ("1", "true", "yes")


def _number(value):
    return type(value) is int and value >= 0


def _name(value, fallback):
    return " ".join(value.split())[:100] if isinstance(value, str) and value.strip() else fallback


@dataclass(frozen=True)
class Line:
    seq: int
    innings: int
    legal_balls: int
    runs: int
    wickets: int
    topic: str
    text: str
    heading: str = ""
    over_number: int = 0
    outcome: str = ""
    evidence: str = ""
    ai_assisted: bool = False
    # Replay-only per-delivery context, not part of the public serialized feed.
    broadcast: tuple = ()


def build_feed(detail, *, innings, runs, wickets, legal_balls, target=None,
               quota=None, limit=6):
    """Replay only the selected innings, return bounded verified recent lines.

    The latest chase equation may use the current target/quota. Earlier
    deliveries never inherit a revised target from the current snapshot.
    Unsupported/missing evidence returns an empty tuple, not invented facts.
    """
    if not isinstance(detail, dict) or detail.get("version") != 1:
        return ()
    if innings not in (1, 2) or not all(_number(x) for x in (runs, wickets, legal_balls)):
        return ()
    starts = detail.get("innings_starts")
    start = starts.get(str(innings)) if isinstance(starts, dict) else None
    if not isinstance(start, dict) or start.get("complete") is not True:
        return ()
    if start.get("legal") != 0 or start.get("runs") != 0:
        return ()
    events = detail.get("deliveries")
    if not isinstance(events, list) or not events or len(events) > MAX_EVENTS:
        return ()
    if type(limit) is not int or not 1 <= limit <= MAX_EVENTS:
        return ()
    if any(not isinstance(e, dict) or type(e.get("seq")) is not int
           or e["seq"] != i or e.get("innings") not in (1, 2)
           for i, e in enumerate(events, 1)):
        return ()
    if any(a["innings"] > b["innings"] for a, b in zip(events, events[1:])):
        return ()
    unit_size = 5 if detail.get("ball_format") == "The100" else 6
    rows = [e for e in events if e["innings"] == innings]
    if not rows:
        return ()
    total = lost = legal = dots = 0
    bat = defaultdict(int)
    bowl_wickets = defaultdict(int)
    bat_faced = defaultdict(int)
    bowl_conceded = defaultdict(int)
    bowl_legal = defaultdict(int)
    matchup = defaultdict(lambda: [0, 0, 0])
    recent_events = deque()
    over_total = over_dots = over_legal = 0
    last_unit = 0
    dropped = {}
    recent_wickets = deque()
    recent_lines = deque(maxlen=limit)
    stand_key = None
    stand_runs = 0
    previous_boundary = previous_wicket = False
    for index, event in enumerate(rows):
        if not all(_number(event.get(k)) for k in ("team_runs", "bat_runs", "wicket_number")):
            return ()
        if any(type(event.get(k)) is not bool for k in ("legal", "wicket", "bowler_wicket")):
            return ()
        tr, br, wicket = event["team_runs"], event["bat_runs"], event["wicket"]
        if br > tr or event["wicket_number"] != lost + 1 or (event["bowler_wicket"] and not wicket):
            return ()
        rid, bid = event.get("rid"), event.get("bid")
        if not isinstance(rid, (str, int)) or not isinstance(bid, (str, int)):
            return ()
        rid, bid = str(rid), str(bid)
        batter = _name(event.get("batter"), "The batter")
        bowler = _name(event.get("bowler"), "The bowler")
        pair = event.get("pair")
        key = None
        if isinstance(pair, list) and len(pair) == 2 and all(
                isinstance(p, dict) and isinstance(p.get("rid"), (str, int)) for p in pair):
            ids = sorted(str(p["rid"]) for p in pair)
            if ids[0] != ids[1] and rid in ids:
                key = (lost, tuple(ids))
        if key is None or key != stand_key:
            stand_runs = 0
        stand_key = key
        before_stand = stand_runs
        before_bat = bat[rid]
        before_total, before_legal = total, legal
        bat[rid] += br
        total += tr
        over_number = legal // unit_size + 1
        legal += int(event["legal"])
        if over_number != last_unit:
            over_total = over_dots = over_legal = 0
            last_unit = over_number
        over_total += tr
        over_dots += int(event["legal"] and tr == 0 and not wicket)
        over_legal += int(event["legal"])
        faced, conceded = event.get("faced"), event.get("conceded")
        if _number(faced) and faced <= 1 and bat_faced[rid] is not None:
            bat_faced[rid] += faced
        else:
            bat_faced[rid] = None
        if _number(conceded) and conceded <= tr and bowl_conceded[bid] is not None:
            bowl_conceded[bid] += conceded
        else:
            bowl_conceded[bid] = None
        bowl_legal[bid] += int(event["legal"])
        pair_fig = matchup[(rid, bid)]
        pair_fig[0] += br
        pair_fig[1] += int(event["legal"])
        pair_fig[2] += int(event["legal"] and tr == 0 and not wicket)
        recent_events.append((legal, tr, int(wicket)))
        while recent_events and recent_events[0][0] <= legal - 12:
            recent_events.popleft()
        lost += int(wicket)
        if lost > 10:
            return ()
        if key is not None:
            stand_runs += tr
        if event["bowler_wicket"]:
            bowl_wickets[bid] += 1
        if wicket:
            recent_wickets.append(legal)
        while recent_wickets and legal - recent_wickets[0] >= 12:
            recent_wickets.popleft()
        boundary = event["legal"] and br in (4, 6) and not wicket
        dot = event["legal"] and tr == 0 and not wicket
        dots = dots + 1 if dot else 0
        drop = event.get("dropped_catch") is True
        if drop and event.get("dropped_on") == before_bat:
            dropped[rid] = before_bat
        # The recorded outcome is the base line; details such as shot direction
        # or bowling length cannot be inferred from runs alone.
        if wicket:
            who = _name(event.get("dismissed_batter"), batter)
            base = f"Wicket! {who} is out."
            if tr:
                base += f" {tr} run(s) also recorded."
        elif drop:
            base = f"Dropped catch! {batter} survives."
            if tr:
                base += f" {tr} run(s) added."
        elif not event["legal"]:
            base = f"Illegal delivery: {tr} run(s) added; no legal ball used."
        elif boundary:
            base = f"{'FOUR' if br == 4 else 'SIX'}! {batter} adds {br}."
            if tr != br:
                base += f" {tr} total runs."
        elif tr == 0:
            base = f"Dot ball from {bowler}."
        else:
            base = f"{tr} run{'s' if tr != 1 else ''} added."
        topic, note = "routine", ""
        crossed = next((n for n in (200, 150, 100, 50) if before_bat < n <= bat[rid]), None)
        if wicket and event["bowler_wicket"] and bowl_wickets[bid] == 5:
            topic, note = "five_for", f"{bowler} has five wickets."
        elif wicket and len(recent_wickets) >= 3:
            topic, note = "collapse", f"{len(recent_wickets)} wickets in the last 12 legal-ball positions."
        elif wicket and key is not None and before_stand >= 30:
            topic, note = "stand_broken", f"The {before_stand + tr}-run recorded stand ends."
        elif crossed is not None:
            topic, note = "milestone", f"{batter} passes {crossed}, now on {bat[rid]}."
            if rid in dropped and dropped[rid] < crossed:
                note += f" {bat[rid] - dropped[rid]} runs added since the recorded drop on {dropped[rid]}."
        elif drop:
            topic, note = "drop", ""
            if event.get("dropped_on") == before_bat:
                note = f"The chance came with {batter} on {before_bat}."
        elif key is not None and before_stand < 50 <= stand_runs:
            topic, note = "partnership", f"The recorded partnership reaches {stand_runs}."
        elif boundary and previous_wicket:
            topic, note = "response", "A boundary immediately after the wicket."
        elif boundary and previous_boundary:
            topic, note = "boundary_streak", "Back-to-back boundaries."
        elif dot and dots == 3:
            topic, note = "dot_pressure", "Three consecutive dot balls."
        # Current equation is factual only at the latest observed checkpoint.
        # Do not announce a winner before the official result is committed.
        if (index == len(rows) - 1 and innings == 2 and _number(target) and target > 0
                and _number(quota) and legal <= quota and lost < 10):
            need, left = max(0, target - total), quota - legal
            if need == 0:
                topic, note = "target_reached", "The recorded target has been reached."
            elif 0 < left <= 12:
                equation = f"{need} needed from {left} legal ball{'s' if left != 1 else ''}."
                if not note or topic in ("response", "boundary_streak", "dot_pressure"):
                    topic, note = "chase", equation
                else:
                    note += " " + equation
        # Names and outcome are authoritative, never generated by the model.
        from services.player_name_display import compact_player_name
        if wicket:
            marker, outcome = ("W" + (f" + {tr}" if tr else "")), "wicket"
            if not event["legal"]:
                kind = event.get("extra_type")
                marker += " " + ("WD" if kind == "wide" else "NB" if kind == "noball" else "EXTRA")
        elif not event["legal"]:
            kind = event.get("extra_type")
            marker = f"{tr} {'WD' if kind == 'wide' else 'NB' if kind == 'noball' else 'EXTRA'}"
            outcome = "extra"
        elif drop:
            marker, outcome = f"{tr} · DROPPED", "drop"
        else:
            marker = str(tr)
            outcome = "six" if boundary and br == 6 else "four" if boundary else "dot" if dot else "runs"
        if drop and outcome == "extra":
            marker += " · DROPPED"
        heading = f"{compact_player_name(bowler)} to {compact_player_name(batter)} — {marker}"
        evidence = hashlib.sha256(json.dumps([event, total, lost, legal], sort_keys=True,
                                             separators=(",", ":"), default=str).encode()).hexdigest()
        broadcast = (bat[rid], bat_faced[rid], bowl_wickets[bid], bowl_conceded[bid],
                     bowl_legal[bid], stand_runs if key is not None else None,
                     sum(x[1] for x in recent_events), sum(x[2] for x in recent_events),
                     min(12, legal), dots, over_total, over_dots, over_legal,
                     before_total, before_legal, *pair_fig)
        recent_lines.append(Line(event["seq"], innings, legal, total, lost, topic,
                                 base + (" " + note if note else ""), heading, over_number,
                                 outcome, evidence, broadcast=broadcast))
        if wicket:
            stand_key, stand_runs = None, 0
        previous_boundary, previous_wicket = boundary, wicket
    if (total, lost, legal) != (runs, wickets, legal_balls):
        return ()
    return tuple(recent_lines)
