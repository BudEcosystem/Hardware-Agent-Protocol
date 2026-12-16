"""Apply the checked beam linkage to the open workstation and set a mechanical position."""
from pathlib import Path
import sys,math,json
import bpy
import numpy as np
from mathutils import Vector,Matrix
P=Path(__file__).resolve().parent;sys.path.insert(0,str(P));sys.path.insert(0,str(P.parents[1]))
import beam_geometry as g
import pod_motion
COL='AX08 | Beam-selector remote linkage'
PRE='AX08 | '
SHEATH='beam selector • low-friction cable sheath'
REMOVE=['beam selector • '+n for n in ('saddle','bearing','drive stub','crank wheel','crank shaft','crank clevis','inner cable','cable stop','ferrule')]+['Beam selector • pushrod','Beam selector • ferrule bracket']
W=np.array([0.,g.LOWER_Y,g.LOWER_Z]);Z=np.array([0.,0,1.]);G=np.array([62.,82.,197.]);H=np.array([59.,-26.,264.])
GRADE={'graphite':((.078,.11,.12),.35),'silver':((.54,.63,.65),.78),'steel':((.32,.39,.41),.85),'bronze':((.62,.47,.23),.26),'rubber':((.026,.033,.033),.02),'liner':((.89,.90,.85),.0)}
def material(k):
    m=bpy.data.materials.get(PRE+k)
    if m:return m
    m=bpy.data.materials.new(PRE+k);c,v=GRADE[k];m.diffuse_color=(*c,1);m.use_nodes=True
    bs=m.node_tree.nodes.get('Principled BSDF');bs.inputs['Base Color'].default_value=(*c,1);bs.inputs['Metallic'].default_value=v;bs.inputs['Roughness'].default_value=.39
    return m
def mesh(name,vertices,faces,k):
    data=bpy.data.meshes.new(PRE+name);data.from_pydata(vertices,[],faces);data.update()
    o=bpy.data.objects.new(PRE+name,data);bpy.data.collections[COL].objects.link(o);data.materials.append(material(k));return o
def curve_frames(cs,sub=64):
    controls=np.array(cs).reshape(-1,4,3);points=[];ts=[]
    for i,(a,b,c,d) in enumerate(controls):
        for u in np.linspace(0,1,sub+1)[0 if i==0 else 1:]:
            points.append((1-u)**3*a+3*(1-u)**2*u*b+3*(1-u)*u**2*c+u**3*d)
            der=(1-u)**2*(b-a)+2*(1-u)*u*(c-b)+u*u*(d-c);ts.append(der/np.linalg.norm(der))
    frames=[];normal=np.array([1.,0.,0.])
    for t in ts:
        normal=normal-np.dot(normal,t)*t;normal/=np.linalg.norm(normal);frames.append((normal,np.cross(t,normal)))
    return np.array(points),np.array(ts),np.array(frames)
def tube(name,points,frames,outer,inner,mat):
    N=32;cs=np.array([[math.cos(i*math.tau/N), math.sin(i*math.tau/N)] for i in range(N)])
    ring=cs@frames
    radii=[outer,inner] if inner else [outer]
    vs=np.concatenate([points[:,None]+r*ring for r in radii]).reshape(-1,3);m=len(points)
    f=[]
    for side in range(len(radii)):
        off=side*m*N
        for j in range(m-1):
            for i in range(N):
                a=off+j*N+i;b=off+j*N+(i+1)%N;quad=[a,b,b+N,a+N];f.append(quad if side==0 else quad[::-1])
    if inner:
        for i in range(N):
            a=i;b=(i+1)%N;off=m*N;end=(m-1)*N
            f.append([a,a+off,b+off,b]);f.append([end+a,end+b,end+b+off,end+a+off])
    else:f.extend([list(reversed(range(N))),[(m-1)*N+i for i in range(N)]])
    o=mesh(name,vs.tolist(),f,mat)
    for poly in o.data.polygons:poly.use_smooth=len(poly.vertices)==4
    return o
def apply():
    if bpy.data.collections.get(COL):raise ValueError('AX08 linkage already installed')
    parent=bpy.data.objects['beam selector • saddle'].users_collection[0]
    link=bpy.data.collections.new(COL);parent.children.link(link)
    src=bpy.data.objects[SHEATH];s=src.data.splines[0].bezier_points
    controls=[[list(s[i].co),list(s[i].handle_right),list(s[i+1].handle_left),list(s[i+1].co)] for i in range(len(s)-1)]
    link['cubic_source_world_mm']=np.asarray(controls).ravel().tolist()
    # Translate the terminal and penultimate knot/handles toward the front to preserve manual access.
    controls=np.asarray(controls);controls[-2,2:,1]-=5.;controls[-1,:,1]-=5.
    link['cubic_fitted_world_mm']=controls.ravel().tolist()
    for name in REMOVE+[SHEATH]:bpy.data.objects.remove(bpy.data.objects[name],do_unlink=True)
    # Replace the disconnected retrofit jaw proxies at Z194, retaining all host and cartridge datums.
    for name in ('Rear strap • beam selector','Rear reaction jaw • beam selector','Rear strap pad • beam selector','Elevated clamp saddle','Elevated clamp saddle.001','Side clamp cheek.002','Side clamp cheek.003','Front clamping jaw.001'):
        bpy.data.objects.remove(bpy.data.objects[name],do_unlink=True)
    # The instrument casting is an external envelope. Open just its illustrative shaft passage.
    bar=bpy.data.objects['Trinocular prism chamber'];ev=bar.evaluated_get(bpy.context.evaluated_depsgraph_get());base=bpy.data.meshes.new_from_object(ev);bar.modifiers.clear();bar.data=base
    bpy.ops.mesh.primitive_cylinder_add(vertices=72,radius=2.27,depth=17.0,location=(23.5,-21,264),rotation=(0,math.pi/2,0));cut=bpy.context.object
    bpy.context.view_layer.objects.active=bar;mod=bar.modifiers.new('Native host selector passage','BOOLEAN');mod.operation='DIFFERENCE';mod.solver='EXACT';mod.object=cut
    bpy.ops.object.modifier_apply(modifier=mod.name);bpy.data.objects.remove(cut,do_unlink=True)
    for fi in ['Phototube beam selector','Selector grip']:
        o=bpy.data.objects[fi];o['AX08_pushed_x']=float(o.location.x)-g.selector_travel_mm(g.MAX_ANGLE_DEG)
    with np.load(P/'cad/parts.npz') as data:
        for rec in json.loads((P/'cad/parts.json').read_text()):
            k=rec['key'];o=mesh(rec['name'],data[k+'v'].tolist(),data[k+'f'].tolist(),rec['material'])
            o['beam_motion']=rec['motion'];o['specification']=rec['specification']
    pts,t,fr=curve_frames(controls)
    tube('Fixed formed conduit',pts,fr,1.75,1.15,'steel')
    tube('PTFE sliding liner',pts,fr,1.14,.35,'liner')
    wire=tube('Continuous NiTi core',np.concatenate([[pts[0]+10*W],pts,[pts[-1]+5*Z]]),np.concatenate([[fr[0]],fr,[fr[-1]]]),.25,0,'silver')
    wire['end_ring_vertices']=32
    wire['lower_ring_base']=np.asarray([v.co[:] for v in wire.data.vertices[:32]]).ravel().tolist()
    wire['upper_ring_base']=np.asarray([v.co[:] for v in wire.data.vertices[-32:]]).ravel().tolist()
    pod_motion.install('Optical path selector')
    pose(-1.);return link
def pose(q):
    angle=g.input_angle_deg(q);travel=g.selector_travel_mm(angle);link=bpy.data.collections[COL]
    angle_delta=math.radians(angle-g.MIN_ANGLE_DEG);axis=(53.,0.,224.)
    rot=Matrix.Translation(axis)@Matrix.Rotation(angle_delta,4,'Y')@Matrix.Translation((-53.,0.,-224.))
    for o in link.objects:
        grp=o.get('beam_motion')
        if grp=='rotor':o.matrix_world=rot
        elif grp=='lower':o.location=Vector(-travel*W)
        elif grp=='upper':o.location.z=travel
        elif grp=='slide':o.location.x=travel
    for name in ('Phototube beam selector','Selector grip'):
        o=bpy.data.objects[name];o.location.x=o['AX08_pushed_x']+travel
    wire=link.objects[PRE+'Continuous NiTi core'];v=wire.data.vertices
    d=(g.lower_free_mm(angle)-17.+3.4)-10.
    for vert,co in zip(v[:32],np.array(wire['lower_ring_base']).reshape(-1,3)+d*W):vert.co=co
    for vert,co in zip(v[-32:],np.array(wire['upper_ring_base']).reshape(-1,3)+(2.+3.45+travel-5.)*Z):vert.co=co
    wire.data.update();pod_motion.pose('Optical path selector',angle)
    link['command_q']=float(q);link['selector_extension_mm']=travel
    bpy.context.view_layer.update()
    return travel
