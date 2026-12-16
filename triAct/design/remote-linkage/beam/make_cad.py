"""Generate fitted metalwork and STEP/STL/Blender tessellations in Gemko world mm."""
from pathlib import Path
import math,json,sys
import numpy as np
import cadquery as cq
from cadquery import Vector as V
P=Path(__file__).resolve().parent;sys.path.insert(0,str(P.parents[1]));import beam_geometry as g
A=P/'cad';A.mkdir(exist_ok=True)
Y=np.array([0.,1,0]);Z=np.array([0.,0,1]);X=np.array([1.,0,0]);W=np.array([0.,g.LOWER_Y,g.LOWER_Z])
G=np.array([62.,82.,197.]);H=np.array([59.,-26.,264.]);E=np.array([*g.eye_xz(-18)])
START=g.lower_free_mm(-18);STROKE=g.selector_travel_mm(18);EYE=np.array([E[0],85.,E[1]])
def pt(a):return V(*np.asarray(a).tolist())
def box(x0,x1,y0,y1,z0,z1):return cq.Solid.makeBox(x1-x0,y1-y0,z1-z0,V(x0,y0,z0))
def cyl(o,d,r,a,b):return cq.Solid.makeCylinder(r,b-a,pt(np.asarray(o)+a*d),pt(d))
def ring(o,d,ro,ri,a,b):return cyl(o,d,ro,a,b).cut(cyl(o,d,ri,a-.05,b+.05))
def xz(points,y0,y1):return cq.Solid.extrudeLinear(cq.Wire.makePolygon([V(x,y0,z) for x,z in points]+[V(points[0][0],y0,points[0][1])]),[],V(0,y1-y0,0))
def rect_axis(o,d,s0,s1,half):
    t=X if abs(d[0])<.5 else Y;v=np.cross(d,t);o=np.asarray(o)+s0*d
    points=[pt(o+i*half*t+j*half*v) for i,j in [(-1,-1),(1,-1),(1,1),(-1,1),(-1,-1)]]
    return cq.Solid.extrudeLinear(cq.Wire.makePolygon(points),[],pt((s1-s0)*d))
def guide_block(x0,x1,v0,v1,s0,s1):
    transverse=np.cross(W,X)
    corners=[pt(G+x*X+v*transverse+s0*W) for x,v in [(x0,v0),(x1,v0),(x1,v1),(x0,v1),(x0,v0)]]
    return cq.Solid.extrudeLinear(cq.Wire.makePolygon(corners),[],pt((s1-s0)*W))
def barxz(x1,z1,x2,z2,r,y0,y1):
    ll=math.hypot(x2-x1,z2-z1);a=-(z2-z1)*r/ll;b=(x2-x1)*r/ll
    body=xz([(x1+a,z1+b),(x2+a,z2+b),(x2-a,z2-b),(x1-a,z1-b)],y0,y1)
    return body.fuse(cyl((x1,0,z1),Y,r,y0,y1),cyl((x2,0,z2),Y,r,y0,y1)).clean()
def hole(s,o,d,r,a,b):return s.cut(cyl(o,d,r,a,b))
def hexpr(o,d,af,a,b):
    t=X if abs(d[0])<.5 else Y;v=np.cross(d,t);origin=np.asarray(o)+a*d;r=af/math.sqrt(3)
    corners=[pt(origin+r*(math.cos(i*math.pi/3)*t+math.sin(i*math.pi/3)*v)) for i in range(6)]
    return cq.Solid.extrudeLinear(cq.Wire.makePolygon(corners+corners[:1]),[],pt((b-a)*d))
def screw(o,d,diam,length,head_r,head_h,af):
    # origin is head bearing plane and d points from head to tip. Shank/nominal thread major diameter representation.
    return cyl(o,d,diam/2,0,length).fuse(cyl(o,d,head_r,-head_h,0)).cut(hexpr(o,d,af,-head_h-.05,-head_h*.35)).clean()
parts=[]
def put(n,s,mat,group='fixed',grade='',step=False):
    s=s.clean();assert s.isValid() and len(s.Solids())==1,(n,s.isValid(),len(s.Solids()))
    parts.append((n,s,mat,group,grade,step));return s
AX=np.array([53.,0.,224.])
# Rear bracket anchors in a pair of bored holes through the existing retrofit crossbar.
br=box(33.7,47.2,81.5,92.4,220.0,228.0).fuse(
    barxz(43,224,53,224,4.2,88.2,92.35),cyl(AX,Y,5.6,87.78,92.4),
    barxz(39,223,40.2,201.6,3.55,81.65,85.5),barxz(40.2,201.6,62,202.,2.85,81.65,85.5),
    cyl(G,W,3.65,-3.0,15.8)).clean()
br=hole(br,AX,Y,4.001,86.8,92.7);br=hole(br,G,W,1.91,-3.4,.02)
br=br.cut(cyl(G,W,2.35,-3.3,-1.25));br=br.cut(box(48,58.82,74,81.8,187.,204.));
relief=ring(AX,Y,8.,4.72,87.15,92.4).intersect(box(56.1,63.,87.,92.5,215.8,223.1));br=br.cut(relief)
br=hole(br,G,W,.46,-.01,16.3);br=br.cut(rect_axis(G,W,1.05,16.2,1.35))
for x in (37,44):br=hole(br,(x,0,224),Y,1.51,81.4,88.4)
# Two radial M2 screws seat the permanent outer tube in its gland; major-dia engagement envelopes.
def setscrew(o,d,L):
    return cyl(o,d,1,0,L).cut(hexpr(o,d,.9,-.03,.85))
# Lower socket retains the formed tube by a close bonded lap plus radial keeper.
seat=G-1.55*W+np.array([3.65,0,0]);br=hole(br,seat,-X,1.01,-.15,1.94)
put('Rear gland M2 keeper',setscrew(seat,-X,1.86),'steel',grade='M2 flat-point retention after bonding the housing into the ferrule')
# Adjustable opposed hard stops act on the lower crosshead, leaving the head and ocular workspace unaffected.
smin=g.lower_free_mm(18.);smax=g.lower_free_mm(-18.);offset=6.55
br=br.fuse(guide_block(2.4,11.4,-1.8,1.8,10.5,13.35),
    guide_block(9.2,11.5,-1.8,1.8,10.5,34.2),guide_block(4.35,10.55,-2.05,2.05,10.0,13.8),
    guide_block(4.35,10.55,-2.05,2.05,30.0,34.2)).clean()
for name,tip,sign in [('Ocular',smax+.7+.18,-1),('Camera',smin-.7-.18,1)]:
    origin=G+offset*X+tip*W;axis=sign*W
    if sign>0:a,b=10.0-.05,13.8+.05
    else:a,b=30.0-.05,34.2+.05
    br=hole(br,G+offset*X,W,1.015,a,b)
    # Flat-point threaded adjuster ends at the physical limit. Socket is at the outer end.
    screw_body=cyl(origin,axis,1.0,-9.,0.).cut(hexpr(origin,axis,.9,-9.04,-8.05))
    put('Overtravel M2 adjuster '+name,screw_body,'steel',grade='M2×9 flat-tipped steel adjuster, removable threadlocker')
put('B01 Rear bearing and cable bracket',br,'graphite',grade='6061-T6, square guide broached or wire cut',step=True)
for x in (37,44):put('Bar M3 screw '+str(x),screw((x,74.5,224),Y,3,12,2.75,3,2.5),'steel',grade='M3x12 ISO 4762')
# Two-sided stand clamp. Both pads sit on the original cast side flats at Z194.
right=box(28.78,34.5,34.0,82.0,189.4,201.2).fuse(
    box(31.5,46.5,74.5,81.5,193.2,227.8)).clean()
left=box(-34.5,-28.78,34.,82.,189.4,201.2)
for x in (37,44):right=hole(right,(x,0,224),Y,1.65,74.3,81.7)
for y in (37.,79.):
    for which in ('left','right'):
        if which=='left':left=hole(left,(0,y,194),X,1.72,-34.7,-28.5)
        else:right=hole(right,(0,y,194),X,1.72,28.5,46.7)
    stud=cyl((0,y,194),X,1.495,-39.,50.8 if y>70. else 39.)
    put('Stand M3 tie '+str(y),stud,'steel',grade='M3 stainless threaded rod, cut to installed length')
    face=46.5 if y>70. else 34.5
    right=right.cut(hexpr((face,y,194),X,5.62,-2.7,.14))
    nut=hexpr((face,y,194),X,5.5,-2.7,-.3).cut(cyl((face,y,194),X,1.505,-2.9,-.1))
    put('Stand nut captive '+str(y),nut,'steel',grade='M3 nut, 5.62 AF antirotation recess in right jaw')
    for side,face in [('left',-34.5)]:
        sign=-1 if side=='left' else 1;origin=np.array([face,y,194]);direct=sign*X
        put('Stand washer '+side+str(y),ring(origin,direct,3.1,1.62,0,.48),'steel',grade='M3 6.2 OD washer')
        nut=hexpr(origin,direct,5.5,.48,2.88).cut(cyl(origin,direct,1.505,.3,3.1))
        put('Stand nut '+side+str(y),nut,'steel',grade='M3 hex nut; prevailing torque or threadlock after setting clamp')
put('B13 Stand jaw and rear tower',right,'graphite',grade='6061-T6 one-piece jaw and tower; no drilling in instrument',step=True)
put('B14 Stand opposing jaw',left,'graphite',grade='6061-T6',step=True)
for side in [-1,1]:
    xx=sorted([28.*side,28.78*side])
    put('Stand pad '+str(side),box(*xx,51.,66.5,194.65,200.75),'rubber',grade='0.80 mm resilient nonmarking polyurethane, 0.78 mm installed model')
# Retained flanged bearing, closed axial stack. Flange faces toward +Y.
bearing=ring(AX,Y,4.,3.021,87.4,92.4).fuse(ring(AX,Y,6,3.021,92.4,93.4))
put('GFM-0608-06 installed bush',bearing,'bronze',grade='igus iglide GFM-0608-06; dimensions after press')
# One-piece shaft plus output drum; D flat from −Y face through crank.
shaft=cyl(AX,Y,2.992,83.72,93.54).fuse(cyl(AX,Y,4.35,93.54,94.37),cyl(AX,Y,8.00,94.37,105.30)).clean()
shaft=shaft.cut(box(55.15,57,83.55,87.27,219,229));shaft=hole(shaft,AX,Y,1.01,83.55,88.95)
put('B02 Shaft and grip drum',shaft,'steel','rotor','303/17-4, Ø5.984 ground journal',True)
# Crank and tangentially captive shoulder pin. Counterbored cap screw holds the keyed crank on shaft.
crank=barxz(53,224,E[0],E[1],1.52,83.65,86.28).fuse(cyl(AX,Y,4.1,83.65,87.18))
bore=cyl(AX,Y,3.025,83.5,87.35).cut(box(55.185,57,83.4,87.45,219,229))
crank=crank.cut(bore);crank=hole(crank,(E[0],0,E[1]),Y,1.01,83.5,87.4)
put('B03 D-crank',crank,'silver','rotor','7075-T6; ream D, tapped M2 offset 11.4',True)
put('Axial M2 low head',screw((53,83.65,224),Y,2,5,3.5,1.55,1.3),'steel','rotor','Ø7 low-profile retaining head over Ø6 D journal')
pin_origin=(E[0],0,E[1])
pin=cyl(pin_origin,Y,1.,83.92,86.28).fuse(cyl(pin_origin,Y,1.13,86.28,92.63),cyl(pin_origin,Y,1.55,92.63,93.10)).clean()
pin=pin.cut(hexpr(pin_origin,Y,1.,92.45,93.25))
put('B04 M2 threaded follower shoulder',pin,'steel','rotor','Ø2.26x5.45 shoulder, slim captive head',True)
# Crosshead, horizontal slot. The whole square stem moves along the lower sheath tangent.
lc=G+START*W;lower=barxz(59.16,lc[2],63.94,lc[2],2.06,lc[1]-1.05,lc[1]+1.05)
slot=barxz(59.16,lc[2],63.94,lc[2],1.23,lc[1]-1.3,lc[1]+1.3)
lower=lower.cut(slot).fuse(rect_axis(G,W,START-17,START-1.75,1.24)).cut(slot).clean()
lower=lower.fuse(guide_block(3.38,7.7,-.79,.79,START-.7,START+.7)).clean()
lower=hole(lower,G,W,.25,START-17.1,START-13.5);lower=hole(lower,G,W,.27,START-17.1,START-16.1)
put('B05 Lower square slotted plunger',lower,'silver','lower','303 stainless, Ø0.54×3.5 crimp socket',True)
# Kept physical photo-port clamp is a two-piece collar, with M3 crossbolts on ±X side lugs.
O=(0,-13,0);r=ring(O,Z,18.1,15.32,286.2,291.2)
for x in (-18.45,18.45):r=r.fuse(box(x-2.85,x+2.85,-17.5,-8.5,286.2,291.2))
r=hole(r,O,Z,15.32,285,293)
front=r.intersect(box(-22,22,-38,-13.13,285,293));rear=r.intersect(box(-22,22,-12.87,8,285,293))
for x in (-18.45,18.45):
    front=hole(front,(x,0,288.7),Y,1.51,-18.,-13.05);rear=hole(rear,(x,0,288.7),Y,1.61,-13.,-8.4)
    put('Collar M3 screw '+str(x),screw((x,-8.5,288.7),-Y,3,8,2.65,2.85,2.5),'steel',grade='M3×8 socket cap')
put('B06 Photo collar front',front,'graphite',grade='6061-T6, semicircular clamp',step=True)
# Fixed arm overhangs toward the cable from the rear half. Terminal square stem is axially guided.
arm=rear.fuse(box(13.9,57.0,-12.7,-8.65,288.2,291.05),
    box(53.5,57.0,-12.45,-8.65,271.1,290.),box(53.5,59.,-27.1,-9.2,271.1,274.2),
    cyl(H,Z,3.00,0.0,11.8)).clean()
arm=hole(arm,O,Z,15.32,285.,293.);arm=hole(arm,H,Z,2.51,-.2,4.05);arm=hole(arm,(18.45,0,288.7),Y,1.61,-13.02,-8.4);arm=hole(arm,H,Z,.46,-.01,13.0);arm=arm.cut(rect_axis(H,Z,1.0,13.,1.35))
# Removable M5x0.5 gland with a 3.5 mm bonded sleeve shoulder. Flats on the nose.
sleeve=cyl(H,Z,2.37,-3.5,0).fuse(cyl(H,Z,2.49,0,3.93))
sleeve=hole(sleeve,H,Z,1.86,-3.8,.01);sleeve=hole(sleeve,H,Z,.43,-.02,1.05)
sleeve=hole(sleeve,H,Z,1.82,1.0,4.1)
sleeve=sleeve.cut(box(61.17,64.,-30,-22,260.3,263.97),box(54.,56.83,-30,-22,260.3,263.97))
put('B12 M5 fine top ferrule',sleeve,'bronze',grade='C360, M5x0.5 thread, 4.34 flats, 3.5 mm bonded socket',step=True)
# The host's original rod guides the selector. Its exterior reference is the fully drawn position.
put('B07 Photo collar and terminal arm',arm,'graphite',grade='6061-T6, square guide',step=True)
# Shim occupies the clearance between actual photo barrel and each clamp half (one split near each ear).
liner=ring(O,Z,15.32,15.0,286.25,291.15)
for tag,y0,y1 in [('Front',-33,-13.16),('Rear',-12.84,6)]:
    put('Photo sleeve '+tag,liner.intersect(box(-16,16,y0,y1,286,292)),'rubber',grade='0.32 mm protective polyurethane shim cut to fit')
# Distal vertical follower pin drives a -45° slot cut across the plate on the selector knob.
upper=rect_axis(H,Z,2.0,15.,1.24)
# Clip the four square corners at the ferrule entry. Full flats remain for the upper guide.
corner=cq.Solid.extrudeLinear(cq.Wire.makePolygon([V(59+x,-26+y,265.9) for x,y in [(0,-2.21),(2.21,0),(0,2.21),(-2.21,0),(0,-2.21)]]),[],V(0,0,13.3))
upper=upper.intersect(corner);upper=hole(upper,H,Z,.25,1.96,5.55);upper=hole(upper,H,Z,.27,1.96,2.90)
upper=upper.fuse(barxz(54.5,279.,59.,279.,1.45,-27.24,-24.76))
upper=hole(upper,(54.5,0,279.),Y,1.01,-27.5,-24.60)
put('B08 Upper square plunger',upper,'silver','upper','303 stainless, swaged socket',True)
op=(54.5,0,279.);p=cyl(op,Y,1.0,-27.,-24.76).fuse(cyl(op,Y,1.1,-24.76,-16.63),cyl(op,Y,1.8,-16.63,-15.92)).clean()
p=p.cut(hexpr(op,Y,1.0,-16.57,-15.82));put('B09 Slot rider M2 pin',p,'steel','upper','Ø2.2 shoulder',True)
# Split collar positively captures both ends of the original host knob. Two captive screws close its split.
knob=(0,-21,264.);body=cyl(knob,X,5.77,37.75,47.25).fuse(box(40.2,44.9,-29.45,-12.55,261.7,266.4))
body=hole(body,knob,X,4.95,38.87,46.13);body=hole(body,knob,X,2.38,37.55,39.0)
bottom=body.intersect(box(36,48,-32,-10,255,263.90));top=body.intersect(box(36,48,-32,-10,264.10,272))
for y in (-27.85,-14.15):
    bottom=hole(bottom,(42.5,y,0),Z,1.01,261.5,264.);top=hole(top,(42.5,y,0),Z,1.115,264.,266.6)
    put('Jaw M2 screw '+str(y),screw((42.5-STROKE,y,266.4),-Z,2,4,1.7,1.5,1.3),'steel','slide','M2×4 low socket head')
bottom=bottom.translate((-STROKE,0,0));top=top.translate((-STROKE,0,0))
put('B10 Lower selector jaw',bottom,'graphite','slide','Acetal or 6061 with soft liner',True)
end=(54.5-STROKE,279.+STROKE);blade=barxz(54.5,279.,*end,2.35,-18.95,-16.83)
blade=blade.fuse(barxz(43.-STROKE,268.,end[0]-1.1,end[1]-.4,2.18,-18.95,-16.83))
blade=blade.cut(barxz(54.68,278.82,end[0]-.18,end[1]+.18,1.195,-19.1,-16.6))
top=top.fuse(blade).clean();top=hole(top,knob,X,4.95,38.87-STROKE,46.13-STROKE)
put('B11 Upper selector jaw and cam slot',top,'graphite','slide','6061-T6; finish slot, ream and deburr',True)
# Tessellations in world-mm with no external model references. STEP is exact geometry.
cache={};manifest=[];assembly=cq.Assembly(name='AX08 linkage')
for idx,(n,s,mat,grp,grade,save) in enumerate(parts):
    vv,ff=s.tessellate(.025,.09);k=f'b{idx:02d}';cache[k+'v']=np.array([v.toTuple() for v in vv],dtype='f4');cache[k+'f']=np.array(ff,dtype='i4')
    manifest.append(dict(key=k,name=n,material=mat,motion=grp,specification=grade,volume_mm3=s.Volume()))
    assembly.add(s,name=k+' '+n)
    if save:
        cq.exporters.export(s,str(A/(n+'.step')))
        if n.startswith(('B01','B06','B07','B10','B11','B13','B14')):cq.exporters.export(s,str(A/(n+' fit.stl')),tolerance=.03,angularTolerance=.09)
np.savez_compressed(A/'parts.npz',**cache);(A/'parts.json').write_text(json.dumps(manifest,indent=2)+'\n')
assembly.save(str(A/'AX08 linkage.step'),exportType='STEP')
print('Generated',len(parts),'checked single-solid parts')
