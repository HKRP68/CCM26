"""Verify that the main bot registers its handlers and reaches polling."""

import os
from pathlib import Path
import subprocess
import sys


def test_main_bot_reaches_polling(tmp_path):
    env = {
        **os.environ,
        "DATABASE_URL": f"sqlite:///{tmp_path / 'startup.db'}",
        "BOT_TOKEN": "1234567:startup-test-token",
        "ADMIN_SECRET": "local-startup-test",
        "FORWARD_ONLY_MODE": "",
    }
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            """
from telegram.ext import Application
import bot
from handlers import tournament_intelligence

def check_polling(application, **kwargs):
    assert any(handler.callback is tournament_intelligence.smart_query
               for handler in application.handlers[19])
    print("Telegram polling reached", flush=True)

bot.start_admin_panel = lambda: None
bot.setup_logging = lambda: None
Application.run_polling = check_polling
bot.main()
""",
        ],
        cwd=Path(__file__).resolve().parents[1],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert "Telegram polling reached" in result.stdout, result.stderr
