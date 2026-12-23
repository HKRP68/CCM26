"""Standalone match simulator: T20, ODI and The Hundred on the Conditions Engine.

    from engine.sim.match import MatchSetup, simulate_match
    result = simulate_match(MatchSetup(fmt="ODI", team1=..., team2=..., seed=7))

Same setup + same seed → the same match, ball for ball. Everything the match
does is driven by ``config/sim_engine.json``; this module is only the loop:
toss, innings, overs, rain. A Test is a different game and has its own engine,
``services.fiveday_match``: ``simulate_match`` hands it over.
"""

from dataclasses import dataclass, replace
from typing import List, Optional

from engine import pitch_registry, death_rotation
from engine.batter_confidence import maiden_pressure_hook
from engine.realism import odi, odi_v2
from engine.sim import (ball_aging, commentary, drama, factors, outcome,
                        rain_dls, situation, stadium as stadium_mod, weather as weather_mod)
from engine.sim.config import get_config
from engine.sim import odi as odi_adapter
from engine.sim.models import Conditions, MatchTime, Stadium, Weather
from engine.sim.player_adapter import to_batter, to_bowler
from engine.sim.rng import SimRng
from engine.sim.time_of_day import dew_intensity


@dataclass
class Team:
    name: str
    players: List[dict]          # engine player dicts, in batting order
    short: str = ""


@dataclass
class MatchSetup:
    fmt: str = "T20"                        # T20 | ODI | Test
    team1: Optional[Team] = None
    team2: Optional[Team] = None
    pitch: Optional[str] = None             # None → the neutral Even pitch
    stadium: Optional[Stadium] = None
    weather: Optional[Weather] = None       # None → from the stadium's climate
    time: Optional[MatchTime] = None        # None → format default
    grass: Optional[str] = None
    seed: Optional[object] = None
    overs: Optional[int] = None             # override the format's overs (a Test: overs a day)
    commentary: bool = True
    odi_settings: Optional[dict] = None


# ── per-innings bookkeeping ─────────────────────────────────────────────

class _Innings:
    def __init__(self, number, bat_team, bowl_team, cfg, *, odi_v2=False):
        self.number = number
        self.bat_team = bat_team
        self.bowl_team = bowl_team
        self.batters = [to_batter(p, cfg) for p in bat_team.players]
        self.bowlers = [to_bowler(p, cfg) for p in bowl_team.players]
        if odi_v2:
            self.raw_bat = {b.id: p for b, p in zip(self.batters, bat_team.players)}
            self.odi_history = []
            self.odi_wickets = []
            self.odi_stand_balls = self.odi_dots = self.odi_bat_repeat = self.odi_bowl_repeat = 0
            self.odi_bat = self.odi_bowl = None
            self.odi_fielding = sum(float(p.get("field_rating") or p.get("fielding_rating") or 65)
                                    for p in bowl_team.players) / max(1, len(bowl_team.players))
        self.raw_bowl = {b.id: p for b, p in zip(self.bowlers, bowl_team.players)}
        self.runs = self.wkts = self.legal_balls = self.extras = 0
        self.striker, self.non_striker, self.next_in = 0, 1, 2
        self.bat = {b.id: {"name": b.name, "runs": 0, "balls": 0, "fours": 0, "sixes": 0,
                           "out": None, "position": i + 1}
                    for i, b in enumerate(self.batters)}
        self.bowl = {b.id: {"name": b.name, "balls": 0, "runs": 0, "wkts": 0, "maidens": 0,
                            "dots": 0, "kind": b.kind} for b in self.bowlers}
        self.stamina = {b.id: b.stamina for b in self.bowlers}
        self.fow = []
        self.over_runs = []
        self.over_wkts = []
        self.lines = []
        self.wagon = {}
        self.partnership = 0
        self.partnerships = []
        self.last_event = None
        self.free_hit = False
        self.declared = False
        self.all_out = False
        self.target = None
        self.max_overs = None
        self.prev_bowler = None

    @property
    def overs_str(self):
        return f"{self.legal_balls // 6}.{self.legal_balls % 6}"

    def summary(self):
        return {
            "number": self.number, "team": self.bat_team.name,
            "bowling_team": self.bowl_team.name,
            "runs": self.runs, "wickets": self.wkts, "overs": self.overs_str,
            "legal_balls": self.legal_balls, "extras": self.extras,
            "declared": self.declared, "all_out": self.all_out,
            "target": self.target, "max_overs": self.max_overs,
            "batting": list(self.bat.values()), "bowling": [
                dict(v, overs=f"{v['balls'] // 6}.{v['balls'] % 6}")
                for v in self.bowl.values() if v["balls"]],
            "fow": self.fow, "over_runs": self.over_runs, "over_wkts": self.over_wkts,
            "partnerships": self.partnerships, "wagon": self.wagon,
            "commentary": self.lines,
        }


_ZONES = ("fine leg", "square leg", "midwicket", "long on", "long off",
          "cover", "point", "third man")


class _Match:
    def __init__(self, setup, cfg):
        self.cfg = cfg
        self.setup = setup
        self.fmt = setup.fmt if setup.fmt in ("T20", "ODI", "The100") else "T20"
        seed = setup.seed if setup.seed is not None else cfg["meta"].get("seed")
        self.rng = SimRng(seed)
        self.seed = self.rng.seed
        self.odi_settings = setup.odi_settings if self.fmt == "ODI" else None
        self.stadium = setup.stadium or stadium_mod.neutral(cfg)
        self.pitch = pitch_registry.normalise(setup.pitch)
        wrng = self.rng.derive("weather-init")
        self.weather = setup.weather or weather_mod.from_climate(dict(self.stadium.climate), wrng)
        fcfg = cfg["formats"][self.fmt]
        self.overs = int(setup.overs or fcfg.get("overs", 0) or 0)
        self.time = setup.time or self._default_time()
        self.grass = setup.grass
        self.innings: List[_Innings] = []
        self.effects = []            # (innings, over, Effect) — relevance-filtered
        self.events = []             # turning-point candidates
        self.drama_events = []
        self.rain_events = []
        self.rained = False
        self.rain_count = 0
        self.dls_target = None

    # ── clock ───────────────────────────────────────────────────────────
    def _default_time(self):
        rng = self.rng.derive("time")
        session = rng.choice(["Afternoon", "Evening", "Night"] if self.fmt != "ODI"
                             else ["Morning", "Afternoon", "Afternoon"])
        start = self.cfg["timeOfDay"]["sessionStartHour"][session]
        return MatchTime(session=session, is_day_night=session in ("Evening", "Night") or
                         (self.fmt == "ODI" and session == "Afternoon"),
                         ball_color="White", start_hour=start)

    def hour_at(self, inn_number, balls):
        t = self.cfg["timeOfDay"]
        mpo = t["minutesPerOver"][self.fmt]
        start = self.time.start_hour
        if inn_number == 2:
            # The chase starts when the first innings actually ended, not when
            # its full quota would have — an early all-out brings the dew in later.
            inn1_overs = self.innings[0].legal_balls / 6.0 if self.innings else self.overs
            start += (inn1_overs * mpo + t["inningsBreakMinutes"][self.fmt]) / 60.0
        return start + (balls / 6.0) * mpo / 60.0

    # ── conditions ──────────────────────────────────────────────────────
    def conditions(self, inn, over_idx, end):
        wear = (self.cfg["pitchDecay"]["limitedOversInnings2Crack"]
                if inn.number == 2 else 0.0)
        if weather_mod.is_hot(self.weather, self.cfg):
            wear *= self.cfg["weather"]["heat"]["crackRate"]
        return Conditions(
            pitch=self.pitch, weather=self.weather, time=self.time, stadium=self.stadium,
            fmt=self.fmt, hour=self.hour_at(inn.number, inn.legal_balls),
            innings=inn.number, over=over_idx, grass=self.grass, wear=wear,
            bowling_end=end, rained=self.rained)

    # ── bowling selection ───────────────────────────────────────────────
    def _quota_left(self, inn, b):
        return self._bowler_quota() - inn.bowl[b.id]["balls"] // 6

    def _bowler_quota(self):
        """The per-bowler over cap, scaled when the innings is shortened.

        ``MatchSetup.overs`` can play a format at another length — ``/sim 35``
        is an ODI of 35 overs — and the quota has to move with it, or one
        bowler could take ten of thirty-five. The format's own ratio is kept
        (a fifth of the innings for both T20 and ODI) and rounded up, which is
        the standard rule and the one the interactive modes apply.
        """
        fcfg = self.cfg["formats"][self.fmt]
        quota = int(fcfg["maxBowlerOvers"])
        full = int(fcfg.get("overs") or 0)
        if full and self.overs and self.overs != full:
            quota = max(1, -(-quota * self.overs // full))
        return quota

    def _feasible(self, inn, choice, overs_left_after):
        if overs_left_after <= 0:
            return True
        half = (overs_left_after + 1) // 2
        cap = 0
        for b in inn.bowlers:
            q = self._quota_left(inn, b) - (1 if b.id == choice.id else 0)
            cap += min(max(0, q), overs_left_after // 2 if b.id == choice.id else half)
        return cap >= overs_left_after

    def pick_bowler(self, inn, over_idx, end, ball):
        cfg = self.cfg
        cond = self.conditions(inn, over_idx, end)
        overs_left_after = (inn.max_overs - over_idx - 1) if inn.max_overs else 0
        death = situation.is_death_over(self.fmt, over_idx, cfg, inn.max_overs)
        best, best_score = None, -1e9
        rng = self.rng.derive("pick", inn.number, over_idx)
        for b in inn.bowlers:
            if b.id == inn.prev_bowler or self._quota_left(inn, b) <= 0:
                continue
            if not self._feasible(inn, b, overs_left_after):
                continue
            fs = factors.compose(cond, ball, cfg, bowler=b)
            skill = (b.spin if b.is_spin else (b.pace + b.swing + b.seam) / 3.0)
            score = skill * outcome.bowler_help(b, fs, cfg) * (0.5 + b.accuracy / 200.0)
            score *= 0.6 + 0.4 * inn.stamina[b.id] / 100.0
            if death and b.is_death_specialist:
                score *= cfg["situation"]["death"]["specialist"]
            if not death and b.is_death_specialist and overs_left_after < 8:
                score *= 0.8   # keep him for the death
            score *= 1 + rng.uniform(-0.05, 0.05)
            if score > best_score:
                best, best_score = b, score
        if best is None:  # nobody legal: fall back to anyone with quota
            pool = [b for b in inn.bowlers if self._quota_left(inn, b) > 0] or inn.bowlers
            best = max(pool, key=lambda b: (b.id != inn.prev_bowler, self._quota_left(inn, b)))
        return best

    # ── the ball loop ───────────────────────────────────────────────────
    def play_over(self, inn, over_idx, ball_holder):
        cfg = self.cfg
        end = "A" if over_idx % 2 == 0 else "B"
        ball = ball_holder[end]
        if self.odi_settings:
            bowler, batting_plan, bowling_plan = odi_adapter.plans(self, inn, over_idx)
        else:
            bowler = self.pick_bowler(inn, over_idx, end, ball)
        inn.prev_bowler = bowler.id
        for b in inn.bowlers:
            if b.id != bowler.id:
                inn.stamina[b.id] = min(b.stamina, inn.stamina[b.id] + cfg["situation"]["fatigue"]["recoverPerOver"])

        brng = self.rng.derive("over", inn.number, over_idx)
        commentary_rng = brng.derive("commentary") if setup_comm(self) else None
        runs_needed = (inn.target - inn.runs) if inn.target else None
        balls_left = ((inn.max_overs * 6 - inn.legal_balls) if inn.max_overs else None)
        close = drama.is_close_chase(runs_needed, balls_left) if inn.target and balls_left else False
        event = None if self.odi_settings else drama.roll_over(brng.derive("drama"), cfg, bowler_is_spin=bowler.is_spin,
                                close_chase=close, is_chase=bool(inn.target))

        over_runs = over_wkts = legal = 0
        bowler_runs_this_over = 0
        sixes_forced = 2 if (event and event.kind == "hugeOver") else 0
        while legal < 6:
            if self._innings_done(inn):
                break
            batter = inn.batters[inn.striker]
            if self.odi_settings:
                res = odi_adapter.delivery(self, inn, bowler, batting_plan, bowling_plan, brng)
                fs = ev_text = None
            else:
                bstat = inn.bat[batter.id]
                cond = self.conditions(inn, over_idx, end)
                fs = factors.compose(cond, ball, cfg, bowler=bowler)
                runs_needed = (inn.target - inn.runs) if inn.target else None
                balls_left = ((inn.max_overs * 6 - inn.legal_balls) if inn.max_overs else None)
                sit = situation.evaluate(situation.Situation(
                    fmt=self.fmt, innings=inn.number, over=over_idx,
                    runs_needed=runs_needed, balls_left=balls_left, wickets_down=inn.wkts,
                    batter_balls=bstat["balls"], batting_position=bstat["position"],
                    last_event=inn.last_event, bowler_death_specialist=bowler.is_death_specialist,
                    is_chase=bool(inn.target), total_overs=inn.max_overs), cfg)
                fat = cfg["situation"]["fatigue"]
                fatigue_acc = fat["lowStaminaAccuracy"] if inn.stamina[bowler.id] < fat["lowStaminaBelow"] else 1.0
                mults = outcome.bucket_multipliers(batter, bowler, fs, cfg, sit, fatigue_acc, self.fmt)
                if inn.target and inn.max_overs:
                    bat_t, bowl_t = drama.close_finish_tilt(
                        cfg, runs_needed=runs_needed, balls_left=balls_left,
                        wickets_left=10 - inn.wkts, over=over_idx, total_overs=inn.max_overs)
                    for k in ("Four", "Six"):
                        mults[k] *= bat_t / bowl_t
                    mults["Wicket"] *= bowl_t / bat_t
                _, shot_q, _, _ = outcome.edges(batter, bowler, fs, sit, cfg, fatigue_acc, self.fmt)
                ball_no = legal + 1
                drop = cfg["drama"]["baseDropChance"] + fs.drop_add
                ev_text = None
                res = None
                if event and event.ball == ball_no:
                    res, ev_text = self._drama_ball(event, bowler, brng, free_hit=inn.free_hit)
                if res is None and sixes_forced and ball_no >= 4:
                    sixes_forced -= 1
                    res = outcome.BallResult("Six", runs=6)
                    if sixes_forced == 0:
                        ev_text = event.text
                if res is None:
                    rotation = maiden_pressure_hook(legal, bowler_runs_this_over)
                    res = outcome.resolve(cfg["outcome"]["base"][self._base_key()], mults, brng, cfg,
                                          bowler=bowler, fs=fs, shot_quality=shot_q, drop_chance=drop,
                                          free_hit=inn.free_hit, weight_hook=rotation,
                                          rotate_death_dots=death_rotation.active(
                                              over_idx, self.fmt, (inn.max_overs or 0) * 6))
                if ev_text:
                    self.drama_events.append({"innings": inn.number, "over": over_idx + 1,
                                              "kind": event.kind, "text": ev_text})
                    self.events.append({"innings": inn.number, "over": over_idx + 1,
                                        "score": 22, "text": ev_text})
                    event = None
                self._record_effects(inn, over_idx, fs, bowler)
            label = f"{inn.legal_balls // 6}.{inn.legal_balls % 6 + 1}"
            if commentary_rng:
                inn.lines.append(commentary.line(label, bowler.name, batter.name, res, commentary_rng,
                                                 fs=fs, bowler=bowler, event=ev_text, free_hit=inn.free_hit))
            r = self._apply_result(inn, batter, bowler, res, over_idx, brng)
            over_runs += r
            if res.legal:
                legal += 1
            if res.is_wicket:
                over_wkts += 1
            if self.odi_settings:
                bowler_runs_this_over += r - res.uncharged_extras
            elif res.extra_type not in ("Leg Bye", "Bye"):
                bowler_runs_this_over += r
        # end of over
        inn.over_runs.append(over_runs)
        inn.over_wkts.append(over_wkts)
        if self.odi_settings:
            inn.odi_history.append({"over": over_idx + 1, "innings": inn.number, "balls": legal,
                                    "bowler_rid": bowler.id, "bat": batting_plan, "bowl": bowling_plan})
            inn.odi_bat_repeat = inn.odi_bat_repeat + 1 if inn.odi_bat == batting_plan else 1
            inn.odi_bowl_repeat = inn.odi_bowl_repeat + 1 if inn.odi_bowl == bowling_plan else 1
            inn.odi_bat, inn.odi_bowl = batting_plan, bowling_plan
        bs = inn.bowl[bowler.id]
        if legal == 6 and bowler_runs_this_over == 0:
            bs["maidens"] += 1
        drain = cfg["situation"]["fatigue"]["staminaPerOver"][bowler.kind]
        if weather_mod.is_hot(self.weather, cfg):
            drain *= cfg["weather"]["heat"]["staminaDrain"]
        inn.stamina[bowler.id] = max(0.0, inn.stamina[bowler.id] - drain)
        inn.striker, inn.non_striker = inn.non_striker, inn.striker
        big = {"T20": 18, "The100": 16, "ODI": 15}[self.fmt]
        if over_runs >= big:
            self.events.append({"innings": inn.number, "over": over_idx + 1,
                                "score": over_runs * 1.5,
                                "text": f"{over_runs} came off over {over_idx + 1} ({bowler.name})"})
        if over_wkts >= 2:
            self.events.append({"innings": inn.number, "over": over_idx + 1,
                                "score": 25 * over_wkts,
                                "text": f"{bowler.name} struck {over_wkts} times in over {over_idx + 1}"})
        # the ball ages, the weather moves
        dew = dew_intensity(self.conditions(inn, over_idx, end), cfg)
        ball_holder[end] = ball_aging.advance(ball, self.pitch, cfg, 1.0, dew=dew)
        if not self._two_balls():
            ball_holder["A" if end == "B" else "B"] = ball_holder[end]
        self.weather = weather_mod.drift(self.weather, self.rng.derive("wx", inn.number, over_idx), cfg)
        return over_runs, over_wkts

    def _two_balls(self):
        return self.fmt == "ODI" and self.cfg["ballAging"]["newBall"]["odiTwoBalls"]

    def _base_key(self):
        return self.fmt if self.fmt in self.cfg["outcome"]["base"] else "T20"

    def _drama_ball(self, event, bowler, rng, *, free_hit=False):
        k = event.kind
        if free_hit and k in ("droppedCatch", "stumping", "drsOverturn"):
            return None, None
        if k == "droppedCatch":
            return outcome.BallResult("Dot", runs=1, dropped=True), event.text
        if k == "directHit":
            return outcome.BallResult("Wicket", wicket_type="Run Out"), event.text
        if k == "stumping" and bowler.is_spin:
            return outcome.BallResult("Wicket", wicket_type="Stumped"), event.text
        if k == "drsOverturn":
            if rng.chance(0.5):
                return outcome.BallResult("Wicket", wicket_type="LBW"), event.text + " — given out on review"
            return outcome.BallResult("Dot", runs=0), event.text + " — reprieve for the batter"
        if k == "crunchMisfield":
            return outcome.BallResult("Four", runs=4), event.text
        if k == "rainScare":
            return None, event.text
        return None, None

    def _record_effects(self, inn, over_idx, fs, bowler):
        pace_ch = {"swing", "seam", "pace", "pace_wkt", "bounce"}
        spin_ch = {"spin", "spin_wkt"}
        for e in fs.effects:
            if e.channel in pace_ch and bowler.is_spin:
                continue
            if e.channel in spin_ch and not bowler.is_spin:
                continue
            if e.key == "reverse_swing" and bowler.is_spin:
                continue
            self.effects.append(e)

    def _apply_result(self, inn, batter, bowler, res, over_idx, rng):
        bstat, wstat = inn.bat[batter.id], inn.bowl[bowler.id]
        total = res.total_runs
        inn.runs += total
        inn.partnership += total
        if res.extra_type:
            inn.extras += res.extra_runs
            if res.extra_type in ("Wide", "No Ball"):
                wstat["runs"] += total - res.uncharged_extras
            if res.runs:
                bstat["runs"] += res.runs
        else:
            bstat["runs"] += res.runs
            wstat["runs"] += res.runs
        if res.legal:
            inn.free_hit = False
            inn.legal_balls += 1
            wstat["balls"] += 1
            if res.extra_type != "Wide":
                bstat["balls"] += 1
            if total == 0 and not res.is_wicket:
                wstat["dots"] += 1
        elif res.extra_type == "No Ball":
            inn.free_hit = True
            bstat["balls"] += 1
        off_bat = res.extra_type in (None, "No Ball")   # byes/leg byes are not hits
        if res.runs == 4 and off_bat:
            bstat["fours"] += 1
            inn.last_event = "bat"
        elif res.runs == 6 and off_bat:
            bstat["sixes"] += 1
            inn.last_event = "bat"
        if res.runs and off_bat and not self.odi_settings:
            zone = rng.choice(_ZONES)
            inn.wagon[zone] = inn.wagon.get(zone, 0) + res.runs
        if res.dropped:
            self.events.append({"innings": inn.number, "over": over_idx + 1,
                                "score": 10 + bstat["runs"] * 0.3,
                                "text": f"{batter.name} dropped on {bstat['runs'] - res.runs}"})
        if res.is_wicket:
            inn.wkts += 1
            inn.last_event = "bowl"
            out_id = batter.id
            if res.wicket_type == "Run Out":
                non_striker_out = res.non_striker_out if self.odi_settings else rng.chance(0.35)
                if non_striker_out:
                    out_id = inn.batters[inn.non_striker].id
            ostat = inn.bat[out_id]
            if res.wicket_type not in ("Run Out", "Obstructing The Field", "Hit The Ball Twice", "Retired Out"):
                wstat["wkts"] += 1
                ostat["out"] = f"{res.wicket_type.lower()} b {bowler.name}" if res.wicket_type != "Bowled" else f"b {bowler.name}"
                if res.wicket_type == "LBW":
                    ostat["out"] = f"lbw b {bowler.name}"
                if res.wicket_type == "Caught":
                    fielders = [p.get("name") for p in inn.bowl_team.players if p.get("name")]
                    fielder = rng.choice(fielders) if fielders else "sub"
                    ostat["out"] = (f"c & b {bowler.name}" if fielder == bowler.name
                                    else f"c {fielder} b {bowler.name}")
                if res.wicket_type == "Stumped":
                    ostat["out"] = f"st b {bowler.name}"
            else:
                ostat["out"] = res.wicket_type.lower()
            inn.fow.append({"wicket": inn.wkts, "runs": inn.runs, "over": inn.overs_str,
                            "batter": ostat["name"], "bowler": bowler.name})
            inn.partnerships.append({"wicket": inn.wkts, "runs": inn.partnership})
            if ostat["runs"] >= 30 or inn.partnership >= 50:
                self.events.append({"innings": inn.number, "over": over_idx + 1,
                                    "score": ostat["runs"] + inn.partnership * 0.3,
                                    "text": f"{ostat['name']} out for {ostat['runs']} ({res.wicket_type}, {bowler.name})"
                                            + (f", breaking a {inn.partnership}-run stand" if inn.partnership >= 50 else "")})
            inn.partnership = 0
            if inn.wkts >= 10 or inn.next_in >= len(inn.batters):
                inn.all_out = True
            else:
                idx = inn.next_in
                inn.next_in += 1
                if out_id == batter.id:
                    inn.striker = idx
                else:
                    inn.non_striker = idx
            self._collapse_check(inn, over_idx)
        # Odd runs actually run swap ends — including off the bat from a no-ball.
        ran = res.runs + (res.extra_runs if res.extra_type in ("Leg Bye", "Bye") else 0)
        if res.extra_type == "Wide":
            ran = max(0, res.extra_runs - 1)
        if self.odi_settings:
            if res.is_wicket:
                inn.odi_wickets.append(inn.legal_balls)
                inn.odi_stand_balls = inn.odi_dots = 0
                ran = res.crossed_runs + res.crossed_on_wicket if res.wicket_type == "Run Out" else 0
            else:
                inn.odi_stand_balls += res.legal
                inn.odi_dots = inn.odi_dots + 1 if res.legal and total == 0 else 0
                ran = res.crossed_runs
            if ran % 2:
                inn.striker, inn.non_striker = inn.non_striker, inn.striker
        elif not res.is_wicket and (res.legal or res.extra_type in ("Wide", "No Ball")) and ran % 2 == 1:
            inn.striker, inn.non_striker = inn.non_striker, inn.striker
        return total

    def _collapse_check(self, inn, over_idx):
        if len(inn.fow) < 3:
            return
        a, c = inn.fow[-3], inn.fow[-1]
        def balls(o):
            ov, b = o.split(".")
            return int(ov) * 6 + int(b)
        if balls(c["over"]) - balls(a["over"]) <= 18 and c["runs"] - a["runs"] <= 20:
            self.events.append({"innings": inn.number, "over": over_idx + 1, "score": 45,
                                "text": f"Collapse: {inn.bat_team.name} lost wickets {a['wicket']}-{c['wicket']} "
                                        f"for {c['runs'] - a['runs']} runs (reaching {c['runs']}/{c['wicket']})"})

    def _innings_done(self, inn):
        if inn.all_out or inn.declared:
            return True
        if inn.target is not None and inn.runs >= inn.target:
            return True
        if inn.max_overs is not None and inn.legal_balls >= inn.max_overs * 6:
            return True
        return False

    # ── rain ────────────────────────────────────────────────────────────
    def _rain_check(self, inn, over_idx):
        rrng = self.rng.derive("rain", inn.number, over_idx)
        if not weather_mod.rain_starts(self.weather, rrng, self.cfg, self.rain_count):
            return
        self.rain_count += 1
        self.rained = True
        lost = weather_mod.overs_lost(rrng, self.fmt, self.cfg)
        min_o = self.cfg["weather"]["rain"]["minOversPerSide"][self.fmt]
        # The configured floor is written for the format's full length. A
        # shortened match keeps it proportional rather than letting a 20-over
        # floor swallow a 21-over innings whole.
        min_o = min(min_o, max(1, (self.overs or min_o) // 2))
        bowled = inn.legal_balls / 6.0
        lost = rain_dls.cap_overs_lost(inn.max_overs, bowled, lost, min_o)
        if lost <= 0:
            self.rain_events.append({"innings": inn.number, "over": over_idx + 1, "overs_lost": 0,
                                     "text": "A shower — covers on, no overs lost"})
            return
        if inn.number == 1:
            self._inn1_rain = (bowled, inn.wkts, lost)
            inn.max_overs -= lost
            text = f"Rain! {lost} overs lost — now {inn.max_overs} overs a side"
        else:
            first = self.innings[0]
            new_target = rain_dls.second_innings_target(
                first.runs, inn.max_overs, bowled, lost, inn.wkts)
            inn.max_overs -= lost
            inn.target = new_target
            self.dls_target = new_target
            text = (f"Rain! {lost} overs lost — DLS target revised to {new_target} "
                    f"from {inn.max_overs} overs")
        self.rain_events.append({"innings": inn.number, "over": over_idx + 1,
                                 "overs_lost": lost, "text": text})
        self.events.append({"innings": inn.number, "over": over_idx + 1, "score": 50, "text": text})

    # ── innings drivers ─────────────────────────────────────────────────
    def play_limited_innings(self, inn):
        color = self.time.ball_color
        balls = {"A": ball_aging.new_ball(color, 1),
                 "B": ball_aging.new_ball(color, 2 if self._two_balls() else 1)}
        over = 0
        while not self._innings_done(inn):
            self._rain_check(inn, over)
            if self._innings_done(inn):
                break
            self.play_over(inn, over, balls)
            over += 1

    def toss(self):
        trng = self.rng.derive("toss")
        t1, t2 = self.setup.team1, self.setup.team2
        winner = t1 if trng.chance(0.5) else t2
        call = pitch_registry.toss_call(self.pitch, "Night" if self.time.is_day_night else None)
        bat_first = winner if call == "bat" else (t2 if winner is t1 else t1)
        return winner, call, bat_first

    def run(self):
        t1, t2 = self.setup.team1, self.setup.team2
        winner, call, bat_first = self.toss()
        bowl_first = t2 if bat_first is t1 else t1
        self.toss_info = {"winner": winner.name, "decision": call}
        inn1 = _Innings(1, bat_first, bowl_first, self.cfg, odi_v2=bool(self.odi_settings))
        inn1.max_overs = self.overs
        self.innings.append(inn1)
        self.play_limited_innings(inn1)
        inn2 = _Innings(2, bowl_first, bat_first, self.cfg, odi_v2=bool(self.odi_settings))
        inn2.max_overs = inn1.max_overs if inn1.max_overs < self.overs else self.overs
        inn2.target = inn1.runs + 1
        if inn1.max_overs < self.overs and getattr(self, "_inn1_rain", None):
            bowled, wk, lost = self._inn1_rain
            inn2.target = rain_dls.first_innings_target(
                inn1.runs, self.overs, bowled, wk, lost,
                self.cfg["formats"].get(self.fmt, {}).get("dlsG50", 245))
            self.dls_target = inn2.target
        self.innings.append(inn2)
        self.play_limited_innings(inn2)
        if inn2.runs >= inn2.target:
            left = 10 - inn2.wkts
            balls_left = inn2.max_overs * 6 - inn2.legal_balls
            result = {"winner": inn2.bat_team.name, "margin": f"{left} wicket{'s' if left != 1 else ''}",
                      "text": f"{inn2.bat_team.name} won by {left} wickets ({balls_left} balls left)"}
        elif inn2.runs == inn2.target - 1:
            result = {"winner": None, "margin": "tie", "text": "Match tied"}
        else:
            m = inn2.target - 1 - inn2.runs
            result = {"winner": inn1.bat_team.name, "margin": f"{m} run{'s' if m != 1 else ''}",
                      "text": f"{inn1.bat_team.name} won by {m} runs" + (" (DLS)" if self.dls_target else "")}
        if self.dls_target and result["winner"] == inn2.bat_team.name:
            result["text"] += " (DLS)"
        return result


def setup_comm(m):
    return m.setup.commentary and m.cfg["output"]["commentary"]


def simulate_match(setup, cfg=None):
    """Play one match. Returns a JSON-serialisable result dict.

    ``cfg`` replaces the shipped config; a Test always uses the shipped one.
    """
    if setup.fmt == "Test":
        from services import fiveday_sim
        return fiveday_sim.simulate(setup)
    if setup.fmt == "ODI" and setup.odi_settings is None and odi.v2_enabled():
        setup = replace(setup, odi_settings=odi.new_settings(version=odi_v2.VERSION))
    cfg = cfg or get_config()
    m = _Match(setup, cfg)
    result = m.run()
    from engine.sim import report
    payload = report.build_result(m, result)
    if m.odi_settings:
        version_keys = ("version", "probability_version", "reference_version", "intelligence_version",
                        "config_sha256", "reference_sha256", "scoring_envelope_version",
                        "scoring_envelope_sha256")
        payload["odi_engine"] = {key: m.odi_settings[key] for key in version_keys if key in m.odi_settings}
    return payload
