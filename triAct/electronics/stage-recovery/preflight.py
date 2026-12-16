"""Read-only pair acceptance on the installed carrier and both enrolled USB rotor heads."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import json
from pathlib import Path
import secrets
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from triAct.firmware.hub.transport import HubConnection
from triAct.firmware.link import Mode, Op, Request
from triAct.rotor_reader.reader import Calibration, RotorReader, require_fresh
from triAct.rotor_reader.transport import LineBridge

AXES = ("AX03", "AX04")


def pair_check(hub, readers, evidence):
    first = hub.info()
    if first.active or first.stage_recovery_revision != 1:
        raise ValueError("Carrier must be idle and advertise stage recovery revision 1")
    if tuple(readers) != AXES:
        raise ValueError("Expected independently assigned X and Y stations")
    for key in ("reader_uid", "head_uid", "pod_uid", "mount_id"):
        if len({getattr(r.calibration, key) for r in readers.values()}) != 2:
            raise ValueError(f"X and Y share {key}")

    def passive_snapshot():
        out = {}
        for axis, reader in readers.items():
            p = hub.port(int(axis[-2:]))
            c = reader.calibration
            if (c.axis, c.evidence) != (axis, evidence):
                raise ValueError("Incorrect enrolled axis or evidence source")

            def rx(selector):
                return p.exchange(
                    Request(Op.READ, sequence=secrets.randbits(32), a=selector)
                )

            cap = rx(84)
            clutch = rx(82)
            phase = rx(80)
            for s in (cap, clutch, phase):
                if (
                    s.uid != c.pod_uid
                    or s.mode != Mode.IDLE
                    or s.permit
                    or s.fault
                    or s.vm_mv >= 1000
                ):
                    raise ValueError(
                        f"{axis} failed passive identity, rail or mode check"
                    )
            if (
                len(
                    {
                        (s.uid, s.boot, s.owner, s.encoder, s.invalid_edges)
                        for s in (cap, clutch, phase)
                    }
                )
                != 1
            ):
                raise ValueError(f"{axis} pod changed during acquisition")
            if (cap.stage_recovery_revision, cap.probe_engage_ms) != (1, 200):
                raise ValueError(
                    f"{axis} firmware cannot perform guarded stage recovery"
                )
            if clutch.clutch_state != "engaged" or phase.bridge_enabled is not False:
                raise ValueError(
                    f"{axis} requires a seated clutch and an inhibited bridge"
                )
            out[axis] = {
                "pod_uid": cap.uid,
                "pod_boot": cap.boot,
                "owner": cap.owner,
                "encoder": cap.encoder,
                "invalid_edges": cap.invalid_edges,
                "clutch_epoch": clutch.clutch_epoch,
            }
        return out

    before = passive_snapshot()
    nonces = {axis: secrets.token_hex(16) for axis in AXES}
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = {
            axis: pool.submit(r.observe, nonces[axis]) for axis, r in readers.items()
        }
        observed = {axis: f.result() for axis, f in futures.items()}
    after = passive_snapshot()
    last = hub.info()
    if (
        before != after
        or last.active
        or last.generation != first.generation
        or last.stage_recovery_revision != 1
    ):
        raise ValueError("Station changed during passive observation")
    for axis, r in readers.items():
        require_fresh(
            observed[axis],
            challenge=nonces[axis],
            calibration=r.calibration,
            reader_boot=r.boot,
            service_epoch=r.service_epoch,
        )
    return {
        "evidence": evidence,
        "carrier_revision": 1,
        "active_port": last.active,
        "pods": after,
        "readers": observed,
    }


def exercise():
    from triAct.firmware.hub.fixture import native_fixture
    from triAct.rotor_reader.fixture import native_reader

    with ExitStack() as stack:
        tmp = stack.enter_context(tempfile.TemporaryDirectory())
        f = stack.enter_context(native_fixture(clutch_axes=range(1, 10)))
        readers = {}
        for axis, angle in zip(AXES, (18.0, -2.25)):
            uid = f.connection.port(int(axis[-2:])).read().uid
            readers[axis] = stack.enter_context(
                native_reader(tmp, lambda a=angle: a, axis=axis, pod_uid=uid)
            )
        report = pair_check(f.connection, readers, "fixture")
        try:
            pair_check(f.connection, {a: readers["AX03"] for a in AXES}, "fixture")
        except ValueError as e:
            assert "share reader_uid" in str(e)
            report["duplicate_source_refused"] = True
        else:
            raise AssertionError("Aliased reader passed")
        assert f.connection.info().active == 0
        return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="action", required=True)
    sub.add_parser("fixture")
    live = sub.add_parser("installed")
    live.add_argument("--hub", required=True)
    for axis in ("x", "y"):
        for key in ("tty", "profile", "record"):
            live.add_argument("--" + axis + "-" + key, type=Path, required=True)
    p.add_argument("--out", type=Path)
    arg = p.parse_args()
    with ExitStack() as stack:
        if arg.action == "fixture":
            report = exercise()
        else:
            hub = stack.enter_context(HubConnection(arg.hub))
            readers = {}
            for axis, letter in zip(AXES, ("x", "y")):
                cal = Calibration(
                    **json.loads(getattr(arg, letter + "_profile").read_text())
                )
                if cal.evidence != "physical" or cal.axis != axis:
                    raise ValueError("Physical station registration required")
                line = LineBridge(getattr(arg, letter + "_tty"))
                stack.callback(line.close)
                readers[axis] = RotorReader(
                    line,
                    cal,
                    gauge_record=getattr(arg, letter + "_record").read_bytes(),
                )
            report = pair_check(hub, readers, "physical")
    data = json.dumps(report, indent=2) + "\n"
    if arg.out:
        arg.out.write_text(data)
    else:
        print(data, end="")


if __name__ == "__main__":
    main()
