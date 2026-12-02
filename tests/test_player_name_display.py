import pytest

from services.player_name_display import (
    compact_match_player_names, compact_player_name, compact_player_names,
)


@pytest.mark.parametrize(("full", "compact"), [
    ("Jasprit Bumrah", "J Bumrah"),
    ("Lhuan-dre Pretorius", "LD Pretorius"),
    ("Lhuan dre Pretorius", "LD Pretorius"),
    ("Quinton de Kock", "Q de Kock"),
    ("Rassie van der Dussen", "R van der Dussen"),
    ("Faf du Plessis", "F du Plessis"),
    ("Ana María de la Cruz", "AM de la Cruz"),
    ("Jean‑Pierre St. John", "JP St. John"),
    ("Élise Mackay-Champion", "É Mackay-Champion"),
    ("AB de Villiers", "AB de Villiers"),
    ("A.B. de Villiers", "AB de Villiers"),
    ("A. B. de Villiers", "AB de Villiers"),
    ("AVR Rathnam", "AVR Rathnam"),
    ("Vijay", "Vijay"),
    ("van Dijk", "van Dijk"),
])
def test_compact_player_name(full, compact):
    assert compact_player_name(full) == compact


def test_overrides_take_precedence_for_exceptional_names():
    assert compact_player_name("R Sai Kishore") == "R Sai Kishore"
    assert compact_player_names(["R Sai Kishore", "Faf du Plessis"],
                                overrides={"R Sai Kishore": "Sai Kishore"}) == [
        "Sai Kishore", "F du Plessis",
    ]


def test_colliding_abbreviations_restore_full_names():
    assert compact_player_names(["Jos Buttler", "James Buttler", "J. Buttler", "Sam Curran"]) == [
        "Jos Buttler", "James Buttler", "J Buttler", "S Curran",
    ]


def test_override_cannot_take_another_players_full_name():
    assert compact_player_names(["Erin Smith", "Avery Jones"],
                                overrides={"Avery Jones": "Erin Smith"}) == [
        "E Smith", "Avery Jones",
    ]


def test_identical_names_get_distinct_labels_without_reusing_an_existing_suffix():
    assert compact_player_names(["Harleen Deol", "Harleen Deol", "Harleen Deol #1"],
                                overrides={"Harleen Deol #1": "Harleen Deol #1"}) == [
        "Harleen Deol #2", "Harleen Deol #3", "Harleen Deol #1",
    ]


def test_match_labels_keep_identical_names_compact_without_numbering():
    assert compact_match_player_names(iter([
        "Shane Warne", "Mohammed Shami", "Shane Warne", "Mohammed Shami",
        "Lhuan-dre Pretorius", "Quinton de Kock", "AB de Villiers",
    ])) == [
        "S Warne", "M Shami", "S Warne", "M Shami",
        "LD Pretorius", "Q de Kock", "AB de Villiers",
    ]


def test_match_labels_still_expand_different_names_with_same_initial():
    assert compact_match_player_names([
        "Jos Buttler", "James Buttler", "Jos Buttler", "Sam Curran",
    ]) == ["Jos Buttler", "James Buttler", "Jos Buttler", "S Curran"]
