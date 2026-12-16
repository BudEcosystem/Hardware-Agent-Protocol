"""Reselect the service camera views obstructed by the candidate joint housing."""

from copy import deepcopy
import numpy as np
from assembly_scan.edge_survey import station_plan
from assembly_scan.scan_motion.positioner import read
from assembly_scan.scan_motion.supported_views import (
    Supported,
    SurveyScene,
    socket_view,
)
from assembly_scan.scan_motion.supported_route import build
from assembly_scan.scan_motion.carriage_camera_release import save
from assembly_scan.socket_range import pose
from assembly_scan.tracker_fixture import installed_parts
from assembly_scan.washer_profile import head_pose
from joint_mount_chd_commission import SIM, MESH, CandidateLayout
from kit import ROOT


def survey():
    layout = CandidateLayout.read(SIM / "13000/layout.json")
    rows = read(SIM / "service.json")["stations"]
    old = read(ROOT / "generated/scanner-positioner/views-65-wrist.json")
    result = deepcopy(old)
    result["assembly"] = layout.identity
    support = Supported(MESH, wrist=True)
    frames, _ = layout.frames([0] * layout.axes)
    optics = SurveyScene(installed_parts(layout, frames), support)
    corrections = []
    for row, station in zip(rows, result["stations"], strict=True):
        frame = frames[row["seam"]]
        side1, side2, socket = station["views"]
        assert station["station"] == f"{row['seam']}-{row['station']}"

        def cleared(view):
            return support.approach(np.array(view["eye_mm"]), np.array(view["basis"]))

        if not all(cleared(v) for v in (side1, side2)):
            pair = station_plan(
                optics, frame, row, pitched=True, witness=True, pickup=True
            )
            if "angles" not in pair:
                raise ValueError(
                    f"no accessible service view pair at {station['station']}: {pair['tried']}"
                )
            station["pair"] = pair
            for view, az in zip((side1, side2), pair["angles"], strict=True):
                eye, basis = head_pose(frame, dict(row, entry_deg=az))
                view.update(eye_mm=eye.tolist(), basis=basis.tolist(), azimuth_deg=az)
            corrections.append(station["station"] + "/pair")
        if not cleared(socket):
            selected = socket_view(optics, frame, row, socket)
            if selected is None:
                raise ValueError(
                    f"no accessible service socket at {station['station']}"
                )
            eye, basis = pose(
                frame,
                row["axis_origin_mm"],
                selected["tilt_deg"],
                selected["azimuth_deg"],
            )
            socket.update(eye_mm=eye.tolist(), basis=basis.tolist(), **selected)
            corrections.append(socket["site"])
    result["reselected"] = corrections
    save(SIM / "scanner/service-views.json", result)
    route = build(MESH, wrist=True, survey=result)
    route["assembly"] = layout.identity
    save(SIM / "scanner/service-program.json", route)
    print("reselected service views", corrections, flush=True)


if __name__ == "__main__":
    survey()
