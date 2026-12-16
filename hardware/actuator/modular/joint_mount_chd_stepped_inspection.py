"""Run an indexed specimen inspection with image acknowledgement between wrist steps."""

from joint_mount_chd_camera_steps import CameraSteps
from joint_mount_chd_refusal_readback import ReadbackInspection
from joint_mount_chd_tilt_bench import write_json


class SteppedInspection(ReadbackInspection):
    async def inspect(self, model, trace, decision):
        op = self.op.operator
        steps = CameraSteps(op, self.folder)
        op.drive_knob = steps.drive
        try:
            return await super().inspect(model, trace, decision)
        finally:
            op.drive_knob = steps.original
            write_json(self.folder / "camera-steps.json", steps.records)
            write_json(
                self.folder / "step-camera-operations.json",
                [
                    c
                    for c in op.optical.calls
                    if c["name"] == "stream_frames" and c["args"]["count"] == 8
                ],
            )
