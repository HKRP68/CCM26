"""The seeded tournament with everything a newer match records, and one older season.

Matches 1 to 6 are played (6 is the final, without toss, drop or impact
records), 7 is to come, 8 had no result, and 9 and 10 wrongly share one game.
"""
from datetime import datetime, timedelta
import json

import _stats_hub_world as base

NOW = datetime(2026, 12, 1)
RATING = {letter: 95 - 3 * i for i, letter in enumerate("ABCDEFGHIJK")}  # A 95 ... K 65


def letter(line_or_name):
    name = line_or_name if isinstance(line_or_name, str) else line_or_name["name"]
    return name[-1]


def enrich(lines, number, host, guest):
    deliveries = lines[0]["record_detail"]["deliveries"]
    names = {}
    for line in lines:
        k = letter(line)
        line.update(rating=RATING[k], was_captain=k == "A", bat_hand="Left" if k in "BD" else "Right")
        if k == "D":
            line["role"] = "Wicket Keeper"
        if k != "K":  # nobody recorded this player's gender
            line["gender"] = "Female" if k in "CF" else "Male"
        names[str(line["roster_id"])] = line
    seen = set()
    for ball in deliveries:
        ball.update(batter_rating=names[str(ball["rid"])]["rating"], bowler_rating=names[str(ball["bid"])]["rating"], batter_hand=names[str(ball["rid"])]["bat_hand"], dropped_catch=False)
        key = ball["innings"], ball["bid"]
        ball["spell_first_legal_ball"] = bool(ball["legal"] and key not in seen)
        if ball["legal"]:
            seen.add(key)
    if number == 6:
        for ball in deliveries:
            for key in ("dropped_catch", "spell_first_legal_ball"):
                ball.pop(key)
        return
    if number == 5:  # the first innings' leading batter is dropped twice
        faced = [b for b in deliveries if b["innings"] == 1 and letter(b["batter"]) == "A" and b["faced"] and not b["wicket"]]
        for ball, who in zip(faced[1:3], "EG"):
            other = next(l for l in lines if letter(l) == who and l["team_name"] == ball["opponent"])
            ball.update(dropped_catch=True, drop_fielder=other["name"], drop_fielder_rid=other["roster_id"])
    sides = {str(l["user_id"]): l["team_name"] for l in lines}
    winner, decision = (host, "bat") if number % 2 else (guest, "bowl")
    lines[0]["match_evidence"] = dict(
        version=1, managers={u: dict(team=t, telegram_id=1, manager=f"@{t.split()[0].lower()}_mgr") for u, t in sides.items()},
        captain_handovers=[dict(team="Delhi Dynamos")] if number == 4 else [], team_by_user=sides, toss_winner_user_id=winner, toss_decision=decision,
        impact_players=[dict(in_roster_id=l["roster_id"], user_id=l["user_id"]) for l in lines if letter(l) == "K"],
        sledging_covered=True, sledges=[dict(escalated=True, batter="MUM PlayerA", batting_team="Mumbai Masters", batter_rid=1, bowler="DEL PlayerF", bowling_team="Delhi Dynamos", bowler_rid=2)] if number == 1 else [])


def seed(session):
    from models import (AuctionFranchise, AuctionLot, AuctionSeason, AuctionTrade, FranchiseDraft, FranchiseDraftPick, FranchiseDraftTurn, LeagueSeason, LeagueSeries, Player,
                        Tournament, TournamentHonour, TournamentInjury, TournamentMatch, TournamentQualificationSnapshot, TournamentStrictDay, TournamentTeam)
    tid, _draft = base.seed(session)
    tour = session.get(Tournament, tid)
    games = session.query(TournamentMatch).filter_by(tournament_id=tid).order_by(TournamentMatch.match_no).all()
    teams = {t.name: t for t in session.query(TournamentTeam).filter_by(tournament_id=tid)}
    old = Tournament(name="Test League S1", kind="challenge", status="completed", league_id=tour.league_id, league_name=tour.league_name, overs=20, activated_at=NOW - timedelta(days=90), created_at=NOW - timedelta(days=90))
    session.add(old); session.flush()
    old_teams = {name: TournamentTeam(tournament_id=old.id, name=name, short_name=t.short_name, sort_order=t.sort_order, owner_name="Owner") for name, t in teams.items()}
    session.add_all(old_teams.values()); session.flush()
    name_of = {t.id: n for n, t in teams.items()}

    def copy(game, tour_id, sides, number, **more):
        fields = {c.name: getattr(game, c.name) for c in TournamentMatch.__table__.columns if c.name not in ("id", "tournament_id", "tournament_stage_id")}
        for key in ("team1_id", "team2_id", "home_team_id", "winner_team_id"):
            fields[key] = sides[name_of[fields[key]]].id if fields[key] else None
        session.add(TournamentMatch(tournament_id=tour_id, **{**fields, "match_no": number, "match_id": None, **more}))
    for game in games[:2]:
        copy(game, old.id, old_teams, game.match_no, completed_at=NOW - timedelta(days=80 - game.match_no))
    for game in games[:6]:
        lines = json.loads(game.scorecard_json)
        host = next(l["user_id"] for l in lines if l["team_name"] == name_of[game.team1_id])
        guest = next(l["user_id"] for l in lines if l["team_name"] == name_of[game.team2_id])
        enrich(lines, game.match_no, host, guest)
        if game.match_no == 3:  # an award for somebody who never batted
            hero = next(l for l in lines if l["bowled"] and not l["batted"])
            lines[0]["match_potm"] = dict(name=hero["name"], team=hero["team_name"], team_name=hero["team_name"])
        lines[0]["played_pitch"] = "Flat" if game.match_no % 2 else "Green"
        game.scorecard_json = json.dumps(lines)
        if game.match_no % 2 == 0:
            game.venue, game.pitch_type = "Wankhede", "Green"
        if game.match_no == 6:
            game.stage = "final"
    session.flush()
    copy(games[2], tid, teams, 8, result_type="no_result", winner_team_id=None)
    for number in (9, 10):
        copy(games[3], tid, teams, number, match_id=games[0].match_id + 900)

    source = AuctionSeason(name="S2 draft", status="completed", league_id=tour.league_id)
    series = LeagueSeries(name="Test Series")
    session.add_all([source, series]); session.flush()
    session.add(LeagueSeason(series_id=series.id, season_no=1, league_id=tour.league_id, tournament_id=old.id))
    session.add(LeagueSeason(series_id=series.id, season_no=2, league_id=tour.league_id, tournament_id=tid, auction_season_id=source.id))
    clubs = {n: AuctionFranchise(season_id=source.id, name=n, purse_total_lakh=5000, purse_remaining_lakh=1000) for n in teams}
    session.add_all(clubs.values()); session.flush()
    session.add(FranchiseDraft(season_id=source.id, rounds=11))
    number = 0
    for i, card in enumerate("ABCDEFGHIJK"):
        for j, (name, club) in enumerate(clubs.items()):
            number += 1
            master = session.query(Player).filter_by(name=f"{teams[name].short_name} Player{card}").one()
            # A is retained, B is bought at auction, the rest are drafted. Prices fall with each round.
            how = "retained" if card == "A" else "auction" if card == "B" else "drafted"
            price = 1000 - 80 * i + j
            lot = AuctionLot(season_id=source.id, player_id=master.id, name=master.name, rating=RATING[card], category=master.category, lot_no=number, status="sold", acquisition=how,
                             sold_to_id=club.id, sold_price_lakh=price, sold_at=NOW - timedelta(days=5))
            session.add(lot); session.flush()
            if how == "drafted":
                pick = number - 8
                session.add(FranchiseDraftPick(season_id=source.id, overall_no=pick, franchise_id=club.id, lot_id=lot.id, price_lakh=price))
                session.add(FranchiseDraftTurn(season_id=source.id, number=pick, kind="pick", franchise_id=club.id, pick_no=pick, before_state_json=json.dumps(dict(cursor=pick - 1, skipped=[], left=[])), created_at=NOW))
            if master.name == "DEL PlayerC":
                session.add(AuctionTrade(season_id=source.id, team_a_id=clubs["Kolkata Kings"].id, team_b_id=club.id, status="completed", lots_a_json=json.dumps([lot.id]), lots_b_json="[]",
                                         phase="mid_season", cash_lakh=500, completed_at=NOW + timedelta(days=1)))
    mumbai, delhi = teams["Mumbai Masters"], teams["Delhi Dynamos"]
    lines = json.loads(games[0].scorecard_json)
    hurt = next(l for l in lines if l["name"] == "MUM PlayerB")
    session.add_all([
        TournamentInjury(tournament_id=tid, tournament_team_id=mumbai.id, roster_id=hurt["roster_id"], player_name="MUM PlayerB", injury_type="Hamstring strain", severity="strain", how="while batting",
                         matches_out=2, matches_remaining=0, tournament_match_id=games[0].id, created_at=NOW, recovered_at=NOW + timedelta(days=4)),
        TournamentInjury(tournament_id=tid, tournament_team_id=mumbai.id, roster_id=hurt["roster_id"], player_name="MUM PlayerB", injury_type="Sore back", severity="niggle", matches_out=3, matches_remaining=1, tournament_match_id=games[4].id, created_at=NOW),
        TournamentHonour(tournament_id=tid, tournament_name=tour.name, award="champion", team_name="Delhi Dynamos"),
        TournamentHonour(tournament_id=tid, tournament_name=tour.name, award="orange_cap", team_name="Mumbai Masters", player_name="MUM PlayerA", value="217 runs")])
    for team, day, status in ((mumbai, "2026-12-01", "completed"), (mumbai, "2026-12-02", "missed"), (delhi, "2026-12-01", "completed"), (delhi, "2026-12-02", "pending")):
        session.add(TournamentStrictDay(tournament_id=tid, team_id=team.id, day_key=day, due_json="[]", opened_at=NOW, deadline_at=NOW, status=status, decided_at=NOW if status == "missed" else None))
    odds = [(1, {mumbai.id: 80, delhi.id: 20}), (3, {mumbai.id: 90, delhi.id: 5}), (5, {mumbai.id: 30, delhi.id: 70})]
    tour.knockout_generated = True
    for number, chances in odds:
        rows = [dict(id=i, cutoffs=[dict(label="Playoffs", chance=v, lower=v, upper=v, proof=None)]) for i, v in chances.items()]
        model = dict(primary="Playoffs", teams=rows, assumption="", nrr_note="")
        session.add(TournamentQualificationSnapshot(tournament_id=tid, stage_id=None, fixture_id=games[number - 1].id, fixture_no=number, revision=f"r{number}", inputs_json="{}", computed_at=NOW,
                                                    forecast_json=json.dumps(dict(available=True, stage="League stage", samples=1, teams={str(i): name_of[i] for i in chances}, models=dict(neutral=model, strength=model)))))
    session.commit()
    return tid, old.id
