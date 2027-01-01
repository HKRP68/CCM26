import bpy,sys,os,math,numpy as np,time
from mathutils import Vector as V,Matrix
out=sys.argv[1];spec=sys.argv[2];spp=int(sys.argv[3]);scale=int(sys.argv[4])
LAND=36
bpy.ops.wm.read_factory_settings(use_empty=True);sc=bpy.context.scene;col=sc.collection
sc.render.engine='CYCLES';c=sc.cycles;c.samples=spp;c.use_adaptive_sampling=False;c.use_denoising=True;c.denoiser='OPENIMAGEDENOISE';c.max_bounces=3;c.sample_clamp_indirect=3
sc.render.threads_mode='FIXED';sc.render.threads=int(os.environ.get('THREADS','4'));sc.render.use_persistent_data=True;sc.render.fps=30
sc.render.resolution_x,sc.render.resolution_y=1080,1920;sc.render.resolution_percentage=scale;sc.view_settings.view_transform='AgX';sc.view_settings.look='AgX - High Contrast'
sc.render.use_motion_blur=True;sc.render.motion_blur_shutter=.5
w=bpy.data.worlds.new('w');sc.world=w;w.use_nodes=True;bg=w.node_tree.nodes.get('Background') or w.node_tree.nodes.new('ShaderNodeBackground');bg.inputs[0].default_value=(.02,.018,.016,1);bg.inputs[1].default_value=.35
R=np.random.default_rng(4)
def mat(n,c,r=.6,s=.3,metal=0,bump=None,sheen=0):
    m=bpy.data.materials.new(n);m.use_nodes=True;N=m.node_tree.nodes;L=m.node_tree.links.new;b=next(q for q in N if q.type=='BSDF_PRINCIPLED');b.inputs['Base Color'].default_value=(*c,1);b.inputs['Roughness'].default_value=r;b.inputs['Specular IOR Level'].default_value=s;b.inputs['Metallic'].default_value=metal
    if sheen:b.inputs['Sheen Weight'].default_value=sheen
    if bump:
        tc=N.new('ShaderNodeTexCoord');t=N.new('ShaderNodeTexNoise');t.inputs['Scale'].default_value=bump[0];t.inputs['Detail'].default_value=6;L(tc.outputs['Object'],t.inputs['Vector']);u=N.new('ShaderNodeBump');u.inputs['Strength'].default_value=bump[1];u.inputs['Distance'].default_value=bump[2];L(t.outputs['Fac'],u.inputs['Height']);L(u.outputs[0],b.inputs['Normal'])
    return m
def obj(n,v,f,m,smooth=True,par=None):
    me=bpy.data.meshes.new(n);me.from_pydata([tuple(map(float,a)) for a in v],[],[tuple(map(int,a)) for a in f]);me.materials.append(m);o=bpy.data.objects.new(n,me);col.objects.link(o)
    if smooth: me.polygons.foreach_set('use_smooth',[True]*len(me.polygons))
    if par:o.parent=par
    return o
# ---- noise
def noise(n,beta,seed):
    r=np.random.default_rng(seed);k=np.hypot(*np.meshgrid(np.fft.fftfreq(n)*n,np.fft.fftfreq(n)*n));k[0,0]=1;x=np.fft.ifft2(np.fft.fft2(r.normal(size=(n,n)))*k**(-beta/2)*(k>2)).real;return x/x.std()
# ---- ground
N=900;xs=np.linspace(-.75,1.05,N);ys=np.linspace(-.95,1.6,N);X,Y=np.meshgrid(xs,ys)
n1=noise(1024,2.6,1)[:N,:N];n2=noise(1024,1.3,2)[:N,:N];n3=noise(1024,2.2,5)[:N,:N]
Z=.0035*n1+.0011*n2
# cracks: thin valleys of a smooth field
Z-=.006*np.exp(-(np.abs(n3)/.05)**2)*np.clip(n1+.9,0,1)
LX=-.075;edge=.026+.0035*noise(1024,1.9,8)[:N,:N]
chalk=np.clip((edge-np.abs(X-LX))/.004,0,1)*np.clip((n2*.55+1.55+.35*n3),0,1)
imp=np.exp(-(((X-.13)/.15)**2+(Y/.06)**2)**2);Z=Z*(1-.7*imp)+.0022*chalk
vs=np.stack([X,Y,Z],-1).reshape(-1,3);i=np.arange(N*N).reshape(N,N);fs=np.stack([i[:-1,:-1],i[:-1,1:],i[1:,1:],i[1:,:-1]],-1).reshape(-1,4)
me=bpy.data.meshes.new('g');me.vertices.add(len(vs));me.vertices.foreach_set('co',vs.ravel());me.loops.add(fs.size);me.loops.foreach_set('vertex_index',fs.ravel().astype(np.int32));me.polygons.add(len(fs));me.polygons.foreach_set('loop_start',np.arange(0,fs.size,4,dtype=np.int32));me.update();me.polygons.foreach_set('use_smooth',np.ones(len(fs),bool))
a=me.attributes.new('ck','FLOAT','POINT');a.data.foreach_set('value',chalk.ravel().astype(np.float32));a=me.attributes.new('tn','FLOAT','POINT');a.data.foreach_set('value',np.clip(.5+.22*n2+.15*n1,0,1).ravel().astype(np.float32))
m=mat('soil',(.2,.1,.05),.85,.25,bump=(260,.55,.003));nt=m.node_tree;L=nt.links.new;b=next(q for q in nt.nodes if q.type=='BSDF_PRINCIPLED')
A=nt.nodes.new('ShaderNodeAttribute');A.attribute_name='ck';T=nt.nodes.new('ShaderNodeAttribute');T.attribute_name='tn';r=nt.nodes.new('ShaderNodeValToRGB');r.color_ramp.elements[0].color=(.05,.028,.016,1);r.color_ramp.elements[1].color=(.34,.22,.13,1);L(T.outputs['Fac'],r.inputs[0])
mx=nt.nodes.new('ShaderNodeMixRGB');L(A.outputs['Fac'],mx.inputs[0]);L(r.outputs[0],mx.inputs[1]);mx.inputs[2].default_value=(.92,.91,.88,1);L(mx.outputs[0],b.inputs['Base Color'])
red=nt.nodes.new('ShaderNodeEmission');
me.materials.append(m);g=bpy.data.objects.new('g',me);col.objects.link(g)
# loose grit
ico=[];
def rocks(P,S,name,m,seed=0):
    r=np.random.default_rng(seed);base=np.array([(0,0,1),(.9,0,.2),(.28,.85,.2),(-.72,.5,.2),(-.72,-.5,.2),(.28,-.85,.2),(0,0,-.8)]);F=[(0,1,2),(0,2,3),(0,3,4),(0,4,5),(0,5,1),(6,2,1),(6,3,2),(6,4,3),(6,5,4),(6,1,5)]
    vs=[];fs=[]
    for k,(p,s) in enumerate(zip(P,S)):
        q=base*r.uniform(.6,1.2,(7,3))*s;t=r.uniform(0,6.28);q=q@np.array([[math.cos(t),-math.sin(t),0],[math.sin(t),math.cos(t),0],[0,0,1]]);vs.append(q+p);fs+=[tuple(x+7*k for x in f) for f in F]
    return obj(name,np.concatenate(vs),fs,m,False)
gm=mat('grit',(.24,.15,.09),.9,.2);K=2600;px=R.uniform(-.7,1,K);py=R.uniform(-.85,1.2,K);ok=~((np.abs(px-LX)<.03)&(R.random(K)>.15));px,py=px[ok],py[ok];iz=Z[((py-ys[0])/(ys[1]-ys[0])).astype(int),((px-xs[0])/(xs[1]-xs[0])).astype(int)];rocks(np.stack([px,py,iz+.001],1),R.gamma(1.5,.0011,len(px))+.0006,'grit',gm,3)
# ---- boot : heel at x=0, toe x=.30
P=bpy.data.objects.new('foot',None);col.objects.link(P)
ip=lambda x,xp,fp:np.interp(x,xp,fp)
from scipy.interpolate import PchipInterpolator as PC
u=np.linspace(0,1,60);xl=.002+.296*(1-np.cos(np.pi*u))/2;t=xl/.30
wid=PC([0,.03,.12,.3,.5,.7,.85,.95,1],[.008,.022,.033,.033,.037,.047,.044,.030,.008])(t);cen=PC([0,.3,.7,1],[0,0,-.006,.010])(t)
top=PC([0,.04,.15,.32,.45,.58,.72,.86,.95,1],[.075,.094,.108,.112,.100,.082,.066,.056,.046,.030])(t);bot=PC([0,.1,.6,.85,1],[.030,.026,.024,.028,.034])(t)
M=40;vs=[]
for k in range(60):
    for j in range(M):
        th=2*math.pi*j/M;cs,sn=math.cos(th),math.sin(th);e=.78;yy=wid[k]*np.sign(cs)*abs(cs)**e;zz=np.sign(sn)*abs(sn)**(.85 if sn>0 else .45)
        h=(top[k]-bot[k]);zc=bot[k]+h*.36;z=zc+(zz*h*.64 if zz>0 else zz*h*.36);nar=1-.42*max(0,(z-zc)/(h*.64))*(ip(t[k],[0,.35,.7,1],[.6,1,.8,.3]));vs.append((xl[k],cen[k]+yy*nar,z))
fs=[(k*M+j,k*M+(j+1)%M,(k+1)*M+(j+1)%M,(k+1)*M+j) for k in range(59) for j in range(M)]+[tuple(range(M))[::-1],tuple(59*M+j for j in range(M))]
white=mat('lea',(.80,.78,.74),.38,.5,bump=(900,.12,.001))
o1=obj('upper',vs,fs,white)
# collar / ankle
vs=[];H=26
for k in range(H):
    q=k/(H-1);z=.055+q*.098;cx=.060-.004*q;rx=.060-.011*math.sin(math.pi*min(1,q*1.1)/2)+.004*max(0,q-.8)*5*.6;ry=.034-.001*q+.004*max(0,q-.8)*5*.5
    for j in range(M): th=2*math.pi*j/M;vs.append((cx+rx*math.cos(th)+.010*q*(math.cos(th)<-.3)*0,ry*math.sin(th),z+.014*q*math.cos(th)))
fs=[(k*M+j,k*M+(j+1)%M,(k+1)*M+(j+1)%M,(k+1)*M+j) for k in range(H-1) for j in range(M)]+[tuple(range(M))[::-1],tuple((H-1)*M+j for j in range(M))]
o2=obj('collar',vs,fs,white)
for o in(o1,o2):o.select_set(True)
bpy.context.view_layer.objects.active=o1;bpy.ops.object.join();o1.data.remesh_voxel_size=.0022;bpy.ops.object.voxel_remesh()
md=o1.modifiers.new('s','SMOOTH');md.factor=.6;md.iterations=14;bpy.ops.object.modifier_apply(modifier='s');o1.data.polygons.foreach_set('use_smooth',[True]*len(o1.data.polygons));o1.data.materials.clear();o1.data.materials.append(white);o1.parent=P
# side panels: gold swoosh-free chevrons + toe cap dark, by vertex position
gold=mat('gold',(.75,.45,.10),.3,.6,.6);dk=mat('dk',(.015,.014,.016),.45,.4,bump=(700,.3,.001))
o1.data.materials.append(gold);o1.data.materials.append(dk)
for p in o1.data.polygons:
    x,y,z=p.center;s=x-.55*(z-.03)
    if z<.040 and x>.01: p.material_index=2
    elif .245<x+.25*(z-.03) and z<.075: p.material_index=2
    elif x<.030+.25*(z-.04) and z<.098: p.material_index=2
    elif (.118<s<.126) and z<.088 and abs(y)>.012:p.material_index=1
    elif (.134<s<.142) and z<.083 and abs(y)>.012:p.material_index=1
# sole
ol=[(xl[k],cen[k]+wid[k]*1.07) for k in range(0,60,2)]+[(xl[k],cen[k]-wid[k]*1.07) for k in range(58,-1,-2)];n=len(ol);vs=[];rk=PC([0,.05,.3,.75,.9,1],[.004,.001,.002,.0,.004,.013])
for lvl,(ins,z) in enumerate(((.90,.0),(.985,.004),(1.0,.014),(.985,.018),(.93,.021))): vs+=[(.15+(x-.15)*(.97+.03*ins),y*ins,z+.010+float(rk(min(1,max(0,x/.30))))) for x,y in ol]
fs=[(l*n+j,l*n+(j+1)%n,(l+1)*n+(j+1)%n,(l+1)*n+j) for l in range(4) for j in range(n)]+[tuple(range(n))[::-1],tuple(4*n+j for j in range(n))]
mid=mat('mid',(.70,.68,.64),.5,.4);so=obj('sole',vs,fs,mid,True,P);so.data.materials.append(dk)
for p in so.data.polygons:
    if p.index<n*2 or len(p.vertices)>4 and p.center.z<.02:p.material_index=1
# spikes
st=mat('steel',(.75,.74,.72),.22,.6,1)
for x,y in((.022,.016),(.022,-.016),(.062,.022),(.062,-.022),(.165,-.034),(.172,.030),(.212,-.040),(.218,.034),(.258,-.022),(.262,.018)):
    vs=[];zz=.012+float(rk(x/.3))
    for rr,z in((.0062,zz),(.0062,zz-.004),(.0032,zz-.006),(.0012,zz-.0145)): vs+=[(x+rr*math.cos(a),y+rr*math.sin(a),z) for a in np.linspace(0,2*math.pi,13)[:-1]]
    obj('sp',vs,[(l*12+j,l*12+(j+1)%12,(l+1)*12+(j+1)%12,(l+1)*12+j) for l in range(3) for j in range(12)]+[tuple(36+j for j in range(12))],st,True,P)
# laces
from mathutils.bvhtree import BVHTree
bv=BVHTree.FromObject(o1,bpy.context.evaluated_depsgraph_get());lm=mat('lace',(.88,.86,.82),.8,.2)
def curve(pts,r,m):
    cu=bpy.data.curves.new('c','CURVE');cu.dimensions='3D';cu.bevel_depth=r;cu.bevel_resolution=3;s=cu.splines.new('POLY');s.points.add(len(pts)-1)
    for q,p in zip(s.points,pts):q.co=(*p,1)
    o=bpy.data.objects.new('c',cu);cu.materials.append(m);col.objects.link(o);o.parent=P;return o
def surf(x,y,off=.0012):
    h=bv.ray_cast(V((x,y,.3)),V((0,0,-1)));return (h[0]+h[1]*off) if h[0] else None
for k in range(7):
    x0=.128+k*.0125
    for sg in(1,-1):
        pts=[surf(x0+(.010*q if sg>0 else .010*(1-q)),-.021+.042*q) for q in np.linspace(0,1,14)];pts=[p for p in pts if p and p.z>.05]
        if len(pts)>3:curve(pts,.0019,lm)
# trouser
tm=mat('tr',(.010,.014,.035),.85,.15,bump=(420,.35,.0015),sheen=.4);vs=[];H=220;M2=160;r2=np.random.default_rng(7);ph=r2.uniform(0,6.28,10)
for k in range(H):
    q=k/(H-1);z=.112+q*1.15
    for j in range(M2):
        th=2*math.pi*j/M2;Q=q*1.85;br=math.exp(-Q*4.2);f=.0030*math.sin(2*th+2.5*Q+ph[0])+.0026*math.sin(4*th-3*Q+ph[1])*(.4+Q)+.0052*br*abs(math.sin(21*Q+1.5*math.sin(th+ph[3])+.8*math.sin(2*th+ph[4])))+.0016*math.sin(9*th+6*Q+ph[2])
        cx=.046-.012*Q+.02*Q*Q*.5;rx=.064+.008*Q+.010*math.sin(min(1,Q/1.1)*math.pi)+.012*Q*Q*.5+f;ry=.056+.014*Q+f*.9;hem=-.016*math.cos(th)*(1-min(1,q*5))-.010*(math.cos(th)<-.2)*0
        vs.append((cx+rx*math.cos(th),ry*math.sin(th),z+hem))
fs=[(k*M2+j,k*M2+(j+1)%M2,(k+1)*M2+(j+1)%M2,(k+1)*M2+j) for k in range(H-1) for j in range(M2)];tr=obj('tr',vs,fs,tm,True,P);md=tr.modifiers.new('so','SOLIDIFY');md.thickness=.0025
# ---- foot motion
E=lambda u:min(1,max(0,u))
def foot(f):
    if f<=LAND-7: u=E((f-4)/(LAND-11));e=1-(1-u)**2.2;x=-.52+.47*e;z=.62-.47*e;p=-26+4*u      # glide in, hang over the line
    elif f<LAND: u=E((f-(LAND-7))/7);e=u**2.3;x=-.05+.05*u;z=.15*(1-e);p=-22+8*e
    else: u=E((f-LAND)/5);x=0;z=0;p=-14*(1-u)**2
    return x,z,p
for f in range(-1,120):
    x,z,p=foot(f);P.location=(x,0,z-.0085);P.rotation_euler=(0,math.radians(p),math.radians(-7));P.keyframe_insert('location',frame=f);P.keyframe_insert('rotation_euler',frame=f)
# ---- lights
def area(n,loc,tgt,sx,sy,pw,c):
    l=bpy.data.lights.new(n,'AREA');l.shape='RECTANGLE';l.size=sx;l.size_y=sy;l.energy=pw;l.color=c;o=bpy.data.objects.new(n,l);o.location=loc;o.rotation_euler=(V(tgt)-V(loc)).to_track_quat('-Z','Y').to_euler();col.objects.link(o);return l
back=area('back',(.25,2.3,.75),(.1,0,.1),1.8,.5,95,(1,.86,.66));rim=area('rim',(-1.3,.9,.9),(.1,0,.15),.4,1.0,34,(1,.74,.40));key=area('key',(1.3,-.35,.75),(.12,0,.1),.5,.5,7,(.78,.86,1));redl=area('red',(-.5,-.5,.9),(0,0,0),1,1,0,(1,.02,.04))
for f in range(0,120):
    u=E(f/22);fl=u*u*(3-2*u)
    d=1 if f<LAND else .62+.38*math.exp(-(f-LAND)/8);back.energy=70*fl*d;rim.energy=40*fl*d;key.energy=3.2*fl*d
    k=0 if f<LAND else 20*math.exp(-(f-LAND)/6)+3.2;redl.energy=k
    for l in(back,rim,key,redl):l.keyframe_insert('energy',frame=f)
cd=bpy.data.cameras.new('c');cam=bpy.data.objects.new('c',cd);col.objects.link(cam);sc.camera=cam;cd.sensor_fit='HORIZONTAL';cd.sensor_width=36;cd.lens=62;cd.dof.use_dof=True;cd.dof.aperture_fstop=3.2;cd.clip_start=.01
def setcam(f):
    s=E(f/110);sh=0 if f<LAND else math.exp(-(f-LAND)/5)*.010;a=V((.34-.05*s,-1.0+.10*s,.165+.01*s));t=V((.105,0,.235));a+=V((sh*math.sin(f*5.1),0,sh*math.cos(f*6.7)));t+=V((sh*.6*math.cos(f*4.3),0,sh*math.sin(f*7.9)))
    cam.location=a;cam.rotation_euler=(t-a).to_track_quat('-Z','Y').to_euler();cd.dof.focus_distance=(V((.12,-.04,.06))-a).length
for f in range(-1,120): setcam(f);cam.keyframe_insert('location',frame=f);cam.keyframe_insert('rotation_euler',frame=f);cd.dof.keyframe_insert('focus_distance',frame=f)
# ---- kicked up clods
K=620;a=R.uniform(0,6.28,K);ori=np.stack([R.uniform(-.03,.30,K),R.normal(0,.035,K),np.full(K,.004)],1);sp=R.gamma(2.2,.42,K);el=R.uniform(.35,1.35,K);vel=np.stack([np.cos(a)*np.cos(el)*sp*.8+.25,np.sin(a)*np.cos(el)*sp*.7,np.sin(el)*sp*1.25],1);sz=R.gamma(1.6,.0012,K)+.0006;dust=None;cm=mat('clod',(.30,.19,.11),.9,.2);wm=R.random(K)<.0
ck=mat('ckd',(.9,.89,.86),.9,.2);isck=R.random(K)<.30;ori[isck,0]=R.uniform(-.09,-.01,isck.sum())
objs=[]
def clods(f):
    for o in objs:me=o.data;bpy.data.objects.remove(o);bpy.data.meshes.remove(me)
    objs.clear();dt=(f-LAND)/30
    if dt<0.005:return
    tt=.16*(1-math.exp(-dt/.10))+dt*.16;p=ori+vel*tt;p[:,2]-=4.9*tt*tt;k=p[:,2]>.002
    for s,m_ in((isck,ck),(~isck,cm)):
        q=k&s
        if q.sum():objs.append(rocks(p[q],sz[q],'cl',m_,11))
if os.environ.get('MASK'):
    wht=bpy.data.materials.new('W');wht.use_nodes=True;nt=wht.node_tree;nt.nodes.clear();e=nt.nodes.new('ShaderNodeEmission');e.inputs[0].default_value=(1,1,1,1);o_=nt.nodes.new('ShaderNodeOutputMaterial');nt.links.new(e.outputs[0],o_.inputs[0]);ho=bpy.data.materials.new('H');ho.use_nodes=True;nt=ho.node_tree;nt.nodes.clear();e=nt.nodes.new('ShaderNodeEmission');e.inputs[0].default_value=(0,0,0,1);o_=nt.nodes.new('ShaderNodeOutputMaterial');nt.links.new(e.outputs[0],o_.inputs[0])
    for o in col.objects:
        if o.type in('MESH','CURVE'):
            x=wht if o.parent else ho
            for i in range(len(o.data.materials)):o.data.materials[i]=x
    c.use_denoising=False;sc.view_settings.view_transform='Raw';sc.view_settings.look='None';bg.inputs[1].default_value=0
fr=[int(x) for x in spec.split(',')] if ':' not in spec else range(*[int(x) for x in spec.split(':')]);os.makedirs(out,exist_ok=True);sc.render.image_settings.file_format='PNG'
for f in fr:
    p=f'{out}/{f:04d}.png'
    if os.path.exists(p):continue
    t0=time.time();sc.frame_set(f)
    if not os.environ.get('MASK'):clods(f)
    sc.render.filepath=p;bpy.ops.render.render(write_still=True);print('F',f,round(time.time()-t0,1),flush=True)
