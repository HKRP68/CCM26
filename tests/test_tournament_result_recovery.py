import pytest
from handlers.tournament_result_recovery import parse_scores
from handlers.tournament_recovery import RecoveryError

def test_summary_example():
    assert parse_scores("1 93 LIO 81/9 20.0 82/1 11.5 CONFIRM".split())[3:] == ((81,9,120),(82,1,71))

@pytest.mark.parametrize("scores", ["81/9 20.0 80/1 11.5", "81/9 20.0 82/1 11.6",
                                    "81/9 20.0 81/1 11.5", "81/9 19.0 82/1 11.5"])
def test_invalid_or_unfinished(scores):
    with pytest.raises(RecoveryError):
        parse_scores(("1 93 LIO " + scores + " CONFIRM").split())
