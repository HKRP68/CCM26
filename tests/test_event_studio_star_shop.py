"""The Star Shop spends stars without ever reducing what a player has claimed."""

import pytest
from sqlalchemy import func, select

from models import Pack, Player, UnopenedPack, User, UserRoster
from models_events import (StudioCompetitionReward, StudioFixture, StudioParticipant,
                           StudioStarPurchase)
from services import event_studio as studio, event_studio_competition as play
from services import event_studio_star_shop as shop
from tests.test_event_studio import NOW, _publish, _seed, sessions  # noqa: F401
from tests.test_live_event_expansion import _finish, _users

COINS = {"id": "coins10", "name": "1000 Coins", "cost": 4, "kind": "coins",
         "amount": 1000, "per_user": 2, "stock": 0, "tier": ""}


def _config(db, *entries, teams=2):
    config = _seed(db, teams)
    config.update(objective_scope="tournament", objective_preset="custom", mode=["tournament_team"],
                  objectives=[], milestones=[], tournament_objectives=[
                      {"id": "played", "metric": "played_matches", "target": 1, "stars": 4}])
    config["competition"].update(match_rewards=False, modes=["solo"], star_shop=True)
    config["star_shop"] = [dict(entry) for entry in entries]
    return config


def _enter(db, config):
    """Publish, join, play one fixture and claim the stars it earned."""
    event = _publish(db, studio.generate(studio.normalize(config), "all"))
    user = _users(db)[0]
    room = play.create(db, user, event.id, "solo", "team-0", NOW)
    fixture = db.scalar(select(StudioFixture).filter_by(competition_id=room.id))
    _finish(db, room, event, fixture, play._config(db, room), NOW)
    play.claim(db, user, event.id, NOW)
    db.flush()
    return event, user, play._human_side(db, room, user.id)


def test_buying_spends_stars_without_reducing_the_claimed_total(sessions):
    with sessions() as db:
        event, user, entrant = _enter(db, _config(db, COINS))
        assert entrant.claimed_stars == 4
        result = play.buy_star_reward(db, user, event.id, "coins10", NOW)
        db.flush()
        assert result["stars"] == 4
        # The historical total is untouched; only the available balance moves.
        assert entrant.claimed_stars == 4
        assert result["claimed"] == 4 and result["spent"] == 4 and result["available"] == 0
        reward = db.get(StudioCompetitionReward, result["reward"])
        assert reward.assets == {"coins": 1000} and reward.source == "shop:coins10:1"


def test_telegram_shop_requires_confirmation_and_cannot_reuse_it(sessions, monkeypatch):
    from datetime import datetime

    from handlers import event_competitions as chat

    class Clock(datetime):
        @classmethod
        def utcnow(cls):
            return NOW

    monkeypatch.setattr(chat, "get_session", sessions)
    monkeypatch.setattr(chat, "datetime", Clock)
    with sessions() as db:
        event, user, _ = _enter(db, _config(db, {**COINS, "cost": 2, "id": "🏏:" * 12}))
        event_id, owner = event.id, user.telegram_id
        db.commit()

    def dispatch(*args):
        return chat._dispatch(owner, owner, True, args, {})

    html, rows, _ = dispatch("panel", chat._owner_token(owner), str(event_id), "shop", "0")
    assert "Star Shop" in html and "1000 Coins" in html
    buy = next(key.callback_data for row in rows for key in row if key.callback_data.startswith("ec:sp:"))
    assert len(buy.encode()) <= 64
    _, rows, _ = dispatch(*buy.split(":")[1:])
    assert rows[0][0].text.startswith("Confirm")
    confirm = rows[0][0].callback_data
    assert len(confirm.encode()) <= 64
    with sessions() as db:
        assert db.scalar(select(func.count(StudioStarPurchase.id))) == 0

    html, _, _ = dispatch(*confirm.split(":")[1:])
    assert "Stars spent" in html
    with pytest.raises(ValueError, match="already been used"):
        dispatch(*confirm.split(":")[1:])
    with sessions() as db:
        assert db.scalar(select(func.count(StudioStarPurchase.id))) == 1


def test_the_purchase_pays_out_through_the_ordinary_claim_path(sessions):
    with sessions() as db:
        event, user, entrant = _enter(db, _config(db, COINS))
        before = user.total_coins
        result = play.buy_star_reward(db, user, event.id, "coins10", NOW)
        db.flush()
        # Claim this reward alone, so the figure is the shop's and not the match's.
        play.claim(db, user, event.id, NOW, wallet=True, reward_id=result["reward"])
        db.flush()
        assert user.total_coins == before + 1000
        assert db.get(StudioCompetitionReward, result["reward"]).claimed_at == NOW


def test_a_balance_short_of_the_cost_buys_nothing(sessions):
    with sessions() as db:
        event, user, entrant = _enter(db, _config(db, {**COINS, "cost": 9}))
        with pytest.raises(ValueError, match="costs 9 stars"):
            play.buy_star_reward(db, user, event.id, "coins10", NOW)
        assert db.scalar(select(func.count(StudioStarPurchase.id))) == 0
        assert db.scalar(select(func.count(StudioCompetitionReward.id)).where(
            StudioCompetitionReward.source.like("shop:%"))) == 0


def test_the_per_player_limit_binds(sessions):
    with sessions() as db:
        # Two stars each, so the four claimed stars could afford two.
        event, user, entrant = _enter(db, _config(db, {**COINS, "cost": 2, "per_user": 1}))
        play.buy_star_reward(db, user, event.id, "coins10", NOW)
        db.flush()
        with pytest.raises(ValueError, match="as many times as allowed"):
            play.buy_star_reward(db, user, event.id, "coins10", NOW)


def test_the_event_wide_stock_binds(sessions):
    with sessions() as db:
        event, user, entrant = _enter(db, _config(db, {**COINS, "cost": 2, "per_user": 3, "stock": 1}))
        play.buy_star_reward(db, user, event.id, "coins10", NOW)
        db.flush()
        with pytest.raises(ValueError, match="out of stock"):
            play.buy_star_reward(db, user, event.id, "coins10", NOW)


def test_a_diamond_only_reward_is_refused_to_a_free_player(sessions, monkeypatch):
    monkeypatch.setattr(play, "get_tier", lambda _: "none")
    with sessions() as db:
        event, user, entrant = _enter(db, _config(db, {**COINS, "tier": "diamond"}))
        with pytest.raises(ValueError, match="Diamond members"):
            play.buy_star_reward(db, user, event.id, "coins10", NOW)


def test_a_random_card_reward_draws_from_the_pool_frozen_at_publication(sessions):
    entry = {"id": "star85", "name": "Random 85 OVR", "cost": 4, "kind": "random_player",
             "min_rating": 75, "max_rating": 75, "country": "India", "per_user": 1,
             "stock": 0, "tier": ""}
    with sessions() as db:
        config = _config(db, entry)
        # Shop cards count against the event-wide card cap, so it has to allow them.
        config["pass_inventory"]["cards"] = 10
        event, user, entrant = _enter(db, config)
        config = play._config(db, play.studio.lock(db, play.StudioCompetition, entrant.competition_id))
        pinned = config["inventory_snapshot"]["items"]["shop:star85:free:0"]
        assert pinned["kind"] == "random_player" and pinned["pool"]
        assert pinned["label"] == "75–75 OVR · India"
        result = play.buy_star_reward(db, user, event.id, "star85", NOW)
        db.flush()
        reward = db.get(StudioCompetitionReward, result["reward"])
        assert [item["kind"] for item in reward.assets["items"]] == ["player"]
        assert reward.assets["items"][0]["player_id"] in pinned["pool"]
        play.claim(db, user, event.id, NOW, wallet=True)
        db.flush()
        assert db.scalar(select(func.count(UserRoster.id)).filter_by(user_id=user.id)) == 1


def test_the_dashboard_reports_earned_claimed_spent_and_available(sessions):
    with sessions() as db:
        event, user, entrant = _enter(db, _config(db, {**COINS, "cost": 1, "per_user": 2}))
        view = play.dashboard(db, user, event.id, NOW)["star_shop"]
        assert (view["claimed"], view["spent"], view["available"]) == (4, 0, 4)
        row = next(item for item in view["entries"] if item["id"] == "coins10")
        assert row["available"] and row["purchased"] == 0 and row["remaining"] is None
        play.buy_star_reward(db, user, event.id, "coins10", NOW)
        db.flush()
        view = play.dashboard(db, user, event.id, NOW)["star_shop"]
        assert (view["claimed"], view["spent"], view["available"]) == (4, 1, 3)
        row = next(item for item in view["entries"] if item["id"] == "coins10")
        assert row["purchased"] == 1
        play.buy_star_reward(db, user, event.id, "coins10", NOW)
        db.flush()
        row = next(item for item in play.dashboard(db, user, event.id, NOW)["star_shop"]["entries"]
                   if item["id"] == "coins10")
        assert not row["available"] and row["purchased"] == 2


def test_an_unknown_or_unstocked_entry_is_refused(sessions):
    with sessions() as db:
        event, user, entrant = _enter(db, _config(db, COINS))
        with pytest.raises(ValueError, match="unavailable"):
            play.buy_star_reward(db, user, event.id, "nope", NOW)


def test_shop_cards_count_against_the_event_wide_cap(sessions):
    entry = {"id": "star85", "name": "Random 85 OVR", "cost": 4, "kind": "random_player",
             "min_rating": 75, "max_rating": 75, "per_user": 1, "stock": 2, "tier": ""}
    with sessions() as db:
        config = _config(db, entry)
        config["pass_inventory"]["cards"] = 1  # Two in stock, one allowed.
        with pytest.raises(ValueError, match="cards liability"):
            _publish(db, studio.generate(studio.normalize(config), "all"))


def test_liability_is_bounded_by_stock_and_by_the_stars_that_can_exist():
    config = studio.defaults()
    config.update(kind="live", objective_scope="tournament", max_users=10,
                  tournament_objectives=[{"id": "a", "metric": "wins", "target": 1, "stars": 5}])
    config["competition"]["star_shop"] = True
    config["star_shop"] = [{**COINS, "cost": 5, "per_user": 1, "stock": 3}]
    # Three in stock, so three thousand coins however many players there are.
    assert shop.liability(config)["coins"] == 3000


def test_the_telegram_panel_lists_the_shop_and_offers_a_buy_button(sessions):
    from handlers import event_competitions as handler
    with sessions() as db:
        event, user, entrant = _enter(db, _config(db, {**COINS, "cost": 1, "per_user": 2}))
        text, rows, blocks = handler.event_panel(db, user, event.id, NOW, section="shop")
        balance = next(block["cells"] for block in blocks if block["type"] == "table")
        assert [[cell["text"] for cell in row] for row in balance] == [
            ["Available ★", "Claimed", "Spent"], ["4", "4", "0"]]
        assert "4 · 4 · 0" in text
        assert "1000 Coins" in text
        buttons = [button for row in rows for button in row]
        assert any("Buy 1000 Coins" in button.text for button in buttons), [b.text for b in buttons]
        # The event's own panel offers the section when a shop exists.
        _, home_rows, _ = handler.event_panel(db, user, event.id, NOW)
        assert any("Star Shop" in button.text for row in home_rows for button in row)


def test_the_telegram_panel_says_so_when_there_is_no_shop(sessions):
    from handlers import event_competitions as handler
    with sessions() as db:
        config = _config(db)
        config["competition"]["star_shop"] = False
        event, user, entrant = _enter(db, config)
        text, _, _ = handler.event_panel(db, user, event.id, NOW, section="shop")
        assert "no Star Shop" in text
        _, home_rows, _ = handler.event_panel(db, user, event.id, NOW)
        assert not any("Star Shop" in button.text for row in home_rows for button in row)
