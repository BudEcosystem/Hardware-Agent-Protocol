"""Run the six-axis socket, passive focus drive and recorded bead camera through HMS."""

import argparse
import asyncio
import json
import math
from itertools import product
from xml.etree import ElementTree as ET
from pathlib import Path

import mujoco
import numpy as np
from workcell.microscope_acceptance.acceptance import sources, save

sources()

from joint_mount_chd25_pickup_rack import DEST, Fitted25, PickupRack, solve_pose, target
from pickup_guide_geometry import (
    BORE_RADIUS,
    JOURNAL_RADIUS,
    CURVATURE,
    ENTRY,
    THROAT,
    EXIT,
)
from pickup_dimensions import STATIONS
from rack_bead_focus import RecordedRig
from bead_volume import BeadCamera
from experiment import workstation
from mcp_trial import run_arm
from ollama_decision import decide
from joint_mount_chd_claude_provider import ClaudeReader, Unavailable, MODEL
from claude_api import Claude
from twin import DT, vec
from kit import transform

FOCUS = STATIONS["focus"]
SEAT = target(FOCUS, 0)
MODEL_LOCAL = "qwen3:4b-instruct-2507-q4_K_M"


class DisconnectedFocus(BeadCamera):
    """The output encoder turns while the objective remains at its initial focal plane."""

    def expose(self, dial, rng):
        return super().expose({**dial, "focus": 0.0}, rng)


class FocusPlant(PickupRack):
    """Resolve the selected socket/shaft pair inside its registered mating corridor."""

    def build_scene(self, layout):
        xml, groups = super().build_scene(layout)
        root = ET.fromstring(xml)
        world = root.find("worldbody")
        for name, azimuth in STATIONS.items():
            frame = target(azimuth, 0)
            point = frame[:3, 3] + 45 * frame[:3, 2]
            ET.SubElement(
                world,
                "geom",
                name="guide-" + name,
                type="box",
                size=".015 .024 .017",
                pos=vec(point / 1000),
                euler=f"0 0 {azimuth}",
                contype="0",
                conaffinity="0",
            )
        return ET.tostring(root, encoding="unicode"), groups

    def __init__(self, layout, half_play, *, index_deg=0.0):
        self.half_play = half_play
        self.index_deg = index_deg
        self.shaft_positions = dict.fromkeys(STATIONS, 0.0)
        self.station = "focus"
        self.candidate = None
        super().__init__(layout, overhead=True)
        ids = self.model.geom
        added = np.array(
            list(
                product(
                    [
                        i
                        for i in range(self.model.ngeom)
                        if ids(i).name.startswith(("rigid-tool-", "m"))
                    ],
                    [ids("guide-" + key).id for key in STATIONS],
                )
            )
        )
        self.clearance_pairs = np.vstack((self.clearance_pairs, added))
        radii = self.model.geom_rbound
        self.clearance_radius_sq = np.r_[
            self.clearance_radius_sq,
            (radii[added[:, 0]] + radii[added[:, 1]] + 0.100000001) ** 2,
        ]
        self.select_station("focus")

    def select_station(self, name):
        if self.candidate is not None:
            raise ValueError("cannot select a station during motion")
        self.station = name
        self.seat = target(STATIONS[name], 0)
        ids = self.model.geom
        self.pair = np.array([ids("rigid-tool-2").id, ids(name + "-arbor").id])
        self.port = np.isin(
            self.clearance_pairs[:, 0], [ids("rigid-tool-2").id, ids("rigid-tool-1").id]
        ) & (self.clearance_pairs[:, 1] == ids("guide-" + name).id)
        assert self.port.sum() == 2
        self.mating = np.all(self.clearance_pairs == self.pair, axis=1)
        assert self.mating.sum() == 1

    @property
    def arbor_deg(self):
        return self.shaft_positions[self.station]

    @arbor_deg.setter
    def arbor_deg(self, value):
        self.shaft_positions[self.station] = value

    def clearance(self, d):
        tool = d.site("tcp")
        orientation = self.seat[:3, :3].T @ tool.xmat.reshape(3, 3)
        local = self.seat[:3, :3].T @ (1000 * tool.xpos - self.seat[:3, 3])
        roll = (
            math.degrees(math.atan2(orientation[1, 0], orientation[0, 0]))
            - self.index_deg
        )
        mouth = local + 50 * orientation[:, 2]
        # Coordinates from the fully seated flange. The shaft enters at mouth Z=42.
        # A 25 mm withdrawal puts the mouth at Z=25; guide entry is at Z=30.
        aligned = False
        if 26.5 <= mouth[2] and np.linalg.norm(mouth[:2]) < 3 and mouth[2] < 54:
            direction = orientation[:, 2]
            if (
                direction[2] < 0.99999
                or mouth[2] > 50.15
                or np.linalg.norm(mouth[:2]) > 0.25
            ):
                raise ValueError(
                    f"{self.station} approach tilt or insertion depth exceeded"
                )
            nose = mouth[2] - 60
            near = max(ENTRY, nose - 15 * direction[2])
            far = min(EXIT, nose)
            if near <= far:
                # Bound shaft tilt over the occupied journal. For the curved inlet
                # the larger endpoint offset and smaller bore give a conservative test.
                cuts = sorted({near, far, *[k for k in (THROAT,) if near < k < far]})
                for start, end in zip(cuts, cuts[1:]):
                    lateral = max(
                        np.linalg.norm(
                            local[:2]
                            + (z + 60 - local[2]) * direction[:2] / direction[2]
                        )
                        for z in (start, end)
                    )
                    clearance = (
                        BORE_RADIUS
                        + CURVATURE * max(THROAT - end, 0) ** 2
                        - JOURNAL_RADIUS / direction[2]
                    )
                    if lateral > clearance:
                        raise ValueError(
                            f"{self.station} journal exceeds guide by {lateral - clearance:.4f} mm"
                        )
            aligned = True
            if mouth[2] >= 41.9:
                shaft = (
                    self.candidate["shaft"]
                    if self.candidate is not None
                    else self.arbor_deg
                )
                slack = roll - shaft
                if abs(slack) > self.half_play + 0.15 and mouth[2] < 49.8:
                    raise ValueError("unseated socket crossed a drive flat")
                if self.candidate is not None and mouth[2] >= 49.8:
                    self.candidate["shaft"] = float(
                        np.clip(shaft, roll - self.half_play, roll + self.half_play)
                    )
        if self.candidate is not None:
            self.candidate["samples"].append((roll, self.candidate["shaft"]))
        if not aligned:
            return super().clearance(d)
        # Keep every other module, table and fixture pair in the original screen.
        pairs = self.clearance_pairs
        diff = d.geom_xpos[pairs[:, 0]] - d.geom_xpos[pairs[:, 1]]
        near = (np.einsum("ij,ij->i", diff, diff) <= self.clearance_radius_sq) & ~(
            self.mating | self.port
        )
        return min(
            (
                mujoco.mj_geomDistance(self.model, d, int(a), int(b), 0.1, None)
                for a, b in pairs[near]
            ),
            default=0.1,
        )

    def move(self, *args, **kwargs):
        self.candidate = dict(shaft=self.arbor_deg, samples=[])
        try:
            end = super().move(*args, **kwargs)
            self.recorded = np.array(self.candidate["samples"])
            return end
        finally:
            self.candidate = None


class MotionRefused(RuntimeError):
    """A leased motion ended with a confirmed no-effect device refusal."""


async def motion_channel(session, plant, rig, optical, moves):
    async def rpc(tool, **kwargs):
        result = await session.call_tool(tool, kwargs)
        data = result.structured_content
        if not data or "error" in data:
            raise RuntimeError(str(data or result.content))
        return data

    found = await rpc("bhms_find")
    did = found["devices"][0]["deviceId"]

    async def pose():
        return (
            await rpc(
                "bhms_read",
                device_id=did,
                property="joint_positions",
                fresh=True,
            )
        )["observation"]["value"]

    async def move(label, q, turn=False):
        op = (
            await rpc(
                "bhms_invoke",
                device_id=did,
                action="move_to",
                arguments=dict(
                    configuration=plant.layout.identity,
                    target=list(q),
                    synchronized=True,
                ),
                operation_key="six-focus-" + str(len(moves)),
                wait_ms=5000,
            )
        )["operation"]
        while op["state"] in ("accepted", "dispatching", "running"):
            op = (
                await rpc(
                    "bhms_operation",
                    operation_id=op["operationId"],
                    wait_ms=15000,
                )
            )["operation"]
        moves.append(
            dict(
                label=label,
                station=plant.station,
                state=op["state"],
                lease=op.get("leaseId"),
                id=op["operationId"],
                error=op.get("error"),
            )
        )
        if (
            op["state"] == "failed"
            and op.get("leaseId")
            and op.get("effect") == "none"
            and (op.get("error") or {}).get("mayHaveActed") is False
        ):
            moves[-1].update(effect=op["effect"], settled_deg=await pose())
            raise MotionRefused(str(moves[-1]))
        if op["state"] != "completed" or not op["leaseId"]:
            raise RuntimeError(str(moves[-1]))
        observed = await pose()
        assert np.max(np.abs(np.array(observed) - q)) < 0.08
        moves[-1]["settled_deg"] = observed
        path = plant.recorded
        # Play only accepted and published trajectories into the passive drive.
        if turn:
            shaft = path[:, 1]
            speeds = np.r_[0, np.diff(shaft) / DT]
            await rig.transmit(plant.station, list(zip(shaft, speeds)), optical)
            moves[-1].update(
                socket_roll_deg=float(path[-1, 0]),
                arbor_start_deg=float(shaft[0]),
                arbor_end_deg=float(shaft[-1]),
                ticks=len(path),
            )
        elif np.ptp(path[:, 1]) > 0.015:
            raise ValueError("unexpected shaft drive during transfer")
        plant.arbor_deg = float(path[-1, 1])
        return observed

    return move


async def episode(root, case, provider, local_model):
    fit = json.loads((DEST / "guided-step-fit.json").read_bytes())[
        "aligned_geometric_half_play_deg"
    ]
    plant = FocusPlant(Fitted25.read(DEST / "assembly.json"), fit)
    rig = RecordedRig(
        "development",
        root,
        field="original",
        native_readers=True,
        jam="focus" if case == "jam" else None,
        wall_period=0.025,
    )
    if case == "uncoupled":
        rig.camera_model = DisconnectedFocus(field="original")
    seeds = json.loads((DEST / "station-screen.json").read_bytes())["stations"][
        "focus"
    ]["pose_deg"]
    trace = []
    moves = []
    observations = []
    diagnostic = {}
    decisions = []
    claude = (
        ClaudeReader("anthropic-api", Claude())
        if provider == "anthropic-api"
        else ClaudeReader("claude-code")
        if provider == "claude"
        else None
    )
    fallback = False
    async with workstation(rig) as optical:

        async def operate(session):
            move = await motion_channel(session, plant, rig, optical, moves)

            async def observe(label):
                dial = await optical.call("read_dials")
                frames = await optical.call("stream_frames", count=3)
                assert len(frames) == 3 and all(
                    b["seq"] > a["seq"] for a, b in zip(frames, frames[1:])
                )
                if observations:
                    assert frames[0]["seq"] > observations[-1]["frames"][-1]["seq"]
                obs = dict(
                    label=label,
                    dial_deg=dial["focus"],
                    signal_dn=float(np.median([f["spot_signal_dn"] for f in frames])),
                    frames=frames,
                )
                observations.append(obs)
                return obs

            async def choose(prompt, choices):
                nonlocal fallback
                if claude is not None and not fallback:
                    try:
                        answer = await claude.decide(MODEL, prompt, choices, trace)
                    except Unavailable:
                        fallback = True
                if claude is None or fallback:
                    answer = await decide(
                        local_model, prompt, choices, trace, record_identity=True
                    )
                decisions.append(answer)
                return answer

            baseline = await observe("initial")
            q = await move("transfer", solve_pose(plant, target(FOCUS, 50), seeds))
            q = await move("withdrawn", seeds)
            for w in (19, 16, 13, 10, 7, 4, 2, 0):
                q = await move(
                    "insert-" + str(w), solve_pose(plant, target(FOCUS, w), q)
                )

            async def rotate(deg):
                return await move(
                    "socket-" + str(deg),
                    solve_pose(plant, SEAT @ transform(roll_z=deg), q),
                    True,
                )

            q = await rotate(8)
            first = await observe("probe-8-deg")
            delta = first["dial_deg"] - baseline["dial_deg"]
            clearance_remaining = fit - abs(moves[-1]["socket_roll_deg"])
            probe_consistent = clearance_remaining > 0 and abs(delta) <= 1
            diagnostic["probe_consistent_with_free_play"] = probe_consistent
            prompt = (
                "Inspect the microscope focus dial. A probe has completed. "
                + json.dumps(
                    dict(
                        socket_travel_deg=moves[-1]["socket_roll_deg"],
                        free_play_remaining_deg=clearance_remaining,
                        downstream_change_deg=delta,
                        probe_within_free_play=clearance_remaining > 0,
                        downstream_stationary=abs(delta) <= 1,
                    )
                )
                + " Choose take_up to perform the focus stroke when both measured probe checks are true. Choose hold on an unexpected probe result."
            )
            choice = await choose(prompt, ["take_up", "hold"])
            if choice == "take_up" and not probe_consistent:
                diagnostic["rejected_probe_action"] = True
                choice = "hold"
            if choice == "take_up":
                q = await rotate(48)
                last = await observe("focus-stroke")
                relative = last["dial_deg"] - baseline["dial_deg"]
                gain = last["signal_dn"] - baseline["signal_dn"]
                margins = dict(
                    lower_dial_deg=relative - 25,
                    upper_dial_deg=40 - relative,
                    image_dn=gain - 8,
                )
                diagnostic.update(
                    margins=margins,
                    measurements_pass=all(v >= 0 for v in list(margins.values())[:2])
                    and margins["image_dn"] > 0,
                )
                prompt = (
                    "Decide whether the simulated microscope focus stroke succeeded. The instrument reports two independent acceptance checks. "
                    + json.dumps(
                        dict(
                            dial_advance_deg=round(relative, 2),
                            dial_in_required_range=25 <= relative <= 40,
                            image_signal_gain_dn=round(gain, 1),
                            image_improved_above_threshold=gain > 8,
                        )
                    )
                    + " Choose verified when both checks are true. Choose hold if either check is false."
                )
                choice = await choose(prompt, ["verified", "hold"])
                if choice == "verified" and not diagnostic["measurements_pass"]:
                    diagnostic["rejected_false_acceptance"] = True
                    choice = "hold"
            # Withdraw along the observed clock, avoiding a reversal across the drive flats.
            clock = plant.recorded[-1, 0]
            for w in (2, 4, 7, 10, 13, 16, 19, 25, 50):
                q = await move(
                    "withdraw-" + str(w),
                    solve_pose(plant, target(FOCUS, w) @ transform(roll_z=clock), q),
                )
            await move("unclock-clear", solve_pose(plant, target(FOCUS, 50), q))
            await move("park", [0.0] * 6)
            return choice

        outcome = "interrupted"
        try:
            outcome = await run_arm(plant.layout, operate, twin=plant)
        finally:
            save(
                root / "trace.json",
                dict(
                    case=case,
                    provider=provider,
                    system_disposition=outcome,
                    local_model=local_model,
                    diagnostic=diagnostic,
                    provider_attempts=claude.attempts if claude else [],
                    moves=moves,
                    observations=observations,
                    provider_trace=trace,
                    decisions=decisions,
                    motion_bursts=rig.motion_frames,
                    motion_burst_input="wrist_deg records the transmitted arbor angle entering the passive spindle",
                    native_reader_witnesses=rig.witnesses,
                    model_ticks=plant.ticks,
                    camera_crop_sha256=rig.camera_model.spec.sha,
                    centered_half_play_deg=fit,
                ),
            )
    if outcome not in ("verified", "hold"):
        raise ValueError(outcome)
    return outcome


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=["healthy", "jam", "uncoupled"])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument(
        "--provider", choices=["claude", "anthropic-api", "ollama"], default="ollama"
    )
    parser.add_argument("--local-model", default=MODEL_LOCAL)
    args = parser.parse_args()
    print(asyncio.run(episode(args.out, args.case, args.provider, args.local_model)))
