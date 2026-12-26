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
    if state.get("captain_handovers"):
        evidence["captain_handovers"] = list(state["captain_handovers"])
    if "record_sledges" in state:
        evidence["sledges"] = list(state["record_sledges"])
        evidence["sledging_covered"] = (state.get("record_evidence_version") == 1
                                         and not bool(state.get("official_event")))
    if "impact_players" in state or state.get("record_evidence_version") == 1:
        usage = (state.get("impact_players") or {}).get("usage") or {}
        evidence["impact_players"] = [dict(rec, user_id=uid)
                                      for uid, rec in usage.items()
                                      if isinstance(rec, dict) and rec.get("used")]
    return evidence


def _key(value):
    return " ".join(str(value or "").casefold().split())


def _player(line):
    # Stable identity, scoped to the franchise. No same-name merging.
    ident = line.get("player_id")
    if ident is None:
        ident = line.get("roster_id")
    if ident is None:
        return None
    return (str(line.get("team_id") or _key(line.get("team_name"))), str(ident))


def _label(line):
    return f"{line.get('name') or 'Unknown'} ({line.get('team_name') or 'Team'})"


def _context(lines):
    return next((line["match_evidence"] for line in lines if isinstance(line.get("match_evidence"), dict)), {})


def _figures(rows, field, limit=10):
    return sorted(rows, key=lambda row: (-row[field], row["name"]))[:limit]


def verified_deliveries(lines):
    """Use only fully observed reconciled innings; legacy gaps stay unknown."""
    from services import record_telemetry
    detail = next((line["record_detail"] for line in lines
                   if isinstance(line.get("record_detail"), dict)), {})
    try:
        result = record_telemetry.analyse(detail, lines=lines)
        if result.get("invalid_reason"):
            return []
        return [e for e in result["deliveries"] if result["coverage"].get(
            str(e["innings"]), {}).get("complete")]
    except (KeyError, AttributeError, TypeError, ValueError):
        return []


def summarize(cards, category, *, rating_limit=85):
    """Build read-only leaderboards from completed played-match scorecards."""
    from collections import Counter, defaultdict
    groups = defaultdict(dict)
    counts = defaultdict(Counter)
    matches_seen = covered = 0

    def add(group, key, label, **values):
        if key is None:
            return
        row = groups[group].setdefault(key, dict(name=label, runs=0, wickets=0, matches=0,
                                                 wins=0, potm=0, balls=0, conceded=0))
        for field, value in values.items():
            row[field] += value

    for match, lines in cards:
        matches_seen += 1
        context = _context(lines)
        has_evidence = False
        if category == "positions":
            for line in lines:
                position = line.get("batting_position")
                if not isinstance(position, int) or position < 1 or not line.get("batted"):
                    continue
                key = _player(line)
                if key is None:
                    continue
                has_evidence = True
                add(position, key, _label(line), runs=int(line.get("bat_runs") or 0), matches=1)
                counts[line.get("team_name") or "Team"][position, key] += 1
        elif category == "impact":
            potm = next((line.get("match_potm") for line in lines if line.get("match_potm")), {})
            if "impact_players" in context:
                has_evidence = True
            for event in context.get("impact_players", []):
                candidates = [line for line in lines if str(line.get("roster_id")) == str(event.get("in_roster_id"))
                              and str(line.get("user_id")) == str(event.get("user_id"))]
                if not event.get("in_roster_id") or len(candidates) != 1:
                    continue
                line = candidates[0]
                team_id = (context.get("team_by_user") or {}).get(str(line.get("user_id")))
                is_potm = bool(potm.get("roster_id") is not None
                               and str(potm["roster_id"]) == str(line.get("roster_id"))
                               and _key(potm.get("team")) == _key(line.get("team_name")))
                add("impact", _player(line), _label(line), matches=1,
                    runs=int(line.get("bat_runs") or 0), wickets=int(line.get("bowl_wickets") or 0),
                    wins=int(team_id is not None and team_id == match.winner_team_id), potm=int(is_potm))
        elif category == "fights":
            has_evidence = bool(context.get("sledging_covered"))
            for event in context.get("sledges", []):
                if not event.get("escalated"):
                    continue
                # Both protagonists are explicit simulation event context, not
                # an allegation about the real people represented by the cards.
                key = (event.get("batting_team"), str(event.get("batter_rid")),
                       event.get("bowling_team"), str(event.get("bowler_rid")))
                label = (f"{event.get('batter')} ({event.get('batting_team')}) vs "
                         f"{event.get('bowler')} ({event.get('bowling_team')})")
                add("fights", key, label, matches=1)
                counts["players"][(event.get("batting_team"), str(event.get("batter_rid")),
                                    event.get("batter"))] += 1
                counts["players"][(event.get("bowling_team"), str(event.get("bowler_rid")),
                                    event.get("bowler"))] += 1
        elif category in ("rating", "gender"):
            for line in lines:
                if not (line.get("batted") or line.get("bowled")):
                    continue
                if category == "rating":
                    rating = line.get("rating")
                    if not isinstance(rating, (int, float)):
                        continue
                    has_evidence = True
                    if rating > rating_limit:
                        continue
                    add("rating", (_player(line), rating) if _player(line) else None,
                        f"{_label(line)} · {rating:g} OVR", matches=1, runs=int(line.get("bat_runs") or 0),
                        wickets=int(line.get("bowl_wickets") or 0))
                else:
                    gender = _key(line.get("gender"))
                    if gender not in ("male", "female"):
                        continue
                    has_evidence = True
                    add("gender", gender, gender.title(), matches=1, runs=int(line.get("bat_runs") or 0),
                        wickets=int(line.get("bowl_wickets") or 0), balls=int(line.get("bat_balls") or 0))
        elif category == "toss":
            user = context.get("toss_winner_user_id")
            sides = context.get("team_by_user") or {}
            if user is not None and str(user) in sides and len(sides) == 2:
                has_evidence = True
                for uid, tid in sides.items():
                    name = (context.get("managers") or {}).get(uid, {}).get("team") or f"Team #{tid}"
                    add("toss", tid, name, matches=1, wins=int(str(user) == uid))
        elif category == "manager":
            handovers = {_key(h.get("team")) for h in context.get("captain_handovers", [])}
            for uid, manager in (context.get("managers") or {}).items():
                tg = manager.get("telegram_id")
                if tg is None or _key(manager.get("team")) in handovers:
                    continue
                lines_for_side = [line for line in lines if str(line.get("user_id")) == uid]
                tid = (context.get("team_by_user") or {}).get(uid)
                if not lines_for_side or tid is None:
                    continue
                has_evidence = True
                label = str(manager.get("manager") or "").strip()
                if not label or label.lstrip("@").isdigit():
                    label = f"Unnamed manager ({manager.get('team') or 'Team'})"
                add("manager", str(tg), label, matches=1,
                    wins=int(tid == match.winner_team_id),
                    runs=sum(int(line.get("bat_runs") or 0) for line in lines_for_side),
                    wickets=sum(int(line.get("bowl_wickets") or 0) for line in lines_for_side))
        elif category in ("hands", "overs", "firstball"):
            for ball in verified_deliveries(lines):
                if category == "hands":
                    hand = _key(ball.get("batter_hand"))
                    if hand not in ("right", "left", "rhb", "lhb", "right hand", "left hand"):
                        continue
                    has_evidence = True
                    group = "RHB" if hand in ("right", "rhb", "right hand") else "LHB"
                    key = (ball.get("opponent"), str(ball.get("bowler_id") or ball.get("bid")))
                    add(group, key, f"{ball.get('bowler')} ({ball.get('opponent')})",
                        wickets=int(ball.get("bowler_wicket", False)), balls=int(ball.get("legal", False)),
                        conceded=int(ball.get("conceded") or 0))
                elif category == "overs":
                    over = ball.get("over")
                    if not isinstance(over, int) or over <= 0:
                        continue
                    has_evidence = True
                    add(f"bat {over}", (ball.get("team"), str(ball.get("batter_id") or ball.get("rid"))),
                        f"{ball.get('batter')} ({ball.get('team')})", runs=int(ball.get("bat_runs") or 0))
                    add(f"bowl {over}", (ball.get("opponent"), str(ball.get("bowler_id") or ball.get("bid"))),
                        f"{ball.get('bowler')} ({ball.get('opponent')})", wickets=int(ball.get("bowler_wicket", False)))
                else:
                    # First legal ball, not the first delivery attempt. Spell
                    # evidence comes from the live recorder, not a guessed gap
                    # on a partial historical scorecard.
                    if not isinstance(ball.get("legal_before"), int) or not isinstance(ball.get("bowler_balls_before"), int):
                        continue
                    has_evidence = True
                    if not ball.get("legal"):
                        continue
                    key = (ball.get("opponent"), str(ball.get("bowler_id") or ball.get("bid")))
                    if ball.get("innings") == 1 and ball["legal_before"] == 0:
                        add("match", key, f"{ball.get('bowler')} ({ball.get('opponent')})",
                            wickets=int(ball.get("bowler_wicket", False)), balls=1)
                    if ball["bowler_balls_before"] == 0:
                        add("bowler", key, f"{ball.get('bowler')} ({ball.get('opponent')})",
                            wickets=int(ball.get("bowler_wicket", False)), balls=1)
                    if ball.get("spell_first_legal_ball") is True:
                        add("spell", key, f"{ball.get('bowler')} ({ball.get('opponent')})",
                            wickets=int(ball.get("bowler_wicket", False)), balls=1)
        elif category == "coverage":
            has_evidence = bool(context)
            for field in ("match_evidence", "record_detail", "match_potm"):
                if any(line.get(field) for line in lines):
                    counts["coverage"][field] += 1
            if context.get("sledging_covered"):
                counts["coverage"]["sledging"] += 1
            if "impact_players" in context:
                counts["coverage"]["impact"] += 1
            if any(line.get("batting_position") for line in lines):
                counts["coverage"]["batting_positions"] += 1
            if "toss_winner_user_id" in context and context["toss_winner_user_id"] is not None:
                counts["coverage"]["toss"] += 1
        covered += int(has_evidence)
    return dict(groups={group: list(rows.values()) for group, rows in groups.items()},
                counts=counts, covered=covered, matches=matches_seen)


def dependency(cards, team, names, threshold):
    """Wins and defeats when every named player actually batted at <= threshold."""
    wins, losses, ties, unknown = [], [], [], 0
    for match, lines in cards:
        own = [line for line in lines if _key(line.get("team_name")) == _key(team)]
        if not own:
            continue
        selected = [[line for line in own if _key(line.get("name")) == _key(name)] for name in names]
        if any(len(rows) != 1 or not rows[0].get("batted") for rows in selected):
            unknown += 1
            continue
        runs = [int(rows[0].get("bat_runs") or 0) for rows in selected]
        if any(run > threshold for run in runs):
            continue
        user = own[0].get("user_id")
        if user == match.host_user_id:
            tid = match.team1_id
        elif user == match.target_user_id:
            tid = match.team2_id
        else:
            unknown += 1
            continue
        entry = (match.match_no or match.id, runs)
        if match.winner_team_id is None:
            ties.append(entry)
        elif match.winner_team_id == tid:
            wins.append(entry)
        else:
            losses.append(entry)
    return wins, losses, ties, unknown
