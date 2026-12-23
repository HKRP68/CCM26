"""/sim ODI and /sim Test: long formats on the Conditions Engine.

The short /sim engine is T20-tuned and collapses sides over 50 overs, so the
long formats run through services.sim_long: an ODI on engine.sim.match, a Test
on the five-day engine (services.fiveday_sim, tests/test_fiveday_match.py).
These tests pin the parsing, the cricket they play (quotas, innings counts,
stumps, draws) and the handler's delivery and cooldown for both formats.
"""

import asyncio
import logging
import re
from types import SimpleNamespace

import pytest

logging.disable(logging.CRITICAL)

import handlers.sim as sim_mod
from services import fiveday_rules, sim_long
from services.match_formats import resolve_format, get_format


def _xi(tag, base):
    cats = ["Batsman"] * 4 + ["Wicket Keeper"] + ["All-rounder"] * 2 + ["Bowler"] * 4
    styles = [""] * 5 + ["Off spin", "Medium-fast", "Fast", "Fast-medium", "Leg spin", "Fast"]
    return [{"id": f"{tag}{i}", "name": f"{tag} <P{i}>", "rating": base,
             "bat_rating": base - i * 3, "bowl_rating": 30 if i < 5 else base,
             "category": c, "bowl_style": s, "bat_hand": "Right", "bowl_hand": "Right"}
            for i, (c, s) in enumerate(zip(cats, styles))]


# ── parsing ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("token,key", [
    ("ODI", "ODI"), ("odi", "ODI"), ("50", "ODI"), ("One-Day", "ODI"),
    ("Test", "Test"), ("TEST", "Test"), ("5day", "Test"),
    ("T20", "T20"), ("10", "T10"),
])
def test_format_tokens_resolve(token, key):
    assert resolve_format(token) == key


def test_parse_format_long_formats_and_custom_cap():
    fmt, err = sim_mod._parse_format(["odi"])
    assert err is None and fmt["label"] == "ODI" and fmt["overs"] == 50 and fmt["long_format"]
    fmt, err = sim_mod._parse_format(["Test"])
    assert err is None and fmt["label"] == "Test" and fmt["long_format"]
    fmt, err = sim_mod._parse_format(["Test", "40"])
    assert err is None and fmt["label"] == "Test" and fmt["overs"] == 40
    fmt, err = sim_mod._parse_format(["test", "45"])
    assert fmt is None and "30, 40, 50, 60, 90" in err
    fmt, err = sim_mod._parse_format(["51"])
    assert fmt is None and "between 1 and 50" in err
    fmt, err = sim_mod._parse_format(["T20"])
    assert not fmt.get("long_format")


@pytest.mark.parametrize("overs", [1, 6, 20])
def test_short_custom_lengths_stay_on_the_short_simulator(overs):
    fmt, err = sim_mod._parse_format([str(overs)])
    assert err is None and fmt["overs"] == overs and not fmt.get("long_format")


@pytest.mark.parametrize("overs", [21, 35, 50])
def test_long_custom_lengths_are_odis_at_that_length(overs):
    """``/sim 35`` is a 35-over ODI, not a T20 played for 35 overs."""
    fmt, err = sim_mod._parse_format([str(overs)])
    assert err is None
    assert fmt["label"] == "ODI" and fmt["long_format"] and fmt["overs"] == overs


@pytest.mark.parametrize("overs,quota", [(21, 5), (30, 6), (35, 7), (50, 10)])
def test_a_shortened_odi_scales_its_bowling_quota(overs, quota):
    """One bowler must not take ten of thirty-five overs."""
    res = sim_long.simulate_long_match(
        _xi("A", 82), _xi("B", 80), "Alpha", "Bravo", "ODI",
        pitch="Even", stadium=None, seed=7, overs=overs)
    for inn in res["innings"]:
        assert float(inn["overs"]) <= overs
        for figures in inn["bowling"]:
            assert figures["balls"] // 6 <= quota, (overs, figures)


def test_a_full_length_odi_is_unchanged_by_the_overs_override():
    """Passing the format's own length must be the same as passing nothing."""
    from engine.sim import stadium as _stadium
    ground = _stadium.all_stadiums()[0]
    def play(overs):
        res = sim_long.simulate_long_match(
            _xi("A", 82), _xi("B", 80), "Alpha", "Bravo", "ODI",
            pitch="Even", stadium=ground, seed=4242, overs=overs)
        return [(i["runs"], i["wickets"], i["overs"]) for i in res["innings"]]
    assert play(None) == play(50)


# ── the engine through services.sim_long ────────────────────────────────

def test_odi_plays_two_innings_within_the_laws(monkeypatch):
    monkeypatch.delenv("CMU_ODI_V2_ENABLED", raising=False)
    res = sim_long.simulate_long_match(_xi("A", 82), _xi("B", 80), "Alpha", "Bravo",
                                       "ODI", pitch="Even", stadium=None, seed=11)
    assert res["format"] == "ODI"
    assert res["odi_engine"]["version"] == "odi-approach-2"
    assert len(res["innings"]) == 2
    for inn in res["innings"]:
        assert inn["legal_balls"] <= 300
        assert all(w["balls"] <= 60 for w in inn["bowling"])   # 10-over quota
    assert res["innings"][1]["target"] is not None
    assert res["potm"] and res["result"]["text"]


def test_odi_rollback_uses_the_previous_standalone_engine(monkeypatch):
    monkeypatch.setenv("CMU_ODI_V2_ENABLED", "0")
    res = sim_long.simulate_long_match(_xi("A", 82), _xi("B", 80), "Alpha", "Bravo",
                                       "ODI", pitch="Even", seed=11, overs=21)
    assert res["format"] == "ODI"
    assert "odi_engine" not in res


def test_test_match_has_stumps_and_a_valid_result():
    res = sim_long.simulate_long_match(_xi("A", 82), _xi("B", 80), "Alpha", "Bravo",
                                       "Test", pitch="Even", seed=7)
    assert res["format"] == "Test"
    assert 2 <= len(res["innings"]) <= 4
    assert res["stumps"], "a multi-day Test reports close of play"
    assert all(s["text"].startswith(f"Stumps, Day {s['day']}") for s in res["stumps"])
    assert re.search(r"won by|drawn|tied", res["result"]["text"])


def test_tests_can_be_drawn():
    """Lost time and batting out the last day make draws possible again."""
    texts = [sim_long.simulate_long_match(_xi("A", 82), _xi("B", 82), "Alpha", "Bravo",
                                          "Test", pitch="Flat", seed=s, overs=40)["result"]["text"]
             for s in range(25)]
    assert any("drawn" in t for t in texts)
    assert any("won by" in t for t in texts)


@pytest.mark.parametrize("per_day", fiveday_rules.PACE)
def test_a_test_can_have_shorter_days(per_day):
    res = sim_long.simulate_long_match(_xi("A", 82), _xi("B", 80), "Alpha", "Bravo",
                                       "Test", pitch="Hard", seed=5, overs=per_day)
    assert res["overs_a_day"] == per_day
    assert f"{per_day} overs a day" in sim_long.render_match_setup(res)
    bowled = sum(-(-i["legal_balls"] // 6) for i in res["innings"])
    lost = sum(r["overs_lost"] for r in res["rain"])
    assert bowled + lost <= 5 * per_day
    assert all(1 <= s["day"] <= res["days_played"] for s in res["stumps"])


def test_a_test_is_ninety_overs_a_day_unless_asked():
    res = sim_long.simulate_long_match(_xi("A", 82), _xi("B", 80), "A", "B", "Test",
                                       pitch="Even", seed=2)
    assert res["overs_a_day"] == 90
    with pytest.raises(ValueError):
        sim_long.simulate_long_match(_xi("A", 82), _xi("B", 80), "A", "B", "Test", overs=45)


def test_close_of_play_says_who_won_each_session():
    res = sim_long.simulate_long_match(_xi("A", 82), _xi("B", 80), "Alpha", "Bravo",
                                       "Test", pitch="Even", seed=7, overs=40)
    text = sim_long.render_stumps(res)
    first = [s for s in res["sessions"] if s["day"] == 1]
    assert [s["name"] for s in first] in (["Morning", "Afternoon", "Evening"],
                                          ["Afternoon", "Evening", "Night"])
    assert all(s["winner"] in ("Alpha", "Bravo", None) for s in res["sessions"])
    assert f"{first[0]['name']}: {first[0]['winner'] or 'even'}" in text


def test_the_feed_and_the_book_agree():
    res = sim_long.simulate_long_match(_xi("A", 85), _xi("B", 80), "Alpha", "Bravo",
                                       "Test", pitch="Dry", seed=11, overs=50)
    for inn in res["innings"]:
        assert sum(b["runs"] for b in inn["batting"]) + inn["extras"] == inn["runs"]
        assert sum(w["wkts"] for w in inn["bowling"]) <= inn["wickets"] == len(inn["fow"])
        assert sum(inn["wagon"].values()) == sum(b["runs"] for b in inn["batting"])
        for fall in inn["fow"]:
            out = next(b["out"] for b in inn["batting"] if b["name"] == fall["batter"])
            assert fall["bowler"] in out
    assert res["impact"][0]["impact"] == 10.0 and res["turning_points"]
    totals = {}
    for inn in res["innings"]:
        totals[inn["team"]] = totals.get(inn["team"], 0) + inn["runs"]
    if res["result"]["winner"] and "wicket" not in res["result"]["margin"]:
        assert totals[res["result"]["winner"]] == max(totals.values())


# ── rendering ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("fmt", ["ODI", "Test"])
def test_rendering_escapes_names_and_uses_one_quote(fmt):
    res = sim_long.simulate_long_match(_xi("A", 82), _xi("B", 80), "Team <A>", "B & Co",
                                       fmt, pitch="Even", seed=3)
    texts = ([sim_long.render_match_setup(res, "desc")]
             + [sim_long.render_long_innings_card(res, i) for i in res["innings"]]
             + [sim_long.render_stumps(res), sim_long.render_long_result(res)])
    for t in texts:
        assert "<P" not in t and "<A>" not in t and " & " not in t
        assert t.count("<blockquote expandable>") <= 1
    payload = sim_long.long_feed_payload(res, "Team <A>", "B & Co")
    assert payload["format"] == fmt
    assert all(inn["commentary"] for inn in payload["innings"])


def test_each_format_gets_its_own_card():
    odi = sim_long.simulate_long_match(_xi("A", 82), _xi("B", 80), "A", "B", "ODI",
                                       pitch="Even", seed=5)
    test = sim_long.simulate_long_match(_xi("A", 82), _xi("B", 80), "A", "B", "Test",
                                        pitch="Even", seed=5)
    kw = sim_long.summary_image_kwargs(odi)
    assert kw["overs_total"] == 50 and kw["inn1_team"] == odi["innings"][0]["team"]
    assert sim_long.summary_image_kwargs(test) is None   # the poster is two innings
    assert sim_long.test_image_kwargs(odi) is None
    assert sim_long.test_image_kwargs(test)["innings"]


def test_player_of_the_match_prefers_the_winning_side():
    res = {"result": {"winner": "W"},
           "impact": [{"name": "loser star", "team": "L", "impact": 10.0},
                      {"name": "winner star", "team": "W", "impact": 8.8}]}
    assert sim_long.player_of_the_match(res) == ("winner star", "W")
    res["impact"][1]["impact"] = 5.0          # a loser who dominated still wins it
    assert sim_long.player_of_the_match(res) == ("loser star", "L")
    res["result"]["winner"] = None            # a draw: best in the match
    assert sim_long.player_of_the_match(res)[0] == "loser star"


# ── the handler ─────────────────────────────────────────────────────────

class _Msg:
    def __init__(self, sent):
        self.sent = sent
        self.reply_to_message = None
        self.docs = []

    async def reply_text(self, text, **kwargs):
        self.sent.append(text)
        return _Msg(self.sent)

    async def edit_text(self, text, **kwargs):
        self.sent.append(text)
        return self

    async def reply_photo(self, **kwargs):
        return None

    async def reply_document(self, *a, **kwargs):
        self.docs.append(kwargs.get("caption"))
        return None


@pytest.fixture
def handler_env(monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from database import Base
    from models import User, UserStats

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.close = lambda: None
    user = User(telegram_id=1001, first_name="Caller", team_name="Alpha")
    db.add(user)
    db.commit()

    monkeypatch.setattr(sim_mod, "get_session", lambda: db)
    monkeypatch.setattr(sim_mod, "sync_telegram_user",
                        lambda session, tg: db.query(User).filter(User.telegram_id == tg.id).first())
    monkeypatch.setattr(sim_mod, "_get_ordered_roster",
                        lambda session, uid: [(None, SimpleNamespace(rating=80))] * 11)
    monkeypatch.setattr(sim_mod, "validate_xi", lambda roster: (True, []))
    monkeypatch.setattr(sim_mod, "_xi_from_roster", lambda s, uid, roster: _xi("U", 82))
    monkeypatch.setattr(sim_mod, "_build_bot_xi", lambda session, avg: _xi("S", 80))
    monkeypatch.setattr(sim_mod, "build_commentary_picker", lambda session: None)
    monkeypatch.setattr(sim_mod, "list_pitches", lambda: ["Even"])
    monkeypatch.setattr(sim_mod, "get_pitch_meta", lambda p: {"description": "true"})
    monkeypatch.setattr(sim_mod, "get_config", lambda: {})
    monkeypatch.setattr(sim_long, "_pick_stadium", lambda: None)
    image_calls = []
    monkeypatch.setattr(sim_long, "render_long_summary_image",
                        lambda res, **k: image_calls.append(res["format"]))
    short_calls = []
    monkeypatch.setattr(sim_mod, "simulate_match", lambda *a, **k: short_calls.append(1))

    async def _no_card(*a, **k):
        return None
    from services import scorecard_delivery
    monkeypatch.setattr(scorecard_delivery, "send_potm_card", _no_card)

    def run(args):
        sent = []
        message = _Msg(sent)
        update = SimpleNamespace(
            message=message, effective_message=message,
            effective_user=SimpleNamespace(id=1001, is_bot=False),
            effective_chat=SimpleNamespace(id=1))
        context = SimpleNamespace(args=args, bot=None)
        asyncio.run(sim_mod.sim_handler(update, context))
        return sent, message.docs

    stats = lambda: db.query(UserStats).filter(UserStats.user_id == user.id).first()
    return SimpleNamespace(run=run, stats=stats, short_calls=short_calls,
                           image_calls=image_calls)


@pytest.mark.parametrize("fmt,banner", [("ODI", "ODI (50 ov)"), ("Test", "Test match (5 days)")])
def test_handler_plays_a_long_format(handler_env, fmt, banner):
    sent, docs = handler_env.run([fmt])
    joined = "\n".join(sent)
    assert handler_env.short_calls == [], "long formats must not use the T20 engine"
    assert banner in joined
    assert "MATCH RESULT" in joined and "Next /sim in" in joined
    assert docs == ["📜 Ball-by-ball commentary (JSON)"]
    assert handler_env.stats().last_sim is not None
    assert handler_env.image_calls == [fmt], "both long formats get a scorecard image"
    if fmt == "Test":
        assert "CLOSE OF PLAY" in joined


def test_long_format_shares_the_sim_cooldown(handler_env):
    handler_env.run(["ODI"])
    sent, _ = handler_env.run(["Test"])
    assert "cooling down" in "\n".join(sent)


# ── graphics ────────────────────────────────────────────────────────────

def _png_size(png):
    from PIL import Image
    import io
    return Image.open(io.BytesIO(png)).size


def test_summary_card_keeps_its_size_without_conditions():
    from services.match_summary_card import generate_match_summary, CANVAS_W, CANVAS_H
    base = dict(inn1_team="A", inn1_runs=180, inn1_wickets=5, inn1_overs="20.0",
                inn2_team="B", inn2_runs=150, inn2_wickets=9, inn2_overs="20.0",
                winner_name="A", win_margin_text="by 30 runs", overs_total=20)
    assert _png_size(generate_match_summary(**base)) == (CANVAS_W, CANVAS_H)
    tall = generate_match_summary(**base, conditions=[("pitch", "Pitch", "Flat")])
    assert _png_size(tall)[1] > CANVAS_H


@pytest.mark.parametrize("seed", [4, 7])
def test_test_card_renders_every_innings(seed):
    from services.test_summary_card import generate_test_summary
    res = sim_long.simulate_long_match(_xi("A", 82), _xi("B", 80), "🤖 Alpha", "Bravo",
                                       "Test", pitch="Even", seed=seed)
    kw = sim_long.test_image_kwargs(res)
    assert len(kw["innings"]) == len(res["innings"])
    assert kw["side_a"] == res["innings"][0]["team"].replace("🤖 ", "")
    assert "🤖" not in repr(kw["innings"])           # fonts carry no emoji
    days = kw["days"]
    assert days[-1]["final"] and sum(d["final"] for d in days) == 1
    assert [d["label"] for d in days] == sorted(d["label"] for d in days)
    png = generate_test_summary(**kw)
    assert png and png[:8] == b"\x89PNG\r\n\x1a\n"


def test_test_card_height_follows_the_innings():
    from services.test_summary_card import generate_test_summary
    inn = {"team": "A", "runs": 300, "wickets": 10, "overs": "90.0",
           "batters": [], "bowlers": []}
    sizes = [_png_size(generate_test_summary(innings=[dict(inn)] * n, winner_name="A",
                                             win_margin_text="by 10 runs",
                                             days=[{"label": "Day 1", "line": "A 300",
                                                    "final": True}]))[1]
             for n in (2, 3, 4)]
    assert sizes[0] < sizes[1] < sizes[2]


def test_drawn_test_headlines_the_draw():
    res = {"format": "Test", "innings": [], "result": {"winner": None, "margin": "draw",
                                                      "text": "Match drawn"}}
    assert sim_long.test_image_kwargs(res) is None      # nothing to draw yet
    res = sim_long.simulate_long_match(_xi("A", 82), _xi("B", 82), "Alpha", "Bravo",
                                       "Test", pitch="Flat", seed=7)
    kw = sim_long.test_image_kwargs(res)
    if res["result"]["winner"] is None:
        assert kw["result_headline"] == "MATCH DRAWN"
        assert kw["days"][-1]["line"] == "Drawn"
    else:
        assert kw["result_headline"] is None


def test_odi_card_shows_conditions_and_all_out():
    res = sim_long.simulate_long_match(_xi("A", 82), _xi("B", 80), "Alpha", "Bravo", "ODI",
                                       pitch="Even", seed=7)
    kw = sim_long.summary_image_kwargs(res)
    kinds = [c[0] for c in kw["conditions"]]
    assert kinds[:4] == ["venue", "pitch", "weather", "ball"]
    for i, inn in enumerate(res["innings"], 1):
        if inn["all_out"] or inn["wickets"] >= 10:
            assert kw[f"inn{i}_score_text"] == str(inn["runs"])
