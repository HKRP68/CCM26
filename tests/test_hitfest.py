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


def test_over_done_honours_pinned_ruleset_never_reinterprets_legacy():
    # Topic 44: a record that pins its own ruleset is read back under exactly that
    # ruleset — a legacy three-wicket round is NEVER driven as a two-wicket one.
    assert E.LEGACY_WICKET_LIMIT == 3
    legacy = dict(players=[E.participant(1, 1, "A")], index=0, over=[],
                  wicket_limit=3, legal_balls=6)       # a pinned legacy round
    p = E.active(legacy)
    p["wickets"] = 2
    assert not E.over_done(legacy)                      # two wickets do NOT end it
    p["wickets"] = 3
    assert E.over_done(legacy)                          # three wickets end it
    # A bare/pre-pin state keeps the unchanged 2.0 default (two wickets).
    bare = dict(players=[E.participant(1, 1, "A")], index=0, over=[])
    E.active(bare)["wickets"] = 2
    assert E.over_done(bare)


def test_start_pins_the_ruleset_for_the_record():
    # Topic 44: a 2.0 battle stamps the ruleset it ran under, so the record is
    # self-documenting and over_done reads it back exactly.
    import time as _t
    s = dict(players=[E.participant(1, 1, "A")], overs=1, frozen=True,
             mode="classic", bowlers=[])
    E.start(s, int(_t.time()))
    assert s["wicket_limit"] == E.WICKET_LIMIT == 2
    assert s["legal_balls"] == E.LEGAL_BALLS == 6
    assert s["ruleset_v"] == E.SCHEMA_VERSION
    assert s["v"] == E.SCHEMA_VERSION >= 2              # not a legacy record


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


# ── Topic 15: LIVE BATTLE CENTRE view-model ──────────────────────────────────

def _arena_player(tg, name, rounds, total, ovr=(97, 95, 94)):
    p = E.participant(tg, tg, name)
    p["trio"] = [dict(pid=tg * 10 + i, base_id=tg * 10 + i, name=f"{name[:3]}{i}",
                      version="Base", rating=ovr[i], bat_rating=ovr[i], bowl_rating=40,
                      bowl_style="Medium Pacer", bat_hand="Right", bowl_hand="Right",
                      category="Batsman", country="IN") for i in range(3)]
    p["order"] = [0, 1, 2]
    p["rounds"] = [dict(round=r, runs=rn, wkts=0, extras=0, bat=[]) for r, rn in rounds]
    p["runs"] = total
    return p


def _arena_state():
    """The spec example: Round 3/5, Shanks (active) 24/0 (0.4), prev 62, total 86;
    Himanshu has finished round 3 with 30 and leads overall on 94."""
    shanks = _arena_player(201, "Shanks", [(0, 30), (1, 32)], 86)
    himanshu = _arena_player(202, "Himanshu", [(0, 30), (1, 34), (2, 30)], 94)
    s = dict(players=[shanks, himanshu], index=0, round=2, overs=5, over=[],
             double=False, mode="classic", engine="v4")
    inn = E._new_innings(shanks)
    inn["legal"], inn["runs"] = 4, 24
    inn["bat"][0].update(runs=24, balls=4, sixes=4)
    s["innings"] = inn
    for _ in range(4):
        s["over"].append(dict(outcome="6", runs=6, legal=True, batter=0, auto=False,
                              variation="Yorker", length="Yorker"))
    return s, shanks


def test_arena_round_total_and_previous_rounds_add_up():
    from services import hitfest_arena as A
    s, shanks = _arena_state()
    rsc = A.round_scores(s)[201]
    assert (rsc["prev"], rsc["round"], rsc["total"]) == (62, 24, 86)
    assert rsc["prev"] + rsc["round"] == rsc["total"] == 86     # 62 + 24 = 86
    assert A.round_best(s) == ("Himanshu", 30)
    assert A.overall_leader(s) == ("Himanshu", 94)


def test_arena_round_and_overall_lead_are_distinct():
    from services import hitfest_arena as A
    s, shanks = _arena_state()
    intel = A.lead_intel(s, shanks)
    assert intel["balls_left"] == 2
    assert intel["round_to_overtake"] == 7       # 30 − 24 + 1
    assert intel["overall_to_overtake"] == 9     # 94 − 86 + 1
    assert A.lead_line(s, shanks) == "Round lead: 7 off 2 · Overall lead: 9 off 2"


def test_arena_timeline_legend_extras_and_unplayed():
    from services import hitfest_arena as A
    s, _ = _arena_state()
    assert A.timeline(s) == "6 · 6 · 6 · 6 · ○ · ○"            # four sixes, two unplayed
    # A wide then a no-ball+4 do not consume a legal slot; the dot does.
    s["over"] = [dict(outcome="wide", runs=1, legal=False),
                 dict(outcome="dot", runs=0, legal=True, batter=0),
                 dict(outcome="noball", runs=5, legal=False)]
    parts = A.timeline_parts(s)
    assert parts[0] == "WD" and parts[1] == "0" and parts[2] == "NB+4"
    assert parts.count("○") == 5                                # only one legal ball played


def test_arena_headline_is_evidence_based():
    from services import hitfest_arena as A
    s, _ = _arena_state()
    hl = A.headline(s)                                          # four committed sixes
    assert hl["milestone"] and "4 CONSECUTIVE SIXES" in hl["text"]
    s["over"] = s["over"][:1]                                   # a single six — no streak claim
    hl1 = A.headline(s)
    assert "CONSECUTIVE" not in hl1["text"] and "SIX" in hl1["text"].upper()
    assert A.headline(dict(players=[s["players"][0]], index=0, over=[])) is None


def test_arena_one_over_classic_hides_round_scaffolding():
    from services import hitfest_arena as A
    assert A.is_one_over_classic(dict(overs=1, mode="classic"))
    assert not A.is_one_over_classic(dict(overs=5, mode="classic"))
    assert not A.is_one_over_classic(dict(overs=1, mode="street"))
    assert A.over_notation(4) == "0.4" and A.over_notation(6) == "1.0"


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


# ── Topics 18 & 20: polls (aggregate-at-close) and the drama engine ───────────

def _six(batter=0):
    return dict(outcome="6", runs=6, legal=True, batter=batter, auto=False)


def _ball(outcome, runs, legal=True, batter=0):
    return dict(outcome=outcome, runs=runs, legal=legal, batter=batter, auto=False)


def test_drama_over_achievements_are_evidence_based():
    from services import hitfest_drama as D
    # Three consecutive boundaries (not all sixes) → On Fire, not a six hat-trick.
    on_fire = [_ball("4", 4), _ball("6", 6), _ball("4", 4)]
    kinds = {a["kind"] for a in D.over_achievements(on_fire)}
    assert "on_fire" in kinds and "six_hat_trick" not in kinds
    # Three consecutive sixes → Six Hat-Trick (supersedes the generic streak).
    hat = [_ball("1", 1), _six(), _six(), _six()]
    kinds = {a["kind"] for a in D.over_achievements(hat)}
    assert "six_hat_trick" in kinds and "on_fire" not in kinds
    # Six sixes in six legal balls → Total Destruction + Ice Cold (last-ball boundary).
    allsix = [_six() for _ in range(6)]
    kinds = {a["kind"] for a in D.over_achievements(allsix)}
    assert {"six_hat_trick", "total_destruction", "ice_cold"} <= kinds
    # No streak claimed without the evidence.
    assert D.over_achievements([_ball("1", 1), _ball("0", 0)]) == []
    # Extras never count toward a streak (wide between boundaries breaks it).
    broken = [_six(), _ball("wide", 1, legal=False), _six()]
    assert all(a["kind"] != "on_fire" for a in D.over_achievements(broken))


def test_drama_momentum_starts_neutral_and_is_bounded():
    from services import hitfest_drama as D
    assert D.momentum([])["label"] == "▶ Neutral"           # every manager starts neutral
    assert D.momentum([])["level"] == 0
    hot = D.momentum([_six(), _six()])
    assert hot["level"] == 2 and "On Fire" in hot["label"]
    cold = D.momentum([_ball("wicket", 0), _ball("0", 0)])
    assert cold["level"] <= -1
    # Bounded regardless of how many boundaries pile up (display only).
    assert D.momentum([_six() for _ in range(10)])["level"] == 2


def test_drama_round_achievements_from_committed_summaries():
    from services import hitfest_drama as D

    def pl(tg, name, rounds):
        p = E.participant(tg, tg, name)
        p["rounds"] = [dict(round=r, runs=rn, wkts=w, extras=0, bat=[]) for r, rn, w in rounds]
        return p

    # A: R0 20/0, R1 10/2  · B: R0 15/0, R1 40/0
    a = pl(1, "A", [(0, 20, 0), (1, 10, 2)])
    b = pl(2, "B", [(0, 15, 0), (1, 40, 0)])
    s = dict(players=[a, b], overs=2, round=1)
    ach = D.round_achievements(s)
    kinds = {(x["kind"], x["who"]) for x in ach}
    assert ("untouchable", "A") in kinds            # A R0 no wicket
    assert ("double_disaster", "A") in kinds        # A lost both wickets R1
    assert ("personal_best", "B") in kinds          # B 40 > previous best 15
    assert ("new_leader", "B") in kinds             # B (55) overtakes A (30) after R1
    # First round can never be a personal best (no prior best to beat).
    assert not any(x["kind"] == "personal_best" and x["round"] == 0 for x in ach)


def test_prediction_poll_spec_maps_options_to_managers():
    from services import hitfest_polls as P
    s = dict(players=[dict(tg=11, name="Alice"), dict(tg=22, name="Bob")])
    spec = P.prediction_spec(s, 108)
    assert spec["options"] == ["Alice", "Bob"]
    assert spec["option_tgs"] == [11, 22]
    assert "108" in spec["question"]


def test_prediction_poll_skipped_outside_two_to_ten():
    from services import hitfest_polls as P
    assert P.prediction_spec(dict(players=[dict(tg=1, name="Solo")]), 1) is None
    big = dict(players=[dict(tg=i, name=f"M{i}") for i in range(11)])
    assert P.prediction_spec(big, 1) is None


def test_prediction_resolve_ties_and_no_votes():
    from services import hitfest_polls as P
    # Clear winner.
    r = P.resolve([11, 22, 33], [1, 5, 2])
    assert r["winner_tgs"] == [22] and r["top"] == 5
    # Tie → every top manager.
    r = P.resolve([11, 22, 33], [4, 4, 1])
    assert set(r["winner_tgs"]) == {11, 22} and r["top"] == 4
    # No votes → no fabricated pick.
    r = P.resolve([11, 22], [0, 0])
    assert r["winner_tgs"] == [] and r["top"] == 0


def test_post_battle_spec_is_single_unmapped_poll():
    from services import hitfest_polls as P
    spec = P.post_battle_spec(dict(players=[]), 7)
    assert "7" in spec["question"] and len(spec["options"]) == 2
    assert spec["option_tgs"] == []        # community poll, not mapped to managers


def test_format_vote_spec_maps_options_to_keys():
    # Topic 37: the format-vote poll's options line up 1:1 with format keys so a
    # resolved vote seeds the rematch default; too few formats → no poll.
    from services import hitfest_polls as P
    formats = [("super_over", "⚡ Super Over"), ("power_bash", "💥 Power Bash"),
               ("boundary_blitz", "🔥 Boundary Blitz")]
    spec = P.format_vote_spec(9, formats)
    assert "9" in spec["question"]
    assert spec["option_keys"] == ["super_over", "power_bash", "boundary_blitz"]
    assert len(spec["options"]) == len(spec["option_keys"])
    assert P.format_vote_spec(9, formats[:1]) is None        # below MIN_OPTIONS


# ── Topic 16: one compact HTML fallback, never two representations ────────────

def test_render_returns_single_compact_html_fallback():
    import handlers.hitfest as H
    b = dict(id=5, chat=-100, status="setup", revision=1, deadline=9999999999,
             state=dict(owner=1, players=[], ranked=False, v=3), score=None, control=None,
             rendered=0)
    blocks, fallback = H.render(b)
    assert isinstance(fallback, str) and fallback.count("<b>") >= 1
    assert len(fallback) < 4096          # fits one Telegram message, compact
    assert "<script" not in fallback.lower()


# ── Topics 21–24: commentary, live intel, fair order, awards ──────────────────

def test_commentary_is_deterministic_per_seq_and_covers_every_kind():
    from services import hitfest_commentary as CM
    for kind in CM.kinds():
        assert CM.line(kind, seq=0)                       # non-empty for every kind
    # Deterministic in seq (stable across re-renders of the same committed ball).
    assert CM.line("six", seq=3) == CM.line("six", seq=3)
    # Rotates with seq across the bank.
    assert CM.line("six", seq=0) != CM.line("six", seq=1) or len(CM.COMMENTARY["six"]) == 1
    assert CM.line("no_such_kind", seq=0) == ""           # unknown kind → empty
    # Placeholders fill and missing ones degrade (no crash, no leftover braces).
    out = CM.line("new_leader", seq=0, manager="SHANKS")
    assert "SHANKS" in out and "{" not in out


def test_intel_ceiling_is_conditional_never_guaranteed():
    from services import hitfest_intel as I
    p = E.participant(1, 1, "A")
    s = dict(players=[p], index=0, round=0, overs=1, mode="classic",
             innings=dict(legal=4, runs=10, wkts=0, bat=[], strike=0, non_strike=0))
    lines = I.intel_lines(s, p)
    ceiling = [l for l in lines if l.startswith("📈")]
    assert ceiling and "if every ball" in ceiling[0]
    assert "guaranteed" not in ceiling[0].lower() and "maximum" not in ceiling[0].lower()
    assert "12 more off 2" in ceiling[0]                   # 2 balls left × six
    # Street uses nine for the ceiling.
    s["mode"] = "street"
    sline = [l for l in I.intel_lines(s, p) if l.startswith("📈")][0]
    assert "nine" in sline and "18 more off 2" in sline


def test_intel_personal_best_and_final_ball_and_career():
    from services import hitfest_intel as I
    # Personal best within a six; final ball; career-six + record lines. A rival
    # is ahead so the (final-ball) lead line actually shows.
    p = E.participant(7, 7, "Star")
    p["rounds"] = [dict(round=0, runs=30, wkts=0, extras=0, bat=[])]
    p["sixes"] = 4
    p["runs"] = 25
    rival = E.participant(8, 8, "Rival")
    rival["runs"] = 40
    s = dict(players=[p, rival], index=0, round=1, overs=2, mode="classic",
             innings=dict(legal=5, runs=25, wkts=0, bat=[], strike=0, non_strike=0))
    career = {"sixes": {"7": 95}, "best": {"7": 30}, "record": 26}
    lines = I.intel_lines(s, p, career)
    joined = " | ".join(lines)
    assert "Final ball" in joined                          # balls_left == 1, behind
    assert "personal best (30)" in joined                  # 25 + 6 == 31 > 30
    assert "100 career sixes" in joined                    # 95 + 4 == 99, one away
    assert "all-time record (26)" in joined                # total 25, need 2


def test_intel_provisional_top_three():
    from services import hitfest_intel as I
    def mk(tg, total):
        q = E.participant(tg, tg, f"M{tg}")
        q["runs"] = total
        return q
    a, b, c, d = mk(1, 40), mk(2, 38), mk(3, 36), mk(4, 32)
    s = dict(players=[a, b, c, d], index=3, round=0, overs=1, mode="classic",
             innings=dict(legal=3, runs=32, wkts=0, bat=[], strike=0, non_strike=0))
    lines = I.intel_lines(s, d)
    assert any("provisional top three" in l for l in lines)   # 32 + 6 >= 36 (3rd)


def test_fair_order_extras_do_not_shift_legal_pointer():
    sched = [dict(balls=[["Yorker", "Full"], ["Bouncer", "Short"], ["Slower", "Good"]])]
    s = dict(v=4, round=0, overs=1, over=[], schedule=sched)
    assert E.next_delivery(s) == ["Yorker", "Full"]
    s["over"] = [dict(legal=False, outcome="wide")]           # an extra …
    assert E.next_delivery(s) == ["Yorker", "Full"]           # … does not advance
    s["over"] = [dict(legal=True, outcome="dot")]             # one legal ball …
    assert E.next_delivery(s) == ["Bouncer", "Short"]         # … advances the pointer
    # Legacy (<v4) records keep the total-delivery pointer.
    s_old = dict(round=0, over=[dict(legal=False)], schedule=sched)
    assert E.next_delivery(s_old) == ["Bouncer", "Short"]


def test_fair_order_rotates_across_rounds():
    players = [E.participant(i, i, f"M{i}") for i in (1, 2, 3)]
    s = dict(players=players, index=2, round=0, overs=3, over=[], double=False,
             innings=None, engine="legacy", v=E.SCHEMA_VERSION)
    base = [p["tg"] for p in s["players"]]
    assert E.finish_turn(s) is True                           # wraps into round 1
    assert s["round"] == 1
    rotated = [p["tg"] for p in s["players"]]
    assert rotated == base[1:] + base[:1]                     # order rotated by one
    assert E.active(s)["tg"] == base[1]                       # a new manager bats first


def test_match_awards_from_committed_data():
    from services import hitfest_drama as D

    def mk(tg, name, sixes, runs, balls, rounds, deliveries=None):
        p = E.participant(tg, tg, name)
        p["sixes"], p["runs"], p["balls"] = sixes, runs, balls
        p["rounds"] = [dict(round=r, runs=rn, wkts=0, extras=0, bat=[]) for r, rn in rounds]
        p["deliveries"] = deliveries or []
        return p

    a = mk(1, "A", 5, 40, 6, [(0, 40)],
           deliveries=[dict(round=0, legal=True, outcome="6")])
    b = mk(2, "B", 2, 20, 6, [(0, 20)])
    aw = D.match_awards(dict(players=[a, b]))
    assert aw["six_machine"]["who"] == ["A"] and "5" in aw["six_machine"]["detail"]
    assert aw["best_over"]["who"] == ["A"] and "40" in aw["best_over"]["detail"]
    assert aw["best_strike_rate"]["who"] == ["A"]
    assert aw["clutch"]["who"] == ["A"]                       # last legal ball a six
    # No sixes / no runs → awards omitted, not fabricated.
    z = mk(3, "Z", 0, 0, 6, [(0, 0)])
    aw2 = D.match_awards(dict(players=[z]))
    assert aw2["six_machine"] is None and aw2["best_over"] is None and aw2["clutch"] is None


def test_final_card_displays_only_actually_credited_rewards():
    """Topic 24: the FINAL card shows the ALREADY-credited CXP from
    ``state['rewards']`` and nothing else — a credited manager shows ``+N CXP``,
    an uncredited one shows no reward suffix (amounts/caps/eligibility are set by
    the idempotent ledger elsewhere; this only displays them)."""
    import handlers.hitfest as H

    def mk(tg, name, runs):
        p = E.participant(tg, tg, name)
        p["runs"], p["balls"], p["wickets"] = runs, 6, 0
        p["rounds"] = [dict(round=0, runs=runs, wkts=0, extras=0, bat=[])]
        return p

    alice, bob = mk(1, "Alice", 24), mk(2, "Bob", 18)
    # Only Alice was credited (e.g. Bob hit his daily CXP cap) — display must match.
    state = dict(owner=1, players=[alice, bob], ranked=True, v=4,
                 rewards={"1": 100}, mode="classic", overs=1)
    b = dict(id=24, chat=-100, status="completed", revision=9, deadline=0,
             state=state, score=999, control=None, rendered=0)
    _, fallback = H.render(b)
    assert "FINAL RESULTS" in fallback
    assert "+100 CXP" in fallback                 # Alice — actually credited
    assert "Bob" in fallback and "Bob — 18" in fallback
    # Bob was not credited → no fabricated reward figure against his row.
    bob_row = next(ln for ln in fallback.split("\n") if "Bob — 18" in ln)
    assert "CXP" not in bob_row


# ── Topic 42: restart & recovery (pure) ──────────────────────────────────────

def test_active_state_ok_structural_guard():
    # A validly-started live state passes; every incomplete shape is rejected so
    # the sweeper routes it to `interrupted` instead of crashing or inventing a
    # result. Never raises (even on a totally empty state).
    good = dict(players=[E.participant(1, 1, "A")], index=0, round=0, over=[],
                started=123)
    assert E.active_state_ok(good)
    assert not E.active_state_ok(dict(players=[], index=0, round=0, over=[], started=1))
    assert not E.active_state_ok(dict(players=[E.participant(1, 1, "A")], index=5,
                                      round=0, over=[], started=1))      # index oob
    assert not E.active_state_ok(dict(players=[E.participant(1, 1, "A")], index=0,
                                      round=0, over=[]))                  # no started
    assert not E.active_state_ok(dict(players=[E.participant(1, 1, "A")], index=0,
                                      round=-1, over=[], started=1))      # bad round
    assert not E.active_state_ok(dict(players=[E.participant(1, 1, "A")], index=0,
                                      round=0, over="x", started=1))      # over not list
    assert not E.active_state_ok({})


def test_downtime_grace_dedup_and_liveplay():
    # The verified-downtime detector: a deadline that lapsed before this process
    # booted is a downtime incident (ONE grace, then deduped within the incident);
    # a deadline that lapsed after boot is ordinary live play (never graced); an
    # unstamped deadline (0) is not a downtime signal; a genuinely new boot
    # re-grants the allowance.
    import handlers.hitfest as H
    saved = H._BOOT_AT
    try:
        H._BOOT_AT = 1_000_000
        b = {"state": {}, "deadline": 999_990}
        assert H._downtime_grace(b) is True
        assert b["state"]["recovered_for_boot"] == 1_000_000
        assert H._downtime_grace(b) is False          # same incident → no 2nd grace

        live = {"state": {}, "deadline": 1_000_010}
        assert H._downtime_grace(live) is False        # expired after boot
        assert "recovered_for_boot" not in live["state"]

        assert H._downtime_grace({"state": {}, "deadline": 0}) is False

        H._BOOT_AT = 2_000_000                          # a new process start
        assert H._downtime_grace(b) is True            # allowance re-granted
        assert b["state"]["recovered_for_boot"] == 2_000_000
    finally:
        H._BOOT_AT = saved


def test_illegal_ball_penalties_batting_credit_rotation_and_free_hit(monkeypatch):
    from services import hitfest_ball, hitfest_stats
    state, p = _trio_state()
    state["schedule"] = [dict(bowler=p["trio"][0], balls=[("Pace", "Full")])]
    outcomes = iter([dict(type="extra", extra_type=extra, runs=r)
                     for extra, r in [("Wide", 0), ("No Ball", 6), ("Wide", 1),
                                     ("No Ball", 1)]] + [dict(type="run", runs=4)])
    free = []

    def resolve(*args, **kw):
        free.append(kw["free_hit"])
        return next(outcomes)

    monkeypatch.setattr(hitfest_ball, "resolve", resolve)
    for expected in [1, 7, 2, 2, 4]:
        assert E._resolve_v4(state, "Drive")["runs"] == expected
    inn = state["innings"]
    assert free == [False, False, True, True, True]
    assert (p["runs"], p["balls"], p["sixes"], inn["extras"]) == (16, 1, 1, 5)
    assert [b["runs"] for b in inn["bat"]] == [10, 1, 0]
    assert hitfest_stats._free_hit(state["over"][1:3] + state["over"][-1:]) == (1, 4)


def test_card_does_not_replace_pending_or_legalise_no_ball():
    from services import hitfest_powercards as cards
    cs = cards.new_state()
    assert cards.activate(cs, "double_impact", round_idx=0)
    assert not cards.activate(cs, "wild_card", round_idx=0)
    assert cs["used"] == ["double_impact"]
    saved = cards._survive(dict(type="extra", extra_type="No Ball", runs=1, batter_out=True))
    assert saved["type"] == "extra" and not saved["batter_out"]
