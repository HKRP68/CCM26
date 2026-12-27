"""Saved scorecards without their ball-by-ball rows, each opened only once.

A saved match is more than 100 KB of JSON, nearly all of it deliveries. A
season's or a player's figures need the 22 lines on top and what the deliveries
add up to, and one question can ask for the same match many times. So the short
form is worked out the first time and kept, packed, until newer ones push it
out. Every caller gets its own copy to change as it likes.

A match is known by its text: a corrected scorecard is simply another text.
"""
from collections import OrderedDict
import json
import marshal
import sys
import threading

MOST = 2000           # matches, about 10 KB each; fewer than a league has, and every round over them misses
MOST_ARCHIVES = 16    # whole deleted seasons
AT_ONCE = 25          # whole texts held together while going through a season
_lock = threading.Lock()
_cards, _archives, _fielding = OrderedDict(), OrderedDict(), OrderedDict()


def shared(value):
    """The same value, its words held once for all matches.

    Every match read from JSON brings its own copy of "bat_runs", of the team
    names and so on. Across a league that is most of what its matches take up.
    """
    kind = type(value)
    if kind is str:
        return sys.intern(value) if len(value) < 60 else value
    if kind is dict:
        return {shared(k): shared(v) for k, v in value.items()}
    if kind is list:
        return [shared(v) for v in value]
    return value


def _kept(store, most, raw, build, about=None):
    key = (len(raw), hash(raw), about)
    with _lock:
        packed = store.get(key)
        if packed is not None:
            store.move_to_end(key)
    if packed is None:
        packed = marshal.dumps(shared(build(raw)))
        with _lock:
            store[key] = packed
            while len(store) > most:
                store.popitem(last=False)
    return marshal.loads(packed)


def clear():
    with _lock:
        _cards.clear()
        _archives.clear()
        _fielding.clear()


def texts(session, matches):
    """Each match's saved text, in order, only a few of them in memory at a time.

    For ``TournamentMatch`` rows read with ``scorecard_json`` deferred: a season's
    texts are 45 MB and more. A text the session already holds is used as it is,
    with any change to it that isn't saved yet.
    """
    from sqlalchemy import inspect
    from models import TournamentMatch as M
    matches = list(matches)
    for start in range(0, len(matches), AT_ONCE):
        group = matches[start:start + AT_ONCE]
        absent = [m.id for m in group if "scorecard_json" in inspect(m).unloaded]
        found = dict(session.query(M.id, M.scorecard_json).filter(M.id.in_(absent)).all()) if absent else {}
        for m in group:
            yield found.pop(m.id, None) if "scorecard_json" in inspect(m).unloaded else m.scorecard_json


def _detail(lines):
    return next((line["record_detail"] for line in lines if line.get("record_detail")), None)


def _short(lines):
    """The lines without deliveries, with the hat-tricks those deliveries prove."""
    from services import tournament_service as TS
    try:
        spells = (TS._hattricks_from_deliveries(lines)
                  if any(line.get("bowled") and line.get("hattricks") is None for line in lines) else {})
    except (AttributeError, TypeError, ValueError):
        spells = {}
    out = []
    for line in lines:
        short = {k: v for k, v in line.items() if k not in ("record_detail", "player_duels")}
        if line.get("bowled") and line.get("hattricks") is None:
            try:
                known = TS._line_hattricks(line, spells)
            except (TypeError, ValueError):
                known = None
            if known is not None:
                short["hattricks"] = known
        out.append(short)
    return out


def _without_deliveries(analytics):
    return {k: v for k, v in (analytics or {}).items() if k != "deliveries"}


def _card(raw):
    from services.record_telemetry import analyse
    value = json.loads(raw)
    if not isinstance(value, list):
        return None
    lines = [line for line in value if isinstance(line, dict)]
    detail = _detail(lines)
    balls = detail.get("deliveries") if isinstance(detail, dict) else None
    first = {ball.get("team") for ball in (balls if isinstance(balls, list) else ())
             if isinstance(ball, dict) and ball.get("innings") == 1 and isinstance(ball.get("team"), (str, type(None)))}
    try:
        analytics = _without_deliveries(analyse(detail, lines=lines))
    except (AttributeError, KeyError, TypeError, ValueError):
        analytics = None  # damaged deliveries; the lines are still good
    return dict(lines=_short(lines), analytics=analytics, batted_first=list(first))


def card(raw):
    """``{"lines", "analytics", "batted_first"}``, or ``None`` when it isn't a list.

    ``batted_first`` holds the team names on first-innings deliveries. Text that
    is not JSON raises ``ValueError``, as reading it directly does.
    """
    return _kept(_cards, MOST, raw, _card)


def _games(raw):
    value = json.loads(raw)
    out = []
    for game in value if isinstance(value, list) else ():
        if isinstance(game, dict):
            lines = [line for line in game.get("lines") or () if isinstance(line, dict)]
            out.append({**game, "lines": _short(lines), "analytics": _without_deliveries(game.get("analytics"))})
    return out


def archive(raw):
    """The matches of a deleted season's archive, in the same short form."""
    return _kept(_archives, MOST_ARCHIVES, raw, _games)


def fielding(raw, context):
    """Every player's catches, drops and lives in one match, worked out once."""
    def build(text):
        from services import statstour_fielding
        return statstour_fielding.project([line for line in json.loads(text) if isinstance(line, dict)], context=context)
    return _kept(_fielding, MOST, raw, build, repr(sorted(context.items())))
