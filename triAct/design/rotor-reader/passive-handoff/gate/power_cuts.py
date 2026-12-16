"""Rebuild mechanical guards from native CAD meshes and attempt interrupted/mistimed motions."""
from pathlib import Path
import argparse,hashlib,json,math,sys
import fcl,numpy as np,cadquery as cq
from geometry import *
P=Path(__file__).resolve().parents[1]
def make(v,f):
 model=fcl.BVHModel();model.beginModel(len(f),len(v));model.addSubModel(np.asarray(v,dtype=np.float64),np.asarray(f,dtype=np.int32));model.endModel()
 return fcl.CollisionObject(model)
def set_pose(obj,t=(0,0,0),ang=0,pivot=(0.,0.,0.)):
 c,s=math.cos(ang),math.sin(ang);R=np.array([[c,-s,0.],[s,c,0.],[0.,0.,1.]])
 obj.setTransform(fcl.Transform(R,np.array(t)+np.array(pivot)-R@np.array(pivot)));return obj
def overlap(a,b):
 return bool(fcl.collide(a,b,fcl.CollisionRequest(num_max_contacts=1),fcl.CollisionResult()))
def clearance(a,b):return float(fcl.distance(a,b,fcl.DistanceRequest(enable_nearest_points=False),fcl.DistanceResult()))
def hashfile(f):return hashlib.sha256(f.read_bytes()).hexdigest()
def run(native):
 data=np.load(P/'cad/gate-mesh.npz');kit=lambda id:make(data[id+'v'],data[id+'f'])
 plate,key,grip,bolt=[kit(n) for n in ('G01','G12','G17','G04')]
 rotor=kit('R0')
 # Same jaw datum for all six, load a rectangular dry slide at the most exposed glass core.
 specimen=fcl.CollisionObject(fcl.Box(75.,25.,1.0))
 envelope=fcl.CollisionObject(fcl.Box(75.60,26.35,1.39))
 # The narrow H-key well must accept a fitted measurement at the two physical endpoints
 # while its crossed walls must reject drift away from the supported shelf.
 rows=[]
 for slot in range(1,7):
  dz=z_index(slot)
  def both(h,dx,far=0,forced_unlocked=False):
   set_pose(plate,(0.,0.,dz-h));set_pose(key,(-dx,0,0));set_pose(grip,(-dx,far,0))
   set_pose(bolt,(0,STROKE if forced_unlocked else unlock(dx),dz))
   return dict(key=overlap(plate,key),grip=overlap(plate,grip),bolt=overlap(plate,bolt))
  # Confirm all 94 mm with the four allowed endpoint combinations. A loaded
  # closing case may only leave after the jaw has reached its OPEN endpoint.
  legal={};grid=np.unique(np.r_[np.linspace(0,7,281),np.linspace(7,94,175)])
  for label,h,far in [('closed empty slide jaw open',0,2.),('open loaded slide jaw grip',3.75,0.),('open empty slide jaw open',3.75,2.)]:
   touched=[]
   for dx in grid:
    b=both(h,float(dx),far)
    if any(b.values()):touched.append([round(float(dx),4),b])
   legal[label]=touched
  # Deliberately attempt departure before safely opening and before safely releasing the jaw.
  bad=[]
  for h,far in [(0.,0.),(1.875,2.),(1.875,0.)]:
   lo=0.;hi=.30
   assert not any(both(h,0.,far,True).values()),(slot,h,'dock')
   for _ in range(20):
    mid=(lo+hi)/2.;b=both(h,mid,far,True)
    if b['key'] or b['grip']:hi=mid
    else:lo=mid
   bad.append(dict(gate_mm=h,far_jaw_from_grip_mm=far,free_withdrawal_mm=lo,first_block_mm=hi,parts=both(h,hi+.010,far,True)))
  # Separate full-force mechanical exclusion: once the head is clear, the unlocked
  # counterfactual actually passes; a seated bolt cannot let h traverse the center.
  unbolted=both(1.875,30.,0.,True); bolted=both(1.875,30.,0.,False)
  assert not unbolted['bolt'] and bolted['bolt']
  # A held open shutter can lose some local clearance from dynamic deflection.
  # Check the entire angular range at a conservative h lower bound, and the
  # adjacent row at the upper bound, during an arbitrary cut along the X stroke.
  closest=(1e9,None)
  for h in (3.12,3.75,4.07):
   for a in (0.,10.,21.,32.,42.):
    set_pose(rotor,(0,0,dz-h),math.radians(a),(-133.,-121.,0.))
    for dx in (0.,1.,4.,12.,30.,50.,74.,94.):
     set_pose(envelope,(-79.91-dx,-144.,156.195));dist=clearance(rotor,envelope)
     if dist<closest[0]:closest=(dist,[h,a,dx])
  # The unlatched old tooth genuinely enters a stopped slide 30 mm into
  # withdrawal, independently of flap force, current, or private controller state.
  set_pose(rotor,(0,0,dz));set_pose(specimen,(-110.,-144.,156.));cut=overlap(rotor,specimen)
  assert cut and closest[0]>0
  assert not any(legal.values()),(slot,legal)
  assert all(0.009<b['first_block_mm']<.110 for b in bad),(slot,bad)
  rows.append(dict(slot=slot,working_transit=len(grid),legal_contacts=legal,deliberately_forced=bad,mechanical_bolt_rejects_midstroke=bolted['bolt'],bolt_removed_allows_midstroke=not unbolted['bolt'],unlatched_closed_tooth_hits_glass=cut,least_sampled_loaded_clear_mm=closest))
 # Conservative fitted bounds, deliberately independent from the native collision sampler.
 tan=(25.21-24.90)/44.5
 fin_slope=(.5*(1.850-1.790)+.010+.008)/20.95
 phase=14.55*fin_slope+15.28*(1.-math.cos(math.atan(fin_slope)))
 switch_dx=.5*(1.692-1.588)+.015+.018+.010
 glass_lower=-36.90-(.480+.025)-.025-.020-(9.95+1.30)*tan
 tooth_upper=CLOSED_TOOTH_INBOARD_X+phase+.025+.020
 margin=glass_lower-tooth_upper-switch_dx
 assert margin>.15
 # Actual engaged main transfer rail ±0.15 nominal, ±0.035 vertical location,
 # ±0.110 under 20 N incidental load and ±0.055 worn/dimension. Direct output
 # thrust play separately ≤0.17 mm: lower 3.75-.35-.17=3.23.
 open_lower=3.75-.35-.17
 # Even with arbitrary crank yaw the selected row is all below the glass;
 # at most 4.07 downward leaves the bottom of its adjacent row above the cover.
 assert open_lower>=3.12
 return dict(native_sha256=hashfile(native),mesh_sha256=hashfile(P/'cad/gate-mesh.npz'),kind='Digital mechanical power-removal and forced-motion trials. Held envelope 75.60 × 26.35 × 1.39 spans Z155.50–156.89 including the new 0.14-mm grounded travel, labels and cover; physical fit requires qualification.',slots=rows,
    bounds=dict(max_full_gate_switch_after_head_retreat_mm=switch_dx,max_angular_error_while_glass_exposed_deg=math.degrees(math.atan(fin_slope)),closed_tooth_X_max=tooth_upper,seated_glass_left_X_min=glass_lower,minimum_seated_gate_clearance_mm=margin,angular_gauge_required='Ground 1.800±.010 flat, 1.840±.010 slot, relative zero within .010 at R20.95, loaded deflection ≤.008 there.',direct_open_shutter_lower_mm=open_lower,physical_tooth_row_height=1.0,selected_toe_to_bottom_vertical_margin_mm=155.5-(156+.60-3.12),above_row_to_cover_vertical_margin_mm=(163.5-1.90-4.07)-156.89,
       gate_key_width_mm=[1.588,1.612],gauge_max_crossover_location_error_mm=.015,gauge_max_loaded_X_deflection_mm=.018,seat_reference_wear_mm=.010),
    conditions=['Gate X coupling face and fitted heel gauged on each real shelf. Selected glass physically seated or destination proven empty before bolt withdrawal.','Jaw remains mechanically load-holding or poses a separate independent unsafe state. Cartridge Z brake/slot not released during transfer.','All partial or contradictory readbacks remain motion-inhibited. A cut midway at true X_SLOT can leave either terminal or an intermediate; the shelf supports the glass and the hardware traps the head.'])
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('native',type=Path);p.add_argument('output',type=Path);a=p.parse_args();a.output.write_text(json.dumps(run(a.native),indent=2)+'\n')
