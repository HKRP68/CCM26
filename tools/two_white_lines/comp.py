"""Two White Lines, 9 s sample. 30 fps, 100 bpm (18 f/beat). comp.py part parts | comp.py list f,f"""
import cv2,numpy as np,sys,os,math
from PIL import Image,ImageDraw,ImageFont
cv2.setNumThreads(1)
W,H=1080,1920;FT='../ov/';GOLD=np.array((.96,.72,.30));BONE=np.array((.97,.94,.88));RED=np.array((1.,.06,.08))
LAND=36;REW=90;N23=108;HERO=[144,180,216];END=270
cl=lambda v,a=0,b=1:min(b,max(a,v));ss=lambda u:(lambda u:u*u*(3-2*u))(cl(u));eo=lambda u,p=4:1-(1-cl(u))**p;ei=lambda u,p=3:cl(u)**p
_f={}
def font(n,s):
    k=(n,int(s));_f.setdefault(k,ImageFont.truetype(FT+dict(A='Anton-Regular',B='SairaCondensed-Black',S='SairaCondensed-SemiBold',X='SairaExtraCondensed-ExtraBold')[n]+'.ttf',int(s)));return _f[k]
_t={}
def text(t,n,s,ls=0):
    """alpha mask cropped to glyphs"""
    k=(t,n,int(s),ls)
    if k not in _t:
        f=font(n,s);w=int(sum(f.getlength(c)+ls for c in t))+80;im=Image.new('L',(w,int(s*1.7)),0);d=ImageDraw.Draw(im);x=40
        for c in t:d.text((x,10),c,font=f,fill=255);x+=f.getlength(c)+ls
        a=np.asarray(im,np.float32)/255;ys,xs=np.where(a>.02);_t[k]=a[ys.min():ys.max()+1,xs.min():xs.max()+1]
    return _t[k]
def fit(t,n,w,ls=0):
    s=200;a=text(t,n,s,ls);return text(t,n,s*w/a.shape[1],ls)
def warp(a,cx,cy,sc=1,rot=0,asc=None,anchor=(.5,.5)):
    h,w=a.shape[:2];sx,sy=(sc,sc) if asc is None else (sc*asc[0],sc*asc[1]);c,s=math.cos(rot),math.sin(rot);M=np.array([[sx*c,-sy*s,0],[sx*s,sy*c,0]],np.float32);o=M[:,:2]@np.array([w*anchor[0],h*anchor[1]]);M[:,2]=(cx-o[0],cy-o[1])
    return cv2.warpAffine(a,M,(W,H),flags=cv2.INTER_AREA if min(sx,sy)<.6 else cv2.INTER_LINEAR)
def over(I,a,c,o=1): a=(a*o)[...,None];return I*(1-a)+np.asarray(c,np.float32)*a
def add(I,a,c,o=1): return I+a[...,None]*np.asarray(c,np.float32)*o
def blur(a,s):
    d=max(1,int(s/3));b=cv2.resize(a,(W//d,H//d),interpolation=cv2.INTER_AREA);return cv2.resize(cv2.GaussianBlur(b,(0,0),s/d),(W,H),interpolation=cv2.INTER_LINEAR)
yy,xx=np.mgrid[0:H,0:W].astype(np.float32)
def fbm(seed,n=1024,beta=2.9):
    r=np.random.default_rng(seed);k=np.hypot(*np.meshgrid(np.fft.fftfreq(n)*n,np.fft.fftfreq(n)*n));k[0,0]=1;x=np.fft.ifft2(np.fft.fft2(r.normal(size=(n,n)))*k**(-beta/2)*(k>1)).real;x=(x-x.mean())/x.std();return np.clip(.5+.25*x,0,1).astype(np.float32)
SM=[fbm(s) for s in(3,9)]
def smoke(t,sc=1.5,dx=14,dy=-9):
    o=1
    for i,(S,k) in enumerate(zip(SM,(1,.6))): m=np.array([[sc*k,0,(dx*t*(1+i))%2048*.3],[0,sc*k,(dy*t*(1+i))*.3]],np.float32);o=o*cv2.warpAffine(S,m,(W//3,H//3),flags=cv2.INTER_LINEAR|cv2.WARP_INVERSE_MAP,borderMode=cv2.BORDER_WRAP)
    return cv2.resize(o,(W,H))*2
rg=np.random.default_rng(5);P=dict(x=rg.random(150),y=rg.random(150),z=rg.uniform(.3,1,150)**2,p=rg.uniform(0,6.28,150),v=rg.uniform(.3,1,150))
def motes(t,n=110,seed=0,rise=60,drift=20):
    o=np.zeros((H//2,W//2),np.float32)
    for i in range(n):
        z=P['z'][i];x=(P['x'][i]*W*1.2+drift*t*(1+2*z)*P['v'][i]+18*math.sin(t*1.3+P['p'][i])+seed*311)%(W*1.2)-W*.1;y=(P['y'][i]*H*1.1-rise*t*(.5+2*z)*P['v'][i]+seed*777)%(H*1.1)-H*.05
        r=.7+z*3.2+(8 if i%17==0 else 0);a=(.25+.75*(.5+.5*math.sin(t*3*P['v'][i]+P['p'][i])))*(.10 if i%17==0 else .55);cv2.circle(o,(int(x*8),int(y*8)),int(r*8),a,-1,cv2.LINE_AA,4)
    return cv2.resize(cv2.GaussianBlur(o,(0,0),.8),(W,H))
# ------------------------------------------------------------ heroes: real photos, only relit and graded
CFG=dict(taylor=dict(name='TAYLOR',first='STAFANIE',s=1.34,cx=557,fy=250,role='RETURNS TO BOWL',stat='1.0-0-12-1',side=1,tint=(.62,.05,.06),ty=560),
 nortje=dict(name='NORTJE',first='ANRICH',s=1.22,cx=480,fy=295,role='ON STRIKE',stat='16* (11)',side=-1,tint=(.50,.10,.20),ty=560),
 sammy=dict(name='SAMMY',first='DARREN',s=1.40,cx=735,fy=250,role='IMPACT PLAYER',stat='14* (5)',side=1,tint=(.55,.10,.22),ty=560))
_h={}
def hero(n):
    if n in _h:return _h[n]
    im=cv2.imread(f'../ov/{n}.png',-1).astype(np.float32)/255;h,w=im.shape[:2];rgb=im[...,2::-1].copy();a=im[...,3].copy()
    hsv=cv2.cvtColor(rgb,cv2.COLOR_RGB2HSV)
    if n=='nortje': bad=(hsv[...,1]<.10)&(hsv[...,2]>.85);bad[:1180]=0;bad[:,:760]=0;bad[:,900:]=0;a[cv2.dilate(bad.astype(np.uint8),np.ones((9,9)))>0]=0
    if n=='taylor':
        b=np.zeros((h,w),np.uint8);hd=hsv[...,0]
        for x0,x1 in((272,345),(760,860)): b[740:1230,x0:x1]=1
        bad=(b>0)&(hd>200)&(hd<345)&(hsv[...,1]<.42)&(hsv[...,2]>.45);cc,lb,stt,_=cv2.connectedComponentsWithStats(bad.astype(np.uint8));bad=np.isin(lb,[q for q in range(1,cc) if stt[q,4]>2500]);a[cv2.dilate(bad.astype(np.uint8),np.ones((7,7)))>0]=0
    a=cv2.GaussianBlur(cv2.erode(a,np.ones((3,3))),(0,0),.8)
    pad=260;rgb=cv2.copyMakeBorder(rgb,40,0,pad,pad,cv2.BORDER_CONSTANT);a=cv2.copyMakeBorder(a,40,0,pad,pad,cv2.BORDER_CONSTANT);rgb=rgb*a[...,None]
    d=cv2.distanceTransform((a>.5).astype(np.uint8),cv2.DIST_L2,5)
    # clean the cut-out fringe with colour from just inside the outline
    inn=(d>7).astype(np.float32);num=cv2.GaussianBlur(rgb*inn[...,None],(0,0),5);den=cv2.GaussianBlur(inn,(0,0),5)[...,None]+1e-4;q=np.clip(d/7,0,1)[...,None];fx=num/den;rgb=rgb*q+np.minimum(fx,1)*a[...,None]*(1-q)*.8
    sd=cv2.GaussianBlur(a,(0,0),7);edge={k:np.clip((a-np.roll(sd,-k*9,1))*1.5,0,1)**1.5*(a>.3) for k in(-1,1)}
    _h[n]=(rgb,a,edge);return _h[n]
def heroshot(n,f,L):
    """f: 0..L local frame"""
    c=CFG[n];rgb,a,edge=hero(n);u=f/L;t=f/30;sd=c['side']
    punch=1+.16*math.exp(-f/2.6);s=c['s']*(1.0+.055*u)*punch;cx=W/2+sd*(-26+52*u);cy=c['ty']
    M=np.array([[s,0,cx-s*(c['cx']+260)],[0,s,cy-s*(c['fy']+40)]],np.float32);wp=lambda m:cv2.warpAffine(m,M,(W,H),flags=cv2.INTER_LINEAR)
    C,A,E,E2=wp(rgb),wp(a),wp(edge[-sd]),wp(edge[sd])
    lum=np.clip(f/3,0,1)           # silhouette -> lit on the beat
    lx=W/2+sd*(-420+700*ss(f/(L*.8)));k=np.exp(-(((xx-lx)/620)**2+((yy-520)/820)**2))   # one soft key drifts across, features untouched
    lin=np.clip(C,0,1)**2.2;g=lin.mean(2,keepdims=True);sat=.15+.85*ss((f-2)/6);lin=g+(lin-g)*sat
    lit=lin*((.20+1.0*k)*lum)[...,None]*np.array((1.05,.98,.90));lit=lit+(.35*lin+.10)*(E*(.9+1.1*math.exp(-f/4)))[...,None]*np.array((1.,.66,.26))*3.0+(.3*lin+.04)*E2[...,None]*np.array((.6,.75,1.))*1.1
    # backdrop
    r=np.hypot((xx-W/2-sd*120)/820,(yy-620)/1000);B=np.exp(-(r*1.25)**2)[...,None]*(np.array(c['tint'])**1.6*.15);sm=smoke(t+c['cx']*.01);B=B*(.15+1.5*sm[...,None])
    ang=(xx-(W/2-sd*760))*.50*sd+(yy+200)*.0;beam=0
    for q,(o,wd,op) in enumerate(((-.05,.06,.5),(.14,.035,.32),(.30,.09,.38))):
        th=np.arctan2((xx-(W/2-sd*700))*sd,yy+420);beam=beam+np.exp(-((th-.42-o-.035*math.sin(t*1.1+q))/wd)**2)*op
    B=B+(beam*np.exp(-yy/1500)*(.5+.9*sm))[...,None]*np.array((1,.62,.24))*.15*(1+2.2*math.exp(-f/3))
    # ghost number of the chase behind: huge outlined name repeated
    G=fit(c['name'],'A',1500);off=(f*5.0+c['cx'])%760
    for j,y in enumerate((300,1040)):
        m=warp(G,W/2+(-1)**j*sd*(190-380*u),y,1.0);ol=np.clip(cv2.dilate(m,np.ones((5,5)))-m,0,1);B=B+ol[...,None]*GOLD**2.2*.16*(.35+.9*sm[...,None])
    I=B*(1-A[...,None])+lit*A[...,None]
    # smoke in front of waist, darkness under name
    dk=ss_arr((yy-980)/430);I=I*(1-.965*dk[...,None]);I=I+(sm*ss_arr((yy-900)/600)*.03)[...,None]*np.array(c['tint'])
    # type
    e=eo(f/7);nm=fit(c['name'],'A',980);h=nm.shape[0];yb=1690;y=yb-h/2+(1-e)*240
    m=warp(nm,W/2,y,1+.25*(1-e));shade=np.clip((yy-(yb-h))/h,0,1)[...,None];col=(BONE**2.2)*(1-shade*.25);I=I*(1-m[...,None])+m[...,None]*col
    gl=np.exp(-(((xx+yy*.3)-(-500+2600*((f-5)/24)))/70)**2);I=I+(m*gl)[...,None]*GOLD**2.2*1.6
    q=eo((f-4)/7);fi=text(c['first'],'B',74,ls=20);I=over(I,warp(fi,54-60*(1-q),yb-h-34,1,anchor=(0,1)),GOLD**2.2,q)
    bw=W-108;ln=np.zeros((H,W),np.float32);ln[1716:1722,54:54+int(bw*eo((f-3)/10))]=1;I=over(I,ln,GOLD**2.2)
    q=eo((f-7)/7);I=over(I,warp(text(c['role'],'B',62,ls=4),54,1792,1,anchor=(0,.5)),BONE**2.2,q);I=over(I,warp(text(c['stat'],'B',82,ls=2),W-54,1792,1,anchor=(1,.5)),GOLD**2.2,q)
    I=add(I,motes(t+c['cx'],seed=c['cx']%7)*(1-.75*A),(1,.74,.36),.8)
    return I+.9*math.exp(-f/1.5)*(1 if f<9 else 0)*np.array((1,.60,.20))*((.12+.88*np.exp(-r*r))*(1-.85*A))[...,None]*1.1
def ss_arr(u):u=np.clip(u,0,1);return u*u*(3-2*u)
# ------------------------------------------------------------ boot
def bootshot(f):
    fi=int(cl(round(f),0,90));I=cv2.imread(f'rb/{fi:04d}.png');M=cv2.imread(f'rm/{fi:04d}.png',0)
    I=cv2.resize(I,(W,H),interpolation=cv2.INTER_CUBIC)[...,::-1].astype(np.float32)/255;M=cv2.resize(M,(W,H),interpolation=cv2.INTER_LINEAR).astype(np.float32)/255;I=np.clip(I,0,1)**2.2;t=f/30;g=f-LAND
    sky=1-ss_arr((yy-1165)/60);sm=smoke(t*1.6,1.3);on=ss(f/20);bk=(1-M)*sky
    hz=np.exp(-(((xx-620)/620)**2+((yy-1180)/620)**2));warm=np.array((1,.70,.38))
    hit=math.exp(-max(0,g)/7) if g>=0 else 0;after=ss(g/3) if g>=0 else 0
    c=warm*(1-after)+np.array((1,.035,.045))*after
    I=I+(bk*hz*(.25+1.2*sm))[...,None]*c*on*(.42+.9*hit+.15*after)
    # words sit behind the leg
    if g>=0:
        # dust
        ex=eo(g/46,2.4)
        pf=np.exp(-(((xx-590)/(200+560*ex))**2+((yy-(1370-240*ex))/(60+300*ex))**2))*np.clip(smoke(t*2.2+4,.95,30,-30)*1.5-.22,0,2);I=I+(pf*(1-.72*ex)*.62)[...,None]*np.array((1,.55,.36))*(.45+.55*(1-M)[...,None])
        b=g/18;out=1-ss((f-60)/5)
        if out>0:
            k=1+.9*math.exp(-g/1.7)
            for w_,y,d in(('NO',350,0),('BALL',862,2)):
                k=1+.9*math.exp(-max(0,g-d)/1.7);a=fit(w_,'A',900 if w_=='BALL' else 455);m=warp(a,W/2,350+(y-350)*(1+.0012*g),k*(1+.0012*g))*(g>=d)
                I=I+blur(m,40)[...,None]*RED**2.2*.55*out;I=over(I,m,np.array((1.,.02,.03))*1.0,out*min(1,(g+1)/1.5))
        I=I+(blur(M*0+(yy>1150)*1.0*np.exp(-((xx-520)/520)**2-((yy-1330)/150)**2).astype(np.float32),30)*hit*.55)[...,None]*np.array((1,.35,.25))
    if f>=62:
        u=f-62
        for i,(w_,y,fw,cc,dl) in enumerate((('ONE',240,440,BONE,0),('WHITE LINE',515,980,BONE,3),('CHANGED',755,760,GOLD,9),('EVERYTHING.',995,980,GOLD,12))):
            q=eo((u-dl)/6)
            if q>0:
                a=fit(w_,'A',fw,ls=2);m=warp(a,W/2,y+70*(1-q),1+.0012*u);I=I*(1-blur(m,24)[...,None]*.5*q);I=over(I,m,cc**2.2,q)
    I=add(I,motes(t,seed=3),c*.9,.7*on);
    if 0<=g<3:I=I+np.array((1,.25,.2))*(.55,.22,.08)[int(g)]
    return I
def scratch(f):
    r=np.random.default_rng(int(f));o=np.zeros((H,W),np.float32)
    for _ in range(4):x=r.integers(0,W);o[:,x:x+r.integers(1,3)]=r.uniform(.1,.5)
    return o
def rewind(f):
    g=f-REW;u=g/18;src=90-88*ss(u);I=bootshot_plain(src);a=warp(text('\u25c0\u25c0','B',10),0,0) if 0 else 0
    sh=(np.sin(yy*.011+g*1.7)*40*np.exp(-((yy-(H*(1-(g*.16)%1)))/180)**2)+4*np.sin(yy*.9+g)).astype(np.float32)
    ch=[cv2.remap(I[...,k].astype(np.float32),xx+sh+(k-1)*(9+14*math.sin(u*3.14)),yy,cv2.INTER_LINEAR,borderMode=cv2.BORDER_REFLECT) for k in range(3)];I=np.dstack(ch);I=I*(.82+.18*np.sin(yy*1.57))[...,None]
    gr=I.mean(2,keepdims=True);I=(gr*.75+I*.25)*1.5;I=add(I,scratch(f),(1,1,1),.5)
    for k in(0,1): 
        x=W/2+(-62+124*k);tri=np.zeros((H,W),np.float32);cv2.fillPoly(tri,[np.array([(x+50,820),(x+50,950),(x-58,885)],np.int32)],1,cv2.LINE_AA);I=over(I,tri,BONE**2.2,.95 if (g//4)%2==0 else .35)
    return I*(1-ss((u-.82)/.18)*.9)
def bootshot_plain(src):
    fi=int(cl(round(src),0,90));I=cv2.resize(cv2.imread(f'rb/{fi:04d}.png'),(W,H),interpolation=cv2.INTER_LINEAR)[...,::-1].astype(np.float32)/255;M=cv2.resize(cv2.imread(f'rm/{fi:04d}.png',0),(W,H)).astype(np.float32)/255;I=np.clip(I,0,1)**2.2
    return I+((1-M)*np.exp(-(((xx-620)/620)**2+((yy-1180)/620)**2))*(1-ss_arr((yy-1165)/60))*.35)[...,None]*np.array((1,.75,.5))
def need(f):
    """23 needed off 6; six ball marks"""
    g=f-N23;t=g/30;sm=smoke(t+7,1.2);r=np.hypot((xx-W/2)/760,(yy-850)/900);I=(np.exp(-(r*1.3)**2)*(.05+1.1*sm))[...,None]*np.array((1,.62,.25))**1.3*.11
    k=1+1.1*math.exp(-g/1.8);a=fit('23','A',900);m=warp(a,W/2,760,k*(1+.0022*g));sh=np.clip((yy-300)/900,0,1)[...,None]
    I=I+blur(m,60)[...,None]*GOLD**2.2*.35;I=over(I,m,1,min(1,(g+1)/1.5))*1 if 0 else I*(1-m[...,None])+m[...,None]*((1.15-sh*.75)*GOLD**2.2*1.25)
    gl=np.exp(-(((xx+yy*.3)-(-300+2300*(g/26)))/60)**2);I=I+(m*gl)[...,None]*1.3
    q=eo((g-5)/6);I=over(I,warp(text('NEEDED TO WIN','B',96,ls=13),W/2,1330+40*(1-q)),BONE**2.2,q)
    for i in range(6):
        e=eo((g-9-i*1.6)/5)
        if e>0:
            o=np.zeros((H,W),np.float32);cv2.circle(o,(int((W/2+(i-2.5)*136)*16),1520*16),int(46*16*(.4+.6*e)),1,7,cv2.LINE_AA,4);I=over(I,o,GOLD**2.2,e)
    q=eo((g-18)/5);I=over(I,warp(text('SIX BALLS LEFT','S',64,ls=14),W/2,1655),BONE**2.2,q*.9)
    I=add(I,motes(t,seed=5),(1,.74,.36),.8)
    return I+(.5*math.exp(-g/1.4))*np.array((1,.8,.5))*np.exp(-r*r)[...,None]
def scene(f):
    if f<REW:return bootshot(f)
    if f<N23:return rewind(f)
    if f<HERO[0]:return need(f)
    i=max(k for k in range(3) if f>=HERO[k]);n=('taylor','nortje','sammy')[i];e=(HERO+[END])[i+1];return heroshot(n,f-HERO[i],e-HERO[i])
GR=[np.random.default_rng(i).normal(0,1,(H,W)).astype(np.float32) for i in range(5)];GR=[cv2.GaussianBlur(g,(0,0),.7)*1.6 for g in GR]
vig=1-.42*ss_arr(np.hypot((xx-W/2)/(W*.95),(yy-H/2)/(H*.72))-.28)
def final(f):
    I=scene(f)
    # whip between heroes: directional smear in the last/first 3 frames
    for h in HERO:
        d=f-h
        if -3<=d<2:
            kk=(61,141,261)[2+d-(-1)] if d<0 and 2+d+1<3 else 121 if d==0 else 41;kk=int(kk)|1;I=cv2.blur(I.astype(np.float32),(kk,1))
    # impact shake
    for h,am in((LAND,20),(N23,16),*((x,9) for x in HERO)):
        d=f-h
        if 0<=d<12:
            a=am*math.exp(-d/3.2);M=np.array([[1.02,0,a*math.sin(d*2.3+h)-.01*W],[0,1.02,a*math.cos(d*3.1)-.01*H]],np.float32);I=cv2.warpAffine(I.astype(np.float32),M,(W,H),borderMode=cv2.BORDER_REFLECT)
    I=I.astype(np.float32);hi=np.clip(I-.6,0,3);bl=sum(np.dstack([blur(hi[...,k],s) for k in range(3)])*w for s,w in((10,.22),(46,.16),(140,.10)));I=(I+bl)*vig[...,None]
    I=1-np.exp(-I*1.35);I=np.clip(I*1.28,0,1)**(1/2.2);I=np.clip((I-.035)/.965,0,1);I=I*(1-.35*np.clip(1-I/.30,0,1));I=I+(GR[f%5]*.020*(1.1-I.mean(2)))[...,None]
    if f>=END-3:I=I*(.66,.33,0)[f-END+3]
    return (np.clip(I,0,1)[...,::-1]*255+.5).astype(np.uint8)
if __name__=='__main__':
    os.makedirs('c',exist_ok=True);L=[int(x) for x in sys.argv[2].split(',')] if sys.argv[1]=='list' else range(int(sys.argv[1]),END,int(sys.argv[2]))
    for f in L:cv2.imwrite(f'c/{f:04d}.png',final(f),[cv2.IMWRITE_PNG_COMPRESSION,1])
