"""Slice the supplied fit parts and bind layer counts to their STL hashes."""
import argparse,importlib.util,json
from pathlib import Path
H=Path(__file__).resolve().parent
p=argparse.ArgumentParser();p.add_argument('--slicer',default='prusa-slicer');args=p.parse_args()
spec=importlib.util.spec_from_file_location('slices',H.parent/'magazine-travel/slice_check.py')
mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
rows=[mod.inspect(args.slicer,path,.4,.15,False) for path in sorted((H/'review').glob('*.stl'))]
assert len(rows)==3
(H/'review/slices.json').write_text(json.dumps(rows,indent=2)+'\n')
