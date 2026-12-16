"""Linux electrical fixture for a real hub protocol endpoint and nine native pod cores."""

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import pty
import secrets
import struct
import subprocess
import tempfile
import time
import tty

from .transport import HubConnection, HubError, Outcome
from .load_fixture import DriveLoad, profile_digest_material
from ...loader.client import HubLoader, Op as LoaderOp

FW = Path(__file__).resolve().parents[1]


def stop_child(proc):
    if proc.poll() is None:
        proc.terminate()
    proc.wait(timeout=3)


def _wait_for_boot(connection, use_loader):
    """Probe before handing the fixture to a caller. Never take a rail or replay a move."""
    reads = [(f"AX{n:02d}", connection.port(n).read) for n in range(1, 9)]
    if use_loader:
        loader = HubLoader(connection, None)
        reads.append(
            (
                "loader",
                lambda: loader.command(LoaderOp.READ, sequence=secrets.randbits(32)),
            )
        )
    # The separate AX09 card may be powered only by EXT. Its first powered boot
    # and any intentional absence are part of the caller's actual experiment.
    deadline = time.monotonic() + 2
    for label, read in reads:
        while time.monotonic() < deadline:
            try:
                reply = read()
            except HubError as exc:
                if exc.status != Outcome.NO_REPLY:
                    raise
            except TimeoutError:
                pass
            else:
                if not reply.boot or connection.state.active:
                    raise RuntimeError(
                        f"Native {label} reported an invalid boot or an active power rail"
                    )
                # A local READ can succeed before the hub's automatic boot STOP
                # has been acknowledged. A configured cassette is ready only
                # after that existing interlock clears. Do not send a STOP here.
                if label != "loader" or not connection.state.loader_stop_pending:
                    break
            time.sleep(0.005)
        else:
            raise TimeoutError(
                f"Native {label} did not answer a passive boot read before fixture publication"
            )


@dataclass
class Fixture:
    connection: HubConnection
    plants: dict
    contacts: object
    rails: object
    digest: str
    aux_permit: object
    clutches: dict
    dock: object = None
    supply_trace: object = None

    def set_clutch(self, axis, state, *, hand_pulses=None):
        """Private native fixture only. Physical spindle-equivalent offset is absolute."""
        stream = self.clutches[axis]
        masks = {
            "engaged": 1,
            "released": 2,
            "transition": 0,
            "invalid": 3,
            "engaged_stuck_high": 4,
            "released_stuck_high": 8,
        }
        if hand_pulses is None:
            _, hand_pulses = struct.unpack("<Bi", os.pread(stream.fileno(), 5, 0))
        if type(hand_pulses) is not int or abs(hand_pulses) > 1000000:
            raise ValueError(
                "Manual offset must be an integer in ±1000000 spindle pulses"
            )
        payload = struct.pack("<Bi", masks[state], hand_pulses)
        if self.dock is not None and payload != os.pread(stream.fileno(),5,0):
            counter = int.from_bytes(os.pread(stream.fileno(),4,8),"little")+1
            os.pwrite(stream.fileno(),payload + bytes(3) + counter.to_bytes(4,"little"),0)
        else:
            os.pwrite(stream.fileno(),payload,0)


@contextmanager
def native_fixture(
    *,
    loader_sensors=None,
    loader_actuators=None,
    ax09_logic="retained",
    drive_loads=None,
    clutch_axes=(),
    wait_for_boot=True,
    stage_dock=False,
    retained_cassette=False,
):
    """Start native cores. Cold-start fault injectors can opt out of passive boot probes."""
    clutch_axes = tuple(clutch_axes)
    if len(set(clutch_axes)) != len(clutch_axes) or any(
        type(a) is not int or a not in range(1, 10) for a in clutch_axes
    ):
        raise ValueError("clutch_axes must identify distinct installed ports 1–9")
    if stage_dock and (not {3,4} <= set(clutch_axes) or loader_sensors is None):
        raise ValueError("The native dock fixture requires guarded X/Y and a real loader contact fixture.")
    drive_loads = {} if drive_loads is None else drive_loads
    if any(
        type(axis) is not int or not 1 <= axis <= 9 or not isinstance(load, DriveLoad)
        for axis, load in drive_loads.items()
    ):
        raise ValueError(
            "Each mechanical fixture entry needs an installed axis and a DriveLoad."
        )
    if ax09_logic not in ("retained", "ext-motion"):
        raise ValueError(
            "Select retained AX09 logic or the original EXT-motion-fed card."
        )
    subprocess.run(
        ["make", "-s", "-C", str(FW), "all"], check=True, capture_output=True
    )
    pod, hub = (FW / "build" / name for name in ("pod-emulator", "hub-emulator"))
    loader_dir = FW.parent / "loader"
    target = "retained-native" if retained_cassette else "native"
    subprocess.run(
        ["make", "-s", "-C", str(loader_dir), target], check=True, capture_output=True
    )
    loader = loader_dir / "build" / ("loader-retained-emulator" if retained_cassette else "loader-emulator")
    with ExitStack() as stack:
        contacts, rails = (
            stack.enter_context(tempfile.TemporaryFile()) for _ in range(2)
        )
        ext = stack.enter_context(tempfile.NamedTemporaryFile(prefix="triact-ext-"))
        aux = stack.enter_context(
            tempfile.NamedTemporaryFile(prefix="triact-aux-permit-")
        )
        os.pwrite(contacts.fileno(), b"\x7f", 0)
        os.pwrite(rails.fileno(), b"\x00", 0)
        os.pwrite(ext.fileno(), b"0", 0)
        os.pwrite(aux.fileno(), b"0", 0)
        slaves = []
        plants = {}
        clutches = {}

        children = []

        def spawn(argv, inherited):
            master, slave = pty.openpty()
            stack.callback(os.close, slave)
            tty.setraw(slave)
            try:
                child = subprocess.Popen(
                    argv, stdin=master, stdout=master, pass_fds=tuple(inherited)
                )
                children.append(child)
                stack.callback(stop_child, child)
            finally:
                os.close(master)
            return slave

        for axis in range(1, 10):
            plant = plants[axis] = stack.enter_context(tempfile.TemporaryFile())
            aux_args = ["--aux-permit-fd", str(aux.fileno())] if axis == 9 else []
            inherited = [plant.fileno(), rails.fileno()]
            load_args = []
            clutch_args = []
            if axis in clutch_axes:
                clutch = clutches[axis] = stack.enter_context(tempfile.TemporaryFile())
                os.pwrite(clutch.fileno(), struct.pack("<Bi", 1, 0) + bytes(7), 0)
                inherited.append(clutch.fileno())
                clutch_args = ["--clutch-fd", str(clutch.fileno())]
            if axis in drive_loads:
                config = stack.enter_context(tempfile.TemporaryFile())
                config.write(drive_loads[axis].encode())
                config.seek(0)
                inherited.append(config.fileno())
                load_args = ["--load-fd", str(config.fileno())]
            if axis == 9:
                inherited.append(aux.fileno())
            slave = spawn(
                [
                    str(pod),
                    "--axis",
                    str(axis),
                    "--plant-fd",
                    str(plant.fileno()),
                    "--rail-fd",
                    str(rails.fileno()),
                    *load_args,
                    *clutch_args,
                    *aux_args,
                    *(
                        ["--logic-follows-ext"]
                        if axis == 9 and ax09_logic == "ext-motion"
                        else []
                    ),
                ],
                inherited,
            )
            slaves.append(slave)
        # The auxiliary pod is accessible solely through the loader's upstream and
        # downstream serial ports. The EXT supply witness follows the hub's relay.
        args = [
            str(loader),
            "--upstream",
            "-",
            "--aux",
            os.ttyname(slaves[8]),
            "--motion-sense",
            ext.name,
            "--aux-permit",
            aux.name,
        ]
        if loader_sensors is not None:
            args.extend(("--sensors", str(loader_sensors)))
        if loader_actuators is not None:
            args.extend(("--actuators", str(loader_actuators)))
        dock = None
        supply_trace = None
        dock_fds = []
        if stage_dock:
            from triAct.loader.stage_dock import FixtureActuator
            dock = FixtureActuator(stack.enter_context(tempfile.TemporaryFile()))
            dock_fds = [dock.stream.fileno(), plants[3].fileno(),plants[4].fileno(),clutches[3].fileno(),clutches[4].fileno(),rails.fileno()]
            args.extend(("--dock-fixture-fds", ",".join(map(str, dock_fds))))
            supply_trace = stack.enter_context(tempfile.TemporaryFile())
            args.extend(("--supply-trace-fd", str(supply_trace.fileno())))
            dock_fds.append(supply_trace.fileno())
        slaves[8] = spawn(args, dock_fds)
        if dock is not None:
            dock.native_process=children[-1]
        inherited = [contacts.fileno(), rails.fileno(), ext.fileno(), *slaves]
        if dock is not None:
            inherited.append(dock.stream.fileno())
        usb = spawn([str(hub), *map(str, inherited)], inherited)
        connection = stack.enter_context(HubConnection(os.ttyname(usb)))
        if wait_for_boot:
            _wait_for_boot(
                connection, loader_sensors is not None or loader_actuators is not None
            )
        digest = hashlib.sha256(
            hub.read_bytes()
            + loader.read_bytes()
            + pod.read_bytes()
            + ax09_logic.encode()
            + (b"separate-condenser-supply-v1" if stage_dock else b"")
            + profile_digest_material(drive_loads)
            + (b"clutch:" + bytes(sorted(clutch_axes)) if clutch_axes else b"")
        ).hexdigest()
        yield Fixture(connection, plants, contacts, rails, digest, aux, clutches, dock, supply_trace)
