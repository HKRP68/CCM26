"""Build rigged cricketers from the CC0 MakeHuman base body."""
import bpy,bmesh,json,gzip,math,os,numpy as np
from mathutils import Vector,Matrix
S=os.environ['SEVENTH_BALL_WORK']
A=S+'/an/anny/data/mpfb2/'
def load_obj():
    V=[];F=[];G=[];g=None
    for l in open(A+'3dobjs/base.obj'):
        if l.startswith('v '): V.append([float(x) for x in l.split()[1:4]])
        elif l.startswith('g '): g=l.split()[1]
        elif l.startswith('f '):
            F.append([int(t.split('/')[0])-1 for t in l.split()[1:]]);G.append(g)
    return np.array(V),F,G
V0,F0,G0=load_obj()
def target(name):
    d=np.zeros_like(V0)
    op=gzip.open if name.endswith('gz') else open
    for l in op(A+'targets/'+name,'rt'):
        p=l.split()
        if len(p)==4 and not l.startswith('#'): d[int(p[0])]=[float(x) for x in p[1:]]
    return d
def conv(V): return np.stack([V[:,0],-V[:,2],V[:,1]],1)*0.1
RIG=json.load(open(A+'rigs/standard/rig.game_engine.json')); RIG=RIG.get('bones',RIG)
W=json.load(open(A+'rigs/standard/weights.game_engine.json'))['weights']
CUBE={}
for f,g in zip(F0,G0):
    if g.startswith('joint-'): CUBE.setdefault(g,set()).update(f)
def joint(V,h):
    if h['strategy']=='CUBE' and h.get('cube_name') in CUBE: return V[list(CUBE[h['cube_name']])].mean(0)
    if h['strategy'] in('VERTEX',): return V[h['vertex_index']]
    if h['strategy']=='MEAN': return V[h['vertex_indices']].mean(0)
    return np.array(h['default_position'])
def mat(name,col,rough=.6,spec=.3,emit=None,bump=0,bscale=40,sss=0,metal=0,coat=0):
    m=bpy.data.materials.get(name)
    if m: return m
    m=bpy.data.materials.new(name); m.use_nodes=True; n=m.node_tree.nodes; b=n['Principled BSDF']
    b.inputs['Base Color'].default_value=(*col,1); b.inputs['Roughness'].default_value=rough
    b.inputs['Specular IOR Level'].default_value=spec; b.inputs['Metallic'].default_value=metal
    b.inputs['Coat Weight'].default_value=coat
    if sss: b.inputs['Subsurface Weight'].default_value=sss; b.inputs['Subsurface Radius'].default_value=(.02,.008,.004)
    if emit: b.inputs['Emission Color'].default_value=(*col,1); b.inputs['Emission Strength'].default_value=emit
    if bump:
        t=n.new('ShaderNodeTexNoise');t.inputs['Scale'].default_value=bscale;t.inputs['Detail'].default_value=4
        u=n.new('ShaderNodeBump');u.inputs['Strength'].default_value=bump;u.inputs['Distance'].default_value=.02
        c=n.new('ShaderNodeTexCoord');m.node_tree.links.new(c.outputs['Object'],t.inputs['Vector'])
        m.node_tree.links.new(t.outputs['Fac'],u.inputs['Height']);m.node_tree.links.new(u.outputs['Normal'],b.inputs['Normal'])
    return m
def srgb(h):
    h=h.lstrip('#');c=[int(h[i:i+2],16)/255 for i in(0,2,4)]
    return tuple(x/12.92 if x<=.04045 else ((x+.055)/1.055)**2.4 for x in c)

def jersey_mat(name,front,back,trim):
    m=bpy.data.materials.new('J_'+name);m.use_nodes=True;n=m.node_tree.nodes;L=m.node_tree.links.new;b=n['Principled BSDF']
    a=n.new('ShaderNodeAttribute');a.attribute_name='rest'
    sx=n.new('ShaderNodeSeparateXYZ');L(a.outputs['Vector'],sx.inputs[0])
    u=n.new('ShaderNodeMapRange');u.inputs['From Min'].default_value=-.55;u.inputs['From Max'].default_value=.55;L(sx.outputs['X'],u.inputs['Value'])
    v=n.new('ShaderNodeMapRange');v.inputs['From Min'].default_value=-.25;v.inputs['From Max'].default_value=.75;L(sx.outputs['Z'],v.inputs['Value'])
    c=n.new('ShaderNodeCombineXYZ');L(u.outputs[0],c.inputs[0]);L(v.outputs[0],c.inputs[1])
    im=[]
    for f in(front,back):
        t=n.new('ShaderNodeTexImage');t.image=bpy.data.images.load(f);L(c.outputs[0],t.inputs[0]);im.append(t)
    fb=n.new('ShaderNodeAttribute');fb.attribute_name='isback'
    mx=n.new('ShaderNodeMix');mx.data_type='RGBA';L(fb.outputs['Fac'],mx.inputs['Factor']);L(im[0].outputs[0],mx.inputs['A']);L(im[1].outputs[0],mx.inputs['B'])
    tr=n.new('ShaderNodeAttribute');tr.attribute_name='trim'
    m2=n.new('ShaderNodeMix');m2.data_type='RGBA';L(tr.outputs['Fac'],m2.inputs['Factor']);L(mx.outputs['Result'],m2.inputs['A']);m2.inputs['B'].default_value=(*srgb(trim),1)
    L(m2.outputs['Result'],b.inputs['Base Color'])
    b.inputs['Roughness'].default_value=.62;b.inputs['Sheen Weight'].default_value=.25;b.inputs['Specular IOR Level'].default_value=.3
    # folds: stretched noise on rest position
    mp=n.new('ShaderNodeMapping');mp.inputs['Scale'].default_value=(9,9,4);mp.inputs['Rotation'].default_value=(0,.6,0);L(a.outputs['Vector'],mp.inputs['Vector'])
    t=n.new('ShaderNodeTexNoise');t.inputs['Scale'].default_value=1.5;t.inputs['Detail'].default_value=3;t.inputs['Distortion'].default_value=1.2;L(mp.outputs[0],t.inputs['Vector'])
    bu=n.new('ShaderNodeBump');bu.inputs['Strength'].default_value=.55;bu.inputs['Distance'].default_value=.03;L(t.outputs['Fac'],bu.inputs['Height']);L(bu.outputs[0],b.inputs['Normal'])
    return m
def cloth_mat(name,col):
    m=bpy.data.materials.get(name)
    if m:return m
    m=mat(name,col,.7,.25);n=m.node_tree.nodes;L=m.node_tree.links.new
    a=n.new('ShaderNodeAttribute');a.attribute_name='rest';mp=n.new('ShaderNodeMapping');mp.inputs['Scale'].default_value=(10,10,5);L(a.outputs['Vector'],mp.inputs['Vector'])
    t=n.new('ShaderNodeTexNoise');t.inputs['Scale'].default_value=1.6;t.inputs['Distortion'].default_value=1.5;L(mp.outputs[0],t.inputs['Vector'])
    bu=n.new('ShaderNodeBump');bu.inputs['Strength'].default_value=.45;bu.inputs['Distance'].default_value=.03;L(t.outputs['Fac'],bu.inputs['Height']);L(bu.outputs[0],n['Principled BSDF'].inputs['Normal'])
    return m
def link(o,col): col.objects.link(o);return o
def smooth(me):
    me.polygons.foreach_set('use_smooth',[True]*len(me.polygons))
def sub_mesh(V,faces,name,wt):
    ix=sorted({i for f in faces for i in f});r={j:k for k,j in enumerate(ix)}
    me=bpy.data.meshes.new(name);me.from_pydata([tuple(V[i]) for i in ix],[],[[r[i] for i in f] for f in faces]);me.update()
    o=bpy.data.objects.new(name,me)
    for b,l in wt.items():
        L=[(r[i],w) for i,w in l if i in r]
        if L:
            g=o.vertex_groups.new(name=b)
            for i,w in L:g.add([i],w,'REPLACE')
    smooth(me);return o
def rigid(o,arm,bone):
    g=o.vertex_groups.new(name=bone);g.add(range(len(o.data.vertices)),1,'REPLACE')
    md=o.modifiers.new('arm','ARMATURE');md.object=arm;return o
def tube(pts,r,name='t',seg=8,closed=False):
    """list of polylines -> one mesh of round tubes; r scalar or per line"""
    bm=bmesh.new()
    for k,P in enumerate(pts):
        P=[Vector(p) for p in P];rr=r[k] if isinstance(r,(list,tuple)) else r
        rings=[];up=None
        for i,p in enumerate(P):
            t=((P[min(i+1,len(P)-1)]-P[max(i-1,0)]) if not closed else (P[(i+1)%len(P)]-P[i-1])).normalized()
            if up is None: up=t.orthogonal().normalized()
            up=(up-t*up.dot(t)).normalized();s=t.cross(up)
            rings.append([bm.verts.new(p+(up*math.cos(a)+s*math.sin(a))*rr) for a in [2*math.pi*j/seg for j in range(seg)]])
        n=len(rings)
        for i in range(n if closed else n-1):
            A_,B_=rings[i],rings[(i+1)%n]
            for j in range(seg): bm.faces.new((A_[j],A_[(j+1)%seg],B_[(j+1)%seg],B_[j]))
        if not closed: bm.faces.new(rings[0][::-1]);bm.faces.new(rings[-1])
    me=bpy.data.meshes.new(name);bm.to_mesh(me);bm.free();smooth(me);return bpy.data.objects.new(name,me)
def grid(fn,nu,nv,name,thick=0,mats=()):
    vs=[fn(i/(nu-1),j/(nv-1)) for j in range(nv) for i in range(nu)]
    fs=[(j*nu+i,j*nu+i+1,(j+1)*nu+i+1,(j+1)*nu+i) for j in range(nv-1) for i in range(nu-1)]
    me=bpy.data.meshes.new(name);me.from_pydata(vs,[],fs);me.update();smooth(me);o=bpy.data.objects.new(name,me)
    if thick:
        s=o.modifiers.new('s','SOLIDIFY');s.thickness=thick;s.offset=1
    return o
def box(sx,sy,sz,name,bev=.004,loc=(0,0,0)):
    bm=bmesh.new();bmesh.ops.create_cube(bm,size=1);bmesh.ops.scale(bm,vec=(sx,sy,sz),verts=bm.verts);bmesh.ops.translate(bm,vec=loc,verts=bm.verts)
    me=bpy.data.meshes.new(name);bm.to_mesh(me);bm.free();o=bpy.data.objects.new(name,me)
    if bev:
        b=o.modifiers.new('b','BEVEL');b.width=bev;b.segments=3
    smooth(me);return o
def make_bat(col,accent):
    """blade down -Z, handle top at origin, hitting face toward -Y"""
    sec=[]
    prof=[(-.27,.018,.018,.0),(-.30,.030,.022,.0),(-.335,.054,.022,.004),(-.45,.054,.02,.012),(-.65,.054,.02,.022),(-.76,.054,.02,.020),(-.83,.052,.018,.006),(-.845,.040,.014,.002)]
    bm=bmesh.new();rings=[]
    for z,w,t,sp in prof:
        rings.append([bm.verts.new(p+(z,)) for p in [(-w,-t*.5),(-w*.5,-t*.62),(0,-t*.66),(w*.5,-t*.62),(w,-t*.5),(w,t*.4),(w*.45,t*.7+sp*.5),(0,t*.7+sp),(-w*.45,t*.7+sp*.5),(-w,t*.4)]])
    for a,b in zip(rings,rings[1:]):
        for j in range(10): bm.faces.new((a[j],b[j],b[(j+1)%10],a[(j+1)%10]))
    bm.faces.new(rings[0]);bm.faces.new(rings[-1][::-1])
    bmesh.ops.recalc_face_normals(bm,faces=bm.faces)
    me=bpy.data.meshes.new('blade');bm.to_mesh(me);bm.free();smooth(me)
    me.materials.append(mat('willow',srgb('#e2c492'),.42,.4,bump=.15,bscale=14,coat=.3));me.materials.append(mat('stk'+accent,srgb(accent),.35,.5));me.materials.append(mat('stkw',(.8,.8,.8),.35,.5))
    for p in me.polygons:
        z=p.center.z
        if -.45<z<-.335: p.material_index=1
        elif -.335<z<-.30 : p.material_index=0
    o=bpy.data.objects.new('bat',me);col.objects.link(o)
    h=tube([[(0,0,0),(0,0,-.1),(0,0,-.2),(0,0,-.29)]],.0165,'grip',12);h.data.materials.append(mat('grip'+accent,srgb(accent),.8,.2,bump=.6,bscale=150));h.parent=o;col.objects.link(h)
    return o
def make_glove(col,main,accent,side):
    """grips a handle on local Z; back of hand points +X; returns object"""
    L=[];R=[]
    for k in range(4):
        z=.033-.0225*k
        arc=[(-.012+.0345*math.cos(a),.0345*math.sin(a)*side,z) for a in [math.radians(d) for d in range(0,236,18)]]
        L.append([(.052,-.006*side,z),(.040,.012*side,z)]+arc[1:]);R.append(.0135)
    L.append([(.062,-.03*side,.045),(.035,-.040*side,.05),(.005,-.038*side,.045),(-.018,-.027*side,.035)]);R.append(.0145)
    o=tube(L,R,'glove',10);o.data.materials.append(mat('gl'+main,srgb(main),.55,.35,bump=.3,bscale=60))
    b=box(.05,.075,.10,'bk',.016,(.066,-.004*side,0));b.data.materials.append(mat('gl'+accent,srgb(accent),.5,.4));b.parent=o;col.objects.link(b)
    for k in range(3):
        c=box(.016,.066,.022,'pd',.007,(.093,-.004*side,.032-.032*k));c.data.materials.append(mat('gl'+main,srgb(main)));c.parent=o;col.objects.link(c)
    col.objects.link(o);return o
def make_helmet(arm,c,rx,main,accent,col,grille=True):
    """c: head centre (rest). Front is -Y."""
    def shell(u,v):
        th=(u-.5)*2*math.pi;ph=v*math.pi*.5
        front=max(0,math.cos(th));lo=-.045-.055*(1-front)*(1 if abs(th)>.9 else .3) if front<.55 else .035
        zc=.0;z=lo+(.1275-lo)*math.sin(ph) ;r=max(0,1-(max(z,0)/.128)**2.5)**(1/2.3)
        r=max(r,.02) if v<1 else .001
        return Vector((c.x+math.sin(th)*rx*r*(1 if z>0 else 1+z*.6),c.y-math.cos(th)*.132*r+.004,c.z+.012+z))
    o=grid(shell,41,16,'helmet',.007);o.data.materials.append(mat('hel'+main,srgb(main),.32,.5,coat=.5));col.objects.link(o);rigid(o,arm,'head')
    def peak(u,v):
        th=(u-.5)*1.9;r=1+.0*v
        return Vector((c.x+math.sin(th)*(rx+.004)*(1-.10*v),c.y-math.cos(th)*.136-.065*v*math.cos(th*.8)+.004,c.z+.055-.022*v-.018*th*th))
    p=grid(peak,21,6,'peak',.005);p.data.materials.append(mat('hel'+main,srgb(main)));col.objects.link(p);rigid(p,arm,'head')
    if grille:
        bars=[]
        for z,y in((.004,0),(-.03,.004),(-.066,.006),(-.10,.0),(-.13,-.012)):
            bars.append([(c.x+math.sin(t)*(rx+.008)*(1+.0*z),c.y-math.cos(t)*(.165+y)+.01,c.z+z+.006*math.cos(t)) for t in [math.radians(d) for d in range(-98,99,14)]])
        for x in(-.045,0,.045): bars.append([(c.x+x*1.0,c.y-.152-.005*(1-abs(x)/.045),c.z+z) for z in(.004,-.03,-.066,-.10,-.13)])
        g=tube(bars,.0028,'grille',6);g.data.materials.append(mat('steel',(.55,.56,.6),.25,.6,metal=1));col.objects.link(g);rigid(g,arm,'head')
    r=tube([[(c.x+.0,c.y-.137,c.z+.085),(c.x,c.y-.131,c.z+.095)]],.016,'badge',12);r.data.materials.append(mat('hel'+accent,srgb(accent),.4,.5,metal=.6));col.objects.link(r);rigid(r,arm,'head')
def make_cap(arm,c,rx,main,col):
    def shell(u,v):
        th=(u-.5)*2*math.pi;ph=v*math.pi*.5;z=.03+.095*math.sin(ph);r=math.cos(ph)**.75 if v<1 else .001
        return Vector((c.x+math.sin(th)*rx*r,c.y-math.cos(th)*.118*r+.006,c.z+z))
    o=grid(shell,33,10,'cap',.004);o.data.materials.append(mat('cap'+main,srgb(main),.8,.2));col.objects.link(o);rigid(o,arm,'head')
    def peak(u,v):
        th=(u-.5)*2.0;return Vector((c.x+math.sin(th)*rx*(1-.12*v),c.y-math.cos(th)*.118-.075*v*math.cos(th*.8)+.006,c.z+.034-.016*v-.014*th*th))
    p=grid(peak,17,6,'capp',.004);p.data.materials.append(mat('cap'+main,srgb(main)));col.objects.link(p);rigid(p,arm,'head')
def make_char(name,sex='male',jersey=None,trim='#f6e3d4',trouser='#6d1230',skin='#5a3523',batter=False,helmet=None,cap=None,pads='#f2e9ea',gl=('#f4eef0','#6d1230'),shoe='#f2f2f2',hair=None,height=1.84,muscle=.5,lod=1):
    col=bpy.data.collections.new(name);bpy.context.scene.collection.children.link(col)
    T=target('macrodetails/caucasian-%s-young.target.gz'%sex)*.5+target('macrodetails/african-%s-young.target.gz'%sex)*.5
    T=T+target('macrodetails/universal-%s-young-averagemuscle-averageweight.target.gz'%sex)*(1-muscle)+target('macrodetails/universal-%s-young-maxmuscle-averageweight.target.gz'%sex)*muscle
    V=conv(V0+T);body=sorted({i for f,g in zip(F0,G0) if g=='body' for i in f})
    k=height/(V[body][:,2].max()-V[body][:,2].min());KR=1/k
    V=V*k;J={b:(Vector(joint(V/1,d['head'])),Vector(joint(V/1,d['tail']))) for b,d in RIG.items()}
    ground=V[body][:,2].min()
    # armature
    ad=bpy.data.armatures.new(name);arm=bpy.data.objects.new(name,ad);col.objects.link(arm)
    bpy.context.view_layer.objects.active=arm;bpy.ops.object.mode_set(mode='EDIT')
    for b,(h,t) in J.items():
        e=ad.edit_bones.new(b);e.head=h;e.tail=t if (t-h).length>1e-4 else h+Vector((0,0,.05));e.roll=RIG[b]['roll']
    for b,d in RIG.items():
        if d['parent']: ad.edit_bones[b].parent=ad.edit_bones[d['parent']]
    bpy.ops.object.mode_set(mode='OBJECT')
    for p in arm.pose.bones:p.rotation_mode='QUATERNION'
    arm['ground']=ground;arm.hide_render=True
    def finish(o,m,sub=1,thick=0):
        o.data.materials.clear();o.data.materials.append(m);col.objects.link(o)
        me=o.data
        if 'rest' not in me.attributes:
            a=me.attributes.new('rest','FLOAT_VECTOR','POINT');co=np.empty(len(me.vertices)*3,np.float32);me.vertices.foreach_get('co',co);a.data.foreach_set('vector',co*KR)
        md=o.modifiers.new('arm','ARMATURE');md.object=arm
        if thick:
            s=o.modifiers.new('th','SOLIDIFY');s.thickness=thick;s.offset=1
        if sub*lod: 
            s=o.modifiers.new('ss','SUBSURF');s.levels=s.render_levels=sub
        return o
    # body: head/neck + forearms/hands
    elbow={s:J['lowerarm_'+s][0] for s in'lr'};sh={s:J['upperarm_'+s][0] for s in'lr'};wr={s:J['hand_'+s][0] for s in'lr'}
    def armt(p,s): d=elbow[s]-sh[s];return (Vector(p)-sh[s]).dot(d)/d.length_squared
    bw={}
    for b,l in W.items():
        for i,w in l: bw.setdefault(i,[]).append((w,b))
    dom={i:max(l)[1] for i,l in bw.items()}
    hz=J['neck_01'][0].z
    def keep(f):
        p=V[f].mean(0);b=dom.get(f[0],'')
        if b in('head','neck_01'): return True
        if b.startswith('spine_03') or b.startswith('clav'): return p[2]>hz-.055*k and abs(p[0])<.11*k
        if b.startswith('upperarm'): return armt(p,b[-1])>.45
        if b.startswith('lowerarm'): return True
        if b.startswith('hand') or b[:5] in('thumb','index','middl','ring_','pinky'): return not batter
        return False
    bf=[f for f,g in zip(F0,G0) if g=='body']
    sk=mat('skin'+skin,srgb(skin),.6,.25,bump=.04,bscale=90,sss=.06)
    finish(sub_mesh(V,[f for f in bf if keep(f)],'skin',W),sk,1)
    ey=sub_mesh(V,[f for f,g in zip(F0,G0) if g in('helper-l-eye','helper-r-eye')],'eyes',W);ey.vertex_groups.clear();ey.data.materials.append(mat('eye',(.03,.02,.015),.1,.6));col.objects.link(ey);rigid(ey,arm,'head')
    # garments from the tights helper
    tf=[f for f,g in zip(F0,G0) if g=='helper-tights'];tv=sorted({i for f in tf for i in f})
    waist=J['pelvis'][0].z+.0
    def garment(nm,sel,grow,cuts,it,post=None):
        o=sub_mesh(V,[f for f in tf if sel(f)],nm,W);bm=bmesh.new();bm.from_mesh(o.data)
        for co,no in cuts: 
            bmesh.ops.bisect_plane(bm,geom=bm.verts[:]+bm.edges[:]+bm.faces[:],plane_co=co,plane_no=no,clear_outer=True) if not callable(co) else co(bm)
        bmesh.ops.subdivide_edges(bm,edges=bm.edges[:],cuts=1,use_grid_fill=True)
        bm.normal_update()
        for v in bm.verts: v.co+=v.normal*grow(v.co)
        for _ in range(it): bmesh.ops.smooth_vert(bm,verts=[v for v in bm.verts if not v.is_boundary],factor=.5,use_axis_x=True,use_axis_y=True,use_axis_z=True)
        if post: post(bm)
        bm.to_mesh(o.data);bm.free();smooth(o.data);return o
    def cutarm(t):
        def f(bm):
            for s,sg in(('l',1),('r',-1)):
                d=(elbow[s]-sh[s]);co=sh[s]+d*t;g=[x for x in bm.faces if x.calc_center_median().x*sg>sh[s].x*sg and armt(x.calc_center_median(),s)>.2]
                gg=list({v for x in g for v in x.verts})+list({e for x in g for e in x.edges})+g
                bmesh.ops.bisect_plane(bm,geom=gg,plane_co=co,plane_no=d.normalized(),clear_outer=True)
        return f
    hem=J['thigh_l'][0].z-.035*k
    def post(bm):
        for v in bm.verts:
            z=v.co.z;side=None
            for s,sg in(('l',1),('r',-1)):
                t=armt(v.co,s)
                if v.co.x*sg>sh[s].x*sg-.01 and t>.15: side=(s,t)
            if side:
                s,t=side;d=(elbow[s]-sh[s]);ax=sh[s]+d*t;v.co=ax+(v.co-ax)*(1+.30*min(1,(t-.15)/.6))
            else:
                q=min(1,max(0,(J['spine_03'][0].z+.10*k-z)/(.25*k)));v.co.x*=1+.10*q;v.co.y=J['spine_02'][0].y+(v.co.y-J['spine_02'][0].y)*(1+.16*q)
    def jsel(f):
        return not any(dom.get(i,'')[:5] in('calf_','foot_','ball_') for i in f) and V[f][:,2].max()>hem-.06
    j=garment('jersey',jsel,lambda c:.014*k,[(Vector((0,0,hem)),Vector((0,0,-1))),(cutarm(.80),None)],4,post)
    # attributes: back flag + trims
    me=j.data;me.update();ib=me.attributes.new('isback','FLOAT','POINT');tr=me.attributes.new('trim','FLOAT','POINT')
    nrm=[v.normal.copy() for v in me.vertices]
    for i,v in enumerate(me.vertices):
        ib.data[i].value=1.0 if nrm[i].y>0 else 0.0
        s='l' if v.co.x>0 else 'r';t=armt(v.co,s);tr.data[i].value=1.0 if (t>.735 and abs(v.co.x)>abs(sh[s].x)) or (Vector((v.co.x,v.co.y-J['neck_01'][0].y))).length<.073*k and v.co.z>hz-.05*k else 0
    jm=bpy.data.materials.get('J_'+jersey[0]) or jersey_mat(*jersey,trim)
    gi={g.index:g.name for g in j.vertex_groups}
    pg=j.vertex_groups.get('pelvis') or j.vertex_groups.new(name='pelvis')
    for v in me.vertices:
        mv=0
        for g in v.groups:
            if gi.get(g.group,'').startswith('thigh'): mv+=g.weight*.7;g.weight*=.3
        if mv: pg.add([v.index],mv,'ADD')
    finish(j,jm,1,.004)
    def psel(f): return not any(dom.get(i,'')[:5] in('lower','upper','hand_','clavi','spine') and V[i][2]>waist+.12*k for i in f) and V[f][:,2].min()<waist+.10*k and not any(dom.get(i,'')[:5] in('lower','upper','hand_') for i in f)
    ank=J['foot_l'][0].z
    def ppost(bm):
        for v in bm.verts:
            s='l' if v.co.x>0 else 'r';kn=J['calf_'+s][0];an=J['foot_'+s][0]
            if v.co.z<kn.z+.12:
                t=(kn.z-v.co.z)/(kn.z-an.z);a=kn.lerp(an,t);q=min(1,max(0,t+.25)/.8);g=1+(.22 if not batter else .05)*q;v.co.x=a.x+(v.co.x-a.x)*g;v.co.y=a.y+(v.co.y-a.y)*g
    p=garment('trousers',psel,lambda c:(.016 if c.z<hem-.05 else .003)*k,[(Vector((0,0,ank-.01)),Vector((0,0,-1)))],3,ppost)
    finish(p,cloth_mat('tr'+trouser,srgb(trouser)),1)
    # shoes: hull of the foot
    for s in'lr':
        ix=[i for i in body if dom.get(i,'') in('foot_'+s,'ball_'+s) and V[i][2]<ank+.035*k]
        bm=bmesh.new()
        for i in ix:bm.verts.new(tuple(V[i]))
        r=bmesh.ops.convex_hull(bm,input=bm.verts);bmesh.ops.delete(bm,geom=[x for x in r['geom_interior'] if isinstance(x,bmesh.types.BMVert)],context='VERTS')
        cy=sum(v.co.y for v in bm.verts)/len(bm.verts);cx=sum(v.co.x for v in bm.verts)/len(bm.verts)
        for v in bm.verts:v.co=Vector((cx+(v.co.x-cx)*1.10,cy+(v.co.y-cy)*1.07,max(ground,v.co.z+.006)))
        me=bpy.data.meshes.new('shoe');bm.to_mesh(me);bm.free();o=bpy.data.objects.new('shoe_'+s,me);col.objects.link(o)
        rm=o.modifiers.new('r','REMESH');rm.mode='VOXEL';rm.voxel_size=.012;rm.use_smooth_shade=True;sm=o.modifiers.new('s','SMOOTH');sm.iterations=4
        dg=bpy.context.evaluated_depsgraph_get();dg.update();m2=bpy.data.meshes.new_from_object(o.evaluated_get(dg));o.modifiers.clear();o.data=m2
        m2.materials.append(mat('shoe'+shoe,srgb(shoe),.45,.4));m2.materials.append(mat('sole'+trouser,srgb(trouser),.5,.4))
        for q in m2.polygons:q.material_index=1 if q.center.z<ground+.022 else 0
        smooth(m2);rigid(o,arm,'foot_'+s)
    hv=V[[i for i in body if dom.get(i)=='head']];c=Vector(((hv[:,0].min()+hv[:,0].max())/2,(hv[:,1].min()+hv[:,1].max())/2+.0,hv[:,2].max()-.125));rx=(hv[:,0].max()-hv[:,0].min())/2
    if helmet: make_helmet(arm,c,rx+.012,helmet[0],helmet[1],col)
    elif cap: make_cap(arm,c,rx*.98,cap,col)
    if hair:
        # cropped hair shell / tied back braids
        hm=mat('hair'+hair[0],srgb(hair[0]),.6,.3,bump=.8,bscale=120)
        sel=[f for f in bf if dom.get(f[0])=='head' and (V[f].mean(0)[2]>c.z+.045 or (V[f].mean(0)[1]>c.y+.02 and V[f].mean(0)[2]>c.z-.05))]
        V2=V.copy();o=sub_mesh(V2,sel,'hair',W);o.data.update()
        for v in o.data.vertices:v.co+=v.normal*.008
        finish(o,hm,1)
        if len(hair)>1:
            for x in(-.03,-.01,.012,.032):
                pts=[(c.x+x*.5,c.y+.095,c.z+.01),(c.x+x,c.y+.125,c.z-.04),(c.x+x*1.3,c.y+.122,c.z-.10),(c.x+x*1.5,c.y+.118,c.z-.17),(c.x+x*1.5,c.y+.12,c.z-.24)]
                o=tube([pts],.011,'braid',8);o.data.materials.append(hm);col.objects.link(o);rigid(o,arm,'head')
    gear={}
    if batter:
        for s in'lr':
            kn=J['calf_'+s][0];an=J['foot_'+s][0];ax=(an-kn);ln=ax.length
            def pad(u,v,kn=kn,ax=ax,ln=ln):
                th=(u-.5)*2*1.45;z=.17-(.17+.90*ln)*v;ctr=kn+ax.normalized()*(-z)
                rb=.088+.012*math.exp(-((z)/.07)**2)-.018*max(0,v-.5);rb+=.006*abs(math.cos(th*4.2)) if z<.0 else .004*abs(math.cos(z*70))
                w=1-.25*max(0,(z-.08)/.09)
                return Vector((ctr.x+math.sin(th*w)*rb*.95,ctr.y-math.cos(th*w)*rb*1.05-.012,ctr.z))
            o=grid(pad,49,40,'pad_'+s,.022);o.data.materials.append(mat('pad'+pads,srgb(pads),.55,.35));o.data.materials.append(mat('padk'+gl[1],srgb(gl[1]),.5,.35))
            for q in o.data.polygons:
                z=(kn.z-q.center.z)
                if -.06<z<-.045 or .06<z<.075 or z<-.155: q.material_index=1
            col.objects.link(o);rigid(o,arm,'calf_'+s)
            st=[]
            for z in(.07,.19,.31): 
                ctr=kn+ax.normalized()*z;st.append([(ctr.x+math.cos(a)*.077,ctr.y+math.sin(a)*.085,ctr.z) for a in [math.radians(d) for d in range(-20,201,20)]])
            o=tube(st,.008,'straps',6);o.data.materials.append(mat('padk'+gl[1],srgb(gl[1])));col.objects.link(o);rigid(o,arm,'calf_'+s)
            # cuff on the forearm
            e,w=elbow[s],wr[s];d=(w-e).normalized();pts=[w-d*.085,w-d*.05,w-d*.01,w+d*.02]
            o=tube([pts],.043,'cuff',14);o.data.materials.append(mat('gl'+gl[0],srgb(gl[0]),.55,.35));col.objects.link(o);rigid(o,arm,'lowerarm_'+s)
        gear['bat']=make_bat(col,gl[1]);gear['gl']={s:make_glove(col,gl[0],gl[1],1 if s=='r' else -1) for s in'lr'}
    for o in col.objects:
        if any(m.type=='ARMATURE' for m in o.modifiers): o.parent=arm
    return dict(name=name,col=col,arm=arm,J=J,ground=ground,k=k,**gear)
K=os.path.dirname(os.path.abspath(__file__))+'/'
def cast(which):
    lrj=dict(trouser='#6d1230',trim='#f6e3d4')
    vim=dict(trouser='#1a2a52',trim='#182a55')
    D=dict(
     sammy=lambda:make_char('sammy',jersey=('sammy',K+'lrj_front.png',K+'sammy_back.png'),skin='#4a2a1b',batter=True,helmet=('#6d1230','#e8b64c'),height=1.95,muscle=.7,**lrj),
     nortje=lambda:make_char('nortje',jersey=('nortje',K+'lrj_front.png',K+'nortje_back.png'),skin='#c68f70',batter=True,helmet=('#6d1230','#e8b64c'),height=1.88,muscle=.5,**lrj),
     taylor=lambda:make_char('taylor','female',jersey=('taylor',K+'vim_front.png',K+'taylor_back.png'),skin='#5a3422',hair=('#2a0d10','braids'),height=1.74,muscle=.6,**vim),
     field=lambda:make_char('field',jersey=('field',K+'vim_front.png',K+'vim_back.png'),skin='#7a4a32',cap='#182a55',height=1.8,**vim),
     ump=lambda:make_char('ump',jersey=('ump',K+'ump.png',K+'ump.png'),skin='#8a5a40',cap='#e9ecf2',height=1.8,trouser='#14161c',trim='#10131a'),
     mate=lambda:make_char('mate',jersey=('mate',K+'lrj_front.png',K+'nortje_back.png'),skin='#7a4a32',hair=('#15100d',),height=1.82,**lrj),
    )
    return {w:D[w]() for w in which}
