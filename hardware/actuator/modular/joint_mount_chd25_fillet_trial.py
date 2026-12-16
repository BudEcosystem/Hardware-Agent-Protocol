"""Screen sampled, attained MuJoCo joint positions before the HMS endpoint commits motion."""

from hashlib import sha256
import json
from tempfile import TemporaryDirectory
import numpy as np
from joint_mount_chd25_focus_trial import FocusPlant
from joint_mount_chd25_power_trial import HarnessLayout
from joint_mount_chd25_fillet_fit import SLOTS, native
from joint_mount_chd25_fillet_review import check_poses
from joint_mount_chd25_power_spans import DEST

FORMAT = "CHD25/five-circular-bends/v1"


def installation_bytes(rows, can=None):
    spec = dict(geometry=FORMAT, port_bend_radius_mm=48.0, jacket_mm=5.5, rows=rows)
    if can is not None:
        spec["can_harness"] = can
    return json.dumps(
        spec, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()


class RoundedHarnessTrial(FocusPlant):
    def __init__(self, layout, half_play, *, index_deg, selection, can_design=None):
        self.rows = json.loads(selection.read_bytes())["rows"]
        if [tuple(row[:2]) for row in self.rows] != SLOTS or not all(
            len(row) == 9 for row in self.rows
        ):
            raise ValueError("invalid rounded harness branch schedule")
        self.selection_sha256 = sha256(selection.read_bytes()).hexdigest()
        self.fixture = json.loads((DEST / "fixture-bounds.json").read_bytes())
        self.route_checks = []
        with TemporaryDirectory() as tmp:
            self.distances = native(tmp)
        self.can = None
        if can_design is not None:
            source = can_design.with_name("grip-replay.json")
            data = json.loads(can_design.read_bytes())
            if data["grip_sha256"] != sha256(source.read_bytes()).hexdigest():
                raise ValueError("CAN span schedule and grip arrangement differ")
            mounts = json.loads(source.read_bytes())["placements"]
            self.can = dict(
                geometry="CHD25/three-fillet-CAN/v1",
                jacket_mm=9.5,
                radius_mm=100.0,
                placements=[
                    {k: m[k] for k in ("joint", "clock_deg", "shift_z_mm")}
                    for m in mounts
                ],
                rows=data["rows"],
            )
            if len(self.can["rows"]) != 5 or [m["joint"] for m in mounts] != list(
                range(1, 7)
            ):
                raise ValueError(
                    "CAN schedule requires five spans and six ordered grips"
                )
        super().__init__(
            HarnessLayout.install(layout, installation_bytes(self.rows, self.can)),
            half_play,
            index_deg=index_deg,
        )

    def move(self, initial, target, *args, samples=None, **kwargs):
        track = samples if samples is not None else []
        end = super().move(initial, target, *args, samples=track, **kwargs)
        keep = [np.asarray(track[0][0])]
        for angles, _ in track[1:-1]:
            q = np.asarray(angles)
            if np.max(np.abs(q - keep[-1])) >= 0.75:
                keep.append(q)
        keep.append(np.asarray(track[-1][0]))
        checks = []
        for start in range(0, len(keep), 32):
            checks.extend(
                check_poses(
                    self.rows,
                    np.array(keep[start : start + 32]),
                    32,
                    self.distances,
                    self.fixture,
                )
            )
        limits = ("jacket_lower_mm", "fixture_lower_mm", "body_envelope_lower_mm")
        if self.can:
            from joint_mount_chd25_can_span_review import batch_clearance

            for start in range(0, len(keep), 32):
                qs = np.array(keep[start : start + 32])
                body, _, pairs, _, _ = batch_clearance(
                    self.can,
                    self.can["rows"],
                    self.rows,
                    qs,
                    self.distances,
                    self.fixture,
                )
                for r, eg, cg in zip(
                    checks[start : start + len(qs)], body, pairs, strict=True
                ):
                    r.update(
                        can_hardware_lower_mm=float(eg), can_pair_lower_mm=float(cg)
                    )
            limits += ("can_hardware_lower_mm", "can_pair_lower_mm")
        worst = min(checks, key=lambda x: min(x[k] for k in limits))
        key = min(limits, key=worst.get)
        self.route_checks.append(
            dict(
                requested_deg=list(target),
                private_twin_samples=len(track),
                geometry_samples=checks,
                accepted=worst[key] > 0,
                limiting_check=key,
            )
        )
        if worst[key] <= 0:
            self.recorded = np.empty((0, 2))
            raise ValueError(
                f"moving harness clearance unresolved before publication: {key} {worst[key]:.3f} mm"
            )
        return end
