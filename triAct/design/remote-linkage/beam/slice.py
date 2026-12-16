"""Manifold and supported-slice check of the fit models in their supplied orientation."""
import sys,json
from pathlib import Path
P=Path(__file__).resolve().parent;sys.path.insert(0,str(P.parents[1]/'magazine-travel'));from slice_check import inspect
files=sorted((P/'cad').glob('*fit.stl'));rows=[inspect(sys.argv[1],f,.4,.15,True) for f in files]
assert len(rows)==7
(P/'review/Fit-prints.json').write_text(json.dumps(dict(parts=rows,scope='Ream and check the metalwork. Supported fit prints verify geometry and packaging only.'),indent=2)+'\n')
print('SLICED',[(r['stl'],r['layers']) for r in rows])
