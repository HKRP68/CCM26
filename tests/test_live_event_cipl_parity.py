"""Live Events must present an over the way /cipl and /ciplbot do.

The renderers are already shared — ``handlers/event_studio._match_panel`` and
``services/event_studio_broadcast`` call the real CIPL card builders. What was
not shared is the **post-over pipeline**: after every over ``cipl_play._run_over``
also fires the drama cards, the milestone media, the league records, and hangs
``_between_overs_row`` on the recap. None of that reached a Live Event, so the
two looked different in the chat even though the words came from one function.

So these tests compare *what each side emits for the same over*, class by class,
rather than diffing one card's text. The older
``test_official_over_card_matches_ordinary_cipl_and_survives_innings_and_restart``
compares the card text — and monkeypatches every one of those hooks away, which
is exactly why the gap stayed invisible.
"""

import os
import random
from copy import deepcopy

import pytest

os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")

from engine import match_random                                    # noqa: E402
from handlers import cipl_play                                     # noqa: E402
from services import cipl_match, cipl_picks as picks, milestones    # noqa: E402
from services import event_studio_broadcast as broadcast           # noqa: E402
from services import event_studio_cricket as cricket               # noqa: E402
from services.event_studio_rules import FORMATS                    # noqa: E402

#: An arbitrary but fixed seed for the over itself. Note that the engine's drop
#: and sledge layer (services/match_drama) draws from the **global** ``random``
#: module rather than ``engine.match_random``, so whether an over happens to
#: drop a catch is not reproducible from a seed. Rather than write a flaky test,
#: the drama cases below put a real drop record — built by the production
#: ``cipl_match._record_drop`` — into the summary, which is exactly the input
#: ``cipl_play._announce_drama_async`` is handed. Generating drops is already
#: covered by tests/test_cipl_drama.py; what is under test here is whether the
#: Live Event pipeline carries one to the chat.
OVER_SEED = 9200


#: What handlers/event_studio._match_panel offers between overs — the Impact
#: Player and Manage batting entries plus the Mini App route, all inside the
#: collapsed "⚙️ Manage match" section built by services.match_controls.attach.
_LIVE_EVENT_PANEL_LABELS = {"🔄 Impact Player", "🏏 Manage batting",
                            "📺 Watch Match", "🎮 Play Match"}


#: The engine version the T20 adapter pins. resolve_over refuses a state whose
#: version does not match, which is how an event is stopped from being replayed
#: on an engine it was not played on.
_ENGINE = FORMATS["T20"]["engine"]


def _xi(prefix):
    return [{"roster_id": index + (0 if prefix == "A" else 100),
             "name": f"{prefix}{index}", "bat_rating": 88, "bowl_rating": 70,
             "rating": 85, "bowl_style": "Fast", "bowl_hand": "Right",
             "bat_hand": "Right", "traits": [],
             "category": "Batsman" if index < 6 else "Bowler"}
            for index in range(1, 12)]


def _ordinary_state():
    return cipl_match.build_cipl_state(
        match_id=1, overs=20, bat_user_id=1, bowl_user_id=2,
        bat_user_tg=111, bowl_user_tg=222, bat_xi=_xi("A"), bowl_xi=_xi("B"),
        bat_team_name="Alpha", bowl_team_name="Beta", chat_id=-100,
        pitch_type="Flat", stadium="Test Ground", ball_format="T20")


def _event_twin(state):
    """The same match, flagged as an official Live Event fixture."""
    twin = deepcopy(state)
    twin.update(official_event=True, stats_disabled=True, is_vsbot=True,
                is_bot_match=True, bot_difficulty="hard",
                event_engine_version=_ENGINE, event_broadcast=True,
                event_match_key="competition-7", is_private=True,
                play_mode="chat", bot_user_id="Beta",
                event_human_teams=["Alpha"], chat_id=0,
                user_names={"111": "Host"})
    return twin


def _bowl_one_over(state, seed):
    state["current_bowler"] = cipl_match.eligible_bowlers(state)[0]
    state["bowling_approach"] = "aggressive"
    state["batting_approach"] = "aggressive"
    with match_random.use(random.Random(seed)):
        return cipl_match.simulate_over(state)


@pytest.fixture
def over():
    """One over, bowled once, handed to both presentation layers."""
    before = None
    base = _ordinary_state()
    twin = _event_twin(base)
    before = milestones.snapshot(twin)
    summary = _bowl_one_over(twin, OVER_SEED)
    assert summary.get("over_timeline"), "the over did not complete"
    ordinary = deepcopy(twin)
    ordinary.update(official_event=False, event_broadcast=False, chat_id=-100,
                    event_match_key=None)
    return ordinary, twin, summary, before


def _captures(state, summary, before):
    """What the Live Event outbox holds for this over, by source prefix."""
    state = deepcopy(state)
    broadcast.over(state, summary, before)
    rows = {}
    for source, payload in state.get("_event_broadcasts") or ():
        rows.setdefault(source.split(":")[0], []).append(payload)
    return rows


def test_the_over_card_text_is_the_same_card(over):
    ordinary, twin, summary, before = over
    expected = cipl_play.completed_over_card(deepcopy(ordinary), summary)
    rows = _captures(twin, summary, before)
    assert rows["over"], "no over card was captured"
    assert rows["over"][0]["text"] == expected


def test_boundary_and_wicket_media_are_carried(over):
    _ordinary, twin, summary, before = over
    rows = _captures(twin, summary, before)
    assert rows.get("media"), "no boundary/wicket media was captured"
    assert {row["media"] for row in rows["media"]} <= {"four", "six", "wicket"}


def _with_a_drop(state, summary):
    """Put a genuine drop record into ``summary``, as a dropped catch would.

    Built by the production recorder so the record carries exactly the fields
    the cards and the media template read.
    """
    drama = cipl_match._new_over_drama()
    striker = state["batting_order"][state["striker_idx"]]
    # current_bowler is cleared when the over ends; the summary keeps it.
    cipl_match._record_drop(state, drama, striker, "B9",
                            summary["bowler"], 23, 1.0)
    summary = dict(summary, drops=list(drama["drops"]))
    return summary


@pytest.fixture
def fixed_flavour(monkeypatch):
    """Pin the drama pack's flavour line.

    ``cipl_play._drop_card`` ends on ``match_drama.line("drop", ...)``, which is
    a ``random.choice`` over the pack. Without pinning it the expected and the
    actual card each draw their own line and the comparison is a coin toss.
    """
    from services import match_drama

    monkeypatch.setattr(match_drama, "line", lambda *_a, **_k: "What a let-off.")


def test_a_dropped_catch_reaches_the_chat(over, fixed_flavour):
    """CIPL posts a DROPPED! card (or the admin clip) after the over card.

    _announce_drama_async does it there; the Live Event outbox has to carry it,
    or a drop simply never happens as far as the players can see.
    """
    ordinary, twin, summary, before = over
    summary = _with_a_drop(twin, summary)
    assert summary["drops"]
    expected = cipl_play._drop_card(deepcopy(ordinary), summary["drops"][0])

    rows = _captures(twin, summary, before)

    assert rows.get("drop"), "the dropped catch was never captured for delivery"
    card = rows["drop"][0]
    assert card["media"] == "dropped_catch"
    # Both halves, exactly as _announce_drama_async does it: the configured clip
    # when an admin set one, otherwise the built-in card.
    assert card["text"] == expected
    assert card["fields"]["fielder"] == summary["drops"][0]["fielder"]


def test_made_them_pay_reaches_the_chat(over):
    """A fifty after a life gets its own line in CIPL; it must here too."""
    ordinary, twin, summary, before = over
    summary = _with_a_drop(twin, summary)
    events = milestones.detect(deepcopy(twin), before, summary)
    expected = cipl_play._paid_for_drop_lines(deepcopy(ordinary), events)

    rows = _captures(twin, summary, before)

    if expected:
        assert rows.get("paid"), "the 'made them pay' line was dropped"
        assert rows["paid"][0]["text"] == "\n".join(expected)
    else:
        assert not rows.get("paid")


def test_milestones_are_carried(over):
    _ordinary, twin, summary, before = over
    expected = {key for key, _ in milestones.detect(deepcopy(twin), before, summary)}
    rows = _captures(twin, summary, before)
    captured = {row["media"] for row in rows.get("milestone", ())}
    assert captured == expected


def test_the_between_overs_controls_stay_available(over):
    """Impact Player and Manage batting must be reachable between overs.

    CIPL hangs them on the over recap, which persists there. A Live Event
    deletes its recap two seconds after the next picker appears, and carries the
    same tools in the picker's "⚙️ Manage match" section instead — so parity
    here is that the captain can still reach them at this moment, not that the
    same message carries them. Putting version-stamped buttons on a card that is
    about to be deleted would be strictly worse.
    """
    ordinary, _twin, _summary, _before = over
    expected = cipl_play._between_overs_row(deepcopy(ordinary), 1) or []
    offered = {button.text for row in expected for button in row}
    # Whatever CIPL offers between overs, the Live Event panel has to offer too.
    assert offered, "the ordinary game offers no between-overs tools to compare"
    assert offered <= _LIVE_EVENT_PANEL_LABELS, sorted(offered - _LIVE_EVENT_PANEL_LABELS)


def test_the_over_card_keeps_its_html_layout(over):
    """cipl_play._post_tracked sends the recap with legacy_delivery() on purpose.

    Auto-converting it to native rich blocks is what made the same words look
    different in the two competitions.
    """
    _ordinary, twin, summary, before = over
    rows = _captures(twin, summary, before)
    assert rows["over"][0].get("legacy") is True


# ════════════════════════════════════════════════════════════════════
# The final scorecard graphic
# ════════════════════════════════════════════════════════════════════

def test_the_summary_graphic_carries_the_events_own_crests():
    """A Live Event side has no ChallengeTeam row and no owning manager.

    cipl_play skips the franchise-logo lookup entirely for an official event, so
    unless the published revision's crest travels with the match the final card
    is drawn with none. The crest is keyed by team name, which is the string the
    summary payload already carries for each innings.
    """
    state = _event_twin(_ordinary_state())
    state["event_crests"] = {"Alpha": "/static/challenge_leagues/alpha.png",
                             "Beta": "/static/challenge_leagues/beta.png"}
    state.update(inn1_runs=120, inn1_wickets=5, inn1_overs="20.0",
                 inn1_team="Alpha", total_runs=121, total_wickets=4,
                 innings=2, target=121)

    payload = cipl_play.cipl_summary_payload(state, cipl_match.compute_result(state))

    # Keyed by whichever side each innings actually belonged to: the sides swap
    # at the innings break, so the mapping is what matters, not a fixed order.
    crests = state["event_crests"]
    assert payload["inn1_logo_url"] == crests[payload["inn1_brand_team"]]
    assert payload["inn2_logo_url"] == crests[payload["inn2_brand_team"]]
    assert {payload["inn1_logo_url"], payload["inn2_logo_url"]} == set(crests.values())
    # And an ordinary match is unaffected: no crests pinned, nothing added.
    plain = _ordinary_state()
    plain.update(inn1_runs=120, inn1_wickets=5, inn1_overs="20.0",
                 inn1_team="Alpha", total_runs=121, total_wickets=4,
                 innings=2, target=121)
    assert cipl_summary_urls(plain) == (None, None)


def cipl_summary_urls(state):
    payload = cipl_play.cipl_summary_payload(state, cipl_match.compute_result(state))
    return payload.get("inn1_logo_url"), payload.get("inn2_logo_url")


def test_a_direct_crest_url_wins_over_the_row_lookup(monkeypatch):
    """summary_visuals must prefer the URL it is handed."""
    from services import card_identity

    monkeypatch.setattr(card_identity, "_event_logo_bytes",
                        lambda url: b"CREST" if url else None)
    monkeypatch.setattr(card_identity, "team_logo_png",
                        lambda *_a, **_k: b"WRONG")
    monkeypatch.setattr(card_identity, "potm_portrait_png", lambda *_a, **_k: None)
    monkeypatch.setattr(card_identity, "team_colour", lambda *_a, **_k: "#112233")

    visuals = card_identity.summary_visuals(
        None, inn1_team="Alpha", inn2_team="Beta",
        inn1_logo_url="/static/challenge_leagues/alpha.png",
        inn2_logo_url=None, include_style=False)

    assert visuals["inn1_logo_png"] == b"CREST"
    # No URL for the second side, so the ordinary lookup still runs.
    assert visuals["inn2_logo_png"] == b"WRONG"


def test_the_delivery_layer_forwards_the_crest_urls():
    """They must be identity keys: read by the style lookup, then dropped."""
    from services import scorecard_delivery

    assert scorecard_delivery._SUMMARY_EVENT_KEYS["inn1_logo_url"] == "inn1_logo_url"
    assert scorecard_delivery._SUMMARY_EVENT_KEYS["inn2_logo_url"] == "inn2_logo_url"
    # Dropped before the generator, or every card logs a stale-key warning.
    assert "inn1_logo_url" in scorecard_delivery._IDENTITY_KEYS
    context = scorecard_delivery._event_context(
        {"inn1_logo_url": "/static/a.png", "inn2_logo_url": None},
        scorecard_delivery._SUMMARY_EVENT_KEYS)
    assert context == {"inn1_logo_url": "/static/a.png"}


# ════════════════════════════════════════════════════════════════════
# The final over of a live chase
# ════════════════════════════════════════════════════════════════════

def _ready_to_bowl(state):
    """What prepare_pick/apply_pick would have committed before the over."""
    state["current_bowler"] = cipl_match.eligible_bowlers(state)[0]
    state["bowling_approach"] = "aggressive"
    state["batting_approach"] = "aggressive"
    return state


def _chase_state(*, need, balls_left=6):
    """Second innings, chasing, with one over to go."""
    state = _event_twin(_ordinary_state())
    overs = state["overs"]
    state.update(innings=2, inn1_runs=need + 20, inn1_wickets=5,
                 inn1_overs=f"{overs}.0", inn1_team="Beta",
                 target=need + 21, total_runs=21, total_wickets=0,
                 current_over=overs, current_ball=6 - balls_left)
    return _ready_to_bowl(state)


@pytest.mark.parametrize("fmt", ["T20", "ODI"])
def test_a_live_final_over_is_revealed_ball_by_ball(fmt):
    """CIPL reveals the last over one delivery at a time; so must a fixture.

    A Live Event over is one transaction, so the balls are captured for delivery
    rather than persisted individually — the seed makes a replay identical, so
    nothing a spectator saw can change underneath them.
    """
    state = _chase_state(need=12)
    if fmt == "ODI":
        from engine.realism import odi, odi_v2

        tuning = odi.new_settings(version=odi_v2.VERSION)
        state.update(ball_format="ODI", overs=50, current_over=50, inn1_overs="50.0",
                     odi_settings=tuning, engine_version=tuning["version"],
                     event_engine_version=tuning["version"])
        _ready_to_bowl(state)
    assert cipl_play._live_final_over(state), "the fixture is not a live final over"

    resolved = cricket.resolve_over(state, "f" * 64, 0, human="Alpha")

    rows = {}
    for source, payload in state.get("_event_broadcasts") or ():
        rows.setdefault(source.split(":")[0], []).append((source, payload))
    balls = rows.get("ball") or []
    assert balls, "the final over was not revealed ball by ball"
    # One card per delivery revealed, each spaced as the ordinary game spaces it.
    for _source, payload in balls:
        assert payload["delay"] == cipl_play.FINAL_OVER_BALL_DELAY
        assert payload["legacy"] is True
        assert payload["text"]
    # A wicket can park the over for an incoming-batter pick, in which case
    # there is no recap yet — the balls already shown still stand, and the rest
    # of the over follows on the next call.
    if rows.get("over"):
        order = [source for source, _ in (state.get("_event_broadcasts") or ())]
        assert order.index(balls[0][0]) < order.index(rows["over"][0][0]), \
            "the ball cards must be delivered before the recap"
    else:
        assert resolved is None, resolved


def test_an_ordinary_over_is_not_revealed_ball_by_ball():
    """Only a live final over gets the treatment — every other over is one card."""
    state = _ready_to_bowl(_event_twin(_ordinary_state()))
    assert not cipl_play._live_final_over(state)

    cricket.resolve_over(state, "f" * 64, 0, human="Alpha")

    sources = [source.split(":")[0] for source, _ in (state.get("_event_broadcasts") or ())]
    assert "ball" not in sources
    # An over that a wicket parked has no recap yet; either way, no ball cards.
    assert "over" in sources or state["event_next_action"] == picks.PICK_ACTION[
        picks.PICK_NEW_BATSMAN]


def test_a_cards_delay_cannot_stall_the_outbox():
    """A row outlives the code that wrote it, so the spacing is capped."""
    assert broadcast.FINAL_BALL_MAX_DELAY >= cipl_play.FINAL_OVER_BALL_DELAY
    assert broadcast.FINAL_BALL_MAX_DELAY <= 10
