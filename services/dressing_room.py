"""What a team's spirit is worth today, told to the people who can change it.

``services.tournament_dynamics`` keeps morale, unity, the captain's form and the
fans, and puts them into the match. This is where captains see it: before the
toss (:func:`brief`, with a secret team talk to choose), and after the match
(:func:`news`, what moved and why). The website and Stats HQ use
:func:`standing` for the same figures.
"""

import html

from services import tournament_dynamics as TD
from services.tournament_dynamics_config import get_config, match_power

TALKS = {
    "attack": ("🔥 Attack", "{bat} batting, {bowl} bowling today. Morale moves more, win or lose."),
    "calm": ("🧊 Stay calm", "{bowl} bowling, {bat} batting today. Morale moves less, win or lose."),
    "together": ("🤝 Together", "No change today. Unity goes up after the match."),
}


def _points(value):
    return f"{value:+.1f}".replace("-", "−")


def captain_bonus(role, mp):
    """The captain's gift to the team, in words."""
    give = mp["captain_bonus"]
    if role == "All-rounder":
        return f"{_points(give['allrounder_bat'])} batting and bowling for everyone"
    if role == "Bowler":
        return f"{_points(give['bowler_bowl'])} bowling for all bowlers"
    return f"{_points(give['batsman_bat'])} batting for all batsmen"


def standing(session, tour, team, *, home=False, cfg=None):
    """One team's figures, with what they are worth in rating points."""
    from models import ChallengeTeam
    from services import injury_service
    from services.captain_broadcast_branding import designated_captain
    from services.xi_rules import challenge_player_category
    cfg = cfg or get_config(session)
    mp = match_power(cfg, tour.dynamics_strength)
    captain = designated_captain(session, session.get(ChallengeTeam, team.challenge_team_id)) if team.challenge_team_id else None
    hurt = captain is not None and captain.id in injury_service.unavailable_for_team(session, tour, team.challenge_team_id)[0]
    role = TD.normalize_role(challenge_player_category(captain)) if captain else None
    fans = TD.club_fans(session, team, cfg)
    spirit = TD._small_team_nudge(team.morale, team.unity, mp)
    crowd = TD.crowd_bonus(fans, mp) if home else 0.0
    on = bool(cfg["match_power_enabled"])
    return {"id": team.id, "name": team.name or "Team", "morale": team.morale, "unity": team.unity, "cpi": team.cpi,
            "momentum": team.campaign_momentum, "fans": fans, "home": home, "spirit": spirit if on else 0.0,
            "crowd": crowd if on else 0.0, "total": spirit + crowd if on else 0.0, "captain": captain.name if captain else None,
            "captain_hurt": hurt, "captain_bonus": captain_bonus(role, mp) if captain and on and not hurt else None}


def _side(row):
    from services.cl_tournament_view import _fans_text, _morale_word, _unity_word
    lines = [f"<b>{html.escape(row['name'])}</b>{' 🏠' if row['home'] else ''}",
             f"🔥 Morale <b>{row['morale']}</b>, {_morale_word(row['morale'])} · 🤝 Unity <b>{row['unity']}</b>, {_unity_word(row['unity'])}"]
    if row["captain_bonus"]:
        lines.append(f"👑 {html.escape(row['captain'])}: {row['captain_bonus']}")
    elif row["captain_hurt"]:
        lines.append(f"👑 {html.escape(row['captain'])} is injured, so no captain bonus today")
    elif not row["captain"]:
        lines.append("👑 No captain set, so no captain bonus")
    if row["home"] and row["crowd"] >= .05:
        lines.append(f"📣 {_fans_text(row['fans'])} fans at home: {_points(row['crowd'])}")
    lines.append(f"⚡ Every player: <b>{_points(row['total'])}</b>")
    return "\n".join(lines)


def brief(session, tour, first, second):
    """``(text, has_talks)`` for two team names, or None when there is nothing to say."""
    from models import TournamentTeam
    from services import league_schedule_service as lss
    if not TD.is_enabled(session, tour.id):
        return None
    teams = {(t.name or "").strip().casefold(): t for t in session.query(TournamentTeam).filter_by(tournament_id=tour.id)}
    a, b = (teams.get((name or "").strip().casefold()) for name in (first, second))
    if a is None or b is None or a is b:
        return None
    fixture = lss.fixture_for_pair(session, tour.id, a.name, b.name)
    home = fixture.home_team_id if fixture is not None else None
    cfg = get_config(session)
    if not cfg["match_power_enabled"]:
        return None
    text = "🏟 <b>Dressing room</b>\n\n" + "\n\n".join(
        _side(standing(session, tour, team, home=team.id == home, cfg=cfg)) for team in (a, b))
    worth = match_power(cfg, tour.dynamics_strength)["talk"]
    if worth:
        text += "\n\n🗣 <b>Captains, give your team talk.</b> Your choice stays secret until the match is over.\n" + "\n".join(
            f"{label}: {what.format(**{side: _points(worth * cfg['talks'][key][side]) for side in ('bat', 'bowl')})}"
            for key, (label, what) in TALKS.items())
    return text, bool(worth)


def news(report):
    """What the match did to both teams, for the result card."""
    out = []
    for row in report or []:
        was, now = row["before"], row["after"]
        moved = []
        for key, icon in (("morale", "🔥 Morale"), ("unity", "🤝 Unity")):
            step = now[key] - was[key]
            moved.append(f"{icon} {was[key]} → <b>{now[key]}</b> {'▲' if step > 0 else '▼' if step < 0 else '•'}")
        if now["fans"] is not None and was["fans"] is not None and now["fans"] != was["fans"]:
            moved.append(f"📣 Fans {now['fans'] - was['fans']:+,}")
        why = ", ".join(row["why"])
        if row.get("talk"):
            why += f" · team talk: {TALKS[row['talk']][0]}"
        out.append(f"<b>{html.escape(row['name'] or 'Team')}</b>\n{' · '.join(moved)}\n<i>{html.escape(why)}</i>")
    return "🏟 <b>Dressing room</b>\n" + "\n".join(out) if out else None
