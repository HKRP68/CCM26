import bpy,bmesh,math,random,numpy as np
from mathutils import Vector,Matrix
from char import mat,srgb,link,grid,box,tube,smooth,cast,K as KD
import anim as A
EX,EY=1.0,1.06
SCREEN=['scr_23.png']
def ell(r,a): return r*math.sin(a)*EX,-r*math.cos(a)*EY
def img_emit(name,f,strength,scale=None):
    m=bpy.data.materials.new(name);m.use_nodes=True;n=m.node_tree.nodes;L=m.node_tree.links.new;n.clear()
    t=n.new('ShaderNodeTexImage');t.image=bpy.data.images.load(f);e=n.new('ShaderNodeEmission');o=n.new('ShaderNodeOutputMaterial');e.inputs[1].default_value=strength
    L(t.outputs[0],e.inputs[0]);L(e.outputs[0],o.inputs[0]);m.cycles.emission_sampling='NONE'
    return m,e
def emat(name,c,s):
    m=bpy.data.materials.new(name);m.use_nodes=True;n=m.node_tree.nodes;n.clear();e=n.new('ShaderNodeEmission');e.inputs[0].default_value=(*c,1);e.inputs[1].default_value=s;o=n.new('ShaderNodeOutputMaterial');m.node_tree.links.new(e.outputs[0],o.inputs[0]);m.cycles.emission_sampling='NONE';return m,e
def grass_mat():
    m=bpy.data.materials.new('grass');m.use_nodes=True;n=m.node_tree.nodes;L=m.node_tree.links.new;b=n['Principled BSDF']
    g=n.new('ShaderNodeNewGeometry');sp=n.new('ShaderNodeSeparateXYZ');L(g.outputs['Position'],sp.inputs[0])
    w=n.new('ShaderNodeMath');w.operation='MULTIPLY';w.inputs[1].default_value=1/9.0;L(sp.outputs['Y'],w.inputs[0])
    f=n.new('ShaderNodeMath');f.operation='PINGPONG';f.inputs[1].default_value=1;L(w.outputs[0],f.inputs[0])
    r=n.new('ShaderNodeValToRGB');r.color_ramp.elements[0].position=.46;r.color_ramp.elements[1].position=.54;r.color_ramp.elements[0].color=(.020,.088,.012,1);r.color_ramp.elements[1].color=(.042,.145,.020,1);L(f.outputs[0],r.inputs[0])
    nz=n.new('ShaderNodeTexNoise');nz.inputs['Scale'].default_value=.6;nz.inputs['Detail'].default_value=8;L(g.outputs['Position'],nz.inputs['Vector'])
    mx=n.new('ShaderNodeMix');mx.data_type='RGBA';mx.blend_type='MULTIPLY';mx.inputs['Factor'].default_value=.55;L(r.outputs[0],mx.inputs['A'])
    r2=n.new('ShaderNodeValToRGB');r2.color_ramp.elements[0].color=(.45,.5,.4,1);r2.color_ramp.elements[0].position=.3;r2.color_ramp.elements[1].color=(1.3,1.25,1.1,1);r2.color_ramp.elements[1].position=.7;L(nz.outputs['Fac'],r2.inputs[0]);L(r2.outputs[0],mx.inputs['B']);L(mx.outputs['Result'],b.inputs['Base Color'])
    b.inputs['Roughness'].default_value=.75;b.inputs['Specular IOR Level'].default_value=.08
    n2=n.new('ShaderNodeTexNoise');n2.inputs['Scale'].default_value=55;n2.inputs['Detail'].default_value=3;L(g.outputs['Position'],n2.inputs['Vector'])
    bu=n.new('ShaderNodeBump');bu.inputs['Strength'].default_value=.8;bu.inputs['Distance'].default_value=.04;L(n2.outputs['Fac'],bu.inputs['Height']);L(bu.outputs[0],b.inputs['Normal']);return m
class World:
    def __init__(s,samples=8,res=(576,1024)):
        bpy.ops.wm.read_factory_settings(use_empty=True);s.sc=sc=bpy.context.scene;s.col=bpy.data.collections.new('world');sc.collection.children.link(s.col)
        sc.render.fps=24;sc.render.engine='CYCLES';c=sc.cycles;c.samples=samples;c.use_adaptive_sampling=False;c.use_denoising=True;c.denoiser='OPENIMAGEDENOISE';c.denoising_prefilter='FAST';c.denoising_quality='BALANCED'
        c.use_light_tree=False;c.max_bounces=int(__import__('os').environ.get('BN','2'));c.diffuse_bounces=1;c.glossy_bounces=1;c.transparent_max_bounces=4;c.transmission_bounces=0;c.caustics_reflective=c.caustics_refractive=False;c.sample_clamp_indirect=3;c.sample_clamp_direct=12
        sc.render.use_persistent_data=True;sc.render.use_motion_blur=True;sc.render.motion_blur_shutter=.5
        sc.render.resolution_x,sc.render.resolution_y=res;sc.view_settings.view_transform='AgX';sc.view_settings.look='AgX - Medium High Contrast'
        w=bpy.data.worlds.new('w');sc.world=w;w.use_nodes=True;n=w.node_tree.nodes;L=w.node_tree.links.new;bg=n.get('Background') or n.new('ShaderNodeBackground')
        g=n.new('ShaderNodeTexCoord');sp=n.new('ShaderNodeSeparateXYZ');L(g.outputs['Generated'],sp.inputs[0]);r=n.new('ShaderNodeValToRGB');e=r.color_ramp.elements;e[0].position=0;e[0].color=(.045,.030,.085,1);e[1].position=.55;e[1].color=(.004,.007,.022,1);L(sp.outputs['Z'],r.inputs[0]);L(r.outputs[0],bg.inputs[0]);bg.inputs[1].default_value=1.0;s.bg=bg;w.cycles.sampling_method='NONE'
        cd=bpy.data.cameras.new('cam');s.cam=bpy.data.objects.new('cam',cd);s.col.objects.link(s.cam);sc.camera=s.cam;cd.clip_end=900;cd.clip_start=.02
        s.field();s.stands();s.lights();s.ballobj()
    def add(s,o,*m):
        for x in m:o.data.materials.append(x)
        s.col.objects.link(o);return o
    def field(s):
        o=grid(lambda u,v:(*ell(.01+70*v,u*2*math.pi),0),97,12,'turf');s.add(o,grass_mat())
        pm=mat('pitch',srgb('#b39a6c'),.85,.2,bump=.5,bscale=5);s.add(box(3.05,20.9,.02,'pitch',0,(0,0,-.004)),pm)
        wl=mat('line',(.85,.85,.85),.8,.2)
        def ln(x,y,sx,sy): s.add(box(sx,sy,.004,'ln',0,(x,y,.0075)),wl)
        for k in(-1,1):
            ln(0,k*10.06,2.64,.05);ln(0,k*8.84,3.66,.05);ln(1.32,k*9.45,.05,2.44);ln(-1.32,k*9.45,.05,2.44)
            st=tube([[(x,k*10.06,0),(x,k*10.06,.35),(x,k*10.06,.711)] for x in(-.095,0,.095)],.0185,'stumps',12);s.add(st,mat('stump',srgb('#e0607f'),.4,.5))
            b=tube([[(-.1,k*10.06,.722),(0,k*10.06,.728),(.1,k*10.06,.722)]],.012,'bails',8);s.add(b,emat('bail%d'%k,(1,.25,.4),4)[0])
        # rope
        rp=[(*ell(64,a),.07) for a in np.linspace(0,2*math.pi,241)[:-1]]
        o=tube([rp],.085,'rope',6,closed=True);o.data.materials.append(mat('ropew',(.85,.85,.88),.6,.3));o.data.materials.append(mat('ropep',srgb('#e0407a'),.6,.3))
        for i,p in enumerate(o.data.polygons):p.material_index=(i//6//2)%2
        s.col.objects.link(o)
        # LED ring with uv
        N=240;vs=[];fs=[]
        for i in range(N+1):
            x,y=ell(67.2,2*math.pi*i/N);vs+=[(x,y,.05),(x,y,1.05)]
        fs=[(2*i,2*i+2,2*i+3,2*i+1) for i in range(N)];me=bpy.data.meshes.new('led');me.from_pydata(vs,[],fs);uv=me.uv_layers.new();rep=17
        for i in range(N):
            for j,(a,b) in enumerate(((0,0),(1,0),(1,1),(0,1))): uv.data[4*i+j].uv=(-(i+a)/N*rep,b)
        m,s.led=img_emit('led',KD+'led.png',1.6);s.add(bpy.data.objects.new('led',me),m)
    def stands(s):
        prof=[(69,0),(69,1.6),(92,14.5),(92,18),(90.5,18),(90.5,20.2),(112,38),(112,45),(96,47.5),(96,48.2),(114,47),(114,0)]
        vs=[];N=120
        for i in range(N):
            for r,z in prof: vs.append((*ell(r,2*math.pi*i/N),z))
        P=len(prof);fs=[];mi=[]
        for i in range(N):
            for j in range(P-1):
                fs.append((i*P+j,((i+1)%N)*P+j,((i+1)%N)*P+j+1,i*P+j+1));mi.append({1:0,5:0,7:2}.get(j,1))
        me=bpy.data.meshes.new('stands');me.from_pydata(vs,[],fs);me.polygons.foreach_set('material_index',mi);o=bpy.data.objects.new('stands',me)
        s.add(o,mat('seats',srgb('#3a1630'),.7,.3),mat('conc',(.10,.10,.125),.8,.2),mat('roof',(.16,.17,.2),.6,.3))
        s.strip,s.stripe=emat('strip',(.9,.95,1),5)
        s.add(tube([[(*ell(100,a),46.2) for a in np.linspace(0,2*math.pi,121)[:-1]]],.25,'strip',4,closed=True),s.strip)
        m,s.ribbon=img_emit('ribbon',KD+'led.png',1.3);vs=[];N=200
        for i in range(N+1):
            x,y=ell(90.4,2*math.pi*i/N);vs+=[(x,y,18.2),(x,y,20.0)]
        me=bpy.data.meshes.new('rib');me.from_pydata(vs,[],[(2*i,2*i+2,2*i+3,2*i+1) for i in range(N)]);uv=me.uv_layers.new()
        for i in range(N):
            for j,(a,b) in enumerate(((0,0),(1,0),(1,1),(0,1))): uv.data[4*i+j].uv=(-(i+a)/N*13,b)
        s.add(bpy.data.objects.new('rib',me),m)
        # big screen, +Y end
        W,H=42,23.6;me=bpy.data.meshes.new('scr');me.from_pydata([(-W/2,0,-H/2),(W/2,0,-H/2),(W/2,0,H/2),(-W/2,0,H/2)],[],[(0,1,2,3)]);uv=me.uv_layers.new()
        for i,q in enumerate(((0,0),(1,0),(1,1),(0,1))):uv.data[i].uv=q
        m,s.screen=img_emit('scr',KD+SCREEN[0],1.5);o=s.add(bpy.data.objects.new('scr',me),m);o.location=(0,99,57);o.rotation_euler=(.10,0,0)
        b=s.add(box(44,1.2,25.4,'scrb',.2),mat('blk',(.02,.02,.025),.5,.4));b.location=(0,99.8,57);b.rotation_euler=(.10,0,0)
    def lights(s):
        s.fl=[]
        steel=mat('tower',(.3,.3,.34),.5,.4,metal=.6)
        for i,(x,y) in enumerate(((-96,-92),(96,-92),(96,92),(-96,92))):
            d=Vector((-x,-y,0)).normalized();base=Vector((x,y,0))
            s.add(tube([[base,base+Vector((0,0,40)),base+Vector((0,0,74))]],.9,'tw',8),steel)
            side=d.cross(Vector((0,0,1)));bm=bmesh.new();c0=base+Vector((0,0,80))+d*1.5;up=(Vector((0,0,1))+d*.35).normalized()
            for a in range(7):
                for b in range(6):
                    bmesh.ops.create_icosphere(bm,subdivisions=1,radius=.72,matrix=Matrix.Translation(c0+side*(a-3)*2.1+up*(b-2.5)*2.1))
            me=bpy.data.meshes.new('bulbs');bm.to_mesh(me);bm.free();m,e=emat('bulb%d'%i,(.93,.97,1),60);o=s.add(bpy.data.objects.new('bulbs',me),m);o.visible_diffuse=o.visible_glossy=False
            l=bpy.data.lights.new('fl%d'%i,'SPOT');l.energy=7.2e5;l.spot_size=1.5;l.spot_blend=.6;l.shadow_soft_size=2.4;l.color=(.93,.97,1) if i%2 else (1,.95,.88)
            lo=bpy.data.objects.new('fl%d'%i,l);lo.location=c0+d*2;lo.rotation_euler=(Vector((0,0,0))-lo.location).to_track_quat('-Z','Y').to_euler();s.col.objects.link(lo);s.fl.append((l,e))
    def ballobj(s):
        bm=bmesh.new();bmesh.ops.create_uvsphere(bm,u_segments=40,v_segments=49,radius=.037);me=bpy.data.meshes.new('ball');bm.to_mesh(me);bm.free();smooth(me);me.materials.append(mat('ballw',(.86,.86,.84),.28,.5,emit=.25,coat=.5));me.materials.append(mat('seam',(.04,.06,.04),.7,.2))
        for p in me.polygons:
            if abs(p.center.z)<.0042:p.material_index=1
        s.ball=bpy.data.objects.new('ball',me);s.col.objects.link(s.ball);s.ball.rotation_mode='XYZ'
        c=bpy.data.curves.new('trail','CURVE');c.dimensions='3D';c.bevel_depth=.022;c.bevel_resolution=2;s.trailm,s.traile=emat('trailm',(1,.33,.5),7);c.materials.append(s.trailm);s.trail=None;s.trailc=c
    def fans(s,mode='idle'):
        """low-poly spectators in several poses -> hidden collection"""
        C=cast(['mate'])['mate'];r=A.Rig(C);P=dict(
          idle=dict(hl=(.24,.12,.9),hr=(-.24,.12,.9)),clap=dict(hl=(.04,.42,1.25),hr=(-.04,.42,1.25),el=(.9,0,-.5),er=(-.9,0,-.5)),
          head=dict(hl=(.11,.02,1.72),hr=(-.11,.02,1.72),el=(1,.3,.1),er=(-1,.3,.1),hd=(6,0,0)),pray=dict(hl=(.10,.20,1.36),hr=(-.10,.20,1.36),el=(.35,-.1,-1),er=(-.35,-.1,-1),hd=(12,0,0),ch=(8,0,0)),
          up=dict(hl=(.34,.06,2.08),hr=(-.34,.06,2.08),el=(1,-.1,0),er=(-1,-.1,0),hd=(-10,0,0)),up2=dict(hl=(.22,.15,2.12),hr=(-.52,.15,1.72),el=(1,-.1,0),er=(-1,-.1,-.3),hd=(-8,0,10)),fist=dict(hl=(.30,.28,1.20),hr=(-.20,.12,2.12),el=(.9,0,-.5),er=(-1,0,0),cl=(.9,),cr=(.9,)))
        M=dict(idle=['idle','clap','idle','pray'],tense=['head','pray','idle','head'],erupt=['up','up2','fist','up'])[mode]
        fc=bpy.data.collections.new('fans');dg=bpy.context.evaluated_depsgraph_get()
        sh=bpy.data.materials.new('fan');sh.use_nodes=True;n=sh.node_tree.nodes;a=n.new('ShaderNodeAttribute');a.attribute_type='INSTANCER';a.attribute_name='fcol';sh.node_tree.links.new(a.outputs['Color'],n['Principled BSDF'].inputs['Base Color']);n['Principled BSDF'].inputs['Roughness'].default_value=.8
        sk=bpy.data.materials.new('fsk');sk.use_nodes=True;n=sk.node_tree.nodes;a=n.new('ShaderNodeAttribute');a.attribute_type='INSTANCER';a.attribute_name='fskin';sk.node_tree.links.new(a.outputs['Color'],n['Principled BSDF'].inputs['Base Color'])
        tr=mat('ftr',(.03,.035,.06),.8,.2);hr=mat('fhr',(.015,.012,.01),.7,.2)
        for i,k in enumerate(M):
            r.bake(A.K(0,**P[k])[1],1);s.sc.frame_set(1);dg.update();bm=bmesh.new()
            for o in C['col'].objects:
                mi={'skin':0,'jersey':1,'trousers':2,'hair':3}.get(o.name.split('.')[0])
                if mi is None: continue
                sv=[(m,m.show_viewport) for m in o.modifiers if m.type in('SUBSURF','SOLIDIFY')]
                for m,_ in sv:m.show_viewport=False
                dm=o.modifiers.new('d','DECIMATE');dm.ratio={0:.10,1:.12,2:.07,3:.15}[mi];dg.update()
                t=bpy.data.meshes.new_from_object(o.evaluated_get(dg));o.modifiers.remove(dm)
                n0=len(bm.faces);bm.from_mesh(t);bm.faces.ensure_lookup_table()
                for f in bm.faces[n0:]:f.material_index=mi
                for m,v in sv:m.show_viewport=v
            me=bpy.data.meshes.new('fan%d'%i);bm.to_mesh(me);bm.free();[me.materials.append(x) for x in(sk,sh,tr,hr)];smooth(me);fc.objects.link(bpy.data.objects.new('fan%d'%i,me))
        for o in list(C['col'].objects): bpy.data.objects.remove(o)
        s.fanc=fc
    def crowd(s,cams,mode='idle',amp=0.0,speed=1.0,fill=.9,seed=3):
        """cams: list of (Matrix world, tan_half_x, tan_half_y) for culling"""
        s.fans(mode);rng=np.random.default_rng(seed);P=[]
        for r0,z0,r1,z1,n in((70.2,2.3,91,14.0,22),(91.8,21.3,111,37.2,20)):
            for k in range(n):
                f=k/(n-1);r=r0+(r1-r0)*f;z=z0+(z1-z0)*f-.05;m=int(2*math.pi*r*1.03/.62);a=(np.arange(m)+rng.uniform(-.2,.2,m))/m*2*math.pi
                ok=(rng.random(m)<fill)&(np.abs(((a/(2*math.pi)*36)%1)-.5)<.475);a=a[ok];P.append(np.stack([r*np.sin(a)*EX,-r*np.cos(a)*EY,np.full(a.shape,z),a],1))
        P=np.concatenate(P);keep=np.zeros(len(P),bool)
        for M,tx,ty in cams:
            q=(np.c_[P[:,:3]+[0,0,1],np.ones(len(P))]@np.array(M.inverted()).T)[:,:3];d=-q[:,2];keep|=(d>0)&(np.abs(q[:,0])<d*tx*1.06+2)&(np.abs(q[:,1])<d*ty*1.06+2)
        P=P[keep];n=len(P);print('crowd',n)
        if not n:return
        me=bpy.data.meshes.new('cp');me.from_pydata(P[:,:3].tolist(),[],[]);o=bpy.data.objects.new('crowd',me);s.col.objects.link(o)
        pal=np.array([srgb(c) for c in('#f0a9bd','#e0607f','#8d1a41','#f4d4da','#d83a6d','#6d1230','#c4101f','#ead9b4','#f2f2f2','#20305e','#d8a93a','#8a8f99')]);pw=np.array([.17,.17,.13,.11,.10,.07,.08,.04,.05,.04,.02,.02]);pw/=pw.sum()
        skp=np.array([srgb(c) for c in('#3b2116','#5a3523','#7c4b31','#a26a48','#c68f70','#e0b08f')])
        def at(nm,ty,v):
            a=me.attributes.new(nm,ty,'POINT');a.data.foreach_set('color' if 'COLOR' in ty else 'value',np.asarray(v).ravel())
        c=pal[rng.choice(len(pal),n,p=pw)]*rng.uniform(.75,1.1,(n,1));at('fcol','FLOAT_COLOR',np.c_[c,np.ones(n)].astype(np.float32));at('fskin','FLOAT_COLOR',np.c_[skp[rng.integers(0,6,n)],np.ones(n)].astype(np.float32))
        at('rz','FLOAT',(P[:,3]+math.pi+rng.normal(0,.22,n)).astype(np.float32));at('ph','FLOAT',(rng.random(n)*6.28).astype(np.float32));at('ix','INT',rng.integers(0,4,n).astype(np.int32));at('sc','FLOAT',rng.uniform(.9,1.06,n).astype(np.float32))
        ng=bpy.data.node_groups.new('crowd','GeometryNodeTree');ng.interface.new_socket('G',in_out='INPUT',socket_type='NodeSocketGeometry');ng.interface.new_socket('G',in_out='OUTPUT',socket_type='NodeSocketGeometry')
        N=ng.nodes.new;L=ng.links.new;gi=N('NodeGroupInput');go=N('NodeGroupOutput');ci=N('GeometryNodeCollectionInfo');ci.inputs[0].default_value=s.fanc;ci.inputs['Separate Children'].default_value=True;ci.inputs['Reset Children'].default_value=True
        def na(nm,t='FLOAT'):
            x=N('GeometryNodeInputNamedAttribute');x.data_type=t;x.inputs[0].default_value=nm;return x.outputs[0]
        ip=N('GeometryNodeInstanceOnPoints');ip.inputs['Pick Instance'].default_value=True;L(ci.outputs[0],ip.inputs['Instance']);L(na('ix','INT'),ip.inputs['Instance Index'])
        cx=N('ShaderNodeCombineXYZ');L(na('rz'),cx.inputs[2]);er=N('FunctionNodeEulerToRotation');L(cx.outputs[0],er.inputs[0]);L(er.outputs[0],ip.inputs['Rotation']);L(na('sc'),ip.inputs['Scale'])
        src=gi.outputs[0]
        if amp:
            v=N('ShaderNodeValue');s.ctime=v.outputs[0]
            m1=N('ShaderNodeMath');m1.operation='ADD';L(v.outputs[0],m1.inputs[0]);L(na('ph'),m1.inputs[1]);m2=N('ShaderNodeMath');m2.operation='SINE';L(m1.outputs[0],m2.inputs[0]);m3=N('ShaderNodeMath');m3.operation='ABSOLUTE';L(m2.outputs[0],m3.inputs[0]);m4=N('ShaderNodeMath');m4.operation='MULTIPLY';m4.inputs[1].default_value=amp;L(m3.outputs[0],m4.inputs[0])
            cz=N('ShaderNodeCombineXYZ');L(m4.outputs[0],cz.inputs[2]);sp=N('GeometryNodeSetPosition');L(src,sp.inputs[0]);L(cz.outputs[0],sp.inputs['Offset']);src=sp.outputs[0]
            v.outputs[0].default_value=0;v.outputs[0].keyframe_insert('default_value',frame=0);v.outputs[0].default_value=speed*400/24;v.outputs[0].keyframe_insert('default_value',frame=400)
            try:
                for cb in ng.animation_data.action.layers[0].strips[0].channelbags:
                    for fc in cb.fcurves:
                        for k in fc.keyframe_points:k.interpolation='LINEAR'
            except Exception as e: print('lin',e)
        L(src,ip.inputs['Points']);L(ip.outputs[0],go.inputs[0]);md=o.modifiers.new('g','NODES');md.node_group=ng
    def static(s,C,pose,places,name='st'):
        """freeze a posed character and place copies [(x,y,yaw)]"""
        r=A.Rig(C);r.bake(A.K(0,**pose)[1],1);s.sc.frame_set(1);dg=bpy.context.evaluated_depsgraph_get();dg.update();obs=[]
        for o in C['col'].objects:
            if o.type!='MESH':continue
            m=bpy.data.meshes.new_from_object(o.evaluated_get(dg));obs.append((m,o.matrix_world.copy()))
        for x,y,w in places:
            T=Matrix.Translation((x,y,0))@Matrix.Rotation(math.radians(w),4,'Z')
            for m,mw in obs: q=bpy.data.objects.new(name,m);q.matrix_world=T@mw;s.col.objects.link(q)
    def hide(s,C): 
        for o in C['col'].objects:o.hide_render=True
