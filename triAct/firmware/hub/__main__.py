"""Inspect a USB carrier or serve commissioned rotary ports as local BHMS devices."""

import argparse
import asyncio
from contextlib import AsyncExitStack
from dataclasses import asdict
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

from triAct.loader.client import HubLoader, Op as LoaderOp
from triAct.loader.endpoint import LoaderCommission, device_server as loader_server
from .transport import HubConnection
from ..gateway import device_server, load_commission


async def serve(
    hub, profiles, state_dir, sockets, simulated=False, loader_profile=None, stage_navigation=None
):
    if (
        (not profiles and loader_profile is None)
        or len({p.axis for p in profiles}) != len(profiles)
        or len({p.uid for p in profiles}) != len(profiles)
    ):
        raise ValueError("Supply distinct commissioned axes and pod identities")
    sockets.mkdir(mode=0o700, parents=True, exist_ok=True)
    manifest = sockets / "ports.json"
    async with AsyncExitStack() as servers:
        entries = {}
        for p in profiles:
            port = hub.port(int(p.axis[2:]))
            baseline = port.read()
            if (baseline.uid, baseline.boot) != (p.uid, p.boot):
                raise ValueError(
                    f"{p.axis} identity differs from its commissioning profile"
                )
            device, _ = device_server(port, p, state_dir / p.axis, simulated=simulated,
                                      switched_supply=True, stage_navigation=stage_navigation)
            servers.push_async_callback(device.close)
            endpoint = "unix:" + str((sockets / p.axis).resolve())
            listener = await device.listen(endpoint)
            servers.push_async_callback(listener.close)
            entries["triact-" + p.axis.lower()] = endpoint
        if loader_profile is not None:
            dock=None
            if stage_navigation is not None:
                from triAct.loader.stage_dock import Guard, CLEAR, REVISION
                dock = getattr(stage_navigation, "exchange_dock", None) or Guard(stage_navigation)
                if dock.pin:
                    def dock_clear():
                        observed=HubLoader(hub,None).command(LoaderOp.READ)
                        return (observed.dock_revision,observed.dock_state)==(REVISION,CLEAR)
                    hub.stage_dock_check=dock_clear
            device, loader = loader_server(
                hub, loader_profile, state_dir / "loader", simulated=simulated, dock=dock
            )
            servers.callback(loader.close)
            servers.push_async_callback(device.close)
            endpoint = "unix:" + str((sockets / "loader").resolve())
            listener = await device.listen(endpoint)
            servers.push_async_callback(listener.close)
            entries["triact-loader"] = endpoint
        with NamedTemporaryFile("w", dir=sockets, delete=False) as f:
            json.dump(entries, f, indent=2)
            f.write("\n")
        Path(f.name).replace(manifest)
        try:
            print(json.dumps(entries), flush=True)
            await asyncio.Event().wait()
        finally:
            manifest.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--tty", required=True, help="One explicitly identified Pico USB CDC port"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    inspect = commands.add_parser(
        "inspect", help="Read hub status and optional port identity"
    )
    inspect.add_argument("--port", type=int, choices=range(1, 10))
    inspect.add_argument(
        "--loader",
        action="store_true",
        help="Read the downstream loader boot and raw sensor bits without requesting power",
    )
    run = commands.add_parser("serve")
    run.add_argument("--profile", action="append", type=Path, default=[])
    run.add_argument(
        "--loader-profile",
        type=Path,
        help="Physical cassette registration and witnessed loader boot JSON",
    )
    run.add_argument("--state-dir", type=Path, required=True)
    run.add_argument("--stage-travel", type=Path,
                     help="Registered stage readers and independently qualified, digest-pinned travel envelope")
    run.add_argument("--sockets", type=Path, required=True)
    run.add_argument("--simulated", action="store_true")
    a = parser.parse_args()
    with HubConnection(a.tty) as h:
        if a.command == "inspect":
            result = {"hub": asdict(h.info())}
            if a.port:
                result["pod"] = asdict(h.port(a.port).read())
            if a.loader:
                status = HubLoader(h, None).command(LoaderOp.READ)
                result["loader"] = dict(
                    asdict(status), controller_boot=f"{status.boot:016x}"
                )
            print(json.dumps(result, indent=2))
        else:
            profiles = [load_commission(p, simulated=a.simulated) for p in a.profile]
            try:
                loader = (
                    LoaderCommission(**json.loads(a.loader_profile.read_text()))
                    if a.loader_profile
                    else None
                )
                navigation = None
                if a.stage_travel:
                    from ..stage_navigation import StageNavigation
                    navigation = StageNavigation(json.loads(a.stage_travel.read_text()), profiles, loader,
                                                 a.state_dir / "stage-travel", simulated=a.simulated,
                                                 base=a.stage_travel.parent)
                asyncio.run(serve(h, profiles, a.state_dir, a.sockets, a.simulated, loader, navigation))
            except KeyboardInterrupt:
                pass


if __name__ == "__main__":
    main()
