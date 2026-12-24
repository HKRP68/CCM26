"""Presentation of committed, conditional tournament simulations.

Fixture IDs are not live Match IDs. Reuse the regular card renderer without
inventing a Match, replay checkpoint, rewards, or human-player evidence.
"""
import json

from services import scorecard_delivery as sd


def overs(balls):
    return f"{balls // 6}.{balls % 6}"


def _dismissal(event):
    bowler = event.get("bowler") or "—"
    if event.get("how") == "caught":
        return f"c {event.get('fielder') or '—'} b {bowler}"
    if event.get("how") == "lbw":
        return f"lbw b {bowler}"
    if event.get("how") == "bowled":
        return f"b {bowler}"
    return "out"


def build(tour, fixture, first, second):
    """Build cards only from the saved simulation, never from a fresh draw."""
    try:
        lines = json.loads(fixture.scorecard_json or "[]")
    except (TypeError, ValueError):
        return None
    if not isinstance(lines, list) or not lines or not all(isinstance(x, dict) for x in lines):
        return None
    detail = next((x.get("record_detail") for x in lines if x.get("record_detail")), {})
    if not isinstance(detail, dict) or not detail.get("simulated"):
        return None
    deliveries = detail.get("deliveries") or []
    cards, cut = [], {}
    report = [f"{tour.name} | Match {fixture.match_no or fixture.id}",
              "SIMULATED MATCH — conditional result, not a human-played match",
              f"{first.name} vs {second.name}", fixture.result_text or ""]
    saved_conditions = next((x.get("simulation_conditions") for x in lines
                             if isinstance(x.get("simulation_conditions"), dict)), {})
    pitch = next((x.get("played_pitch") for x in lines if x.get("played_pitch")), fixture.pitch_type)
    chips = []
    for key, label in (("day_night", "Session"), ("weather", "Weather"), ("dew", "Dew")):
        if saved_conditions.get(key) is not None:
            chips.append((key, label, str(saved_conditions[key])))
    if pitch:
        report.append(f"Pitch: {pitch}")
    if fixture.venue:
        report.append(f"Venue: {fixture.venue}")
    report.extend(f"{label}: {value}" for _, label, value in chips)
    common = dict(tournament_id=tour.id, season_number=fixture.season_number,
                  fixture_id=fixture.id, match_no=fixture.match_no, stadium=fixture.venue,
                  match_title="SIMULATED MATCH")
    for n, bat, bowl in ((1, first, second), (2, second, first)):
        events = [e for e in deliveries if e.get("innings") == n]
        runs, wickets, balls = (int(getattr(fixture, f"inn{n}_{key}") or 0)
                                for key in ("runs", "wickets", "balls"))
        bats = [x for x in lines if x.get("batting_first") == (n == 1)]
        bowls = [x for x in lines if x.get("batting_first") == (n != 1)]
        if (len(bats) != 11 or len(bowls) != 11
                or sum(int(e.get("team_runs") or 0) for e in events) != runs
                or sum(bool(e.get("wicket")) for e in events) != wickets
                or sum(bool(e.get("legal")) for e in events) != balls
                or sum(int(x.get("bat_runs") or 0) for x in bats) != runs
                or sum(int(x.get("bowl_runs") or 0) for x in bowls) != runs
                or sum(int(x.get("bat_balls") or 0) for x in bats) != balls
                or sum(int(x.get("bowl_balls") or 0) for x in bowls) != balls
                or sum(bool(x.get("bat_out")) for x in bats) != wickets
                or sum(int(x.get("bowl_wickets") or 0) for x in bowls) != wickets):
            return None
        dismissals, fow, feed = {}, [], []
        running = legal = lost = 0
        by_over = [[], []]
        for e in events:
            if len(by_over[0]) <= legal // 6 and (legal < balls or not by_over[0]):
                by_over[0].append(0); by_over[1].append(0)
            by_over[0][-1] += int(e.get("team_runs") or 0)
            by_over[1][-1] += int(bool(e.get("wicket")))
            label = f"{legal // 6}.{legal % 6 + 1}"
            running += int(e.get("team_runs") or 0)
            legal += int(bool(e.get("legal")))
            if e.get("wicket"):
                lost += 1
                dismissals[str(e.get("rid"))] = _dismissal(e)
                fow.append((lost, running, overs(legal)))
            outcome = _dismissal(e) if e.get("wicket") else str(e.get("team_runs", 0))
            feed.append(f"{label}  {e.get('bowler', '—')} to {e.get('batter', '—')} | {outcome} | {running}/{lost}")
        batting, bowling = [], []
        for x in bats:
            b, rr = int(x.get("bat_balls") or 0), int(x.get("bat_runs") or 0)
            status = "out" if x.get("bat_out") else "not_out" if x.get("batted") or b else "dnb"
            batting.append(dict(name=x["name"], rating=x.get("rating", "—"), runs=rr,
                balls=b, fours=x.get("bat_fours", 0), sixes=x.get("bat_sixes", 0),
                strike_rate=round(rr*100/b, 1) if b else 0, status=status,
                dismissal=dismissals.get(str(x.get("roster_id")), "out") if status == "out"
                else "not out" if status == "not_out" else "did not bat"))
        for x in bowls:
            b, rr, w = (int(x.get(k) or 0) for k in ("bowl_balls", "bowl_runs", "bowl_wickets"))
            if b:
                bowling.append(dict(name=x["name"], rating=x.get("rating", "—"),
                    overs=overs(b), maidens=x.get("maidens", 0), dots=x.get("bowl_dots", 0),
                    runs_conceded=rr, wickets=w, economy=round(rr*6/b, 2),
                    strike_rate=round(b/w, 1) if w else None))
        def team_fields(team, players):
            return dict(team_name=team.name, team_user_id=players[0].get("user_id"),
                        tournament_team_id=team.id, challenge_team_id=team.challenge_team_id)
        batting_payload = dict(common, **team_fields(bat, bats), opponent_name=bowl.name,
            total_runs=runs, total_wickets=wickets, overs_str=overs(balls),
            batsmen_rows=batting, fall_of_wickets=fow,
            extras_dict=dict(total=0, wd=0, nb=0, b=0, lb=0), is_first_innings=n == 1)
        if n == 2:
            batting_payload.update(target=fixture.inn1_runs+1,
                                   chase_outcome="won" if runs > fixture.inn1_runs else "lost")
        bowling_payload = dict(common, **team_fields(bowl, bowls), opponent_name=bat.name,
            opp_score=runs, opp_wickets=wickets, opp_overs=overs(balls),
            bowlers_rows=bowling, fall_of_wickets=fow, is_first_innings=n == 1)
        cut[f"inn{n}"] = by_over
        bowling_payload.update(over_runs=by_over[0], over_wickets=by_over[1], overs_total=tour.overs)
        cards.extend([dict(card_type=sd.CARD_BATTING, innings=n, payload=batting_payload),
                      dict(card_type=sd.CARD_BOWLING, innings=n, payload=bowling_payload)])
        report.extend(["", f"INNINGS {n} | {bat.name} {runs}/{wickets} ({overs(balls)})",
                       "BATTER | R (B) | 4s | 6s | SR | DISMISSAL"])
        report.extend(f"{x['name']} | {x['runs']} ({x['balls']}) | {x['fours']} | {x['sixes']} | {x['strike_rate']} | {x['dismissal']}" for x in batting)
        report.append(f"BOWLING — {bowl.name} | O-M-R-W | ECON | DOTS")
        report.extend(f"{x['name']} | {x['overs']}-{x['maidens']}-{x['runs_conceded']}-{x['wickets']} | {x['economy']} | {x['dots']}" for x in bowling)
        report.append("Fall of wickets: " + ", ".join(f"{r}/{w} ({o})" for w,r,o in fow))
        report.extend(["Extras: 0", "", "BALL BY BALL", *feed])
    award = next((x["match_potm"] for x in lines if x.get("match_potm")), {})
    player = next((x for x in lines if x.get("name") == award.get("name")
                   and x.get("team_name") == award.get("team")), None)
    potm = None
    if player:
        potm = dict(name=player["name"], bat=dict(runs=player["bat_runs"], balls=player["bat_balls"],
                    out=player["bat_out"]), bowl=dict(wickets=player["bowl_wickets"], runs=player["bowl_runs"]))
        report.insert(4, f"Player of the Match: {player['name']} ({player['team_name']})")
    summary = sd.derive_summary_payload(cards, overs_total=tour.overs,
                potm_name=player["name"] if player else None,
                potm_player_id=player.get("player_id") if player else None)
    summary.update(common, pitch_type=pitch, conditions=chips,
                   potm_team=player.get("team_name") if player else None,
                   over_by_over=cut, tagline="SIMULATED MATCH")
    if player:
        parts = []
        if player["bat_balls"]:
            parts.append(f"{player['bat_runs']} ({player['bat_balls']})")
        if player["bowl_balls"]:
            parts.append(f"{player['bowl_wickets']}/{player['bowl_runs']}")
        summary["potm_stats"] = " · ".join(parts)
    return dict(cards=cards, summary=summary, potm=potm, report="\n".join(report))
