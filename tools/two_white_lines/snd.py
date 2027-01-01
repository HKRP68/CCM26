"""Sound for the sample: drums, strings, crowd. No voice of any kind."""
import sys,os;B0='/tmp/claude-0/s/562299575276/scratchpad/';sys.path.insert(0,B0+'film')
src=open(B0+'film/sfx.py').read().split('# ---- crowd bed')[0];exec(src)
import mido,subprocess
D=9.0;N=int(SR*D);FP=30;o={k:np.zeros((N+SR*6,2)) for k in('mus','fx','crowd')}
def P(b,x,f,g=1,pan=0):
    i=int(f/FP*SR);x=np.atleast_1d(x)
    if i<0:x=x[-i:];i=0
    if x.ndim==1:x=np.stack([x*(1-max(0,pan)),x*(1+min(0,pan))],1)
    x=x[:len(o[b])-i];o[b][i:i+len(x)]+=x*g
ev=[];PR=dict(cel=42,bass=43,trem=44,vio=48,brass=61,tbn=57,horn=60,choir=52,timp=47,taiko=116);CH={k:(i if i<9 else i+1) for i,k in enumerate(PR)}
for k,p in PR.items(): ev+=[(0,mido.Message('program_change',channel=CH[k],program=p)),(0,mido.Message('control_change',channel=CH[k],control=91,value=70))]
def n(i,p,f,d,v): t=f/FP;ev.append((t,mido.Message('note_on',channel=CH[i],note=p,velocity=int(min(127,v)))));ev.append((t+d,mido.Message('note_off',channel=CH[i],note=p,velocity=0)))
def sw(i,f0,f1,a,b,K=16):
    for k in range(K+1): ev.append(((f0+(f1-f0)*k/K)/FP,mido.Message('control_change',channel=CH[i],control=11,value=int(a+(b-a)*k/K))))
def dr(f,v):
    for q in(33,36,40): n('taiko',q,f,.7,v)
    n('timp',38,f,1,v)
# 0 tension to the step
sw('trem',0,35,15,127);n('trem',74,0,1.15,95);n('trem',75,0,1.15,80);n('trem',81,10,.82,70)
# braam
for p in(26,38,45): n('tbn',p,36,1.5,127);n('brass',p,36,1.5,120)
for p in(39,): n('brass',p,36,1.5,100)
n('bass',26,36,1.7,120);dr(36,127)
dr(54,105);dr(62,115);dr(74,125)
for p in(50,57,62): n('horn',p,74,.5,110)
# 23
dr(108,127)
for p in(38,50,57,62): n('brass',p,108,.8,122);n('tbn',p-12 if p>40 else p,108,.8,122)
# ostinato 16ths, 4.5 f each
ch=[(50,3),(46,4),(53,4)]
k=0;f=108
while f<269:
    c=ch[0] if f<180 else ch[1] if f<216 else ch[2] if f<243 else (48,4);pat=[0,0,12,0,7,0,12,c[1]];v=70+45*(f-108)/160
    n('cel',c[0]-12+pat[k%8],f,.13,v+(18 if k%4==0 else 0));n('vio',c[0]+12+pat[k%8],f,.11,v*.75+(12 if k%4==0 else 0))
    if k%8 in(0,3,6): n('taiko',38 if k%8 else 34,f,.3,v+12)
    f+=4.5;k+=1
for f,c,v in((144,(50,57,62),120),(180,(46,53,58,62),122),(216,(53,57,60,65),127),(243,(48,55,60,64),118)):
    dr(f,min(127,v))
    for p in c: n('brass',p,f,.9,v);n('horn',p+12 if p<56 else p,f,1.0,v*.85)
    n('bass',c[0]-12,f,1.1,115)
for i in range(6): n('timp',38,252+i*3,.15,60+12*i)
mf=mido.MidiFile(ticks_per_beat=480);tr=mido.MidiTrack();mf.tracks.append(tr);ev.sort(key=lambda e:(e[0],e[1].type!='note_off'));last=0
for s_,m in ev: tk=round(s_*960);tr.append(m.copy(time=max(0,tk-last)));last=max(tk,last)
mf.save(B0+'s2/s.mid');subprocess.run(['fluidsynth','-ni','-g','0.5','-r','48000','-o','synth.reverb.active=1','-o','synth.reverb.room-size=0.75','-o','synth.reverb.level=0.55','-F',B0+'s2/mus.wav','/usr/share/sounds/sf2/FluidR3_GM.sf2',B0+'s2/s.mid'],check=True,capture_output=True)
m=rd(B0+'s2/mus.wav')[:N+SR*6];o['mus'][:len(m)]+=m/np.abs(m).max()
# fx
P('fx',heart(),4,.55);P('fx',heart(),20,.75)
P('fx',whoosh(.55),23,.45,-.3);P('fx',boom(2.4,40),36,1.15);P('fx',thud(),36,1.1)
t=tt(.5);P('fx',B(900,5200,R.normal(0,1,len(t)))*np.exp(-t*15),36,.5)                 # boot into dirt
t=tt(1.3);gr=np.zeros(len(t))
for i in(R.uniform(.03,1.1,90)*SR).astype(int): gr[i:i+240]+=R.uniform(.1,1)*np.exp(-np.arange(min(240,len(gr)-i))/40)*R.normal(0,1,min(240,len(gr)-i))
P('fx',HP(1500,gr)*np.exp(-t*2.5),37,.22)                                            # falling grit
for f in(62,74): P('fx',boom(.9,52),f,.45)
# tape rewind: the last 1.3 s reversed and sped up, plus whirr
pre=(o['mus']+o['fx'])[int(1.2*SR):int(3*SR)][::-1][::3];P('fx',np.stack([HP(300,pre[:,i]) for i in(0,1)],1),90,.55)
t=tt(.6);fr=700+2600*(t/.6)**1.5;ph=np.cumsum(fr)/SR;P('fx',(np.sin(2*np.pi*ph)*.3+B(1200,6000,R.normal(0,1,len(t)))*.5)*np.sin(np.pi*t/.6)**.6*(.7+.3*np.sign(np.sin(2*np.pi*31*t))),90,.30)
P('fx',boom(1.8,44),108,1.0)
for i in range(6): t=tt(.06);P('fx',np.sin(2*np.pi*(900+90*i)*t)*np.exp(-t*70),117+i*1.6,.16,(i-2.5)*.25)
for f,pn in((144,-.5),(180,.5),(216,0)): P('fx',whoosh(.35),f-8,.5,pn);P('fx',boom(1.4,48),f,.8)
# crowd: gasp at the no ball, roar for the heroes
a=amb(D+1);x=np.arange(len(a))/SR*30;P('crowd',a*np.interp(x,[0,34,37,60,90,104,108,144,216,262,270],[.10,.02,.7,.45,.3,.02,.5,.55,.95,1.1,1.1])[:,None],0,.34)
P('crowd',cheer(1.9,.08,1.0),37,.30);P('crowd',cheer(2.4,.35,.8),212,.42)
mix=o['mus']*1.0+o['fx']*.62+o['crowd']*.8
d=np.ones(len(mix));
for f in(35,107): i=int(f/30*SR);d[i-int(.09*SR):i+int(.030*SR)]*=.12     # a breath before the two big hits
d=np.convolve(d,np.ones(480)/480,'same');mix=(mix*d[:,None])[:N+int(.0*SR)];mix[-int(.05*SR):]*=np.linspace(1,0,int(.05*SR))[:,None]
mix=np.tanh(mix*.62)/np.tanh(.62);mix/=np.abs(mix).max()/.95
w=wave.open(B0+'s2/mix.wav','wb');w.setnchannels(2);w.setsampwidth(2);w.setframerate(SR);w.writeframes((mix*32767).astype('<i2').tobytes());w.close()
for k in range(0,18): s_=mix[int(k*.5*SR):int((k+1)*.5*SR)];print(k*.5,round(20*np.log10(np.sqrt((s_**2).mean())+1e-9),1),end=' | ')
