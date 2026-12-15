"""Static guardrails for the presentation-only tournament workspace."""
from pathlib import Path
import re
from jinja2 import Environment

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "templates"

def test_studio_templates_parse_and_include_assets():
    env = Environment()
    for name in (
        "admin_tournaments.html", "admin_tournament_detail.html",
        "admin_tournament_dashboard.html", "admin_tournament_schedule.html",
        "admin_tournament_intelligence.html", "_tournament_studio_nav.html",
    ):
        source = (TEMPLATES / name).read_text(encoding="utf-8")
        env.parse(source)
        if not name.startswith("_"):
            assert "tournament_studio_v2.js" in source
            assert "tournament_studio_v2.css" in source
            assert "data-studio-workspace" in source
        ids = re.findall(r'data-studio-panel id="([^"]+)"', source)
        assert len(ids) == len(set(ids))

def test_existing_management_controls_are_present():
    source = (TEMPLATES / "admin_tournament_detail.html").read_text(encoding="utf-8")
    for action in ("save_settings", "activate", "pause", "resume", "reset",
                   "delete", "recompute_stats", "save_tournament_channels"):
        assert f'name="action" value="{action}"' in source
    for anchor in ("strict-centre", "prize-sharing", "season-history", "match-summary-graphics"):
        assert f'id="{anchor}"' in source

def test_creation_wizard_uses_existing_form_and_all_steps():
    source = (TEMPLATES / "admin_tournaments.html").read_text(encoding="utf-8")
    assert source.count('id="createForm"') == 1
    assert re.findall(r'data-wizard-step="(\d+)"', source) == list("01234")
    assert 'name="action" value="create_tournament"' in source
    assert "csrf_token()" in source

def test_existing_fixture_actions_are_preserved():
    source = (TEMPLATES / "admin_tournament_schedule.html").read_text(encoding="utf-8")
    for action in ("swap_team", "delete_fixture", "add_fixture", "set_fixture_home", "set_round_pitch"):
        assert f'name="action" value="{action}"' in source
    assert "{{ result_form(fx) }}" in source
    assert "{{ simulate_form(fx) }}" in source
