"""Parametric one-piece shell in installed millimetres. Emit the inverted production STL."""
import json
import math
from pathlib import Path
import manifold3d as mf
import numpy as np
import trimesh

P=Path(__file__).resolve().parent
FOOT=[(-338.,-11.),(-142.,-11.),(-338.,157.),(-142.,157.)]
# z, left, front, right, back and radius. Front shoulder retreats at lens height.
OUTER=[(41.0,-347.2,-20.3,-132.8,171.5,8.4),(42.2,-348.0,-21.1,-132.0,172.3,9.2),
       (74.,-348.0,-21.1,-132.0,172.3,9.2),(89.,-346.,-14.0,-134.,170.5,10),
       (97.,-343.,-9.0,-137.,167.5,10.6),(99.,-341.4,-7.4,-138.6,165.9,10.1),
       (100.,-339.6,-5.6,-140.4,164.1,9)]
INNER=[(39.,-345.4,-18.5,-134.6,169.7,6.6),(73.5,-345.4,-18.5,-134.6,169.7,6.6),
       (88.,-343.5,-11.6,-136.5,168.,7.4),(95.4,-340.8,-7.,-139.2,165.1,8.0),
       (97.4,-338.8,-4.6,-141.2,163.1,7.6)]
VENT_BANKS=[(-294.,42.,54.,4.4,11,7.5),(-198.,81.,56.,4.4,9,7.5)]
GRIPS=[(-348.,98.,64.),(-132.,98.,64.)]
INTAKE_Y=[15.,55.,138.]
SHAPE_NAME="Ventilated loader service cover"

def rr(l,f,r,b,R,N=10):
    a=[]
    for x,y,angle in ((r-R,f+R,-90),(r-R,b-R,0),(l+R,b-R,90),(l+R,f+R,180)):
        for e in np.linspace(angle,angle+90,N+1):a.append([x+R*math.cos(math.radians(e)),y+R*math.sin(math.radians(e))])
    return np.array(a)

def loft(stations):
    v=np.vstack([np.column_stack((ring,np.full(len(ring),z))) for z,l,f,r,b,R in stations for ring in [rr(l,f,r,b,R)]])
    n=len(v)//len(stations);faces=[]
    for j in range(len(stations)-1):
        for i in range(n):
            a=j*n+i;b=j*n+(i+1)%n;faces.extend([(a,b,b+n),(a,b+n,a+n)])
    for i in range(1,n-1):faces.extend([(0,i+1,i),((len(stations)-1)*n,(len(stations)-1)*n+i,(len(stations)-1)*n+i+1)])
    return mf.Manifold(mf.Mesh(np.float32(v),np.uint32(faces)))

def box(a,b):
    return mf.Manifold.cube(np.subtract(b,a)).translate(a)

def cyl(x,y,lo,hi,r):
    return mf.Manifold.cylinder(hi-lo,r,circular_segments=72).translate((x,y,lo))

def capsule(x,y,L,W,depth):
    # Capsule with a flat run of L-W and two semicircular ends.
    R=W/2; pts=[]
    for cx,a in ((x+(L-W)/2,-90),(x-(L-W)/2,90)):
        for d in np.linspace(a,a+180,21):
            pts.append((cx+R*math.cos(math.radians(d)),y+R*math.sin(math.radians(d))))
    return mf.CrossSection([pts]).extrude(depth)

def side_slot(y,z,L,W,x):
    return capsule(y,z,L,W,12).rotate((90,0,90)).translate((x,0,0))

def build():
    sh=loft(OUTER)-loft(INNER)
    for x,y in FOOT:
        side=-346.7 if x<-240 else -133.3
        pocket=cyl(x,y,35.,38.65,3.12)
        if y>0:
            pocket=cyl(x,y,35.,38.65,3.65)
        elif x>-240:
            pocket=mf.Manifold.batch_hull([cyl(x+dx,y,35.,38.65,3.12) for dx in (-.45,.45)])
        boss=cyl(x,y,36,46,4.80)-pocket
        # This bridge is above the side stiffener and shares an extended face with the shell.
        rib=box((min(x,side),y-2.8,40.2),(max(x,side),y+2.8,46))
        # The sloping gusset grows from the wall to the boss in roof-down printing.
        topwing=box((side-1.0,y-3.4,61.5),(side+1.0,y+3.4,62.2))
        pad=cyl(x,y,45.4,46.,4.8)
        gusset=mf.Manifold.batch_hull([topwing,pad])
        sh=sh+boss+rib+gusset
    # The actual cable turnbacks cross the front and rear outside the original deck.
    # Mouths terminate downward so cables remain connected during every removal.
    sh-=box((-333,-26,35),(-296,1,90.0))
    sh-=box((-352,163,35),(-287,180,80.5))
    for cx,y0,L,W,n,pitch in VENT_BANKS:
        for i in range(n):sh-=capsule(cx,y0+(i-(n-1)/2)*pitch,L,W,12).translate((0,0,91))
    for x in (-352.,-138.):
        for y in INTAKE_Y:sh-=side_slot(y,49.5,27,4.6,x)
        sh-=side_slot(98.,64.,41.,12.,x)
    assert sh.status()==mf.Error.NoError,sh.status()
    merged=sh.to_mesh64();v=np.array(merged.vert_properties[:,:3]);f=np.array(merged.tri_verts)
    # Flat outside roof sits on the bed. Right-handed inverse puts the printed cut mesh on the deck.
    pr=v*np.array([1,-1,-1])+[240,74,100]
    model=trimesh.Trimesh(vertices=pr,faces=f,process=False)
    assert model.is_watertight and model.is_winding_consistent and model.volume>0
    model.export(P/"print/loader-cover.stl")
    area=lambda l,w:(l-w)*w+math.pi*(w/2)**2
    def area2(loop):
        v=np.asarray(loop)
        return .5*np.sum(v[:,0]*np.roll(v[:,1],-1)-v[:,1]*np.roll(v[:,0],-1))
    roof_holes=[-area2(a) for a in sh.slice(99.25).to_polygons() if area2(a)<0]
    side_holes=[]
    # Inverse of the side-cut extrusion. A planar section crosses each side wall.
    rt=sh.rotate((0,90,0))
    for loc in (-347.,-133.):
        for a in rt.slice(-loc).to_polygons():
            aa=area2(a); centre=np.mean(a,axis=0)
            if aa<0 and (abs(centre[0]-49.5)<.2 or abs(centre[0]-64)<.2):side_holes.append([abs(aa),centre[0]])
    assert len(roof_holes)==20 and len(side_holes)==8,(roof_holes,side_holes)
    j=dict(roof_true_aperture_mm2=sum(roof_holes),
           low_slots_true_aperture_mm2=sum(aa for aa,z in side_holes if abs(z-49.5)<.2),
           grip_slots_true_aperture_mm2=sum(aa for aa,z in side_holes if abs(z-64)<.2),generator="manifold3d",foot_centres_mm=FOOT,head_max_nominal_diameter_mm=5.30,
           front_left_datum_diameter_mm=6.24,front_right_slot_xy_mm=[7.14,6.24],rear_relief_diameter_mm=7.30,pocket_depth_mm=2.65,head_height_mm=1.80,
           volume_mm3=float(sh.volume()),solid_shell_mass_PETG_g_at_1_27=float(sh.volume()*.00127),
           plan_and_height_mm=np.ptp(v,axis=0).tolist(),roof_slots=sum(a[4] for a in VENT_BANKS),
           roof_nominal_open_mm2=sum(n*area(l,w) for _,_,l,w,n,_ in VENT_BANKS),
           side_low_slots=6,side_low_nominal_open_mm2=6*area(27,4.6),
           opposed_grip_slots=2,grips_nominal_open_mm2=2*area(41,12))
    (P/"review/geometry.json").write_text(json.dumps(j,indent=2)+"\n")
    print(j)
if __name__=="__main__":build()
