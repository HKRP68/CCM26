"""The pitch draft, new pitches for club money, and bigger stadiums."""
import asyncio
from collections import Counter
from datetime import datetime, timedelta
import random
import re
from types import SimpleNamespace as N
from unittest.mock import AsyncMock

import pytest

from test_club_coaches import clubs, next_season  # noqa: F401  (fixtures)
from test_team_sheet import empty, world  # noqa: F401
from test_team_sheet_hq import Asked
from handlers import stats_pitches as H
from models import TournamentClubDeal as Deal, TournamentMatch as F, TournamentPitchDraft as Draft, TournamentTeam
from services import club_business as Biz, club_coaches as C, home_ground as G, league_schedule_service as L, pitch_draft as P
from services.stats_hub import club, pitch_desk as D
from test_stats_hub import TOKEN, signed

LAKH, CR = C.LAKH, C.CRORE


@pytest.fixture
def grounds(clubs):  # noqa: F811
    """Four clubs with home grounds, before the pitch draft."""
    db, tour = clubs.db, clubs.tour
    tour.pitch_mode = "ground"
    db.commit()
    L.assign_fixture_venues(db, tour.id, overwrite=True)
    db.commit()
    clubs.pitch = lambda: (db.expire_all(), P.world(db, tour.id))[1]
    clubs.begin = lambda **more: P.start(tour, rng=random.Random(1), **more)
    clubs.three = lambda team=None: G.types(db.get(TournamentTeam, (team or clubs.team).id, populate_existing=True))

    def draft():
        """Everybody takes the first type there is."""
        clubs.begin()
        while (w := clubs.pitch()).draft.status == "live":
            up = P.on_turn(w)
            P.pick(tour, up, P.options(w, up)[0])

    def late():
        db.query(Draft).update(dict(ends_at=datetime.utcnow() - timedelta(seconds=1)))
        db.commit()
        assert P.tick(tour.id)
        return clubs.pitch()
    clubs.pitches, clubs.late = draft, late
    clubs.ends = lambda: C.finish(tour) if clubs.now().draft.status != "setup" else (clubs.start(), C.finish(tour))
    return clubs


def test_there_are_49_pitches_for_fifteen_teams():
    assert P.copies(15) == 7 and P.copies(15) * len(G.every_type()) == 49 and "Dead" not in G.every_type()
    assert all(P.copies(n) * 7 >= n * 3 for n in range(2, 40))


def test_who_picked_first_picks_last_here(grounds):
    tour = grounds.tour
    grounds.start()
    order = grounds.now().order
    with pytest.raises(P.Refused, match="coach draft first"):
        grounds.begin()
    C.finish(tour)
    grounds.begin()
    w = grounds.pitch()
    assert w.order == order[::-1] and [P.on_turn(w, n) for n in range(12)] == order[::-1] + order + order[::-1] and P.on_turn(w, 12) is None
    with pytest.raises(P.Refused, match="started already"):
        grounds.begin()


def test_everybody_gets_three_different_ones_and_no_type_runs_over(grounds):
    tour = grounds.tour
    grounds.begin()
    w = grounds.pitch()
    one, two = P.on_turn(w), P.on_turn(w, 1)
    assert set(w.left.values()) == {2}
    with pytest.raises(P.Refused, match="your turn"):
        P.pick(tour, two, "Green")
    for wrong in ("Dead", "Lava", None, 3, ["Green"]):
        with pytest.raises(P.Refused, match="one of the types"):
            P.pick(tour, one, wrong)
    this = P.token(w)
    P.pick(tour, one, "Green", turn=this)
    with pytest.raises(P.Refused, match="that pick is over"):
        P.pick(tour, one, "Dusty", turn=this)
    P.pick(tour, two, "Green")
    with pytest.raises(P.Refused, match="All Green pitches are gone"):
        P.pick(tour, P.on_turn(grounds.pitch()), "Green")
    while (w := grounds.pitch()).draft.status == "live":
        up = P.on_turn(w)
        for has in w.clubs[up].kinds:
            with pytest.raises(P.Refused, match="already"):
                P.pick(tour, up, has)
        P.pick(tour, up, P.options(w, up)[0])
    every = {t.id: grounds.three(t) for t in grounds.everyone}
    assert all(len(set(k)) == 3 for k in every.values()) and every[one][0] == "Green"
    assert max(Counter(k for kinds in every.values() for k in kinds).values()) <= 2 and sum(w.left.values()) == 14 - 12
    G.set_types(grounds.db, tour, grounds.team, ["Dusty", "Dry", "Flat"], force=True)       # an admin still can
    with pytest.raises(G.Refused, match="pitch draft"):
        G.set_types(grounds.db, tour, grounds.team, ["Dusty", "Dry", "Even"])


def test_nobody_is_stuck_when_all_that_is_left_is_what_they_have():
    """Six teams, three of each. Without looking ahead F would be left with nothing but what it has."""
    picks = dict(A=["Dusty", "Dry"], B=["Dry", "Green"], C=["Green", "Hard"], D=["Hard", "Even"], E=["Even", "Dusty"], F=["Bouncy", "Flat"])
    used = Counter(k for kinds in picks.values() for k in kinds)
    w = N(order=list("ABCDEF"), clubs={i: N(kinds=list(k)) for i, k in picks.items()}, left={k: 3 - used[k] for k in G.every_type()})
    for team, wanted in zip("ABCDE", ("Green", "Hard", "Even", "Dusty", "Dry")):
        can = P.options(w, team)
        kind = wanted if wanted in can else can[0]
        w.clubs[team].kinds.append(kind)
        w.left[kind] -= 1
    assert P.options(w, "F") and all(w.left[k] > 0 for k in P.options(w, "F"))


@pytest.mark.parametrize("teams", [2, 3, 4, 6, 7, 9, 13, 15])
def test_every_draft_can_be_finished_with_the_pitches_there_are(teams):
    for seed in range(6):
        rng = random.Random(seed)
        w = N(order=list(range(teams)), clubs={i: N(kinds=[]) for i in range(teams)}, left={k: P.copies(teams) for k in G.every_type()})
        taste = rng.sample(G.every_type(), 7)                                           # they all want the same ones
        for lap in range(3):
            for team in w.order[::-1 if lap % 2 else 1]:
                can = P.options(w, team)
                assert can
                kind = min(can, key=taste.index) if rng.random() < .7 else rng.choice(can)
                w.clubs[team].kinds.append(kind)
                w.left[kind] -= 1
        assert min(w.left.values()) >= 0 and all(len(set(c.kinds)) == 3 for c in w.clubs.values())


def test_the_time_and_teams_without_an_owner(grounds):
    db, tour = grounds.db, grounds.tour
    absent = grounds.everyone[0] if grounds.everyone[0].id != grounds.team.id else grounds.everyone[1]
    absent.owner_tg_id, absent.co_owner_ids = None, None
    absent.ground_pitches_json = '["Dead", "Bouncy", "Even"]'
    db.commit()
    if club.people(absent):
        pytest.skip("this team has other people")
    grounds.begin()
    while (w := grounds.pitch()).draft.status == "live":
        assert P.on_turn(w) != absent.id
        w = grounds.late()
    assert {e["w"] for e in w.log} == {"time", "auto"} and all(e["w"] == "auto" for e in w.log if e["t"] == absent.id)
    assert grounds.three(absent)[:2] == ["Bouncy", "Even"] and "Dead" not in grounds.three(absent)       # what they had, where it can be
    assert not P.tick(tour.id)


def test_pause_undo_and_an_early_end(grounds):
    tour = grounds.tour
    grounds.begin(seconds=100)
    first = P.on_turn(grounds.pitch())
    P.pick(tour, first, "Dusty")
    P.pause(tour)
    with pytest.raises(P.Refused, match="paused"):
        P.pick(tour, P.on_turn(grounds.pitch()), "Flat")
    assert not P.tick(tour.id)
    P.undo(tour)
    w = grounds.pitch()
    assert w.draft.turn == 0 and w.left["Dusty"] == 2 and w.draft.left == 100
    with pytest.raises(P.Refused, match="no pick"):
        P.undo(tour)
    P.resume(tour)
    P.pick(tour, first, "Flat")
    P.finish(tour)
    w = grounds.pitch()
    assert w.draft.status == "done" and grounds.three(N(id=first))[0] == "Flat" and all(len(set(grounds.three(t))) == 3 for t in grounds.everyone)
    P.undo(tour)                                                                        # nobody has played: all but the owner's pick is asked again
    assert grounds.pitch().draft.status == "paused" and grounds.pitch().draft.turn == 0
    P.resume(tour)
    P.finish(tour)
    old = grounds.pitch()
    grounds.begin()                                                                     # and it can be held again
    with pytest.raises(P.Refused, match="that pick is over"):
        P.pick(tour, P.on_turn(grounds.pitch()), "Even", turn=P.token(N(draft=N(created_at=old.draft.created_at, turn=0))))
    assert grounds.pitch().draft.turn == 0 and grounds.pitch().left["Flat"] == 2


def test_not_once_the_grounds_are_in_use(grounds):
    db, tour = grounds.db, grounds.tour
    grounds.pitches()
    game = grounds.play(home=True)
    game = db.query(F).filter(F.tournament_id == tour.id, F.status == "completed").first()
    assert game.ground_slot is not None
    with pytest.raises(P.Refused, match="played or announced"):
        grounds.begin()
    with pytest.raises(P.Refused, match="in use"):
        P.undo(tour)
    assert P.website(db, tour)["began"]
    tour.pitch_mode = "venue"
    db.commit()
    with pytest.raises(P.Refused, match="home grounds"):
        grounds.begin()


def test_a_home_match_waits_for_the_pitch_draft(grounds):
    from handlers import challenge
    db, tour, team = grounds.db, grounds.tour, grounds.team
    game = db.query(F).filter(F.tournament_id == tour.id, F.status == "scheduled", (F.team1_id == team.id) | (F.team2_id == team.id)).order_by(F.round_no, F.match_no).first()
    game.home_team_id, game.pitch_type, tour.schedule_generated = team.id, None, True
    db.commit()
    names = [db.get(TournamentTeam, i).name for i in (game.team1_id, game.team2_id)]
    with challenge_uses(db):
        assert challenge._fixture_block_reason(tour.id, *names) is None
        grounds.begin()
        for pause in (False, True):
            if pause:
                P.pause(tour)
            with pytest.raises(G.Refused, match="when the pitch draft is over"):
                G.take(db, tour, game)
            db.rollback()
            assert "pitch draft" in challenge._fixture_block_reason(tour.id, *names)
        P.finish(tour)
        db.expire_all()
        assert challenge._fixture_block_reason(tour.id, *names) is None
    assert G.take(db, tour, game)["type"] in grounds.three()


@pytest.fixture
def home_game(grounds):
    """The next match of the team, on its own ground: the row and the two names."""
    db, tour, team = grounds.db, grounds.tour, grounds.team
    game = db.query(F).filter(F.tournament_id == tour.id, F.status == "scheduled", (F.team1_id == team.id) | (F.team2_id == team.id)).order_by(F.round_no, F.match_no).first()
    game.home_team_id, game.pitch_type, tour.schedule_generated = team.id, None, True
    db.commit()
    return game, [db.get(TournamentTeam, i).name for i in (game.team1_id, game.team2_id)]


def test_a_pitch_draft_that_starts_while_two_teams_are_picked(grounds, home_game):
    """The teams were free to play when that was checked. The host is not asked for a pitch then: the match waits."""
    from unittest.mock import patch
    from handlers import challenge
    (_game, names), tour = home_game, grounds.tour
    said, key, lock = AsyncMock(), challenge._challenge_team_draft_key(77), challenge._challenge_draft_chat_key(-5)
    ctx = N(bot_data={key: dict(draft_id=77, chat_id=-5, host_tg_id=1, target_tg_id=2, league_name="Cup", teams=names, turn="target", host_team=names[0], host=dict(tg_id=1, name="A"),
                                target=dict(tg_id=2, name="B"), is_tournament=True, tournament_id=tour.id), lock: 77}, job_queue=None, bot=AsyncMock())
    query = N(data="cl_team_77_1", from_user=N(id=2), answer=AsyncMock(), edit_message_caption=AsyncMock(), edit_message_text=AsyncMock(), message=N(message_id=9, chat_id=-5, reply_text=said))
    free = challenge._fixture_block_reason

    def then_it_starts(*args):
        why = free(*args)
        grounds.begin()
        return why
    with challenge_uses(grounds.db), patch.object(challenge, "_fixture_block_reason", then_it_starts), patch.object(challenge, "_allowed_teams_for", return_value=None), \
            patch.object(challenge.R, "reply_rich", AsyncMock()) as picker:
        asyncio.run(challenge.challenge_team_callback(N(callback_query=query), ctx))
    assert not picker.await_count and "when the pitch draft is over" in said.await_args.args[0]
    assert key not in ctx.bot_data and lock not in ctx.bot_data                          # and both can set it up again later


def test_a_pitch_draft_that_starts_before_the_toss_is_over(grounds, home_game):
    from unittest.mock import patch
    import database
    from handlers import cipl_play
    from models import Match, User
    (game, names), db, tour = home_game, grounds.db, grounds.tour
    grounds.begin()
    db.add_all([User(id=901, telegram_id=9901, first_name="A"), User(id=902, telegram_id=9902, first_name="B")])
    db.commit()
    before = db.query(Match).count()
    draft = dict(draft_id=78, chat_id=-6, host_user_id=901, target_user_id=902, host_tg_id=9901, target_tg_id=9902, host_team=names[0], target_team=names[1], is_tournament=True, tournament_id=tour.id, turn="complete")
    said = AsyncMock()
    with patch.object(cipl_play, "get_session", database.get_session), patch.object(cipl_play, "build_xi_from_draft", return_value=[]), patch.object(cipl_play, "_injured_ids_for_draft", return_value=set()), \
            patch("handlers.challenge.refresh_challenge_xi_rules"), patch("services.challenge_squad.team_id_for_players", return_value=1):
        asyncio.run(cipl_play._launch_after_toss(N(bot_data={}, job_queue=None, bot=AsyncMock()), N(answer=said), draft, 78, "bat", "host"))
    db.expire_all()
    assert "when the pitch draft is over" in said.await_args.args[0]
    assert db.get(F, game.id).status == "scheduled" and db.query(Match).count() == before and not draft.get("reserved_fixture_id") and not draft["launch_in_progress"]


def challenge_uses(db):
    from unittest.mock import patch
    import database
    return patch("handlers.challenge.get_session", database.get_session)


def test_a_removed_team_is_passed_over(grounds):
    db, tour = grounds.db, grounds.tour
    grounds.begin()
    w = grounds.pitch()
    gone = P.on_turn(w)
    db.delete(db.get(TournamentTeam, gone))
    db.commit()
    assert P.on_turn(grounds.pitch()) is None and P.tick(tour.id)
    assert P.on_turn(grounds.pitch()) == w.order[1]
    P.finish(tour)
    assert grounds.pitch().draft.status == "done"


# ── A new pitch ──────────────────────────────────────────────────────

def spare(s, n=0):
    kinds = s.three()
    return [k for k, left in s.pitch().left.items() if left > 0 and k not in kinds][n]


def test_a_new_pitch_costs_money_and_is_fresh(grounds):
    s, db, tour = grounds, grounds.db, grounds.tour
    s.pitches()
    s.ends()
    s.play(home=True)
    slot = next(p.slot for p in G.pitches(db, tour, s.team) if p.wear)
    G.work(db, tour, s.team, slot, "water")
    db.expire_all()
    was, purse, kind, old = G.pitches(db, tour, s.team), s.club().purse, spare(s), s.three()[slot]
    left = s.pitch().left
    for wrong, why in (((9, kind), "pitch 1, 2 or 3"), ((slot, old), "already"), ((slot, "Dead"), "one of the types"), ((slot, None), "one of the types")):
        with pytest.raises(P.Refused, match=why):
            P.relay(tour, s.team.id, *wrong)
    with pytest.raises(P.Refused, match="costs 50 lakh now"):
        P.relay(tour, s.team.id, slot, kind, cost=CR)
    P.relay(tour, s.team.id, slot, kind, cost=50 * LAKH, by=s.owner, only=s.owner)
    db.expire_all()
    now = G.pitches(db, tour, s.team)
    assert now[slot] == G.Pitch(slot, kind, 0, False, False, 0) and was[slot].wear and [now[i] for i in range(3) if i != slot] == [was[i] for i in range(3) if i != slot]
    assert s.club().purse == purse - 50 * LAKH and s.pitch().left[kind] == left[kind] - 1 and s.pitch().left[old] == left[old] + 1
    book = C.desk(db, tour, s.team)["mine"]["book"]
    assert any(row["what"] == "pitch" and row["amount"] == -50 * LAKH and kind in str(row) for row in book)
    s.play(home=True)                                                                   # and it wears like any other
    assert sum(p.uses for p in G.pitches(db, tour, s.team)) == 1
    with pytest.raises(P.Refused, match="costs 1 Cr now"):
        P.relay(tour, s.team.id, 0, spare(s), cost=50 * LAKH)
    P.relay(tour, s.team.id, 0, spare(s))
    with pytest.raises(P.Refused, match="the most"):
        P.relay(tour, s.team.id, 1, spare(s))
    assert P.new_pitch(db, tour, s.team)["no"] and G.turned(db, tour, s.team) is not None


def test_what_was_played_on_the_old_pitch_stays_what_it_was(grounds):
    """The news about a pitch that wore out can come after it was replaced."""
    assert G.fold(["Flat", "Green", "Even"], [0, 0], {}, were=["Dry", "Dry"])[0].wear == G.fold(["Dry", "Green", "Even"], [0, 0], {})[0].wear
    s, db, tour = grounds, grounds.db, grounds.tour
    s.pitches()
    s.ends()
    G.set_types(db, tour, s.team, ["Dry", "Green", "Even"], force=True)
    for _ in range(2):
        game = db.query(F).filter(F.tournament_id == tour.id, F.status == "scheduled", (F.team1_id == s.team.id) | (F.team2_id == s.team.id)).order_by(F.id).first()
        game.home_team_id, game.ground_slot, game.pitch_type = s.team.id, 0, "Dry"
        db.commit()
        G.take(db, tour, game)
        game.status, game.completed_at, game.inn1_balls = "completed", datetime.utcnow(), 120
        db.commit()
    was = G.turned(db, tour, s.team)
    assert [(p.slot, p.type) for p in was] == [(0, "Dry")]
    P.relay(tour, s.team.id, 0, spare(s))
    db.expire_all()
    assert G.turned(db, tour, s.team) == was and G.pitches(db, tour, s.team)[0].wear == 0


def test_a_pitch_that_is_in_use_stays(grounds):
    s, db, tour = grounds, grounds.db, grounds.tour
    s.pitches()
    s.ends()
    with pytest.raises(P.Refused):                                                      # not somebody else's
        P.relay(tour, s.team.id, 0, spare(s), only=s.rival)
    game = G._next(db, tour, s.team)
    if not game:
        game = [db.query(F).filter(F.tournament_id == tour.id, F.status == "scheduled", (F.team1_id == s.team.id) | (F.team2_id == s.team.id)).first()]
        game[0].home_team_id = s.team.id
        db.commit()
    game = game[0]
    G.choose(db, tour, s.team, game.id, 1)
    kind = spare(s)
    P.relay(tour, s.team.id, 1, kind)
    db.expire_all()
    assert game.pitch_type == kind and game.ground_slot == 1                            # the choice is about the new one
    G.take(db, tour, game)
    db.commit()
    with pytest.raises(P.Refused, match="Both captains"):
        P.relay(tour, s.team.id, 1, spare(s))
    game.status = "live"
    db.commit()
    with pytest.raises(P.Refused, match="being played"):
        P.relay(tour, s.team.id, 0, spare(s))


def test_no_money_no_pitch_and_no_type_that_others_have(grounds):
    s, db, tour = grounds, grounds.db, grounds.tour
    s.pitches()
    with pytest.raises(P.Refused, match="Wait until"):
        s.start()
        P.relay(tour, s.team.id, 0, spare(s))
    C.finish(tour)
    gone = next((k for k, n in s.pitch().left.items() if n == 0 and k not in s.three()), None)
    if gone:
        with pytest.raises(P.Refused, match="other teams"):
            P.relay(tour, s.team.id, 0, gone)
    C.settings(tour, grant=0, seconds=90, purses={t.id: 0 for t in s.everyone})
    with pytest.raises(P.Refused, match="you have 0"):
        P.relay(tour, s.team.id, 0, spare(s))
    assert "you have 0" in P.new_pitch(db, tour, s.team)["no"]


# ── More seats ───────────────────────────────────────────────────────

def test_a_new_stand(grounds):
    s, db, tour = grounds, grounds.db, grounds.tour
    purse, value = s.club().purse, Biz.value(s.club())
    assert C.add_seats(tour, s.team.id, seats=40_000) == 45_000
    assert s.club().purse == purse - 40 * LAKH and Biz.value(s.club()) == value
    with pytest.raises(C.Refused, match="by now"):
        C.add_seats(tour, s.team.id, seats=40_000)                                      # the second tap
    s.start()
    with pytest.raises(C.Refused, match="draft is over"):
        C.add_seats(tour, s.team.id)
    C.finish(tour)
    for _ in range(3):
        C.add_seats(tour, s.team.id)
    with pytest.raises(C.Refused, match="as big as"):
        C.add_seats(tour, s.team.id)
    assert C.crowd(0, 100, seats=60_000) == round(C.crowd(0, 100) * 1.5) and C.desk(db, tour, s.team)["mine"]["seats"]["now"] == 60_000
    s.play(home=True)
    assert s.club().gate["crowd"] > C.crowd(0, 100)


def test_the_stand_is_there_next_season(next_season):  # noqa: F811
    clubs = next_season
    C.add_seats(clubs.tour, clubs.team.id)
    clubs.start()
    C.finish(clubs.tour)
    new, _teams = clubs.go("Alpha")
    C.open_for(clubs.db, new)
    clubs.db.commit()
    w = C.world(clubs.db, new.id)
    mine = next(c for c in w.clubs.values() if c.team.name == clubs.team.name)
    assert mine.seats == 45_000 and mine.purse == mine.opening and not any("stand" in str(b).lower() for b in mine.book)


# ── In the chat and the app ──────────────────────────────────────────

def test_the_posts_and_the_buttons(grounds):
    s, db, tour = grounds, grounds.db, grounds.tour
    tour.announce_chat_id = "-1005"
    db.commit()
    bot = N(send_message=AsyncMock(), send_photo=AsyncMock(), username="hq")
    desk, context = D.PitchDesk(("group",)), N(bot=bot, application=N(bot_data=dict(stats_site="https://hq.example")))
    asyncio.run(desk.look(context))
    bot.send_message.assert_not_awaited()
    s.begin()

    def told():
        asyncio.run(desk.look(context))
        said = [(c.args[0], c.args[1], c.kwargs.get("reply_markup")) for c in bot.send_message.await_args_list] + [(c.args[0], c.kwargs["caption"], None) for c in bot.send_photo.await_args_list]
        bot.send_message.reset_mock()
        bot.send_photo.reset_mock()
        return [m for m in said if m[0] == -1005], [m for m in said if m[0] != -1005]
    group, private = told()
    first = P.on_turn(s.pitch())
    buyer = club.people(db.get(TournamentTeam, first))[0]
    assert len(group) == 1 and "The pitch draft is on" in group[0][1] and "Green (2)" in str(group[0][2]) and private and "pick a pitch" in private[0][1]
    assert told() == ([], [])

    def press(who, rows, words):
        data = next(b.callback_data for row in rows for b in row if b.callback_data and words in b.text)
        assert re.fullmatch(H.PRESS, data)
        asked = Asked(who, data=data)
        asked.query.message.reply_markup = N(inline_keyboard=[])
        asked.query.edit_message_reply_markup = AsyncMock()
        asyncio.run(H.pressed(asked.update, asked.context))
        db.expire_all()
        drawn = asked.query.edit_message_reply_markup.await_args
        return asked.query.answer.await_args.args[0], drawn and drawn.args[0] and drawn.args[0].inline_keyboard
    rows = H.turn_rows(s.pitch())
    assert "turn" in press(987654321, rows, "Green")[0]
    said, sure = press(buyer, rows, "Green")
    assert "fast bowlers" in said and not s.pitch().log                                 # one tap takes nothing
    assert "yours" in press(buyer, sure, "Take Green")[0] and s.pitch().clubs[first].kinds == ["Green"]
    assert "over" in press(buyer, sure, "Take Green")[0]
    group, _ = told()
    assert "take <b>Green</b>" in group[0][1]
    P.pause(tour)
    assert "paused" in told()[0][0][1]
    P.undo(tour)
    assert "taken back" in told()[0][0][1]
    P.resume(tour)
    assert "goes on" in told()[0][0][1]
    P.pick(tour, first, "Green")
    assert "take <b>Green</b>" in told()[0][0][1]
    P.undo(tour)                                                                        # and another one, before anybody looked
    P.resume(tour)
    P.pick(tour, first, "Dry")
    group, _ = told()
    assert "taken back" in group[0][1] and "take <b>Dry</b>" in group[0][1] and "take <b>Green</b>" not in group[0][1]
    assert told() == ([], [])
    P.finish(tour)
    group, _ = told()
    assert "is over" in group[0][1] and group[0][2] is None                             # with the picture


def test_the_app(grounds):
    from services.stats_hub.web import create_app
    s, db, tour = grounds, grounds.db, grounds.tour
    web = create_app(TOKEN).test_client()
    mine = f"/api/me/ground/{tour.id}/{s.team.id}"

    def post(body, who=None):
        reply = web.post(mine, headers={"Authorization": "tma " + signed(who or s.owner, TOKEN)}, json=body)
        db.expire_all()
        return reply
    assert web.get(f"/api/t/{tour.id}/pitches").status_code == 404 and post(dict(pick="Green")).status_code == 400
    s.begin()
    while P.on_turn(s.pitch()) != s.team.id:
        s.late()
    seen = web.get(f"/api/t/{tour.id}/pitches").json
    assert seen["turn"]["team"] == s.team.id and len(seen["types"]) == 7
    assert post(dict(pick="Flat", turn=seen["turn"]["no"]), s.rival).status_code == 403
    done = post(dict(pick=seen["turn"]["can"][0], turn=seen["turn"]["no"]))
    assert done.status_code == 200 and done.json["state"]["state"] == "draft" and done.json["draft"] == "live" and done.json["new"] is None
    assert post(dict(types=["Dry", "Flat", "Even"])).status_code == 400
    P.finish(tour)
    s.ends()
    ground = web.get(mine, headers={"Authorization": "tma " + signed(s.owner, TOKEN)}).json
    assert ground["new"]["price"] == 50 * LAKH and not ground["open"] and ground["new"]["types"]
    kind = ground["new"]["types"][0]["name"]
    assert post(dict(new=kind, slot=2, cost=50 * LAKH)).json["pitches"][2]["type"] == kind
    coaches = f"/api/me/coaches/{tour.id}/{s.team.id}"
    built = web.post(coaches, headers={"Authorization": "tma " + signed(s.owner, TOKEN)}, json=dict(do="seats", seats=40_000))
    assert built.status_code == 200 and built.json["mine"]["seats"]["now"] == 45_000


def test_the_website(grounds):
    db, tour = grounds.db, grounds.tour
    assert P.website(db, tour)["draft"] is None
    for wrong in (dict(do="start", seconds="5"), dict(do="fly"), dict(do="pause")):
        with pytest.raises(P.Refused):
            P.from_website(tour, wrong)
    assert "started" in P.from_website(tour, dict(do="start", seconds="60"))
    shown = P.website(db, tour)
    assert shown["up"] and shown["draft"].status == "live"
    for do in ("pause", "resume", "finish"):
        assert P.from_website(tour, dict(do=do))
    db.expire_all()
    assert P.website(db, tour)["draft"].status == "done"
