"""Recheck every delivered printing orientation with PrusaSlicer."""
import argparse,importlib.util,json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
here=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('slice_tools',here.parent/'magazine-travel/slice_check.py')
tools=importlib.util.module_from_spec(spec);spec.loader.exec_module(tools)
if __name__=='__main__':
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--slicer',default='prusa-slicer');a=p.parse_args()
 def check(f):
  supports=f.stem.startswith(('control-panel','rear-panel','upper-cover','hd44-panel','carrier-rail','host-gland'))
  return tools.inspect(a.slicer,f,.4,.20,supports)
 with ThreadPoolExecutor(max_workers=2) as exe:result=list(exe.map(check,sorted((here/'stl').glob('*.stl'))))
 (here/'review'/'slices.json').write_text(json.dumps(result,indent=1)+'\n')
