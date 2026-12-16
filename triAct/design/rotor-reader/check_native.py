"""Reopen, verify unchanged station datums and extract exact installed geometry."""

from pathlib import Path
import hashlib, sys, json
import bpy, numpy as np

P = Path(__file__).resolve().parent
sys.path.insert(0, str(P.parent / "service-fit/workstation"))
import check as c

scratch = Path(sys.argv[sys.argv.index("--") + 1])
scratch.mkdir(exist_ok=True)
stage = bpy.data.scenes["Cabled Gemko field workstation"]
bpy.context.window.scene = stage
stage.frame_set(350)
dg = bpy.context.evaluated_depsgraph_get()
parts, _ = c.gather()
native = Path(bpy.data.filepath)
old = json.loads(
    (P.parent / "clutch-reader/revision-b/review/installed.json").read_text()
)
R = {}
for st, o in c.stations().items():
    mat = np.array(o.evaluated_get(dg).matrix_world)
    assert np.max(np.abs(mat - np.array(old["stations"][st]["station_matrix"]))) < 1e-6
    sh = [p for p in parts if p.instance_root == st]
    found = [p for p in sh if p.name.startswith("Rotor |")]
    assert len(found) == 75, (st, len(found))
    sha = lambda name: next(p.local for p in sh if p.name == name)
    deck = next(p for p in sh if p.name == "Cartridge | Seat with four-way lead comb")
    hl = [p for p in sh if "jacket" in p.name.lower() and "Sensor jacket" not in p.name]
    assert len(hl) == 1, (st, hl)
    R[st] = {
        "station_matrix": mat.tolist(),
        "rotor_reader_count": len(found),
        "motor_shaft": sha("Selected winding / variable shaft"),
        "cut_deck": deck.local,
        "cut_jacket": hl[0].local,
        "matched_clutch": sha("Spindle | 03 Tapped selector fork"),
    }
    if st in ("Focus • fine", "Focus • coarse", "Aperture iris", "Condenser height"):
        arr = {}
        for i, p in enumerate(sh):
            arr["v" + str(i)] = (p.xyz - mat[:3, 3]) @ mat[:3, :3]
            arr["f" + str(i)] = p.faces
        np.savez_compressed(
            scratch / ("core-" + st.replace(" • ", "-").replace(" ", "-") + ".npz"),
            names=[p.name for p in sh],
            **arr,
        )
c.physical_deps()
assert len(R) == 9
field_count = sum(1 for p in parts if p.name.startswith("Rotor field |"))
assert field_count == 9
p = P / "review/native.json"
p.write_text(
    json.dumps(
        {
            "native_sha256": hashlib.sha256(native.read_bytes()).hexdigest(),
            "base_sha256": stage["rotor_reader_original_sha256"],
            "stations": R,
            "external_branch_count": field_count,
            "Runtime_linked_dependencies": [],
            "head_registration_digest": stage["rotor_reader_pcb_pose_sha256"],
        },
        indent=2,
        ensure_ascii=False,
    )
    + "\n"
)
