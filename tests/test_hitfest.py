from services import hitfest_engine as E


def test_double_trouble_threshold():
    assert E.double_adjustment(9) == -5
    assert E.double_adjustment(10) == 10
    assert E.double_adjustment(0) == 0


def test_round_rotation_and_skip():
    s = dict(players=[E.participant(i,i,str(i)) for i in range(3)], index=0,
             round=0, overs=2, over=[], double=False)
    assert E.finish_turn(s) and s["index"] == 1
    s["players"][2]["wickets"] = 3
    assert E.finish_turn(s) and (s["round"],s["index"]) == (1,0)
    assert E.finish_turn(s) and s["index"] == 1
    assert not E.finish_turn(s)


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
