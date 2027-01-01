import sys;sys.path.insert(0,__import__('os').path.dirname(__import__('os').path.abspath(__file__)))
import mido,subprocess,numpy as np
from tl import *
S=__import__('os').environ['SEVENTH_BALL_WORK']+'/au/';TPB=480
ev=[]  # (sec, msg)
PR=dict(vio=48,trem=44,cel=42,bass=43,brass=61,horn=60,choir=52,timp=47,taiko=116,piano=0,tpt=56,harp=46,bells=14,vsec=49);CH={k:(i if i<9 else i+1) for i,k in enumerate(PR)}
for k,p in PR.items(): ev.append((0,mido.Message('program_change',channel=CH[k],program=p)))
for k in PR: ev.append((0,mido.Message('control_change',channel=CH[k],control=91,value=90)))
def n(i,p,t,d,v):
    ev.append((t,mido.Message('note_on',channel=CH[i],note=p,velocity=int(min(127,v)))));ev.append((t+d,mido.Message('note_off',channel=CH[i],note=p,velocity=0)))
def sw(i,t0,t1,a,b,N=16):
    for k in range(N+1): ev.append((t0+(t1-t0)*k/N,mido.Message('control_change',channel=CH[i],control=11,value=int(a+(b-a)*k/N))))
F=lambda f:f/24
def drum(t,v): n('taiko',38,t,.6,v);n('timp',38,t,.8,v*.9)
# 1 opening
sw('bass',0,F(120),40,110);sw('trem',0,F(197),10,95);sw('choir',F(50),F(197),10,80)
n('bass',26,0,F(197),80);n('bass',38,0,F(197),60);n('trem',81,F(20),F(177),60);n('trem',76,F(70),F(127),55);n('choir',50,F(60),F(130),60);n('choir',57,F(70),F(125),55)
for a,v in((8,70),(20,78),(32,86),(44,96),(62,105)): drum(F(a),v)
for a in(120,142,164): drum(F(a),118);n('brass',38,F(a),.7,105);n('brass',45,F(a),.7,95)
for k in range(8): n('timp',38,F(197)+k*F(43)/8,.2,40+9*k)
# 2 ostinato: 120 bpm, 16ths
def osti(t0,t1,chords,base=0,v0=70,v1=110,brass=True):
    t=t0;i=0
    while t<t1-.02:
        u=(t-t0)/(t1-t0);c=chords[int((t-t0)//2)%len(chords)];pat=[0,7,12,7,c[1],7,12,15 if c[1]==3 else 16];p=c[0]+pat[i%8]+base;v=v0+(v1-v0)*u
        n('cel',p,t,.13,v+(14 if i%4==0 else 0));n('vio',p+12,t,.12,v*.85+(10 if i%4==0 else 0))
        if i%8==0: n('bass',c[0]-12+base,t,.95,v);
        if i%16==0 and brass:
            for q in(0,7,12): n('brass',c[0]+q+base,t,1.7,v*.8);n('horn',c[0]+12+c[1]+base,t,1.8,v*.7)
        if i%8 in(0,3,6): n('taiko',38 if i%8 else 36,t,.3,v+(12 if i%8==0 else -10))
        t+=.125;i+=1
Dm=(50,3);Bb=(46,4);Fj=(53,4);C=(48,4);Gm=(55,3);A=(57,4)
sw('brass',F(240),F(396),60,100)
osti(F(240),F(600),[Dm,Bb,Fj,C,Dm,Bb,Gm,A],0,58,108)
for k in('hit3','hit4'): drum(F(E[k]),127);n('brass',50,F(E[k]),1.4,120);n('brass',57,F(E[k]),1.4,115);n('brass',62,F(E[k]),1.4,115)
# 3 no ball: stop, braam, uneasy trem
t=F(E['land']);drum(t,127)
for p in(25,37,38,44): n('brass',min(127,p+0),t,2.2,125);n('bass',p,t,2.4,120)
n('trem',74,t,F(690)-t,70);n('trem',75,t+.5,F(690)-t-.5,64)
for k in range(14): n('timp',38,F(650)+k*F(40)/14,.15,35+6*k)
osti(F(690),F(840),[(52,3),(48,4),(55,4)],0,92,122)
t=F(E['hit5']);drum(t,127);[n('choir',p,t,F(840)-t,105) for p in(64,67,71,76)]
# 4 silence
sw('trem',F(845),F(1030),8,46);n('trem',93,F(845),F(E['hit6']-845),42);n('piano',50,F(906),2.5,45);n('piano',57,F(936),2.5,42);n('piano',53,F(978),2.5,48)
n('piano',62,F(1040),3,38);n('piano',69,F(1055),3,42);n('piano',74,F(1070),3,48)
# 5 triumph
t0=F(E['rope']);sw('brass',t0-.01,t0,118,118,1);sw('choir',t0-.01,t0,120,120,1);sw('trem',t0-.01,t0,100,100,1)
prog=[(50,4),(57,4),(47,3),(55,4),(50,4)];beat=.5;end=F(ST['END'])
for k,c in enumerate(prog):
    t=t0+k*2;
    if t>=end: break
    d=min(2,end-t)
    for q in(0,7,12,12+c[1],19): n('brass',c[0]+q-12,t,d*.97,112);n('vsec',c[0]+q+12,t,d,98);n('choir',c[0]+q+12-(12 if q>12 else 0),t,d,108)
    n('bass',c[0]-24 if c[0]>52 else c[0]-12,t,d,118);n('bells',c[0]+36,t,1.5,70)
    for b,v in((0,127),(.75,84),(1,104),(1.5,92),(1.75,100)):
        if t+b<end: drum(t+b,v)
    for j in range(16):
        if t+j*.125<end: n('vio',c[0]+24+[0,c[1],7,12,7,c[1],0,7][j%8],t+j*.125,.12,78)
mel=[(0,74,1),(1,78,.5),(1.5,81,1.5),(3,79,.5),(3.5,78,.5),(4,76,1.5),(5.5,74,.5),(6,76,.5),(6.5,78,1.4),(8,74,2)]
for b,p,d in mel:
    if t0+b<end: n('tpt',p,t0+b,d*.95,112);n('horn',p-12,t0+b,d*.95,116)
# 6 coda
t=F(ST['END'])
for i,(b,ps) in enumerate(((.25,(50,62,69,78)),(1.25,(81,)),(2.0,(47,59,66,78)),(3.0,(74,)),(3.5,(43,62,67,74)),(4.5,(79,)))):
    for p in ps:n('piano',p,t+b,2.4,62)
sw('vsec',t,t+5,40,90)
for p in(50,57,62,66): n('vsec',p,t+.2,6.6,54)
n('choir',74,t+3,4,50);tt=F(ST['END']+152);drum(tt,120)
for p in(38,50,57,62,66,74): n('brass',p,tt,1.6,96);n('vsec',p+12,tt,1.9,96)
n('bells',86,tt,2,90)
mf=mido.MidiFile(ticks_per_beat=TPB);tr=mido.MidiTrack();mf.tracks.append(tr);ev.sort(key=lambda e:(e[0],e[1].type!='note_off'));last=0
for s,m in ev: tk=round(s*TPB*2);tr.append(m.copy(time=max(0,tk-last)));last=max(tk,last)
mf.save(S+'s.mid');subprocess.run(['fluidsynth','-ni','-g','0.55','-r','48000','-o','synth.reverb.active=1','-o','synth.reverb.room-size=0.8','-o','synth.reverb.level=0.7','-F',S+'score.wav','/usr/share/sounds/sf2/FluidR3_GM.sf2',S+'s.mid'],check=True,capture_output=True)
print('score ok',mf.length)
