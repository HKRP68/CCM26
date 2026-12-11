from io import BytesIO

from PIL import Image
from services import match_recorder as recorder
from services.recorder_summary_image import _fallback, _innings


def test_final_queue_independent_of_main_message(monkeypatch):
    calls = []
    monkeypatch.setenv("MATCH_RECORDER_IMAGES", "1")
    monkeypatch.setattr(recorder, "_insert", lambda *args: calls.append(args))
    state = {"match_id": 123}
    recorder._queue_final(object(), 123, state, {"result_text": "Team A won"})
    assert [row[3:5] for row in calls] == [
        ("FINAL-TXT", "final"), ("FINAL-IMAGE", "image")]
    assert calls[1][5]["result_text"] == "Team A won"


def test_final_image_uses_persisted_card_and_no_main_image():
    data = {"state": {"match_id": 123},
            "result_text": "Team A won by 2 runs",
            "card": {"innings": [
                {"bat_team": "Team A", "runs": 82, "wickets": 3, "overs": "20"},
                {"bat_team": "Team B", "runs": 80, "wickets": 9, "overs": "20"}
            ]}}
    assert _innings(data)[0]["runs"] == 82
    png = _fallback(data)
    image = Image.open(BytesIO(png))
    assert image.format == "PNG"
    assert image.width == 1080


def test_partial_evidence_is_not_zero():
    rows = _innings({"state": {"match_id": 123, "innings": 2, "total_runs": 80}})
    assert rows[0]["runs"] is None
    assert rows[1]["wickets"] is None
