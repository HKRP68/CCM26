"""The per-event Collection Book toggle, and what it does to events already published."""

from services import competition_collection as collection
from services import event_studio as studio


def test_the_toggle_defaults_to_collecting():
    assert studio.defaults()["competition"]["collection_book"] is True


def test_an_event_published_before_the_setting_still_collects():
    # A sync revokes whatever it stops collecting, so a config with no such key has
    # to keep feeding the Collection Book or earned honours would disappear.
    assert collection._collects({"competition": {"news": False}})
    assert collection._collects({})


def test_turning_it_off_keeps_the_event_out():
    assert not collection._collects({"competition": {"collection_book": False}})
    assert collection._collects({"competition": {"collection_book": True}})


def test_the_toggle_is_validated_with_the_other_features():
    import pytest
    config = studio.defaults()
    config.update(kind="live", objective_scope="tournament",
                  opens_at="2026-12-01T09:00", closes_at="2026-12-24T07:00", teams=[])
    config["competition"]["collection_book"] = "yes"
    with pytest.raises(ValueError, match="enabled or disabled"):
        studio.normalize(config)
