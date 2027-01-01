import sys,os,math,time,json,random
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
import bpy,numpy as np
from mathutils import Vector,Matrix
import anim as A
from anim import K,run_keys
from char import cast,make_char,mat,srgb,box,tube,K as KD
from world import World,ell,emat
from ball import Path
V=Vector
SK=(.45,8.95,-90)           # striker's mark
FIELD=[(-17,27),(28,-54),(-28,-55),(55,-8),(-28,6),(-25,-14),(27,16),(24,-12),(18,29)]
STAND=dict(hl=(.30,.16,1.02),hr=(-.30,.16,1.02),pel=(0,0,.90),pr=(14,0,0),ch=(16,0,0),hd=(-24,0,0),fl=(.22,0,0),fr=(-.22,0,0))
CROUCH=dict(hl=(.10,.50,.55),hr=(-.10,.50,.55),pel=(0,-.10,.52),pr=(22,0,0),ch=(22,0,0),hd=(-38,0,0),fl=(.24,0,0),fr=(-.24,0,0),fla=(0,20),fra=(0,-20))
def face(x,y,tx=0,ty=9): return math.degrees(math.atan2(tx-x,-(ty-y)))
def setfield(W,skip=(),keeper=True,ump=True):
    C=cast(['field'])['field'];W.static(C,STAND,[(x,y,face(x,y)) for i,(x,y) in enumerate(FIELD) if i not in skip],'fld')
    if keeper: W.static(C,CROUCH,[(-.25,12.4,0)],'kp')
    W.hide(C)
    if ump:
        U=cast(['ump'])['ump'];W.static(U,dict(hl=(.10,-.16,.95),hr=(-.10,-.16,.95),el=(1,-.5,0),er=(-1,-.5,0)),[(0.05,-12.4,180)],'ump');W.hide(U)
def nonstriker(W,who,x=1.75,y=-9.4):
    C=cast([who])[who];r=A.Rig(C);T=A.Track([K(0,root=(x,y,180),pel=(0,0,.95),pr=(6,0,0),ch=(8,0,0),hd=(-8,0,0),bw=(1,),bl=(0,),bt=(-.26,.18,1.0),bd=(-.05,.25,-1),hl=(.27,.05,.92))]);return r,T
def tufts(W,c,rad=1.6,n=26000,h=.035,seed=1):
    g=np.random.default_rng(seed);a=g.random(n)*6.283;q=np.sqrt(g.random(n))*rad;x=c[0]+q*np.cos(a);y=c[1]+q*np.sin(a);t=g.random(n)*6.283;hh=h*g.uniform(.5,1.25,n);w=.0022;lx=g.normal(0,.35,n)*hh;ly=g.normal(0,.35,n)*hh
    v=np.stack([np.stack([x-w*np.cos(t),y-w*np.sin(t),0*x],1),np.stack([x+w*np.cos(t),y+w*np.sin(t),0*x],1),np.stack([x+lx,y+ly,hh],1)],1).reshape(-1,3)
    me=bpy.data.meshes.new('tuft');me.from_pydata(v.tolist(),[],(np.arange(3*n).reshape(-1,3)).tolist());W.add(bpy.data.objects.new('tuft',me),mat('blade',(.07,.19,.03),.45,.5))
def smooth01(u): u=min(max(u,0),1);return u*u*(3-2*u)
def mixv(a,b,u): return V(a).lerp(V(b),smooth01(u))
class Warp:
    """frame -> match time; pieces [(frame, speed)]"""
    def __init__(s,t0,*p):
        s.T=[t0];F=600
        for f in range(F):
            u=f;sp=np.interp(u,[q[0] for q in p],[q[1] for q in p]);s.T.append(s.T[-1]+sp/24)
    def __call__(s,f):
        if f<0:return s.T[0]+f*(s.T[1]-s.T[0])
        i=int(f);return s.T[i]+(f-i)*(s.T[i+1]-s.T[i])
def contact(T,tc,rig,d=.64,off=.055):
    p=T(tc);R=A.rootmat(p['root'])[1];o=V((p['root'][0],p['root'][1],0));return o+R@A.L(p['bt'])+(R@A.L(p['bd'])).normalized()*d+(R@A.L(p['bn'])).normalized()*off
def release(r,T,tr): r.solve(T(tr));return A.held(r)
REG={}
def shot(n,**k):
    def d(f): REG[f.__name__]=(n,f,k);return f
    return d
# Each shot returns dict(chars=[(rig,track)], warp, cam(f,t), ball(t)|None, per(f,t)|None, crowd=dict|None)
@shot(120)
def aerial(W):
    setfield(W);a,T1=nonstriker(W,'sammy');n=cast(['nortje'])['nortje'];T2=A.Track([A.stance(0,SK)])
    on=[8,20,32,44]
    for i,(l,e) in enumerate(W.fl):
        E=l.energy;S=e.inputs[1].default_value
        for f,k in((-2,0),(on[i],0),(on[i]+2,.7),(on[i]+4,.25),(on[i]+9,1)):
            l.energy=E*k;l.keyframe_insert('energy',frame=f);e.inputs[1].default_value=S*k;e.inputs[1].keyframe_insert('default_value',frame=f)
    for e,f0 in((W.screen,62),(W.led,40),(W.ribbon,46),(W.stripe,14)):
        S=e.inputs[1].default_value
        for f,k in((-2,0.0),(f0,0.0),(f0+4,.8),(f0+7,.15),(f0+16,1)):
            e.inputs[1].default_value=S*k;e.inputs[1].keyframe_insert('default_value',frame=f)
    def cam(f,t):
        u=smooth01(f/118);p=V((62,-112,128)).lerp(V((6,-62,50)),u);q=V((0,4,0)).lerp(V((0,70,37)),smooth01((f-22)/90));return p,q,25,None,None
    return dict(chars=[(a,T1),(A.Rig(n),T2)],warp=Warp(0,(0,1)),cam=cam,crowd=dict(mode='idle',amp=0,fill=.93))
@shot(22)
def grip(W):
    c=cast(['taylor'])['taylor'];r=A.Rig(c);b=dict(root=(-.6,-15,180),pel=(0,0,.95),hl=(.10,.30,1.10),cl=(.6,),er=(-1,-.1,-.3))
    T=A.Track([K(0,**b,hr=(-.06,.40,1.26),cr=(.42,)),K(.5,**b,hr=(-.05,.41,1.28),cr=(.55,)),K(1,**b,hr=(-.06,.40,1.27),cr=(.46,))])
    def ball(t): r.solve(T(t));return A.held(r)
    def cam(f,t): p=ball(.4);return p+V((.42-.006*f,.52,.07)),p+V((0,-.02,.0)),62,(p-(p+V((.42-.006*f,.52,.07)))).length,1.1
    return dict(chars=[(r,T)],warp=Warp(0,(0,1)),cam=cam,ball=ball,spin=(3,1,5),crowd=dict(mode='tense',amp=0))
@shot(21)
def gloves(W):
    c=cast(['sammy'])['sammy'];r=A.Rig(c);T=A.Track([A.stance(0,SK,bt=(.06,.42,1.02),bd=(-.12,.10,-1)),A.stance(.35,SK,bt=(.06,.42,1.05),bd=(-.05,.22,-1),bn=(1,-.3,0)),A.stance(.9,SK,bt=(.06,.42,1.02),bd=(-.14,.08,-1),bn=(1,.45,0))])
    def cam(f,t): p=V((SK[0]-.42,SK[1]-.06,.93));o=V((-.62,-.72+.008*f,.16));return p+o,p,46,o.length,1.3
    return dict(chars=[(r,T)],warp=Warp(0,(0,1)),cam=cam,crowd=dict(mode='tense',amp=0))
def delivery(W,bat,tr,tc,bt,front=(-.62,-8.98),bounce=(-.12,4.6),hit=None,bowler=True):
    """bowler, striker, ball path"""
    out=[];rb=None
    b=cast(['taylor'])['taylor'];rb=A.Rig(b);TB=A.bowl_keys(tr,front);out.append((rb,TB))
    s=cast([bat])[bat];rs=A.Rig(s);out.append((rs,bt));P=release(rb,TB,tr);C=contact(bt,tc,rs)
    tb=tr+(tc-tr)*(bounce[1]-P.y)/(C.y-P.y);B=(bounce[0],bounce[1],.037)
    segs=[(tr,P,tb,B,9.8),(tb,B,tc,C,9.8)]
    if hit: segs+=hit(C,tc)
    path=Path(*segs)
    def ball(t):
        if t<tr: rb.solve(TB(t));return A.held(rb)
        return path(t)
    return out,ball,P,C
@shot(45)
def b1a(W):
    setfield(W,ump=False);tr=.95;tc=tr+.82;bt=A.drive_keys(tc,SK,step=.5)
    ch,ball,P,C=delivery(W,'nortje',tr,tc,bt,hit=lambda C,t:[(t,C,t+2.4,(27,-46,.1),9.8)]);ch.append(nonstriker(W,'sammy'))
    cam=lambda f,t:(V((.42-.006*f,-15.2+.012*f,2.05)),V((-.02,4,1.15+.7*smooth01((t-tc)*2.2))),54,15,5)
    return dict(chars=ch,warp=Warp(.35,(0,1),(28,1),(34,.75)),cam=cam,ball=ball,trail=(tc,.3),crowd=dict(mode='idle',amp=.05,speed=4))
@shot(39)
def b1b(W):
    setfield(W,skip=(7,),keeper=False,ump=False);n=A.Rig(cast(['nortje'])['nortje']);s=A.Rig(cast(['sammy'])['sammy'])
    k1,_,_=run_keys(0,(-1.3,5.4),0,5.6,10,1.45,'l',True,20);k2,_,_=run_keys(.05,(1.25,-5.7),180,5.6,10,1.45,'r',True,20)
    cam=lambda f,t:(V((-6.6,-1.2+.045*f,.75)),V((0,.25-.01*f,1.05)),33,6.4,2.8)
    return dict(chars=[(n,A.Track(k1)),(s,A.Track(k2))],warp=Warp(.60,(0,.7),(10,.5),(39,.36)),cam=cam,crowd=dict(mode='idle',amp=.08,speed=5))
@shot(30)
def b2a(W):
    setfield(W);tr=.3;tc=tr+.82;bt=A.drive_keys(tc,SK,step=.42,loft=.2)
    ch,ball,P,C=delivery(W,'nortje',tr,tc,bt,hit=lambda C,t:[(t,C,t+.16,(C.x-.7,C.y-1.6,.04),9.8),(t+.16,(C.x-.7,C.y-1.6,.04),t+1.9,(-24,-16,.04),0)])
    W.hide(ch[0][0].c)
    cam=lambda f,t:(V((-2.3,2.6+.01*f,1.0)),V((.15,8.5,.98)),42,6.3,3.2)
    return dict(chars=ch,warp=Warp(.72,(0,1),(8,.8),(30,.7)),cam=cam,ball=ball,trail=(tr,.16),crowd=dict(mode='idle',amp=.05,speed=4))
@shot(42)
def b2b(W):
    setfield(W,ump=False);n=A.Rig(cast(['nortje'])['nortje']);ks,te,pe=run_keys(0,(-.75,-1.2),0,5.4,4,1.35,'l',True,22)
    y0=pe.y;F=lambda a,b,c=0:(pe.x+b,y0-a,c);base=dict(bw=(1,),bl=(0,))
    ks=ks[:-1]+[K(te+.06,root=(pe.x,y0-.1,0),pel=(0,0,.78),pr=(26,0,-10),ch=(26,0,-16),hd=(-34,0,10),hl=(.35,-.25,1.05),bt=(-.20,.62,.55),bd=(.03,1,-.42),bn=(0,.4,1),flw=F(.45,.07),frw=F(-.55,-.07,.2),fra=(50,0),**base),
      K(te+.22,root=(pe.x,y0-.85,0),pel=(0,0,.62),pr=(34,0,-14),ch=(30,0,-22),hd=(-44,0,14),hl=(.42,-.30,.95),bt=(-.18,.80,.30),bd=(.02,1,-.30),bn=(0,.3,1),flw=F(1.10,.09),frw=F(.10,-.08,.03),fra=(60,0),**base),
      K(te+.42,root=(pe.x,y0-1.85,0),pel=(0,0,.60),pr=(36,0,-14),ch=(30,0,-22),hd=(-44,0,14),hl=(.44,-.30,.9),bt=(-.18,.80,.27),bd=(.02,1,-.28),bn=(0,.3,1),flw=F(2.15,.10),frw=F(1.15,-.08,.03),fra=(60,0),**base),
      K(te+.85,root=(pe.x,y0-3.5,0),pel=(0,0,.86),pr=(18,0,-6),ch=(18,0,-8),hd=(-20,0,4),hl=(.36,-.1,1.0),bt=(-.24,.50,.75),bd=(.03,1,-.5),bn=(0,.4,1),flw=F(3.75,.09),frw=F(2.95,-.08,.03),fra=(45,0),**base)]
    cam=lambda f,t:(V((-2.15+.006*f,-11.0,.17)),V((-.55,-7.5,.62)),30,3.4,2.2)
    return dict(chars=[(n,A.Track(ks))],warp=Warp(.35,(0,1),(12,.9),(20,.42),(42,.5)),cam=cam,crowd=dict(mode='idle',amp=.08,speed=5))
@shot(72)
def b3a(W):
    setfield(W);tr=.5;tc=tr+.84;bt=A.rsweep_keys(tc,SK)
    ch,ball,P,C=delivery(W,'sammy',tr,tc,bt,bounce=(-.05,6.4),hit=lambda C,t:[(t,C,t+2.9,(-50,64,11),9.8)]);W.hide(ch[0][0].c)
    cam=lambda f,t:(V((-4.3+.010*f,4.9+.012*f,1.25-.006*f)),V((-.05,8.45,.92)),40,5.4,2.6)
    return dict(chars=ch,warp=Warp(.62,(0,1),(10,.9),(18,.30),(56,.22),(72,.5)),cam=cam,ball=ball,trail=(tr,.10),crowd=dict(mode='idle',amp=.05,speed=3))
@shot(48)
def b3b(W):
    setfield(W,ump=False);tr=.0;tc=.84;bt=A.rsweep_keys(tc,SK,hold=2);s=A.Rig(cast(['sammy'])['sammy']);C=contact(bt,tc,s);path=Path((tc,C,tc+2.7,(-52,62,13),9.8))
    def cam(f,t):
        b=path(t);u=smooth01((f-4)/40);q=V((-.5,9.3,1.0)).lerp(b,min(1,.15+.95*u));return V((3.4,3.2,1.45)),q,34+10*u,7+30*u,4
    return dict(chars=[(s,bt)],warp=Warp(tc-.06,(0,.5),(8,1.0),(24,1.5),(48,1.35)),cam=cam,ball=path,big=2.0,trail=(tc,.9),crowd=dict(mode='erupt',amp=.16,speed=9))
@shot(38)
def b4a(W):
    setfield(W);tr=.3;tc=tr+.80;bt=A.drive_keys(tc,SK,step=.62)
    ch,ball,P,C=delivery(W,'sammy',tr,tc,bt,hit=lambda C,t:[(t,C,t+.35,(C.x-5.2,C.y-8.5,.05),9.8),(t+.35,(C.x-5.2,C.y-8.5,.05),t+2,(-38,-46,.05),0)]);W.hide(ch[0][0].c)
    cam=lambda f,t:(V((1.9-.006*f,4.4,.42)),V((.28,8.35,1.12)),30,4.4,2.4)
    return dict(chars=ch,warp=Warp(.68,(0,1),(7,.9),(12,.30),(24,.30),(38,.7)),cam=cam,ball=ball,trail=(tr,.10),crowd=dict(mode='idle',amp=.05,speed=3))
@shot(24)
def b4b(W):
    a=math.radians(-38);R=V((*ell(64,a),0));inn=(V((0,0,0))-R).normalized();side=V((-inn.y,inn.x,0));setfield(W,skip=(2,),ump=True)
    p0=R+inn*20+side*3.2;p1=R+inn*.25+side*.05;path=Path((0,p0+V((0,0,.05)),.80,p1+V((0,0,.05)),0),(.80,p1+V((0,0,.05)),1.3,R-inn*5+side*-1.2+V((0,0,.6)),9.8));tufts(W,(R+inn*.9),1.7)
    f=A.Rig(cast(['field'])['field']);st=R+inn*12+side*-2.6;yaw=math.degrees(math.atan2((-inn+side*.22).x,-(-inn+side*.22).y));ks,_,_=run_keys(-.3,(st.x,st.y),yaw,6.6,6,1.5,'l',False,24)
    c0=R-inn*.75+side*-.30+V((0,0,.42));cam=lambda f_,t:(c0,R+inn*6+V((0,0,.50)),30,4,2.5)
    return dict(chars=[(f,A.Track(ks))],warp=Warp(.12,(0,1),(24,1)),cam=cam,ball=path,big=1.9,trail=(-1,.3),crowd=dict(mode='erupt',amp=.16,speed=9))
def dugout(W,mode):
    a=math.radians(62);o=V((*ell(61.5,a),0));inn=(-o).normalized();side=V((-inn.y,inn.x,0));yaw=math.degrees(math.atan2(inn.x,-inn.y));out=[]
    sk=['#4a2a1b','#c68f70','#7a4a32','#a26a48','#5a3523','#e0b08f'];rng=random.Random(5)
    def add(o_,loc): o_.matrix_world=Matrix.Translation(loc)@Matrix.Rotation(math.radians(yaw),4,'Z');return o_
    add(W.add(box(6.4,.5,.07,'bench',.01),mat('bench',srgb('#e0607f'),.5,.4)),o-inn*.20+V((0,0,.47)))
    add(W.add(box(7.0,.12,2.6,'dback',.02),mat('dback',srgb('#3c0a1e'),.5,.4)),o-inn*1.3+V((0,0,1.3)));r=add(W.add(box(7.2,2.0,.08,'droof',.02),mat('dback',srgb('#3c0a1e'))),o-inn*.7+V((0,0,2.65)))
    st=W.add(tube([[(-3.3,0,0),(0,0,0),(3.3,0,0)]],.035,'dl',6),emat('dl',(1,.75,.8),14)[0]);add(st,o+inn*.15+V((0,0,2.58)))
    for i in range(6):
        c=make_char('m%d'%i,jersey=('m%d'%i,KD+'lrj_front.png',KD+'lrj_front.png'),skin=sk[i],hair=('#15100d',) if i!=5 else('#5a3a1c',),height=1.74+.035*(i*3%5),trouser='#6d1230');r=A.Rig(c);p=o+side*((i-2.5)*-.92)+inn*.12
        sit=dict(root=(p.x,p.y,yaw+rng.uniform(-8,8)),pel=(0,-.24,.56),pr=(12,0,0),ch=(16,0,0),hd=(-18,0,0),fl=(.16,.18,0),fr=(-.16,.18,0),hl=(.16,.20,.72),hr=(-.16,.20,.72),el=(1,-.2,0),er=(-1,-.2,0))
        up=dict(root=sit['root'],pel=(0,.10,.97),pr=(-3,0,0),ch=(-6,rng.uniform(-6,6),0),hd=(-8,0,0),hl=(.34,.12,2.10),hr=(-.34,.12,2.10),el=(1,-.1,0),er=(-1,-.1,0),fl=(.16,.2,0),fr=(-.16,.16,0),cl=(.9,),cr=(.9,))
        j=dict(up,pel=(0,.18,1.14),z=(.16,),fla=(30,0),fra=(30,0));d=rng.uniform(0,.16)
        if mode=='rise': T=A.Track([K(-1,**sit),K(.10+d,**sit),K(.40+d,**dict(up,pel=(0,.05,.80),pr=(18,0,0),hl=(.3,.3,1.2),hr=(-.3,.3,1.2))),K(.60+d,**j),K(.82+d,**up),K(1.05+d,**j),K(1.3+d,**up),K(3,**up)])
        else:
            q=[dict(hl=(.11,.03,1.74),hr=(-.11,.03,1.74),el=(1,.3,.1),er=(-1,.3,.1)),dict(hl=(.02,.20,1.46),hr=(-.02,.20,1.46),el=(.8,.2,-.8),er=(-.8,.2,-.8)),dict(hl=(.55,.02,1.42),hr=(-.55,.02,1.42))][[2,2,0,1,2,2][i]]
            s=dict(root=sit['root'],pel=(0,.1,.96),ch=(6,0,0),hd=(-6,0,0));s.update(q);T=A.Track([K(0,**s),K(1.2,**dict(s,pel=(.02,.13,.955),ch=(9,1,0))),K(3,**s)])
        out.append((r,T))
    return out,o,inn,side
@shot(22)
def b4c(W):
    ch,o,i,s=dugout(W,'rise');cam=lambda f,t:(o+i*(5.2-.03*f)+s*1.0+V((0,0,.75)),o+V((0,0,1.25)),30,5.0,3.5);return dict(chars=ch,warp=Warp(.12,(0,1)),cam=cam,crowd=dict(mode='erupt',amp=.16,speed=9))
@shot(52)
def nba(W):
    b=cast(['taylor'])['taylor'];r=A.Rig(b);tr=1.0;T=A.bowl_keys(tr,(-.62,-8.52));setfield(W,ump=False);P=release(r,T,tr);path=Path((tr,P,tr+.8,(0,8,.8),9.8))
    ball=lambda t:(r.solve(T(t)),A.held(r))[1] if t<tr else path(t)
    m,e=emat('red',(1,.02,.04),0);ln=box(3.66,.055,.006,'red',0,(0,-8.84,.011));W.add(ln,m)
    for f,h in((-1,True),(25,True),(26,False)): ln.hide_render=h;ln.keyframe_insert('hide_render',frame=f)
    for f,k in((0,0),(25,0),(26,9),(31,2.5),(36,6),(52,5)): e.inputs[1].default_value=k;e.inputs[1].keyframe_insert('default_value',frame=f)
    cam=lambda f,t:(V((-2.35+.004*f,-9.35+.003*f,.22)),V((-.50,-8.62,.24+.10*smooth01((f-30)/22))),32,1.5,2.2)
    return dict(chars=[(r,T)],warp=Warp(tr-.34,(0,.34),(20,.22),(26,.05),(40,.05),(52,.25)),cam=cam,ball=ball,crowd=dict(mode='tense',amp=0))
@shot(38)
def nbb(W):
    setfield(W,ump=False);u=cast(['ump'])['ump'];r=A.Rig(u);b=dict(root=(0,-12.3,180),hl=(.10,-.16,.95),el=(1,-.5,0));T=A.Track([K(0,**b,hr=(-.28,.05,.85)),K(.12,**b,hr=(-.28,.05,.85)),K(.42,**b,hr=(-.85,.06,1.48),cr=(.05,),er=(-.2,-1,0)),K(.5,**b,hr=(-.86,.06,1.50),cr=(.05,),er=(-.2,-1,0)),K(3,**b,hr=(-.86,.06,1.50),cr=(.05,),er=(-.2,-1,0))])
    cam=lambda f,t:(V((.55-.008*f,-8.0,1.05)),V((.22,-12.3,1.35)),31,4.3,2.2)
    return dict(chars=[(r,T)],warp=Warp(.02,(0,1)),cam=cam,crowd=dict(mode='erupt',amp=.15,speed=8))
@shot(72)
def b5a(W):
    setfield(W);tr=.5;tc=tr+.74;bt=A.drive_keys(tc,SK,step=.55,adv=1.5,pre=1.0)
    ch,ball,P,C=delivery(W,'sammy',tr,tc,bt,bounce=(-.08,5.0),hit=lambda C,t:[(t,C,t+3.3,(-34,-76,10),9.8)]);W.hide(ch[0][0].c)
    def cam(f,t): x=bt(t)['root'];return V((-4.1+.008*f,3.9-.012*f,.85)),V((.2,x[1]-.35,1.12+.35*smooth01((t-tc)*3))),33,5.6,2.6
    return dict(chars=ch,warp=Warp(.42,(0,1),(8,.95),(16,.62),(24,.22),(52,.20),(72,.5)),cam=cam,ball=ball,trail=(tr,.10),crowd=dict(mode='tense',amp=.0))
@shot(48)
def b5b(W):
    setfield(W);a=math.atan2(-34,76/1.06);c=V((*ell(86,a),12.9));tc=0;s=A.Rig(cast(['sammy'])['sammy']);bt=A.drive_keys(tc,SK,step=.55,adv=1.5,hold=5);C=contact(bt,tc,s);end=V((*ell(92,a),17.5));path=Path((tc,C,3.3,end,9.8))
    def cam(f,t): b=path(t);return c+V((0,0,1.5)),V((-2,4,1)).lerp(b,.35+.45*smooth01(f/40)),28,45,8
    return dict(chars=[(s,bt)],warp=Warp(.35,(0,1.2),(48,1.45)),cam=cam,ball=path,big=3.0,trail=(0,1.2),crowd=dict(mode='erupt',amp=.16,speed=9,fill=.9))
def crowdcam(a,r,z,tr,tz,lens,dx=0): 
    p=V((*ell(r,a),z));q=V((*ell(tr,a+dx),tz));return p,q,lens,(q-p).length,3
@shot(30)
def b5c(W):
    a=math.radians(-28);end=V((*ell(80,a),9.6));path=Path((0,(-6,-10,26),1.1,end,9.8))
    return dict(chars=[],warp=Warp(.35,(0,1)),cam=lambda f,t:crowdcam(a,70.5,5.4+.02*f,80,9.2,32),ball=path,big=1.5,trail=(-1,.35),crowd=dict(mode='erupt',amp=.20,speed=9))
@shot(36)
def t_crowd(W):
    a=math.radians(25);return dict(chars=[],warp=Warp(0,(0,.4)),cam=lambda f,t:crowdcam(a-.0008*f,71.5,6.0,79,8.0,44),crowd=dict(mode='tense',amp=.02,speed=1.5))
@shot(30)
def t_dug(W):
    ch,o,i,s=dugout(W,'tense');cam=lambda f,t:(o+i*3.9+s*(1.9-.035*f)+V((0,0,1.35)),o+s*.1+V((0,0,1.38)),34,4.0,2.2);return dict(chars=ch,warp=Warp(0,(0,.6)),cam=cam,crowd=dict(mode='tense',amp=0))
@shot(42)
def t_run(W):
    setfield(W,ump=False);tr=1.9;b=A.Rig(cast(['taylor'])['taylor']);T=A.bowl_keys(tr,(-.62,-8.98));s=A.Rig(cast(['sammy'])['sammy']);ns=nonstriker(W,'nortje')
    def cam(f,t): x=T(t)['root'];return V((-.15,x[1]-2.9+.006*f,.55)),V((-.35,x[1]+3,1.18)),31,3.2,2.5
    return dict(chars=[(b,T),(s,A.Track([A.stance(0,SK)])),ns],warp=Warp(.55,(0,.5),(42,.42)),cam=cam,ball=lambda t:(b.solve(T(t)),A.held(b))[1],crowd=dict(mode='tense',amp=0))
@shot(24)
def t_rel(W):
    tr=1.0;b=A.Rig(cast(['taylor'])['taylor']);T=A.bowl_keys(tr,(-.62,-8.98));P=release(b,T,tr);path=Path((tr,P,tr+.45,(-.42,1.2,.9),9.8))
    return dict(chars=[(b,T)],warp=Warp(tr-.17,(0,.25),(24,.20)),cam=lambda f,t:(V((-.05,-5.6,1.15)),V((-.60,-9.2,1.50)),40,3.7,2),ball=lambda t:(b.solve(T(t)),A.held(b))[1] if t<tr else path(t),spin=(6,2,14),crowd=dict(mode='tense',amp=0))
@shot(36)
def t_hit(W):
    setfield(W);tr=.3;tc=tr+.8;bt=A.drive_keys(tc,SK,step=.66)
    ch,ball,P,C=delivery(W,'sammy',tr,tc,bt,bounce=(-.08,5.6),hit=lambda C,t:[(t,C,t+.5,(C.x-7,C.y-13,.05),9.8)]);W.hide(ch[0][0].c)
    cam=lambda f,t:(V((-2.35+.008*f,5.9+.004*f,.72)),V((.14,8.25,.98)),34,3.4,2.0)
    return dict(chars=ch,warp=Warp(tc-.20,(0,.30),(10,.14),(24,.10),(36,.35)),cam=cam,ball=ball,trail=(tr,.05),spark=(C,tc),crowd=dict(mode='tense',amp=0))
@shot(30)
def t_ball(W):
    a=math.radians(-44);R=V((*ell(64,a),0));d=(R-V((-6,-4,0))).normalized();setfield(W,skip=(2,5));p0=R-d*30;path=Path((0,p0+V((0,0,.05)),2.0,R+V((0,0,.05)),0));side=V((-d.y,d.x,0))
    f=A.Rig(cast(['field'])['field']);st=R-d*13+side*6.5;v=(R-d*3.0-st);yaw=math.degrees(math.atan2(v.x,-v.y));ks,_,_=run_keys(-.2,(st.x,st.y),yaw,6.2,8,1.5,'l',False,26)
    def cam(f_,t): b=path(t);return b-d*(1.5+.01*f_)+side*.25+V((0,0,.38)),b+d*5+V((0,0,.55)),26,2.2,2.6
    return dict(chars=[(f,A.Track(ks))],warp=Warp(.35,(0,.9),(30,.75)),cam=cam,ball=path,big=1.3,trail=(-1,.25),crowd=dict(mode='tense',amp=.03,speed=3))
@shot(18)
def t_rope(W):
    a=math.radians(-44);R=V((*ell(64,a),0));inn=(-R).normalized();side=V((-inn.y,inn.x,0));tufts(W,R+inn*.35,.9,30000,.030)
    path=Path((0,R+inn*1.0+V((0,0,.045)),.50,R+inn*.125+V((0,0,.05)),0),(.5,R+inn*.125+V((0,0,.05)),.62,R+inn*.17+V((0,0,.055)),0),(.62,R+inn*.17+V((0,0,.055)),2,R+inn*.19+V((0,0,.05)),0))
    c=R+inn*.48+side*.60+V((0,0,.13));q=R+inn*.18+V((0,0,.06));return dict(chars=[],warp=Warp(.10,(0,.8),(10,.5),(18,.4)),cam=lambda f,t:(c,q,42,(c-q).length,2.4),ball=path,spin=(20,0,0),crowd=dict(mode='erupt',amp=.16,speed=7))
@shot(42)
def t_erupt(W):
    setfield(W);a=A.Rig(cast(['sammy'])['sammy']);T=A.Track([K(0,root=(0,6,0),hl=(.75,0,1.75),hr=(-.75,0,1.75),ch=(-10,0,0),hd=(-15,0,0))]);W.hide(a.c)
    def cam(f,t): u=smooth01(f/60);return V((34-6*u,-44+4*u,5+19*u)),V((-14,40,17+2*u)),22,None,None
    return dict(chars=[],warp=Warp(0,(0,1)),cam=cam,crowd=dict(mode='erupt',amp=.24,speed=9,fill=.95))
@shot(57)
def c_arms(W):
    setfield(W,keeper=False,ump=False);c=cast(['sammy'])['sammy'];c['batfree']=True;r=A.Rig(c);b=dict(root=(0,0,0),fl=(.20,.06,0),fr=(-.20,-.04,0))
    T=A.Track([K(0,**b,pel=(0,0,.93),hl=(.30,.25,1.1),hr=(-.34,.25,1.15),cl=(.9,),cr=(.9,),ch=(8,0,0),hd=(4,0,0)),K(.35,**b,pel=(0,0,.93),hl=(.45,.25,1.25),hr=(-.5,.25,1.25),cl=(.7,),cr=(.7,),hd=(4,0,0)),
      K(1.15,**b,pel=(0,.04,.97),pr=(-4,0,0),ch=(-14,0,0),hd=(-20,0,0),hl=(.88,.0,1.66),hr=(-.88,.0,1.66),el=(.2,-.3,-1),er=(-.2,-.3,-1),cl=(.2,),cr=(.2,)),K(2.6,**b,pel=(0,.05,.98),pr=(-5,0,0),ch=(-17,0,0),hd=(-26,0,0),hl=(.87,-.06,1.76),hr=(-.87,-.06,1.76),el=(.2,-.3,-1),er=(-.2,-.3,-1),cl=(.2,),cr=(.2,))])
    bat=c['bat'];bat.rotation_mode='XYZ'
    def per(f,t):   # falling bat
        u=max(0,t-.25);z=max(.05,1.25-4.9*u*u);k=min(1,u/.48);bat.location=(-.62-.25*k,-.55-.1*k,z+.02);bat.rotation_euler=(.2+1.37*k,.5*k,.6*k);bat.keyframe_insert('location',frame=f);bat.keyframe_insert('rotation_euler',frame=f)
    def cam(f,t): u=f/57;an=-.55+.75*u;d=3.9-.3*u;return V((d*math.sin(an),-d*math.cos(an),.55+.1*u)),V((0,0,1.22+.08*u)),27,3.7,2.4
    return dict(chars=[(r,T)],warp=Warp(.12,(0,.95),(57,.8)),cam=cam,per=per,crowd=dict(mode='erupt',amp=.24,speed=9))
@shot(30)
def c_mob(W):
    setfield(W,ump=False);c=cast(['sammy'])['sammy'];c['batfree']=True;r=A.Rig(c);b=dict(root=(0,0,12),fl=(.20,.06,0),fr=(-.20,-.04,0));T=A.Track([K(0,**b,pel=(0,.05,.98),pr=(-5,0,0),ch=(-15,0,0),hd=(-20,0,0),hl=(.87,-.06,1.74),hr=(-.87,-.06,1.74),el=(.2,-.3,-1),er=(-.2,-.3,-1))]);c['bat'].hide_render=True
    for o in c['bat'].children:o.hide_render=True
    ch=[(r,T)];n=A.Rig(cast(['nortje'])['nortje']);ks,te,pe=run_keys(0,(-.90,7.4),0,5.4,5,1.38,'l',True,16)
    for t,k in ks:
        if t>.5:k.update(hl=(.5,.35,1.75))
    ch.append((n,A.Track(ks)));sk=['#7a4a32','#a26a48','#5a3523','#c68f70']
    for i,(x,y,sp) in enumerate(((1.1,9.2,5.6),(2.3,10.4,5.8),(-2.4,10.2,5.7),(.2,12.2,6.0))):
        m=make_char('mm%d'%i,jersey=('mm%d'%i,KD+'lrj_front.png',KD+'lrj_front.png'),skin=sk[i],hair=('#15100d',),height=1.78+.03*i,trouser='#6d1230');ks,_,_=run_keys(-.1*i,(x,y),0,sp,8,1.45,'lr'[i%2],False,14)
        for j,(t,k) in enumerate(ks): k.update(hl=(.42,.10,1.98+.05*(j%2)),hr=(-.42,.10,1.98-.05*(j%2)),el=(1,-.2,0),er=(-1,-.2,0))
        ch.append((A.Rig(m),A.Track(ks)))
    return dict(chars=ch,warp=Warp(.45,(0,.85),(30,.5)),cam=lambda f,t:(V((-.5+.006*f,-4.6,.62)),V((.1,1.0,1.28)),27,4.8,2.8),crowd=dict(mode='erupt',amp=.24,speed=9))
SCR=dict(b2a='21',b2b='21',b3a='20',b3b='20',b4a='14',b4b='14',b4c='14',nba='10',nbb='10',b5a='9',b5b='9',b5c='9',t_crowd='3',t_dug='3',t_run='3',t_rel='3',t_hit='3',t_ball='3',t_rope='3',t_erupt='win',c_arms='win',c_mob='win')
def build(name,samples=8,res=(576,1024)):
    n,fn,k=REG[name];import world;world.SCREEN[0]='scr_%s.png'%SCR.get(name,'23');W=World(samples,res);D=fn(W);w=D['warp'];cam=W.cam;cams=[];rs=np.random.RandomState(7);hx,hy=rs.rand(3)*9,rs.rand(3)*9
    asp=res[0]/res[1]
    for f in range(-1,n+1):
        t=w(f);p,q,lens,foc,fs=D['cam'](f,t);p=V(p);q=V(q);d=(q-p).length
        q=q+V((math.sin(f*.11+hx[0])+.5*math.sin(f*.23+hx[1]),math.sin(f*.09+hy[0]),math.sin(f*.13+hy[1])+.5*math.sin(f*.27)))*d*.0016
        cam.location=p;e=(q-p).to_track_quat('-Z','Y').to_euler('XYZ',cam.rotation_euler);cam.rotation_euler=e;cam.data.lens=lens
        cam.keyframe_insert('location',frame=f);cam.keyframe_insert('rotation_euler',frame=f);cam.data.keyframe_insert('lens',frame=f)
        if foc: cam.data.dof.use_dof=True;cam.data.dof.focus_distance=foc;cam.data.dof.aperture_fstop=fs;cam.data.dof.keyframe_insert('focus_distance',frame=f)
        if f%4==0 or f==n-1: ty=18/lens;cams.append((Matrix.Translation(p)@e.to_matrix().to_4x4(),ty*asp,ty))
    for f in range(-1,n+1):
        t=w(f)
        for r,T in D['chars']: r.bake(T(t),f)
        if D.get('per'):D['per'](f,t)
        if D.get('ball'):
            b=D['ball'](t);W.ball.location=b;s=D.get('spin',(9,3,2));W.ball.rotation_euler=(-t*s[0],t*s[1],t*s[2]);W.ball.keyframe_insert('location',frame=f);W.ball.keyframe_insert('rotation_euler',frame=f)
    if not D.get('ball'):W.ball.hide_render=True
    elif D.get('big'):W.ball.scale=(D['big'],)*3
    if D.get('crowd'):W.crowd(cams,**D['crowd'])
    if D.get('spark'):
        C,tc=D['spark'];m,e=emat('spk',(1,.7,.35),0);g=random.Random(4);L=[]
        for i in range(46):
            v=V((g.gauss(0,1),g.gauss(-.5,1),g.gauss(.2,1))).normalized();a=g.uniform(.05,.16);L.append([C+v*a,C+v*(a+.03),C+v*(a+g.uniform(.05,.2))])
        D['_s']=W.add(tube(L,.0016,'sp',4),m);D['_e']=e
    def frame(f):
        """per-frame: trail geometry, sparks"""
        t=w(f);tr=D.get('trail')
        if tr and D.get('ball'):
            if W.trail: bpy.data.objects.remove(W.trail);W.trail=None
            t0=max(tr[0],t-tr[1])
            if t>t0+.004:
                c=W.trailc;c.splines.clear();sp=c.splines.new('POLY');N=28;sp.points.add(N-1);b0=D['ball'](t);ds=(b0-W.cam.location).length;wd=D.get('big',1)*max(.38,ds/38)
                for i in range(N):
                    u=i/(N-1);p=D['ball'](t0+(t-t0)*u*.985);sp.points[i].co=(*p,1);sp.points[i].radius=max(.02,u**1.3)*wd
                W.trail=bpy.data.objects.new('trail',c);W.col.objects.link(W.trail)
        if D.get('_e'):
            dt=t-D['spark'][1];D['_s'].hide_render=not(0<=dt<.09);D['_e'].inputs[1].default_value=60*math.exp(-max(0,dt)/.02) if dt>=0 else 0
    return W,n,frame,D
if __name__=='__main__':
    name=sys.argv[1];out=sys.argv[2];spec=sys.argv[3];samples=int(sys.argv[4]);res=tuple(int(x) for x in sys.argv[5].split('x'));t0=time.time();os.makedirs(out,exist_ok=True)
    if len(sys.argv)>6: pass
    W,n,frame,D=build(name,samples,res);sc=W.sc;sc.render.image_settings.file_format='PNG';sc.render.image_settings.compression=30
    if os.environ.get('THREADS'): sc.render.threads_mode='FIXED';sc.render.threads=int(os.environ['THREADS'])
    fr=range(n) if spec=='all' else [int(x) for x in spec.split(',')] if ':' not in spec else range(*[int(x) for x in spec.split(':')])
    print('BUILD',name,n,round(time.time()-t0,1),flush=True)
    if os.environ.get('NOMB'): sc.render.use_motion_blur=False
    if os.environ.get('FASTDN'): sc.cycles.denoising_quality='FAST'
    for f in fr:
        p=f'{out}/{name}_{f:04d}.png'
        if os.path.exists(p) and spec=='all':continue
        t1=time.time();sc.frame_set(f);frame(f);sc.render.filepath=p+'.tmp.png';bpy.ops.render.render(write_still=True);os.replace(p+'.tmp.png',p);print('F',name,f,round(time.time()-t1,2),flush=True)
