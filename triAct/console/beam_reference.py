"""Single-pulse, released-power beam selection for the independently registered native stand."""

import hashlib
import json
import math
from pathlib import Path
from uuid import uuid4

from .micrometer import Calibration
from .micrometer_bench import write_json

ROOT = Path(__file__).parent / "review" / "beam-reference"
REGISTRATION_SHA256 = "f7874b3c17aa62bf3751a3cde4a3a10ddbe9e0a593e26abf4e8914230197b276"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def registration():
    path = ROOT / "registration.json"
    if digest(path) != REGISTRATION_SHA256:
        raise ValueError("The published AX08 fixture registration has changed.")
    profile = json.loads(path.read_text())
    if (
        profile["scope"] != "native-fixture-only"
        or profile["format"] != 1
        or digest(ROOT / "arrivals.json") != profile["arrivals_sha256"]
        or digest(ROOT / "load.json") != profile["load_sha256"]
    ):
        raise ValueError(
            "Native optical registration does not match its commissioning evidence."
        )
    entries = json.loads((ROOT / "arrivals.json").read_text())
    if (
        len(entries) < 4
        or [v["port"] for v in entries] != ["camera", "ocular"] * (len(entries) // 2)
        or profile["motor_window"]
        != [min(e["motor"] for e in entries), max(e["motor"] for e in entries)]
        or profile["maximum_departure_pulses"]
        != max(e["first_transit_pulse"] for e in entries)
    ):
        raise ValueError(
            "Registration bounds disagree with independent optical metrology."
        )
    validate_step_budget(profile)
    return profile


def validate_step_budget(profile):
    step = profile["maximum_single_step_mm"]
    overshoot = profile["dynamic_overshoot_mm"]
    boundary = profile["boundary_uncertainty_mm"]
    error = overshoot + 2 * boundary
    width = profile["seat_half_width_mm"]
    hard = profile["physical_stop_beyond_seat_centre_mm"]
    if (
        not all(math.isfinite(x) for x in (step, error, width, hard))
        or min(step, width, hard) <= 0
        or min(overshoot, boundary) < 0
        or step + error >= min(2 * width, width + hard)
    ):
        raise ValueError(
            "A released single pulse could miss the optical seat or reach the mechanical stop."
        )


class BeamReference:
    def __init__(self, profile, memory_directory, firmware):
        self.profile = profile
        identity = {**profile, "firmware_sha256": firmware}
        self.key = hashlib.sha256(
            json.dumps(identity, sort_keys=True).encode()
        ).hexdigest()
        self.memory = Calibration(Path(memory_directory) / "beam-reference", self.key)
        self.failed = False

    async def capture(self, device):
        if self.failed or "beam_path" in device.unreferenced:
            raise RuntimeError("The AX08 optical reference was lost before capture.")
        ident = device.camera.descriptor["optics_id"]

        async def sample():
            obs = (
                await device.camera.clients[ident].properties_read(
                    ident, "beam_selector_seat", fresh=True
                )
            ).observation
            if (
                obs.quality != "valid"
                or obs.evidence != "simulated"
                or obs.value not in ("camera", "ocular")
            ):
                raise RuntimeError(
                    "AX08 needs an independent seated optical witness for capture."
                )
            return obs

        before = await sample()
        if (await device.camera.optical_observation()).value[
            "beam_path"
        ] != before.value:
            raise RuntimeError(
                "Stand optical state disagrees with the current AX08 port."
            )
        capture = await device.camera.snap()
        after = await sample()
        if (
            after.epoch != before.epoch
            or after.sequence <= before.sequence
            or after.value != before.value
        ):
            raise RuntimeError("AX08 changed during exposure; discard this frame.")
        capture[2]["beam_witness"] = dict(
            port=after.value,
            device=ident,
            epoch=after.epoch,
            sequence_before=before.sequence,
            sequence_after=after.sequence,
        )
        return capture

    async def seek(self, device, target):
        if self.failed:
            raise RuntimeError(
                "AX08 needs a new independent reference after the previous refusal."
            )
        profile = self.profile
        channel = device.rack.channels["beam_path"]
        client, ident = channel.client, channel.device
        optics = device.camera.descriptor["optics_id"]
        if optics != profile["sensor"]:
            raise RuntimeError("AX08 optical witness identity mismatch.")
        lease = (await client.leases_acquire([ident], 6000)).lease.lease_id
        moved = False
        last_sequence = None
        witness_epoch = None

        async def probe():
            nonlocal last_sequence, witness_epoch
            obs = (
                await device.camera.clients[optics].properties_read(
                    optics, "beam_selector_seat", fresh=True
                )
            ).observation
            if (
                obs.quality != "valid"
                or obs.evidence != "simulated"
                or obs.value not in ("camera", "ocular", "transit")
                or (
                    last_sequence is not None
                    and (obs.epoch != witness_epoch or obs.sequence <= last_sequence)
                )
            ):
                raise RuntimeError(
                    "AX08 independent optical observation is invalid, stale or restarted."
                )
            last_sequence, witness_epoch = obs.sequence, obs.epoch
            return dict(
                port=obs.value,
                epoch=obs.epoch,
                sequence=obs.sequence,
                evidence=obs.evidence,
                device=optics,
            )

        motor_epoch = None
        motor_boot = None
        motor_sequence = None

        async def released_state():
            nonlocal motor_epoch, motor_boot, motor_sequence
            obs = (
                await client.properties_read(ident, "commissioned_state", fresh=True)
            ).observation
            if (
                obs.quality != "valid"
                or not isinstance(obs.value, dict)
                or (
                    motor_epoch is not None
                    and (
                        obs.epoch != motor_epoch
                        or obs.value["boot"] != motor_boot
                        or obs.sequence <= motor_sequence
                    )
                )
            ):
                raise RuntimeError(
                    "AX08 released motor observation is invalid, stale or restarted."
                )
            state = obs.value
            motor_epoch, motor_boot, motor_sequence = (
                obs.epoch,
                state["boot"],
                obs.sequence,
            )
            if (
                state["axis"] != "AX08"
                or state["uid"] != profile["uid"]
                or not state["reference_valid"]
                or [state["lower"], state["upper"]] != profile["motor_window"]
                or state["upstream_backlash_pulses"] != profile["upstream_width"]
                or state["initial_flank_pulses"] != profile["initial_upstream_flank"]
                or state["motor_permit"] is not False
                or not 0 <= state["vm_mv"] < 1000
            ):
                raise RuntimeError(
                    "The fitted AX08 identity, released spindle or commissioned motor window changed."
                )
            return state

        try:
            initial = await released_state()
            source = await probe()
            start = source["port"]
            if start == "transit" or not await device.drives_settled():
                raise RuntimeError(
                    "Start AX08 at a freshly observed, settled optical port."
                )
            record = self.memory.read()
            if record.get("generation", 0):
                raise RuntimeError(
                    "AX08 calibration is invalidated and needs independent re-registration."
                )
            memory = record.get("directional_arrivals", {})
            if not isinstance(memory, dict) or set(memory) - {"ocular", "camera"}:
                raise RuntimeError("Invalid AX08 calibration memory.")
            qualified = dict(zip(("ocular", "camera"), profile["motor_window"]))
            if any(
                type(pos) is not int or pos != qualified[port]
                for port, pos in memory.items()
            ):
                raise RuntimeError(
                    "Stored AX08 arrival disagrees with directional registration."
                )
            if initial["absolute_pulses"] not in (
                {0, qualified["ocular"]} if start == "ocular" else {qualified["camera"]}
            ):
                raise RuntimeError(
                    "Starting optical seat disagrees with the commissioned drive datum."
                )
            if target == start:
                result = await device.rack.move("beam_path", 0)
                result["beam_reference"] = {
                    "requested": target,
                    "observed": start,
                    "before": source,
                    "after": await probe(),
                }
                if result["beam_reference"]["after"]["port"] != target:
                    raise RuntimeError(
                        "The selected AX08 port changed during verification."
                    )
                return result
            direction = 1 if target == "camera" else -1
            limit = profile["motor_window"][int(direction > 0)]
            pos = initial["absolute_pulses"]
            learned = memory.get(target)
            if learned is not None:
                # The independently qualified direction and its last observed arrival must agree.
                limit = learned
            previous = source
            encoder = initial["encoder_edges"]
            stops = []
            departed = False
            while (limit - pos) * direction > 0:
                prior_state = await released_state()
                prior_port = await probe()
                if (
                    prior_state["absolute_pulses"] != pos
                    or prior_state["encoder_edges"] != encoder
                    or prior_port["port"] != previous["port"]
                ):
                    raise RuntimeError(
                        "AX08 changed between releases; no further pulse is qualified."
                    )
                moved = True
                action = await device.rack.move(
                    "beam_path", direction, reservation=lease
                )
                got = action["result"]
                pos += direction
                if (
                    got["absolute_pulses"] != pos
                    or got["motor_permit"] is not False
                    or got.get("hub_port") != "AX08"
                    or not 0 <= got["vm_off_mv"] < 1000
                ):
                    raise RuntimeError(
                        "AX08 pulse or measured motor release is unconfirmed."
                    )
                state = await released_state()
                if (
                    state["absolute_pulses"] != pos
                    or state["encoder_edges"] != got["encoder_edges"]
                ):
                    raise RuntimeError(
                        "AX08 released encoder or command history changed."
                    )
                observed = await probe()
                previous, encoder = observed, state["encoder_edges"]
                stops.append(
                    {
                        "operation": action["id"],
                        "motor_pulses": pos,
                        "encoder_edges": got["encoder_edges"],
                        "vm_off_mv": got["vm_off_mv"],
                        "motor_epoch": motor_epoch,
                        "motor_sequence": motor_sequence,
                        "witness": observed,
                    }
                )
                port = observed["port"]
                if port == "transit":
                    departed = True
                elif port == start:
                    if departed or len(stops) >= profile["maximum_departure_pulses"]:
                        raise RuntimeError(
                            "AX08 distal selector did not depart its source reliably."
                        )
                elif port == target:
                    if not departed:
                        raise RuntimeError(
                            "AX08 changed optical labels without witnessed transit."
                        )
                    final = await probe()
                    if (
                        final["port"] != target
                        or not await device.drives_settled()
                        or state["absolute_pulses"] != pos
                        or state["encoder_edges"] != got["encoder_edges"]
                        or (state["encoder_edges"] - initial["encoder_edges"])
                        * direction
                        * state["encoder_sign"]
                        <= 0
                        or (device.rack.cancel and device.rack.cancel())
                    ):
                        raise RuntimeError(
                            "AX08 landing lost its optical, released spindle or session witness."
                        )
                    if pos != qualified[target]:
                        raise RuntimeError(
                            "Observed AX08 seat moved outside its registered landing. Recommission the fixture."
                        )
                    with self.memory.locked():
                        record = self.memory.read()
                        arrivals = record.get("directional_arrivals", {})
                        if (
                            record.get("generation", 0)
                            or not isinstance(arrivals, dict)
                            or any(qualified.get(k) != v for k, v in arrivals.items())
                        ):
                            raise RuntimeError(
                                "AX08 calibration changed during travel."
                            )
                        record.update(
                            directional_arrivals={**arrivals, target: pos},
                            revision=record["revision"] + 1,
                        )
                        write_json(self.memory.path, record)
                    return {
                        **action,
                        "id": "ax08-seek-" + uuid4().hex,
                        "action": "seek_beam_port",
                        "effect": "unverified",
                        "arguments": {"pulses": pos - initial["absolute_pulses"]},
                        "result": {
                            **got,
                            "delta_edges": (
                                state["encoder_edges"] - initial["encoder_edges"]
                            )
                            * state["encoder_sign"],
                            "move_count": len(stops),
                        },
                        "beam_reference": {
                            "requested": target,
                            "observed": target,
                            "before": source,
                            "after": final,
                            "start_motor": initial["absolute_pulses"],
                            "motor_limit": limit,
                            "previous_arrival": learned,
                            "identity": self.key,
                            "released_steps": stops,
                        },
                    }
            raise RuntimeError(
                "AX08 reached its registered motor bound without the requested optical seat."
            )
        except BaseException:
            if moved:
                self.failed = True
                device.unreferenced.add("beam_path")
            raise
        finally:
            await client.leases_release(lease)
