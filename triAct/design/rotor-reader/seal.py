"""Assemble digest-bound evidence only after each native and visibility test passes."""
from pathlib import Path
import json,hashlib
P=Path(__file__).resolve().parent
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def main():
    r=P/'review';pair=P/'pair/review';mains={k:sha(f) for k,f in {'combined':r/'Complete-workstation.blend','rotor':r/'Rotor-workstation.blend','stage_pair':pair/'Stage-pair-workstation.blend'}.items()}
    groups={'combined':['hand-access.json','bridge-fit.json','preservation.json','combined-stage.json','combined-stage-timeline.json','integration.json','stand-clearance.json','complete-renders.json',*[f'harness-{i}.json' for i in (350,431,495,803,1211)]],'rotor':['phase-motion.json','first-article-interfaces.json','fit.json','native.json','renders.json'],'stage_pair':['camera/readings.json']}
    files={}
    for name,paths in groups.items():
        for p in paths:
            raw=json.loads((r/p).read_text());assert raw['native_sha256']==mains[name],(name,p)
            files['review/'+p]=sha(r/p)
            if p.startswith('harness-'):
                assert all(x['min_lower_mm']>0 for x in raw['axes'].values())
                assert all(n>0 for x in raw['axes'].values() for n in x.get('independent_neighbour_lower_mm',{}).values())
    for p in sorted((P/'cad').glob('*')):files[str(p.relative_to(P))]=sha(p)
    for p in [r/'guide-slices.json',r/'wire-shape.json',r/'field.json',r/'guide.json',r/'branches.json',*sorted(r.glob('*.png')),*sorted((r/'camera').glob('*.png')),r/'camera/Range.jpg']:files[str(p.relative_to(P))]=sha(p)
    ele=P.parents[1]/'electronics/rotor-reader';targets={'head':next(ele.glob('*.kicad_pcb')),'bridge carrier':next((ele/'carrier').glob('*.kicad_pcb'))}
    ev={'native_sha256':mains,'electrical_board_sha256':{k:sha(f) for k,f in targets.items()},'documents':files,'qualification':'Native engineering and registered synthetic optics only. The physical motor and measured stage have not been commissioned.'}
    (r/'release.json').write_text(json.dumps(ev,indent=2)+'\n')
if __name__=='__main__':main()
