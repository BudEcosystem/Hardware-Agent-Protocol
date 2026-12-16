"""SimLab integration for the SDK's single-word Modbus TCP adapter.

The simulator adds an out-of-band command log for the oracle and optionally sends
a tag to the instrument on the same connection immediately before the setpoint.
The driver only reads responses from Modbus, never the simulator's world state.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from bhms.drivers.modbus_tcp import ModbusLink as _Link
from bhms.drivers.modbus_tcp import ModbusProfile, Register
from bhms.server.context import ActionContext, DeviceLost
from bhms.server.server import DeviceServer
from simlab.adapters.common import next_token
from simlab.simdevice import SIMULATED_TAG, CommandLog, make_server
from simlab.world import World


class ModbusLink(_Link):
    def __init__(self, host: str, port: int, slave: int, timeout_s: float = 1.0) -> None:
        super().__init__(host, port, slave, timeout_s)
        self.tokens: list[int] = []
        self.tag_register: int | None = None
        self.log = CommandLog()

    async def _before_write(self, ctx: ActionContext) -> None:
        if self.tag_register is not None:
            token = next_token() % 65535 + 1
            self.tokens.append(token)
            self.log.sent[ctx.operation_id].append(token)
            try:
                await self._exchange(6, self.tag_register, token)
            except Exception as exc:
                raise DeviceLost("Modbus command tag was not acknowledged") from exc
            ctx.check_before_send()

    async def _set_value(self, ctx: ActionContext, register: Register, value: Any) -> dict[str, Any]:
        self.log.begin(ctx.operation_id)
        self.log.sent[ctx.operation_id] = []
        result = await super()._set_value(ctx, register, value)
        return self.log.end(ctx.operation_id, result)


def build_server(world: World, profile: ModbusProfile, host: str, port: int, *, state_dir: str | Path | None,
                 durability: str = "process", name: str = "simlab-modbus-adapter",
                 timeout_s: float = 1.0, **kw: Any) -> tuple[DeviceServer, ModbusLink]:
    """Expose a simulated unit, retaining the same absolute-setpoint recovery policy across trials."""
    srv = make_server(world, name, state_dir=state_dir, durability=durability,
                      title=f"Modbus adapter: {profile.name}", **kw)
    link = ModbusLink(host, port, profile.slave, timeout_s)
    link.tag_register = profile.tag_register
    link._attach(srv, profile, tags=("simlab", SIMULATED_TAG), requires_lease=False, reconcile_setpoints=True)
    return srv, link
