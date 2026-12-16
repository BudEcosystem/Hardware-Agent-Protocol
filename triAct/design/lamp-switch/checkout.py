"""Deterministic bench double for the optional external switch, using independent raw observations."""

import argparse
from contextlib import contextmanager
from dataclasses import asdict
import hashlib
from io import BytesIO
import json
from pathlib import Path

import numpy as np
from PIL import Image
from geometry import SENSOR_HEIGHT, SENSOR_X, snap_progress, surface
from lifecycle import Journal, Profile, set_lamp_power

P = Path(__file__).resolve().parent
PROFILE = Profile(
    "bench-r4/front-rev1",
    "rocker-double-1",
    "mono-double-1",
    "nonzero-AX06/fixed-camera-path/blank-grid",
    "simulation",
)


class Bench:
    """The controller cannot read private stage, dwell, scene illumination, fixture defects or spring force."""

    def __init__(self, out, seed=520):
        self.out = out
        out.mkdir(parents=True, exist_ok=True)
        self.journal = Journal(out / "operations.sqlite")
        self.rng = np.random.default_rng(seed)
        self.t = 30.0
        self.seq = 0
        self.drive = False
        self.q = -1.0
        self.angle = 0.0
        self.commands = []
        self.fail = set()
        self.occupied = False
        self.lamp_level = 0.0
        self.cut_t = 0.0
        self.requests = []

    def clock(self):
        return self.t

    def wait(self, dt):
        self.t += dt
        powered = self.q > 0.95 and "dead_lamp" not in self.fail
        dest = 0.42 if powered else 0.011
        self.lamp_level = dest + (self.lamp_level - dest) * np.exp(-dt / 0.08)

    @contextmanager
    def lease(self, resources):
        if self.occupied:
            raise RuntimeError("lamp resources already leased")
        self.occupied = True
        try:
            yield
        finally:
            self.occupied = False

    def press_once(self, angle, limit_ms, key):
        assert self.occupied and limit_ms == 420 and abs(angle) == 47
        self.commands.append(["press", key, angle])
        self.drive = True
        if "stall" in self.fail:
            raise TimeoutError("timed stroke refused by current monitor")
        direction = 1 if angle > 0 else -1
        for a in np.linspace(0, angle, 25):
            self.angle = a
            if "jam" not in self.fail:
                self.q = snap_progress(a, direction)
            self.wait(0.008)
        if "lost_ack" in self.fail:
            raise TimeoutError("press acknowledgement lost")

    def park_once(self, *, limit_ms, key):
        assert self.occupied and limit_ms == 400
        self.commands.append(["park", key])
        self.wait(0.16)
        if "stranded" not in self.fail:
            self.angle = 0.0

    def cut(self):
        self.commands.append(["cut"])
        self.drive = "rail_stuck" in self.fail
        self.wait(0.02)

    def observe(self, nonce):
        self.requests.append(nonce)
        self.seq += 1
        self.wait(0.016)

        # Fixed optics interrogate distances to the OEM surface, not the servo command.
        def channel(distance):
            response = 4030 / (1 + (distance / 1.50) ** 2)
            off = 130 + int(self.rng.integers(-5, 6))
            return [off, off + int(response + self.rng.integers(-5, 6)), True]

        left, right = [
            channel(SENSOR_HEIGHT - 0.062 - surface(self.q, s * SENSOR_X))
            for s in (-1, 1)
        ]
        park = channel(2.15) if abs(self.angle) < 1.8 else [120, 165, True]
        if "reader_dead" in self.fail:
            left[2] = False
        if "both_near" in self.fail:
            left = right = [112, 2000, True]
        yy, xx = np.indices((PROFILE.height, PROFILE.width))
        grid = 1 - 0.39 * ((xx % 23 < 4) | (yy % 29 < 4))
        if "flat" in self.fail:
            grid = np.ones_like(grid)
        field = self.lamp_level * grid
        if "ambient" in self.fail:
            field = field + 0.30
        pixels = np.clip(
            field * 4095 + self.rng.normal(0, 2, field.shape), 0, 4095
        ).astype("uint16")
        if "dead_adc" in self.fail:
            pixels.fill(0)
        if "clipped_adc" in self.fail:
            pixels.fill(4095)
        b = BytesIO()
        Image.fromarray(pixels).save(b, format="PNG")
        b = b.getvalue()
        fn = f"frames/{self.seq:03d}.png"
        (self.out / "frames").mkdir(exist_ok=True)
        (self.out / fn).write_bytes(b)
        n = self.seq
        info = dict(
            nonce=nonce,
            mount=PROFILE.mount,
            controller=PROFILE.controller,
            camera=PROFILE.camera,
            optics=PROFILE.optics,
            evidence="simulation",
            gain=1.0,
            bit_depth=12,
            exposure_us=4000,
            path_registered="no_path" not in self.fail,
            brightness_registered="zero_brightness" not in self.fail,
            sensor_t=self.t,
            frame_t=self.t,
            sensor_boot="sensor-11",
            camera_boot="camera-4",
            host_boot="host-3",
            sensor_seq=n,
            frame_seq=n,
            frame_sha256=hashlib.sha256(b).hexdigest(),
            relative_frame=fn,
            left=left,
            right=right,
            park=park,
            rail_mv=5000 if self.drive else 0,
        )
        if "stale_frame" in self.fail:
            info["frame_t"] -= 1
        if "frozen_frame" in self.fail:
            info["frame_seq"] = 1
        if "camera_reboot" in self.fail and n > 1:
            info["camera_boot"] = "camera-5"
        return info, b


def trial(out):
    if (out / "checkout.json").exists():
        raise ValueError("choose an empty checkout directory")
    out.mkdir(parents=True, exist_ok=True)
    results = {}

    def run(name, b, desired, key):
        result = set_lamp_power(desired, key=key, io=b, profile=PROFILE)
        results[name] = dict(
            receipt=result,
            commands=list(b.commands),
            fixture_actual=dict(
                rocker=b.q, horn_angle=b.angle, servo_energized=b.drive
            ),
            frame_root=str(b.out.relative_to(out)),
        )
        return result

    b = Bench(out / "cycle")
    assert run("already_off", b, "off", "a")["status"] == "verified" and not b.commands
    assert run("switch_on", b, "on", "b")["capture_permitted"]
    assert (
        run("replay_on", b, "on", "b")["status"] == "verified" and len(b.commands) == 3
    )
    assert (
        run("switch_off", b, "off", "c")["status"] == "verified"
        and len(b.commands) == 6
    )
    assert (
        run("stale_on_replay_after_off", b, "on", "b")["status"] == "refused"
        and len(b.commands) == 6
    )
    for fault in (
        "jam",
        "dead_lamp",
        "stall",
        "lost_ack",
        "stranded",
        "rail_stuck",
        "flat",
        "dead_adc",
        "clipped_adc",
        "reader_dead",
        "both_near",
        "ambient",
        "stale_frame",
        "frozen_frame",
        "camera_reboot",
        "no_path",
        "zero_brightness",
    ):
        b = Bench(out / fault)
        b.fail.add(fault)
        r = run(fault, b, "on", "trial")
        assert r["status"] != "verified" and not r["capture_permitted"], (fault, r)
        assert sum(c[0] == "press" for c in b.commands) <= 1
        if fault in (
            "dead_adc",
            "clipped_adc",
            "reader_dead",
            "both_near",
            "ambient",
            "stale_frame",
            "no_path",
            "zero_brightness",
        ):
            assert not b.commands, (fault, b.commands)
        if fault == "lost_ack":
            b.fail.clear()
            rr = run("ack_loss_reobserve", b, "on", "trial")
            assert rr["status"] == "verified" and len(b.commands) == 3
    b = Bench(out / "dead_switch_off")
    b.q = 1.0
    b.fail.add("dead_lamp")
    assert (
        run("dark_burnt_lamp_switch_off", b, "off", "dark-off")["status"] == "verified"
    )
    summary = dict(
        scope="deterministic optical/mechanical fixture, no physical endpoint",
        profile=asdict(PROFILE),
        cases=results,
    )
    (out / "checkout.json").write_text(json.dumps(summary, indent=2) + "\n")
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    x = trial(args.out)
    print("Passed", len(x["cases"]), "operations")
