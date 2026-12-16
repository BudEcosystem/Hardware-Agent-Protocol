"""Use the stage-drive qualified operator approach with the exact B native."""

from pathlib import Path
import runpy
import sys
import bpy
import numpy as np

P = Path(__file__).resolve().parent
D = P.parents[1]
bpy.context.window.scene = bpy.data.scenes["Cabled Gemko field workstation"]
sys.path.insert(0, str(D / "remote-linkage"))
import hand_access as hand

hand.station.stationdata = lambda: {
    n: (
        n,
        np.array(o.evaluated_get(bpy.context.evaluated_depsgraph_get()).matrix_world),
    )
    for n, o in hand.station.stations().items()
}
frame = int(sys.argv[sys.argv.index("--") + 1]) if "--" in sys.argv else 350
sys.argv = [
    sys.argv[0],
    "--",
    "--frame",
    str(frame),
    "--require-all",
    "--out",
    str(P / "review" / f"hand-{frame}.json"),
]
runpy.run_path(str(D / "stage-drive/hand_check.py"), run_name="__main__")
