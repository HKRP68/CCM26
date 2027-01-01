"""Front/back jersey art, planar-projected on the rest pose. x -.55...55 -> 0..W, z .75..-.25 -> 0..H"""
from PIL import Image,ImageDraw,ImageFont,ImageFilter
import os
R=os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)),'..','..','assets'))+'/';F=R+'fonts/';W=H=2200
OUT=os.path.dirname(os.path.abspath(__file__))
X=lambda x:(x+.55)/1.1*W
Z=lambda z:(.75-z)/1.0*H*1.0
def text(im,t,font,cx,cz,w,col,stroke=None,rot=0):
    s=300;f=ImageFont.truetype(F+font,s);b=f.getbbox(t,stroke_width=14 if stroke else 0)
    l=Image.new('RGBA',(b[2]-b[0]+20,b[3]-b[1]+20));ImageDraw.Draw(l).text((10-b[0],10-b[1]),t,font=f,fill=col,stroke_width=14 if stroke else 0,stroke_fill=stroke)
    k=w/1.1*W/l.width;l=l.resize((int(l.width*k),int(l.height*k*1.1)),Image.LANCZOS)
    im.paste(l,(int(X(cx)-l.width/2),int(Z(cz)-l.height/2)),l)
def logo(im,p,cx,cz,w):
    l=Image.open(R+'cmu_s7/'+p).convert('RGBA');l=l.crop(l.getbbox());k=w/1.1*W/l.width;l=l.resize((int(l.width*k),int(l.height*k*1.1)),Image.LANCZOS)
    im.paste(l,(int(X(cx)-l.width/2),int(Z(cz)-l.height/2)),l)
def poly(d,pts,c,mirror=True):
    d.polygon([(X(x),Z(z)) for x,z in pts],fill=c)
    if mirror:d.polygon([(X(-x),Z(z)) for x,z in pts],fill=c)
# the viewer sees +x on the right of the front image (wearer's left)
def lrj(back,name):
    M='#6d1230';P='#e0607f';L='#f0c3c8';C='#f6e3d4'
    im=Image.new('RGB',(W,H),L);d=ImageDraw.Draw(im)
    if not back:
        for k in range(7):   # palace arches, tone on tone
            for j in range(4):
                cx=-.18+.06*k;cz=.05+.11*j
                d.arc([X(cx-.028),Z(cz+.05),X(cx+.028),Z(cz-.03)],180,360,fill='#e6b0b8',width=5)
    poly(d,[(.12,.75),(.55,.75),(.55,-.25),(.19,-.25),(.155,.05),(.15,.25),(.175,.40),(.13,.52)],M)
    poly(d,[(.145,.56),(.19,.55),(.20,.45),(.168,.34),(.15,.24),(.158,.10),(.145,.10),(.135,.25),(.15,.38),(.165,.44)],P)
    poly(d,[(.20,.52),(.30,.47),(.24,.455),(.29,.41),(.21,.43)],P)
    poly(d,[(.148,.02),(.16,.02),(.18,-.25),(.165,-.25)],C)
    poly(d,[(.10,.75),(.14,.75),(.145,.54),(.12,.53)],M)
    if back: text(im,name,'Anton-Regular.ttf',0,.43,.22,M); logo(im,'teams/lrj.webp',0,.25,.15)
    else:
        logo(im,'teams/lrj.webp',.082,.385,.085);logo(im,'logo.webp',-.085,.39,.08)
        text(im,"lekme\u2019",'KeepCalm-Medium.ttf',0,.27,.25,M)
    return im
def vim(back,name):
    Rr='#c4101f';C='#ead9b4';N='#182a55'
    im=Image.new('RGB',(W,H),Rr);d=ImageDraw.Draw(im)
    for k in range(26):
        z=.7-.04*k;d.line([(X(-.2),Z(z)),(X(-.07),Z(z+.03)),(X(.03),Z(z-.01)),(X(.2),Z(z+.04))],fill='#aa0c1a',width=16)
    poly(d,[(.15,.50),(.55,.40),(.55,-.25),(.20,-.25),(.15,0),(.14,.25)],C)
    poly(d,[(.16,.08),(.30,.08),(.30,-.25),(.19,-.25),(.15,-.05)],N)
    poly(d,[(.09,.55),(.19,.50),(.17,.475),(.10,.51)],N)
    poly(d,[(.20,.75),(.55,.60),(.55,.42),(.2,.56)],Rr)
    if back: text(im,name,'Anton-Regular.ttf',0,.43,.22,C); logo(im,'teams/vim.webp',0,.25,.15)
    else:
        logo(im,'teams/vim.webp',.082,.385,.09)
        text(im,'VINDHYA','SairaCondensed-SemiBold.ttf',0,.31,.13,C);text(im,'IMPERIALS','SairaExtraCondensed-ExtraBold.ttf',0,.262,.24,C,'#5a0711')
    return im
def screens():
    """big-screen states, LED ring and the umpire's plain shirt"""
    ft=lambda n,z:ImageFont.truetype(F+n,z)
    Image.new('RGB',(64,64),'#5fa8d8').save(f'{OUT}/ump.png');L=Image.open(R+'cmu_s7/teams/lrj.webp').convert('RGBA').resize((400,395))
    for k,(sc,l) in {'23':('195/7','NEED 23 FROM 6'),'21':('197/7','NEED 21 FROM 5'),'20':('198/7','NEED 20 FROM 4'),'14':('204/7','NEED 14 FROM 3'),'10':('208/7','NEED 10 FROM 2'),'9':('209/7','NEED 9 FROM 2'),'3':('215/7','NEED 3 FROM 1'),'win':('219/7','JAIPUR WIN!')}.items():
        im=Image.new('RGB',(1600,900));d=ImageDraw.Draw(im)
        for y in range(900): d.line([(0,y),(1600,y)],fill=(int(60-40*y/900),8,int(34-20*y/900)))
        im.paste(L,(70,70),L);d.text((520,70),'LOS REYES JAIPUR',font=ft('SairaCondensed-Black.ttf',120),fill='#ffd9e2');d.text((515,170),sc,font=ft('Anton-Regular.ttf',290),fill='white')
        d.rectangle([0,590,1600,900],fill='#e0607f');d.text((800,742),l,font=ft('Anton-Regular.ttf',210),fill='white',anchor='mm');im.save(f'{OUT}/scr_{k}.png')
    im=Image.new('RGB',(4096,128),'#0a0620');d=ImageDraw.Draw(im);x=20;S7=Image.open(R+'cmu_s7/logo.webp').convert('RGBA').resize((int(1100*110/473),110));g=ft('SairaCondensed-Black.ttf',104)
    for t,c in(('CMU SEASON 7','#55e6f5'),('THE NEW ERA','#ffffff'),('LOS REYES JAIPUR','#ff8fb0'),('VINDHYA IMPERIALS','#ffd58a')):
        im.paste(S7,(x,9),S7);x+=S7.width+50;d.text((x,64),t,font=g,fill=c,anchor='lm');x+=int(d.textlength(t,font=g))+60
    im.crop((0,0,x,128)).save(f'{OUT}/led.png')
if __name__=='__main__':
    screens()
    for n,f in(('lrj',lrj),('vim',vim)):
        f(0,'').save(f'{OUT}/{n}_front.png')
    for n,f,t in(('sammy',lrj,'SAMMY'),('nortje',lrj,'NORTJE'),('taylor',vim,'TAYLOR'),('vim',vim,'CMU')):
        f(1,t).transpose(Image.FLIP_LEFT_RIGHT).save(f'{OUT}/{n}_back.png')
