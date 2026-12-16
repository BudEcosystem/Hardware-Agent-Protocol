"""Attach JH1 to the matching frozen donor; native drivers follow both existing jaw sliders."""
from pathlib import Path
import hashlib, sys, json, math
import bpy
import numpy as np
from mathutils import Matrix, Vector
P=Path(__file__).resolve().parent
DONOR=P.parents[1]/'first-pickup/review/First-pickup.blend'
DONOR_SHA='bbfdfed265d80a6612a1e4bcc71621050795eb6ae273f7d11c5a0295207d3417'
RESULT=P/'review/Passive-jaw.blend'
sys.path.insert(0,str(P.parents[1]/'transfer-dock'))
from fitting import mill

def drive(owner,prop,index,variables,expr):
    dr=(owner.driver_add(prop) if index is None else owner.driver_add(prop,index)).driver
    for name,ob,path in variables:
        v=dr.variables.new();v.name=name;v.type='SINGLE_PROP';v.targets[0].id=ob;v.targets[0].data_path=path
    dr.expression=expr
def apply():
    s=bpy.data.scenes['Cabled Gemko field workstation'];bpy.context.window.scene=s;s.frame_set(1)
    name='JH1 | passive two-state gripper'
    if name in bpy.data.collections:raise ValueError('JH1 is already installed')
    c=bpy.data.collections.new(name);s.collection.children.link(c)
    def empty(name,xyz,parent):
        n=bpy.data.objects.new('JH | '+name,None);c.objects.link(n);n.empty_display_size=1.5;n.location=xyz
        n.parent=parent;n.matrix_parent_inverse=parent.matrix_world.inverted();bpy.context.view_layer.update()
        return n
    x=bpy.data.objects['Slide transfer X'];y=bpy.data.objects['Slide transfer Y']
    near=bpy.data.objects['Slide jaw near'];far=bpy.data.objects['Slide jaw far']
    # Remove placeholder enclosure. Its old passive guides and actual shuttles remain.
    for name in ('Gripper • differential housing','Gripper • lid'):
        bpy.data.objects.remove(bpy.data.objects[name],do_unlink=True)
    for xx in (-82.,-64.,-104.05,-86.25):
        yy=-32.0 if xx in (-82.,-64.) else -31.7
        r=.84 if xx in (-82.,-64.) else .66
        mill(bpy.data.objects['Gripper • cantilever'],axis=((xx,yy,160.45),(xx,yy,163.65),r))
        mill(bpy.data.objects['Gripper • insulated top'],axis=((xx,yy,163.38),(xx,yy,164.7),r+.30))
    for side,sgn in (('near',-1),('far',1)):
        sh=bpy.data.objects['Jaw • guided shuttle'+('' if side=='near' else '.001')]
        finger=bpy.data.objects['Jaw • finger'+('' if side=='near' else '.001')]
        aa,bb=sorted((-32+sgn*11.82,-32+sgn*15.12))
        mill(finger,((-36.83,aa,156.67),(-35.68,bb,157.88)))
        for xx in (-44.8,-42.6):mill(sh,axis=((xx,-32+sgn*14.3,158.2),(xx,-32+sgn*14.3,161.0),.56))
    shell=bpy.data.objects['Cassette | printable shell']
    for xx,zz in [(-94.8,139.8),(-89.8,139.8),(-89.8,167.2)]:
        mill(shell,axis=((xx,-163.15,zz),(xx,-160.06,zz),1.59))
    spine=bpy.data.objects['Pickup | FP01 fixed channel with two keeper tines']
    for zz in (174.90,181.3):mill(spine,axis=((-125.3,-171.45,zz),(-121.5,-171.45,zz),.82))
    keycam=bpy.data.objects.new('JH | cassette key return',None);c.objects.link(keycam)
    keycam['cassette_installed']=1.0
    lift=bpy.data.objects['Magazine Z indexing carriage']
    drive(keycam,'location',0,[('lift',lift,'location[2]'),('present',keycam,'["cassette_installed"]')], '4 if present<.5 else min(4,max(0,(min(abs(lift-22.5),abs(lift-15),abs(lift-7.5),abs(lift),abs(lift+7.5),abs(lift+15))-.075)*4/1.43))')
    rotor=empty('positive jaw selector shaft',(0,-32,178),y)
    # Link from the final yoke coordinate independent of frame numbers.
    drive(rotor,'rotation_euler',0,[('q',far,'location[1]')],'asin(max(0,min(.4,q/5)))')
    bolt=empty('traveling lock datum',(0,0,0),y)
    d='max(0,min(2.95,2.95+xx)) if abs(yy)<.09 else (max(0,min(2.95,82.95+xx-kr)) if abs(yy+112)<.09 else 0)'
    drive(bolt,'location',0,[('xx',x,'location[0]'),('yy',y,'location[1]'),('kr',keycam,'location[0]')],'-('+d+')')
    # Use fixed neutral parent matrices, prior to any driven/plunger transforms.
    basis={'head':Matrix.Identity(4),'near':Matrix.Identity(4),'far':Matrix.Identity(4),'fixed':None,
           'rotor':Matrix.Translation((0,-32,178)),'plunger':Matrix.Identity(4),'spring':Matrix.Identity(4),
           'bias':Matrix.Identity(4),'magazine':bpy.data.objects['Magazine Z indexing carriage'].matrix_world.copy(),'keycam':Matrix.Identity(4),'blade_near':Matrix.Identity(4),'blade_far':Matrix.Identity(4),'keyspring':None}
    parents={'head':y,'near':near,'far':far,'fixed':None,'rotor':rotor,'plunger':bolt,'spring':y,'bias':y,'magazine':bpy.data.objects['Magazine Z indexing carriage'],'keycam':keycam,'blade_near':near,'blade_far':far,'keyspring':None}
    m0=-math.asin(.4)/2
    cy=-32+8*math.sin(m0);cz=178-8*math.cos(m0)
    def spring_end(q):
        a=math.asin(q/5)+m0;return np.array([-56.48,-32+8*math.sin(a),178-8*math.cos(a)])
    fixed=np.array([-54.49,-32,196]);t0=spring_end(0)
    support=bpy.data.objects.new('JH | independent edge ramps',None);c.objects.link(support);support.empty_display_size=.3
    bias=bpy.data.objects['Dock motion | glass']
    for suffix,sg in [('near',-1),('far',1)]:
        support[suffix]=0.
        drive(support,'["'+suffix+'"]',None,[('q',far,'location[1]'),('b',bias,'location[1]')],f'max(0,min(.14,-.16+(12.5+({sg})*b-q-11.03)*.30/.46))')
    pi=np.load(P/'cad/mesh.npz')
    for k,r in json.loads((P/'cad/index.json').read_text()).items():
        g=r['group'];v=pi[k+'v'];m=bpy.data.meshes.new(r['name']);m.from_pydata(v.tolist(),[],pi[k+'f'].tolist());m.update()
        o=bpy.data.objects.new('JH | '+r['name'],m);c.objects.link(o)
        o['jaw_group']=g;o['manufacturing_step']=r['step']
        m.materials.append(bpy.data.materials['Dock | '+('frame' if 'catalog case' in r['name'] else 'steel')])
        if parents[g]:o.parent=parents[g];o.matrix_parent_inverse=basis[g].inverted()
        if g.startswith('blade_'):
            sg=-1 if g.endswith('near') else 1
            o.shape_key_add(name='Unloaded shoe');k2=o.shape_key_add(name='Glass seated '+g)
            for pt in k2.data:
                r=sg*(pt.co.y+32);u=max(0,min(1,(14.95-r)/2.70))
                pt.co.z+=.180*u*u*(3-u)/2
            drive(k2,'value',None,[('q',far,'location[1]'),('b',bias,'location[1]'),('h',support,'["'+g[6:]+'"]')],f'max(0,min(1,(12.5+({sg})*b-q-11.28)/.30))*(.04+h)/.18')
        if g=='keyspring':
            o.shape_key_add(name='Seated cassette');ck=o.shape_key_add(name='Absent cassette return')
            for pt in ck.data:pt.co.x+=4.*max(0,min(1,(pt.co.x+145.5)/3.0))
            drive(ck,'value',None,[('kr',keycam,'location[0]')],'kr/4')
        if g=='spring':
            o.shape_key_add(name='Travel lock projected');sk=o.shape_key_add(name='Key fully seated')
            for p in sk.data:p.co.x-=2.95*max(0,min(1,(p.co.x+83.0)/4.3))
            drive(sk,'value',None,[('p',bolt,'location[0]')],'-p/2.95')
        if g=='bias':
            o.shape_key_add(name='Gripped stop')
            # Five samples for the very slight bow and rotation of this coil;
            # actual analytic end positions are imposed by the enclosed pins.
            for i in range(1,6):
                k2=o.shape_key_add(name='Dry stroke %d'%i);q=2*i/5;t1=spring_end(q)
                for p in k2.data:
                    w=np.dot(np.asarray(p.co)-fixed,t0-fixed)/np.dot(t0-fixed,t0-fixed)
                    p.co+=Vector((t1-t0)*w)
                drive(k2,'value',None,[('q',far,'location[1]')],f'max(0,1-abs(q/.4-{i}))')
    # Finish each two-land replacement finger as one steel solid using the
    # donor's original guided finger. The brazed single-piece shop option
    # receives the same STEP insert and a reopened, fused mesh.
    for side,idx in (('near',''),('far','.001')):
        host=bpy.data.objects['Jaw • finger'+idx]
        toe=next(o for o in c.objects if o.name.startswith('JH | 07 ground rear') and o.get('jaw_group')==side)
        mod=host.modifiers.new('JH1 continuous toe material','BOOLEAN');mod.solver='EXACT';mod.operation='UNION';mod.object=toe
        bpy.context.view_layer.objects.active=host;bpy.ops.object.modifier_apply(modifier=mod.name)
        host['jh1_finished_capture_finger']=side
        bpy.data.objects.remove(toe,do_unlink=True)
    specimen=bpy.data.objects['Specimen slide on stage']
    heights=[('hn',support,'["near"]'),('hf',support,'["far"]')]
    drive(specimen,'delta_location',2,heights,'(hn+hf)/2')
    drive(specimen,'delta_rotation_euler',0,heights,'atan((hf-hn)/25)')
    s.frame_set(350);return c

def pose(frame):
    """Replay sourced actuator, transfer and custody animation, including service cuts at frame boundaries."""
    s=bpy.data.scenes['Cabled Gemko field workstation'];bpy.context.window.scene=s;s.frame_set(int(frame))
    return {'frame':int(frame),'jaw_travel_mm':bpy.data.objects['Slide jaw far'].location.y,
            'x_mm':bpy.data.objects['Slide transfer X'].location.x,'y_mm':bpy.data.objects['Slide transfer Y'].location.y,
            'bolt_retraction_mm':-bpy.data.objects['JH | traveling lock datum'].location.x}
if __name__=='__main__':
    assert hashlib.sha256(DONOR.read_bytes()).hexdigest()==DONOR_SHA
    bpy.ops.wm.open_mainfile(filepath=str(DONOR));apply();bpy.context.preferences.filepaths.save_version=0
    bpy.ops.wm.save_as_mainfile(filepath=str(RESULT),compress=True)
