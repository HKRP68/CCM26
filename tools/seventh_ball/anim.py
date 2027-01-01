"""Pose solver: keyed targets -> IK -> pose-bone keyframes. Local vectors are (left, forward, up)."""
import math,numpy as np
from mathutils import Vector,Matrix,Quaternion
from scipy.interpolate import PchipInterpolator
def L(v): return Vector((v[0],-v[1],v[2]))
def Rx(a):return Matrix.Rotation(a,3,'X')
def Ry(a):return Matrix.Rotation(a,3,'Y')
def Rz(a):return Matrix.Rotation(a,3,'Z')
def eul(p): return Rz(math.radians(p[2]))@Ry(math.radians(p[1]))@Rx(math.radians(p[0]))  # pitch fwd, roll left, yaw left
def fr(d,n):
    d=d.normalized();n=(n-d*n.dot(d)).normalized();m=Matrix((d,n,d.cross(n)));return m.transposed()
DEF=dict(root=(0,0,0),z=0.0,pel=(0,0,.97),pr=(0,0,0),ch=(0,0,0),hd=(0,0,0),hl=(.28,.05,.85),hr=(-.28,.05,.85),el=(.6,-.6,-.1),er=(-.6,-.6,-.1),
 fl=(.13,0,0),fr=(-.13,0,0),fla=(0,8),fra=(0,-8),kl=(.15,1,0),kr=(-.15,1,0),cl=(.25,),cr=(.25,),
 bt=(.05,.3,.95),bd=(0,0,-1),bn=(1,0,0),bw=(0,),bl=(1,))
# bw: 1 = hands on the bat
def K(t,base=None,**k): d=dict(DEF if base is None else base[1]);d.update(k);return (t,d)
def rootmat(r): return Matrix.Translation((r[0],r[1],0)),Rz(math.radians(r[2]))
class Track:
    def __init__(s,keys):
        keys=sorted(keys,key=lambda k:k[0]);s.t=[k[0] for k in keys];s.p={}
        W=[]
        for t,d in keys:
            d=dict(d);T,R=rootmat(d['root'])
            for f in('fl','fr'):
                v=R@L(d[f]) if d.get(f+'w') is None else None
                d[f]=tuple(Vector((d['root'][0],d['root'][1],0))+v) if v is not None else d[f+'w']
            W.append(d)
        for k in DEF:
            a=np.array([np.atleast_1d(w[k]) for w in W],float)
            s.p[k]=PchipInterpolator(s.t,a,axis=0) if len(s.t)>1 else None
            if len(s.t)==1: s.p[k]=(lambda v:(lambda t:v))(a[0])
        s.fn={}
    def __call__(s,t):
        t=min(max(t,s.t[0]),s.t[-1]);d={k:f(t) for k,f in s.p.items()}
        for k,f in s.fn.items():
            v=f(t)
            if v is not None:d[k]=np.array(v)
        return d
class Rig:
    def __init__(s,c):
        s.c=c;s.arm=c['arm'];s.J=c['J'];s.g=c['ground'];J=s.J
        s.rest={b.name:b.matrix_local.to_3x3() for b in s.arm.data.bones};s.par={b.name:(b.parent.name if b.parent else None) for b in s.arm.data.bones}
        s.order=[b.name for b in s.arm.data.bones]
        s.sc=c['k']  # body scale
        s.last={};s.leg=(J['thigh_l'][0]-J['calf_l'][0]).length+(J['calf_l'][0]-J['foot_l'][0]).length;s.hs=min(1,s.leg/.925)
    def limb(s,a0,b0,c0,A,C,pole):
        """two-bone: rest joints a0,b0,c0; posed start A, target C; returns D1,D2,B,C"""
        l1=(b0-a0).length;l2=(c0-b0).length;v=C-A;d=v.length;mx=(l1+l2)*.9985
        if d>mx: C=A+v.normalized()*mx;v=C-A;d=mx
        d=max(d,abs(l1-l2)+.02);u=v.normalized();p=(pole-u*pole.dot(u))
        p=p.normalized() if p.length>1e-4 else u.orthogonal().normalized()
        x=(l1*l1-l2*l2+d*d)/(2*d);h=math.sqrt(max(0,l1*l1-x*x));B=A+u*x+p*h
        n0=(b0-a0).cross(c0-b0);n=(B-A).cross(C-B)
        if n.length<1e-5:n=u.cross(p)
        return fr(B-A,n)@fr(b0-a0,n0).transposed(),fr(C-B,n)@fr(c0-b0,n0).transposed(),B,C
    def solve(s,d):
        J=s.J;d=dict(d);h=s.hs
        for q in('pel','hl','hr'): v=d[q];d[q]=(v[0],v[1],v[2]*h)
        T,R=rootmat(d['root']);org=Vector((d['root'][0],d['root'][1],float(np.atleast_1d(d['z'])[0])));k=s.sc
        D={};pelD=R@eul(d['pr']);D['pelvis']=pelD;D['Root']=Matrix.Identity(3)
        pel=org+R@L(d['pel'])
        ch=eul(d['ch']);q=ch.to_quaternion();I=Quaternion()
        D['spine_01']=pelD@I.slerp(q,.33).to_matrix();D['spine_02']=pelD@I.slerp(q,.66).to_matrix();D['spine_03']=pelD@ch
        hq=eul(d['hd']).to_quaternion();D['neck_01']=D['spine_03']@I.slerp(hq,.4).to_matrix();D['head']=D['spine_03']@hq.to_matrix()
        P={'pelvis':pel}
        for b,p in(('spine_01','pelvis'),('spine_02','spine_01'),('spine_03','spine_02'),('neck_01','spine_03'),('head','neck_01')): P[b]=P[p]+D[p]@(J[b][0]-J[p][0])
        out={};bm=None;bw0=float(d['bw'][0])
        # bat
        hnd=org+R@L(d['bt']);bd=(R@L(d['bd'])).normalized();bn=R@L(d['bn']);Z=-bd;Y=-(bn-Z*bn.dot(Z)).normalized();X=Y.cross(Z)
        bm=Matrix((X,Y,Z)).transposed();out['bat']=Matrix.Translation(hnd)@bm.to_4x4()
        for sd in'lr':
            bw=bw0*(float(d['bl'][0]) if sd=='l' else 1);cn='clavicle_'+sd;sh0=J['upperarm_'+sd][0];C0=P['spine_03']+D['spine_03']@(J[cn][0]-J['spine_03'][0])
            tgt=org+R@L(d['h'+sd]);grip=None
            if 'bat' in s.c:
                g=hnd+bd*(.06 if sd=='l' else .165);S_=C0+D['spine_03']@(sh0-J[cn][0]);pv=S_-g;pv=(pv-bd*pv.dot(bd));pv=pv.normalized()
                grip=(g,pv);tgt=tgt.lerp(g+pv*.085+Vector((0,0,.0)),bw)
            # shoulder girdle follows the reach
            S0=C0+D['spine_03']@(sh0-J[cn][0]);a=(S0-C0).normalized();b=(tgt-C0).normalized();full=a.rotation_difference(b);cl=Quaternion().slerp(full,.18 if b.angle(a)<1.9 else .1)
            D[cn]=cl.to_matrix()@D['spine_03'];S0=C0+D[cn]@(sh0-J[cn][0])
            D['upperarm_'+sd],D['lowerarm_'+sd],E,H=s.limb(sh0,J['lowerarm_'+sd][0],J['hand_'+sd][0],S0,tgt,R@L(d['e'+sd]))
            D['hand_'+sd]=D['lowerarm_'+sd]
            P['lowerarm_'+sd]=E;P['hand_'+sd]=H;P['upperarm_'+sd]=S0
            if 'bat' in s.c:
                fd=(H-E).normalized()
                # off-bat fist: handle axis perpendicular to the forearm
                ax=(D['lowerarm_'+sd]@Vector((0,1,0)));ax=(ax-fd*ax.dot(fd)).normalized();Zf=ax;Xf=-fd;Yf=Zf.cross(Xf);mf=Matrix((Xf,Yf,Zf)).transposed()
                Xb=grip[1];Zb=-bd;Yb=Zb.cross(Xb);mb=Matrix((Xb,Yb,Zb)).transposed()
                qf=mf.to_quaternion().slerp(mb.to_quaternion(),bw) if bw<1 else mb.to_quaternion()
                pos=(H+fd*.085).lerp(grip[0],bw);out['gl_'+sd]=Matrix.Translation(pos)@qf.to_matrix().to_4x4()
            # fingers
            curl=float(d['c'+sd][0]);hr=D['hand_'+sd];hw=J['hand_'+sd][0];i0=J['index_01_'+sd][0]-hw;p0=J['pinky_01_'+sd][0]-hw;hinge=(i0-p0).normalized()*(1 if sd=='r' else -1)*-1
            for f in('index','middle','ring','pinky','thumb'):
                cum=0
                for j in(1,2,3):
                    amt=(1.15,1.5,.9)[j-1]*curl if f!='thumb' else (.25,.5,.5)[j-1]*curl
                    if f=='thumb': axx=hinge.lerp(-(J['middle_01_'+sd][0]-hw).normalized()*(1 if sd=='l' else -1),.5).normalized()
                    else: axx=hinge
                    cum+=amt;D[f'{f}_0{j}_{sd}']=hr@Matrix.Rotation(cum,3,axx)
            hp=P['pelvis']+pelD@(J['thigh_'+sd][0]-J['pelvis'][0]);fa=d['f'+sd+'a'];an0=J['foot_'+sd][0];F=Rz(math.radians(d['root'][2]+fa[1]))@Rx(math.radians(fa[0]))
            ft=Vector(d['f'+sd]);foot=Vector((ft.x,ft.y,ft.z+org.z+(an0.z-s.g)))
            # heel lift pivots about the toe
            toe0=J['ball_'+sd][0]-an0;toe0=Vector((toe0.x,toe0.y,s.g-an0.z));flat=Rz(math.radians(d['root'][2]+fa[1]));foot+=flat@toe0-F@toe0
            D['thigh_'+sd],D['calf_'+sd],KN,AN=s.limb(J['thigh_'+sd][0],J['calf_'+sd][0],an0,hp,foot,R@L(d['k'+sd]))
            D['foot_'+sd]=F;D['ball_'+sd]=F;P['foot_'+sd]=AN;P['calf_'+sd]=KN
        s.D,s.P=D,P;return out
    def bake(s,d,f):
        out=s.solve(d);I=Matrix.Identity(3)
        for b in s.order:
            pb=s.arm.pose.bones[b];D=s.D.get(b,I);p=s.par[b];Dp=s.D.get(p,I) if p else I;R=s.rest[b]
            q=(R.transposed()@Dp.transposed()@D@R).to_quaternion()
            if b in s.last and s.last[b].dot(q)<0:q.negate()
            s.last[b]=q;pb.rotation_quaternion=q;pb.keyframe_insert('rotation_quaternion',frame=f)
            if b=='pelvis': pb.location=R.transposed()@(s.P['pelvis']-s.J['pelvis'][0]);pb.keyframe_insert('location',frame=f)
        if 'bat' in s.c:
            for k,o in(('bat',s.c['bat']),('gl_l',s.c['gl']['l']),('gl_r',s.c['gl']['r'])):
                if k=='bat' and s.c.get('batfree'): continue
                o.rotation_mode='QUATERNION';m=out[k];o.location=m.translation;q=m.to_quaternion()
                if k in s.last and s.last[k].dot(q)<0:q.negate()
                s.last[k]=q;o.rotation_quaternion=q;o.keyframe_insert('location',frame=f);o.keyframe_insert('rotation_quaternion',frame=f)
        return out
# ---------- motion library ----------
def run_keys(t0,p0,yaw,speed,n,step=1.15,start='l',carry=False,lean=14):
    """n steps from p0 along facing direction"""
    dr=Rz(math.radians(yaw))@Vector((0,-1,0));lf=Rz(math.radians(yaw))@Vector((1,0,0));dt=step/speed;ks=[];P0=Vector((p0[0],p0[1],0))
    def strike(i): sd=start if i%2==0 else('r' if start=='l' else'l');return sd,P0+dr*(step*i+.28)+lf*(.07 if sd=='l' else -.07)
    for h in range(0,2*n+1):
        i=h//2;half=h%2;t=t0+h*dt/2;bp=P0+dr*(step*h/2);sd,ps=strike(i);od='r' if sd=='l' else 'l'
        kw={};kw['root']=(bp.x,bp.y,yaw);kw['pel']=(0,0,.90+(.045 if half else 0));kw['pr']=(lean*.5,0,(8 if sd=='r' else -8)*(1-half));kw['ch']=(lean*.5,0,(-22 if sd=='r' else 22)*(1-half));kw['hd']=(-lean*.5,0,0)
        if half:   # mid stance, other leg passes
            kw['f'+sd+'w']=(ps.x,ps.y,0);kw['f'+sd+'a']=(0,0);o=bp+lf*(.07 if od=='l' else -.07)-dr*.10;kw['f'+od+'w']=(o.x,o.y,.30);kw['f'+od+'a']=(35,0)
        else:
            kw['f'+sd+'w']=(ps.x,ps.y,.0);kw['f'+sd+'a']=(-8,0);o=bp+lf*(.07 if od=='l' else -.07)-dr*.62;kw['f'+od+'w']=(o.x,o.y,.24);kw['f'+od+'a']=(62,0)
        a=1 if sd=='r' else -1;a*=(1-half)
        if not carry:
            kw['hl']=(.24,.06+.30*a,1.12+.10*a);kw['hr']=(-.24,.06-.30*a,1.12-.10*a)
        else:
            kw.update(hl=(.24,.06+.28*a,1.12+.10*a),bw=(1,),bl=(0,),bt=(-.27,.06-.24*a,1.02-.05*a),bd=(.05,.9,-.45),bn=(0,.45,.9))
        kw['el']=(.5,-.9,-.2);kw['er']=(-.5,-.9,-.2);kw['cl']=kw['cr']=(.7,)
        ks.append(K(t,**kw))
    return ks,t0+n*dt,P0+dr*(step*n)
def circ(th,r=.62,c=(-.20,.03,1.47),out=.12):
    a=math.radians(th);return (c[0]-out*abs(math.sin(a)),c[1]+r*math.cos(a),c[2]+r*math.sin(a))
def bowl_keys(tr,front=( -.62,-8.95),steps=5,speed=3.6):
    """right-arm delivery heading +Y; tr release; front-foot landing (x,y)"""
    fx,fy=front;Y=lambda d:fy+d
    root=lambda d,y=180:(fx+.08,Y(d),y)
    def W(x,d,z=0): return (fx+x,Y(d),z)
    tb=tr-.50;start=Y(-1.95)-steps*1.0
    ks,te,pe=run_keys(tb-steps*1.0/speed,(fx+.08,start),180,speed,steps,step=1.0,start='r' if steps%2==0 else 'l',lean=10)
    for t,k in ks: k['cr']=(.75,)
    ks=ks[:-1]
    ks+=[K(tr-.42,root=root(-1.55),pel=(0,0,1.03),pr=(-4,0,-25),ch=(-8,0,-25),hd=(5,0,40),hl=(.12,.30,1.62),hr=(-.10,.28,1.30),el=(.8,.2,-.6),er=(-.9,-.2,-.5),flw=W(.16,-1.45,.42),frw=W(-.02,-1.62,.20),fla=(10,0),fra=(35,-20),cr=(.75,)),
     K(tr-.27,root=root(-1.02),pel=(0,0,.95),pr=(-6,0,-62),ch=(-12,8,-18),hd=(8,0,68),hl=(.22,.36,1.95),hr=circ(-40,.5),el=(.8,0,-.5),er=(-.9,-.3,0),flw=W(.10,-.72,.45),frw=W(-.02,-1.10,0),fla=(-5,20),fra=(0,-60),cr=(.75,)),
     K(tr-.17,root=root(-.72),pel=(0,0,.94),pr=(-6,0,-62),ch=(-12,10,-18),hd=(8,0,70),hl=(.25,.62,1.66),hr=circ(-110,.60),el=(.8,0,-.5),er=(-.9,-.3,0),flw=W(.03,-.18,.26),frw=W(-.02,-1.10,0),fla=(-15,10),fra=(8,-60),cr=(.75,)),
     K(tr-.09,root=root(-.45),pel=(0,0,.93),pr=(-3,0,-48),ch=(-8,12,-14),hd=(6,0,56),hl=(.30,.52,1.25),hr=circ(-182,.61),el=(.8,-.2,-.3),er=(-.6,-.9,.2),flw=W(0,0,.02),frw=W(-.02,-1.06,.02),fla=(-12,5),fra=(32,-50),cr=(.7,)),
     K(tr,root=root(-.20),pel=(0,.02,.95),pr=(6,6,-10),ch=(10,14,4),hd=(-4,-8,6),hl=(.30,.12,1.02),hr=circ(-262,.64),el=(.6,-.9,0),er=(-.7,-.5,.5),flw=W(0,0,0),frw=W(-.05,-.95,.14),fla=(0,2),fra=(62,-30),cr=(.45,)),
     K(tr+.09,root=root(.05),pel=(0,.05,.93),pr=(18,4,12),ch=(22,6,22),hd=(-22,0,-22),hl=(.32,-.18,1.05),hr=(-.02,.66,1.10),el=(.5,-.9,0),er=(-.8,0,.3),flw=W(0,0,0),frw=W(-.10,-.45,.38),fla=(6,0),fra=(65,-10),cr=(.2,)),
     K(tr+.20,root=root(.38),pel=(0,.05,.88),pr=(24,0,26),ch=(26,0,24),hd=(-32,0,-40),hl=(.34,-.30,1.15),hr=(.22,.42,.72),el=(.4,-.9,.2),er=(-.8,.2,.3),flw=W(0,0,.02),frw=W(-.14,.32,.28),fla=(30,0),fra=(20,-4),cr=(.2,)),
     K(tr+.34,root=root(.85),pel=(0,0,.88),pr=(16,0,10),ch=(18,0,8),hd=(-24,0,-10),hl=(.34,-.1,1.05),hr=(.05,.34,.85),flw=W(.03,.30,.22),frw=W(-.16,.95,0),fla=(55,0),fra=(0,-4)),
     K(tr+.56,root=root(1.40),pel=(0,0,.92),pr=(8,0,0),ch=(10,0,0),hd=(-12,0,0),hl=(.30,.15,1.05),hr=(-.28,.15,1.05),flw=W(.10,1.55,0),frw=W(-.16,.98,.08),fra=(40,0)),
     K(tr+.95,root=root(1.75),pel=(0,0,.93),pr=(5,0,0),ch=(8,0,0),hd=(-8,0,0),hl=(.34,.18,1.02),hr=(-.34,.18,1.02),flw=W(.16,1.62,0),frw=W(-.20,1.72,0))]
    T=Track(ks)
    return T
# batting: root yaw -90 => chest to the off side (-X), left shoulder to the bowler (-Y)
ST=dict(pel=(-.02,-.04,.90),pr=(14,0,0),ch=(20,4,8),hd=(-26,0,62),fl=(.22,.02,0),fr=(-.22,0,0),fla=(0,12),fra=(0,-4),kl=(.3,1,0),kr=(-.1,1,0),
        bt=(.02,.34,.92),bd=(-.28,.06,-1),bn=(1,.25,0),bw=(1,),el=(.9,.2,.1),er=(-.5,-.4,-.9),cl=(.8,),cr=(.8,))
def stance(t,root,**k): d=dict(ST);d.update(k);return K(t,root=root,**d)
def drive_keys(tc,root,step=.55,loft=1.0,adv=0.0,yaw2=None,pre=1.1,hold=1.2):
    """tc contact. step: front foot stride; adv: extra metres danced down the pitch (along -Y)"""
    x,y,w=root;r=lambda a:(x,y-a,w);F=lambda a,b,c=0:(x-b,y-a,c)   # world: a toward bowler, b off side
    ks=[stance(tc-pre-.6,r(0)),stance(tc-pre,r(0)),stance(tc-pre+.18,r(0),bt=(.0,.34,.95),bd=(-.40,.05,-.95))]
    if adv:
        ks+=[stance(tc-.72,r(.05),pel=(.05,0,.90),bt=(-.08,.30,1.05),bd=(-.8,0,-.3),flw=F(.35,.0,.10),frw=F(-.22,0)),
             stance(tc-.56,r(adv*.35),pel=(.05,0,.92),bt=(-.16,.24,1.15),bd=(-.75,-.1,.35),flw=F(.62,.02),frw=F(.0,-.12,.10),fra=(25,-4)),
             stance(tc-.40,r(adv*.65),pel=(0,0,.90),bt=(-.20,.22,1.22),bd=(-.55,-.15,.85),flw=F(.62,.02),frw=F(adv*.78,-.10),fra=(0,-4))]
    else:
        ks+=[stance(tc-.42,r(0),pel=(.0,0,.90),bt=(-.16,.25,1.13),bd=(-.8,-.05,.3),flw=F(.34,.02,.09),frw=F(-.22,0))]
    fa=adv+.22+step;rb=(adv*.78 if adv else -.22);bx=-.10 if adv else 0;m=adv+step*.55
    ks+=[stance(tc-.24,r(adv+step*.18),pel=(.05,.03,.88),pr=(12,2,4),ch=(16,8,-4),hd=(-20,0,66),bt=(-.20,.20,1.26),bd=(-.35,-.15,.95),flw=F(fa,.10,.02),fla=(0,35),frw=F(rb,bx),el=(.9,.5,.5),er=(-.7,-.6,.1)),
     stance(tc-.13,r(adv+step*.32),pel=(.08,.05,.86),pr=(10,3,12),ch=(16,10,6),hd=(-18,0,52),bt=(-.06,.28,1.18),bd=(-.98,.10,.10),flw=F(fa,.10),fla=(0,35),frw=F(rb,bx),el=(.9,.6,.5),er=(-.6,-.5,-.5)),
     stance(tc-.05,r(m-step*.12),pel=(.10,.06,.85),pr=(10,4,22),ch=(16,8,16),hd=(-16,0,34),bt=(.18,.36,1.02),bd=(-.62,.14,-.78),flw=F(fa,.10),fla=(0,38),frw=F(rb,bx,.02),fra=(18,0),el=(.9,.7,.4),er=(-.5,-.2,-.9)),
     stance(tc,r(m),pel=(.12,.06,.85),pr=(8,4,30),ch=(12,4,22),hd=(-10,0,18),bt=(.33,.40,1.0),bd=(.05,.10,-1),flw=F(fa,.10),fla=(0,42),frw=F(rb,bx,.03),fra=(32,8),el=(.9,.7,.5),er=(-.4,0,-1)),
     stance(tc+.07,r(m+.04),pel=(.13,.06,.87),pr=(4,2,42),ch=(2,-2,26),hd=(-6,0,6),bt=(.50,.40,1.12),bd=(.80,.10,-.58*loft-.1),bn=(.6,.1,.8),flw=F(fa,.10),fla=(0,46),frw=F(rb,bx,.05),fra=(42,16),el=(.9,.4,.6),er=(-.2,.4,-.9)),
     stance(tc+.16,r(m+.06),pel=(.13,.05,.91),pr=(-2,0,54),ch=(-8,-4,26),hd=(-4,0,0),bt=(.55,.30,1.50),bd=(.66,-.1,.72),bn=(-.6,.1,.8),flw=F(fa,.10),fla=(0,50),frw=F(rb,bx,.07),fra=(52,28),el=(.9,.3,-.1),er=(-.1,.8,-.6)),
     stance(tc+.30,r(m+.07),pel=(.12,.05,.93),pr=(-5,0,62),ch=(-12,-4,28),hd=(-6,0,-6),bt=(.42,.12,1.78),bd=(-.10,-.45,.80),bn=(-.9,0,-.1),flw=F(fa,.10),fla=(0,54),frw=F(rb,bx,.08),fra=(56,36),el=(.8,.6,-.1),er=(-.2,.9,-.2)),
     stance(tc+.50,r(m+.07),pel=(.12,.05,.94),pr=(-5,0,66),ch=(-12,-4,28),hd=(-8,0,-8),bt=(.34,.02,1.80),bd=(-.55,-.72,.15),bn=(-.8,.5,0),flw=F(fa,.10),fla=(0,56),frw=F(rb,bx,.08),fra=(58,40),el=(.8,.7,-.1),er=(-.3,.9,-.1)),
     stance(tc+hold,r(m+.07),pel=(.12,.05,.94),pr=(-4,0,68),ch=(-10,-4,28),hd=(-8,0,-8),bt=(.33,.02,1.78),bd=(-.58,-.74,.02),bn=(-.8,.5,0),flw=F(fa,.10),fla=(0,56),frw=F(rb,bx,.08),fra=(58,40),el=(.8,.7,-.1),er=(-.3,.9,-.1))]
    return Track(ks)
def rsweep_keys(tc,root,hold=1.4):
    x,y,w=root;r=lambda a:(x,y-a,w);F=lambda a,b,c=0:(x-b,y-a,c)
    kn=dict(flw=F(.78,.20),fla=(0,60),frw=F(-.34,-.02,.03),fra=(62,30),kl=(1,.5,0),kr=(.5,.5,-.6))
    ks=[stance(tc-1.7,r(0)),stance(tc-1.0,r(0)),
     stance(tc-.55,r(.08),pel=(.05,0,.82),bt=(.02,.32,1.10),bd=(-.3,.2,.8),flw=F(.45,.12,.10),fla=(0,35),frw=F(-.22,0)),
     stance(tc-.34,r(.22),pel=(.04,.0,.62),pr=(14,0,30),ch=(24,0,24),hd=(-26,0,8),bt=(.34,.30,1.02),bd=(.75,-.35,.60),bn=(-.3,.8,.3),el=(.9,-.2,.2),er=(-.2,.6,-.3),**dict(kn,frw=F(-.26,0,.02),fra=(45,20))),
     stance(tc-.16,r(.28),pel=(.02,.0,.50),pr=(16,0,36),ch=(28,0,22),hd=(-28,0,2),bt=(.44,.44,.78),bd=(.92,.25,.18),bn=(-.35,.95,0),el=(.9,-.2,.3),er=(0,.6,.2),**kn),
     stance(tc-.06,r(.30),pel=(.02,.0,.48),pr=(16,0,34),ch=(28,0,12),hd=(-28,0,4),bt=(.42,.52,.66),bd=(.62,.76,-.14),bn=(-.8,.6,.25),el=(.9,-.2,.3),er=(-.2,.3,.6),**kn),
     stance(tc,r(.30),pel=(.02,.0,.48),pr=(16,0,30),ch=(26,0,0),hd=(-24,0,8),bt=(.32,.56,.64),bd=(.10,.98,-.18),bn=(-.94,.1,.42),el=(.9,-.1,.4),er=(-.5,0,.6),**kn),
     stance(tc+.07,r(.30),pel=(.02,.0,.49),pr=(14,0,24),ch=(20,0,-14),hd=(-22,0,0),bt=(.16,.56,.74),bd=(-.62,.76,.10),bn=(-.7,-.5,.4),el=(.8,.1,.5),er=(-.8,-.2,.4),**kn),
     stance(tc+.17,r(.30),pel=(.02,.0,.51),pr=(10,0,16),ch=(12,0,-26),hd=(-20,0,-22),bt=(.0,.46,1.02),bd=(-.88,.10,.44),bn=(-.2,-.9,.2),el=(.7,.5,.3),er=(-.9,-.4,.2),**kn),
     stance(tc+.36,r(.30),pel=(.02,.0,.54),pr=(4,0,10),ch=(4,0,-34),hd=(-22,0,-40),bt=(-.10,.34,1.20),bd=(-.62,-.48,.60),bn=(.3,-.9,0),el=(.6,.8,.1),er=(-.9,-.5,0),**kn),
     stance(tc+hold,r(.30),pel=(.02,.0,.56),pr=(2,0,8),ch=(0,0,-36),hd=(-22,0,-44),bt=(-.11,.33,1.22),bd=(-.60,-.50,.62),bn=(.3,-.9,0),el=(.6,.8,.1),er=(-.9,-.5,0),**kn)]
    return Track(ks)

def tip(r,f,sd):
    """world position of a finger tip after solve()"""
    J=r.J;p=r.P['hand_'+sd];b='hand_'+sd
    for j in(1,2,3): n=f'{f}_0{j}_{sd}';p=p+r.D[b]@(J[n][0]-J[b][0]);b=n
    return p+r.D[b]@(J[b][1]-J[b][0])*1.25
def held(r,sd='r'):
    t=[tip(r,f,sd) for f in('index','middle','thumb')];c=sum(t,Vector((0,0,0)))/3;w=r.P['hand_'+sd];return c.lerp(w,.12)
