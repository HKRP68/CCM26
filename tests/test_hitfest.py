from services import hitfest_engine as E


def test_double_trouble_threshold():
    assert E.double_adjustment(9) == -5
    assert E.double_adjustment(10) == 10
    assert E.double_adjustment(0) == 0


def test_round_rotation_every_manager_bats_each_round():
    # HitFest 2.0 (Topic 13): each round is a fresh Super Over innings and every
    # manager bats every round — nobody is skipped for having lost wickets or for
    # overtaking the leader. finish_turn cycles managers, then increments the
    # round, and ends only when all rounds are played.
    s = dict(players=[E.participant(i, i, str(i)) for i in range(3)], index=0,
             round=0, overs=2, over=[], double=False, innings=None)
    s["players"][2]["wickets"] = 2            # already "out" last round — still bats
    assert E.finish_turn(s) and (s["round"], s["index"]) == (0, 1)
    assert E.finish_turn(s) and (s["round"], s["index"]) == (0, 2)
    assert E.finish_turn(s) and (s["round"], s["index"]) == (1, 0)
    assert E.finish_turn(s) and (s["round"], s["index"]) == (1, 1)
    assert E.finish_turn(s) and (s["round"], s["index"]) == (1, 2)
    assert not E.finish_turn(s)               # round 2 == overs → innings complete


def test_tied_rewards_and_manual_threshold():
    a,b,c = [E.participant(i,i,str(i)) for i in range(3)]
    for p in (a,b,c):
        p.update(runs=30,balls=6,manual=3)
    c["manual"]=2
    assert E.reward_plan(dict(players=[a,b,c])) == {0:63,1:63}


def test_mode_over_schedule():
    s = dict(mode="street",overs=5,round=0)
    assert E.over_kind(s) == "Powerplay"
    s["round"]=1
    assert E.over_kind(s) == "Swing Ball"
    s["round"]=4
    assert E.over_kind(s) == "Normal"


# ── HitFest 2.0 ──────────────────────────────────────────────────────────────

def test_transition_table_valid_invalid_and_idempotent():
    # A declared move is allowed; an undeclared one is rejected; a self-stay is
    # an idempotent success; terminal states accept nothing.
    assert E.can_transition("setup", "registration")
    assert E.can_transition("registration", "reg_closed")
    assert E.can_transition("batting_order", "active")
    assert E.can_transition("active", "results")
    assert E.can_transition("results", "rewarding")
    assert E.can_transition("rewarding", "awards")
    assert E.can_transition("awards", "completed")
    assert not E.can_transition("active", "setup")
    assert not E.can_transition("setup", "active")
    assert not E.can_transition("results", "active")
    assert not E.can_transition("completed", "active")
    for s in E.LIFECYCLE + E.TERMINAL:
        assert E.can_transition(s, s)        # idempotent self-stay
    # Every full lifecycle hop is declared.
    for frm, to in zip(E.LIFECYCLE, E.LIFECYCLE[1:]):
        assert E.can_transition(frm, to), (frm, to)


def test_two_wickets_per_round_and_six_legal_balls():
    assert E.WICKET_LIMIT == 2
    s = dict(players=[E.participant(1, 1, "A")], index=0, over=[])
    p = E.active(s)
    assert not E.over_done(s)
    p["wickets"] = 1
    assert not E.over_done(s)                 # one wicket is not all out
    p["wickets"] = 2
    assert E.over_done(s)                     # two wickets ends the round
    # Six legal balls also ends the round, independent of wickets.
    s2 = dict(players=[E.participant(1, 1, "A")], index=0,
              over=[dict(legal=True)] * 6)
    assert E.over_done(s2)
    s2["over"] = [dict(legal=True)] * 5 + [dict(legal=False)]
    assert not E.over_done(s2)


def test_rating_compression_is_minimal_and_monotonic():
    from services import hitfest_ball as B
    assert B.compress_rating(99) > B.compress_rating(92) > B.compress_rating(85)
    # A 7-OVR gap (92→99) collapses to barely one effective point.
    assert abs(B.compress_rating(99) - B.compress_rating(92)) < 1.0
    assert B.compress_rating(85) == B.NEUTRAL_RATING


def test_boundary_reference_default_preserved_and_raised():
    from engine import super_over_boundaries as v3
    base = {"dot": 20.0, "1": 30.0, "2": 10.0, "3": 1.0, "4": 20.0, "6": 10.0,
            "W": 5.0, "wide": 2.0, "noball": 1.0, "legbye": 1.0}
    args = dict(shot="Drive", pitch="Even", tactical_score=2,
                bat_rating=90, bowl_rating=90, duel_state="contained")
    default = v3.apply(dict(base), **args)
    assert default["reference"] == v3.REFERENCE_BOUNDARY == 60.0
    assert default["target"] == 60
    explicit60 = v3.apply(dict(base), reference=None, **args)
    assert explicit60["target"] == default["target"]      # None == shared default
    hi = v3.apply(dict(base), reference=70.0, **args)
    assert hi["reference"] == 70.0
    assert hi["target"] == 70                              # anchor lifts the target


def test_legacy_v1_record_still_renders_in_standings():
    # A pre-2.0 (v1) completed battle had three-wicket participants and no
    # schema version; standings/total must still read it unchanged.
    a = E.participant(1, 1, "A"); a.update(runs=40, wickets=3, sixes=2)
    b = E.participant(2, 2, "B"); b.update(runs=25, wickets=1, sixes=1)
    a.pop("superstar")                        # v1 dicts had no superstar key
    state = dict(players=[a, b])              # no "v", no "engine"
    ranked = E.standings(state)
    assert [p["name"] for _, p in ranked] == ["A", "B"]
    assert E.total(a) == 40


# ── Topic 6: game-mode registry ───────────────────────────────────────────────

def test_mode_registry_builtin_params_and_menu_order():
    from services import hitfest_modes as M
    # The four built-ins map to the engine params the spec calls for.
    assert M.params("super_over") == ("classic", 1)
    assert M.params("power_bash") == ("classic", 2)
    assert M.params("boundary_blitz") == ("classic", 3)
    assert M.params("street_mayhem") == ("street", 5)
    # Menu shows exactly those four, in order, each with a branded button label.
    keys = [k for k, _ in M.menu_modes()]
    assert keys == ["super_over", "power_bash", "boundary_blitz", "street_mayhem"]
    for key, decl in M.menu_modes():
        assert decl["menu"] and decl["label"]


def _trio_state(overs=1):
    p = E.participant(1, 1, "A")
    p["trio"] = [dict(pid=10, base_id=10, name="X", version="Base", rating=96,
                      bat_rating=96, bowl_rating=40, bowl_style="Medium Pacer",
                      bat_hand="Right", bowl_hand="Right", category="Batsman", country="IN"),
                 dict(pid=11, base_id=11, name="Y", version="Base", rating=95,
                      bat_rating=95, bowl_rating=40, bowl_style="Medium Pacer",
                      bat_hand="Right", bowl_hand="Right", category="Batsman", country="IN"),
                 dict(pid=12, base_id=12, name="Z", version="Base", rating=94,
                      bat_rating=94, bowl_rating=40, bowl_style="Medium Pacer",
                      bat_hand="Right", bowl_hand="Right", category="Batsman", country="IN")]
    p["order"] = [0, 1, 2]
    s = dict(players=[p], index=0, round=0, overs=overs, over=[], double=False,
             mode="classic")
    s["innings"] = E._new_innings(p)
    return s, p


# ── Topic 13: proper Super Over rules (strike rotation + scorecards) ──────────

def test_odd_runs_rotate_strike_and_score_the_right_batsman():
    s, p = _trio_state()
    inn = s["innings"]
    assert inn["strike"] == 0 and inn["non_strike"] == 1
    E._apply_delivery(s, p, outcome="1", runs=1, legal=True, manual=True, shot="Drive")
    assert inn["strike"] == 1                       # odd run rotates strike
    E._apply_delivery(s, p, outcome="2", runs=2, legal=True, manual=True, shot="Drive")
    assert inn["strike"] == 1                       # even run keeps strike
    E._apply_delivery(s, p, outcome="4", runs=4, legal=True, manual=True, shot="Drive")
    assert inn["bat"][0]["runs"] == 1               # first striker
    assert inn["bat"][1]["runs"] == 6               # 2 + 4 to the batsman on strike
    assert inn["bat"][0]["balls"] == 1 and inn["bat"][1]["balls"] == 2
    assert inn["runs"] == 7 and inn["legal"] == 3


def test_two_wickets_end_the_innings_with_reserve_replacement():
    s, p = _trio_state()
    inn = s["innings"]
    E._apply_delivery(s, p, outcome="wicket", runs=0, legal=True, manual=True,
                      shot="Loft", is_wicket=True, how="Bowled")
    assert inn["bat"][0]["out"] and inn["bat"][0]["how"] == "Bowled"
    assert inn["wkts"] == 1 and inn["strike"] == 2  # reserve comes in on strike
    assert not E.over_done(s)
    E._apply_delivery(s, p, outcome="wicket", runs=0, legal=True, manual=True,
                      shot="Slog", is_wicket=True, how="LBW")
    assert inn["wkts"] == 2
    assert E.over_done(s)                           # two wickets end the innings
    assert p["wickets"] == 2                        # folded into the manager aggregate


def test_extras_do_not_consume_a_legal_ball_or_face():
    s, p = _trio_state()
    inn = s["innings"]
    E._apply_delivery(s, p, outcome="wide", runs=1, legal=False, manual=True,
                      shot="Drive", off_bat=False)
    assert inn["legal"] == 0 and inn["extras"] == 1 and inn["runs"] == 1
    assert inn["bat"][0]["balls"] == 0              # the striker faced no legal ball
    assert not E.over_done(s)


def test_multi_over_rounds_aggregate_and_everyone_bats():
    # Two managers, two rounds: finish_turn folds each innings and opens the next.
    s, _ = _trio_state(overs=2)
    p2 = E.participant(2, 2, "B")
    p2["trio"] = [dict(s["players"][0]["trio"][i]) for i in range(3)]
    p2["order"] = [0, 1, 2]
    s["players"].append(p2)
    s["innings"] = E._new_innings(s["players"][0])
    s["engine"] = "v4"                              # so finish_turn opens innings
    # Hand-score a couple of balls for the first manager, then rotate turns.
    E._apply_delivery(s, s["players"][0], outcome="6", runs=6, legal=True,
                      manual=True, shot="Loft")
    assert E.finish_turn(s) and s["index"] == 1     # manager B, round 0
    assert len(s["players"][0]["rounds"]) == 1
    assert E.finish_turn(s) and (s["round"], s["index"]) == (1, 0)
    assert E.finish_turn(s) and (s["round"], s["index"]) == (1, 1)
    assert not E.finish_turn(s)                     # both rounds done
    assert len(s["players"][0]["rounds"]) == 2      # every manager bats every round


# ── Topic 12: tactical cricket intelligence ──────────────────────────────────

def test_flick_is_a_supported_control():
    assert "Flick" in E.SHOTS
    from services.bowling_service import AVAILABLE_SHOTS
    for shot in E.SHOTS:
        assert shot in AVAILABLE_SHOTS              # every control maps to a real shot


def test_delivery_to_suitable_shot_map():
    from services import hitfest_tactics as T
    assert "Flick" in T.suitable_shots("Seam Up", "Yorker")
    assert "Pull" in T.suitable_shots("Seam Up", "Bouncer")
    assert "Cut" in T.suitable_shots("Seam Up", "Short of Length")  # short → cut/pull
    assert set(T.suitable_shots("Off Break", None, "Off Spinner")) >= {"Sweep"}
    assert set(T.suitable_shots("Leg Break", None, "Leg Spinner")) >= {"Sweep"}
    assert T.is_suitable("Flick", "Seam Up", "Yorker")
    assert not T.is_suitable("Cut", "Seam Up", "Yorker")            # advisory, not a boundary promise
    assert T.hint("Seam Up", "Yorker").startswith("Suited:")


# ── Topic 10: minimal ratings — anti-stacking clamp ──────────────────────────

def test_rating_compression_and_gap_clamp_keep_influence_minimal():
    from services import hitfest_ball as B
    # Compression squeezes 92..100 into a ~1-point band around neutral.
    assert abs(B.compress_rating(100) - B.compress_rating(92)) < 1.5
    # The gap clamp bounds even an extreme raw differential to MAX_RATING_GAP.
    lo, hi = B._clamp_gap(60.0, 95.0)
    assert abs(hi - lo) <= B.MAX_RATING_GAP + 1e-9


# ── Topic 11: Arcade preset constants ────────────────────────────────────────

def test_arcade_preset_reference_table():
    from services import hitfest_arcade as A
    assert A.BOUNDARY_REFERENCE == 70.0
    assert A.REFERENCE_BOUNDARY_PCT == 70.0         # Six 40 + Four 30
    assert A.REFERENCE_DISTRIBUTION["6"] == 40.0 and A.REFERENCE_DISTRIBUTION["4"] == 30.0
    assert 0.0 <= A.ALPHA <= 1.0
    assert all(w >= 0 for w in A.RUN_TARGET.values())
    assert A.flags()["boundary_reference"] == 70.0
    assert A.flags()["tactical_super_over"] == "so-tactics-v4"


# ── Topic 14: ball-by-ball turn system ───────────────────────────────────────

def test_turn_timing_constants():
    # Ready check 30s, turn preparation 20s, manual shot selection 15s/delivery.
    assert E.READY_SECONDS == 30
    assert E.PREP_SECONDS == 20
    assert E.SHOT_SECONDS == 15
    assert E.PHASE_SECONDS["ready_check"] == 30


def test_delivery_ticket_carries_required_identity_fields():
    s, p = _trio_state()
    s["round"] = 0
    s["delivery_seq"] = 4
    s["players"][0]["tg"], s["players"][0]["user"] = 555, 77
    t = E.delivery_ticket(s, battle_id=9, revision=12, deadline=1000)
    assert t["battle"] == 9                       # unique battle id
    assert t["round"] == 0                        # round id
    assert t["participant"] == 77                 # participant (manager db id)
    assert t["manager"] == 555                    # authorised manager (telegram id)
    assert t["seq"] == 5                           # next delivery sequence
    assert t["revision"] == 12                     # state revision controls published at
    assert t["deadline"] == 1000                   # committed deadline


def test_timeout_auto_plays_only_the_missed_delivery():
    # A single timeout must resolve exactly ONE ball, not the whole over.
    s, p = _trio_state()
    s.update(engine="v4", round=0)
    s["bowlers"] = [p["trio"][0]]
    s["schedule"] = [dict(kind="FAST_RIGHT", name="AI", style="Medium Pacer",
                          hand="Right", bowler=p["trio"][0],
                          balls=[["Good Length", "Good Length"]] * 18)]
    before = len(s["over"])
    E.auto_delivery(s, source="timeout")
    assert len(s["over"]) == before + 1            # exactly one ball
    last = s["over"][-1]
    assert last["auto"] is True and last["source"] == "timeout"
    assert last["manual"] is False
    assert p["missed"] == 1 and p["timeouts"] == 1
    assert not E.over_done(s)                      # over continues ball-by-ball


def test_manual_shot_resets_miss_streak_and_counts_participation():
    s, p = _trio_state()
    # Two timed-out balls, then a manual one.
    E._apply_delivery(s, p, outcome="dot", runs=0, legal=True, manual=False,
                      shot="Drive", source="timeout")
    E._apply_delivery(s, p, outcome="dot", runs=0, legal=True, manual=False,
                      shot="Drive", source="timeout")
    assert p["missed"] == 2 and p["timeouts"] == 2
    assert E.is_afk(p, limit=2) and not E.is_afk(p, limit=3)
    E._apply_delivery(s, p, outcome="4", runs=4, legal=True, manual=True,
                      shot="Drive", source="manual")
    assert p["missed"] == 0                        # a manual shot clears the streak
    assert p["manual"] == 1                        # only the manual legal ball counts
    assert not E.is_afk(p, limit=2)


def test_auto_play_button_is_not_a_miss_and_not_manual():
    s, p = _trio_state()
    E._apply_delivery(s, p, outcome="6", runs=6, legal=True, manual=False,
                      shot="Loft", source="auto")
    assert p["missed"] == 0 and p["timeouts"] == 0   # voluntary skip, not a miss
    assert p["manual"] == 0                           # not manual participation
    assert s["over"][-1]["auto"] is True and s["over"][-1]["source"] == "auto"


def test_every_delivery_has_a_unique_sequence():
    s, p = _trio_state()
    for _ in range(4):
        E._apply_delivery(s, p, outcome="1", runs=1, legal=True, manual=True,
                          shot="Drive")
    seqs = [d["seq"] for d in s["over"]]
    assert seqs == [1, 2, 3, 4]                     # battle-wide monotonic, unique


def test_ranked_reward_requires_manual_participation():
    # A top-scoring manager who never played a shot manually earns nothing.
    auto = E.participant(1, 1, "AutoPilot"); auto.update(runs=90, balls=6, manual=0)
    real = E.participant(2, 2, "Player"); real.update(runs=40, balls=6, manual=5)
    plan = E.reward_plan(dict(players=[auto, real]))
    assert 1 not in plan                            # all-auto innings → no reward
    assert plan.get(2)                              # the manual player is rewarded
    assert not E.manual_ok(auto) and E.manual_ok(real)


def test_mode_registry_experimental_modes_disabled():
    from services import hitfest_modes as M
    for key in ("last_man_standing", "knockout", "king_of_the_hill", "duo",
                "target_crusher", "rivalry", "six_or_nothing", "mega",
                "solo_practice", "surprise"):
        assert M.get(key) is not None            # declared …
        assert not M.is_enabled(key)             # … but disabled
        assert M.params(key) is None             # and never yields engine params
    assert M.params("no_such_mode") is None
    # Standard HitFest defaults: six legal balls, two wickets, three batsmen.
    so = M.get("super_over")
    assert (so["legal_balls"], so["wickets"], so["batsmen"]) == (6, 2, 3)
