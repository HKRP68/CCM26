"""Home grounds: three pitches a team, worn by its matches (``services.home_ground``)."""
from datetime import datetime, timedelta
import html
import random

import pytest

from test_team_sheet import empty, world  # noqa: F401  (fixtures)
from models import Tournament, TournamentGroundJob, TournamentMatch as F
from services import home_ground as G, league_schedule_service as L, tournament_service as TS

THREE = ["Dry", "Green", "Flat"]


@pytest.fixture
def ground(world):  # noqa: F811
    """A tournament on home grounds, as switching it on leaves it."""
    db, tour = world.db, world.tour
    tour.pitch_mode = "ground"
    db.commit()
    L.assign_fixture_venues(db, tour.id, overwrite=True)
    db.commit()
    world.set = lambda kinds=THREE, **m: (G.set_types(db, tour, world.team, kinds, **m), db.expire_all())
    world.now = lambda: G.pitches(db, tour, world.team)
    world.home = lambda: G._next(db, tour, world.team)

    def play(fixture, at=None):
        G.take(db, tour, fixture)
        fixture.status, fixture.completed_at = "completed", at or datetime.utcnow()
        fixture.inn1_runs, fixture.inn1_balls, fixture.inn2_runs, fixture.inn2_balls = 160, 120, 150, 120
        db.commit()

    def host(*fixtures):
        """Alpha plays only these at home."""
        for f in db.query(F).filter_by(tournament_id=tour.id):
            f.home_team_id = world.team.id if world.team.id in (f.team1_id, f.team2_id) else f.team1_id
        db.commit()
    host()
    world.play = play
    return world


# ── Wear, without a database ─────────────────────────────────────────

def test_a_match_wears_its_pitch_and_the_others_recover():
    a, b, c = G.fold(THREE, [0, 0, 1], {})
    assert (a.wear, b.wear, c.wear) == (G.wears("Dry") * 2 - G.RECOVERS, G.wears("Green"), 0)
    assert (a.uses, b.uses, c.uses) == (2, 1, 0)
    assert [G.level(w) for w in (0, 24, 25, 50, 75, 100)] == ["Fresh", "Fresh", "Used", "Worn", "Crumbling", "Crumbling"]


def test_playing_on_one_pitch_all_season_ruins_it_and_sharing_does_not():
    season = lambda slots: [s for n in slots for s in (n, None)]
    one = G.fold(["Even", "Hard", "Flat"], season([0] * 7), {})
    shared = G.fold(["Even", "Hard", "Flat"], season([0, 1, 2, 0, 1, 2, 0]), {})
    assert G.level(one[0].wear) == "Crumbling" and all(p.wear < 75 for p in shared) and max(p.wear for p in shared) >= 25


def test_turners_wear_faster_and_long_matches_wear_more():
    assert G.wears("Dusty") > G.wears("Even") > G.wears("Flat")
    assert G.wears("Even", 50) > G.wears("Even", 20) == G.wears("Even", None) > G.wears("Even", 10)


def test_the_groundstaff_help_and_a_rest_ends_with_the_next_home_match():
    base = G.fold(THREE, [0], {})[0].wear
    for job, (_name, less, _about) in G.JOBS.items():
        now = G.fold(THREE, [0], {1: (0, job)})[0]
        assert now.wear == base - less and (now.damp, now.shut) == (job == "water", job == "rest")
    away = G.fold(THREE, [0, None], {1: (0, "rest")})[0]
    assert away.shut and not G.fold(THREE, [0, None, 1], {1: (0, "rest")})[0].shut
    assert not G.fold(THREE, [0, 0], {1: (0, "water")})[0].damp         # it dries as they play


def test_what_a_worn_pitch_does():
    fresh = dict(wear=0, damp=False)
    assert G.effects(None, spin=True) is None and G.effects(fresh, spin=True) is None
    worn = dict(wear=80, damp=False)
    spin, pace = G.effects(worn, spin=True), G.effects(worn, spin=False)
    assert spin["Wicket"] > pace["Wicket"] > 1 and spin["Six"] < pace["Six"] < 1
    assert G.effects(worn, spin=True, innings=2)["Wicket"] > spin["Wicket"]
    most = G.effects(dict(wear=500, damp=True), spin=True, innings=2)      # whatever is stored, it stays small
    assert 1 < most["Wicket"] < 1.25 and most["Six"] > .8
    damp = dict(wear=0, damp=True)
    assert G.effects(damp, spin=False)["Wicket"] > 1 > G.effects(damp, spin=True)["Wicket"]


# ── The tournament ───────────────────────────────────────────────────

def test_other_tournaments_do_not_change(world):  # noqa: F811
    game = world.db.query(F).filter_by(tournament_id=world.tour.id).first()
    assert not G.on(world.tour) and G.take(world.db, world.tour, game) is None and game.ground_slot is None
    assert G.board(world.db, world.tour, world.team) is None and G.standing(world.db, world.tour, world.team) is None and G.website(world.db, world.tour) is None
    with pytest.raises(G.Refused):
        G.set_types(world.db, world.tour, world.team, THREE)


def test_the_types(ground):
    assert len(set(G.types(ground.team))) == 3                 # something sensible before the owner chooses
    ground.set()
    assert [p.type for p in ground.now()] == THREE
    for bad in (["Dry", "Dry", "Flat"], ["Dry"], ["Dry", "Green", "Lava"], None):
        with pytest.raises(G.Refused):
            ground.set(bad)
    game = ground.home()[0]
    G.choose(ground.db, ground.tour, ground.team, game.id, 1)
    ground.set(["Dry", "Hard", "Flat"])
    assert ground.home()[0].pitch_type == "Hard"               # a match already on pitch 2 follows
    ground.play(ground.home()[0])
    with pytest.raises(G.Refused):
        ground.set()
    ground.set(force=True)                                     # an admin still can
    assert G.types(ground.team) == THREE


def test_only_the_owner_changes_it(ground):
    for call in (lambda: ground.set(only=ground.rival), lambda: G.choose(ground.db, ground.tour, ground.team, ground.home()[0].id, 0, only=ground.rival)):
        with pytest.raises(G.Refused):
            call()
    ground.set(only=ground.owner)


def test_the_owner_chooses_and_then_both_captains_are_told(ground):
    ground.set()
    game = ground.home()[0]
    G.choose(ground.db, ground.tour, ground.team, game.id, "2")
    ground.db.expire_all()
    assert (game.ground_slot, game.pitch_type) == (2, "Flat")
    names = {t.id: t.name for t in ground.case.teams.values()}
    draft = {}
    pitch, home = L.locked_pitch_for_pair(ground.db, ground.tour, names[game.team1_id], names[game.team2_id], draft)
    assert (pitch, home) == ("Flat", ground.team.name)
    assert draft["home_ground"] == dict(team=ground.team.name, slot=2, type="Flat", wear=0, damp=False, level="Fresh")
    with pytest.raises(G.Refused):                              # locked
        G.choose(ground.db, ground.tour, ground.team, game.id, 0)
    game.pitch_shown_at = datetime.utcnow() - G.SHOWN - timedelta(minutes=1)    # that match never began
    ground.db.commit()
    G.choose(ground.db, ground.tour, ground.team, game.id, 0)
    ground.db.expire_all()
    assert game.pitch_type == "Dry"


def test_without_a_choice_it_is_the_freshest(ground):
    ground.set()
    first, second, third = ground.home()
    for game in (first, second, third):
        ground.play(game)
    assert [g.ground_slot for g in (first, second, third)] == [0, 1, 2]
    assert third.ground_wear == 0 and first.pitch_type == "Dry"


def test_a_choice_that_is_resting_is_replaced(ground):
    ground.set()
    first, second, _third = ground.home()
    G.choose(ground.db, ground.tour, ground.team, first.id, 0)
    ground.db.expire_all()
    ground.play(first)
    G.work(ground.db, ground.tour, ground.team, 0, "rest")
    ground.db.expire_all()
    with pytest.raises(G.Refused):
        G.choose(ground.db, ground.tour, ground.team, second.id, 0)
    second.ground_slot, second.pitch_type = 0, "Dry"           # chosen for a later match that is now the next one
    ground.db.commit()
    assert G.take(ground.db, ground.tour, second)["slot"] == 1


def test_one_job_after_each_match(ground):
    ground.set()
    work = lambda slot, job, **m: (G.work(ground.db, ground.tour, ground.team, slot, job, **m), ground.db.expire_all())
    with pytest.raises(G.Refused, match="after your first match"):
        work(0, "water")
    first, second, _third = ground.home()
    ground.play(first)
    for slot, job in ((0, "paint"), (3, "roll"), (True, "roll"), (1, "roll")):       # the last has no wear
        with pytest.raises(G.Refused):
            work(slot, job)
    before = ground.now()[0].wear
    work(0, "roll", by=5, only=ground.owner)
    assert ground.now()[0].wear == before - 10 and ground.db.query(TournamentGroundJob).one().done_by == 5
    with pytest.raises(G.Refused, match="have done their job"):
        work(1, "water")
    second.status = "live"
    ground.db.query(TournamentGroundJob).delete()
    ground.db.commit()
    with pytest.raises(G.Refused, match="being played"):
        work(1, "water")


def test_a_pitch_chosen_for_the_next_match_cannot_rest(ground):
    ground.set()
    first, second, _third = ground.home()
    ground.play(first)
    G.choose(ground.db, ground.tour, ground.team, second.id, 0)
    ground.db.expire_all()
    with pytest.raises(G.Refused, match="Choose another pitch"):
        G.work(ground.db, ground.tour, ground.team, 0, "rest")
    G.choose(ground.db, ground.tour, ground.team, second.id, None)
    ground.db.expire_all()
    assert second.pitch_type is None and second.ground_slot is None
    G.work(ground.db, ground.tour, ground.team, 0, "rest")


def test_taking_a_result_back_takes_the_wear_back(ground):
    ground.set()
    game = ground.home()[0]
    TS.simulate_fixture(ground.db, game.id, rng=random.Random(3))
    ground.db.commit()
    assert game.ground_slot == 0 and game.pitch_type == "Dry" and ground.now()[0].wear == G.wears("Dry")
    TS.delete_tournament_match(ground.db, game.id)
    ground.db.commit()
    assert game.status == "scheduled" and ground.now()[0].wear == 0 and game.pitch_shown_at is None
    TS.simulate_fixture(ground.db, game.id, rng=random.Random(3))
    ground.db.commit()
    G.work(ground.db, ground.tour, ground.team, 0, "roll")
    TS.reset_tournament(ground.db, ground.tour.id)
    ground.db.commit()
    assert ground.db.query(TournamentGroundJob).count() == 0 and all(g.ground_slot is None and g.pitch_type is None for g in ground.home())


def test_a_forfeit_wears_nothing(ground):
    ground.set()
    game = ground.home()[0]
    ground.play(game)
    game.inn1_balls = None
    ground.db.commit()
    assert not any(p.wear for p in ground.now())


def test_playoffs_and_matches_an_admin_fixed_are_neutral(ground):
    ground.set()
    first, second, _third = ground.home()
    L.set_fixture_pitch(ground.db, first.id, "Hard")
    ground.db.commit()
    assert G.take(ground.db, ground.tour, first) is None and first.pitch_type == "Hard"
    with pytest.raises(G.Refused, match="admin"):
        G.choose(ground.db, ground.tour, ground.team, first.id, 0)
    second.stage = "semifinal"
    ground.db.commit()
    assert G.take(ground.db, ground.tour, second) is None and second.pitch_type in L.FIXTURE_PITCHES and second.ground_slot is None


def test_changing_the_home_side_or_the_rule_drops_the_choice(ground):
    ground.set()
    first, second, _third = ground.home()
    for game in (first, second):
        G.choose(ground.db, ground.tour, ground.team, game.id, 1)
    ground.db.expire_all()
    L.set_fixture_home(ground.db, first.id, first.team2_id if first.team1_id == ground.team.id else first.team1_id)
    assert first.pitch_type is None and first.ground_slot is None
    L.assign_fixture_venues(ground.db, ground.tour.id, overwrite=True)          # a re-roll leaves the owners' choices
    assert second.pitch_type == "Green"
    ground.tour.pitch_mode = "fixture"
    L.assign_fixture_venues(ground.db, ground.tour.id, overwrite=True)
    ground.db.commit()
    assert second.ground_slot is None and all(g.pitch_type for g in ground.home())


def test_an_owner_choosing_at_the_same_moment_wins_or_loses_whole(ground):
    ground.set()
    game = ground.home()[0]
    _ = game.ground_slot                                        # read before the owner's choice arrives
    G.choose(ground.db, ground.tour, ground.team, game.id, 2)
    made = G.take(ground.db, ground.tour, game)
    assert made["slot"] == 2 and made["type"] == game.pitch_type == "Flat"


def test_the_screens(ground):
    now = G.board(ground.db, ground.tour, ground.team)
    assert now["open"] and not now["chosen"] and not now["job"]["ready"] and len(now["matches"]) == 3 and now["matches"][0]["auto"] == 0
    assert G.standing(ground.db, ground.tour, ground.team)[0] == "types"
    ground.set()
    assert G.standing(ground.db, ground.tour, ground.team)[0] == "match"
    first, second, _third = ground.home()
    ground.play(first)
    G.choose(ground.db, ground.tour, ground.team, second.id, 0)
    ground.db.expire_all()
    assert G.standing(ground.db, ground.tour, ground.team)[0] == "job" and G.board(ground.db, ground.tour, ground.team)["job"]["ready"]
    G.work(ground.db, ground.tour, ground.team, 1, "water")
    ground.db.expire_all()
    now = G.board(ground.db, ground.tour, ground.team)
    assert G.standing(ground.db, ground.tour, ground.team)[0] == "ok" and now["job"]["done"] == dict(slot=1, job="water") and now["pitches"][1]["damp"]
    assert G.turned(ground.db, ground.tour, ground.team) == []                  # used, not yet worn
    ground.play(second)
    assert [(p.slot, G.level(p.wear)) for p in G.turned(ground.db, ground.tour, ground.team)] == [(0, "Worn")]
    assert len(G.website(ground.db, ground.tour)) == 4


def test_the_next_season_keeps_the_types():
    from services.league_season_service import TEAM_CARRY_FIELDS, TOURNAMENT_RULE_FIELDS
    assert "ground_pitches_json" in TEAM_CARRY_FIELDS and "pitch_mode" in TOURNAMENT_RULE_FIELDS


# ── In the match ─────────────────────────────────────────────────────

def test_the_card_before_the_toss_names_the_pitch():
    from handlers import challenge as C
    ground = dict(team="Alpha", slot=1, type="Dry", wear=62, damp=False, level="Worn")
    draft = dict(host_team="Alpha", target_team="Bravo", league_name="Cup", mode="IPL", pitch_locked=True, home_team="Alpha", home_ground=ground, fixture_day_night="Night")
    text = html.unescape(C._apply_pitch(draft, "Dry"))
    assert "Alpha's pitch 2: Dry, worn (62%)" in text and "same for both teams" in text and "Very Used" in text
    assert "pitch 2: Dry, worn" in str([getattr(b, "__dict__", b) for b in draft["_pitch_card_blocks"]])


def test_every_ball_of_the_match_is_played_on_it(monkeypatch):
    from services import cipl_match as M
    assert M._make_ground_hook({}, "Off spin") is None
    hook = M._make_ground_hook(dict(home_ground=dict(wear=90, damp=False), innings=1), "Off spin")
    was = dict(Dot=30.0, Single=30.0, Four=10.0, Six=5.0, Wicket=5.0)
    now = hook(was)
    assert now["Wicket"] > 5 and now["Six"] < 5 and now["Single"] == 30 and was["Wicket"] == 5


def test_what_the_captains_were_told_is_what_they_play_on(ground):
    ground.set()
    first, second, _third = ground.home()
    G.choose(ground.db, ground.tour, ground.team, first.id, 0)
    G.choose(ground.db, ground.tour, ground.team, second.id, 0)
    ground.db.expire_all()
    told = G.take(ground.db, ground.tour, first)
    ground.db.commit()
    ground.play(second)                                         # another match on the same pitch ends before the toss
    G.set_types(ground.db, ground.tour, ground.team, ["Bouncy", "Green", "Flat"], force=True)
    ground.db.expire_all()
    first.status = "live"
    assert G.take(ground.db, ground.tour, first) == told and (first.ground_wear, first.pitch_type) == (0, "Dry")
    first.status, first.pitch_shown_at = "scheduled", datetime.utcnow() - timedelta(hours=4)        # called off, played another day
    ground.db.commit()
    assert G.take(ground.db, ground.tour, first)["wear"] > 0


def test_a_result_typed_in_by_an_admin_wears_the_pitch_too(ground):
    ground.set()
    first, second, _third = ground.home()
    score = dict(inn1_wickets=5, inn2_runs=150, inn2_wickets=8, inn2_overs="20")
    TS.record_manual_result(ground.db, first.id, inn1_runs=160, inn1_overs="20", **score)
    ground.db.commit()
    assert first.ground_slot == 0 and first.pitch_type == "Dry" and ground.now()[0].wear == G.wears("Dry")
    with pytest.raises(G.Refused, match="can't change any more"):
        G.set_types(ground.db, ground.tour, ground.team, ["Bouncy", "Hard", "Even"])
    TS.record_manual_result(ground.db, second.id, inn1_runs=0, inn1_wickets=0, inn1_overs="0", inn2_runs=0, inn2_wickets=0, inn2_overs="0", winner_slot="1")
    ground.db.commit()
    assert second.ground_slot is None and not ground.now()[1].wear          # a walkover


def test_a_job_stays_with_the_match_it_followed(ground):
    ground.set()
    first, second, third = ground.home()
    ground.play(first, datetime(2026, 1, 1))
    ground.play(second, datetime(2026, 1, 2))
    G.work(ground.db, ground.tour, ground.team, 1, "water")
    ground.db.expire_all()
    assert ground.now()[1].damp
    TS.delete_tournament_match(ground.db, first.id)             # an earlier result goes: the job is still done
    ground.db.commit()
    assert ground.now()[1].damp and G.board(ground.db, ground.tour, ground.team)["job"]["done"] == dict(slot=1, job="water")
    with pytest.raises(G.Refused, match="have done their job"):
        G.work(ground.db, ground.tour, ground.team, 0, "roll")
    TS.delete_tournament_match(ground.db, second.id)            # its own match goes, and the job with it
    ground.db.commit()
    assert not ground.db.query(TournamentGroundJob).count() and not any(p.wear or p.damp for p in ground.now())
    ground.play(third)
    assert G.board(ground.db, ground.tour, ground.team)["job"]["ready"] and not any(p.damp for p in ground.now())


def test_what_is_said_about_an_announced_match_is_what_was_announced(ground):
    ground.set()
    first, second, _third = ground.home()
    for game in (first, second):
        G.choose(ground.db, ground.tour, ground.team, game.id, 0)
    ground.db.expire_all()
    G.take(ground.db, ground.tour, first)
    ground.db.commit()
    ground.play(second)
    G.set_types(ground.db, ground.tour, ground.team, ["Bouncy", "Green", "Flat"], force=True)
    ground.db.expire_all()
    assert G.condition(ground.db, ground.tour, first) == ""             # told: fresh
    row = G.board(ground.db, ground.tour, ground.team)["matches"][0]
    assert (row["id"], row["locked"], row["type"]) == (first.id, True, "Dry")


def test_a_match_that_ended_meanwhile_keeps_its_record(ground):
    """Setup read the fixture as open; a simulation finished it before setup settled the pitch."""
    ground.set()
    game = ground.home()[0]
    TS.simulate_fixture(ground.db, game.id, rng=random.Random(3))
    ground.db.commit()
    record = (game.ground_wear, game.ground_damp, game.pitch_shown_at)
    assert game.ground_wear == 0 and ground.now()[0].wear > 0
    ground.db.execute(F.__table__.select())
    from sqlalchemy.orm.attributes import set_committed_value
    set_committed_value(game, "status", "scheduled")
    assert G.take(ground.db, ground.tour, game)["wear"] == 0
    ground.db.commit()
    assert (game.status, game.ground_wear, game.ground_damp, game.pitch_shown_at) == ("completed", *record)


def test_a_match_that_is_on_keeps_its_ground(ground):
    ground.set()
    game = ground.home()[0]
    G.take(ground.db, ground.tour, game)
    game.status = "live"
    ground.db.commit()
    other = game.team2_id if game.home_team_id == game.team1_id else game.team1_id
    for side in (other, None):
        with pytest.raises(ValueError, match="being played"):
            L.set_fixture_home(ground.db, game.id, side)
    assert game.ground_slot == 0 and game.pitch_type == "Dry"


def test_a_job_is_for_the_match_the_owner_was_looking_at(ground):
    ground.set()
    first, second, _third = ground.home()
    ground.play(first, datetime(2026, 1, 1))
    seen = G.board(ground.db, ground.tour, ground.team)["job"]["after"]
    ground.play(second, datetime(2026, 1, 2))
    with pytest.raises(G.Refused, match="have changed"):
        G.work(ground.db, ground.tour, ground.team, 0, "roll", after=seen)
    assert not ground.db.query(TournamentGroundJob).count()
    G.work(ground.db, ground.tour, ground.team, 0, "roll", after=second.id)


def test_a_match_that_ends_while_a_job_is_being_saved(ground, monkeypatch):
    ground.set()
    first, second, _third = ground.home()
    ground.play(first, datetime(2026, 1, 1))
    real = G.pitches

    def meanwhile(*asked):
        state = real(*asked)
        monkeypatch.setattr(G, "pitches", real)
        ground.play(second, datetime(2026, 1, 2))
        return state
    monkeypatch.setattr(G, "pitches", meanwhile)
    with pytest.raises(G.Refused, match="have changed"):
        G.work(ground.db, ground.tour, ground.team, 1, "water", after=first.id)
    assert not ground.db.query(TournamentGroundJob).count()


def test_every_result_of_a_message_can_wear_a_pitch(ground):
    ground.set()
    first, second, third = ground.home()
    for game in (first, second):
        G.choose(ground.db, ground.tour, ground.team, game.id, 0)
        ground.db.expire_all()
        ground.play(game)
    G.choose(ground.db, ground.tour, ground.team, third.id, 1)
    ground.db.expire_all()
    ground.play(third)
    worn = lambda *games: [(p.slot, G.level(p.wear)) for p in G.turned(ground.db, ground.tour, ground.team, games or None)]
    assert worn() == [] and worn(second, third) == [(0, "Worn")] and worn(third) == []
    from services.stats_hub import owner_news
    assert not ground.home() and "is now worn" in "".join(owner_news._ground(ground.db, ground.tour, ground.team, [second, third]))


def test_a_score_only_simulation_feels_the_pitch(ground, monkeypatch):
    ground.set()
    game = ground.home()[0]
    seen = []
    real = TS.simulated_scoreline
    monkeypatch.setattr(TS, "simulated_scoreline", lambda *a, run_factor=1.0, **k: seen.append(run_factor) or real(*a, run_factor=run_factor, **k))
    monkeypatch.setattr(G, "pitches", lambda *_a: [G.Pitch(i, k, 90, False, False, 3) for i, k in enumerate(THREE)])
    TS.simulate_fixture(ground.db, game.id, rng=random.Random(3))
    assert seen == [G.weight(dict(wear=90))] and seen[0] < 1


def test_the_captains_match_is_the_one_they_were_told_about(ground):
    ground.set()
    first = ground.home()[0]
    names = [ground.db.get(type(ground.team), i).name for i in (first.team1_id, first.team2_id)]
    draft = {}
    L.locked_pitch_for_pair(ground.db, ground.tour, *names, draft)
    assert draft["told_fixture_id"] == L.fixture_for_pair(ground.db, ground.tour.id, *names).id and draft["home_ground"]
