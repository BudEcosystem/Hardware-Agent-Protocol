"""Parametric base, lid and USB cable saddle. World millimetres; plate-oriented STL."""
from pathlib import Path
import math,json
import manifold3d as mf
import numpy as np
import trimesh
from layout import P,data,xyz,interfaces
M=mf.Manifold

def box(a,b):
    return M.cube(np.subtract(b,a)).translate(a)
def cyl(x,y,z0,z1,r,n=64):
    return M.cylinder(z1-z0,r,circular_segments=n).translate((x,y,z0))
def hexagon(x,y,z0,z1,af):
    return cyl(x,y,z0,z1,af/math.sqrt(3),6)
def rr(x0,y0,x1,y1,r,z0,z1):
    pts=[]
    for x,y,ang in [(x1-r,y0+r,-90),(x1-r,y1-r,0),(x0+r,y1-r,90),(x0+r,y0+r,180)]:
        for a in np.linspace(ang,ang+90,9):
            pts.append([x+r*math.cos(math.radians(a)),y+r*math.sin(math.radians(a))])
    return mf.CrossSection([pts]).extrude(z1-z0).translate((0,0,z0))
def loft_sections(a,b):
    return M.batch_hull([a,b])
def rounded_notch(x0,x1,y,z,r):
    # Wire penetrates -X face and lifts freely out of the base.
    bottom=M.cylinder(x1-x0,r,circular_segments=64).rotate((0,90,0)).translate((x0,y,z))
    return bottom+box((x0,y-r,z),(x1,y+r,212))
LID_POSTS=[(204.0,-27.25),(291.5,45.8)]
def geometry():
    outer=rr(199.7,-32.,295.8,50.,5.6,164.6,199.0)
    base=outer-rr(202.1,-29.6,293.4,47.6,3.2,167.8,200.5)
    # Relieve both top pieces above the shared existing hub screw axis.
    relieved=cyl(200,41,167.799,210,6.65)
    base-=relieved
    # Four underside seats bring the stand-off datum down to the hub roof.
    for x,y in [(205.,-26.),(291.,-26.),(209.5,44.5),(290.5,44.5)]:base+=cyl(x,y,164.,164.8,3.25)
    # Full-length rear-left hold-down with a side registration tongue close to the shell.
    base+=rr(187.4,-.5,205,35,2.5,164.0,166.8)
    base+=rr(187.4,.5,189.75,32,1.0,159.4,165.4)
    base+=cyl(200,41,164.0,167.8,6.4)
    base+=cyl(200,41,162.95,164.3,3.05)
    base-=cyl(200,41,162,171,1.7)
    for h in ['H1','H2','H3','H4']:
        x,y,_=xyz(*data['parts'][h]['datum'])
        base+=cyl(x,y,164.6,175.4,3.8)
        base-=cyl(x,y,163,178,1.39)
        base-=hexagon(x,y,164.4,167.45,5.35)
    for x,y in LID_POSTS:
        base+=cyl(x,y,167.15,199.0,3.9)
        base-=cyl(x,y,189.,202.,1.37)
        base-=hexagon(x,y,193.45,195.85,5.30)
        # Sleeve is open toward the enclosure interior for sliding a captive hex nut.
        sgn=1 if x<240 else -1
        xx=sorted([x,x+sgn*5.0])
        base-=box((xx[0],y-2.65,193.45),(xx[1],y+2.65,195.85))
    # Bottom and side surfaces of each short support shelf remain open to a cable tie.
    for rec in interfaces()['headers'].values():
        _,y,z=rec['west_exit_xyz']
        base-=rounded_notch(197,204.2,y,z,3.5)
        shelf=rr(201.5,y-5.55,209.0,y+5.55,1.0,189.8,191.5)
        for dy in [-3.7,3.7]:
            shelf-=rr(203.0,y+dy-1.05,208.5,y+dy+1.05,.65,188.7,192.1)
        base+=shelf
    # Open restraint on the fixed base, beyond the Micro-B overmold withdrawal.
    tongue=rr(263.3,-68.0,277.7,-29.,2.6,185.25,188.10)
    for x in (266.8,274.2):
        tongue-=rr(x-1.0,-65.6,x+1.0,-60.0,.65,184.,189.)
    base+=tongue
    for x in (264.8,276.2):
        base+=loft_sections(box((x-.8,-65,185.5),(x+.8,-62.,186.7)),box((x-.8,-32.2,168.5),(x+.8,-29.8,186.7)))
    base-=box((263.8,-60.3,185.95),(277.2,-27.5,188.7))
    # Entry surrounds the cable overmold; plugs pass with the cover fitted.
    base-=box((262.5,-35.,185.25),(278.5,-27.,195.45))
    lid=loft_sections(rr(199.55,-32.15,295.95,50.15,5.8,199.05,200.6),
                      rr(200.95,-30.75,294.55,48.75,5.15,202.65,203.25))
    lid-=relieved
    for x,y in LID_POSTS:
        lid-=cyl(x,y,198.,205.,1.42)
        lid-=cyl(x,y,201.85,205.,2.65)
    # Shallow inner lips register the cover; keep the entire west cable comb clear.
    for a,b in [((227,-29.25,197.4),(252,-27.05,199.5)),((232,45.15,197.4),(263,47.3,199.5)),
                ((290.95,-12,197.4),(293.05,29,199.5))]:
        lid+=box(a,b)
    return {'objective-base':base,'objective-lid':lid}
def write():
    out={}
    for n,body in geometry().items():
        assert body.status()==mf.Error.NoError
        mesh=body.to_mesh64();v=np.array(mesh.vert_properties[:,:3]);f=np.array(mesh.tri_verts)
        mid=(v.min(0)+v.max(0))/2
        sign=np.array([1.,1.,1.]) if n=='objective-base' else np.array([1.,-1.,-1.])
        origin=np.array([mid[0],mid[1],v[:,2].min() if n=='objective-base' else v[:,2].max()])
        mesh=trimesh.Trimesh(vertices=(v-origin)*sign,faces=f,process=False)
        assert mesh.is_watertight and mesh.is_winding_consistent
        mesh.export(P/'print'/(n+'.stl'))
        out[n]=dict(origin=origin.tolist(),sign=sign.tolist(),bounds=[v.min(0).tolist(),v.max(0).tolist()],mm3=body.volume())
    (P/'review/print-datums.json').write_text(json.dumps(out,indent=2)+'\n')
if __name__=='__main__': write()
