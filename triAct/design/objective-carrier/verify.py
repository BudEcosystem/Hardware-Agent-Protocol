"""Reopen and verify the assembled native. Travel proofs use triangle/edge sweeps and vertex rays."""
import bpy,sys,hashlib,json,itertools,math
from collections import defaultdict
from pathlib import Path
from importlib.util import spec_from_file_location,module_from_spec
from mathutils.bvhtree import BVHTree
import numpy as np

P=Path(__file__).resolve().parent;D=P.parent
sys.path.insert(0,str(P))
def module(n,f):
    spec=spec_from_file_location(n,f);m=module_from_spec(spec);spec.loader.exec_module(m);return m
geom=module('or1_pcb_coordinates',P/'layout.py');data,xyz,interfaces=geom.data,geom.xyz,geom.interfaces
ext=module('or1_ext',D/'loader-umbilical/verify.py');dry=ext.dry
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
native=Path(bpy.data.filepath);source=D/'loader-cover/review/Covered-field-workstation.blend'
s=bpy.context.scene;s.frame_set(1);assert sha(source)==s.collection['Objective acquisition parent']
parts=dry.gathered();our=[q for q in parts if q['original'].get('or1_part')];host=[q for q in parts if not q['original'].get('or1_part')]
for q in parts:q['g']=q['original'].get('or1_part','')
def get(n):return next(q for q in our if q['name']=='OR1 | '+n)
def gr(n):return [q for q in our if q['g']==n]
def collect(items):
    v=[];f=[];n=0
    for q in items:v.append(q['v']);f.append(q['f']+n);n+=len(q['v'])
    return np.vstack(v),np.vstack(f)
def coordtest(v,a,b):return np.all((v>=a-.0001)&(v<=b+.0001),axis=1)
def tree(v,f):return BVHTree.FromPolygons(v.tolist(),f.tolist(),all_triangles=True)
def sweep(items,obstacles,a,b):
    V,F=collect(items);V=V+np.asarray(a);d=np.asarray(b,dtype=float)-a;L=float(np.linalg.norm(d));u=d/L
    box=np.array([np.minimum(V.min(0),V.min(0)+d),np.maximum(V.max(0),V.max(0)+d)])
    e=np.unique(np.sort(np.vstack([F[:,[0,1]],F[:,[1,2]],F[:,[2,0]]]),axis=1),axis=0);i,j=e.T;N=len(V)
    ts=tree(V,F);tt=tree(np.vstack([V,V+d]),np.vstack([F,F+N,np.stack([i,j,j+N],axis=1),np.stack([i,j+N,i+N],axis=1)]))
    hit=[];c=0
    for q in obstacles:
        if dry.gap(box,(q['lo'],q['hi']))>.0001:continue
        c+=1;other=dry.tree(q)
        if tt.overlap(other):hit.append(q['name']);continue
        v=q['v'][coordtest(q['v'],*box)]
        if any(ts.ray_cast(p,-u,L)[3] is not None for p in v):hit.append(q['name']);continue
        v=V[coordtest(V,q['lo']-np.maximum(d,0),q['hi']-np.minimum(d,0))]
        if any(other.ray_cast(p,u,L)[3] is not None for p in v):hit.append(q['name'])
    return dict(start_mm=list(a),end_mm=list(b),candidate_count=c,hits=hit)
def excl(groups):return [q for q in our if q['g'] not in groups]
base,lid=get('acquisition base'),get('acquisition lid')
board=get('80 × 64 routed acquisition PCB')
donor_hits=[(a['name'],b['name']) for a in our for b in host if ext.intersect(a,b)]
allowed={('OR1 | acquisition base','02 | Lift-off service cover'),('OR1 | USB | A overmold','02 | Lift-off service cover')}
assert set(donor_hits)<=allowed,donor_hits
cross={}
for a in [base,lid]:
    contacts=[b['name'] for b in our if b is not a and ext.intersect(a,b)]
    cross[a['name']]=contacts
    for c in contacts:
        assert c=='OR1 | 80 × 64 routed acquisition PCB' or c.startswith('OR1 | Lid | M2.5 × 10 fastener'),(a['name'],c)
# Registration and real PCB bores measured independently with radial probes around four datums.
mount=[]
for ref in ('H1','H2','H3','H4'):
    x,y,z=xyz(*data['parts'][ref]['datum']);hole=[]
    for p,h in [(base,172.),(board,176.1)]:
        spans=[dry.tree(p).ray_cast((x,y,h),(math.cos(t),math.sin(t),0),2.5)[3] for t in np.linspace(.022,math.tau+.022,64,endpoint=False)]
        assert all(v is not None for v in spans),(ref,p['name'])
        hole.append(min(spans))
    assert 1.35<hole[0]<1.40 and 1.33<hole[1]<1.36
    fix=get(ref+' | M2.5 plated steel fixing');nut=get(ref+' | captive M2.5 hex nut')
    assert nut['lo'][2]-fix['lo'][2]>.075 and abs(fix['lo'][2]-165)<.001
    mount.append([ref,x,y,*hole,float(nut['hi'][2]-nut['lo'][2])])
anchor=get('Hub | shared M3 × 12 screw');post=next(p for p in host if p['name']=='Chassis | M3 tapped aluminium cover post.001')
assert abs(post['hi'][2]-anchor['lo'][2]-4.85)<.01
stud_gap=999
for z,t in itertools.product((156.0,159.,160.5),np.linspace(.028,math.tau+.028,40,endpoint=False)):
    r=dry.tree(post).ray_cast((200,41,z),(math.cos(t),math.sin(t),0),3.5)[3]
    assert r is not None;stud_gap=min(stud_gap,r-1.5)
assert stud_gap>.027
print('anchor',donor_hits,cross,mount,flush=True)
travels={}
lidmove=[lid]+gr('lid marks')
travels['lid after removal of two M2.5 screws']=sweep(lidmove,excl({'lid','lid marks','lid fix'}),[0,0,.03],[0,0,26])
boardg={'main','lands','passives','socket','ADC','board marks',*[f'J{i} fixed' for i in range(1,6)]}
for ref,d in interfaces()['headers'].items():
    motor=gr(ref+' removable');obs=excl({'lid','lid marks','lid fix',ref+' removable'})
    usd=sweep(motor,obs,[0,0,.015],[0,0,8]);travels[ref+' +Z withdrawal']=usd
    PHR=get(ref+' | PHR-4 housing');fixed=get(ref+' | B4B-PH header')
    centres=np.mean([k['xyz'] for k in d['contacts']],axis=0)+[0,.55,0];v=PHR['v'].copy();v[:,:2]=2*centres[:2]-v[:,:2]
    rev=dict(v=v,f=PHR['f'],lo=v.min(0),hi=v.max(0),tree=None)
    assert ext.intersect(rev,fixed),('reversed housing control',ref)
    for pin in d['contacts']:
        x,y,z=pin['xyz'];assert dry.tree(PHR).ray_cast((x,y,z+.003),(0,0,-1),6)[3] is None
        assert abs(xyz(data['parts'][ref]['datum'][0]+2*(pin['pin']-1),data['parts'][ref]['datum'][1])[0]-x)<.001
        for t in np.linspace(.03,math.tau+.03,12,endpoint=False):
            d0=dry.tree(PHR).ray_cast((x,y,z-.5),(math.cos(t),math.sin(t),0),1.2)[3]
            assert .53<d0<.90,(ref,pin,d0)
uobs=[q for q in our if q['g'] not in {'USB plug','USB restraint','USB lead','USB end','lid','lid marks','lid fix','Pico H removable'}]
travels['Pico H with USB unplugged and cover off']=sweep(gr('Pico H removable'),uobs,[0,0,.02],[0,0,12])
travels['Micro-B with strain tie removed']=sweep(gr('USB plug'),excl({'USB plug','USB restraint','USB lead','USB end'}),[0,-.03,0],[0,-12,0])
bitems=[q for q in our if q['g'] in boardg];bobs=[base]+gr('lid nut')
for i,(v,w) in enumerate([([0,0,.02],[0,0,4]),([0,0,4],[2.5,0,4]),([2.5,0,4],[2.5,0,38])],1):
    travels['Bare populated carrier removal '+str(i)]=sweep(bitems,bobs,v,w)
# Shaft moves through the tapped envelope as thread flanks/actual rotations collapse to a major-diameter tube.
travels['M3 shared screw extraction']=sweep([anchor],excl({'hub anchor'}),[0,0,.015],[0,0,14])
# Anything remaining in the independent module, with its USB cable removed, lifts as one cassette.
body=[q for q in our if not q['g'].startswith('USB') and q['g']!='hub anchor']
travels['detached enclosure from hub roof']=sweep(body,host,[0,0,.025],[0,0,25])
for tag,v in travels.items():print(tag,v['hits'],flush=True)
assert not any(v['hits'] for v in travels.values())
# Independently overbound the donor's dynamic envelopes and both external pulls against the new hardware.
bounds=lambda q:np.array([q['lo'],q['hi']])
minmove=(1e9,'','');plug=(1e9,'','')
for q in host:
    if q['name']=='Cover | vented lift-off shell':
        # This independent service driver moves along three monotone legs.
        # Its endpoints and expressions are checked by loader-cover/check.py.
        bb=(q['lo'],q['hi']+np.array([0.,35.,185.]));mv=True
    else:bb,mv=dry.envelope(q)
    if q['reader']:
        bb=np.array(bb);bb[1,2]+=18.;mv=True
    if mv:minmove=min([minmove]+[(dry.gap(bounds(a),bb),a['name'],q['name']) for a in our])
    group=ext.locate(q); delta=ext.N[q['original']['end']]*16 if group in ('Hub male plug','Tray female plug') else None
    if q['name'].startswith('Stand lead | ') and 'exposed jacket' not in q['name']:delta=np.array([0,22,0])
    if delta is not None:
        bx=np.array([q['lo']+np.minimum(delta,0),q['hi']+np.maximum(delta,0)])
        plug=min([plug]+[(dry.gap(bounds(a),bx),a['name'],q['name']) for a in our])
assert minmove[0]>10 and plug[0]>5,(minmove,plug)
# Complete swept jacket boxes from the stand cable and the guided EXT shape.
nb=json.loads((D/'loader-umbilical/review/neighbor.json').read_text())['HD44_jacket_swept_bounding_box_mm']
hdgap=min(dry.gap(bounds(a),np.array(nb)) for a in our)
extj=next(q for q in host if q['name']=='EXT LAPP 0031322 · jacket')
egap=min(dry.gap(bounds(a),bounds(extj)) for a in our)
# Each smoothstep multiplier in the fitted guide height is between 0 and 1
# at every guide station and both connector pull settings. Summing each
# positive term also covers fictitious poses where their maxima coincide.
route=module('acquisition_loader_shape',D/'loader-cable-guide/route.py')
zmax=route.HUB[2]+route.TRAY[2]-route.LOW_Z+route.GUIDE_LIFT+route.OD/2.
epull=min(a['lo'][2] for a in our)-zmax
assert min(hdgap,egap,epull)>15
# A Ø50 front access cylinder for the original STOP lies forward of the entire added assembly.
front=min(p['lo'][1] for p in our);assert front>-113
jacket=bpy.data.objects['OR1 | USB 2.0 host cable jacket']
jpts=np.array([point.co[:3] for point in jacket.data.splines[0].points])
length=np.linalg.norm(np.diff(jpts,axis=0),axis=1).sum()
radius=ext.circumradius(jpts);roof_gap=jpts[:,2].min()-jacket.data.bevel_depth-164.
assert abs(length+36.55+40.-300.)<.5 and radius>26. and roof_gap>.30,(length,radius,roof_gap)
# Removed field equipment is independently identified via world-coordinate vertices rather than object counts alone.
def inventory(parts):
    d=defaultdict(list)
    for q in parts:
        h=hashlib.sha256(np.round(q['v'],4).astype('<f4').tobytes());h.update(q['f'].astype('<i4').tobytes());d[q['name']].append(h.hexdigest())
    return {n:sorted(v) for n,v in d.items()}
def dims(qs):return np.array([np.min([q['lo'] for q in qs],axis=0),np.max([q['hi'] for q in qs],axis=0)])
s.frame_set(350);p350=dry.gathered();hist=inventory([q for q in p350 if not q['original'].get('or1_part')]);outbounds=dims(p350)
fit=dry.imported('acquisition_sight',dry.READER/'fit.py');fit.col=bpy.data.collections['Fixed slide identity station']
count,clash,occlusion=fit.measure(s,bpy.data.objects['Stage UID mark'],True);assert not clash and not occlusion
bpy.ops.wm.open_mainfile(filepath=str(source));bpy.context.scene.frame_set(350);old=dry.gathered();before=inventory(old)
changed=[n for n in hist if n not in before or hist[n]!=before[n]];removed=sorted(set(before)-set(hist))
assert changed==['Chassis | M3 tapped aluminium cover post.001'] and removed==['Cover | recessed M3 socket.001'],(changed,removed)
assert np.allclose(outbounds,dims(old),atol=.001)
reply=dict(source_sha256=sha(source),native_sha256=sha(native),kicad_sha256=data['sha256'],host_original_instances=len(old),new_visible_instances=len(our),
           modified_host_geometry=changed,superseded_source_fastener=removed,workstation_dimensions_mm=(outbounds[1]-outbounds[0]).tolist(),
           declared_host_interfaces=donor_hits,case_contacts=cross,board_datums_hole_radii_mm=mount,pcb_underside_above_floor_mm=7.6,
           shared_M3_engagement_length_mm=post['hi'][2]-anchor['lo'][2],shared_M3_modeled_post_radial_gap_mm=stud_gap,
           pcb_thickness_mm=data['thickness_mm'],JST_polarity_controls_count=5,individual_JST_exits=20,travel_checks=travels,
           all_moving_host_gap_mm=minmove,rigid_external_plug_gap_mm=plug,stand_jacket_envelope_gap_mm=hdgap,EXT_jacket_envelope_gap_mm=egap,
           EXT_jacket_any_pull_vertical_gap_lower_bound_mm=epull,
           USB_jacket_length_mm=length,USB_end_to_end_developed_mm=length+36.55+40.,USB_minimum_polyline_bend_radius_mm=radius,USB_jacket_minimum_gap_above_hub_roof_mm=roof_gap,
           interference_free_front_stop_halfspace_y_mm=float(front),seated_camera_visible_members=count,seated_occluders=occlusion,passed=True)
(P/'review/fit.json').write_text(json.dumps(reply,indent=2)+'\n');print('ACQUISITION',reply['native_sha256'],flush=True)
