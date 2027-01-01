import sys,os,cv2,numpy as np,glob
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)));from tl import *
S=__import__('os').environ['SEVENTH_BALL_WORK']+'/';src,out,part,parts=S+sys.argv[1]+'/',S+sys.argv[2]+'/',int(sys.argv[3]),int(sys.argv[4]);os.makedirs(out,exist_ok=True);only=set(sys.argv[5].split(',')) if len(sys.argv)>5 else None
cv2.setNumThreads(1);W,H=1080,1920;yy,xx=np.mgrid[0:H,0:W].astype(np.float32);r=np.sqrt(((xx-W/2)/(W*.75))**2+((yy-H*.48)/(H*.62))**2);vig=(1-.42*np.clip(r-.35,0,1)**1.5)[...,None]
SIL={'t_crowd','t_dug','t_run','t_rel','t_hit','t_ball'};jobs=[(n,f) for n,d in SHOTS if n.islower() for f in range(d)]
if only: jobs=[j for j in jobs if j[0] in only]
for n,f in jobs[part::parts]:
    p=f'{src}{n}_{f:04d}.png';g=ST[n]+f;o=f'{out}{g:05d}.jpg'
    if not os.path.exists(p) or (os.path.exists(o) and os.path.getmtime(o)>os.path.getmtime(p)):continue
    im=cv2.imread(p)[:,:,:3].astype(np.float32)/255;im=cv2.resize(im,(W,H),interpolation=cv2.INTER_LANCZOS4);im=np.clip(im+.45*(im-cv2.GaussianBlur(im,(0,0),1.6)),0,1)
    s=cv2.resize(im,(270,480),interpolation=cv2.INTER_AREA);l=s.max(2,keepdims=True);b=s*np.clip((l-.72)/.28,0,1);b=cv2.GaussianBlur(b,(0,0),3)*.55+cv2.GaussianBlur(b,(0,0),14)*.75+cv2.GaussianBlur(b,(0,0),40)*.5
    im=1-(1-im)*(1-np.clip(cv2.resize(b,(W,H)),0,1)*.62)
    L=im@np.array([.114,.587,.299],np.float32);L=L[...,None];sat=.62 if n in SIL else 1.12;im=L+(im-L)*sat
    im=np.clip(im,0,1);im=im+(.16 if n not in SIL else .22)*(im*im*(3-2*im)-im)*1.6
    sh=(1-L)**2;im=im+sh*np.array([.030,.010,-.004],np.float32)+L**2*np.array([-.03,0,.022],np.float32)
    if n in SIL: im=im*.90
    im=im*vig;rs=np.random.RandomState(g);im=im+cv2.resize(rs.normal(0,.020,(H//2,W//2,1)).astype(np.float32),(W,H))[...,None]
    cv2.imwrite(o,(np.clip(im,0,1)*255).astype(np.uint8),[cv2.IMWRITE_JPEG_QUALITY,95])
