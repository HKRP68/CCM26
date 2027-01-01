from mathutils import Vector
class Path:
    """segments (t0,p0,t1,p1,g): straight line plus a gravity arc between fixed end points"""
    def __init__(s,*segs): s.s=segs
    def __call__(s,t):
        g=s.s[0] if t<=s.s[0][0] else s.s[-1]
        for q in s.s:
            if q[0]<=t<=q[2]: g=q;break
        t0,a,t1,b,G=g;u=min(max((t-t0)/(t1-t0),0),1);a=Vector(a);b=Vector(b);p=a.lerp(b,u);T=t1-t0;p.z+=.5*G*(u*T)*(T-u*T);return p
