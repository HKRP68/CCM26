"""Badges: things worth telling people about. They pay nothing.

``progress["badges"]`` is ``{id: IST date}``. Every badge is looked at when a match is
closed, so one that depends on the whole tour is never missed for long.
"""
from dataclasses import dataclass

from services.world_tour import heritage, moments, rewards as W, teams as T


@dataclass(frozen=True)
class Badge:
    id: str
    mark: str                   # what the medal in the cabinet says
    icon: str
    name: str
    how: str


BADGES = (
    Badge("first", "1", "🏏", "Off the mark", "Win your first tour match"),
    Badge("formats", "x3", "🧳", "At home anywhere", "Win a match in all three formats"),
    Badge("perfect", "3★", "🌟", "Three at once", "Win all three stars in one match"),
    Badge("stars50", "50★", "⭐", "Stargazer", "Win 50 stars"),
    Badge("stars75", "75★", "🌌", "Every star there is", "Win all 75 stars"),
    Badge("all25", "25", "🌏", "Beat all 25", "Beat every side of the three tours"),
    Badge("defence", "D1", "🛡", "Still the champion", "Defend a title"),
    Badge("tons", "100", "💯", "A hundred everywhere", "Make a hundred in each format"),
    Badge("daddy", "150", "🐘", "Big hundred", "One batter makes 150 in an innings"),
    Badge("five", "5W", "🔥", "Five-for", "One bowler takes 5 wickets in a T20 or an ODI"),
    Badge("ten", "10W", "🎳", "Ten in the match", "One bowler takes 10 wickets in a Test"),
    Badge("sixes", "6s", "🚀", "Lost balls", "Hit 15 sixes in a T20"),
    Badge("innings", "INN", "🧱", "Won by an innings", "Win a Test by an innings"),
    Badge("close", "1", "🧊", "Ice cold", "Win by one run or one wicket, or in a Super Over"),
    Badge("nowhere", "10%", "🎢", "From nowhere", "Win when your chance was 10% or less"),
    Badge("week", "7d", "📅", "Every day", "Finish the daily chase 7 days in a row"),
    Badge("month", "30d", "🗓", "Never missed one", "Finish the daily chase 30 days in a row"),
    Badge("boss", "BOSS", "👹", "Giant killer", "Beat a boss of the week"),
    Badge("bosses", "x5", "💀", "Boss of bosses", "Beat the boss in five different weeks"),
    Badge("history", "ALL", "🎬", "History rewritten", "Win every great moment"),
    Badge("rival", "5-0", "⚔️", "Good friend, bad rival", "Win five challenges"),
    Badge("upset", "WIN", "🗡", "The upset", "Beat another captain's champion XI"),
    Badge("upsets", "x5", "🏹", "Champion hunter", "Beat five different champion XIs"),
    Badge("wall", "10-0", "🏰", "The fortress", "Your champion XI is unbeaten ten times in a row"),
    Badge("chapter", "S1", "📖", "Chapter one", "Beat the CMU champions of Season 1"),
    Badge("cmu", "CMU", "🏛", "Keeper of the cup", "Beat the CMU champions of Seasons 1 to 6"),
    Badge("archive", "18★", "🗝", "The whole archive", "Win 18 stars on the Heritage Tour"),
)
BY_ID = {b.id: b for b in BADGES}


def earned(p, g, seen, duels_won, unbeaten=0):
    """The ids whose condition is met now, after the match was written into ``p``."""
    won, tour, fmt = g["result"]["outcome"] == "won", g["kind"] == "tour", g["fmt"]
    own = g["kind"] in ("tour", "boss", "throne", "heritage")         # with your own XI, a match of its own
    book, best = p["book"], (p.get("streak") or {}).get("best", 0)
    champions = len((p.get("champions") or {}).get("ids", ()))
    return {k for k, yes in {
        "first": any(b["won"] for b in book.values()),
        "formats": all(book.get(f, {}).get("won") for f in T.FORMATS),
        "perfect": tour and won and all(g.get("stars_won") or [False]),
        "stars50": W.star_count(p) >= 50,
        "stars75": W.star_count(p) >= 3 * len(T.STAGES),
        "all25": all(W.beaten(p, f) >= len(T.ladder(f)) for f in T.FORMATS),
        "defence": any(W.beaten(p, f, n) >= len(T.ladder(f))
                       for f in T.FORMATS for n in range(1, T.MAX_LEVEL + 1)),
        "tons": all(book.get(f, {}).get("hundreds") for f in T.FORMATS),
        "daddy": own and seen["top_runs"] >= 150,
        "five": own and fmt != "test" and seen["top_wickets"] >= 5,
        "ten": tour and fmt == "test" and seen["top_wickets"] >= 10,
        "sixes": tour and fmt == "t20" and seen["sixes"] >= 15,
        "innings": tour and won and seen["by_innings"],
        "close": won and (bool(g.get("super")) or 1 in (seen["by_runs"], seen["by_wickets"])),
        "nowhere": own and won and g.get("low", 100) <= 10,
        "week": best >= 7, "month": best >= 30,
        "boss": p.get("bosses", 0) >= 1, "bosses": p.get("bosses", 0) >= 5,
        "history": all((p.get("moments") or {}).get(m.id) for m in moments.MOMENTS),
        "rival": duels_won >= 5, "upset": champions >= 1, "upsets": champions >= 5,
        "wall": unbeaten >= 10,
        "chapter": heritage.beaten(p) >= 1, "cmu": heritage.beaten(p) >= 6,
        "archive": heritage.star_count(p) >= 18}.items() if yes}


def give(p, ids, today):
    """Write the new ones down, and return them in the order of the list."""
    have = p.setdefault("badges", {})
    new = [b.id for b in BADGES if b.id in ids and b.id not in have]
    have.update(dict.fromkeys(new, today))
    return new
