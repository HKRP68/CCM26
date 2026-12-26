"""Small permanent tournament evidence alongside the existing scorecard rows.

No inferred ratings, substitutions or simulated disciplinary incidents for
legacy matches. No changes to match outcomes or RNG.
"""


def match_context(state):
    sides = {}
    for side in ("bat", "bowl"):
        uid = state.get(f"{side}_team_id")
        tg = state.get(f"{side}_user_tg")
        if uid is not None:
            sides[str(uid)] = dict(team=state.get(f"{side}_team_name"),
                                   telegram_id=tg,
                                   manager=(state.get("user_names") or {}).get(str(tg)))
    evidence = dict(version=1, pitch=state.get("pitch_type"),
                    stadium=state.get("stadium"), managers=sides)
    if "record_sledges" in state:
        evidence["sledges"] = list(state["record_sledges"])
        evidence["sledging_covered"] = not bool(state.get("official_event"))
    if "impact_players" in state:
        usage = (state.get("impact_players") or {}).get("usage") or {}
        evidence["impact_players"] = [dict(rec, user_id=uid)
                                      for uid, rec in usage.items()
                                      if isinstance(rec, dict) and rec.get("used")]
    return evidence
