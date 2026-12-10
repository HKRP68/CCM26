from datetime import datetime, timedelta
from io import BytesIO
from zipfile import ZipFile
import hashlib
import json

from services.recorder_control import classify
from services.recorder_archive import public_record, build_package


def test_registry_does_not_call_stale_matches_completed():
    now = datetime.utcnow()
    assert classify("completed", {}, None, now, False) == "completed"
    assert classify("paused", {}, None, now, False) == "paused"
    assert classify("active", {}, None, now, False) == "missing_checkpoint"
    assert classify("active", {"recovery_quarantine": True}, now, now, True) == "quarantined"
    assert classify("active", {"innings": 2}, now-timedelta(minutes=6), now, True) == "review_stale"
    assert classify("active", {"innings": 2}, now, now, True) == "live"


def sample():
    return {"state":{"match_id": 321, "private_tactic":"secret", "record_deliveries":[
                 {"seq": 1, "team_runs": 4, "hidden_plan":"secret", "batter":{"token":"secret"}}]},
            "result_text":"A won by 2 runs", "card":{"innings":[
                {"bat_team":"A","bowl_team":"B","runs":82,"wickets":3,"overs":"20",
                 "batting":[{"name":"Player A","runs":40,"balls":30,"private_tactic":"secret"}],
                 "bowling":[{"name":"Player B","runs":15,"wickets":1,"overs":"4"}]}]}}


def test_public_record_does_not_export_raw_tactics():
    record = public_record(sample())
    raw = json.dumps(record)
    assert "secret" not in raw
    assert record["recorded_deliveries"] == [{"seq":1,"team_runs":4}]
    assert record["innings"][0]["runs"] == 82


def test_archive_manifest_verifies_every_public_file(monkeypatch):
    from services import recorder_archive
    monkeypatch.setattr(recorder_archive, "render_text", lambda *args: "Result: A won by 2 runs")
    monkeypatch.setattr(recorder_archive, "render_summary", lambda *args: b"mock-summary")
    with ZipFile(BytesIO(build_package(321, sample()))) as z:
        manifest = json.loads(z.read("manifest.json"))
        assert "innings_1_batting_scorecard.png" in z.namelist()
        assert "innings_1_bowling_scorecard.png" in z.namelist()
        assert set(manifest["files"]) == set(z.namelist()) - {"manifest.json"}
        for name, item in manifest["files"].items():
            blob = z.read(name)
            assert item["sha256"] == hashlib.sha256(blob).hexdigest()
            assert item["bytes"] == len(blob)
        assert "secret" not in z.read("match_events.json").decode()
        assert not any(name.endswith(".enc") for name in z.namelist())
