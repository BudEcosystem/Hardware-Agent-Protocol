"""Reopen released scenes, measure native slot flanks and certify the entire offset-key path."""
import hashlib
import importlib.util
import json
from math import asin, atan2, cos, degrees, hypot, inf, pi, radians, sin, sqrt
from pathlib import Path
import sys
from bisect import bisect_right

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

HERE = Path(__file__).resolve().parent
DES = HERE.parent.parent
sys.path.insert(0, str(HERE))
import key as k
spec = importlib.util.spec_from_file_location('assembly_geometry', DES/'dry-workstation/verify.py')
host = importlib.util.module_from_spec(spec)
spec.loader.exec_module(host)
from index_check import tree

SOURCES = {
    DES/'stand-umbilical/review/Stand-umbilical.blend': '1485c8d006b1448f1c8557525b2a6d4f6b1f8eef829dab4e974b2edec875ce77',
    DES/'field-workstation/review/Field-workstation.blend': 'd1d1d6a7c4b884ff6b4990b6d4b009863ebc4a8c17fb83b44580d6fb0181131b',
    DES/'loader-umbilical/review/Cabled-workstation.blend': '1ed228006e52bbe01c01ff221be835d28c6ba7ed01783f48953d5a75eaaa7e68',
}
LABEL = 'Stand lead | '
JACKET = LABEL + '1401A • exposed jacket'
EPS = .001


def ray_hits(solid, origin, direction):
    origin = Vector(origin)
    direction = Vector(direction)
    hits = []
    while True:
        p, _, face, _ = solid.ray_cast(origin, direction)
        if face is None:
            return hits
        hits.append(p.copy())
        origin = p + direction*.001


def merged(parts):
    vertices, faces, ends, names = [], [], [], []
    nv = nf = 0
    for part in parts:
        vertices.append(part['v'])
        faces.append(part['f']+nv)
        nv += len(part['v'])
        nf += len(part['f'])
        ends.append(nf)
        names.append(part['name'])
    return BVHTree.FromPolygons(np.concatenate(vertices), np.concatenate(faces), all_triangles=True), ends, names


def radial_clearance(part, center, y_start, y_end, radius):
    """Exact radial separation to projected mesh triangles clipped to the axial slab.

    Include only triangles whose boxes can come within 1 mm of the rotating envelope.
    Report a conservative cap of 1 mm where the entire clipped mesh lies farther away.
    """
    triangles=part['v'][part['f']]
    mins,maxs=triangles.min(1),triangles.max(1)
    box_dist=np.maximum(np.maximum(mins[:,[0,2]]-center,center-maxs[:,[0,2]]),0)
    near=(maxs[:,1]>=y_start)&(mins[:,1]<=y_end)&(np.linalg.norm(box_dist,axis=1)<radius+1.)
    best=radius+1.
    for tri in triangles[near]:
        poly=list(tri)
        for bound,sense in ((y_start,1),(y_end,-1)):
            clipped=[]
            for a,b in zip(poly,poly[1:]+poly[:1]):
                if sense*(a[1]-bound)>=0:
                    clipped.append(a)
                if (b[1]-bound)*(a[1]-bound)<0:
                    clipped.append(a+(b-a)*(bound-a[1])/(b[1]-a[1]))
            poly=clipped
        if not poly:
            continue
        q=np.asarray(poly)[:,[0,2]]-center
        b=np.roll(q,-1,axis=0)
        cross=q[:,0]*b[:,1]-q[:,1]*b[:,0]
        if min(cross)>1.e-9 or max(cross)<-1.e-9:
            return -radius
        for first,second in zip(q,b):
            edge=second-first
            length=float(edge@edge)
            t=0 if length==0 else np.clip(-first@edge/length,0,1)
            best=min(best,float(np.linalg.norm(first+t*edge)))
    return best-radius


def captive_travel(cap, screw, pieces):
    """Rotate each screw through any clock and shift it up to the full thread withdrawal."""
    x,y,z=cap
    tip=screw['lo'][1]
    shoulder=y-2.9
    neck=tip+5.7
    r=np.linalg.norm(screw['v'][:,[0,2]]-[x,z],axis=1)
    v=screw['v'][:,1]
    # A short axial shoulder plane contains vertices of both neighbouring sections.
    # All other vertices of the source lie within the three enclosing cylinders.
    assert r[v < neck-.0001].max()<1.351
    # A planar head/shaft shoulder has vertices of both diameters. Select the facets
    # actually extending across the shaft interval; their maximum projected radius
    # bounds their complete interior by convexity.
    neck_faces=screw['f'][(v[screw['f']].min(1)<shoulder-.0001)&(v[screw['f']].max(1)>neck+.0001)]
    assert len(neck_faces)>0 and r[neck_faces].max()<1.201
    assert r.max()<2.301
    ranges={'thread':(tip,neck+k.BACKOUT,1.351),
            'neck':(neck,shoulder+k.BACKOUT,1.201),
            'head_beyond_bearing_plane':(shoulder+.0001,y+k.BACKOUT,2.301)}
    data={}
    for name,(lo,hi,outer) in ranges.items():
        by_part={p['name']:radial_clearance(p,np.array([x,z]),lo,hi,outer) for p in pieces}
        assert min(by_part.values())>.07,(name,by_part)
        data[name]=dict(y_mm=[lo,hi],outer_radius_mm=outer,clearance_mm=by_part)
    return data


def slot(part, post, left):
    surface = tree(part)
    x = 276.48 if left else 323.52
    cap, z = float(part['hi'][1]), 123.
    assert abs(cap-55.3808)<.001
    entry = float(post['hi'][1]-part['lo'][1])
    assert 3.11 < entry < 3.13 and k.BACKOUT-entry>.25
    flanks, floor = [], []
    for dx in [-1.38,-1.15,1.15,1.38]:
        for depth in [.12,.40,.73]:
            origin = (x+dx,cap-depth,z)
            low = ray_hits(surface,origin,(0,0,-1))[0].z
            high = ray_hits(surface,origin,(0,0,1))[0].z
            flanks.append([dx,depth,float(z-low),float(high-z)])
        y = ray_hits(surface,(x+dx,cap+1,z+.07),(0,-1,0))[0].y
        floor.append(cap-y)
    half = [d for f in flanks for d in f[2:]]
    assert .395 < min(half) <= max(half) < .405 and min(floor) > k.DEPTH+.19
    # At take-up two diagonally opposite blade corners meet the two uninterrupted slot walls.
    b, t = k.WIDTH/2, k.THICKNESS/2
    play = asin(max(half)/hypot(b,t))-atan2(t,b)
    contact_x = b*cos(play)-t*sin(play)
    assert 1.15<contact_x<1.4
    for sign in [-1,1]:
        for sense in [-1,1]:
            wall = ray_hits(surface,(x+sign*contact_x,cap-.4,z),(0,0,sign*sense))[0]
            assert abs(abs(wall.z-z)-max(half))<.002
    return (x,cap,z), dict(native_cap_xyz_mm=[x,cap,z], native_head_x_span_mm=float(part['hi'][0]-part['lo'][0]),
        native_head_enclosing_od_mm=2*float(np.linalg.norm(part['v'][:,[0,2]]-[x,z],axis=1).max()),
        flank_witnesses_dx_insertion_negative_positive_mm=flanks, slot_floor_depth_mm=floor,
        blade_half_side_clearance_mm=min(half)-t, blade_floor_clearance_mm=min(floor)-k.DEPTH,
        ideal_first_torque_contact_deg=degrees(play), opposed_contact_span_mm=2*contact_x,
        installed_screw_to_post_axial_overlap_mm=entry, backout_mm=k.BACKOUT,
        nominal_tip_clear_of_post_after_backout_mm=k.BACKOUT-entry)


def certify(surface, cap, side, member, intervals, target):
    """Branch-bound over tool arclength, angle (radians), axial displacement and vertical lift.

    Distance to a fixed triangle set is 1-Lipschitz. Enclose a whole parameter cell by
    the midpoint's ball plus centerline arclength, rotational chord and translation.
    The manufactured key is inside a rounded Ø3 sweep, conservatively including its tip.
    """
    mesh, ends, names = surface
    radius = k.GRIP_R if member=='grip' else k.RADIUS
    stack = [intervals]
    best, label, lower, count = inf, None, inf, 0
    while stack:
        cell = stack.pop()
        mid = [(a+b)/2 for a,b in cell]
        h = [(b-a)/2 for a,b in cell]
        u, theta, dy, dz = mid
        r,s,_ = k.line(member,u)
        rmax = k.line(member,cell[0][1])[0]
        xyz = (cap[0]+side*r*cos(theta),cap[1]+dy+s,cap[2]+dz+r*sin(theta))
        _, _, face, dist = mesh.find_nearest(Vector(xyz))
        count += 1
        g = dist-radius
        if g<best:
            best, label = g,names[bisect_right(ends,face)]
        contributions = [h[0],2*rmax*sin(h[1]/2),h[2],h[3]]
        bound = g-contributions[0]-contributions[1]-hypot(h[2],h[3])-EPS
        if bound>=target:
            lower=min(lower,bound)
            continue
        assert g>target, (xyz, member, label, g, target)
        j = int(np.argmax(contributions))
        assert contributions[j]>.0001
        for interval in [(cell[j][0],mid[j]),(mid[j],cell[j][1])]:
            child=cell.copy()
            child[j]=interval
            stack.append(child)
    return dict(lower_bound_mm=round(lower,4), nearest_sample_mm=round(best,4),
                nearest_sample_part=label, cells=count)


def check_site(parts, side, cap, name, cable_only=False):
    x,y,z=cap
    # Includes the tip/rounded handle, the optional fingertip sphere and an unbounded
    # vertical exit via a final lift to well above the maximum equipment in this X/Y column.
    lo = np.array([x-25,y-3,z-25])
    hi = np.array([x+25,y+24,z+k.LIFT+65+25])
    obstacles=[p for p in parts if p['name']!=name and host.gap((lo,hi),(p['lo'],p['hi']))<8]
    if cable_only:
        obstacles=[p for p in obstacles if p['name']==JACKET]
    surface=merged(obstacles)
    stroke=(0., k.BACKOUT+k.WITHDRAW)
    retracted=(k.WITHDRAW, k.BACKOUT+k.WITHDRAW)
    phases={'turn_and_axial_reindex': [(-radians(k.HALF_SWEEP),radians(k.HALF_SWEEP)),stroke,(0.,0.)],
            'lift_outward':[(0.,0.),retracted,(0.,k.LIFT+65)],
            'free_orientation_above_case':[(-pi,pi),retracted,(k.LIFT,k.LIFT)]}
    report={}
    for phase,bounds in phases.items():
        items={}
        for member,arc in k.MEMBERS.items():
            threshold = 3. if cable_only else (3.7 if member=='grip' else .90)
            items[member]=certify(surface,cap,side,member,[arc]+bounds,threshold)
        report[phase]=items
    # Farther vertical egress at theta 0 cannot meet any excluded/above-column solid.
    for part in parts:
        if cable_only:
            break
        limits=(np.array([x-23,y+1,z+k.LIFT+65-5]),np.array([x+23,y+24,1.e5]))
        assert host.gap(limits,(part['lo'],part['hi']))>0,part['name']
    return dict(native_obstacles=len(obstacles), clearance=report)


def scene_check(path):
    bpy.ops.wm.open_mainfile(filepath=str(path))
    frame=bpy.context.scene.frame_current
    bpy.context.scene.frame_set(frame)
    parts=host.gathered()
    lookup={p['name']:p for p in parts}
    results={}
    for side,suffix in [(-1,'L'),(1,'R')]:
        name=LABEL+'4-40 jack screw '+suffix
        post_name=LABEL+'SFSO4403NR • 3/16 AF'+('.001' if side==1 else '')
        cap, register=slot(lookup[name],lookup[post_name],side==-1)
        sections=captive_travel(cap,lookup[name],[lookup[LABEL+part] for part in
             ('Upper casting','Lower casting','Removable • 180-M44-203L001')])
        hits=ray_hits(tree(lookup[JACKET]),cap,(0,1,0))
        distances=[float(p.y-cap[1]) for p in hits if 0<p.y-cap[1]<60]
        assert (len(distances)==2 and 20<distances[0]<35) if side==-1 else not distances
        print('Checking',path.name,suffix,flush=True)
        results[suffix]=dict(register=register,captive_screw_swept_cylinders=sections,straight_axis_hits_jacket_y_from_cap_mm=distances,
            installed=check_site(parts,side,cap,name),hd44_jacket=check_site(parts,side,cap,name,True) if side==-1 else None)
    return dict(file=str(path.relative_to(DES)), sha256=SOURCES[path], saved_frame=frame, native_scene_solids=len(parts), jackscrews=results)


if __name__=='__main__':
    for path,expected in SOURCES.items():
        assert hashlib.sha256(path.read_bytes()).hexdigest()==expected
    studies=[scene_check(path) for path in SOURCES]
    data=dict(schema='triact.stand-umbilical.offset-key/1', pass_geometry=True, units='mm, degrees',
      parameters=dict(rod_diameter_mm=2*k.RADIUS,bend_center_radius_mm=k.BEND,tip_width_mm=k.WIDTH,
                      tip_thickness_mm=k.THICKNESS,tip_insertion_mm=k.DEPTH,max_radius_mm=k.LEVER,
                      nominal_grip_radius_mm=k.GRIP_AT,finger_proxy_diameter_mm=2*k.GRIP_R,
                      working_sector_deg=2*k.HALF_SWEEP,axial_disengagement_mm=k.WITHDRAW,free_orientation_lift_mm=k.LIFT),
      sources=studies, caveats=['Nominal supplier solid. Jackscrew manufacturing tolerances, thread form, retention, actual breakaway torque and material properties require bench measurement.',
        'Cable and plug remain mated and stationary during key use; no moving neighbouring plug or simultaneous service permitted.',
        'Finger proxy is a local 10 mm diameter envelope. Complete hands, thick gloves and ergonomics are unmeasured.'])
    out=HERE/'review/access.json'
    out.write_text(json.dumps(data,indent=2)+'\n')
    print('PASS:',out)
