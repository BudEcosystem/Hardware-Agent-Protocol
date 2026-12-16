"""Apply the stationary selector mouth and capture-compatible comb to a measured donor."""
from pathlib import Path
import hashlib,json,sys
import bpy,numpy as np
P=Path(__file__).resolve().parent
sys.path.insert(0,str(P.parent/'transfer-dock'))
from fitting import mill,linear

PARENT='29c5e7a9fb0f1f93e0c37e65b9613b0109e6e39bada6bca63ed67b8f5907a073'
BASE=P.parent/'transfer-dock/review/Transfer-dock.blend'
NATIVE=P/'review/First-pickup.blend'
BASE_KEYS=[(-132,-177.8),(-109.0,-177.8),(-132,-168.),(-109.0,-168.)]

def patch_heels():
    for o in bpy.data.objects:
        if not o.name.startswith('Dock | heel /'):continue
        pts=o.data.vertices
        basis=list(o.data.shape_keys.key_blocks[0].data) if o.data.shape_keys else pts
        coords=[p.co.copy() for p in basis]
        collections=[k.data for k in o.data.shape_keys.key_blocks] if o.data.shape_keys else [pts]
        for data in collections:
            for p,q in zip(data,coords):
                if 'longitudinal leaf' in o.name:p.co.x-=1.20;p.co.y=-32+(p.co.y+32)*.70
                elif 'heel shoe' in o.name and q.x<-38.40:p.co.x-=1.20
                elif 'heel bracket' in o.name and q.x>-41.0:p.co.x-=1.20
        o.data.update()

def set_gate(s):
    gate=bpy.data.objects['Cassette • retaining comb']
    curve=gate.animation_data.action.fcurves.find('location',index=2)
    for pt in list(curve.keyframe_points):
        if 129<=pt.co.x<196:curve.keyframe_points.remove(pt,fast=True)
    for fr,z in [(130,3.75),(134,0),(155,0),(164,0),(188,0),(191,0),(195,3.75),(196,3.75)]:
        gate.location.z=z;gate.keyframe_insert('location',index=2,frame=fr)
    linear(gate.animation_data.action)
    for n in ('near','far'):
        o=bpy.data.objects['Slide jaw '+n];o.location.y=0;o.keyframe_insert('location',index=1,frame=134);o.keyframe_insert('location',index=1,frame=191);linear(o.animation_data.action)
    bias=bpy.data.objects['Dock motion | glass']
    for fr,dx in ((134,.30),(138,.40)):
        bias.location.x=dx;bias.keyframe_insert('location',index=0,frame=fr)
    linear(bias.animation_data.action)
    for fr in list(range(130,139))+list(range(188,197)):
        s.frame_set(fr)
        if 130<=fr<=138:
            for heel in (b for b in bpy.data.objects if b.get('dock_group')=='heel' and b.data.shape_keys):
                k=heel.data.shape_keys.key_blocks[1];k.value=.60-bias.location.x;k.keyframe_insert('value',frame=fr);linear(k.id_data.animation_data.action)
        for n in ('near','far'):
            o=bpy.data.objects['Slide jaw '+n]
            for obj in bpy.data.objects:
                if obj.get('dock_group')!=n or not obj.data.shape_keys:continue
                k=obj.data.shape_keys.key_blocks[1];k.value=max(0,.48-abs(o.location.y));k.keyframe_insert('value',frame=fr)
                linear(k.id_data.animation_data.action)
    s.frame_set(1)

def apply():
    s=bpy.data.scenes['Cabled Gemko field workstation'];bpy.context.window.scene=s;s.frame_set(1)
    assert 'First pickup | stationary cassette selector' not in bpy.data.collections
    holder=bpy.data.collections.new('First pickup | stationary cassette selector');s.collection.children.link(holder)
    for name in ('Workstation • sand shell','Workstation • floating sole'):
        ob=bpy.data.objects[name]
        for x,y in BASE_KEYS:mill(ob,axis=((x,y,3.25),(x,y,18.28),1.71))
    shell=bpy.data.objects['Cassette | printable shell']
    for y in (-153.60,-138.60):
        mill(shell,((-122.,y-1.72,129.70),(-117.10,y+1.72,132.03)))
    # The lowest gate arm moves through the mouth edge of the removable floor.
    # Move the near-side M2 seven mm away before relieving the full swept
    # corner. Retain the two original positioning dowels and far clamp.
    import importlib.util
    spec=importlib.util.spec_from_file_location('registered_magazine_tools',P.parents[1]/'magazine-travel/build.py')
    tools=importlib.util.module_from_spec(spec);spec.loader.exec_module(tools)
    x,y=-104.0,-128.8
    receiver=bpy.data.objects['Lift • receiver carriage']
    for name in ('Register | M2 nut 2','Register | M2x6 screw 2'):
        bpy.data.objects[name].location.x+=7.0
    tools.boolean(shell,tools.circle('relocated M2 throat',x,y,1.13,129.5,132.25),'DIFFERENCE')
    tools.boolean(shell,tools.cone('relocated 90 deg M2 seat',x,y,1.13,2.38,130.941,132.191),'DIFFERENCE')
    tools.boolean(receiver,tools.circle('relocated through clearance',x,y,1.12,125,131),'DIFFERENCE')
    tools.boolean(receiver,tools.circle('relocated nut capture',x,y,4.16/3**.5,125.8,127.65,6),'DIFFERENCE')
    mill(shell,((-121.9,-136.45,129.60),(-107.80,-121.90,132.23)))
    mill(receiver,((-114.90,-131.9,127.80),(-107.85,-124.45,130.16)))
    gripper=bpy.data.objects['Gripper • cantilever']
    mill(gripper,((-39.15,-39.,162.35),(-37.23,-25.,164.10)))
    mill(gripper,((-41.02,-28.22,161.46),(-37.15,-24.60,164.00)))
    for n in ('Gripper • cantilever','Gripper • slider guide.001'):
        mill(bpy.data.objects[n],((-40.94,-33.15,157.20),(-37.72,-30.85,164.30)))
    patch_heels()
    comb=bpy.data.objects['Cassette | printable comb']
    # The donor comb's moulded central spine, bearing and actuator connection
    # survive; remove only the six original bent tooth returns and replace
    # material in a single closed solid before exporting the replacement part.
    mill(comb,((-145.,-145.,128.),(-105.48,-118.,181.)))
    # Clear/tap the real outer shell for the fixed bronze/steel frame.
    for xx in (-76.5,-62.0):
        for zz in (142.6,168.0):mill(shell,axis=((xx,-127.7,zz),(xx,-123.8,zz),1.0))
    origin=bpy.data.objects.new('Pickup | gate swivel shaft axis',None);holder.objects.link(origin)
    origin.empty_display_size=2.;origin.location=(-133.0,-121.0,0)
    root=bpy.data.objects['Magazine Z indexing carriage'];origin.parent=root;origin.matrix_parent_inverse=root.matrix_world.inverted()
    drv=origin.driver_add('rotation_euler',2).driver;var=drv.variables.new();var.name='lift';var.type='SINGLE_PROP';var.targets[0].id=bpy.data.objects['Cassette • retaining comb'];var.targets[0].data_path='location[2]';drv.expression='(42*pi/180)*max(0,min(1,(lift-2.0)/1.61))'
    trans=origin.driver_add('location',2).driver;v=trans.variables.new();v.name='lift';v.targets[0].id=bpy.data.objects['Cassette • retaining comb'];v.targets[0].data_path='location[2]';trans.expression='-lift'
    rocker=bpy.data.objects.new('Pickup | rocker axis',None);holder.objects.link(rocker);rocker.location=(-118.75,-121.,185.0)
    rocker.parent=root;rocker.matrix_parent_inverse=root.matrix_world.inverted()
    rr=rocker.driver_add('rotation_euler',1).driver;v=rr.variables.new();v.name='lift';v.targets[0].id=bpy.data.objects['Cassette • retaining comb'];v.targets[0].data_path='location[2]';rr.expression='-asin(lift/14.25)'
    bpy.context.view_layer.update()
    raw=np.load(P/'cad/kit.npz');entries=json.loads((P/'cad/index.json').read_text())
    for k,r in entries.items():
        m=bpy.data.meshes.new(r['name']);m.from_pydata(raw[k+'v'].tolist(),[],raw[k+'f'].tolist())
        ob=bpy.data.objects.new('Pickup | '+r['name'],m);holder.objects.link(ob)
        mat='steel' if r['group']!='cage' or 'screw' in r['name'] else 'frame'
        m.materials.append(bpy.data.materials['Dock | '+mat]);ob['pickup_group']=r['group']
        parent={'gripper':'Slide transfer Y','gate':'Cassette • retaining comb','magazine':'Magazine Z indexing carriage','rotor':'Pickup | gate swivel shaft axis','rocker':'Pickup | rocker axis'}.get(r['group'])
        if parent:ob.parent=bpy.data.objects[parent];ob.matrix_parent_inverse=ob.parent.matrix_world.inverted()
        if r['group']=='gate':
            bpy.context.view_layer.update()
            mod=comb.modifiers.new('Make profiled comb one continuous part','BOOLEAN');mod.object=ob;mod.solver='EXACT';mod.operation='UNION'
            bpy.context.view_layer.objects.active=comb;bpy.ops.object.modifier_apply(modifier=mod.name);bpy.data.objects.remove(ob,do_unlink=True)
            comb['pickup_group']='comb'
    set_gate(s);s.frame_set(350)
    s['pickup_prototype']='Positive inactive-shelf mouth and closed-comb first pick; physical unqualified.'
    return holder
def build():
    assert hashlib.sha256(BASE.read_bytes()).hexdigest()==PARENT
    bpy.ops.wm.open_mainfile(filepath=str(BASE));apply();bpy.context.preferences.filepaths.save_version=0
    bpy.ops.wm.save_as_mainfile(filepath=str(NATIVE),compress=True)
if __name__=='__main__':build()
