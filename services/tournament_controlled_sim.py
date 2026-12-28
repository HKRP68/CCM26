"""Bounded, exact-margin tournament simulation.

This is a conditional scorecard model, not an interactive CIPL match. It samples
legal deliveries subject to the selected scoreline, never edits a finished
scorecard to force a result. No user rewards or human captain evidence.
"""
import json
import random

RUN_VALUES = (0, 1, 2, 3, 4, 5, 6)


def margin_request(kind=None, number=None):
    kind = str(kind or "auto").strip().lower()
    raw = str(number if number is not None else "").strip()
    if kind == "auto":
        if raw:
            raise ValueError("Select Runs or Wickets for a custom margin.")
        return kind, None
    if kind not in ("runs", "wickets") or not raw.isdigit():
        raise ValueError("Enter a positive whole number and choose Runs or Wickets.")
    try:
        n = int(raw)
    except ValueError:
        raise ValueError("Invalid winning margin.") from None
    if n < 1 or (kind == "wickets" and n > 10):
        raise ValueError("Wicket margin must be 1–10; run margin must be positive.")
    return kind, n


def score_plan(overs, choice, kind, number, rng, *, run_factor=1.0):
    """Return batting orientation and feasible exact innings totals."""
    from services.tournament_service import simulated_scoreline
    overs = int(overs)
    if not 1 <= overs <= 50:
        raise ValueError("Full simulation supports 1–50 six-ball overs.")
    if kind == "auto":
        kind = rng.choice(("runs", "wickets"))
        (r1, w1, b1), (r2, w2, b2) = simulated_scoreline(
            overs, kind == "wickets", rng, run_factor=run_factor)
        number = r1 - r2 if kind == "runs" else 10 - min(w2, overs * 6 - 1)
    else:
        (r1, w1, b1), (r2, w2, b2) = simulated_scoreline(
            overs, kind == "wickets", rng, run_factor=run_factor)
    balls = overs * 6
    winner_bats_first = kind == "runs"
    first_slot = choice if winner_bats_first else ("2" if choice == "1" else "1")
    if kind == "runs":
        if number > 6 * balls:
            raise ValueError(f"That margin exceeds the {6 * balls}-run limit of this legal-ball simulation.")
        r1 = max(r1, number)
        w1 = min(w1, balls - (r1 + 5) // 6, 9)
        r2 = r1 - number
        b1 = b2 = balls
        w2 = min(w2, balls - (r2 + 5) // 6, 10)
    else:
        w2 = 10 - number
        if w2 >= balls:
            raise ValueError("Not enough deliveries for that wicket margin.")
        b1 = balls
        r1 = min(r1, 6 * (balls - w2) - 1)
        w1 = min(w1, balls - (r1 + 5) // 6, 9)
        r2 = r1 + 1
        b2 = max(b2, w2 + (r2 + 5) // 6)
        b2 = min(balls, max(1, b2))
    return first_slot, (r1, w1, b1), (r2, w2, b2), kind, number


def fixture_conditions(session, tour, fixture, rng):
    """Use the fixture's assigned surface; never silently play a locked road."""
    from models import TournamentTeam
    from engine import pitch_registry
    from services import league_schedule_service as scheduler, tournament_stadiums
    from services.tournament_match_settings import playoff_settings, on_neutral_list, fixture_period
    from services.pitch_report import generate_conditions

    if not tour:
        raise ValueError("Tournament not found.")
    allowed = playoff_settings(tour).get("pitches") if on_neutral_list(fixture) else None
    from services import home_ground
    ground = home_ground.take(session, tour, fixture)
    raw = fixture.pitch_type
    pitch = next((p for p in pitch_registry.PITCHES if p.casefold() == str(raw or "").casefold()), None)
    if raw and not pitch:
        raise ValueError("Fixture has an unknown pitch. Correct it before simulation.")
    if allowed and pitch not in allowed:
        pitch = rng.choice(allowed)
    elif not pitch:
        if scheduler.pitch_locked(tour):
            raise ValueError("This fixture has no assigned tournament pitch. Assign it before simulating.")
        pitch = rng.choice(scheduler.FIXTURE_PITCHES)
    homes = {t.id: t.home_stadium for t in session.query(TournamentTeam).filter_by(tournament_id=tour.id)}
    venue = fixture.venue or tournament_stadiums.venue_for(fixture, tour, homes, rng)
    playoff_venues = playoff_settings(tour).get("stadiums") if on_neutral_list(fixture) else None
    if playoff_venues and venue not in playoff_venues:
        venue = rng.choice(playoff_venues)
    conditions = generate_conditions(pitch, rng=rng, day_night=fixture_period(session, fixture))
    if ground:
        conditions.update(home_ground=ground, pitch_age=home_ground.AGE[ground["level"]])
    return pitch, venue, conditions


def load_xi(session, tour, team, *, bowling_first=False):
    """Select an actual, fit, rule-valid franchise XI, not fabricated players."""
    from models import ChallengePlayer, User, UserTeamLastXI
    from services import tournament_service, xi_rules, injury_service
    from services.bot_xi_builder import build_challenge_bot_xi, legal_challenge_xi
    from services import team_sheet
    from services.cipl_match import cp_to_player_dict
    if not team.challenge_team_id:
        raise ValueError("Full scorecard simulation currently requires Challenge League squads.")
    owner = session.query(User).filter_by(telegram_id=team.owner_tg_id).first() if team.owner_tg_id else None
    if not owner:
        raise ValueError(f"{team.name}: assign a registered team owner before full simulation.")
    squad = (session.query(ChallengePlayer).filter_by(team_id=team.challenge_team_id)
             .order_by(ChallengePlayer.sort_order, ChallengePlayer.id).all())
    unavailable, _ = injury_service.unavailable_for_team(session, tour, team.challenge_team_id)
    squad = [p for p in squad if int(p.id) not in unavailable]
    by_id = {p.id: p for p in squad}
    rule = tournament_service.tournament_overseas_rule(session, tour)
    args = (*rule.limits, tournament_service.rating_rules(tour), rule.overseas_rule_mode)
    saved = session.query(UserTeamLastXI).filter_by(
        user_tg_id=team.owner_tg_id, team_id=team.challenge_team_id).first()
    sheet = team_sheet.named(session, tour, team, bowling_first=bowling_first)
    xi = sheet["xi"] if sheet and sheet["how"] == "saved" else []
    if saved and not xi:
        try:
            ids = [int(x) for x in json.loads(saved.player_ids)]
            if len(set(ids)) == 11 and len(ids) == 11 and all(x in by_id for x in ids):
                xi = [by_id[x] for x in ids]
        except (ValueError, TypeError):
            pass
    if not xi_rules.validate_challenge_xi(xi, *args)[0]:
        xi = build_challenge_bot_xi(squad, *args)
    valid, error = xi_rules.validate_challenge_xi(xi, *args)
    if not valid:
        # The greedy builder only repairs with single swaps, so a squad whose
        # one legal XI needs two coordinated swaps falls through to a bounded
        # exhaustive search before full simulation is refused.
        fallback = legal_challenge_xi(squad, *args)
        if fallback:
            xi, valid, error = fallback, True, ""
    if not valid:
        raise ValueError(f"{team.name}: {error}")
    # Normalise the role on each dict to the canonical category the validator
    # used (cp_to_player_dict keeps the raw admin/import text, e.g. "All Round"),
    # so the scorecard's bowling-option and keeper checks agree with validation.
    out = []
    for p in xi:
        d = cp_to_player_dict(p)
        d["category"] = xi_rules.challenge_player_category(p)
        out.append(d)
    return owner.id, out


def _line(player, team, uid, first):
    return dict(user_id=uid, player_id=player.get("player_id"),
                roster_id=player["roster_id"], name=player["name"], rating=player.get("rating", 0),
                team_name=team, bowling_style=player.get("bowl_style"),
                batting_first=first, simulated=True, bat_runs=0, bat_balls=0,
                bat_fours=0, bat_sixes=0, bat_out=False, batted=False,
                bowl_wickets=0, bowl_runs=0, bowl_balls=0, bowl_dots=0,
                maidens=0, hattricks=0, bowled=False)


def _innings(bat, bowl, rows, totals, overs, innings, team, opponent, pitch, rng, chase=False, conditions=None):
    from services.record_telemetry import phase
    from services.xi_rules import _category_is_bowling_option, _category_is_keeper
    from engine import pitch_registry
    pace, spin, batting = pitch_registry.effectiveness(pitch)
    if conditions:
        from services.pitch_report import pitch_effectiveness
        eff = pitch_effectiveness(pitch, conditions)
        pace, spin, batting = (eff[key][0] for key in ("pacers", "spinners", "batters"))
        ground = conditions.get("home_ground") or {}
        spin, pace = spin + 1.5 * (ground.get("wear") or 0) / 100, pace + (.5 if ground.get("damp") else 0)
    runs, wickets, balls = totals
    # Five best eligible bowlers rotate; this honors the standard per-bowler
    # quota (ceil(overs/5)) and prevents consecutive overs by the same bowler.
    eligible = [p for p in bowl if _category_is_bowling_option(p.get("category"))]
    def suitability(player):
        style = str(player.get("bowl_style") or "").lower()
        effect = spin if any(w in style for w in ("spin", "break", "orthodox", "wrist")) else pace
        return player.get("bowl_rating", 0) + 2 * effect
    eligible.sort(key=suitability, reverse=True)
    if len(eligible) < 5:
        raise ValueError(f"{opponent} needs five bowling options.")
    rotation = eligible[:5]
    rng.shuffle(rotation)
    if runs < 0 or wickets < 0 or balls < 1 or runs > 6 * (balls - wickets):
        raise ValueError("Requested scoreline is not feasible.")
    if chase and (runs < 1 or wickets > 9):
        raise ValueError("A successful chase must end with wickets in hand.")
    remaining_r, remaining_w = runs, wickets
    striker, nonstriker, next_bat = 0, 1, 2
    consecutive, over_runs = {}, 0
    deliveries = []
    for pos in range(balls):
        left = balls - pos - 1
        p, q = bat[striker], bat[nonstriker]
        b = rotation[(pos // 6) % len(rotation)]
        rid, bid = p["roster_id"], b["roster_id"]
        a, z = rows[rid], rows[bid]
        a["batted"] = rows[q["roster_id"]]["batted"] = True
        strength = max(.65, min(1.4, 1 + (p.get("bat_rating", 60) - b.get("bowl_rating", 60)) / 100))
        boundary = .76 + .08 * batting
        if chase and conditions and conditions.get("dew") in ("Moderate", "Heavy"):
            boundary *= 1.06
        import math
        scoring = (30, 34, 12, 2, 13 * strength * boundary, .05, 7 * strength * boundary)
        avg_needed = remaining_r / max(1, balls - pos - remaining_w)
        tilt = (avg_needed - 1.25) * .30
        scoring = tuple(w * math.exp(tilt * n) for n, w in enumerate(scoring))
        wicket_weight = remaining_w / (balls - pos)
        weights = tuple(max(.000001, (1 - wicket_weight) * w / sum(scoring)) for w in scoring) + (max(.000001, wicket_weight / strength),)
        candidates, probs = [], []
        for v, weight in zip((*RUN_VALUES, "W"), weights):
            is_w = v == "W"
            n = 0 if is_w else v
            rr, ww = remaining_r - n, remaining_w - int(is_w)
            if rr < 0 or ww < 0 or ww > left or rr > 6 * (left - ww):
                continue
            if wickets == 10 and (left == 0) != (is_w and remaining_w == 1):
                # The tenth wicket must be the final delivery.
                continue
            if chase and ((left == 0 and n == 0) or (left > 0 and rr == 0)):
                continue
            candidates.append(v)
            probs.append(weight)
        if not candidates:
            raise ValueError("No feasible delivery sequence for this margin.")
        value = rng.choices(candidates, weights=probs, k=1)[0]
        wicket = value == "W"
        n = 0 if wicket else value
        remaining_r -= n
        remaining_w -= int(wicket)
        a["bat_balls"] += 1
        a["bat_runs"] += n
        a["bat_fours"] += int(n == 4)
        a["bat_sixes"] += int(n == 6)
        for milestone in (50, 100, 150, 200):
            if a["bat_runs"] >= milestone and a["bat_runs"] - n < milestone:
                a[f"balls_to_{milestone}"] = a["bat_balls"]
        z["bowled"] = True
        z["bowl_balls"] += 1
        z["bowl_runs"] += n
        z["bowl_dots"] += int(n == 0)
        over_runs += n
        how, fielder = None, None
        if wicket:
            a["bat_out"] = True
            z["bowl_wickets"] += 1
            consecutive[bid] = consecutive.get(bid, 0) + 1
            if consecutive[bid] == 3:
                z["hattricks"] += 1
            how = rng.choice(("bowled", "lbw", "caught", "caught"))
            if how == "caught":
                fielder = rng.choice(bowl)
        else:
            consecutive[bid] = 0
        row = dict(innings=innings, phase=phase({"overs": overs, "current_over": pos // 6 + 1}),
                   team=team, opponent=opponent, batter=p["name"],
                   batter_id=p.get("player_id"), rid=str(rid), bowler=b["name"],
                   bowler_id=b.get("player_id"), bid=str(bid), bowler_style=b.get("bowl_style"),
                   pair=[dict(name=x["name"], rid=x["roster_id"]) for x in (p, q)],
                   legal=True, team_runs=n, bat_runs=n, faced=1, conceded=n,
                   # Number the stand before applying the wicket, including
                   # its dismissal ball (record_telemetry.capture convention).
                   wicket=wicket, bowler_wicket=wicket,
                   wicket_number=wickets-remaining_w + 1 - int(wicket),
                   how=how, fielder=fielder["name"] if fielder else None,
                   keeper=bool(fielder and _category_is_keeper(fielder.get("category"))),
                   simulated=True)
        if fielder:
            row.update(fielder_rid=fielder["roster_id"], fielder_id=fielder.get("player_id"))
        deliveries.append(row)
        if wicket and left:
            striker = next_bat
            next_bat += 1
        elif n % 2:
            striker, nonstriker = nonstriker, striker
        if (pos + 1) % 6 == 0:
            z["maidens"] += int(over_runs == 0)
            over_runs = 0
            striker, nonstriker = nonstriker, striker
    if remaining_r or remaining_w:
        raise ValueError("Simulation did not reconcile with requested totals.")
    return deliveries


def scorecard(first, second, first_xi, second_xi, first_uid, second_uid, totals1,
              totals2, overs, pitch, winner_name, rng=None, *, conditions=None):
    rng = rng or random.Random()
    rows = {p["roster_id"]: _line(p, name, uid, is_first)
            for name, uid, is_first, xi in ((first, first_uid, True, first_xi),
                                           (second, second_uid, False, second_xi))
            for p in xi}
    if len(rows) != 22:
        raise ValueError("Simulation requires 22 distinct franchise player identities.")
    deliveries = _innings(first_xi, second_xi, rows, totals1, overs, 1,
                           first, second, pitch, rng, conditions=conditions)
    deliveries += _innings(second_xi, first_xi, rows, totals2, overs, 2,
                            second, first, pitch, rng, chase=totals2[0] > totals1[0], conditions=conditions)
    for seq, row in enumerate(deliveries, 1):
        row["seq"] = seq
    lines = list(rows.values())
    potm = max((x for x in lines if x["team_name"] == winner_name),
               key=lambda x: x["bat_runs"] + 25*x["bowl_wickets"])
    lines[0].update(match_potm=dict(name=potm["name"], team=potm["team_name"],
                                   player_id=potm["player_id"]),
                    played_pitch=pitch, simulation_conditions=conditions,
                    simulation_model="conditional-legal-ball-v1",
                    record_detail=dict(version=1, simulated=True, deliveries=deliveries,
                                       innings_starts={"1": {"complete": True, "legal": 0, "runs": 0},
                                                       "2": {"complete": True, "legal": 0, "runs": 0}},
                                       ball_format="ODI" if overs > 20 else "T20", overs=overs))
    return lines
