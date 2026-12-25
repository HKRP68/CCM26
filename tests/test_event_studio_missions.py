import json
from datetime import datetime
from types import SimpleNamespace
import unittest

from services import event_studio_missions as missions, event_studio_rules as rules
from services.event_quick_tour import prepare, schedule


def fixture_config():
    return dict(kind="live", timezone="Asia/Kolkata", fixture_overrides={}, max_users=10,
                budget={}, rewards={}, milestones=[],
                schedule=dict(preset="round_robin", seed=None, round_spacing_days=1,
                              window_hours=20, grace=30, fixtures_per_day=24,
                              playing_days=list(range(1,8)), blackouts=[]))


TEAMS = {"teams": [{"key":"mi","name":"Mumbai","players":[1,2]},
                   {"key":"csk","name":"Chennai","players":[3]},
                   {"key":"rcb","name":"Bengaluru","players":[4]}]}
CARDS = {1:{"name":"Rohit Sharma"},2:{"name":"Jasprit Bumrah"},3:{"name":"Ruturaj Gaikwad"},4:{"name":"Virat Kohli"}}


def player(pid):
    return {"player_id":pid,"roster_id":-pid}


class TestMissions(unittest.TestCase):
    def build(self, matches, event_goals=None, difficulty="medium"):
        result = prepare(fixture_config(), TEAMS, ["mi","csk","rcb"], "json", json.dumps(matches),
                         "T20", datetime(2027,1,1,9), cards=CARDS, event_goals=event_goals, difficulty=difficulty)
        result["fixtures"] = schedule.generate(result)
        return result

    def test_import_and_separate_team_goals(self):
        c = self.build([{"home":1,"away":2,"objectives":{"home":["beat:2","player_runs:Rohit Sharma:50","player_wickets:Jasprit Bumrah:2"],
                                                       "away":["win","dismiss_under:Rohit Sharma:20","player_runs:Ruturaj Gaikwad:50"]}}])
        home = rules.fixture_rules(c,"match-1",team="mi")["objectives"]
        away = rules.fixture_rules(c,"match-1",team="csk")["objectives"]
        self.assertEqual(home[1]["player_id"], 1)
        self.assertEqual(away[1]["key"], "dismiss_under")
        self.assertEqual(away[2]["player_id"], 3)
        frozen = {t["key"]:{"squad":[player(i) for i in t["players"]]} for t in TEAMS["teams"]}
        missions.validate_published(c, frozen)
        frozen["mi"]["squad"] = [player(2)]
        with self.assertRaises(ValueError):
            missions.validate_published(c, frozen)

    def test_invalid_named_and_targets(self):
        for goals in (["win","player_runs:Virat Kohli:50","sixes:6"],
                      ["win","beat:3","sixes:6"], ["win","win_balls_left:120","sixes:6"],
                      ["win","allrounder:30:11","sixes:6"]):
            with self.assertRaises(ValueError):
                self.build([{"home":1,"away":2,"objectives":goals}])

    def test_match_evidence(self):
        # MI chases 130 successfully, after bowling CSK out. One player finishes
        # with 80, 2 wickets and a full quota. A separate finisher scores 50.
        st = dict(innings=2, bat_team_id="mi", total_runs=130, target=130,
                  inn1_runs=129, inn1_balls=120, bat_xi=[player(1),player(2)],
                  inn1_bat_xi=[player(3)], inn1_bowl_xi=[player(1),player(2)],
                  bat_stats={"-1":{"runs":80,"sixes":6,"fours":5},"-2":{"runs":50,"sixes":2}},
                  inn1_bat_stats={"-3":{"runs":19,"out":True}},
                  inn1_bowl_stats={"-1":{"wickets":2,"balls":24,"runs":25},"-2":{"wickets":3,"balls":24,"runs":30}},
                  partnership_history=[{"runs":101}], partnership_runs=29,
                  record_deliveries=[{"innings":2,"phase":"powerplay","legal":True,"team_runs":2,"wicket":False,
                                      "pair":[{"rid":-1},{"rid":10}]} for _ in range(36)] +
                                    [{"innings":2,"phase":"middle","pair":[{"rid":11},{"rid":12}]},
                                     {"innings":2,"phase":"middle","pair":[{"rid":13},{"rid":-2}]},
                                     {"innings":2,"phase":"death","team_runs":50}])
        for key, threshold, extra in [
            ("win",1,{}),("chase_runs",170,{}),("player_runs",50,{"player_id":1,"player_name":"Rohit Sharma"}),
            ("player_wickets",3,{"player_id":2,"player_name":"Jasprit Bumrah"}),("batter_runs",80,{}),
            ("bowler_wickets",3,{}),("powerplay_runs",60,{}),("death_runs",50,{}),("partnership",100,{}),
            ("sixes",8,{}),("restrict",129,{}),("win_balls_left",12,{}),("economy",25,{}),
            ("dismiss_under",20,{"player_id":3,"player_name":"Ruturaj Gaikwad"}),("allrounder",30,{"wickets":2}),
            ("powerplay_no_wickets",1,{}),("finisher_runs",50,{})]:
            with self.subTest(key=key):
                row=missions.game_values([dict(key=key,threshold=threshold,**extra)],st,"mi",True,True,108,120)[0]
                self.assertTrue(row["met"],row)
        self.assertFalse(missions.game_values([{"key":"restrict","threshold":150}],st,"mi",False,False,108,120)[0]["met"])
        self.assertFalse(missions.game_values([{"key":"win_balls_left","threshold":12}],st,"mi",False,True,108,120)[0]["met"])
        self.assertFalse(missions.game_values([{"key":"runs","threshold":180}],st,"mi",True,True,108,120)[0]["met"])

    def test_event_progress_and_budget(self):
        goals = ["single_batter_runs:150","single_bowler_wickets:5","win_streak:2","sixes:10",
                 "centuries:1","different_fifties:2","beat_all","three_star_matches:2","undefeated",
                 {"goal":"beat:2,3","team":1,"reward":{"coins":100}}]
        c=self.build([{"home":1,"away":2},{"home":1,"away":3}],goals)
        self.assertEqual(c["budget"]["coins"],1000)
        self.assertEqual(rules.validate_rewards(c)["coins"],1000)
        def result(winner):
            return SimpleNamespace(kind="completed",winner=winner,detail={"stars":3,"performance":[
                {"player_id":1,"batting":{"runs":100,"sixes":5},"bowling":{"wickets":3}},
                {"player_id":2,"batting":{"runs":50}}]})
        rows = [(SimpleNamespace(home="mi",away=k),result("mi")) for k in ("csk","rcb")]
        outcomes = missions.event_progress(c,"mi",rows)
        self.assertTrue(all(x["met"] for x in outcomes),outcomes)
        rows[1] = (rows[1][0],None)
        outcomes = {r["key"]:r for r in missions.event_progress(c,"mi",rows)}
        self.assertFalse(outcomes["undefeated"]["met"])
        self.assertFalse(outcomes["win_streak"]["met"])
        self.assertFalse(outcomes["beat"]["met"])
        self.assertEqual(len([r for r in missions.event_progress(c,"csk",rows) if r["key"]=="beat"]),0)

    def test_difficulty_and_json_wrapper(self):
        for level,target in [("easy",140),("medium",170),("hard",200)]:
            config=self.build({"matches":[{"home":1,"away":2}],"event_missions":["win_streak:1"]},difficulty=level)
            self.assertEqual(config["objectives"][1]["threshold"], target)
            self.assertEqual(len(config["event_missions"]),1)

    def test_named_event_total_and_team_total(self):
        goals = ["player_runs:Rohit Sharma:100", "player_wickets:Jasprit Bumrah:3", "runs:150"]
        c = self.build([{"home":1,"away":2}],goals)
        result = SimpleNamespace(kind="completed",winner="mi",detail={
            "innings":[{"team":"mi","runs":160},{"team":"csk","runs":140}],
            "performance":[{"player_id":1,"batting":{"runs":110}},{"player_id":2,"bowling":{"wickets":3}}]})
        game = SimpleNamespace(home="mi",away="csk")
        self.assertTrue(all(x["met"] for x in missions.event_progress(c,"mi",[(game,result)])))
        self.assertEqual(len(missions.event_progress(c,"csk",[(game,result)])),1)
        self.assertEqual(missions.catalog(c)[0]["team_name"],"Mumbai")

    def test_undefeated_waits_for_undecided_playoffs(self):
        c = self.build([{"home":1,"away":2}], ["undefeated"])
        won = SimpleNamespace(kind="completed",winner="mi",detail={})
        league = (SimpleNamespace(home="mi",away="csk"),won)
        def met(*rows):
            return missions.event_progress(c,"mi",[league,*rows])[0]["met"]
        self.assertTrue(met())
        self.assertFalse(met((SimpleNamespace(home=None,away=None),None)))
        self.assertTrue(met((SimpleNamespace(home="csk",away="rcb"),None)))
        lost = SimpleNamespace(kind="completed",winner="csk",detail={})
        self.assertFalse(met((SimpleNamespace(home="mi",away="csk"),lost)))

    def test_personal_odi_campaign_records_a_ten_over_powerplay(self):
        from services.record_telemetry import phase
        def phases(**state):
            return [phase({**state,"current_over":over}) for over in (6,7,10,11)]
        odi = dict(official_event=True,ball_format="ODI",overs=50)
        self.assertEqual(phases(**odi), ["powerplay"]*3 + ["middle"])
        self.assertEqual(phases(official_event=True,ball_format="T20",overs=20), ["powerplay"] + ["middle"]*3)
        # Ordinary matches keep the phases their stored records already use.
        self.assertEqual(phases(ball_format="ODI",overs=50), ["powerplay"] + ["middle"]*3)

    def test_welcome_names_the_enrolled_teams_own_goal(self):
        from handlers.event_onboarding import welcome
        c = self.build([{"home":1,"away":2,"objectives":{"home":["player_runs:Rohit Sharma:50","win","sixes:6"],
                                                       "away":["wickets:4","win","sixes:6"]}}])
        c["snapshot"] = {t["key"]:{"name":t["name"]} for t in TEAMS["teams"]}
        event = SimpleNamespace(name="Tour")
        self.assertIn("Runs by Rohit Sharma", str(welcome(event, c, "mi")))
        self.assertNotIn("Rohit", str(welcome(event, c, "csk")))
