"""Replace the AX09 card envelopes and fit the supplemental HK splices in a copy of the native tray."""
import bpy, hashlib, json, math
from mathutils import Vector
from pathlib import Path

HERE=Path(__file__).resolve().parent
BASE=HERE.parent
SOURCE=BASE.parents[1]/'design/loader-tray/review/Loader-tray.blend'
spec=json.loads((HERE/'board.json').read_text())
bpy.ops.wm.open_mainfile(filepath=str(SOURCE))
scene=bpy.context.scene
root=bpy.data.collections['Loader tray • bench assembly']
added=bpy.data.collections.new('AX09 • separately supplied pod')
root.children.link(added)
# Keep the real PCB with mounting holes and the two unchanged side-entry ports.
for o in list(root.all_objects):
    if o.name.startswith('aux ') and o.name not in ['aux PCB','aux J1 header','aux J1 plug','aux J2 header','aux J2 plug']:
        bpy.data.objects.remove(o,do_unlink=True)
def material(name,c):
    m=bpy.data.materials.new('AX09 | '+name);m.diffuse_color=(*c,1);return m
black=material('Molded body',(.07,.085,.08));steel=material('Nickel',(.44,.47,.47))
white=material('JST natural',(.80,.77,.67));amber=material('Lever',(.98,.28,.035))
warm=material('Housekeeping positive',(.58,.10,.055));grey=material('Housekeeping return',(.21,.27,.29))
shell=material('Transparent enclosure proxy',(.55,.52,.42))
deck=bpy.data.objects['Service deck']
def own(o,name,kind,m):
    for c in list(o.users_collection):c.objects.unlink(o)
    added.objects.link(o);o.name='AX09 | '+name;o['kind']=kind;o.data.materials.append(m);return o
def box(n,lo,hi,kind='part',m=black):
    ctr=(Vector(lo)+Vector(hi))/2
    bpy.ops.mesh.primitive_cube_add(size=1,location=ctr);o=bpy.context.object;o.dimensions=Vector(hi)-Vector(lo)
    bpy.ops.object.transform_apply(location=False,rotation=False,scale=True)
    return own(o,n,kind,m)
def cut(o,obj):
    md=o.modifiers.new('Machined clearance','BOOLEAN');md.object=obj;md.operation='DIFFERENCE';md.solver='EXACT'
    bpy.context.view_layer.objects.active=o;bpy.ops.object.modifier_apply(modifier=md.name)
    bpy.data.objects.remove(obj,do_unlink=True)
def tube(n,p,r,m,kind='wire'):
    # Radius at each corner is limited by both neighboring segment lengths.
    pts=[Vector(v) for v in p];out=[pts[0]]
    for a,b,c in zip(pts,pts[1:],pts[2:]):
        u=(a-b).normalized();v=(c-b).normalized()
        d=min(3.7,(a-b).length*.37,(c-b).length*.37)
        e,f=b+d*u,b+d*v
        for i in range(9):
            t=i/8;out.append((1-t)**2*e+2*t*(1-t)*b+t*t*f)
    out.append(pts[-1])
    cu=bpy.data.curves.new(n,'CURVE');cu.dimensions='3D';cu.bevel_depth=r;cu.bevel_resolution=3;cu.use_fill_caps=True
    spl=cu.splines.new('POLY');spl.points.add(len(out)-1)
    for pt,xyz in zip(spl.points,out):pt.co=(*xyz,1.)
    ob=bpy.data.objects.new(n,cu);return own(ob,n,kind,m)
def bore(x,y,d):
    bpy.ops.mesh.primitive_cylinder_add(vertices=36,radius=d/2,depth=8,location=(x,y,34))
    cut(deck,bpy.context.object)
for ref,part in spec['parts'].items():
    if ref[0]=='H' or ref in ('J1','J2'):continue
    (x1,y1),(x2,y2)=part.get('fabrication_body_mm',part['bounds'])
    l,b,r,t=-300+x1,160-y2,-300+x2,160-y1
    h={'U1':11.7,'U8':11.7,'U2':12.5,'U3':2.7,'K1':11.,'D2':2.45,'D3':2.45,'J3':6.2}.get(ref,1.75)
    z0,z1=(42.4-h,42.4) if part['back'] else (44.,44.+h)
    mo=box(ref+' '+part['value'],(l,b,z0),(r,t,z1),'board part',white if ref=='J3' else black)
    if ref=='J3':
        # Conservative mated top envelope; the six-mm axial pull prism is checked separately.
        x,y=-290.3,132.4
        box('PHR-2 two-wire plug',(x-2.05,y-1.44,z1),(x+2.05,y+1.44,52.9),'plug',white)
for ref,part in spec['parts'].items():
    for pad in part['leads']:
        x,y=pad['center']
        bpy.ops.mesh.primitive_cylinder_add(vertices=20,radius=pad['radius_mm'],depth=2.0,location=(-300+x,160-y,41.4))
        own(bpy.context.object,ref+' solder tail '+pad['pin'],'tail',steel)
# Actual WAGO 221-413 envelope, 18.7 wide × 18.6 deep × 8.3 high.
# Slots and conductors are geometry proxies; each bank is a single electrical common.
for i,(cx,name,mat) in enumerate([(-322.8,'HK12',warm),(-322.8,'HRET',grey)]):
    fy,ry,z=113.2,131.8,(36. if i==0 else 44.90)
    if i:
        box('separator between closed splice housings',(cx-9.3,fy+.1,44.32),(cx+9.3,ry-.1,44.90),'separator',white)
    case=box(name+' 221-413 body',(cx-9.35,fy,z),(cx+9.35,ry,z+8.3),'splice',shell)
    for port in (-5.8,0,5.8):
        box(name+' lever '+str(port),(cx+port-2.12,fy+1,z+7.44),(cx+port+2.12,ry-2.7,z+8.32),'lever',amber)
    # One physical 2.5-mm tie crosses each unit between two levers. The release remains accessible after removing the tie.
    tx=cx-2.90
    if i==1:
        # One releasable strap restrains both terminals. Remove to service the lower row.
        for yy in (fy-1.5,ry+1.5):cut(deck,box('slot cutter',(tx-1.55,yy-.70,31.),(tx+1.55,yy+.70,37.0)))
        for n,lo,hi in [('lower',(tx-1.25,fy-1.6,31.20),(tx+1.25,ry+1.6,32.)),
                      ('front',(tx-1.25,fy-1.85,31.3),(tx+1.25,fy-1.15,z+8.85)),
                      ('back',(tx-1.25,ry+1.15,31.3),(tx+1.25,ry+1.85,z+8.85)),
                      ('upper',(tx-1.25,fy-1.55,z+8.32),(tx+1.25,ry+1.55,z+9.02))]:
            box(name+' retaining tie '+n,lo,hi,'tie',black)
    # Two separate AWG24 conductors go through protected deck bores into the low-level cable corridor.
    for j,port in enumerate((-5.8,0.)):
        wx=cx+port;py=ry+7.2+float(j)-i*2.7;wx2=wx+i*2.3
        bore(wx2,py,3.0)
        lane=(-336.0,-330.2,-325.5,-320.2)[i*2+j]
        zlane=(18.,21.,25.5,28.5)[i*2+j]
        if j==1:
            # The original six-conductor J1 tail ends at (-312,-10,30). Only pins 1/2 continue to this splice.
            ex,ey=(-312.75+i*1.50,-10.0)
        else:ex,ey=(-321.0+i*1.70,-18.)
        tube(name+(' incoming EXT' if j==0 else ' original J1 continuation'),
             [(wx,ry-.12,z+3.2),(wx2,py,z+3.2),(wx2,py,zlane),
              *([(-320.5,py-7,zlane)] if i==0 and j==1 else []),
              (lane,py-12,zlane),(lane,2,zlane),(ex,ey+2,zlane),(ex,ey,30)],.59,mat)
    xx=cx+5.8
    # Both short separated insulated branches terminate on the correct upper housing cavity, first contact +12V.
    endpoint=-291.3+2*i
    tube(name+' to J3',[(xx,ry-.12,z+3.2),(xx+(i*3.),ry+3.4+i*2.,z+3.2),(xx+(i*3.),ry+6.0+i*2.,62.0+2*i),
         (xx+5.,ry+6.0,62.0+2*i),(endpoint-3,ry+6.,62.+2*i),
         (endpoint,132.4,57.),(endpoint,132.4,52.72)],.59,mat)
bpy.context.view_layer.update()
scene['ax09_pcb_sha256']=spec['sha256'];scene['original_tray_sha256']=hashlib.sha256(SOURCE.read_bytes()).hexdigest()
scene['branch']='J3 pin 1 HK12; pin 2 HRET. External field pair cut to suit. The other four EXT contacts remain on existing through conductors.'
bpy.context.preferences.filepaths.save_version=0
out=BASE/'review'/'AX09-loader-fit.blend'
bpy.ops.wm.save_as_mainfile(filepath=str(out),compress=True)
