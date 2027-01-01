"""Team sheets: named before the match, five Impact options, no picking after the toss."""
import asyncio
import json
import os
import shutil
import sys
from types import SimpleNamespace

os.environ.setdefault("BOT_TOKEN", "1:x")
os.environ.setdefault("DATABASE_URL", "sqlite://")
import database
import models  # noqa: F401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from _tour_fixture import FourTeamCase
from handlers import challenge as C, named_teams as N
from models import ChallengeLeague, ChallengePlayer, Tournament, TournamentInjury, TournamentTeamSheet
from services import injury_service, team_sheet as T, xi_memory_service as memory, xi_rules as R
from services.stats_hub import shared_commands

#: name -> (role, rating, batting, bowling, overseas)
SQUAD = [("Keeper", "Wicket Keeper", 88, 88, 5, 0), ("Second Keeper", "Wicket Keeper", 70, 70, 5, 0),
         *((f"Bat {n}", "Batsman", 90 - n, 90 - n, 10, n in (1, 2)) for n in range(1, 8)),
         *((f"Round {n}", "All-rounder", 85 - n, 80 - n, 82 - n, n == 1) for n in range(1, 4)),
         *((f"Bowl {n}", "Bowler", 89 - n, 20, 89 - n, n in (1, 2)) for n in range(1, 8))]


def squad(db, tt, prefix=""):
    rows = [ChallengePlayer(team_id=tt.challenge_team_id, name=prefix + name, sort_order=n, is_overseas=bool(away),
                            details_json=json.dumps(dict(category=role, rating=rating, bat_rating=bat, bowl_rating=bowl)))
            for n, (name, role, rating, bat, bowl, away) in enumerate(SQUAD)]
    db.add_all(rows)
    db.commit()
    return {p.name.removeprefix(prefix): p for p in rows}


ELEVEN = ["Keeper", "Bat 1", "Bat 2", "Bat 3", "Bat 4", "Round 1", "Round 2", "Bowl 1", "Bowl 3", "Bowl 4", "Bowl 5"]
FIVE = ["Bat 5", "Bat 6", "Bowl 6", "Round 3", "Second Keeper"]


class World:
    """One tournament of four sides with real squads."""
    def __init__(self):
        self.case = FourTeamCase()
        self.case.setUp()
        self.db, self.tour = self.case.session, self.case.tour
        league = self.db.get(ChallengeLeague, self.tour.league_id)
        league.min_overseas, league.max_overseas, league.match_format = 0, 4, "T20"
        self.tour.injuries_enabled = True
        self.db.commit()
        self.teams = [self.case.teams[n] for n in ("Alpha", "Bravo")]
        self.team = self.teams[0]
        self.men, self.foes = squad(self.db, self.teams[0]), squad(self.db, self.teams[1], "B ")
        self.owner, self.rival = (self.case.owners[n].telegram_id for n in ("Alpha", "Bravo"))

    def ids(self, names, men=None):
        return [(men or self.men)[n].id for n in names]

    def save(self, xi=ELEVEN, impact=FIVE, **more):
        T.save(self.db, self.tour, self.team, self.ids(xi), self.ids(impact), by=self.owner, **more)
        self.db.expire_all()

    def named(self, **more):
        found = T.named(self.db, self.tour, self.team, **more)
        return found and dict(found, xi=[p.name for p in found["xi"]], impact=[p.name for p in found["impact"]])

    def hurt(self, name, matches=2):
        self.db.add(TournamentInjury(tournament_id=self.tour.id, tournament_team_id=self.team.id, player_name=name, roster_id=self.men[name].id,
                                     injury_type="Side strain", severity="minor", matches_out=matches, matches_remaining=matches))
        self.db.commit()


@pytest.fixture(scope="module")
def empty(tmp_path_factory):
    """The tables, made once and copied for each test."""
    path = tmp_path_factory.mktemp("sheets") / "empty.db"
    engine = create_engine(f"sqlite:///{path}")
    database.Base.metadata.create_all(engine)
    engine.dispose()
    return path


@pytest.fixture
def world(monkeypatch, tmp_path, empty):
    engine = create_engine(f"sqlite:///{shutil.copy(empty, tmp_path)}", connect_args={"check_same_thread": False})
    factory = sessionmaker(bind=engine)
    for name, value in dict(engine=engine, SessionLocal=factory, get_session=factory).items():
        monkeypatch.setattr(database, name, value)
    world = World()
    yield world
    world.case.tearDown()
    engine.dispose()


# ── Saving ───────────────────────────────────────────────────────────

def test_a_saved_team_is_the_team_that_plays_in_that_order(world):
    world.save()
    assert world.named() == dict(xi=ELEVEN, impact=FIVE, how="saved", changes=[])
    order = ELEVEN[::-1]
    world.save(order)
    assert world.named()["xi"] == order and world.db.query(TournamentTeamSheet).count() == 1


def test_a_second_sheet_for_bowling_first(world):
    world.save()
    other = ["Bowl 6" if n == "Bat 4" else n for n in ELEVEN]
    world.save(other, ["Bat 4", "Bat 5", "Bat 6", "Round 3", "Bowl 7"], plan=T.BOWL)
    assert world.named()["xi"] == ELEVEN and world.named(bowling_first=True)["xi"] == other
    T.clear(world.team.id, T.BOWL)
    world.db.expire_all()
    assert world.named(bowling_first=True)["xi"] == ELEVEN


@pytest.mark.parametrize("xi, impact, reason", [
    (ELEVEN[:10], FIVE, "You have 10"),
    (ELEVEN, FIVE[:4], "exactly 5 Impact"),
    (ELEVEN, [*FIVE[:4], "Keeper"], "only once"),
    ([ELEVEN[1], *ELEVEN[1:]], FIVE, "only once"),
    (["Bat 5", *ELEVEN[1:]], ["Keeper", *FIVE[1:]], "Wicket Keeper"),
    ([*ELEVEN[:7], "Bat 5", "Bat 6", "Bowl 4", "Bowl 5"], ["Bowl 1", "Bowl 3", "Bowl 6", "Round 3", "Bat 7"], "Bowling Option"),
    ([*ELEVEN[:8], "Bowl 2", *ELEVEN[9:]], ["Bowl 3", *FIVE[1:]], "verseas"),
])
def test_a_sheet_that_breaks_a_rule_is_refused_with_the_reason(world, xi, impact, reason):
    with pytest.raises(T.Refused, match=reason):
        world.save(xi, impact)
    assert world.db.query(TournamentTeamSheet).count() == 0


def test_nobody_from_another_squad_nobody_injured_and_no_nonsense(world):
    with pytest.raises(T.Refused, match="no longer in your squad"):
        T.save(world.db, world.tour, world.team, [*world.ids(ELEVEN[:10]), world.foes["Bowl 5"].id], world.ids(FIVE))
    with pytest.raises(T.Refused, match="could not be read"):
        T.save(world.db, world.tour, world.team, ["x"] * 11, [])
    with pytest.raises(T.Refused, match="Bat First XI or the Bowl First XI"):
        world.save(plan="other")
    world.hurt("Bat 1")
    with pytest.raises(T.Refused, match="Injured: Bat 1"):
        world.save()


def test_a_finished_or_switched_off_tournament_takes_no_sheets(world):
    world.tour.team_sheets_enabled = False
    world.db.commit()
    assert T.board(world.db, world.tour, world.team) is None and T.standing(world.db, world.tour, world.team) is None
    with pytest.raises(T.Refused):
        world.save()


def test_one_day_matches_have_no_impact_options(world):
    world.tour.overs = 50
    world.db.commit()
    assert T.board(world.db, world.tour, world.team)["options"] == 0
    world.save(impact=[])
    assert world.named()["impact"] == []


# ── The side that plays ──────────────────────────────────────────────

def test_an_injured_player_is_replaced_from_the_options_by_role(world):
    world.save()
    world.hurt("Bowl 3")
    found = world.named()
    assert found["changes"] == [("Bowl 3", "Bowl 6")] and found["xi"].index("Bowl 6") == ELEVEN.index("Bowl 3")
    assert len(found["impact"]) == 5 and found["impact"][:4] == ["Bat 5", "Bat 6", "Round 3", "Second Keeper"]
    assert "Bowl 3" not in found["impact"]
    assert T.standing(world.db, world.tour, world.team)[0] == "fix"


def test_the_stand_in_keeps_the_eleven_legal(world):
    world.save()
    world.hurt("Keeper")
    found = world.named()
    assert found["changes"] == [("Keeper", "Second Keeper")]
    assert R.validate_challenge_xi(T.named(world.db, world.tour, world.team)["xi"], 0, 4)[0]


def test_a_player_who_left_the_squad_is_replaced_too(world):
    world.save()
    world.men["Bat 4"].team_id = world.teams[1].challenge_team_id
    world.db.commit()
    assert world.named()["changes"] == [("A player who left", "Bat 5")]


def test_without_a_sheet_the_last_eleven_plays_and_without_that_the_best(world):
    last = world.ids(ELEVEN[::-1])
    assert world.named(last=last)["how"] == "last" and world.named(last=last)["xi"] == ELEVEN[::-1]
    found = world.named()
    assert found["how"] == "best" and len(found["xi"]) == 11 and len(set(found["impact"]) - set(found["xi"])) == 5
    assert R.validate_challenge_xi(T.named(world.db, world.tour, world.team)["xi"], 0, 4)[0]


def test_rules_that_changed_since_do_not_field_an_illegal_side(world):
    world.save()
    world.db.get(ChallengeLeague, world.tour.league_id).max_overseas = 1
    world.db.commit()
    assert world.named()["how"] == "best"


def test_a_squad_too_small_for_an_eleven_gives_nothing(world):
    for name in list(world.men)[10:]:
        world.db.delete(world.men[name])
    world.db.commit()
    assert world.named() is None


def test_the_editors_board(world):
    world.save()
    world.hurt("Bat 7")
    board = T.board(world.db, world.tour, world.team)
    assert board["options"] == 5 and board["rules"]["overseas"] == [0, 4]
    assert board["saved"]["main"]["xi"] == world.ids(ELEVEN) and board["saved"]["main"]["problem"] is None
    assert next(p for p in board["players"] if p["name"] == "Bat 7")["hurt"] == 2
    T.save(world.db, world.tour, world.team, board["best"]["xi"], board["best"]["impact"])
    json.dumps(board)


# ── In the match ─────────────────────────────────────────────────────

class Chat:
    """A chat that keeps what the bot sends."""
    def __init__(self):
        self.photos, self.words, self.edits, self.lists = [], [], [], []

    async def send_photo(self, chat_id, photo, caption=None, **more):
        self.photos.append((photo.read(), caption))
        return SimpleNamespace(message_id=5)

    async def send_message(self, chat, words, **more):
        if "Change your XI" in words:                                       # the list of everybody
            self.lists.append((None, words))
            return SimpleNamespace(message_id=7)
        self.words.append(words)
        return SimpleNamespace(message_id=6)

    async def edit_message_media(self, media, chat_id=None, message_id=None, **more):
        self.edits.append((message_id, media.caption))

    async def edit_message_text(self, words, chat_id=None, message_id=None, **more):
        (self.lists if message_id == 7 else self.edits).append((message_id, words))


@pytest.fixture
def match(world, monkeypatch):
    """Alpha (host) meets Bravo, the pitch is chosen and the toss is next."""
    monkeypatch.setattr(C, "get_session", database.get_session)
    monkeypatch.setattr(memory, "get_session", database.get_session)
    monkeypatch.setattr(shared_commands, "running", lambda: dict(id=1, name="HQBot", all=False))
    world.db.query(Tournament).update({"special_graphics_enabled": False})
    world.db.commit()
    a, b = world.teams
    world.draft = dict(draft_id=1, chat_id=-5, turn="complete", mode="ipl", is_tournament=True, tournament_id=world.tour.id, pitch_type="Green", stadium="Eden Gardens",
                       host_team="Alpha", target_team="Bravo", host_team_id=a.challenge_team_id, target_team_id=b.challenge_team_id,
                       host_tg_id=world.owner, target_tg_id=world.rival, host_user_id=1, target_user_id=2,
                       host=dict(tg_id=world.owner, name="Asha"), target=dict(tg_id=world.rival, name="Ravi"))
    world.bot = Chat()
    world.context = SimpleNamespace(bot=world.bot, bot_data={C._challenge_team_draft_key(1): world.draft}, job_queue=None)
    world.said = []

    async def reply(words, **more):
        world.said.append((words, more.get("reply_markup")))
        return SimpleNamespace(message_id=9)
    world.message = SimpleNamespace(reply_text=reply, chat=SimpleNamespace(id=-5), chat_id=-5, message_id=4, get_bot=lambda: world.bot)

    async def rich(message, blocks, words, reply_markup=None, **more):
        return await reply(words, reply_markup=reply_markup)
    monkeypatch.setattr(C.R, "reply_rich", rich)

    def play(winner="host", decision="bat"):
        world.draft.update(toss_winner_side=winner, toss_decision=decision)

        async def go():
            await C._send_toss_prompt(world.context, world.draft, world.message)
            await C._after_toss_decided(world.context, world.draft, 1, world.message, decision)
        asyncio.run(go())
        return world.draft
    world.play = play
    return world


def test_after_the_toss_nobody_picks_the_teams_are_posted_and_the_host_can_start(match):
    match.save()
    draft = match.play()
    assert C._challenge_xi_ready(draft) and draft["xi_selections"]["host"]["player_ids"] == match.ids(ELEVEN)
    assert draft["xi_selections"]["host"]["impact_ids"] == match.ids(FIVE)
    picture, caption = match.bot.photos[0]
    assert picture[:2] == b"\xff\xd8" and "Bravo</b> saved no team that can play" in caption and "Alpha</b> saved" not in caption
    alpha, bravo = caption.split("<blockquote expandable>")[1:]             # both teams, folded until a tap
    assert alpha.startswith("<b>Alpha</b>\n1. Keeper\n") and "11. " in alpha and "Impact options: 12. Bat 5, 13. Bat 6" in alpha and bravo.startswith("<b>Bravo</b>\n1. ")
    assert caption.count("</blockquote>") == 2 and N._shown(caption) <= 1024
    toss, ready = match.said
    (_new, listed), = match.bot.lists                                       # everybody with a number, both teams
    assert "1. Keeper (Wicket Keeper · 88)" in listed and "12. Bat 5 (" in listed and "17. Bat 7 (" in listed and "19. Bowl 7 (" in listed and "B Bat 1" in listed
    assert all(name in listed for name, *_rest in SQUAD) and not match.bot.words
    assert "Alpha: team saved" in toss[0] and "Bravo: no team saved" in toss[0] and "pick your" not in toss[0]
    assert toss[1].inline_keyboard[-1][0].url == "https://t.me/HQBot?start=teamsheet"
    assert "MATCH READY" in ready[0] and ready[1].inline_keyboard[0][0].callback_data == "cl_start_1"
    assert not any("cl_xi_" in str(b.callback_data) for _w, k in match.said for row in k.inline_keyboard for b in row)


@pytest.mark.parametrize("winner, decision, plan", [("host", "bat", "main"), ("host", "bowl", "bowl"), ("target", "bat", "bowl"), ("target", "bowl", "main")])
def test_the_right_sheet_for_batting_or_bowling_first(match, winner, decision, plan):
    other = ["Bowl 6" if n == "Bat 4" else n for n in ELEVEN]
    match.save()
    match.save(other, ["Bat 4", "Bat 5", "Bat 6", "Round 3", "Bowl 7"], plan=T.BOWL)
    assert match.play(winner, decision)["xi_selections"]["host"]["player_ids"] == match.ids(ELEVEN if plan == "main" else other)


def test_the_captain_is_told_who_came_in_for_an_injured_player(match):
    match.save()
    match.hurt("Bowl 3")
    match.play()
    assert "Alpha</b>: Bowl 6 for Bowl 3" in match.bot.photos[0][1] and "needs a change" in match.said[0][0]


def test_a_caption_that_is_too_long_drops_the_options_and_then_the_teams():
    def under(name, options=5):
        sides = {k: dict(team=SimpleNamespace(name=k), xi=[SimpleNamespace(name=name)] * 11, impact=[SimpleNamespace(name=name)] * options) for k in ("A & B", "C")}
        return N._under("📋 <b>Playing XIs</b>", sides)
    short, longer, longest = under("Rassie <Dussen>"), under("x" * 30), under("x" * 60)
    assert "Impact options" in short and "<b>A &amp; B</b>" in short and "Rassie &lt;Dussen&gt;" in short
    assert "Impact options" not in longer and longer.count("11. ") == 2 and longest == "📋 <b>Playing XIs</b>"
    assert all(N._shown(c) <= 1024 for c in (short, longer, longest)) and N._shown("<b>📋 &amp;</b>") == 4


def test_when_the_picture_fails_the_teams_go_out_in_words(match, monkeypatch):
    from services.s7 import lineups
    match.save()
    monkeypatch.setattr(lineups, "draw", lambda view: 1 / 0)
    match.play()
    assert not match.bot.photos and "1. Keeper" in match.bot.words[0] and "Impact options: 12. Bat 5, 13. Bat 6" in match.bot.words[0]
    assert "MATCH READY" in match.said[-1][0]


def test_without_stats_hq_a_side_that_saved_nothing_picks_in_the_chat(match, monkeypatch):
    monkeypatch.setattr(shared_commands, "running", lambda: None)
    match.save()
    draft = match.play()
    assert "named_teams" not in draft and not match.bot.photos and "pick your Playing XIs" in match.said[0][0]
    assert any("cl_xi_1_host" == b.callback_data for row in match.said[1][1].inline_keyboard for b in row)


@pytest.mark.parametrize("change", [dict(is_tournament=False), dict(vs_bot=True), dict(mode="cdraft"), dict(standalone_super_over=True)])
def test_other_matches_keep_picking_after_the_toss(match, change):
    assert N.meant_for(match.draft)
    assert not N.meant_for({**match.draft, **change})


def test_the_switch_on_the_website_brings_the_old_way_back(match):
    match.save()
    match.tour.team_sheets_enabled = False
    match.db.commit()
    draft = match.play()
    assert not match.bot.photos and not C._challenge_xi_ready(draft)


def change(match, *texts, person=None):
    """Send /change, one after the other, and let the picture be drawn. Returns the last answer."""
    match.context.bot_data[C._challenge_draft_chat_key(-5)] = 1

    async def go():
        for text in texts:
            match.message.text, match.context.args = f"/change {text}", text.split()
            update = SimpleNamespace(effective_message=match.message, effective_chat=SimpleNamespace(id=-5), effective_user=SimpleNamespace(id=person or match.owner))
            await C.challenge_change_handler(update, match.context)
        while N._waiting:
            await asyncio.gather(*N._waiting)
    asyncio.run(go())
    return match.said[-1][0]


def test_change_works_until_the_match_starts_and_the_picture_follows(match, monkeypatch):
    kept = []
    monkeypatch.setattr(C, "save_last_xi", lambda tg, team, ids: kept.append(list(ids)))
    match.save()
    match.draft["named_teams"] = True
    assert "/teamsheet" in change(match, "2 13")                            # before the toss nobody is named yet
    match.play()
    assert "/change" in match.said[-1][0]                                   # said on the Match Ready card
    host = match.draft["xi_selections"]["host"]
    listed = change(match, "")
    assert "2. Bat 1 ✈️ (Batsman · 89)\n" in listed and "12. Bat 5 (" in listed and "16. Second Keeper (" in listed and "19. Bowl 7 (" in listed and "Bravo" not in listed and not match.bot.edits
    said = change(match, "2 13")
    now = ["Keeper", "Bat 6", *ELEVEN[2:]]
    assert "Bat 6 in, Bat 1 out" in said and host["player_ids"] == match.ids(now) == kept[-1]
    assert host["impact_ids"] == match.ids(["Bat 5", "Bat 1", *FIVE[2:]])   # the two changed places
    (where, caption), = match.bot.edits
    assert where == 5 and len(match.bot.photos) == 1                        # the same message, no second picture
    assert "2. Bat 6\n" in caption and "13. Bat 1" in caption and "Alpha</b> changed after the toss: Bat 6 for Bat 1" in caption
    where, listed = match.bot.lists[-1]
    assert where == 7 and len([w for w, _t in match.bot.lists if w is None]) == 1 and "2. Bat 6 (" in listed and "13. Bat 1 ✈️ (" in listed    # the list too, in its place
    change(match, "1 3")
    assert host["player_ids"][:3] == match.ids(["Bat 2", "Bat 6", "Keeper"]) and "new batting order" in match.bot.edits[-1][1]
    # Back as it was: nothing is left to say.
    change(match, "1 3")
    change(match, "2 13")
    assert host["player_ids"] == match.ids(ELEVEN) and "changed after" not in match.bot.edits[-1][1]
    # The other captain changes only the other team.
    before = list(match.draft["xi_selections"]["target"]["player_ids"])
    change(match, "1 2", person=match.rival)
    assert match.draft["xi_selections"]["target"]["player_ids"] == [before[1], before[0], *before[2:]] and host["player_ids"] == match.ids(ELEVEN)
    sheet = T.saved(match.db, match.team.id)[T.MAIN]
    assert sheet["xi"] == match.ids(ELEVEN)                                 # for this match only


def test_a_change_that_breaks_a_rule_changes_nothing(match):
    match.save()
    match.play()
    host = match.draft["xi_selections"]["host"]
    for text, words in (("2 20", "from 1 to 19"), ("17 19", "Neither of them"), ("3 3", "two different"), ("0 5", "from 1 to 19"), ("2", "/change 2 12"), ("2 -13", "/change 2 12"), ("2 13 4", "/change 2 12"), ("1 12", "Nothing was changed")):
        assert words in change(match, text), text
        assert host["player_ids"] == match.ids(ELEVEN) and host["impact_ids"] == match.ids(FIVE)
    match.draft["match_started"] = True
    assert "has started" in change(match, "2 13") and host["player_ids"] == match.ids(ELEVEN) and not match.bot.edits


def test_anyone_of_the_squad_can_come_in(match):
    match.save()
    match.play()
    host = match.draft["xi_selections"]["host"]
    assert "Bat 7 in, Bat 1 out" in change(match, "17 2")                   # in any order
    assert host["player_ids"][1] == match.men["Bat 7"].id and host["rest_ids"] == match.ids(["Bat 1", "Bowl 2", "Bowl 7"]) and host["impact_ids"] == match.ids(FIVE)
    assert [p["name"] for p in host["spare"]] == ["Bat 1", "Bowl 2", "Bowl 7"]
    assert "Bowl 2 is an Impact option now, Bat 5 is not" in change(match, "12 18")
    assert host["impact_ids"] == match.ids(["Bowl 2", *FIVE[1:]]) and "Bat 7 for Bat 1, new Impact option Bowl 2" in match.bot.edits[-1][1]
    change(match, "12 18", "2 17")
    assert host["player_ids"] == match.ids(ELEVEN) and host["impact_ids"] == match.ids(FIVE) and "changed after" not in match.bot.edits[-1][1]


def test_the_list_as_rich_blocks(match):
    from services.rich_message import normalize_blocks
    from services.rich_message_html import render
    match.save()
    match.play()
    blocks, _words = N._in_session(N._again, match.draft)[3]
    folded = [b for b in blocks if b["type"] == "details"]
    assert len(folded) == 2 and [len(b["blocks"]) for b in folded] == [3, 3]    # the eleven, the options, the rest
    shown = render(normalize_blocks(blocks))
    assert all(name in shown for name, *_rest in SQUAD) and "/change 2 12" in shown
    _none, _said, (mine, _words) = N._in_session(N._changed, match.draft, "host", None)
    assert [b["type"] for b in mine].count("table") == 3 and not any(b["type"] == "details" for b in mine)


def test_an_injured_player_is_not_on_the_list(match):
    match.save()
    match.hurt("Bowl 7")
    match.play()
    assert "Bowl 7" not in change(match, "") and "18. Bowl 2" in match.said[-1][0]


def test_start_pressed_while_a_change_is_worked_out(match, monkeypatch):
    match.save()
    match.play()
    work = N._changed

    def slow(*args):
        match.draft["match_started"] = True
        return work(*args)
    monkeypatch.setattr(N, "_changed", slow)
    assert "has started" in change(match, "2 13") and match.draft["xi_selections"]["host"]["player_ids"] == match.ids(ELEVEN)


def test_many_changes_end_with_the_last_team_on_the_picture(match):
    match.save()
    match.play()
    change(match, "2 12", "3 13", "8 14")
    now = ["Keeper", "Bat 5", "Bat 6", "Bat 3", "Bat 4", "Round 1", "Round 2", "Bowl 6", "Bowl 3", "Bowl 4", "Bowl 5"]
    assert match.draft["xi_selections"]["host"]["player_ids"] == match.ids(now)
    assert all(f"{n}. {name}\n" in match.bot.edits[-1][1] or n == 11 for n, name in enumerate(now, 1)) and len(match.bot.edits) <= 3


def test_a_picture_that_is_gone_is_sent_again(match, monkeypatch):
    from telegram.error import BadRequest
    from services.s7 import lineups
    match.save()
    match.play()

    async def gone(*_args, **_more):
        raise BadRequest("Message to edit not found")
    monkeypatch.setattr(match.bot, "edit_message_media", gone)
    change(match, "2 13")
    assert len(match.bot.photos) == 2 and "2. Bat 6" in match.bot.photos[1][1]
    # A picture that can't be drawn: the teams in words.
    monkeypatch.setattr(lineups, "draw", lambda view: 1 / 0)
    change(match, "2 13")
    assert "2. Bat 1\n" in match.bot.words[-1]
    change(match, "2 13")
    assert match.bot.edits == [(6, match.bot.edits[0][1])] and "2. Bat 6\n" in match.bot.edits[0][1]


def test_the_changed_team_is_the_one_that_plays(match):
    from handlers import cipl_play as P
    match.save()
    match.play()
    change(match, "2 13")
    names = lambda men: [p["name"] for p in men]
    assert names(P.build_xi_from_draft(match.db, match.draft, "host"))[1] == "Bat 6"
    assert names(P.build_bench_from_draft(match.db, match.draft, "host")) == ["Bat 5", "Bat 1", *FIVE[2:]]
    assert "Bat 1" not in names(match.draft["xi_selections"]["host"]["spare"])


def _live(match):
    """The state a match starts with, as ``begin_cipl_match`` leaves it."""
    from handlers import cipl_play as P
    from services import cipl_match
    draft = match.play()
    xis = [P.build_xi_from_draft(match.db, draft, side) for side in ("host", "target")]
    benches = [P.build_bench_from_draft(match.db, draft, side) for side in ("host", "target")]
    state = cipl_match.build_cipl_state(match_id=1, overs=20, bat_user_id=1, bowl_user_id=2, bat_user_tg=match.owner, bowl_user_tg=match.rival, bat_xi=xis[0], bowl_xi=xis[1],
                                        bat_team_name="Alpha", bowl_team_name="Bravo", chat_id=-5, pitch_type="Green", bat_bench=benches[0], bowl_bench=benches[1])
    state["tournament_id"] = match.tour.id
    P.keep_impact_options(state, draft)
    return state


def test_the_impact_player_is_one_of_the_five_and_stays_so(match):
    from services import impact_player
    from services.match_state_store import A_PICK_CIPL_BOWLER
    match.save()
    state = _live(match)
    names = lambda: [p["name"] for p in impact_player.cipl_bench_for(state, "bat")]
    assert names() == FIVE
    injury_service.filter_impact_benches(match.db, state)       # before every swap, and after a restart
    assert sorted(names()) == sorted(FIVE)
    match.hurt("Bat 5")
    injury_service.filter_impact_benches(match.db, state)
    assert sorted(names()) == sorted(FIVE[1:])
    swap = lambda name: impact_player.cipl_use(state, 1, match.men[name].id, match.men["Bat 4"].id, A_PICK_CIPL_BOWLER)
    assert not swap("Bat 7")[0] and swap("Bat 6")[0]


def test_a_concussion_may_bring_on_anyone_of_the_squad(match):
    from services import concussion_substitute as M
    match.save()
    state = _live(match)
    for _ in range(2):
        found = {p["name"] for p in M._squad(state, "bat")}
        assert found == {p.name for p in match.men.values()} - set(ELEVEN)
        injury_service.filter_impact_benches(match.db, state)


def test_an_injured_captain_promises_no_bonus(world, monkeypatch):
    from services import captain_broadcast_branding as brand, dressing_room
    from services.tournament_dynamics_config import get_config
    monkeypatch.setattr(brand, "designated_captain", lambda session, team: world.men["Bat 1"])
    cfg = dict(get_config(world.db), match_power_enabled=True)
    row = lambda: dressing_room.standing(world.db, world.tour, world.team, cfg=cfg)
    assert row()["captain_bonus"] and not row()["captain_hurt"]
    world.hurt("Bat 1")
    assert row()["captain_bonus"] is None and "Bat 1 is injured, so no captain bonus" in dressing_room._side(row())


def test_both_captains_reach_the_team_talk():
    from services.button_access import is_shared_callback_data
    assert is_shared_callback_data("cl_talk_12_attack")


def test_an_option_of_another_role_comes_before_someone_not_named(world):
    world.save(impact=["Bat 5", "Bat 6", "Round 3", "Bat 7", "Second Keeper"])
    world.hurt("Bowl 5")
    found = world.named()
    assert found["changes"][0][0] == "Bowl 5" and found["changes"][0][1] in ("Bat 5", "Bat 6", "Round 3", "Bat 7", "Second Keeper")


def test_the_named_team_is_the_one_remembered(match, monkeypatch):
    kept = []
    monkeypatch.setattr(C, "save_last_xi", lambda tg, team, ids: kept.append((tg, team, list(ids))))
    match.save()
    match.play()
    assert (match.owner, match.team.challenge_team_id, match.ids(ELEVEN)) in kept and len(kept) == 2


def test_the_teams_are_posted_later_when_telegram_takes_nothing(match, monkeypatch):
    from services.s7 import lineups
    match.save()
    monkeypatch.setattr(lineups, "draw", lambda view: 1 / 0)
    monkeypatch.setattr(N, "AGAIN", (0, 0))
    say, tries = match.bot.send_message, []

    async def flaky(chat, words, **more):
        tries.append(words)
        if len(tries) < 3:
            raise RuntimeError("down")
        return await say(chat, words, **more)
    monkeypatch.setattr(match.bot, "send_message", flaky)

    async def go():
        assert not await N._say(match.bot, match.draft, "x")
        await N._say_later(match.bot, match.draft, "Playing XIs")
    asyncio.run(go())
    assert match.bot.words == ["Playing XIs"] and len(tries) == 3


def test_an_odi_concussion_still_has_the_squad(match):
    from services import concussion_substitute as M
    match.save()
    state = _live(match)
    state["ball_format"], state["impact_options"] = "ODI", {k: [] for k in state["impact_options"]}
    injury_service.filter_impact_benches(match.db, state)
    assert not state["bat_bench"] and {p["name"] for p in M._squad(state, "bat")} == {p.name for p in match.men.values()} - set(ELEVEN)


def test_a_full_simulation_uses_the_bowling_first_team(world):
    from services.tournament_controlled_sim import load_xi
    other = ["Bowl 6" if n == "Bat 4" else n for n in ELEVEN]
    world.save()
    world.save(other, ["Bat 4", "Bat 5", "Bat 6", "Round 3", "Bowl 7"], plan=T.BOWL)
    names = lambda **more: {p["name"] for p in load_xi(world.db, world.tour, world.team, **more)[1]}
    assert names() == set(ELEVEN) and names(bowling_first=True) == set(other)


def test_a_name_in_another_script_is_drawn_as_it_is():
    from services.s7 import brand
    assert brand.name("Иван Петров", "Player") == "Иван Петров" and brand.name("Ravi 🏏 Iyer") == "Ravi Iyer"
    assert brand.name("\U00012000\U00012001", "Player") == "Player"        # no font here has it
