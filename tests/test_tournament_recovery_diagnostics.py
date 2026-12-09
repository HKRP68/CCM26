from unittest.mock import patch
import pytest
from handlers.tournament_recovery import _decode_recovery_state, _render_files, RecoveryError


def test_corrupt_checkpoint_reports_specific_source():
    with pytest.raises(RecoveryError, match="Live checkpoint is unreadable"):
        _decode_recovery_state("{broken", "Live checkpoint")


def test_html_failure_does_not_discard_txt():
    with patch("services.match_webapp_service._build_text_scorecard", return_value="recorded score"), \
         patch("services.match_analysis.build_match_analysis_html", side_effect=ValueError("render failed")):
        files = _render_files(25045, {}, {}, {"innings": []}, None)
        assert files[0] == ("MatchNo25045.txt", "recorded score")
        assert files[1][1] is None
