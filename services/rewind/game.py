"""The ten chapters. Only JSON snapshots go into the cricket engines."""
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import random

from engine.approach_modifiers import BATTING_KEYS, BOWLING_KEYS
from services import bot_captain, cipl_match as cm, hitfest_engine as hf
from services.hitfest_players import BAT_CATEGORIES, BOWL_CATEGORIES, MIN_OVR

# Categories eligible for both roles (All-rounder). They are the only flexible
# supply, so reserve them for whichever role runs short of specialists instead
# of consuming them on the first pick.
FLEX_CATEGORIES = frozenset(BAT_CATEGORIES) & frozenset(BOWL_CATEGORIES)

IST = timezone(timedelta(hours=5, minutes=30))
START = datetime(2026, 12, 22, tzinfo=IST)
END = datetime(2027, 1, 1, tzinfo=IST)
SHARED = (2, 7, 9)
DUELS = (4, 5, 7, 8)
AI = {"tg": 0, "name": "CMU AI"}


class RuleError(ValueError):
    """A safe, player-facing refusal."""


@dataclass(frozen=True)
class Chapter:
    name: str
    medal: str
    brief: str
    overs: int
    metric: str
    target: int | None = None
    wickets: int = 10
    ball_format: str = "T20"

    @property
    def balls(self):
        return self.overs * cm.FORMAT_SPECS[self.ball_format]["balls_per_unit"]


DAYS = {
    1: Chapter("The Beginning", "📸 The Beginning", "Set your best score in five overs. Leave a private message for later.", 5, "Runs"),
    2: Chapter("Six or Nothing", "⚡ Fearless", "HitFest. Pick each shot against the same bowler. Six legal balls or two wickets each.", 1, "Sixes", wickets=2),
    3: Chapter("The Great Escape", "🩹 Survivor", "Make 42 from 18 balls with three wickets left.", 3, "Balls spared", 42, 3),
    4: Chapter("Secret Santa", "🎅 Christmas Special", "A mystery star opens for you. Set a score and defend it in five overs.", 5, "Star runs"),
    5: Chapter("Boxing Day Battle", "🥊 Fighter", "Two innings of three overs per side. Win on aggregate.", 3, "Aggregate"),
    6: Chapter("One Last Wicket", "❤️ Never Give Up", "Make 20 from two five-ball sets. Pick each delivery. One wicket ends it.", 2, "Balls spared", 20, 1, "The100"),
    7: Chapter("Old Rivals", "⚔️ Rivalry", "Challenge your most frequent 2026 opponent to three overs per side.", 3, "Runs"),
    8: Chapter("The Underdogs", "🤝 Believer", "Five overs per side. Every player in your XI is rated 83 or below.", 5, "Fours"),
    9: Chapter("Brothers in Arms", "🫂 Brotherhood", "Chase 42 together. You captain the first two overs, your partner finishes the last two.", 4, "Balls spared", 42),
    10: Chapter("One Last Chase", "🕛 One Last Dance", "Beat your opening score on the same pitch with the same XI and bowling attack.", 5, "Chased target"),
}


def unlocked(now):
    if now.tzinfo is None:
        raise ValueError("Rewind requires an aware timestamp")
    return max(0, min(10, (now.astimezone(IST).date() - START.date()).days + 1))


def check_day(day, now):
    if day not in DAYS:
        raise RuleError("Choose a chapter from 1 to 10.")
    if now >= END:
        raise RuleError("Rewind has closed. Your memories are still in /rewind.")
    if day > unlocked(now):
        raise RuleError(f"Day {day} opens on {21 + day} December at midnight IST.")


def draw(day, cards, seed):
    """Draw distinct identities. Never alter any roster or lend a career card."""
    rng = random.Random(seed)
    pool = list(cards)
    rng.shuffle(pool)

    # Prefer strong event XIs, with the wider pool available on small databases.
    pool.sort(key=lambda c: c["rating"] < (75 if day == 8 else 80))
    seen, names = set(), set()

    def team(cap=100, star=False):
        def take(n, categories, minimum=0, *, optional=False):
            picks = []
            # Consume role specialists before the flexible All-rounders, so the
            # remaining roles keep enough eligible identities. This covers both
            # orders: Day 2 bats before it bowls, a regular chapter bowls before
            # it bats, and either can be the role that is short of specialists.
            for flexible in (False, True):
                for card in pool:
                    name = card["name"].strip().casefold()
                    if ((card["category"] in FLEX_CATEGORIES) == flexible
                            and card["base_id"] not in seen and name not in names
                            and card["category"] in categories
                            and minimum <= card["rating"] <= cap):
                        seen.add(card["base_id"])
                        names.add(name)
                        picks.append(card)
                        if len(picks) == n:
                            return picks
            if optional:
                return picks
            raise RuleError("Too few eligible CMU players for this chapter. No attempt used.")

        if day == 2:
            return take(3, BAT_CATEGORIES, MIN_OVR) + take(1, BOWL_CATEGORIES, MIN_OVR)
        opening = take(1, BAT_CATEGORIES, 95) if star else []
        attack = take(5, BOWL_CATEGORIES)
        keeper = [] if opening and opening[0]["category"] == "Wicket Keeper" else take(
            1, ("Wicket Keeper",), optional=True)
        batters = keeper + take(6 - len(opening) - len(keeper), BAT_CATEGORIES)
        return opening + sorted(batters, key=lambda p: -(p["bat_rating"] or p["rating"])) + attack

    if day == 2:
        return [team()]
    return [team(83 if day == 8 else 100, day == 4), team()]


def new_game(day, players, teams, now, past=None):
    """Pin conditions at admission, including all five bowling plans for Day 10."""
    if day == 10 and not past:
        raise RuleError("Complete Day 1 first to unlock your final chase.")
    g = dict(day=day, players=players, pitch="Hard", teams=teams, innings=[],
             plans=["balanced", "mixed", "aggressive", "defensive", "variation"],
             finished=False, last="", target=DAYS[day].target)
    if day == 10:
        g.update(teams=past["teams"], pitch=past["pitch"], plans=past["plans"],
                 ghost=past["innings"][0]["overs"], target=past["innings"][0]["runs"] + 1)
    if day == 2:
        trio = teams[0][:3]
        contestants = []
        for p in players:
            entry = hf.participant(p["tg"], None, p["name"], joined_at=now)
            entry.update(trio=trio, order=[0, 1, 2], superstar=trio[0])
            contestants.append(entry)
        h = dict(engine="v4", frozen=True, overs=1, mode="classic", pitch=g["pitch"],
                 players=contestants, bowlers=[teams[0][3]])
        hf.start(h, now)
        g["hit"] = h
    else:
        _open_innings(g)
    return g


def aggregate(g, side):
    return sum(i["runs"] for i in g["innings"] if i["side"] == side)


def _open_innings(g):
    day = g["day"]
    number = len(g["innings"])
    side = number % 2
    target = g["target"]
    # Only the last innings of a duel has a target. A lead can end Day 5
    # after three innings if the side due to bat has already won.
    if day in DUELS and number == (3 if day == 5 else 1):
        target = aggregate(g, 0) - aggregate(g, 1) + 1
        if target <= 0:
            g["finished"] = True
            return
    teams = g["teams"]
    s = cm.build_cipl_state(
        0, DAYS[day].overs, side, 1 - side, 0, 0,
        deepcopy(teams[side]), deepcopy(teams[1 - side]), "Rewind XI", "Rivals XI",
        0, pitch_type=g["pitch"], ball_format=DAYS[day].ball_format)
    s.update(target=target, innings=2 if target else 1, inn1_runs=(target or 1) - 1,
             wicket_limit=DAYS[day].wickets, innings_variance=1.0,
             is_bot_match=not g["players"][1]["tg"], bot_user_id=1)
    g["live"] = s
    _prepare(g)


def _prepare(g):
    s = g["live"]
    # The five specialist bowlers are already pinned in over order.
    idx = s["current_over"] - 1
    s["current_bowler"] = s["bowl_xi"][6 + idx]
    if g["day"] not in DUELS:
        s["bowling_approach"] = g["plans"][idx]
    elif s["bat_team_id"] == 0 and not g["players"][1]["tg"]:
        s["bowling_approach"] = bot_captain.pick_bowling_approach(s)


def turn(g):
    """Return the index of the controller and what they must choose."""
    if g["finished"]:
        raise RuleError("This chapter is complete.")
    if g["day"] == 2:
        return g["hit"]["index"], "shot"
    s = g["live"]
    if g["day"] == 9:
        return int(cm.balls_bowled(s) >= 12), "bat"
    if not s["bowling_approach"]:
        return s["bowl_team_id"], "bowl"
    return s["bat_team_id"], "bat"


def _hit(g, pick):
    h = g["hit"]
    if pick is None:
        hf.auto_delivery(h, source="auto")
    else:
        if pick not in hf.SHOTS:
            raise RuleError("Pick a valid HitFest shot.")
        hf.simulate(h, pick)
    if not hf.over_done(h):
        return
    side = h["index"]
    more = hf.finish_turn(h)
    p = h["players"][side]
    g["innings"].append(dict(side=side, runs=p["runs"], wickets=p["wickets"],
                             balls=p["balls"], fours=p["fours"], sixes=p["sixes"],
                             bat=p["rounds"][0]["bat"], overs=[[p["runs"], p["wickets"]]]))
    g["last"] = h["last_turn"]["timeline"]
    g["finished"] = not more


def over_scores(s):
    """Cumulative score after each completed over, including a partial finish."""
    runs = wickets = 0
    scores = []
    for r, w in zip(s["over_runs"], s["over_wkts"]):
        runs += r
        wickets += w
        scores.append([runs, wickets])
    return scores


def _bat(g, pick):
    s = g["live"]
    day = g["day"]
    s["batting_approach"] = pick
    summary = cm.simulate_over(s, pause_after_delivery=day == 6)
    balls = cm.balls_bowled(s)
    g["last"] = " · ".join(map(str, summary["over_timeline"]))
    if not cm.is_innings_over(s):
        if not summary.get("delivery_paused"):
            bot_captain.observe_over(s, summary)
            _prepare(g)
        return
    bat = [dict(name=p["name"], **s["bat_stats"][str(p["roster_id"])])
           for p in s["batting_order"]]
    overs = over_scores(s)
    g["innings"].append(dict(
        side=s["bat_team_id"], runs=s["total_runs"], wickets=s["total_wickets"],
        balls=balls, fours=sum(b["fours"] for b in bat), sixes=sum(b["sixes"] for b in bat),
        bat=bat, overs=overs, target=s["target"]))
    del g["live"]
    if day in DUELS and len(g["innings"]) < (4 if day == 5 else 2):
        _open_innings(g)
    else:
        g["finished"] = True


def _move(g, pick):
    _, role = turn(g)
    if role == "shot":
        _hit(g, pick)
        return
    s = g["live"]
    if role == "bowl":
        if pick is not None and pick not in BOWLING_KEYS:
            raise RuleError("Pick a valid bowling plan.")
        s["bowling_approach"] = pick or bot_captain.pick_bowling_approach(s)
    else:
        if pick is not None and pick not in BATTING_KEYS:
            raise RuleError("Pick a valid batting approach.")
        _bat(g, pick or bot_captain.pick_batting_approach(s))


def play(g, pick):
    """One human choice, then only the AI side's own decisions."""
    _move(g, pick)
    while not g["finished"] and not g["players"][turn(g)[0]]["tg"]:
        _move(g, None)


def reveal(g):
    return g["day"] == 10 and (g["finished"] or cm.balls_bowled(g["live"]) >= 24)


def result(g, index):
    """One saved line per human. The partners share one chase and one light."""
    day = g["day"]
    side = 0 if day == 9 else index
    innings = [i for i in g["innings"] if i["side"] == side]
    runs = aggregate(g, side)
    opponent = aggregate(g, 1 - side)
    last = g["innings"][-1]
    if day == 1:
        outcome = "Set"
    elif g["target"]:
        outcome = "Won" if runs >= g["target"] else "Lost"
    else:
        outcome = "Won" if runs > opponent else "Tied" if runs == opponent else "Lost"
    won = outcome == "Won"
    totals = {k: sum(i[k] for i in innings) for k in ("balls", "fours", "sixes", "wickets")}
    spared = DAYS[day].balls - last["balls"]
    last_ball = (won and not spared and last.get("target") is not None
                 and last["runs"] >= last["target"] and last["side"] == side)
    metric = {2: totals["sixes"], 4: innings[0]["bat"][0]["runs"],
              8: totals["fours"]}.get(day, runs)
    if g["target"]:
        metric = (g["target"] if day == 10 else spared) if won else None
    return dict(**totals, runs=runs, outcome=outcome, last_ball=last_ball, metric=metric)
