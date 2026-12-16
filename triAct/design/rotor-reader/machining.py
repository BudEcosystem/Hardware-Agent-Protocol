"""Neutral reference solids for locally modifying a factory-matched lower deck and jacket."""
from pathlib import Path
import json
import zipfile
import tempfile
import cadquery as cq
import numpy as np
from solids import SCREWS, box, bore, cylinder, floor_window, unite
from wires import mesh, PIN, D
P=Path(__file__).resolve().parent
with tempfile.TemporaryDirectory() as root:
    folder=Path(root)
    negative={
        '01-Radial-jacket-bore':bore(),
        '02-Cassette-and-target-deck-window':floor_window(),
        '03-Bezel-relief':unite(box(-20.62,-11.27,-8.44,5.99,18.01,19.10),*[cylinder(x,y,18.01,2.02,1.1) for x,y in SCREWS]),
        '04-Add-positive-support-bosses-before-window':unite(*[cylinder(x,y,19.50,1.95,2.46) for x,y in SCREWS]),
    }
    for k,s in negative.items():
        target=folder/(k+'.step');cq.exporters.export(s,str(target))
        assert cq.importers.importStep(str(target)).val().isValid()
    # The native models each compensated formed-wire relief as a triangulated
    # cut. These exact same tubes in local millimeters can be cut or gated by a
    # machinist after probing the existing deck. Do not fuse open render shells.
    q=np.load(P/'cad/internal.npz')
    import trimesh
    for i,n in enumerate(PIN,1):
        c=q[n]
        ends=np.vstack([c,c[-1]+3*D]);vv,ff=mesh(ends[:-1:15],.49)
        sh=trimesh.Trimesh(vv,ff,process=True)
        assert sh.is_watertight
        sh.export(folder/(f'05-{i}-{n}-wire-relief-negative.stl'))
    (folder/'Read-me.txt').write_text('Millimetres. All solids share the same cartridge-local axes as the PDF and native. 01–03 and the six 05 wire tubes remove material. 04 adds the two retaining bosses BEFORE applying 02. The filed complete reference mesh can contain non-manifold faces inherited from the illustrative shell/deck. Do not directly print the illustrative mesh as a structural cartridge. Reconstruct the measured receiving surfaces on the first article, machine/print a dimensioned fresh deck, and inspect each original bearing/nut/stay load path. These cutters do not certify bulk strength, OEM construction or tolerances.\n')
    with zipfile.ZipFile(P/'cad/Installation-tool-solids.zip','w',zipfile.ZIP_DEFLATED) as z:
        for file in sorted(folder.iterdir()):z.write(file,file.name)
