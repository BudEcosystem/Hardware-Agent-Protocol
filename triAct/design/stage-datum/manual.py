"""Run the inherited full nine-station finger-pad check without changing its source or outputs."""

from pathlib import Path
import runpy, sys
import bpy, numpy as np

P = Path(__file__).resolve().parent
bpy.context.window.scene = bpy.data.scenes["Cabled Gemko field workstation"]
sys.path.insert(0, str(P.parent / "remote-linkage"))
import hand_access as hand

hand.station.stationdata = lambda: {
    n: (
        n,
        np.array(o.evaluated_get(bpy.context.evaluated_depsgraph_get()).matrix_world),
    )
    for n, o in hand.station.stations().items()
}
sys.argv = [
    sys.argv[0],
    "--",
    "--frame",
    "350",
    "--require-all",
    "--out",
    str(P / "review/hand-350.json"),
]
runpy.run_path(str(P.parent / "stage-drive/hand_check.py"), run_name="__main__")
