"""Tie downstream results to the saved review article and record the cut-power rejection."""
from pathlib import Path
import hashlib,json
P=Path(__file__).resolve().parent
R=P/'review'
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def read(name):return json.loads((R/name).read_text())
def main():
    scene=sha(R/'First-pickup.blend');names=[f'sweep-{i}.json' for i in range(1,7)]
    for name in names+['linear-sweeps.json','gate-solids.json','nose-clearance.json','index-contact.json','index-margin.json']:
        assert read(name)['native_sha256']==scene,name
    bodies=read('gate-solids.json')['samples']
    sweeps=read('linear-sweeps.json')['tests']
    cases=[]
    for name in names:
        x=read(name)
        assert x['frames']==list(range(1,313))
        allowed=['Pickup | FP01 common machined tapped backplate <> Workstation • floating sole','Pickup | FP01 fixed channel with two keeper tines <> Workstation • sand shell']
        allowed += ['Pickup | FP01 fixed channel with two keeper tines <> Stored slide '+str(i).zfill(2) for i in (1,2,3,5,6)]
        assert set(x['pairs']).issubset(allowed)
        cases.append(dict(slot=x['slots'][0],frames=len(x['frames']),surface_registrations=list(x['pairs'])))
    assert all(not y['contacts'] for y in sweeps if 'slot' in y)
    assert all(not y[k] for y in bodies for k in ('shaft_vs_frame','rocker_vs_frame','rocker_vs_shaft','rocker_vs_yoke'))
    cut=max(sum(r[0] for r in y['stalled_glass_cut']) for y in bodies)
    assert abs(cut-.9)<1e-6
    index=read('index-margin.json')['tests']
    assert index[4]['per_axis_xy_error_mm']==[.3,.3] and index[4]['overlapping_triangle_prisms']==0 and index[5]['overlapping_triangle_prisms']>0
    files=[f for f in P.rglob('*') if f.is_file() and '__pycache__' not in f.parts and f!=R/'study.json']
    out=dict(decision='Separate first-article comparison. The unattended first exchange fails the loss-of-power test. Do not use this candidate to authorize motion or substitute it into the reviewed workstation.',
             native_sha256=scene,parent='29c5e7a9fb0f1f93e0c37e65b9613b0109e6e39bada6bca63ed67b8f5907a073',
             selected_slots=cases,total_frames=1872,continuous_xy_traversals=24,continuous_index_travel_mm=37.5,
             continuous_index_shell_frame_margin_per_axis_mm=.3,nose_to_neighbor_lower_mm=read('nose-clearance.json')['remaining_neighbor_x_clearance_lower'],
             gate_pose_count=len(bodies),stalled_slide_closed_overlap_mm3=cut,unquoted=['mechanically maintained gate keep-clear through partial occupancy','load-independent retention of a partly transported glass','gate actuator matching and direct output sensing','fit/inspection/proof on actual cassette and glass'],
             files={str(f.relative_to(P)):sha(f) for f in sorted(files)})
    (R/'study.json').write_text(json.dumps(out,indent=2)+'\n')
if __name__=='__main__':main()
