"""Compiled bridge fixture. Only this module is allowed to synthesize raw Hall registers."""

from contextlib import contextmanager, ExitStack
from dataclasses import asdict
import hashlib
import math
import os
from pathlib import Path
import pty
import subprocess
import tempfile
import tty
from .reader import Calibration, LSB, RotorReader, number
from .transport import LineBridge

BRIDGE = Path(__file__).resolve().parent / "bridge"


def fixture_profile(axis, pod_uid):
    n = int(axis[-2:])
    return Calibration(
        axis=axis,
        pod_uid=pod_uid,
        reader_uid=f"{0x5252314649583000 + n:016x}",
        head_uid=f"{0x0004A3123400 + n:012x}",
        mount_id=f"fixture-rotor-mount-{axis}",
        calibration_id=f"fixture-{axis}-rotor-v1",
        evidence="fixture",
        issued_utc=0,
        expires_utc=4102444800,
        gauge_record_sha256=hashlib.sha256(
            f"synthetic 160-position winding reference v1 {axis} {pod_uid}".encode()
        ).hexdigest(),
        bottom_zero_deg=11.25,
        top_zero_deg=22.5,
        bottom_sign=1,
        top_sign=-1,
        bottom_error_deg=0.11,
        top_error_deg=0.13,
        shared_error_deg=0.08,
        stationary_span_deg=0.23,
    )


def fixture_dial_profile(axis):
    from .dial import DialCalibration

    pod = f"{int(axis[-2:]):024x}"
    fields = asdict(fixture_profile(axis, pod))
    fields.update(
        application="triact.instrument-dial/1",
        mount_id=f"dummy-dial-{axis}",
        calibration_id=f"fixture-dial-{axis}-v1",
        gauge_record_sha256=hashlib.sha256(
            f"synthetic dial {axis}".encode()
        ).hexdigest(),
    )
    return DialCalibration(**fields)


def fixture_die_angles(theta):
    w = math.radians(theta)
    return (
        11.25 + theta + 0.030 * math.sin(3 * w),
        22.50 - theta + 0.040 * math.cos(2 * w),
    )


class FixtureBridge(LineBridge):
    def __init__(self, tty_name, path, source, die_angles=fixture_die_angles):
        super().__init__(tty_name)
        self.path = path
        self.source = source
        self.die_angles = die_angles

    def query(self, challenge):
        theta = self.source()
        if not number(theta):
            raise ValueError(
                "Native rotor fixture requires a finite mechanical rotor angle in degrees"
            )
        angles = self.die_angles(theta)
        if len(angles) != 2 or not all(number(a) for a in angles):
            raise ValueError("Expected two finite simulated Hall register angles")
        raw = [round((angle % 360) / LSB) % 4096 for angle in angles]
        tmp = self.path.with_suffix(".next")
        tmp.write_text(f"{raw[0]} {raw[1]} 39 39\n")
        tmp.replace(self.path)
        return super().query(challenge)


@contextmanager
def native_reader(
    directory,
    rotor_angle_deg,
    *,
    axis,
    pod_uid,
    reader_type=RotorReader,
    profile=None,
    die_angles=fixture_die_angles,
):
    """Open a real PTY to the compiled fixture bridge driven from the named rotor plant."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    profile = profile or fixture_profile(axis, pod_uid)
    if (
        profile.evidence != "fixture"
        or profile.axis != axis
        or profile.pod_uid != pod_uid
    ):
        raise ValueError("Mismatched native reader fixture profile")
    profile.check()
    subprocess.run(["make", "-s", "-C", str(BRIDGE), "native"], check=True)
    with ExitStack() as stack:
        folder = Path(
            stack.enter_context(
                tempfile.TemporaryDirectory(prefix=axis + "-", dir=directory)
            )
        )
        path = folder / "raw"
        master, slave = pty.openpty()
        stack.callback(os.close, master)
        stack.callback(os.close, slave)
        tty.setraw(slave)
        proc = subprocess.Popen(
            [
                BRIDGE / "build/rotor-bridge-native",
                "--state",
                path,
                "--reader-uid",
                profile.reader_uid,
                "--head-uid",
                profile.head_uid,
            ],
            stdin=master,
            stdout=master,
        )

        def stop():
            if proc.poll() is None:
                proc.terminate()
            proc.wait(timeout=2)

        stack.callback(stop)
        reader = reader_type(
            FixtureBridge(os.ttyname(slave), path, rotor_angle_deg, die_angles), profile
        )
        stack.callback(reader.close)
        yield reader
