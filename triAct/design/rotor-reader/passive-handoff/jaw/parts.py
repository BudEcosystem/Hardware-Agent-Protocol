"""JH1 passive jaw retention: machining solids at the stage handoff (frame 1)."""
from pathlib import Path
import math, json
import numpy as np
import cadquery as cq

P=Path(__file__).resolve().parent
OUT=P/'cad'
A=math.asin(2/5)
YC,ZC=-32.,178.
LX,LY,LZ=-70.,-42.,178.
X=(1,0,0)
Y=(0,1,0)

def box(x,y,z,l,w,h):
    return cq.Solid.makeBox(l,w,h,cq.Vector(x,y,z))
def cyl(x,y,z,r,l,d=X):
    return cq.Solid.makeCylinder(r,l,cq.Vector(x,y,z),cq.Vector(*d))
def joint(*args):
    s=args[0]
    for other in args[1:]:
        s=s.fuse(other)
    return s.clean()
def hole(s,x,y,z,r,l,d=X):
    return s.cut(cyl(x,y,z,r,l,d))
def at(a):
    return YC-10*math.cos(a),ZC-10*math.sin(a)
def parts():
    out={}
    def add(n,g,s):
        assert s.isValid() and len(s.Solids())==1,(n,s.isValid(),len(s.Solids()))
        out[n]=(g,s)
    # The left face is -70.0 and the right face is -68.40. The key comes
    # from the positive-X side. The returning bolt occupies its bore.
    disk=cyl(LX,YC,ZC,11.79,1.6)
    arc=[at(-A*i/28) for i in range(29)]
    for y,z in arc:
        disk=hole(disk,LX-.1,y,z,.87,1.85)
    for y,z in [arc[0],arc[-1]]:
        disk=hole(disk,LX-.1,y,z,1.565,1.85)
    # A parallel transverse arm on each disk face engages the opposite jaw.
    # The servo drives a single machined axle with opposing eccentric pins.
    disk=joint(disk,cyl(-79.15,YC,ZC,1.8,19.05),
               cyl(-73.0,YC,ZC+5,.90,4.1),cyl(-68.8,YC,ZC-5,.90,3.8))
    add('01 ported selector and eccentric axle','rotor',disk)
    # Bolt: flat, ground tip follows the station key; hardened section +/-1.46.
    add('02 captive spring bolt','plunger',joint(cyl(-90.4,LY,LZ,1.0,15.3),box(-90.50,-43.05,178.42,3.25,2.1,1.38),
                cyl(-75.5,LY,LZ,1.46,7.0),cyl(-78.7,LY,LZ,2.10,2.0)))
    # Floating collar shoulder -78.7, spring pushes +X.  Guided bolt body
    # never intrudes on eccentric yoke sweep. Two factory screws into arm.
    frame=joint(box(-84.5,-46,164.50,10.9,6.0,16.6),
                box(-85.4,-46,164.50,13.0,20.6,2.0),
                box(-77.95,-35.4,166.30,1.95,7.2,14.25),
                box(-62.8,-35.2,165.0,1.60,6.5,15.6),
                box(-82,-35,164.50,21.0,6.0,1.4))
    frame=hole(frame,-85,LY,LZ,2.35,8.45)
    frame=hole(frame,-83,LY,LZ,1.51,10.8)
    frame=hole(frame,-82,YC,ZC,1.85,22)
    frame=frame.cut(box(-73.20,-49,160.4,1.9,10.0,24.0))
    frame=frame.cut(cyl(-81.1,YC,ZC,3.35,2.5))
    frame=frame.cut(cyl(-61.10,YC,ZC,2.40,.6))
    frame=frame.cut(box(-85.5,-34.2,164.4,.82,5.4,2.4))
    for xx in (-82,-64):
        frame=hole(frame,xx,-32,163.8,1.13,3.2,(0,0,1))
    add('03 split guide and shaft bearing foot','head',frame)
    for xx in (-82.,-64.):
        add('03 M2 foot screw %d'%abs(xx),'head',joint(cyl(xx,-32,160.8,.98,5.70,(0,0,1)),
                 cyl(xx,-32,166.50,1.8,1.40,(0,0,1))))
    # The spring is shown as its wire, with linear draw captured by a shape
    # key generated on install; pitch is the actual selected working stroke.
    helix=cq.Wire.makeHelix(1.075,4.30,1.65)
    spring=cq.Workplane('XZ',origin=(1.65,0,0)).circle(.16).sweep(helix,isFrenet=True).val()
    spring=spring.rotate((0,0,0),(0,1,0),90).translate((-83.00,LY,LZ))
    add('04 compression spring 0p32 wire','spring',spring)
    cap=cyl(-85.6,LY,LZ,2.30,2.62)
    cap=hole(cap,-86,LY,LZ,1.07,4.0)
    add('04 rear threaded guide cap','head',cap)
    # Model the matched purchased horn and spline from one tooth envelope.
    # Supplier defines only Ø4.8 and 20T. Do not fabricate that mate from
    # these working-clearance tooth approximations.
    def spline(x,l,offset=0.):
        pts=[]
        for k in range(20):
            for f,r in ((-.40,2.11),(-.18,2.40),(.18,2.40),(.40,2.11)):
                a=2*math.pi*(k+f)/20
                pts.append((YC+(r+offset)*math.cos(a),ZC+(r+offset)*math.sin(a)))
        return cq.Workplane('YZ',origin=(x,0,0)).polyline(pts).close().extrude(l).val()
    horn=joint(cyl(-82.92,YC,ZC,3.16,2.46),cyl(-80.46,YC,ZC,4.03,.60))
    horn=horn.cut(spline(-83.15,2.68,.045));horn=hole(horn,-80.85,YC,ZC,1.05,1.25)
    for py in (YC-2.97,YC+2.97):horn=hole(horn,-80.64,py,ZC,.62,1.0)
    add('05 purchased twenty tooth horn witness','rotor',horn)
    adapter=joint(cyl(-79.84,YC,ZC,4.03,1.23),cyl(-78.78,YC,ZC,2.0,.52))
    for py in (YC-2.97,YC+2.97):adapter=joint(adapter,cyl(-80.40,py,ZC,.57,.67))
    add('05 dual dog flange machined on axle','rotor',adapter)
    # Two fork followers have Z slots and no longitudinal freedom. Their
    # outboard shoes seat on the original guide shuttles.
    for sign,g,xx in [(-1,'near',-72.9),(1,'far',-67.55)]:
        midz=ZC+(-sign)*5; tipy=YC+sign*14.3
        lo=min(YC,tipy)-1.45
        # Sidewall along the rail is above the cantilever and joining screws.
        b=joint(box(xx,lo,midz-1.9,1.25,abs(tipy-YC)+2.9,3.8),
                box(xx,tipy-1.45,160.74,1.25,2.9,midz-160.70),
                box(xx,tipy-1.45,161.05,-41.65-xx,2.90,1.55),
                box(-45.80,tipy-1.2,160.75,4.10,2.4,.50))
        if g=='far':
            b=joint(b,cyl(-63.6,tipy,162.52,1.35,.78,(0,0,1)),
                    cyl(-63.6,tipy,163.23,.775,.91,(0,0,1)),
                    cyl(-63.6,tipy,164.06,.775,.03,(0,0,1)))
            b=hole(b,-63.6,tipy,162.34,.395,2.05,(0,0,1))
            cap=joint(cyl(-63.6,tipy,162.64,.49,1.46,(0,0,1)),cyl(-63.6,tipy,164.10,1.08,.49,(0,0,1)))
            cap=cap.cut(box(-64.76,tipy-.12,164.39,2.32,.24,.32))
            add('06 M1 slotted gate output retainer',g,cap)
        # Travel eccentric z decreases/increases by 0.42 mm at endpoint.
        for zz in np.linspace(midz-.50,midz+.50,6):
            b=hole(b,xx-.10,YC,float(zz),.96,1.55)
        for px in (-44.8,-42.6):
            b=hole(b,px,tipy,160.45,.73,2.2,(0,0,1))
        add('06 output yoke '+g,g,b)
        for i,px in enumerate((-44.8,-42.6)):
            add('06 M1p4 securing screw '+g+str(i),g,joint(cyl(px,tipy,158.77,.68,3.84,(0,0,1)),
                 cyl(px,tipy,162.60,1.03,.85,(0,0,1))))
    for sy,g in [(-1,'near'),(1,'far')]:
        def yy(rad):return YC+sy*rad
        def side(x,r1,z,dx,r2,dz):
            return box(x,min(yy(r1),yy(r2)),z,dx,abs(r2-r1),dz)
        # Ground twin lower lands lift the supported glass 0.14 mm while
        # the opposed jaws close. Entry ramps start below the receiving
        # plane; the rear spring shoe holds the glass flat on both lands.
        lip=side(-36.7,15.06,155.10,9.18,15.92,2.20)
        def section(x,l,points):
            yz=[(yy(r),z) for r,z in points]
            return cq.Workplane('YZ',origin=(x,0,0)).polyline(yz).close().extrude(l).val()
        for base,length in [(-36.70,1.80),(-28.76,1.21)]:
            land=section(base,length,[(11.03,155.18),(11.03,155.34),(11.49,155.64),(12.48,155.64),(12.75,155.32),(15.85,155.32),(15.85,155.10),(12.62,155.10),(12.38,155.42),(11.54,155.42)])
            lip=joint(lip,land)
        lip=joint(lip,side(-36.64,15.05,157.29,1.87,15.80,.09))
        add('07 ground rear and front toe insert '+g,g,lip)
        # A separately tempered spring strip, bolted to the uncut rigid jaw,
        # clears the original FD21 blades and lands directly on the glass.
        blade=section(-36.68,.82,[(11.02,156.87),(11.34,156.62),(11.60,156.46),(12.19,156.46),
             (13.03,156.82),(14.79,157.34),(15.76,157.34),(15.76,157.45),
             (14.77,157.45),(13.0,156.94),(12.18,156.57),(11.63,156.57),(11.40,156.71),(11.08,156.96)])
        add('07 upper preloaded shoe '+g,'blade_'+g,blade)
    # Key held in a proper positive shoulder in each station frame. The
    # narrow working neck permits the arc to turn while the head is behind it.
    key=joint(cyl(-71.45,LY,LZ,1.46,1.30),cyl(-70.17,LY,LZ,.65,2.65),
              cyl(-67.53,LY,LZ,1.70,12.12),cyl(-55.50,LY,LZ,2.30,1.10))
    for name,shift in [('stage',(0,0,0))]:
        add('08 fixed transfer key '+name,'fixed',key.translate(shift))
    # A reversible edge clamp attaches to the left side of the existing
    # stage at the handoff. Two toe screws lift it against the upper bar.
    stage=joint(box(-82,-65.2,142.0,2.9,10.5,15.2),
                box(-82,-65.2,155.02,13.5,10.5,2.5),
                box(-82,-65.2,141.0,11.9,10.5,2.00),
                box(-77,-65.2,157.50,19.60,3.0,22.30),
                box(-59.30,-64,176.20,3.80,23.95,3.6))
    stage=hole(stage,-60,LY,LZ,1.73,4.8)
    for yy in (-62.6,-57.3): stage=hole(stage,-72.2,yy,140.3,1.54,3.6,(0,0,1))
    add('09 left stage saddle and upright','fixed',stage)
    for i,yy in enumerate((-62.6,-57.3)):
        add('09 stage M3 toe '+str(i+1),'fixed',joint(cyl(-72.2,yy,138.2,1.48,5.77,(0,0,1)),cyl(-72.2,yy,137.1,2.45,1.1,(0,0,1))))
    # Single spring-returned station key; a six-lobe cam permanently fastened
    # to the removable cassette sets it only at an indexed support level.
    ck=joint(cyl(-151.45,-154,178,1.46,1.30),cyl(-150.17,-154,178,.65,2.65),
             cyl(-147.53,-154,178,1.70,7.69),cyl(-139.90,-154,178,2.30,1.10))
    add('08 sprung cassette transfer key','keycam',ck)
    # Positive shoulder on key is retained in the moving yoke. Adjust the
    # ground contact shoe at its right end to the actual measured transfer.
    tip=cq.Workplane('XZ',origin=(0,-164.20,0)).polyline([(-126.02,176.55),(-120.0,177.955),(-120.,178.045),(-126.02,179.45)]).close().extrude(1.60).val()
    runner=joint(box(-142.50,-165.90,176.55,2.60,13.85,2.90),
                 box(-142.50,-166.0,176.55,16.62,2.0,2.90),tip,
                 cyl(-141.8,-160.0,178,1.02,15.0))
    runner=joint(runner,cyl(-142.5,-154,178,2.35,2.60),
                 cyl(-140.25,-160.0,178,1.54,.80),
                 cyl(-130.46,-160.0,178,1.54,.65))
    runner=hole(runner,-142.7,-154,178,1.73,3.0)
    add('10 cam key carriage and hardened shoe','keycam',runner)
    foot=joint(box(-128.,-175.0,172.85,3.,7.0,10.25),
               box(-136.0,-174.50,173.0,10.85,3.0,2.65),
               box(-135.45,-174.50,173.0,4.75,16.50,6.80))
    foot=foot.cut(box(-136.,-167.15,176.10,5.9,4.4,3.95))
    foot=hole(foot,-136.,-160.,178,1.08,6.)
    for zz in (174.90,181.3):foot=hole(foot,-128.4,-171.45,zz,1.13,4.)
    add('10 guided cassette key housing','fixed',foot)
    for i,zz in enumerate((174.90,181.3)):
        add('10 housing M2 screw %d'%(i+1),'fixed',joint(cyl(-128.,-171.45,zz,.97,6.),cyl(-129.6,-171.45,zz,1.7,1.60)))
    # A compression spring behind the carriage biases the key RIGHT (+X):
    # without the magazine the traveling bolt stays in its port. A second
    # guide is the rectangular tongue in the U-shaped housing.
    spring2=cq.Wire.makeHelix(.75,3.0,1.55)
    spring2=cq.Workplane('XZ',origin=(1.55,0,0)).circle(.15).sweep(spring2,isFrenet=True).val()
    spring2=spring2.rotate((0,0,0),(0,1,0),90).translate((-145.50,-160.0,178))
    add('10 cassette key independent return spring','keyspring',spring2)
    seat=joint(box(-146.68,-173.0,173.0,11.61,2.15,2.65),
               box(-146.68,-173.0,173.0,1.14,14.55,7.0))
    add('10 spring seat brazed to fixed guide','fixed',seat)
    # Cam is one metal strip on a rigid side bracket. Its six peaks lie at
    # each shelf Z +22.00; support X is -116.00 at all intervening levels.
    # Electromechanical indexing still requires the separately proven brake.
    zs=[178+(i-4)*7.5 for i in range(1,7)]
    outline=[(-116.,zs[0]-3.68)]
    for z in zs:
        outline.extend([(-116.,z-1.46),(-120.0,z-.03),(-120.0,z+.03),(-116.,z+1.46)])
    outline.extend([(-116.,zs[-1]+3.70),(-113.8,zs[-1]+3.70),(-113.8,zs[0]-3.68)])
    cams=cq.Workplane('XZ',origin=(0,-164.05,0)).polyline(outline).close().extrude(1.9).val()
    rail=joint(cams,box(-115.9,-165.95,137.2,2.1,1.9,20.0),
               box(-115.9,-165.95,137.20,27.80,1.90,2.9),
               box(-115.9,-165.95,165.80,27.80,1.90,2.9),
               box(-97.00,-165.95,137.2,8.90,3.15,32.0))
    for xx,zz in [(-94.8,139.8),(-89.8,139.8),(-89.8,167.2)]:
        rail=hole(rail,xx,-166.2,zz,1.12,4.0,Y)
        sleeve=cyl(xx,-162.78,zz,1.59,2.60,Y)
        sleeve=hole(sleeve,xx,-162.95,zz,.82,2.9,Y)
        add('10 cheek brass M2 bush %.1f %.1f'%(abs(xx),zz),'magazine',sleeve)
        screw=joint(cyl(xx,-165.95,zz,.97,5.68,Y),cyl(xx,-167.15,zz,1.75,1.20,Y))
        add('10 cheek M2 screw %.1f %.1f'%(abs(xx),zz),'magazine',screw)
    add('10 six-lobe proof rail on removable cassette','magazine',rail)
    # Independent bistable retention survives a fully inserted station key.
    # Axially forward of the main axle, with first-article selected spring.
    yy=YC+8*math.sin(-A/2);zz=ZC-8*math.cos(-A/2)
    lever=joint(cyl(-61.05,YC,ZC,2.25,2.0),
                cq.Workplane('YZ',origin=(-61.05,0,0)).polyline(
                    [(YC-1.6,ZC),(yy-1.35,zz),(yy+1.35,zz),(YC+1.6,ZC)]).close().extrude(2.0).val(),
                cyl(-61.05,yy,zz,1.40,2.0),
                cyl(-59.15,yy,zz,.875,3.9),cyl(-55.68,yy,zz,1.30,.48))
    add('11 spring rocker and trapped stop pin','rotor',lever)
    lock=joint(box(-60.15,-24.45,164.50,2.0,2.75,32.65),
               box(-62.50,-34.0,164.50,4.35,12.3,2.0),
               box(-60.15,-33.4,195.0,2.0,11.7,2.15),
               box(-58.80,-36.7,167.85,1.15,15.0,4.9),
               box(-60.1,-33.4,195.0,2.0,2.75,2.0))
    for theta in np.linspace(0,A,35):
        cy=YC+8*math.sin(theta-A/2);cz=ZC-8*math.cos(theta-A/2)
        lock=hole(lock,-59.4,cy,cz,.897,2.8)
    add('12 bistable spring anchor and stop channel','head',lock)
    # Open-hook extension spring section at GRIP. Rotate and scale slightly
    # about the fixed eye as the other end traverses its finite arc.
    start=np.array([-56.48,yy,zz]);end=np.array([-54.49,YC,196.])
    unit=(end-start)/np.linalg.norm(end-start)
    total=np.linalg.norm(end-start)
    def v(p):return cq.Vector(*p)
    def wire_seg(p,q,r):return cq.Solid.makeCylinder(r,float(np.linalg.norm(q-p)),v(p),v(q-p))
    # Gauge drawings define terminal loop-ID and hooks; closed eyes telescope
    # over pins, retained by the shoulders.
    turns=17;w=.40
    helix=cq.Wire.makeHelix(.96,.96*turns,1.4)
    body=cq.Workplane('XZ',origin=(1.4,0,0)).circle(w/2).sweep(helix,isFrenet=True).val()
    angle=math.degrees(math.atan2(-unit[1],unit[2]))
    axis=np.cross(np.array([0.,0.,1.]),unit)
    tilt=math.degrees(math.acos(unit[2]))
    body=body.rotate((0,0,0),tuple(axis),tilt).translate(tuple(start+unit*4.9))
    eyes=[]
    for p in (start,end):
        ring=cq.Solid.makeTorus(1.18,w/2,v(p),cq.Vector(*X))
        eyes.append(ring)
    # End rings in the YZ plane connect to two long tangs.
    side=np.array([0.,unit[2],-unit[1]])
    p1=start+side*1.18;p2=end+side*1.18
    a=start+unit*4.9+np.array([1.4,0,0]);b=a+unit*(.96*turns)
    spring=joint(body,wire_seg(p1,a+.04*unit,w/2),wire_seg(b-.04*unit,p2,w/2),*eyes)
    add('13 overcenter spring two closed eyes','bias',spring)
    # Genuine manufacturer's outer size and obtained horn, with an openable
    # clamshell on the body. This support does not carry glass retention load.
    servo=box(-105.0,-38.25,171.75,22.,23.2,12.50)
    add('14 purchased servo output spline','rotor',spline(-83.0,2.18))
    add('14 FS90-C catalog case and output spline envelope','head',servo)
    cradle=joint(box(-106.15,-39.5,169.90,23.5,25.7,1.85),
                 box(-106.15,-39.5,171.70,23.5,1.25,13.1),
                 box(-106.15,-15.05,171.70,23.5,1.25,13.1),
                 box(-106.15,-39.5,184.25,2.0,25.7,1.2),
                 box(-105.4,-34.,164.5,2.7,5.0,5.6),
                 box(-87.6,-34.,164.5,2.7,5.0,5.6))
    for xx in (-104.05,-86.25):
        cradle=hole(cradle,xx,-31.7,164.1,.86,8.0,(0,0,1))
    add('14 removable servo body cradle','head',cradle)
    for xx in (-104.05,-86.25):
        add('14 M1p6 cradle screw %.2f'%abs(xx),'head',joint(
            cyl(xx,-31.7,160.7,.79,10.98,(0,0,1)),cyl(xx,-31.7,171.65,1.1,.10,(0,0,1))))
    fk='03 split guide and shaft bearing foot';lk='12 bistable spring anchor and stop channel'
    combined=joint(out[fk][1],out.pop(lk)[1])
    for xx in (-82.,-64.):
        combined=hole(combined,xx,-32,166.40,1.86,2.25,(0,0,1))
    out[fk]=('head',combined)
    rk='01 ported selector and eccentric axle';out[rk]=('rotor',joint(out[rk][1],out.pop('11 spring rocker and trapped stop pin')[1],out.pop('05 dual dog flange machined on axle')[1]))
    from instrumentation import add_parts
    add_parts(add,box,cyl,hole,joint)
    for other in ('15 stainless sensor backing and safety stops','16 near optical bridge brazed to main foot','16 far optical bridge brazed to main foot'):
        out[fk]=('head',joint(out[fk][1],out.pop(other)[1]))
    guide='10 guided cassette key housing'
    out[guide]=('fixed',joint(out[guide][1],out.pop('10 spring seat brazed to fixed guide')[1]))
    # Two non-contact readers observe the actual source key and projected
    # tail. Surface finishes/thresholds must be enrolled on real hardware.
    for mark,xx,zz in [('BOLT',-89.30,180.45),('KEY',-64.50,180.35)]:
        add('17 '+mark+' downward VCNT2020 envelope','head',box(xx-1.25,-43.,zz,2.5,2.,.80))
        add('17 '+mark+' detector card','head',box(xx-2.10,-43.7,zz+.81,4.2,3.4,.60))
        foot=joint(box(xx-2.15,-43.9,zz+1.42,4.35,3.85,1.),
                   box(xx-1.92,-45.10,zz+1.42,1.1,3.0,1.05))
        # Raise the mounts outboard of the moving service bolt and route
        # the common support back to the grounded bearing foot.
        if mark=='BOLT':
            foot=joint(foot,box(xx-1.92,-45.1,zz+1.42,13.16,1.16,1.05),
                       box(-78.30,-45.10,180.70,1.27,1.16,3.20))
        else:
            foot=joint(foot,box(-77.60,-45.1,185.70,13.4,1.16,1.05),
                       box(-78.3,-45.1,180.70,1.27,1.16,6.05),box(-65.75,-45.10,zz+1.42,1.42,1.16,4.98))
        add('17 '+mark+' detector support','head',foot)
    for keyname in ('17 BOLT detector support','17 KEY detector support'):
        out[fk]=('head',joint(out[fk][1],out.pop(keyname)[1]))
    for name,g,dx,dy in [('stage','fixed',0,0),('cassette','keycam',-80,-112)]:
        sx=-60.52 if name=='stage' else -143.73
        ring=cyl(sx,LY+dy,LZ,2.25,1.20)
        ring=hole(ring,sx-.20,LY+dy,LZ,1.708,1.70)
        add('08 thin jamb nut '+name,g,ring)
    return out

def export():
    OUT.mkdir(exist_ok=True);arr={};index={};steps=[]
    for i,(n,(g,s)) in enumerate(parts().items(),1):
        k='J%02d'%i
        v,f=s.tessellate(.025,.16)
        arr[k+'v']=np.array([p.toTuple() for p in v]);arr[k+'f']=np.array(f)
        cq.exporters.export(s,str(OUT/(k+'.step')))
        index[k]={'name':n,'group':g,'volume_mm3':s.Volume(),'step':k+'.step'}
        steps.append(s)
    expected={r['step'] for r in index.values()}
    for file in OUT.glob('J[0-9][0-9].step'):
        if file.name not in expected:file.unlink()
    from tempfile import NamedTemporaryFile
    from os import replace
    import hashlib
    with NamedTemporaryFile(dir=OUT,suffix='.npz',delete=False) as archive:
        np.savez_compressed(archive,**arr)
    digest=hashlib.sha256(Path(archive.name).read_bytes()).hexdigest()
    for row in index.values():row['mesh_sha256']=digest
    with NamedTemporaryFile(dir=OUT,mode='w',suffix='.json',delete=False) as manifest:
        manifest.write(json.dumps(index,indent=2)+'\n')
    replace(archive.name,OUT/'mesh.npz')
    replace(manifest.name,OUT/'index.json')
if __name__=='__main__':export()
