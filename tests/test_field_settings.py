"""Field settings: a set of fields for each phase of a /cipl or /letsplay match."""

import asyncio
import io
import os
import random
import re
import shutil
import subprocess
from collections import Counter
from unittest.mock import AsyncMock, patch

import pytest
from PIL import Image

from engine import field_settings as F
from handlers import cipl_play as cp
from handlers import matchhelp
from services import bot_captain, cipl_match as cm, field_card_image, ispl_card_image
from services.match_state_store import A_PICK_BAT_APPROACH, A_PICK_BOWL_APPROACH
from tests.test_cipl_duplicate_picker import _FakeContext
from tools import field_balance

EVERY = [(phase, key) for phase, keys in F.PHASE_FIELDS.items() for key in keys]
NEW = [(phase, key) for phase, key in EVERY if key != F.STANDARD]


# ── The fields themselves ────────────────────────────────────────────

@pytest.mark.parametrize("phase,key", EVERY)
def test_every_field_is_legal(phase, key):
    spots = F.positions(key, phase)
    assert len({name for name, _x, _y in spots}) == 9          # with keeper and bowler, eleven
    assert F.outside_ring(key, phase) <= (2 if phase == "powerplay" else 5)
    assert all(x * x + y * y < 1 for _n, x, y in spots)


def test_only_t20_and_hundred_matches_play_with_fields():
    assert F.active(F.enable({"ball_format": "T20"}))
    assert F.active(F.enable({"ball_format": "The100"}))
    for state in ({"ball_format": "ODI"}, {"ball_format": "T20", "ispl": True},
                  {"ball_format": "T20", "mtest": {"day": 1}}, {}):
        assert not F.active(F.enable(state))
    assert F.make_hook({"field_setting": "slip_cordon"}, "powerplay", "balanced") is None


def test_a_field_lapses_when_its_phase_ends():
    state = {"field_settings": True, "field_setting": "tight_ring"}
    assert F.current_key(state, "powerplay") == "tight_ring"
    assert F.current_key(state, "middle") == F.STANDARD
    assert F.make_hook(state, "middle", "rotate") is None


@pytest.mark.parametrize("phase", F.PHASE_FIELDS)
def test_no_field_is_always_the_one_to_set(phase):
    """Each is right somewhere, and none runs away with it."""
    rows = field_balance.by_situation(phase, ("Even", "Dusty", "Flat"))
    best = Counter(min(v, key=v.get) for _name, v in rows)
    for key in F.PHASE_FIELDS[phase][1:]:
        assert 0.08 <= best[key] / len(rows) <= 0.65, (key, best)


@pytest.mark.parametrize("phase", F.PHASE_FIELDS)
def test_what_the_card_claims_is_true(phase):
    rows = field_balance.by_intent(phase, ("Even",))
    intents = {"Defensive": "defensive", "Rotate": "rotate", "Balanced": "balanced",
               "Aggressive": "aggressive", "Ultra": "ultra"}
    for key in F.PHASE_FIELDS[phase][1:]:
        for name in F.FIELDS[key]["best"].split(", "):
            assert rows[key][intents[name]] < rows[F.STANDARD][intents[name]], (key, name)
        for name in filter(None, F.FIELDS[key]["weak"].split(", ")):
            others = [rows[k][intents[name]] for k in rows if k != key]
            assert rows[key][intents[name]] > min(others), (key, name)


# ── In a match ───────────────────────────────────────────────────────

def _over(field=None, fields=True):
    state = field_balance.situation(3, 20, 0)
    state.update(rng_seed=7, batting_approach="balanced", bowling_approach="balanced")
    if not fields:
        state.pop("field_settings")
    if field:
        state["field_setting"] = field
    random.seed(5)
    return state, cm.simulate_over(state)


def test_the_standard_field_changes_nothing():
    _s, plain = _over(fields=False)
    state, standard = _over()
    assert plain["over_timeline"] == standard["over_timeline"]
    assert "field" not in plain and standard["field"] == F.STANDARD
    assert state["approach_log"][-1]["field"] == F.STANDARD


def test_a_field_reaches_every_ball_and_the_over_card():
    seen = []
    real = F.multipliers
    with patch.object(F, "multipliers", side_effect=lambda k, b: seen.append((k, b)) or real(k, b)):
        state, summary = _over("slip_cordon")
    assert seen == [("slip_cordon", "balanced")]
    assert "Slip Cordon" in cp._render_over_summary(state, summary)
    assert state["field_setting"] == "slip_cordon"            # it stays for the next over


def test_the_other_side_starts_with_its_own_field():
    state, _ = _over("slip_cordon")
    cm.end_first_innings(state)
    assert F.current_key(state, "powerplay") == F.STANDARD


def test_the_verdict_comes_from_the_score_alone():
    assert F.verdict(4, 2, 6) == "it brought 2 wickets"
    assert F.verdict(4, 0, 6) == "kept it tight"
    assert F.verdict(15, 0, 6) == "they found the gaps"
    assert F.verdict(8, 0, 6) == ""


@pytest.mark.parametrize("over,phase", [(2, "powerplay"), (9, "middle"), (18, "death")])
def test_the_bot_sets_a_field_of_the_phase(over, phase):
    state = field_balance.situation(over, over * 7, 1)
    picks = {bot_captain.pick_field(state) for _ in range(40)}
    assert picks <= set(F.PHASE_FIELDS[phase]) and len(picks) > 1
    state.pop("field_settings")
    assert bot_captain.pick_field(state) is None


# ── The cards and the buttons ────────────────────────────────────────

def _live(mid=9301, over=3):
    state = field_balance.situation(over, 20, 0)
    state.update(chat_id=42, action_msg_id=500, over_msg_ids=[500], match_id=mid)
    ctx = _FakeContext()
    ctx.bot.id = 1
    return ctx, state, mid


async def _set(ctx, state, mid, actor, key, action=A_PICK_BOWL_APPROACH, **kw):
    with patch.object(cp, "_gs", new=AsyncMock(return_value=state)), \
            patch.object(cp, "_ss", new=AsyncMock()) as save, \
            patch.object(cp, "_get_next_action", new=AsyncMock(return_value=action)), \
            patch.object(cp, "_live_emoji_registry", new=AsyncMock(return_value={})), \
            patch.object(cp, "_arm_timer") as arm, patch.object(cp, "_cancel_timer") as cancel:
        result = await cp.submit_field(ctx, mid, actor, F.ORDER.index(key), **kw)
    assert not arm.called and not cancel.called               # the clock is left alone
    return result, save


def test_the_bowling_captain_changes_the_field_on_the_same_card():
    ctx, state, mid = _live()
    (ok, why), save = asyncio.run(_set(ctx, state, mid, 4, "tight_ring", prompt=(42, 500)))
    assert (ok, why) == (True, None)
    assert state["field_setting"] == "tight_ring" and state["bowling_approach"] is None
    assert ctx.bot.edited == [500] and not ctx.bot.sent
    assert "next_action" not in save.call_args.kwargs


@pytest.mark.parametrize("actor,key,kw", [
    (3, "tight_ring", {}),                                    # the batting captain
    (4, "spread_field", {}),                                  # another phase's field
    (4, "tight_ring", {"action": A_PICK_BAT_APPROACH}),       # the plan is already in
    (4, "tight_ring", {"prompt": (42, 499)}),                 # an old card
    (4, "tight_ring", {"source": "app"}),                     # a match played in the chat
])
def test_a_field_change_that_is_refused(actor, key, kw):
    ctx, state, mid = _live()
    (ok, why), save = asyncio.run(_set(ctx, state, mid, actor, key, **kw))
    assert not ok and why
    assert "field_setting" not in state and not save.called and not ctx.bot.edited


def test_the_plan_card_offers_this_phases_fields():
    _ctx, state, mid = _live()
    state["field_setting"] = "tight_ring"
    text, rows, _blocks = cp._bowl_approach_card(mid, state)
    buttons = [b for row in rows for b in row]
    assert [b.callback_data for b in buttons[:4]] == [
        f"cipl_field_{mid}_{F.ORDER.index(k)}" for k in F.PHASE_FIELDS["powerplay"]]
    assert [b.text for b in buttons if "✅" in b.text] == ["✅ Tight Ring"]
    assert len(buttons) == 4 + 5 and "Tight Ring" in text


def test_the_batter_sees_the_field_but_cannot_change_it():
    _ctx, state, mid = _live()
    state["field_setting"] = "tight_ring"
    button = lambda label, value: cp.InlineKeyboardButton(label, callback_data=f"x_{value}")  # noqa: E731
    text, rows, _ = cp.approach_prompt(state, True, button, field_button=button)
    assert "Tight Ring" in text and "Tap a field" not in text and len(rows) == 5


def test_a_match_without_fields_keeps_its_old_card():
    _ctx, state, mid = _live()
    state.pop("field_settings")
    text, rows, _ = cp._bowl_approach_card(mid, state)
    assert len(rows) == 5 and "Field:" not in text


# ── The picture ──────────────────────────────────────────────────────

def test_the_picture_is_signed_drawn_and_shown_on_the_card(monkeypatch):
    monkeypatch.setenv("BOT_TOKEN", "1:test")
    _ctx, state, mid = _live()
    state["field_setting"] = "slip_cordon"
    url = field_card_image.picture_url(state)
    token = url.rsplit("/", 1)[1].removesuffix(".jpg")
    image = Image.open(io.BytesIO(ispl_card_image.jpeg_for(token)))
    assert image.size == (field_card_image.WIDTH, field_card_image.HEIGHT)
    _text, _rows, blocks = cp._bowl_approach_card(mid, state)
    photos = [b for b in blocks if b.get("type") == "photo"]
    assert [p["photo"]["media"] for p in photos] == [url]
    from services.ispl_card_sender import has_picture
    assert has_picture(blocks)
    state["field_setting"] = F.STANDARD
    assert field_card_image.picture_url(state) != url


@pytest.mark.parametrize("phase,key", NEW)
def test_every_field_can_be_drawn(phase, key):
    assert field_card_image.jpeg({"v": field_card_image.VERSION, "p": phase, "f": key, "c": "#1f56c4"})


def test_a_picture_of_no_known_field_is_refused():
    assert field_card_image.jpeg({"v": field_card_image.VERSION, "p": "death", "f": "slip_cordon"}) is None


# ── The Mini App and the guide ───────────────────────────────────────

def test_the_mini_app_gets_the_field_and_its_choices():
    from services.crickidex_arena import _approach_payload
    _ctx, state, _mid = _live()
    state["field_setting"] = "slip_cordon"
    for role in ("bowling", "batting"):
        field = _approach_payload(state, A_PICK_BOWL_APPROACH, role)["field"]
        assert field["current"] == "slip_cordon"
        assert [o["key"] for o in field["options"]] == list(F.PHASE_FIELDS["powerplay"])
    state.pop("field_settings")
    assert _approach_payload(state, A_PICK_BOWL_APPROACH, "bowling")["field"] is None


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node")
def test_the_mini_app_draws_nine_fielders():
    path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "static", "cricket", "approach.js")
    with open(path, encoding="utf-8") as handle:
        source = re.search(r"// ==FIELD_VIEW_START==(.*?)// ==FIELD_VIEW_END==", handle.read(), re.S).group(1)
    import json
    from services.crickidex_arena import _field_payload
    field = json.dumps(_field_payload(_live()[1]))
    script = (f"const escHtml=v=>String(v??'').replace(/</g,'&lt;');{source}"
              f"console.log(fieldViewHtml({field},'tight_ring'))")
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True).stdout
    assert out.count('class="fs-man"') == 9 and "Tight Ring" in out and "Good against" in out


def test_the_guide_lists_every_field():
    page = matchhelp._page_text(matchhelp.PAGE_INDEX["fields"])
    assert all(F.FIELDS[key]["label"] in page for _phase, key in NEW) and len(page) < 4096
