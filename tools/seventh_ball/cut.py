import cv2,numpy as np
U=__import__('os').environ['SEVENTH_BALL_WORK']+'/photos/';O=__import__('os').environ['SEVENTH_BALL_WORK']+'/ov/'
for n,f in(('sammy','sammy.png'),('nortje','nortje.png'),('taylor','taylor.png')):
    im=cv2.imread(U+f);h,w=im.shape[:2]
    if n!='taylor':
        mn=im.min(2).astype(float);bg=(mn>236).astype(np.uint8);ff=np.zeros((h+2,w+2),np.uint8);x=bg.copy()
        k=cv2.connectedComponents(bg)[1];ids=set(k[0,:])|set(k[:int(h*.9),0])|set(k[:int(h*.9),-1]);ids|={i for i in set(k[-1,:]) if i and im[k==i].min(1).mean()>244};ids.discard(0);b=np.isin(k,list(ids)).astype(np.uint8)
        b=cv2.morphologyEx(b,cv2.MORPH_CLOSE,np.ones((5,5)));fg=1-b;c,l,s,_=cv2.connectedComponentsWithStats(fg);fg=(l==1+np.argmax(s[1:,4])).astype(np.uint8)
        fg=cv2.erode(fg,np.ones((3,3)),iterations=1);a=cv2.GaussianBlur(fg.astype(np.float32),(0,0),1.1)
    else:
        sc=.5;s=cv2.resize(im,None,fx=sc,fy=sc,interpolation=cv2.INTER_AREA);H,W=s.shape[:2];m=np.full((H,W),cv2.GC_PR_BGD,np.uint8)
        X=lambda v:int(v*sc);m[:,:X(150)]=0;m[:,X(950):]=0;m[:X(28)]=0;m[:X(360),:X(420)]=0;m[:X(360),X(720):]=0
        cv2.ellipse(m,(X(555),X(200)),(X(95),X(140)),0,0,360,1,-1);cv2.rectangle(m,(X(300),X(480)),(X(800),H),1,-1);cv2.rectangle(m,(X(215),X(560)),(X(300),X(700)),1,-1);cv2.rectangle(m,(X(820),X(560)),(X(890),X(700)),1,-1)
        cv2.rectangle(m,(X(430),X(250)),(X(690),X(420)),3,-1);cv2.rectangle(m,(X(165),X(380)),(X(300),H),3,-1);cv2.rectangle(m,(X(800),X(380)),(X(945),H),3,-1)
        cv2.grabCut(s,m,None,np.zeros((1,65)),np.zeros((1,65)),4,cv2.GC_INIT_WITH_MASK);fg=np.isin(m,(1,3)).astype(np.uint8);c,l,st,_=cv2.connectedComponentsWithStats(fg);fg=(l==1+np.argmax(st[1:,4])).astype(np.uint8);hc,hl,hs,_=cv2.connectedComponentsWithStats(1-fg);fg=np.where((hl>0)&(hs[hl,4]<6000),1,fg).astype(np.float32)
        fg=cv2.resize(cv2.GaussianBlur(fg,(0,0),1.2),(w,h),interpolation=cv2.INTER_CUBIC);a=np.clip((fg-.45)*3.2,0,1);a=cv2.GaussianBlur(a.astype(np.float32),(0,0),.8)
    out=np.dstack([im,(np.clip(a,0,1)*255).astype(np.uint8)]);cv2.imwrite(O+n+'.png',out)
    g=np.zeros((h,w,3),np.float32)+(60,20,110);A=a[...,None];cv2.imwrite(O+n+'_t.jpg',cv2.resize((im*A+g*(1-A)).astype(np.uint8),(600,int(600*h/w))))
im=[cv2.copyMakeBorder(x,0,800-x.shape[0],0,0,cv2.BORDER_CONSTANT) for x in(cv2.imread(O+n+'_t.jpg') for n in('sammy','nortje','taylor'))];cv2.imwrite(O+'t.jpg',np.hstack(im))
