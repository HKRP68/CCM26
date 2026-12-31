"""Every registered command reaches Telegram's slash menu, in some scope.

Two ways this used to rot: a new command got a handler but never reached the
menu (nobody discovers it), or the single list grew past Telegram's 100-command
ceiling and setMyCommands started failing outright — which silently freezes the
menu on whatever was published last.

The ceiling is per *scope*, not per bot, so the menu is split three ways:
private chats, group chats, and each admin's own DM. These tests pin that every
command lands in at least one of those, and that no bucket busts the ceiling.

The file parses bot.py rather than importing it: importing pulls in ~120 handler
modules and needs a bot token, which is far too much for a lint-shaped check.
"""

import ast
import re
from pathlib import Path

BOT_PY = Path(__file__).resolve().parent.parent / "bot.py"
SRC = BOT_PY.read_text()
_TREE = ast.parse(SRC)


def _literal(name):
    """Evaluate a module-level literal constant out of bot.py.

    Walks the parsed module rather than pattern-matching the text, so a
    reformatted constant can't quietly break these checks.
    """
    for node in _TREE.body:
        if not isinstance(node, ast.Assign):
            continue
        if not any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
            continue
        value = node.value
        # frozenset({...}) — unwrap the call and evaluate its argument.
        if (isinstance(value, ast.Call) and isinstance(value.func, ast.Name)
                and value.func.id == "frozenset"):
            return ast.literal_eval(value.args[0])
        return ast.literal_eval(value)
    raise AssertionError(f"could not find {name} in bot.py")


def _menu_commands():
    return [name for name, _description in _literal("BOT_MENU_COMMANDS")]


def _admin_commands():
    return [name for name, _description in _literal("ADMIN_MENU_COMMANDS")]


def _limit():
    return _literal("MENU_LIMIT")


def _dm_only():
    """The DM-only set, read from the service bot.py builds its constant from.

    Importing services.dm_only costs a couple of stdlib modules and telegram's
    keyboard classes — nothing like importing bot.py, and it keeps this file
    from re-listing a set that lives somewhere else.
    """
    from services.dm_only import DM_ONLY_COMMANDS
    return set(DM_ONLY_COMMANDS)


def _scopes():
    """Mirror bot._menu_for_scope so the buckets can be checked without importing."""
    menu = _menu_commands()
    group_only = _literal("GROUP_ONLY_COMMANDS")
    hidden_in_groups = set(_literal("PRIVATE_ONLY_COMMANDS")) | _dm_only()
    private = [c for c in menu if c not in group_only]
    return {
        "private": private,
        "group": [c for c in menu if c not in hidden_in_groups],
        "admin": _admin_commands() + private,
    }


def _registered_commands():
    """(primary_names, all_names) from every CommandHandler(...) in bot.py."""
    raw = re.findall(r'CommandHandler\(\s*(\[[^\]]*\]|"[a-z0-9_]+")', SRC)
    primary, every = [], []
    for entry in raw:
        names = (re.findall(r'"([a-z0-9_]+)"', entry) if entry.startswith("[")
                 else [entry.strip('"')])
        primary.append(names[0])
        every.extend(names)
    return primary, every


def test_every_scope_fits_telegrams_limit():
    limit = _limit()
    assert limit <= 100, "Telegram's setMyCommands ceiling is 100"
    for scope, commands in _scopes().items():
        # The admin bucket is allowed to overflow: bot._menu_for_scope puts the
        # admin commands first precisely so the clamp drops player commands the
        # admin still sees everywhere else.
        if scope == "admin":
            continue
        assert len(commands) <= limit, (
            f"the {scope} menu has {len(commands)} commands, over the {limit} "
            f"Telegram allows per scope — setMyCommands would reject it whole")


def test_the_admin_bucket_alone_still_fits():
    """The admin bucket is exempt from the clamp only because it has never
    filled it on its own.

    Admin commands lead the menu, so the clamp eats player entries first and an
    admin loses nothing they cannot reach in another scope. Once the admin
    commands themselves pass the ceiling that stops being true: the tail of the
    admin list starts dropping, and nothing says so — the menu simply comes
    back short. This is the line where that begins.
    """
    admin_only = _admin_commands()
    limit = _limit()
    assert len(admin_only) <= limit, (
        f"{len(admin_only)} admin-only commands, over the {limit} Telegram "
        f"allows per scope — the tail of ADMIN_MENU_COMMANDS is now being "
        f"dropped silently. Retire some, or fold a family behind one "
        f"reference card the way /dadmin and /lptadmin do.")


def test_the_admin_commands_always_survive_the_clamp():
    admin = _scopes()["admin"]
    assert admin[:len(_admin_commands())] == _admin_commands(), (
        "admin commands must lead the admin menu so the clamp never drops them")


def test_no_scope_has_duplicates():
    for scope, commands in _scopes().items():
        dupes = {c for c in commands if commands.count(c) > 1}
        assert not dupes, f"duplicate entries in the {scope} menu: {sorted(dupes)}"


# Commands that deliberately reach no slash menu, and why.
#
# Both player scopes sit AT Telegram's 100-command ceiling, so publishing one
# more costs an existing command its entry — ``_clamped`` drops the tail rather
# than letting setMyCommands reject the whole call, which would silently freeze
# the menu on whatever was published last. Every command here is advertised
# in-product instead: in /help, on a reference card, from a hub's own buttons,
# or by the prompt that asks for it.
#
# This is an allowlist, not an amnesty: a command added without a menu entry
# and without a line here still fails the test below.
UNPUBLISHED_ON_PURPOSE = {
    # In-match 3-Team Cricket controls, reached from the match's own cards.
    "3tcresume", "r3tc", "3tcend", "end3tc",
    # Test cricket has one group slot, /mtest, whose help lists these. All are
    # in /commands; the group menu is at its 100-entry limit.
    "ctest", "cmtest", "declare", "mtcrank", "mtcstats", "mtchonours",
    # Retired to make room for the game modes and the live league commands. All
    # are in /commands; the lobby controls are also on the lobby card and the
    # Lets Play Tournament views are buttons on /lpt.
    "playmatch", "vsbot", "wpmbot", "botvsbot", "botmatch", "ipl160",
    "ju", "su", "eu", "cu", "endchase",
    "lptable", "lptfixtures", "lptteams", "lptstats",
    # Documented match controls and championship tools reached from the
    # corresponding match or WTC workflow. No additional global menu slots.
    "managebatting", "matchremind", "restorematch", "wtctoday",
    # The player menus are at capacity. Events is discoverable in /commands and the MiniApp.
    "events", "eventplay",
    # Per-tournament opt-in commands. The admin settings and docs link /thub.
    "thub",
    # Existing tournament/medical commands are on /tourhelp; pause/clear and
    # website shortcuts are in /commands or BOT_COMMANDS.md. Player menus are
    # still at their 100-entry limit after moving auction-only admin entries.
    'awardceremony', 'concussion', 'controlaccess', 'controlhistory', 'cricinfo',
    'tchannels', 'th2h', 'tvs', 'undoclear',
    # Cross-season matchups, franchise rivalries and captain handover are on
    # /tourhelp and in /commands. Player slash menus are at their 100-entry cap.
    "svs", "frivalry", "handover",
    # Public match calls are discoverable in /tourhelp and /commands.
    "tagteam",
    # Live giveaways — every announcement and the ending-soon reminder carry
    # the Participate button, and it is in BOT_COMMANDS.md; the player menus
    # are at Telegram's 100-command ceiling.
    "giveaway",
    # Owner-level reviewer management (list/add/remove in one command). Run
    # rarely, documented in BOT_COMMANDS.md, and the admin bucket is at the
    # ceiling already.
    "approvers",
    # Resetting one player's /sim cooldown — bot-admin only, documented in
    # BOT_COMMANDS.md beside /grant, and the admin bucket is over the ceiling.
    "rsim", "resetsim",
    # Simulating a tournament fixture — on the /lptadmin card and in
    # BOT_COMMANDS.md; the admin bucket is over the ceiling already.
    "tsim",
    # Tournament Help — advertised from /commands, /lpt, /ctour and /lptadmin;
    # both player menus and the admin bucket are at the ceiling.
    "tourhelp",
    # The ODI career record and its leaderboards. Both player menus were
    # already at Telegram's 100-command ceiling, and these two are reachable
    # from the cards a player already opens: /stats and /gstats both carry a
    # 🥇 ODI button that flips to the long-format record, and /odirecords is
    # linked from there. Also in BOT_COMMANDS.md and the /commands catalog.
    "odistats", "odistat", "statsodi",
    "odirecords", "odilb", "odileaderboard",
    # The full match & tournament guide (a file) — named on /matchhelp,
    # /tourhelp, /howto and in the /commands catalogue; menus are at the ceiling.
    "matchguide",
    # Tournament watch settings — on /tourhelp; admin bucket is full.
    "tsetchat", "tdeadline", "ttiebreak", "tstadiums", "thome", "tprize", "tteam", "tbracket",
    "tfixturemode",
    # The full command catalogue. /start's card links it on every render
    # (footer + "📋 All commands" button), so it needs no menu slot of its own.
    "commands",
    # The tournament rating rule — admin-only, set on the tournament's admin
    # page beside the overseas rule; the admin bucket is at the ceiling.
    "tratingrule",
    # Season links for Total Season Stats — admin-only, and the tournament's
    # 📚 Season history card on the admin site does the same.
    "tseasons",
    # 🏟 League Seasons — every season of a competition, its champions and its
    # players. Both player scopes are at the ceiling; it is on /tourhelp's
    # 📊 Stats section and in the /commands catalogue.
    "seasons",
    # Tournament stats belong to the Stats HQ bot, whose own menu lists them;
    # the main bot only stands in (services/stats_hub/shared_commands.py).
    "statstour", "tournamentstats", "fieldingstats", "tourevidence",
    # Player Draft trades — the precedent the auction followed.
    "dtrade", "dtrades", "dtradecancel",
    # Challenge League tournament views — /help, the hub's buttons, and
    # whatever alias a league sets as its fixtures_command.
    "ctour", "cttable", "ctfixtures", "ctteams", "ctinjuries",
    "clsd", "teamtourstats", "mvp", "teamowner", "clsquad",
    # In-match, offered by the match's own keyboard at the moment it applies.
    "impact", "pitchstats",
    # Saved matches and the Mini App switch — named on the match-start card,
    # the turn reminder, every paused / saved / resumed card (which carry
    # ▶️ Continue and 📂 Saved buttons), /resume's "no live match" reply, /rcl,
    # /matchhelp and /help. Both player scopes are at the ceiling.
    "pause", "saved", "continue", "playapp", "playchat",
    # Scorecard replay — named under every match result, in /help and in
    # /matchhelp, which is where someone whose card went missing is looking.
    "lastscorecard",
    # Team logo upload — a DM-only flow named in /help and in /howto beside
    # /teamname, and offered again by the card that says a logo was rejected.
    # Both player scopes are already at the ceiling, so publishing it would
    # cost an existing command its entry.
    "setteamlogo",
    # Team colour — same ceiling, same reason. Named in /help and /howto next
    # to /setteamlogo, and offered by /teamname to anyone without one.
    "setteamcolour",
    # Ranked ladder, rivalries and the Hall of Fame.
    # Both player scopes are at the ceiling; all five are in /help, and the
    # post-match card (ranked + rivalry lines) and /h2h point at them.
    "rank", "ranked", "rivalry", "halloffame",
    # Broadcast commands: documented in BOT_COMMANDS.md and published in the
    # dedicated forward-only menu. Also callable in normal mode; the normal
    # admin menu is already full, so these do not displace more entries.
    "frwd", "frwd_chnl",
    # CMU Community Arena — player commands. Both player scopes are already at
    # Telegram's ceiling, so publishing these would cost existing commands their
    # entry. They are surfaced instead by /gchelp, the Community Arena buttons,
    # and the in-group game posts. The admin controls (gcevent/gcstop/
    # gcsettings) ARE published, via the clamp-exempt admin bucket.
    "community", "cxp", "checkin", "gctop", "gcgames", "gclevels",
    "gcrewards", "gchelp",
}


def test_retired_commands_are_still_in_the_commands_list():
    from services.command_catalog import COMMAND_CATEGORIES
    text = "\n".join(line for _c, lines in COMMAND_CATEGORIES for line in lines)
    for command in ("playmatch", "vsbot", "wpmbot", "botvsbot", "botmatch",
                    "ipl160", "ju", "su", "eu", "cu", "endchase", "lptable",
                    "lptfixtures", "lptteams", "lptstats"):
        assert re.search(rf"/{command}\b", text), command


def test_every_registered_command_is_published_somewhere():
    published = set().union(*(set(v) for v in _scopes().values()))
    primary, _every = _registered_commands()
    missing = sorted({c for c in primary
                      if c not in published and c not in UNPUBLISHED_ON_PURPOSE})
    assert not missing, (
        f"these commands have handlers but reach no slash menu: {missing}. "
        f"Add them to BOT_MENU_COMMANDS, or to ADMIN_MENU_COMMANDS if they are "
        f"admin-only (that bucket is exempt from the clamp and costs players "
        f"nothing). If leaving one unpublished is deliberate, add it to "
        f"UNPUBLISHED_ON_PURPOSE with its reason.")


def test_the_unpublished_list_does_not_outlive_its_commands():
    """A stale allowlist entry hides the next real omission behind a name that
    no longer exists, so the list has to shrink when a command does."""
    _primary, every = _registered_commands()
    stale = sorted(UNPUBLISHED_ON_PURPOSE - set(every))
    assert not stale, (
        f"UNPUBLISHED_ON_PURPOSE names commands with no handler: {stale}")


def test_nothing_is_both_published_and_excused():
    """An entry that is also in a menu means the list is being read as
    decoration rather than as the record of a decision."""
    published = set().union(*(set(v) for v in _scopes().values()))
    both = sorted(UNPUBLISHED_ON_PURPOSE & published)
    assert not both, (
        f"these are in a slash menu AND in UNPUBLISHED_ON_PURPOSE: {both}")


def test_menu_entries_all_have_a_handler():
    menu = _menu_commands() + _admin_commands()
    _primary, every = _registered_commands()
    # The Challenge League commands are served by a regex MessageHandler rather
    # than a CommandHandler, so they have no literal registration to match.
    league = {"cmulti", "cispl"}
    # These register themselves from their own handler module.
    modules = {"rcpl": "auction_league", "rewind": "rewind",
               "worldtour": "world_tour",
               "hitfest": "hitfest", "hitsix": "hitsix"}
    for command, module in modules.items():
        source = (BOT_PY.parent / "handlers" / f"{module}.py").read_text()
        assert f'"{command}"' in source, command
        assert f"from handlers.{module} import register" in SRC, module
    orphans = [c for c in menu
               if c not in every and c not in league and c not in modules]
    assert not orphans, f"menu advertises commands with no handler: {orphans}"


def test_group_only_commands_are_kept_out_of_private_menus():
    """Their handlers refuse in a DM, so listing them only promises an error."""
    private = _scopes()["private"]
    for command in _literal("GROUP_ONLY_COMMANDS"):
        assert command not in private, (
            f"/{command} refuses to run in a private chat, so it must not be "
            f"advertised there")


def test_private_only_commands_are_kept_out_of_group_menus():
    group = _scopes()["group"]
    for command in _literal("PRIVATE_ONLY_COMMANDS"):
        assert command not in group, (
            f"/{command} is a private-chat command and must not be advertised "
            f"in groups")


def test_dm_only_commands_are_kept_out_of_group_menus():
    """In a group they answer with a redirect, not with what the menu promises."""
    group = _scopes()["group"]
    for command in _dm_only():
        assert command not in group, (
            f"/{command} answers in DM only, so the group menu must not offer it")


def test_every_dm_only_command_is_still_offered_in_dms():
    """Hiding one from groups must never hide it everywhere."""
    private = set(_scopes()["private"])
    missing = sorted(_dm_only() - private)
    assert not missing, (
        f"these DM-only commands reach no private menu either: {missing}")


def test_group_and_private_together_cover_the_whole_player_menu():
    scopes = _scopes()
    covered = set(scopes["private"]) | set(scopes["group"])
    missing = sorted(set(_menu_commands()) - covered)
    assert not missing, f"player commands reaching no chat type: {missing}"


def test_career_player_command_is_published():
    assert "cmucareer" in _menu_commands()


def test_batting_order_command_is_published():
    assert "setbo" in _menu_commands()


def test_wsp_modes_stay_turned_off():
    """/wsp and /wspbot are deliberately disabled.

    The handler modules are kept on disk so past watch-mode matches stay
    viewable, which makes it easy to switch the commands back on by accident —
    this fails if anything re-registers or re-advertises them.
    """
    _primary, every = _registered_commands()
    for command in ("wsp", "wspbot"):
        assert command not in every, f"/{command} was re-registered"
        assert command not in _menu_commands(), f"/{command} was re-advertised"
