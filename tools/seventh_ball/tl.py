"""Master timeline, global frames at 24 fps."""
FPS=24
SHOTS=[('aerial',120),('CARDS',77),('grip',22),('gloves',21),('b1a',45),('b1b',39),('b2a',30),('b2b',42),('b3a',72),('b3b',48),('b4a',38),('b4b',24),('b4c',22),('nba',52),('nbb',38),('b5a',72),('b5b',48),('b5c',30),('t_crowd',36),('t_dug',30),('EYES',30),('t_run',42),('t_rel',24),('t_hit',36),('t_ball',30),('t_rope',18),('t_erupt',42),('c_arms',57),('c_mob',30),('CREST',95),('END',195)]
ST={};t=0
for n,d in SHOTS: ST[n]=t;t+=d
TOTAL=t
E={'hit1':ST['b1a']+35,'hit2':ST['b2a']+11,'hit3':ST['b3a']+28,'hit4':ST['b4a']+13,'rope4':ST['b4b']+17,'land':ST['nba']+24,'hit5':ST['b5a']+33,'six5':ST['b5b']+44,'rel':ST['t_rel']+18,'hit6':ST['t_hit']+30,'rope':ST['t_rope']+16,'bat':ST['c_arms']+17}
if __name__=='__main__': print(TOTAL,TOTAL/24,ST,E)
