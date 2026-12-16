"""A captured rocker lowers the six teeth under the jaws before opening the common rotor."""
import math
from parts import box,cyl,hole,union,cq
from cadquery import Vector
X,Y=-76.0,-121.
THETA=42.
WEST=-90.98
FRONT_Y=-135.55
ROCKER_Z=185.
ARM=14.25
PIVOT_X=X-ARM
NEUTRAL_PIN=178.52
DROP_FIRST=2.00
SWING=1.61
def rod(p,q,r):
    d=Vector(*q)-Vector(*p);return cq.Solid.makeCylinder(r,d.Length,Vector(*p),d.normalized())
def rotated(shape,a):return shape.rotate((X,Y,0),(X,Y,1),a)
def components():
    items={};shaft=cyl(X,Y,122.70,1.45,64.42)
    for slot in range(1,7):
        z=156+(slot-4)*7.5
        bridge=box(WEST-.30,FRONT_Y,z-1.90,.60,Y-FRONT_Y+.60,.78)
        outer=box(WEST-.30,Y-.54,z-1.90,X-WEST+.42,1.14,.78)
        flange=box(WEST-.30,Y+.16,z-1.55,X-WEST+.42,.44,1.40)
        tip=box(WEST-.30,FRONT_Y,z-1.85,.60,1.50,2.45)
        shaft=union(shaft,bridge,outer,flange,tip,cyl(X,Y,z-2.02,1.62,1.08))
    shaft=union(shaft,cyl(X,Y,ROCKER_Z+.88,3.6,.68),
                cyl(X,Y,ROCKER_Z-1.57,3.60,.68),
                cyl(X,Y,NEUTRAL_PIN,.54,3.55,(0,1,0)))
    items['FP02 swivel shaft, six stops and thrust flanges']=('rotor',shaft)
    # Bore the two ears clear of the rotating shaft. Carry the load around
    # the back of the rotor instead of crossing the six shelf-arm sweeps.
    reflect=lambda shape:shape.mirror('YZ',(-104.50,0,0))
    sleeve=cyl(X,Y,173.78,3.90,5.50).cut(cyl(X,Y,173.68,2.78,5.75))
    sections=[]
    for a in range(-6,int(THETA)+7):
        ang=math.radians(90.-a);z=NEUTRAL_PIN-DROP_FIRST-SWING*a/THETA
        u,v=math.cos(ang),math.sin(ang)
        points=[Vector(X+r*u,Y+r*v,z+d) for r,d in ((2.42,-.89),(4.15,-.89),(4.15,.89),(2.42,.89))]
        sections.append(cq.Wire.makePolygon(points+[points[0]]))
    tube=cq.Solid.makeLoft(sections,True)
    entry=box(X-.68,Y+2.46,NEUTRAL_PIN-DROP_FIRST-.58,1.36,1.78,DROP_FIRST+1.14)
    out=rotated(box(X-.68,Y+2.46,NEUTRAL_PIN-4.30,1.36,1.78,1.25),-THETA)
    sleeve=sleeve.cut(union(entry,tube,out)).clean()
    shaft_x=-133.0; column_x=-135.2
    frame=union(box(-80.40,-124.052,135.20,22.0,2.0,39.92),
                box(-80.25,-122.25,139.00,3.0,17.20,34.75),
                box(column_x,-107.40,139.0,58.0,2.00,4.0),
                box(column_x,-107.40,169.6,58.0,2.00,4.0),
                box(column_x,-119.03,124.2,2.15,13.96,50.00))
    for z in (124.20,172.00):
        ear=union(box(column_x,Y-.12,z,2.28,3.40,1.78),cyl(shaft_x,Y,z,2.55,1.78))
        frame=union(frame,hole(ear,shaft_x,Y,z-.12,1.54,2.15))
    frame=union(frame,box(column_x,-119.9,172.0,2.15,3.0,1.60),reflect(sleeve),box(shaft_x-3.61,Y-.49,173.10,.73,.98,1.42))
    frame=union(frame,box(-119.84,-123.65,172.15,2.2,18.2,2.15),
                box(-119.84,-124.10,172.20,2.2,1.76,14.14),
                cyl(-118.75,-124.10,ROCKER_Z,1.95,1.78,(0,1,0)))
    frame=hole(frame,shaft_x,Y,123.8,1.54,50.15)
    frame=hole(frame,-118.75,-124.25,ROCKER_Z,.99,2.18,(0,1,0))
    items['FP02 fixed bearing and cam frame']=('magazine',frame)
    for xx in (-76.5,-62.0):
        for z in (142.6,168.0):
            key='FP02 fixed bearing and cam frame'
            f=items[key][1]
            f=hole(f,xx,-124.16,z,1.10,2.32,(0,1,0))
            taper=cq.Solid.makeCone(1.05,1.85,.80,Vector(xx,-122.85,z),Vector(0,1,0))
            items[key]=('magazine',f.cut(taper).clean())
            head=cq.Solid.makeCone(.98,1.77,.79,Vector(xx,-122.90,z),Vector(0,1,0))
            items[f'FP02 flush M2 cheek screw {xx} {z}']=('magazine',union(cyl(xx,-127.15,z,.96,4.33,(0,1,0)),head))
    # The fork rollers bear on two annular flanges while the shaft rotates
    # beneath them. An opposite pin sits captive in a horizontal input slot.
    L=union(box(PIVOT_X-ARM-.20,Y-.72,ROCKER_Z-.78,22.38,1.44,1.56),
            box(X-8.2,Y-5.06,ROCKER_Z-.78,1.65,10.12,1.56),
            box(X-7.05,Y-5.06,ROCKER_Z-.78,7.75,1.16,1.56),
            box(X-7.05,Y+3.90,ROCKER_Z-.78,7.75,1.16,1.56),
            cyl(X,Y-4.46,ROCKER_Z,.78,2.11,(0,1,0)),cyl(X,Y+2.35,ROCKER_Z,.78,2.11,(0,1,0)),
            cyl(PIVOT_X,Y-3.50,ROCKER_Z,.93,3.68,(0,1,0)),cyl(PIVOT_X-ARM,Y-3.33,ROCKER_Z,.72,2.76,(0,1,0)))
    items['FP02 equal-arm rocker and paired thrust rollers']=('rocker',L)
    yoke=union(box(-105.12,-126.30,170.60,1.45,1.35,15.88),
               box(-106.04,-126.30,183.47,3.75,2.75,3.04))
    # Clearance slot long along X. Its center-height follows the old solenoid.
    tool=union(box(PIVOT_X-ARM-.63,Y-5.55,ROCKER_Z-.78,1.70,3.48,1.56),
               cyl(PIVOT_X-ARM-.63,Y-5.55,ROCKER_Z,.78,3.48,(0,1,0)),
               cyl(PIVOT_X-ARM+1.07,Y-5.55,ROCKER_Z,.78,3.48,(0,1,0)))
    items['FP02 captured solenoid input yoke']=('gate',yoke.cut(tool).clean())
    for k in ('FP02 swivel shaft, six stops and thrust flanges','FP02 equal-arm rocker and paired thrust rollers','FP02 captured solenoid input yoke'):
        group,part=items[k];items[k]=(group,reflect(part))
    return items
