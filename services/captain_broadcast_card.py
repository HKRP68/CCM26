"""Bind stored Challenge League results to the S6 Captain Broadcast artwork."""

import base64
import hashlib
import html
import json
import re
from functools import lru_cache
from string import Template
from urllib.parse import urlsplit

from models import ChallengePlayer, ChallengeTeam, StoredAsset, Tournament, TournamentMatch, TournamentTeam
from services import captain_broadcast_branding as branding
from services import match_summary_card as base
from services.card_identity import normalise_hex, hex_to_rgb, rgb_to_hex, separate_colours
from services.tournament_summary_card import ROOT, _image_uri, readable_text

DASH = "—"
DEFAULT_COLOURS = ("#6F45F5", "#A3EF36")
NEUTRAL_COLOURS = ("#506484", "#A5BAC7")
LOGO_PATH = re.compile(r"static/challenge_leagues/[\w.-]+")


def tournament_for_payload(session, payload):
    tournament_id = payload.get("tournament_id") or payload.get("broadcast_tournament_id")
    if tournament_id:
        return session.get(Tournament, tournament_id)
    return None


def _fixture(session, tour, payload):
    query = session.query(TournamentMatch).filter_by(tournament_id=tour.id)
    if payload.get("fixture_id"):
        row = query.filter_by(id=payload["fixture_id"]).first()
        if row:
            return row
    match_id = payload.get("broadcast_match_id") or payload.get("match_no")
    if match_id:
        return query.filter_by(match_id=match_id).order_by(TournamentMatch.id.desc()).first()
    return None


def _team(session, tour, payload, index, fixture):
    broadcast_ids = payload.get("broadcast_team_ids") or (None, None)
    team_id = payload.get(f"inn{index}_challenge_team_id") or broadcast_ids[index - 1]
    tt_id = payload.get(f"inn{index}_tournament_team_id")
    if not tt_id and fixture and fixture.status == "completed":
        tt_id = getattr(fixture, f"team{index}_id")
    tt = session.get(TournamentTeam, tt_id) if tt_id else None
    if tt and tt.tournament_id != tour.id:
        tt = None
    team_id = team_id or (tt.challenge_team_id if tt else None)
    team = session.get(ChallengeTeam, team_id) if team_id else None
    if team and team.league_id != tour.league_id:
        team = None
    # Prefer the franchise's current branding. TournamentTeam can hold a
    # copied crest/colour from registration, or be the only archived reference.
    return team, tt


def _side_snapshot(team, tt, captain, index, season):
    data = branding.read_branding(team)
    captain = dict(captain or {})
    if team is None or captain.get("team_id") != team.id:
        captain = {}
    portrait = (data.get("portraits") or {}).get(str(captain.get("player_id")))
    if portrait and captain.get("player_revision") != portrait.get("player_revision"):
        portrait = None
    colours = DEFAULT_COLOURS if season == branding.SEASON else NEUTRAL_COLOURS
    preset = branding.resolve_preset(team, tt, data) if season == branding.SEASON else None
    primary = (normalise_hex(getattr(team, "primary_color", None))
               or normalise_hex(getattr(tt, "primary_color", None)))
    secondary = (normalise_hex(getattr(team, "secondary_color", None))
                 or normalise_hex(getattr(tt, "secondary_color", None)))
    code = getattr(team, "short_name", None) or getattr(tt, "short_name", None) or preset
    if preset == "HYL" and (not code or code.upper() in ("QTF", "GCG", "HYD")):
        code = "HYL"
    return {
        "team_id": getattr(team, "id", None),
        "code": code,
        "primary": branding.preset_colour(preset, "primary", primary, colours[index - 1]),
        "secondary": branding.preset_colour(preset, "secondary", secondary, colours[2 - index]),
        "artwork_revision": 4 if preset else None,
        "logo": getattr(team, "logo_url", None) or getattr(tt, "logo_url", None),
        "home": data.get("home"),
        "alternate": data.get("alternate"),
        "preset": preset,
        "captain": captain,
        "portrait": portrait,
    }


def snapshot(session, tour, payload):
    """JSON-only match branding. Uploaded paths encode immutable revisions."""
    from services.tournament_webapp import STAGE_LABEL

    fixture = _fixture(session, tour, payload)
    season = payload.get("season_number") or getattr(fixture, "season_number", None) or tour.season_number
    stage = getattr(fixture, "stage", None)
    if not stage and not (tour.schedule_generated or tour.knockout_generated):
        stage = "league"
    sides = []
    for index in (1, 2):
        team, tt = _team(session, tour, payload, index, fixture)
        sides.append(_side_snapshot(team, tt, payload.get(f"inn{index}_captain"), index, season))
    return {
        "tournament_id": tour.id,
        "tournament": tour.name,
        "season": season,
        "match": (fixture.match_no if fixture else None) or payload.get("match_no"),
        "stage": "League Stage" if stage == "league" else STAGE_LABEL.get(stage, stage),
        "venue": payload.get("stadium") or getattr(fixture, "venue", None),
        "sides": sides,
    }


def match_captain(team, xi):
    """Use a recorded XI captain first, then a declared franchise captain in that XI."""
    marked = [p for p in xi if p.get("is_captain") is True]
    if len(marked) == 1:
        player = marked[0]
    elif not marked:
        declared = branding.read_branding(team).get("captain_id")
        player = next((p for p in xi if declared and p.get("roster_id") == declared), None)
    else:
        player = None
    if player and player.get("roster_id"):
        return {"team_id": team.id, "player_id": player["roster_id"], "name": player.get("name"),
                "recorded": bool(marked)}
    return None


def captain_identity(player):
    return {"team_id": player.team_id, "player_id": player.id, "name": player.name,
            "player_revision": branding.player_revision(player)}


def playing_captains(tournament_id, sides):
    """Snapshot each starting XI's designated captain in first-batting order."""
    from database import get_session

    session = get_session()
    try:
        tour = session.get(Tournament, tournament_id)
        if not branding.eligible(tour):
            return {}
        result = {}
        for index, (team_id, xi) in enumerate(sides, 1):
            team = session.get(ChallengeTeam, team_id) if team_id else None
            if team and team.league_id == tour.league_id:
                captain = match_captain(team, xi)
                if captain:
                    player = session.get(ChallengePlayer, captain["player_id"])
                    if not player or player.team_id != team.id:
                        continue
                    identity = captain_identity(player)
                    revision = branding.read_branding(team).get("captain_revision")
                    if not captain["recorded"] and revision != identity["player_revision"]:
                        continue
                    captain = identity
                result[f"inn{index}_captain"] = captain
        return result
    finally:
        session.close()


@lru_cache(maxsize=32)
def _crest_uri(blob):
    return _image_uri(blob)


def _crest(session, url):
    try:
        path = urlsplit(url or "").path.lstrip("/")
    except ValueError:
        return None
    if not LOGO_PATH.fullmatch(path):
        return None
    from services.asset_store import absolute_path

    try:
        with open(absolute_path(path), "rb") as handle:
            blob = handle.read(8 * 1024 * 1024 + 1)
    except OSError:
        blob = session.query(StoredAsset.data).filter_by(key=path).scalar()
    return _crest_uri(blob) if blob and len(blob) <= 8 * 1024 * 1024 else None


def _rows(rows, data, *, bowling=False, team_name=None):
    """Keep the caller's top-four order and never derive a missing figure."""
    result = []
    for row in (rows or [])[:4]:
        name = row.get("name") or DASH
        impact = bool(row.get("impact"))
        if impact and str(name).lower().endswith(base.IMPACT_SUFFIX):
            name = name[:-len(base.IMPACT_SUFFIX)].rstrip()
        player_id = data.get("potm_roster_id")
        if data.get("potm_name") and player_id is not None and row.get("roster_id") is not None:
            potm = str(player_id) == str(row["roster_id"]) and (
                not data.get("potm_team") or base._same_player(team_name, data["potm_team"]))
        else:
            potm = (base._same_player(name, data.get("potm_name"))
                    and (not data.get("potm_team") or base._same_player(team_name, data["potm_team"])))
        flags = {"impact": impact, "potm": potm}
        if bowling:
            wickets, runs = row.get("wickets"), row.get("runs")
            value = f"{_value(wickets)}/{_value(runs)}" if wickets is not None or runs is not None else DASH
            result.append([name, value, _value(row.get("overs")), flags])
        else:
            runs = row.get("runs")
            star = "*" if runs is not None and row.get("out") is False else ""
            balls = row.get("balls")
            value = f"{_value(runs)}{star}"
            if balls is not None:
                value += f" ({balls})"
            result.append([name, value, flags])
    return result


def _value(value):
    return DASH if value is None or value == "" else str(value)


def _potm_figures(data):
    if not data.get("potm_name"):
        return DASH
    # Scorecards already store human-readable figures, including bowling
    # workload and not-outs that would be lost by reformatting the string.
    if data.get("potm_stats"):
        return str(data["potm_stats"]).replace(" | ", "  •  ")
    metrics = base._potm_metrics(
        None, data.get("potm_runs"), data.get("potm_balls"), data.get("potm_fours"),
        data.get("potm_sixes"), data.get("potm_sr"), wickets=data.get("potm_wickets"),
        conceded=data.get("potm_conceded"), overs=data.get("potm_overs"),
        economy=data.get("potm_economy"), dots=data.get("potm_dots"))
    return "  •  ".join(str(value) for value, _ in metrics[:2] if value != DASH) or DASH


def _ink(colour):
    return "#FFFFFF" if readable_text(hex_to_rgb(colour)) == (255, 255, 255) else "#101014"


def preview_header(side, mode, preset, *, remove=False):
    """Resolve a branding-preview header so its colour tracks the side's live
    colours and the chosen Season 6 preset, matching the saved render.

    Returns ``(uri_or_None, is_custom)``. A saved custom upload is kept as-is
    (uploads are never recoloured) unless it is being removed; otherwise the
    season artwork is regenerated from the current colours so the preview never
    shows a stale colourway or a static bundled fallback.
    """
    if side["custom"].get(mode) and not remove:
        return side[mode], True
    if preset in branding.presets():
        return branding.season_artwork(preset, mode, side["primary"], side["secondary"]), False
    return None, False


def _side_view(session, side, name, pose):
    preset = side.get("preset")
    revision = side.get("artwork_revision")
    catalogue = branding.presets() if revision == 4 else branding.legacy_presets()
    art = {}
    custom = {}
    for mode in branding.HEADER_MODES:
        art[mode] = branding.artwork_uri(session, side.get(mode))
        custom[mode] = bool(art[mode])
        if not art[mode] and preset in catalogue:
            if revision == 4:
                art[mode] = branding.season_artwork(preset, mode, side["primary"], side["secondary"])
            else:
                art[mode] = branding.bundled(f"{preset.lower()}-{mode}.webp")
    portrait = side.get("portrait") or {}
    reference = catalogue.get(preset, {})
    exact = (not any(custom.values()) and all(
        str(reference.get(colour, "")).lower() == side[colour].lower()
        for colour in ("primary", "secondary")))
    return {
        "name": name, "code": side.get("code") or base._initials(name),
        "primary": side["primary"], "secondary": side["secondary"],
        "ink": reference["ink"] if exact else _ink(side["primary"]),
        "altInk": reference["altInk"] if exact else _ink(side["secondary"]),
        "preset": preset if exact else None, "custom": custom,
        "artwork_revision": revision,
        "logo": _crest(session, side.get("logo")), **art,
        "captain": {"name": side["captain"].get("name"),
                    "photo": branding.artwork_uri(session, portrait),
                    **{k: portrait.get(k) for k in ("width", "height", "anchor")},
                    **branding.settings({**portrait, **(pose or {})})},
    }


def _colour_distance(a, b):
    return sum((x - y) ** 2 for x, y in zip(hex_to_rgb(a), hex_to_rgb(b)))


@lru_cache(maxsize=1)
def _alternate_matchups():
    return json.loads((branding.ART / "alternate-matchups.json").read_text(encoding="utf-8"))


def header_modes(sides, overrides=None):
    """Use an alternate palette for close primary colours, preserving team A where possible."""
    overrides = overrides or (None, None)
    a, b = sides
    if any(v in branding.HEADER_MODES for v in overrides):
        return [v if v in branding.HEADER_MODES else "home" for v in overrides]
    if (not a.get("artwork_revision") and not b.get("artwork_revision")
            and a.get("preset") and b.get("preset") and a["preset"] != b["preset"]):
        return _alternate_matchups().get(f"{a['preset']}-{b['preset']}", ["home", "home"])
    if separate_colours(hex_to_rgb(a["primary"]), hex_to_rgb(b["primary"])) == hex_to_rgb(b["primary"]):
        return ["home", "home"]
    choices = (("home", "alternate"), ("alternate", "home"), ("alternate", "alternate"), ("home", "home"))
    return max(choices, key=lambda pair: _colour_distance(
        a["primary" if pair[0] == "home" else "secondary"],
        b["primary" if pair[1] == "home" else "secondary"]))


def view_data(session, payload, saved, *, headers=None, poses=None):
    sides = []
    innings = []
    names = [str(payload.get(f"inn{index}_team") or "Franchise") for index in (1, 2)]
    for index, (side, name) in enumerate(zip(saved["sides"], names), 1):
        key = f"inn{index}"
        rows = (payload.get("top_per_team") or {}).get(key) or {}
        sides.append(_side_view(session, side, name, (poses or {}).get(index)))
        innings.append({
            "runs": _value(payload.get(f"{key}_runs")),
            "wickets": _value(payload.get(f"{key}_wickets")),
            "overs": _value(payload.get(f"{key}_overs")),
            "batting": _rows(rows.get("batters"), payload, team_name=name),
            "bowling": _rows(rows.get("bowlers"), payload, bowling=True, team_name=names[2-index]),
        })
    is_s6 = saved["season"] == branding.SEASON
    art = {}
    if is_s6:
        art.update(stadium=branding.bundled("stadium.webp"),
                   mark=branding.bundled("mark.png"), finalMark=branding.bundled("finalMark.png"),
                   pattern=branding.bundled("pattern.webp"), cover=branding.bundled("cover.webp"))
    modes = header_modes(sides, headers)
    if not any(headers or ()) and not all(side.get("preset") for side in sides):
        first, second = ("primary" if mode == "home" else "secondary" for mode in modes)
        a, b = sides
        current = hex_to_rgb(b[second])
        separated = separate_colours(hex_to_rgb(a[first]), current)
        if separated != current:
            b[second] = rgb_to_hex(separated)
            b["ink" if second == "primary" else "altInk"] = _ink(b[second])
    winner = payload.get("winner_name")
    margin = payload.get("win_margin_text") or winner or DASH
    if str(winner or "").casefold() in {"tied", "match tied", "tie", "no result", "match complete"}:
        winner = None
    return {
        **{k: saved.get(k) for k in ("tournament", "season", "match", "stage", "venue")},
        "innings": innings, "sides": sides, "modes": modes,
        "winner": winner, "margin": margin, "potm": payload.get("potm_name") or DASH,
        "potmFigures": _potm_figures(payload), "art": art, "isS6": is_s6,
        "oversLabel": "BALLS" if payload.get("is_hundred") else "OVERS",
        "preview": bool(payload.get("preview")),
    }


def preview_view(session, teams, captains, *, tournament, season, headers=None, poses=None):
    """Isolate the admin sample from the full match and replay paths."""
    from services.tournament_summary_card import preview_payload

    sample = preview_payload(tournament_name=tournament)
    sample["preview"] = True
    for index, team in enumerate(teams, 1):
        if team:
            sample[f"inn{index}_team"] = team.name
    sample["winner_name"] = sample["potm_team"] = sample["inn2_team"]
    saved = {
        "tournament": tournament, "season": season, "match": sample["match_no"],
        "stage": "League Stage", "venue": sample["stadium"],
        "sides": [_side_snapshot(team, None, captain, index, season)
                  for index, (team, captain) in enumerate(zip(teams, captains), 1)],
    }
    return view_data(session, sample, saved, headers=headers, poses=poses)


@lru_cache(maxsize=1)
def _template():
    template = Template((ROOT / "templates/graphics/captain_broadcast.html").read_text(encoding="utf-8"))
    script = (ROOT / "static/js/captain-broadcast.js").read_text(encoding="utf-8")
    digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
    return template, script, digest


def build_html(view):
    payload = (json.dumps(view, ensure_ascii=True).replace("<", "\\u003c")
               .replace(">", "\\u003e").replace("&", "\\u0026"))
    title = html.escape(str(view.get("tournament") or "Captain Broadcast"))
    template, script, digest = _template()
    return template.substitute(title=title, payload=payload, script=script, digest=digest)
