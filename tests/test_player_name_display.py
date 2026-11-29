import pytest

from services.player_name_display import compact_player_name, compact_player_names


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
