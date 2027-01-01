import sys;sys.path.insert(0,__import__('os').path.dirname(__import__('os').path.abspath(__file__)))
import numpy as np,wave
from scipy.signal import butter,sosfilt,lfilter,resample_poly,fftconvolve
from tl import *
S=__import__('os').environ['SEVENTH_BALL_WORK']+'/';SR=48000;N=int(SR*(TOTAL/24+.0));R=np.random.default_rng(5)
def rd(p):
    w=wave.open(p);a=np.frombuffer(w.readframes(w.getnframes()),'<i2').astype(float)/32768;c=w.getnchannels();a=a.reshape(-1,c);sr=w.getframerate()
    if sr!=SR:a=resample_poly(a,SR//sr if SR%sr==0 else 160,1 if SR%sr==0 else 147,axis=0)
    return a
B=lambda lo,hi,x,o=2:sosfilt(butter(o,[lo,hi],'band',fs=SR,output='sos'),x);LP=lambda f,x:sosfilt(butter(2,f,fs=SR,output='sos'),x);HP=lambda f,x:sosfilt(butter(2,f,'high',fs=SR,output='sos'),x)
bus={k:np.zeros((N+SR*8,2)) for k in('fx','crowd','vo','music')}
def put(b,x,f,g=1,pan=0):
    i=int(f/24*SR);x=np.atleast_1d(x)
    if i<0:x=x[-i:];i=0
    if x.ndim==1:x=np.stack([x*(1-max(0,pan)),x*(1+min(0,pan))],1)
    x=x[:len(bus[b])-i];bus[b][i:i+len(x)]+=x*g
tt=lambda d:np.arange(int(d*SR))/SR
def voices(d,n,f0=(140,420),rise=.5,vow=((750,1250,2700),(650,1050,2500),(500,900,2400))):
    """roar built from many glottal voices through vowel formants"""
    t=tt(d);out=np.zeros((len(t),2))
    for k,fm in enumerate(vow):
        for side in(0,1):
            s=np.zeros(len(t))
            for _ in range(n//6):
                f=R.uniform(*f0);on=R.uniform(0,rise);ln=R.uniform(.6,2.4);g=1+.25*np.exp(-((t-on)/.25)**2)*R.uniform(-1,1)+.02*np.sin(2*np.pi*R.uniform(4,7)*t+R.uniform(0,6));ph=np.cumsum(f*g)/SR
                e=np.clip((t-on)/.09,0,1)*np.exp(-np.clip(t-on-ln,0,None)/.5)
                if d>4:  # re-trigger
                    o2=on+ln+R.uniform(.1,.8);e=np.maximum(e,np.clip((t-o2)/.12,0,1)*np.exp(-np.clip(t-o2-ln,0,None)/.7)*.8)
                s+=(2*(ph%1)-1)*e*R.uniform(.4,1)
            s+=R.normal(0,1.6*np.sqrt(n/6),len(t))*np.clip(t/rise,0,1)
            out[:,side]+=sum(B(f*.88,f*1.12,s)*a for f,a in zip(fm,(1,.7,.35)))
    return out/np.abs(out).max()
def cheer(d,att=.15,tail=1.5,n=180): 
    x=voices(d,n,rise=max(att,.3));t=tt(d);e=np.clip(t/att,0,1)*np.clip((d-t)/tail,0,1);w=R.normal(0,1,(len(t),2));w=np.stack([B(900,5000,w[:,i]) for i in(0,1)],1)*.12
    return (x+w)*e[:,None]
def amb(d):
    t=tt(d);o=[]
    for i in(0,1):
        x=R.normal(0,1,len(t));m=1+.35*LP(1.2,R.normal(0,1,len(t)))*60;o.append((B(250,900,x)+.5*B(900,2400,x))*np.clip(m,.4,1.8))
    o=np.stack(o,1);return o/np.abs(o).max()
def heart(g=1): 
    t=tt(.5);a=np.sin(2*np.pi*(46+34*np.exp(-t*30))*t)*np.exp(-t*13);b=np.zeros(len(t));k=int(.17*SR);b[k:]=a[:-k]*.7;return np.tanh((a+b)*2.2)*g
def crack(g=1):
    t=tt(.35);x=R.normal(0,1,len(t))*np.exp(-t*260)*1.2
    for f,a,d in((420,.6,38),(980,.9,55),(1740,.7,80),(2900,.4,120)): x+=a*np.sin(2*np.pi*f*t)*np.exp(-t*d)
    return np.tanh(x*1.6)*g
def boom(d=2.2,f=42): t=tt(d);return np.tanh(2.4*np.sin(2*np.pi*(f*t+14*(1-np.exp(-t*9))/9*2))*np.exp(-t*2.3)+.5*LP(300,R.normal(0,1,len(t)))*np.exp(-t*9))
def whoosh(d=.5,up=True,f=(300,4200)):
    t=tt(d);x=R.normal(0,1,len(t));o=np.zeros(len(t));K=12
    for k in range(K):
        c=f[0]*(f[1]/f[0])**(k/(K-1));u=t/d if up else 1-t/d;o+=B(c*.8,c*1.25,x)*np.exp(-((u-(k+.5)/K)/.14)**2)
    o*=np.sin(np.pi*np.clip(t/d,0,1))**.7;return o/np.abs(o).max()
def riser(d): t=tt(d);x=HP(900,R.normal(0,1,len(t)))*(t/d)**3;return x/np.abs(x).max()
def clunk(): 
    t=tt(1.4);x=.8*boom(1.4,55)
    for f in(310,517,823,1390,2210): x+=.16*np.sin(2*np.pi*f*t)*np.exp(-t*(5+f/260))
    h=np.sign(np.sin(2*np.pi*100*t))*np.clip(t/.3,0,1)*np.exp(-t*2.2)*.03;return x+LP(3000,h)
def buzzer(): t=tt(.75);x=sum(np.sign(np.sin(2*np.pi*f*t)) for f in(233,247,466));return LP(2400,x)*np.minimum(1,t/.01)*np.clip((.75-t)/.1,0,1)*.3
def thud(): t=tt(.3);return (np.sin(2*np.pi*(70+40*np.exp(-t*50))*t)+.4*LP(900,R.normal(0,1,len(t))))*np.exp(-t*26)
def steps(f0,f1,n,g):
    for k in range(n): put('fx',thud(),f0+(f1-f0)*k/n,g,(-.3 if k%2 else .3))
G=lambda n:ST[n]
# ---- crowd bed
a=amb(TOTAL/24+1);f=np.arange(len(a))/SR*24;env=np.interp(f,[0,30,110,240,600,612,690,838,846,1040,E['rope']-1,E['rope']+2,1300,1330,1500],[.05,.16,.28,.34,.5,.22,.36,.55,.035,.025,.02,.55,.45,.05,0]);put('crowd',a*env[:,None],0,.8)
# ---- opening
for i,k in enumerate((8,20,32,44)): put('fx',clunk(),k,.75,(-.6,.6,.4,-.4)[i])
put('fx',clunk(),62,.55);put('fx',boom(),62,.6);put('fx',riser(1.2),62-29,.10)
for k in range(5): put('fx',heart(),2+k*23,.75)
for k in(120,142,164): put('fx',whoosh(.35),k-6,.35);put('fx',boom(1.3),k,.6)
t=tt(.5);put('fx',HP(2500,R.normal(0,1,len(t)))*np.interp(t,[0,.1,.25,.5],[0,.5,.2,0]),200,.05)
for k in(221,227,234): put('fx',B(400,2600,R.normal(0,1,int(.14*SR)))*np.hanning(int(.14*SR)),k,.25)
# ---- balls
steps(G('b1a'),G('b1a')+22,5,.3)
for k,g in(('hit1',.55),('hit2',.7),('hit3',1),('hit4',1.05),('hit5',1.15),('hit6',1.25)): put('fx',crack(),E[k],g*.85)
put('crowd',cheer(2.6,.3,1.4,90),E['hit1']+3,.35);steps(G('b1b'),G('b1b')+39,9,.35)
put('crowd',cheer(2.0,.25,1,90),E['hit2']+5,.32);steps(G('b2b'),G('b2b')+20,5,.3);put('fx',whoosh(.7,False,(200,2500)),G('b2b')+19,.28)
put('fx',whoosh(.5),E['hit3']-9,.3);put('fx',boom(),E['hit3'],.75);put('fx',whoosh(1.4,True,(250,2600)),G('b3b')+2,.3);put('crowd',cheer(5.0,.5,1.8,260),E['hit3']+8,.95)
put('fx',boom(),E['hit4'],.8);put('fx',whoosh(.8,True,(200,1800)),G('b4b'),.3);put('fx',thud(),E['rope4'],.8);put('crowd',cheer(3.0,.25,.5,260),E['hit4']+8,.95)
# ---- no ball
steps(G('nba'),G('nba')+18,3,.35);put('fx',boom(2.8,34),E['land'],1);put('fx',buzzer(),E['land']+5,.38);put('fx',buzzer(),E['land']+27,.34);put('crowd',cheer(3.2,.2,1.2,240),E['land']+16,.8)
put('fx',riser(1.5),690-36,.14)
put('fx',whoosh(.6),E['hit5']-10,.3);put('fx',boom(),E['hit5'],.95);put('fx',whoosh(2.4,True,(200,3000)),G('b5b')-4,.35);put('crowd',cheer(5.4,.45,.35,300),E['hit5']+6,1.05)
# ---- silence
k=852;gap=23
while k<E['hit6']-4: put('fx',heart(),k,1.0);k+=gap;gap=max(15,gap-1.1)
put('fx',whoosh(.9,True,(150,900)),G('t_run')+2,.06);put('fx',whoosh(.9,True,(200,1500)),E['rel']-12,.22);put('fx',riser(1.0),E['hit6']-24,.05);put('fx',boom(2.6,38),E['hit6'],.8)
n=int((E['rope']-E['hit6']-3)/24*SR);t=np.arange(n)/SR;put('fx',B(300,2200,R.normal(0,1,n))*np.interp(t,[0,.4,t[-1]],[0,.25,1]),E['hit6']+3,.06);put('fx',heart(),E['hit6']+20,.9);put('fx',heart(),E['hit6']+38,.95)
# ---- eruption
put('fx',thud(),E['rope'],.9);put('fx',boom(3,36),E['rope']+2,1.15)
put('crowd',cheer(7.5,.18,3.2,420),E['rope']+2,1.3);put('crowd',cheer(5,.6,3,260),E['rope']+95,.8)
for i in range(13):
    k=1088+i*9+R.uniform(-3,3);t=tt(1.1);p=LP(1800,R.normal(0,1,len(t)))*np.exp(-t*7)*2;c=HP(3000,R.normal(0,1,len(t)))*(R.random(len(t))>.985)*np.exp(-t*3);put('fx',p+c*.6,k,.34 if i<6 else .2,R.uniform(-.8,.8))
put('fx',crack(),E['bat'],.28);put('fx',thud(),E['bat'],.5)
put('fx',whoosh(.8),G('CREST')-14,.35);put('fx',boom(2.4),G('CREST')+4,.8);put('fx',boom(2.6,40),ST['END']+152,.9)
# ---- commentary
def vo(k): return rd(S+f'vo/{k}.wav')[:,0]
def whisperize(x,mix=.5):
    w=1024;h=256;W=np.hanning(w);out=np.zeros(len(x)+w);nz=R.normal(0,1,len(x)+w)
    for i in range(0,len(x)-w,h):
        X=np.fft.rfft(x[i:i+w]*W);m=np.abs(X);c=np.fft.irfft(np.log(m+1e-6));c[40:-40]=0;en=np.exp(np.fft.rfft(c).real);Z=np.fft.rfft(nz[i:i+w]*W);out[i:i+w]+=np.fft.irfft(Z/(np.abs(Z)+1e-9)*en*np.clip(np.sqrt((m**2).sum()),0,None)/np.sqrt((en**2).sum()+1e-9))*W
    out=HP(500,out[:len(x)]);out/=np.abs(out).max();return mix*out*.9+(1-mix)*x
def radio(x,drive=1.6): x=HP(140,x);x=x+.5*B(2200,5200,x);x=np.tanh(x*drive);return x/np.abs(x).max()
ir=np.concatenate([[1],R.normal(0,1,int(1.1*SR))*np.exp(-np.arange(int(1.1*SR))/SR*5.5)*.018])
VO=[('whisper',16,.85),('b1',E['hit1']+3,.78),('b2',E['hit2']+6,.78),('b3',E['hit3']-2,.9),('b4',E['hit4']+5,.95),('nb',E['land']+10,.9),('b5',G('b5a')+12,.95),('final',E['rope']+1,1.15),('e1',ST['END']+6,.85),('e2',ST['END']+95,.85)]
duck=np.zeros(N+SR*8);VT={}
for k,f,g in VO:
    x=vo(k)
    if k=='whisper':x=whisperize(x);x=HP(200,x)
    elif k[0]=='e':x=HP(90,x)
    else:x=radio(x,2.6 if k in('final','b3','b5','b4') else 1.8)
    VT[k]=(round(f),round(f+len(x)/SR*24));i=int(f/24*SR);duck[i:i+len(x)]=1;x=fftconvolve(x,ir)[:len(x)+SR//2];put('vo',x/np.abs(x).max(),f,g*.72)
print(VT)
m=rd(S+'au/score.wav');bus['music'][:min(len(m),len(bus['music']))]+=m[:len(bus['music'])];bus['music']/=np.abs(bus['music']).max()
k=int(.12*SR);duck=np.convolve(duck,np.ones(k)/k,'same')
rms=lambda x:round(20*np.log10(np.sqrt((x**2).mean())+1e-9),1)
mix=bus['music']*1.0*(1-.42*duck)[:,None]+bus['crowd']*.42*(1-.45*duck)[:,None]+bus['fx']*.46+bus['vo']
mix=mix[:N];fo=np.ones(N);fo[-SR//2:]=np.linspace(1,0,SR//2);mix*=fo[:,None]
for s in range(0,60,5): print(s,*(f'{k}:{rms(b[s*SR:(s+5)*SR])}' for k,b in bus.items()))
mix=np.tanh(mix*1.25)/np.tanh(1.25);mix/=np.abs(mix).max()/.97
w=wave.open(S+'au/mix.wav','wb');w.setnchannels(2);w.setsampwidth(2);w.setframerate(SR);w.writeframes((mix*32767).astype('<i2').tobytes());w.close();print('mix',N/SR,rms(mix))
