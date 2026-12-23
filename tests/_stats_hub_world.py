"""A small, seeded tournament with real ball-by-ball scorecards, in memory."""
from datetime import datetime, timedelta
import json
import random

from services.record_telemetry import capture
import os
os.environ.setdefault('PYTHONHASHSEED','0')
def play(R,A,B,ua,ub,na,nb,sa,sb,evid,stop=None):
    st=dict(overs=20,ball_format='T20',innings=1,record_deliveries=[],record_innings_starts={})
    score=[]
    for inn,(bat,bowl,ubt,ubl,nbt,nbl,s) in enumerate(((A,B,ua,ub,na,nb,sa),(B,A,ub,ua,nb,na,sb)),1):
        X=lambda sq:[dict(roster_id=p['roster_id'],player_id=p['player_id'],name=p['name'],category=p['role'],bowl_style=p['style']) for p in sq]
        if inn==2:
            for k in('bat_xi','bowl_xi','bat_stats','bowl_stats','bat_team_id','bowl_team_id'): st['inn1_'+k]=st[k]
            st.update(inn1_runs=st['total_runs'],inn1_wickets=st['total_wickets'],inn1_team=na,inn1_bat_team=na,inn1_overs=f"{lg//6}.{lg%6}",target=st['total_runs']+1)
        st.update(innings=inn,bat_xi=X(bat),bowl_xi=X(bowl),bat_stats={},bowl_stats={},bat_team_id=ubt,bowl_team_id=ubl,bat_team_name=nbt,bowl_team_name=nbl,total_runs=0,total_wickets=0,batting_order=X(bat))
        i,j,nx=0,1,2; bowlers=bowl[5:11]; lg=0; prev=None; cnt={}
        from services.record_telemetry import snapshot
        while lg<120 and st['total_wickets']<10:
            if stop and lg>=stop and inn==1: break
            if lg%6==0 and (lg!=st.get('_o')):
                st['_o']=lg; c=[p for p in bowlers if p is not prev and cnt.get(p['roster_id'],0)<4] or [p for p in bowlers if p is not prev]
                bw=R.choice(c); prev=bw; cnt[bw['roster_id']]=cnt.get(bw['roster_id'],0)+1
            st['current_over']=lg//6+1; st['non_striker_idx']=j
            S=X(bat)[i]; BW=X([bw])[0]; bs=st['bat_stats'].setdefault(str(S['roster_id']),dict(runs=0,balls=0,fours=0,sixes=0,out=False)); st['bat_stats'].setdefault(str(bat[j]['roster_id']),dict(runs=0,balls=0,fours=0,sixes=0,out=False))
            bl=st['bowl_stats'].setdefault(str(BW['roster_id']),dict(runs=0,balls=0,wickets=0,dots=0,overs_done=0,this_over_balls=0,maidens=0))
            before=snapshot(st,S,BW); death=lg>=90; pp=lg<36
            q=(bat[i]['bat']/80*s)*(80/bw['bowl']); x=R.random()
            if x<.035:
                st['total_runs']+=1; bl['runs']+=1
                if evid: capture(st,before,dict(extra_type='wide',type='wide'))
                continue
            six=.05*q*(2 if death else 1.1 if pp else .9); four=.11*q*(1.3 if pp or death else .8); wk=.043/q*(1.7 if death else 1)
            x=R.random(); r=0; how=None
            if x<wk: how=R.choice(['caught','caught','caught','bowled','lbw','caught behind','run out','stumped'])
            elif x<wk+six: r=6
            elif x<wk+six+four: r=4
            elif x<wk+six+four+.07: r=2
            elif x<wk+six+four+.47: r=1
            lg+=1; bs['balls']+=1; bs['runs']+=r; bs['fours']+=r==4; bs['sixes']+=r==6; bl['balls']+=1; bl['runs']+=r; bl['dots']+=r==0; st['total_runs']+=r
            bl['overs_done']=bl['balls']//6; bl['this_over_balls']=bl['balls']%6
            for n in(50,100):
                if bs['runs']>=n and f'balls_to_{n}' not in bs: bs[f'balls_to_{n}']=bs['balls']
            if how:
                bs['out']=True; f=R.choice(bowl)['name']; bs['how_out']=f"b {BW['name']}" if how=='bowled' else f"lbw b {BW['name']}" if how=='lbw' else f'run out ({f})' if how=='run out' else f"c {f} b {BW['name']}" if 'caught' in how else f"st {bowl[3]['name']} b {BW['name']}"
                st['total_wickets']+=1; bl['wickets']+=how!='run out'
            if evid: capture(st,before,dict(type='wicket' if how else 'run',wicket_type=how,fielder=(bowl[3]['name'] if how in('stumped','caught behind') else f) if how and how not in('bowled','lbw') else None,how=how))
            if evid and how: st['record_deliveries'][-1]['how']=how
            if how:
                i=nx; nx+=1
                if i>10: break
            elif r%2: i,j=j,i
            if lg%6==0 and i<11: i,j=j,i
            if inn==2 and st['total_runs']>=st['target']: break
        st.pop('_o',None); st['current_ball']=lg%6
        score+= [st['total_runs'],st['total_wickets'],lg]
        if stop: break
    if not evid: st.pop('record_deliveries')
    return st,score


TEAMS = [("Mumbai Masters", "MUM"), ("Delhi Dynamos", "DEL"), ("Chennai Chargers", "CHE"), ("Kolkata Kings", "KOL")]
SECRET = "Unpublished headline"


def make_session():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool
    import models
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    models.Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autoflush=False)


def seed(session):
    """Six finished matches, one to come, a draft, and things that must stay private."""
    from models import (ChallengeLeague, ChallengeMode, ChallengePlayer, ChallengeTeam, Match, NewsArticle, Player, Tournament,
                        TournamentChannelPost, TournamentMatch, TournamentTeam, User)
    from services import tournament_service as TS
    rng, now, squads, owners = random.Random(5), datetime(2026, 12, 1), [], []
    mode = ChallengeMode(name="Leagues"); session.add(mode); session.flush()
    league = ChallengeLeague(mode_id=mode.id, name="Test League", tournament_command="testl"); session.add(league); session.flush()
    for number, (name, short) in enumerate(TEAMS):
        user = User(telegram_id=700100 + number, first_name="Owner", total_coins=0, total_gems=0, roster_count=0)
        side = ChallengeTeam(league_id=league.id, name=name)
        session.add_all([user, side]); session.flush(); owners.append(user); squad = []
        for k in range(11):
            role = "Batsman" if k < 5 else "All-rounder" if k < 7 else "Bowler"
            player = Player(name=f"{short} Player{chr(65 + k)}", rating=80, category=role, country="India", bat_hand="Right", bowl_hand="Right",
                            bowl_style="Off Spin" if k % 2 else "Fast", bat_rating=88 - 5 * k, bowl_rating=80 if k > 4 else 30)
            session.add(player); session.flush()
            card = ChallengePlayer(team_id=side.id, source_player_id=player.id, name=player.name, sort_order=k)
            session.add(card); session.flush()
            squad.append(dict(roster_id=card.id, player_id=player.id, name=player.name, bat=player.bat_rating, bowl=player.bowl_rating,
                              style=player.bowl_style, role=role))
        squads.append(squad)
    tour = Tournament(name="Test League S2", kind="challenge", status="active", is_active=True, league_id=league.id, league_name=league.name,
                      overs=20, activated_at=now, knockout_type="top4_sf", schedule_generated=True, fixtures_all_at_once=True)
    draft = Tournament(name="Hidden Draft Cup", kind="challenge", status="draft")
    session.add_all([tour, draft]); session.flush()
    teams = [TournamentTeam(tournament_id=tour.id, name=name, short_name=short, sort_order=i, owner_name="Owner", owner_tg_id=700100 + i)
             for i, (name, short) in enumerate(TEAMS)]
    session.add_all(teams); session.flush()
    pairs = [(0, 1), (2, 3), (0, 2), (1, 3), (0, 3), (1, 2), (0, 1)]
    for number, (a, b) in enumerate(pairs, 1):
        fx = TournamentMatch(tournament_id=tour.id, team1_id=teams[a].id, team2_id=teams[b].id, home_team_id=teams[a].id, status="scheduled",
                             stage="league", round_no=(number + 1) // 2, match_no=number, pitch_type="Flat", venue="Eden Gardens")
        session.add(fx); session.flush()
        if number == len(pairs):
            break
        state, card = play(rng, squads[a], squads[b], owners[a].id, owners[b].id, TEAMS[a][0], TEAMS[b][0], 1, 1, True)
        lines = TS._collect_player_lines(dict(state, pitch_type="Flat"))
        match = Match(user1_id=owners[a].id, user2_id=owners[b].id, tournament_id=tour.id, status="completed", overs=20)
        session.add(match); session.flush()
        fx.match_id, fx.status, fx.completed_at = match.id, "completed", now + timedelta(days=number)
        fx.inn1_runs, fx.inn1_wickets, fx.inn1_balls, fx.inn2_runs, fx.inn2_wickets, fx.inn2_balls = card
        first, second = card[0], card[3]
        fx.winner_team_id = None if first == second else teams[a if first > second else b].id
        fx.result_type = "tie" if first == second else "win"
        fx.result_text = f"Result {number}"
        fx.scorecard_json = json.dumps(lines)
    session.flush()
    TS.recompute_tournament(session, tour.id)
    session.add_all([NewsArticle(headline="Published headline", body="Story text", status="published", source="admin", published_at=now),
                     NewsArticle(headline=SECRET, body="Not yet", status="pending"),
                     TournamentChannelPost(tournament_id=tour.id, event_key="a", chat_id="-100555", kind="result", caption="Sent", photo=b"\x89PNG sent", status="sent", sent_at=now),
                     TournamentChannelPost(tournament_id=tour.id, event_key="b", chat_id="-100555", kind="result", caption="Waiting", photo=b"\x89PNG wait", status="pending")])
    session.commit()
    return tour.id, draft.id
