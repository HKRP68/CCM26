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


def test_stale_confirm_and_team_alias():
    from types import SimpleNamespace
    from datetime import datetime, timedelta
    from handlers.tournament_result_recovery import _is_stale, _team_matches
    assert parse_scores("18 93 Lions 81/9 20.0 82/1 11.5 STALECONFIRM".split())[0] == 18
    now = datetime.utcnow()
    assert _is_stale(SimpleNamespace(last_modified=now-timedelta(minutes=11)), now)
    assert not _is_stale(SimpleNamespace(last_modified=now-timedelta(minutes=1)), now)
    assert _team_matches(SimpleNamespace(name="Hyderabad Lions", short_name="LIO"), "Lions")
