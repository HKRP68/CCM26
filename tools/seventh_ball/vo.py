import sys;sys.path.insert(0,__import__('os').path.dirname(__import__('os').path.abspath(__file__)))
from tts import say,save,S
import numpy as np
L={'whisper':("Nobody has successfully chased a total of two hundred and ten, or more, on this surface, in tournament history.",'bm_george',1.08),
'b1':("Mis-cued! Long on... and they come back for two.",'bm_george',1.12),'b2':("Quick single! Sammy, takes strike.",'bm_george',1.1),
'b3':("Reverse sweep! Oh, that is enormous! Six!",'bm_george',1.08),'b4':("Smashed! Four more!",'bm_george',1.08),
'nb':("She's over the line! No ball!",'bm_george',1.08),'b5':("Free hit. Down the track... gone! Gone! Six!",'bm_george',1.1),
'final':("Darren Sammy! You absolute legend! Jaipur have done the impossible!",'bm_george',.98),
'e1':("One white line gave Jaipur another delivery.",'bm_george',.95),'e2':("Another white line, gave them victory.",'bm_george',.92)}
for k,(t,v,s) in L.items():
    a=say(t,v,s);i=np.flatnonzero(abs(a)>.01);a=a[max(0,i[0]-600):i[-1]+2400];save(a/abs(a).max()*.9,f'{S}vo/{k}.wav');print(k,round(len(a)/24000,2))
