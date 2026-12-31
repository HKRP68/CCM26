"""Every playable mode, and every live league, is in both command lists."""

import ast
import logging
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from services import league_commands as L
from services import onboarding_rich
from services.command_catalog import COMMAND_CATEGORIES, categories_with_leagues

MODES = ("letsplay", "lpmulti", "cdraft", "cmulti", "wpm", "cm", "ispl",
         "cispl", "3tc", "3tcclassic", "superover", "pbo", "hitfest", "hitsix",
         "cmtours", "cltour", "lptour", "rcpl", "rewind", "worldtour", "sim", "mtest")
SEASONS = ("cipl27", "csa20", "cthe100", "cwpl2027", "cwt20wc")
TREE = ast.parse((Path(__file__).resolve().parent.parent / "bot.py").read_text())


def _bot_menu():
    """The real menu functions and constants, without importing all of bot.py."""
    names = {"MENU_LIMIT", "GROUP_ONLY_COMMANDS", "PRIVATE_ONLY_COMMANDS",
             "BOT_MENU_COMMANDS", "_with_leagues", "_menu_for_scope"}
    keep = [n for n in TREE.body
            if getattr(n, "name", None) in names
            or (isinstance(n, ast.Assign)
                and getattr(n.targets[0], "id", None) in names)]
    from services.dm_only import DM_ONLY_COMMANDS
    scope = {"DM_ONLY_MENU_COMMANDS": frozenset(DM_ONLY_COMMANDS),
             "logger": logging.getLogger(__name__)}
    exec(compile(ast.Module(keep, []), "bot.py", "exec"), scope)
    return scope


def _league(name, short, command=None, active=True):
    return SimpleNamespace(name=name, short_code=short, command=command,
                           is_active=active)


def _live(rows):
    class Session:
        def query(self, *_a): return self
        def order_by(self, *_a): return self
        def all(self): return rows
        def close(self): pass
    with patch("database.get_session", return_value=Session()):
        return L.live_league_commands()


def test_every_mode_is_in_the_group_menu_and_the_commands_list():
    bot = _bot_menu()
    group = {c for c, _d in bot["_menu_for_scope"]("group")}
    text = "\n".join(l for _c, lines in COMMAND_CATEGORIES for l in lines)
    for mode in MODES:
        assert mode in group, mode
        assert re.search(rf"/{mode}\b", text), mode


def test_live_seasons_fit_in_the_group_menu():
    bot = _bot_menu()
    leagues = [(c, c.upper()) for c in ("cipl", "cbbl", "cint") + SEASONS]
    menu = [c for c, _d in bot["_with_leagues"](
        bot["_menu_for_scope"]("group"), leagues)]
    assert len(menu) <= 100
    assert len(menu) == len(set(menu))
    assert set(SEASONS) <= set(menu)


def test_too_many_leagues_never_displace_an_existing_command():
    bot = _bot_menu()
    static = bot["_menu_for_scope"]("group")
    menu = bot["_with_leagues"](static, [(f"cx{i}", "X") for i in range(60)])
    assert len(menu) == 100
    assert set(static) <= set(menu)


def test_commands_come_from_challenge_data():
    live = dict(_live([
        _league("IPL 2027", "IPL27", "/cipl27"),
        _league("SA20", "SA20"),
        _league("Old Cup", "OLD", active=False),
        _league("BBL", "BBL", active=False),
        _league("Bad", "BAD1", "/not valid"),
        _league("ISPL", "ISPL"),
    ]))
    assert live == {"cipl27": "IPL 2027", "csa20": "SA20", "cbad1": "Bad",
                    "cipl": "IPL", "cint": "International"}


def test_a_failed_read_still_lists_the_built_ins():
    with patch("database.get_session", side_effect=RuntimeError("down")):
        assert L.live_league_commands() == list(L.BUILT_IN)


def test_commands_card_shows_the_live_leagues():
    _b, html_text, _k = onboarding_rich.commands_card(
        leagues=[("csa20", "SA20 <2027>")])
    assert "/csa20 [overs] - SA20 &lt;2027&gt;" in html_text
    assert categories_with_leagues(()) is COMMAND_CATEGORIES
