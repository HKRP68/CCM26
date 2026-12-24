"""Game config service — admin-tunable economy values.

Reads from the GameConfig table (single-row). If no row exists, returns
the baked-in defaults. Cache invalidated by save_config().
"""

import logging
from datetime import datetime
from time import monotonic

from config import AI_MATCH_REWARD_DAILY_CAP
from models import GameConfig

logger = logging.getLogger(__name__)


# Default values — used if no row in DB
DEFAULTS = {
    "match_win_coins_per_over": 300,
    "match_win_gems_per_over": 1.0,
    "match_loss_coins_per_over": 150,
    "match_loss_gems_per_over": 0.5,
    "ai_match_reward_daily_cap": AI_MATCH_REWARD_DAILY_CAP,
    # Master kill-switch for the Auction Intelligence modules. ON by default
    # (framework available); each module is still OFF per auction until an admin
    # enables it on the auction. OFF force-disables every module everywhere.
    "auction_intel_enabled": True,
    "gspin_gem_min": 3,
    "gspin_gem_max": 150,
    "daily_coins": 1500,
    "daily_gems": 0,
    "daily_streak_bonus_coins": 60,
    "daily_streak_bonus_gems": 0,
    "spin_ad_quota": 5,
    "daily_ad_quota": 5,
    "spin_nofill_grace": 2,
    # 0 = a watched ad pays out immediately. See services/quota_service.py for
    # why spacing rewarded ads out is off by default.
    "ad_reward_gap_minutes": 0,
    "debut_coins": 1500,
    "debut_gems": 30,
    # Simulation tuning — applied as additive % points after all modifiers.
    # The default values fix the "too many dots, not enough singles" feedback.
    "sim_dot_adjust": -10.0,
    "sim_one_adjust": 6.0,
    "sim_two_adjust": 3.0,
    "sim_four_adjust": 0.5,
    "sim_six_adjust": 0.3,
    "sim_wicket_adjust": 0.0,
    "sim_extras_adjust": 0.0,
    # Player market
    "market_min_rating": 87,
    "market_default_slots": 6,
    "market_refresh_hour_ist": 0,
    "market_refresh_interval_hours": 24,
    # A player listed by the auto-reroll stays out of it for this many days.
    "market_repeat_cooldown_days": 4,
    "trait_market_default_slots": 5,
    # Each market runs its own schedule — see models.GameConfig for why.
    "trait_market_refresh_interval_hours": 24,
    "trait_market_refresh_start_hour_ist": 0,
    # Scorecard accent colors (hex strings)
    "scorecard_color_inn1": "#c41e3a",
    "scorecard_color_inn2": "#00c9a7",
    "scorecard_diwali_theme": False,
    "scorecard_theme": None,
    "scorecard_text_settings": None,
    # The summary card's script flourish. Off means the reference's literal
    # "Game Changer!"; on names what the player actually did (Five For!,
    # Century!, Match Winner!).
    "scorecard_dynamic_flourish": False,
    # Post the Player of the Match's collectible card as a second photo after
    # the summary card. On by default — but suppressed while the card is drawn
    # into the summary card itself (below), so it is never posted twice.
    "scorecard_potm_card": True,
    # Draw the Player of the Match's collectible card inside the summary card,
    # beside the winner's name. On by default.
    "scorecard_potm_card_inline": True,
    # Which cards /wpm and /cm post to the lobby chat on completion.
    "wpm_result_cards": "summary",
    # The ISPL over-by-over scoreboard as a picture (services/ispl_card_image.py).
    "ispl_graphic_card": False,
    "threetc_graphic_card": True,
    "cipl_graphic_card": False,
    # Comma-separated chat ids; empty means every chat.
    "cipl_graphic_chats": None,
    # Maintenance mode
    "is_maintenance": False,
    "maintenance_message": None,
    "maintenance_until": None,
    "maintenance_started_at": None,
    "maintenance_bypass_ids": None,
    # Extra Telegram IDs who review team logos and CMU News (on top of the bot
    # admins/owners from the environment). See services/admin_ids.py.
    "approval_reviewer_ids": None,
    # Rookie mode — the membership gate. OFF by default: the bot stays open to
    # everyone until an admin turns it on. See services/rookie_gate.py.
    "rookie_mode": False,
    "rookie_message": None,
    # Forced Official GC join — OFF by default. See services/gc_gate.py.
    "force_gc_join": False,
    "gc_join_message": None,
    "official_group_id": None,
    "official_group_link": None,
    "branding_group_username": None,
    # Retention: guided first session + comeback DMs.
    "onboarding_enabled": True,
    "comeback_enabled": True,
    "comeback_rewards_json": None,
    "tournament_allowed_ids": None,
    # Match gameplay style. Telegram restores the original in-chat buttons;
    # webapp opts every newly started match into the Mini App board.
    "match_style": "telegram",
    "challenge_max_overs": 2,
    "allow_same_team_challenge": False,
    "chemistry_variety_target": 4,
    "chemistry_variety_versions_json": None,
    # Challenge Draft (/cdraft) player pool: the rating BAND every slot draws
    # from, the JSON list of Player.version labels a draft may deal (NULL/empty
    # = all), and how far apart the two cards offered in one slot may be.
    # Read through services.cdraft_service.load_settings, which falls back to
    # the CDRAFT_* environment defaults for anything unset here.
    "cdraft_rating_min": 78,
    "cdraft_rating_max": 88,
    "cdraft_versions_json": None,
    "cdraft_pair_spread": 1,
    # Player card rendering style + admin-uploaded template settings
    "card_style": "tier",
    "card_template_image_path": None,
    "card_template_area_code": None,
    "card_template_show_portrait": True,
    "card_template_font_path": None,
    "card_template_settings": None,
    # Shared caption under every /CMUshop image
    "cmushop_caption": "",
    # Career Player weekly quests and streak jackpot
    "career_quest_gems": 15,
    "career_streak_weeks": 4,
    "career_streak_bonus_gems": 100,
    # Career Player name / country changes. The first is free; the rest are sold
    # on this ladder and only while career_paid_changes_open is on.
    "career_change_price_2": 300,
    "career_change_price_3": 500,
    "career_change_price_step": 250,
    "career_paid_changes_open": False,
    "career_custom_names_open": True,
    "career_custom_names_need_approval": True,
    "career_name_blocklist": None,
    # Innocent words that contain a banned one ("scunthorpe"); cut out of a
    # name before the blocklist is checked. Shared by team and career names.
    "name_allowlist": None,
    # Elite Signing Bonus — a limited-time offer, not a permanent rule. These
    # defaults reproduce what shipped hard-coded (on, 96+, 0.1%, no end date);
    # read them through services/buy_bonus.py, which applies the window.
    "gem_bonus_enabled": True,
    "gem_bonus_min_rating": 96,
    "gem_bonus_bps": 10,
    "gem_bonus_starts_at": None,
    "gem_bonus_ends_at": None,
}


MATCH_STYLES = {"telegram", "webapp"}

CARD_STYLES = {"tier", "template"}


def get_scorecard_theme(session=None):
    """Read the theme fresh so website saves reach separate bot processes."""
    from services.scorecard_theme_catalog import theme_from_config
    return theme_from_config(_refresh(session))


# Valid completion-card tokens for /wpm and /cm, in the order they should be
# posted to the lobby chat (innings reading order, summary last).
WPM_RESULT_CARD_TOKENS = ("bat1", "bowl1", "bat2", "bowl2", "summary")


def get_wpm_result_cards(session=None):
    """Return the ordered list of completion cards to post for /wpm and /cm.

    Reads fresh so a website save is picked up by a separate bot/admin process
    without a restart. Unknown tokens are dropped. The Match Summary card is
    always appended, even when the admin selected only innings cards, because
    players expect a final summary after every completed Mini-App match.
    """
    raw = _refresh(session).get("wpm_result_cards") or "summary"
    chosen = {t.strip().lower() for t in str(raw).split(",") if t.strip()}
    ordered = [t for t in WPM_RESULT_CARD_TOKENS if t in chosen]
    if "summary" not in ordered:
        ordered.append("summary")
    return ordered


def get_challenge_max_overs(session=None):
    """Return the website-configured /cm innings limit for newly started matches."""
    try:
        return max(1, min(20, int(_refresh(session).get("challenge_max_overs", 2))))
    except (TypeError, ValueError):
        return 2


def get_allow_same_team_challenge(session=None):
    """Return whether league challenges may use the same team for both players."""
    return bool(_refresh(session).get("allow_same_team_challenge", False))


def get_card_style(session=None):
    """Return the global player-card design for all generated cards.

    Reads fresh (like get_match_style) so a website change is picked up by a
    separate bot process without a restart. Unknown/missing values fall back to
    the built-in tier card.
    """
    style = str(_refresh(session).get("card_style") or "tier").lower()
    return style if style in CARD_STYLES else "tier"


def get_match_style(session=None):
    """Return the global gameplay style for newly started matches.

    Unknown or missing values safely fall back to the original Telegram flow.
    """
    # Refresh instead of using the process-local cache: the admin website and
    # Telegram bot commonly run as separate processes, and a website save must
    # affect the next match without requiring a bot restart.
    style = str(_refresh(session).get("match_style") or "telegram").lower()
    return style if style in MATCH_STYLES else "telegram"


# Module-level cache (refreshed when admin saves)
_CACHE = {"data": None, "loaded_at": None}
_CHEMISTRY_CACHE = {"data": None, "loaded_at": 0.0}
_ISPL_CARD_CACHE = {"on": None, "loaded_at": float("-inf")}
_THREETC_CARD_CACHE = {"on": None, "loaded_at": float("-inf")}
_CIPL_CARD_CACHE = {"on": None, "chats": frozenset(), "loaded_at": float("-inf")}


def get_chemistry_config():
    """Pick up website changes across bot workers within five seconds.

    Chemistry is also read during play, so avoid a database query per delivery.
    Keep this separate from the unbounded general config cache.
    """
    now = monotonic()
    if (_CHEMISTRY_CACHE["data"] is None
            or now - _CHEMISTRY_CACHE["loaded_at"] >= 5):
        data = _refresh()
        _CHEMISTRY_CACHE.update(data={
            key: data.get(key, DEFAULTS[key]) for key in
            ("chemistry_variety_target", "chemistry_variety_versions_json")
        }, loaded_at=now)
    return dict(_CHEMISTRY_CACHE["data"])


def get_ispl_graphic_card():
    """Whether ISPL cards carry the picture. A website change lands in 15s."""
    return _picture_switch(_ISPL_CARD_CACHE, "ispl_graphic_card")


def get_threetc_graphic_card():
    """Whether 3TC cards carry the picture. On unless an admin unticks it."""
    return _picture_switch(_THREETC_CARD_CACHE, "threetc_graphic_card")


def get_cipl_graphic_card(chat_id, *, read=True):
    """Whether league match cards in this chat carry the picture.

    ``read=False`` answers from the last reading and never touches the
    database, so it is safe on the event loop. Never read yet means no.
    """
    if read:
        _picture_switch(_CIPL_CARD_CACHE, "cipl_graphic_card", chats="cipl_graphic_chats")
    chats = _CIPL_CARD_CACHE["chats"]
    return bool(_CIPL_CARD_CACHE["on"]) and (not chats or str(chat_id) in chats)


def _picture_switch(cache, key, chats=None):
    now = monotonic()
    if now - cache["loaded_at"] >= 15:
        try:
            data = _refresh(strict=True)
            value = data.get(key)
            on = DEFAULTS[key] if value is None else bool(value)
            if chats:
                cache["chats"] = frozenset(str(data.get(chats) or "").replace(",", " ").split())
        except Exception:
            # A failed read is not "off": keep the pictures as they were.
            logger.warning("%s could not be read; keeping it as it was", key, exc_info=True)
            on = DEFAULTS[key] if cache["on"] is None else cache["on"]
        cache.update(on=on, loaded_at=now)
    return cache["on"]


def get_config(session=None, *, fresh=False, strict=False):
    """Return current config as a dict. Uses cache unless ``fresh=True``.

    If session is None, opens its own short-lived session.
    """
    if not fresh and _CACHE["data"] is not None:
        return _CACHE["data"]
    return _refresh(session, strict=strict)


def _refresh(session=None, *, strict=False):
    """Load fresh from DB into cache."""
    own = False
    if session is None:
        from database import get_session
        session = get_session()
        own = True
    try:
        row = session.query(GameConfig).first()
        if row:
            data = {k: getattr(row, k) for k in DEFAULTS.keys()}
        else:
            data = dict(DEFAULTS)
        _CACHE["data"] = data
        _CACHE["loaded_at"] = datetime.utcnow()
        return data
    except Exception:
        if strict:
            raise
        logger.exception("config refresh failed; falling back to defaults")
        return dict(DEFAULTS)
    finally:
        if own:
            session.close()


def save_config(session, updates, updated_by=None, allow_null=()):
    """Update config values. updates is a dict of column→value pairs.

    A ``None`` value normally means "leave this one alone", so a caller can
    send a partial form without wiping the fields it didn't ask about. Keys
    named in ``allow_null`` are the exception: for those, ``None`` is a real
    value and clears the column. Nullable settings need it — an emptied date
    field has to be able to actually remove the date.
    """
    row = session.query(GameConfig).first()
    if not row:
        row = GameConfig()
        session.add(row)
        session.flush()
    from services.scorecard_theme_catalog import DIWALI, NORMAL, THEME_BY_KEY, theme_from_config
    previous_theme = theme_from_config({"scorecard_theme": row.scorecard_theme,
                                       "scorecard_diwali_theme": row.scorecard_diwali_theme})
    updates = dict(updates)
    if updates.get("scorecard_theme") is not None:
        selected = str(updates["scorecard_theme"]).strip().lower()
        if selected not in THEME_BY_KEY:
            raise ValueError("Choose one valid scorecard theme.")
        updates["scorecard_theme"] = selected
        updates["scorecard_diwali_theme"] = selected == DIWALI
    elif updates.get("scorecard_diwali_theme") is not None:
        # Compatibility for older callers; both fields represent one choice.
        updates["scorecard_theme"] = DIWALI if updates["scorecard_diwali_theme"] else NORMAL
    for k, v in updates.items():
        if k in DEFAULTS and (v is not None or k in allow_null):
            setattr(row, k, v)
    row.updated_at = datetime.utcnow()
    if updated_by:
        row.updated_by = updated_by
    session.flush()
    current_theme = theme_from_config({"scorecard_theme": row.scorecard_theme,
                                      "scorecard_diwali_theme": row.scorecard_diwali_theme})
    if current_theme != previous_theme:
        # Telegram file_ids refer to rendered pixels. Forget the old variant
        # so /lastscorecard redraws using the newly selected theme. Payloads
        # and delivery history stay intact; this commits with the setting.
        from models import MatchScorecardImage
        session.query(MatchScorecardImage).filter(
            MatchScorecardImage.file_id.isnot(None)
        ).update({MatchScorecardImage.file_id: None}, synchronize_session=False)
    # Invalidate cache so next get_config re-reads
    _CACHE["data"] = None
    _CHEMISTRY_CACHE["data"] = None
    _ISPL_CARD_CACHE["loaded_at"] = float("-inf")
    return row


def reset_to_defaults(session, updated_by=None):
    """Reset all config to defaults."""
    return save_config(session, DEFAULTS, updated_by=updated_by)
