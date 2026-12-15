"""HitSix local tournament core. Pure versioned transitions, no currency writes."""
import hashlib
import itertools
import math
import secrets

MODES = ("survival","pvp","relay","king","triple","swiss","league","knockout","franchise","worldcup")
SHOTS = ("Defend","Drive","Cut","Pull","Flick","Sweep","Loft","Slog")
BOWLS = ("Yorker","Bouncer","Good","Full","Slower","Spin")
SUITED = (("Flick","Drive"),("Pull","Cut"),("Drive","Defend"),
          ("Drive","Loft"),("Drive","Defend"),("Sweep","Loft"))
WEIGHTS = ((23,35,18,2,15,3,4),(12,14,12,3,33,18,8),
           (13,12,12,3,32,18,10),(12,8,8,2,29,28,13),
           (10,20,14,2,30,16,8),(12,11,10,2,31,22,12),
           (9,6,6,2,27,35,15),(8,4,3,1,24,40,20))
OUTCOMES = ("0","1","2","3","4","6","W")
CLOCK = 40
MAX_AUTO = 5
MAX_REPLAYS = 3


class RuleError(ValueError):
    pass


def new(mode,size,count,owner):
    if mode not in MODES:
        raise RuleError("Unknown format")
    if mode=="survival":
        if size!=1 or not 4<=count<=64:
            raise RuleError("Survival requires 4–64 managers")
    elif not 2<=size<=11 or not 2<=count<=12 or size*count>64:
        raise RuleError("Use 2–11 managers/team, 2–12 teams, up to 64 entrants")
    if mode in ("pvp","relay") and count!=2:
        raise RuleError("Two teams required")
    if mode=="triple" and count!=3:
        raise RuleError("Three teams required")
    if mode in ("swiss","knockout") and count not in (4,8):
        raise RuleError("Use 4 or 8 teams")
    if mode in ("league","king","franchise","worldcup") and count<3:
        raise RuleError("At least three teams required")
    return dict(v=1,mode=mode,size=size,count=count,owner=owner,players=[],
                status="registration",seq=0,round=0,fixture_no=0,records=[],
                fixtures=[],table={},auto={},winner=[],pending={},note="",
                survival_history=[],origins={},captains={},draft_done=False)


def join(s,p,team=0):
    if s["status"]!="registration":
        raise RuleError("Registration closed")
    if any(x["tg"]==p["tg"] for x in s["players"]):
        raise RuleError("Already joined")
    if s["mode"]=="survival":
        if len(s["players"])>=s["count"]:
            raise RuleError("Arena full")
        team=p["tg"]
    elif s["mode"]=="franchise":
        if len(s["players"])>=s["size"]*s["count"]:
            raise RuleError("Draft pool full")
        if not 0<=team<=s["count"]:
            raise RuleError("Invalid franchise")
        if team:
            if str(team) in s["captains"]:
                raise RuleError("Franchise captain already registered")
            s["captains"][str(team)]=p["tg"]
        # Keep enough places open for all remaining captains.
        elif len(s["players"])-len(s["captains"]) >= (s["size"]-1)*s["count"]:
            raise RuleError("Draft player pool full")
    elif not 1<=team<=s["count"] or len(roster(s,team))>=s["size"]:
        raise RuleError("Invalid or full team")
    s["players"].append(dict(tg=p["tg"],user=p["user"],name=p["name"][:60],team=team))


def leave(s,tg):
    if s["status"]!="registration":
        raise RuleError("Squads locked")
    s["players"]=[p for p in s["players"] if p["tg"]!=tg]
    for key in list(s["captains"]):
        if s["captains"][key]==tg:
            del s["captains"][key]
    for key in list(s["origins"]):
        if not roster(s,int(key)):
            del s["origins"][key]


def cup_join(s,p,origin,label,is_admin):
    if s["mode"]!="worldcup" or s["status"]!="registration":
        raise RuleError("No open World Cup registration")
    key=next((k for k,v in s["origins"].items() if v["chat"]==origin),None)
    if key is None:
        if not is_admin:
            raise RuleError("A group administrator must register this group first")
        key=next((str(i) for i in range(1,s["count"]+1) if str(i) not in s["origins"]),None)
        if key is None:
            raise RuleError("World Cup group slots full")
        join(s,p,int(key))
        s["origins"][key]=dict(chat=origin,name=label[:50])
        s["captains"][key]=p["tg"]
    else:
        join(s,p,int(key))


def draft_pick(s,actor,target):
    if s["status"]!="draft":
        raise RuleError("Draft not active")
    team=s["draft_queue"][0]
    if s["captains"][str(team)]!=actor:
        raise RuleError("Not your franchise's pick")
    p=next((p for p in s["players"] if p["tg"]==target and p["team"]==0),None)
    if p is None:
        raise RuleError("Manager is not in the consenting draft pool")
    p["team"]=team
    s["draft_queue"].pop(0)
    s["seq"]+=1
    if not s["draft_queue"]:
        s.update(status="registration",draft_done=True)
        start(s)


def player(s,tg):
    return next(p for p in s["players"] if p["tg"]==tg)


def roster(s,team):
    return [p["tg"] for p in s["players"] if p["team"]==team]


def rank_teams(s):
    return sorted(s["table"],key=lambda t:(-s["table"][t]["pts"],
                  -s["table"][t]["diff"],-s["table"][t]["runs"],int(t)))


def swiss_pairs(order,previous):
    prior={frozenset(p) for p in previous}
    pos={t:i for i,t in enumerate(order)}
    def solve(left):
        if not left:
            return (0,0),[]
        a,*tail=left
        best=None
        for b in tail:
            cost,rest=solve([x for x in tail if x!=b])
            value=(cost[0]+(frozenset((a,b)) in prior),cost[1]+abs(pos[a]-pos[b]))
            candidate=(value,[(a,b)]+rest)
            if best is None or value<best[0]:
                best=candidate
        return best
    if len(order)%2:
        raise RuleError("Swiss needs even team count")
    return solve(list(order))[1]


def resolve(shot,bowl,rng=None):
    rng=rng or secrets.SystemRandom()
    w=list(WEIGHTS[shot])
    if SHOTS[shot] in SUITED[bowl]:
        w[0]-=2
        w[6]-=2
        w[4]+=2
        w[5]+=2
    else:
        w[5]-=2
        w[0]+=1
        w[6]+=1
    return rng.choices(OUTCOMES,weights=w,k=1)[0]


def begin_over(s,batter,bowler):
    s.update(batter=batter,bowler=bowler,over=[],pending={})
    s["seq"]+=1


def finish(s,winners):
    s.update(winner=list(winners),status="completed",pending={})


def survival_round(s,entrants):
    s["round"]+=1
    s.update(phase="survival",survivors=list(entrants),round_size=len(entrants),
             slots=max(2,len(entrants)//2),safe=[],tie_attempts=0,tie_break=False)
    survival_queue(s,entrants)


def survival_queue(s,entrants):
    s.update(queue=list(entrants),round_scores={})
    begin_over(s,s["queue"][0],None)


def survival_advance(s,runs):
    s["round_scores"][str(s["batter"])]=runs
    s["queue"].pop(0)
    if s["queue"]:
        begin_over(s,s["queue"][0],None)
        return
    scores=s["round_scores"]
    s["survival_history"].append(dict(round=s["round"],tie=s["tie_attempts"],scores=dict(scores)))
    order=sorted((int(k) for k in scores),key=lambda t:(-scores[str(t)],t))
    cutoff=scores[str(order[s["slots"]-1])]
    above=[t for t in order if scores[str(t)]>cutoff]
    tied=[t for t in order if scores[str(t)]==cutoff]
    s["safe"]+=above
    needed=s["slots"]-len(above)
    if len(tied)>needed and s["tie_attempts"]<MAX_REPLAYS:
        s.update(slots=needed,tie_break=True)
        s["tie_attempts"]+=1
        survival_queue(s,tied)
        return
    s["safe"]+=tied
    survivors=s["safe"]
    s["survivors"]=survivors
    if len(survivors)==2:
        s["phase"]="final"
        begin_fixture(s,[str(t) for t in survivors],True)
    elif len(survivors)>=s["round_size"]:
        finish(s,survivors)
        s["note"]="Unresolved elimination ties; shared winners."
    else:
        survival_round(s,survivors)


def legs(teams):
    if len(teams)==2:
        a,b=teams
        return [[a,b],[b,a]]
    a,b,c=teams
    return [[a,b],[b,c],[c,a],[a,c],[c,b],[b,a]]


def begin_fixture(s,teams,elimination=False,replay=0):
    s["fixture_no"]+=1
    s["match"]=dict(teams=list(teams),legs=legs(teams),leg=0,member=0,
                    scores={t:0 for t in teams},wickets={t:0 for t in teams},
                    elimination=elimination,replay=replay,first_record=len(s["records"]))
    next_team_over(s)


def next_team_over(s):
    m=s["match"]
    bat,bowl=m["legs"][m["leg"]]
    i=m["member"]
    begin_over(s,roster(s,int(bat))[i],roster(s,int(bowl))[i])


def team_over(s,runs,wickets):
    m=s["match"]
    bat,_=m["legs"][m["leg"]]
    m["scores"][bat]+=runs
    m["wickets"][bat]+=wickets
    m["member"]+=1
    if m["member"]==s["size"]:
        m["member"]=0
        m["leg"]+=1
    if m["leg"]<len(m["legs"]):
        next_team_over(s)
    else:
        finish_fixture(s)


def knockout_round(s,seeds):
    s.update(phase="playoffs",advanced=[])
    s["round"]+=1
    if len(seeds)==3:
        s["advanced"]=[seeds[0]]
        s["schedule"]=[[seeds[1],seeds[2]]]
    else:
        s["schedule"]=[[seeds[i],seeds[-1-i]] for i in range(len(seeds)//2)]
    begin_fixture(s,s["schedule"].pop(0),True)


def finish_fixture(s):
    m=s["match"]
    teams=m["teams"]
    top=max(m["scores"].values())
    winners=[t for t in teams if m["scores"][t]==top]
    s["fixtures"].append(dict(no=s["fixture_no"],teams=teams,scores=dict(m["scores"]),
                              wickets=dict(m["wickets"]),winners=winners,
                              first_record=m["first_record"],end_record=len(s["records"]),
                              replay=m["replay"]))
    if m["elimination"] and len(winners)>1:
        if m["replay"]<MAX_REPLAYS:
            begin_fixture(s,list(reversed(teams)),True,m["replay"]+1)
        elif s["phase"]=="final" or (s["phase"]=="playoffs" and not s["schedule"] and not s["advanced"]):
            finish(s,[int(t) for t in winners])
            s["note"]="Repeated tied final; shared winners."
        else:
            s.update(status="cancelled",pending={},note="Unresolved elimination tie; event stopped without choosing a winner.")
        return
    if s["phase"]=="final" or s["mode"] in ("pvp","relay","triple"):
        finish(s,[int(t) for t in winners])
    elif s["mode"]=="king":
        champ=winners[0]
        s["king"]=champ
        s["table"][champ]["pts"]+=1
        if s["waiting"]:
            begin_fixture(s,[champ,s["waiting"].pop(0)],True)
        else:
            finish(s,[int(champ)])
    elif s["phase"]=="playoffs":
        s["advanced"]+=winners
        if s["schedule"]:
            begin_fixture(s,s["schedule"].pop(0),True)
        elif len(s["advanced"])==1:
            finish(s,[int(s["advanced"][0])])
        else:
            knockout_round(s,s["advanced"])
    else:
        for t in teams:
            row=s["table"][t]
            row["p"]+=1
            row["runs"]+=m["scores"][t]
            row["diff"]+=m["scores"][t]-max(m["scores"][q] for q in teams if q!=t)
            row["pts"]+=(2 if len(winners)==1 else 1) if t in winners else 0
            row["w"]+=int(len(winners)==1 and t in winners)
        if s["schedule"]:
            begin_fixture(s,s["schedule"].pop(0))
        elif s["mode"]=="swiss" and s["round"]<s["swiss_rounds"]:
            s["round"]+=1
            s["schedule"]=[list(p) for p in swiss_pairs(rank_teams(s),[f["teams"] for f in s["fixtures"]])]
            begin_fixture(s,s["schedule"].pop(0))
        else:
            knockout_round(s,rank_teams(s)[:4])


def start(s):
    if s["status"]!="registration" or len(s["players"])!=s["size"]*s["count"]:
        raise RuleError("Fill all slots before starting")
    if s["mode"]=="franchise" and not s["draft_done"]:
        if len(s["captains"])!=s["count"]:
            raise RuleError("Each franchise needs a captain")
        order=list(range(1,s["count"]+1))
        s["draft_queue"]=[t for r in range(s["size"]-1) for t in (order if r%2==0 else order[::-1])]
        s["status"]="draft"
        s["seq"]+=1
        return
    if s["mode"]!="survival" and any(len(roster(s,t))!=s["size"] for t in range(1,s["count"]+1)):
        raise RuleError("Every team must be full")
    s["status"]="active"
    if s["mode"]=="survival":
        survival_round(s,[p["tg"] for p in s["players"]])
        return
    teams=[str(t) for t in range(1,s["count"]+1)]
    s["table"]={t:dict(p=0,w=0,pts=0,diff=0,runs=0) for t in teams}
    s.update(phase="league",round=1)
    if s["mode"] in ("pvp","relay","triple"):
        begin_fixture(s,teams)
    elif s["mode"]=="king":
        s["waiting"]=teams[2:]
        begin_fixture(s,teams[:2],True)
    elif s["mode"]=="knockout":
        knockout_round(s,teams)
    else:
        if s["mode"]=="swiss":
            s["swiss_rounds"]=int(math.log2(len(teams)))
            s["schedule"]=[list(p) for p in swiss_pairs(teams,[])]
        else:
            s["schedule"]=[list(p) for p in itertools.combinations(teams,2)]
        begin_fixture(s,s["schedule"].pop(0))


def ai_bowl(s):
    digest=hashlib.sha256(f'hxt:v1:{s["seed"]}:{s["round"]}:{s["tie_attempts"]}:{len(s["over"])}'.encode()).digest()
    return digest[0]%len(BOWLS)


def complete_ball(s,rng=None):
    shot=s["pending"]["bat"]
    bowl=ai_bowl(s) if s["bowler"] is None else s["pending"]["bowl"]
    outcome=resolve(shot,bowl,rng)
    s["records"].append(dict(seq=s["seq"],round=s["round"],fixture=s["fixture_no"],
                            batter=s["batter"],bowler=s["bowler"],shot=SHOTS[shot],
                            delivery=BOWLS[bowl],outcome=outcome,
                            auto=list(s["pending"].get("auto",[]))))
    s["over"].append(outcome)
    s["last"]=s["records"][-1]
    s["pending"]={}
    if len(s["over"])>=6 or s["over"].count("W")>=2:
        runs=sum(int(x) for x in s["over"] if x!="W")
        if s["phase"]=="survival":
            survival_advance(s,runs)
        else:
            team_over(s,runs,s["over"].count("W"))
    else:
        s["seq"]+=1


def select(s,tg,seq,role,index,rng=None):
    if s["status"]!="active" or seq!=s["seq"]:
        raise RuleError("Expired ball")
    if role not in ("bat","bowl"):
        raise RuleError("Invalid role")
    if tg!=(s["batter"] if role=="bat" else s["bowler"]):
        raise RuleError("Not your selection")
    if role in s["pending"]:
        raise RuleError("Already locked")
    if not 0<=index<len(SHOTS if role=="bat" else BOWLS):
        raise RuleError("Invalid choice")
    s["pending"][role]=index
    if "bat" in s["pending"] and (s["bowler"] is None or "bowl" in s["pending"]):
        complete_ball(s,rng)


def timeout(s,rng=None):
    rng=rng or secrets.SystemRandom()
    if s["status"]!="active":
        raise RuleError("Not active")
    missing=[("bat",s["batter"],len(SHOTS))]
    if s["bowler"] is not None:
        missing.append(("bowl",s["bowler"],len(BOWLS)))
    for role,tg,n in missing:
        if role in s["pending"]:
            continue
        key=str(tg)
        if s["auto"].get(key,0)>=MAX_AUTO:
            s.update(status="cancelled",pending={},note=f'{player(s,tg)["name"]}: AutoPlay limit exhausted; event abandoned.')
            return
        s["auto"][key]=s["auto"].get(key,0)+1
        s["pending"][role]=rng.randrange(n)
        s["pending"].setdefault("auto",[]).append(role)
    complete_ball(s,rng)


def public(s):
    out={k:v for k,v in s.items() if k not in ("pending","seed")}
    out["locked"]=[r for r in ("bat","bowl") if r in s["pending"]]
    return out
