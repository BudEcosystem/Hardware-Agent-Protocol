"""10-device multi-runtime Perovskite Self-Driving Fab Cell behind one BHMS Gateway."""

import asyncio
import contextlib
import hashlib
import json
import os
import struct
from pathlib import Path
from typing import Any

from bhms.drivers.bus import I2CDriver
from bhms.drivers.instruments import CANOpenDriver, SCPIDriver
from bhms.gateway import Gateway, GatewayConfig, UpstreamConfig, load_config
from bhms.runtime.authority import Policy
from bhms.server.context import DeviceFault
from bhms.server.decorators import Range, Schema
from bhms.server.server import DeviceServer
from bhms.testing.memory import connect_in_process
from examples.bhms.autonomous_fab.perovskite_physics import (
    STATION_MAP,
    OverheadCameraRenderer,
    PerovskiteFabWorld,
    PerovskiteScpiSmuServer,
)
from examples.bhms.hifi_lab.chips import (
    BMP280Chip,
    CANopenStageNode,
    INA219Chip,
    MCP23017Chip,
    SHT31Chip,
    VirtualI2CBus,
)
from examples.bhms.hifi_lab.optics_fluidics import FluidicsPumpPhysics
from examples.bhms.hifi_lab.wire_instruments import (
    InterlockFaultError,
    ModbusTcpClient,
    ModbusTcpError,
    ModbusThermalServer,
    TcpByteChannel,
)

REPO = Path(__file__).resolve().parents[3]
LAB_CELL = REPO / "examples" / "bhms" / "lab_cell"
ARM_SIDECAR = REPO / "hardware" / "actuator" / "firmware" / "arm.sidecar.json"
BENCH_SIDECAR = REPO / "sdk" / "c" / "tests" / "host" / "bench.sidecar.json"
DEFAULT_SIM_ARM = Path(os.environ.get("BHMS_SIM_ARM", "/tmp/build_arm_fw/sim_arm"))
DEFAULT_SIM_BENCH = Path(os.environ.get("BHMS_SIM_BENCH", "/tmp/build_sdk_c/sim_bench"))
TS_CAROUSEL = LAB_CELL / "carousel_server.mjs"

TOK_AGENT = "fab-agent-token"
TOK_SAFETY = "fab-safety-token"
TOK_OPERATOR = "fab-operator-token"

_TOOL_OHMS = {
    "gripper": 1000.0,
    "knob_turner": 3300.0,
    "button_presser": 10000.0,
}


def _sha(tok: str) -> str:
    return "sha256:" + hashlib.sha256(tok.encode()).hexdigest()


def _gw_upstream_policy() -> Policy:
    return Policy({"gateway": {"uids": [os.getuid()], "scopes": ["admin"], "gateway": True}})


class FabLabCell:
    """Boots C sim_arm, C sim_bench, TS carousel, Modbus thermal reactor, SCPI SMU, and lab physics."""

    def __init__(
        self,
        work_dir: Path,
        *,
        z_true_um: float = 36.0,
        include_subprocesses: bool = True,
    ) -> None:
        self.work_dir = Path(work_dir)
        self.z_true_um = z_true_um
        self.include_subprocesses = include_subprocesses

        # Chips & buses
        self.i2c = VirtualI2CBus("i2c-1")
        self.sht31 = SHT31Chip(0x44, temp_c=24.0, rh_pct=38.0)
        self.ina219 = INA219Chip(0x40, bus_v=24.0, current_a=0.20)
        self.bmp280 = BMP280Chip(0x76, pressure_pa=101_325.0, temp_c=24.0)
        self.mcp23017 = MCP23017Chip(0x20)
        for chip in (self.sht31, self.ina219, self.bmp280, self.mcp23017):
            self.i2c.attach(chip)

        self.stage_node = CANopenStageNode(node_id=3, speed_um_s=1200.0, accel_um_s2=4800.0)
        self.pump = FluidicsPumpPhysics(bmp280=self.bmp280, ina219=self.ina219, reservoir_ul=4000.0)
        self.world = PerovskiteFabWorld(self.stage_node, self.sht31, self.pump, z_true_um=z_true_um)

        self.modbus_server = ModbusThermalServer(ina219=self.ina219, time_scale=22.0)
        self.scpi_server = PerovskiteScpiSmuServer(self.world)

        self.modbus_client: ModbusTcpClient | None = None
        self.scpi_driver: SCPIDriver | None = None
        self.scpi_channel: TcpByteChannel | None = None
        self.i2c_sht31: I2CDriver | None = None
        self.i2c_ina219: I2CDriver | None = None
        self.i2c_bmp280: I2CDriver | None = None
        self.i2c_mcp: I2CDriver | None = None
        self.can_stage: CANOpenDriver | None = None

        self.thermal_srv: DeviceServer | None = None
        self.smu_srv: DeviceServer | None = None
        self.lab_srv: DeviceServer | None = None
        self.gateway: Gateway | None = None
        self.ws_url = ""
        self.http_url = ""
        self.octet_url = ""
        self.ctl_fd: int | None = None
        self._last_coupled_op: dict[str, str] = {}

    def inject_arm_ctl(self, line: str) -> None:
        if self.ctl_fd is None:
            raise RuntimeError("sim_arm control FIFO not enabled")
        payload = line if line.endswith("\n") else line + "\n"
        os.write(self.ctl_fd, payload.encode("utf-8"))

    def _on_gateway_journal_change(self, rec: Any, wire: dict[str, Any]) -> None:
        """Synchronously couple completed C sim_arm operations onto physical dials/buttons/stations."""
        dev_id = wire.get("deviceId")
        if dev_id != "arm/bhms-arm":
            return
        state = wire.get("state")
        if state != "completed":
            return
        op_id = wire.get("operationId", "")
        if self._last_coupled_op.get(op_id) == "done":
            return
        self._last_coupled_op[op_id] = "done"

        action = wire.get("action") or rec.op.get("action")
        raw_input = wire.get("arguments") or rec.op.get("arguments") or {}
        if not isinstance(raw_input, dict):
            raw_input = {}
        result = wire.get("result") if isinstance(wire.get("result"), dict) else None
        if action:
            self.world.record_arm_action(str(action), raw_input, result)

    async def _build_thermal_server(self) -> DeviceServer:
        assert self.modbus_client is not None
        mb = self.modbus_client
        srv = DeviceServer("thermal-srv", store=None, policy=_gw_upstream_policy())
        dev = srv.device(
            "reactor-1",
            name="Modbus Anneal & Soak Reactor",
            capabilities=["io.bhms.thermal.v1"],
            resources=["reactor-1/heater"],
        )

        @dev.property(unit="Cel", evidence="measured")
        async def temperature_c(challenge: str | None = None) -> float:
            reg = (await mb.read_input_registers(0, 1))[0]
            return round(struct.unpack(">h", struct.pack(">H", reg))[0] / 100.0, 2)

        @dev.property(unit="Cel", evidence="reported")
        async def setpoint_c(challenge: str | None = None) -> float:
            return round((await mb.read_holding_registers(0, 1))[0] / 100.0, 2)

        @dev.property(unit="h", evidence="measured", description="Cumulative accelerated aging soak hours")
        async def aging_hours(challenge: str | None = None) -> float:
            return round(self.world.aging_hours, 2)

        @dev.property(schema={"type": "string"}, evidence="measured")
        async def status(challenge: str | None = None) -> str:
            flags = (await mb.read_input_registers(5, 1))[0]
            if flags & 2:
                return "overtemp_trip"
            if flags & 4:
                return "settled"
            return "ramping" if (flags & 1) else "idle"

        @dev.on_stop(evidence="measured")
        async def stop_reactor(ctx) -> None:
            await mb.write_coil(0, False)
            await mb.write_register(1, 2)  # COOL_BOOST fan full on

        @dev.action(
            effect="reversible",
            idempotency="idempotent",
            requires_lease=True,
            resources=["reactor-1/heater"],
            max_duration_ms=10_000,
            output=Schema({
                "type": "object",
                "additionalProperties": False,
                "required": ["setpoint_c", "sample_c", "settled"],
                "properties": {
                    "setpoint_c": {"type": "number", "x-bhms-unit": "Cel"},
                    "sample_c": {"type": "number", "x-bhms-unit": "Cel"},
                    "settled": {"type": "boolean"},
                },
            }),
        )
        async def set_temperature(
            ctx,
            target_c: Range(20.0, 140.0, unit="Cel"),
            enable: bool = True,
            wait_settled: bool = True,
            timeout_s: Range(0.1, 6.0, unit="s") = 3.5,
        ) -> dict[str, Any]:
            try:
                await mb.write_register(0, round(target_c * 100))
                await mb.write_register(1, 1)
                await mb.write_coil(0, enable)
            except ModbusTcpError as exc:
                raise DeviceFault(
                    str(exc),
                    effect="none",
                    proof="Modbus slave rejected coil/register write (overtemp_trip active)",
                    hint="Read status / temperature_c and call clear_overtemp_trip once cooled",
                ) from exc
            deadline = asyncio.get_running_loop().time() + timeout_s
            while wait_settled and asyncio.get_running_loop().time() < deadline:
                regs = await mb.read_input_registers(0, 6)
                t_cur = struct.unpack(">h", struct.pack(">H", regs[0]))[0] / 100.0
                if abs(t_cur - target_c) <= 0.6:
                    break
                await asyncio.sleep(0.04)
            regs = await mb.read_input_registers(0, 6)
            t_cur = struct.unpack(">h", struct.pack(">H", regs[0]))[0] / 100.0
            self.world.reactor_temp_c = t_cur
            return {
                "setpoint_c": round(target_c, 2),
                "sample_c": round(t_cur, 2),
                "settled": abs(t_cur - target_c) <= 0.8,
            }

        @dev.action(
            effect="reversible",
            idempotency="idempotent",
            requires_lease=True,
            resources=["reactor-1/heater"],
            max_duration_ms=2500,
            output=Schema({
                "type": "object",
                "additionalProperties": False,
                "required": ["cleared", "status"],
                "properties": {
                    "cleared": {"type": "boolean"},
                    "status": {"type": "string"},
                },
            }),
        )
        async def clear_overtemp_trip(ctx) -> dict[str, Any]:
            try:
                await mb.write_coil(1, True)
            except ModbusTcpError as exc:
                raise DeviceFault(str(exc), effect="none", hint="Wait for block cooling before reset") from exc
            flags = (await mb.read_input_registers(5, 1))[0]
            return {"cleared": not bool(flags & 2), "status": "overtemp_trip" if (flags & 2) else "idle"}

        @dev.action(
            effect="irreversible",
            idempotency="relative",
            requires_lease=True,
            resources=["reactor-1/heater"],
            max_duration_ms=3000,
            output=Schema({
                "type": "object",
                "additionalProperties": False,
                "required": ["total_aging_hours", "reactor_temp_c"],
                "properties": {
                    "total_aging_hours": {"type": "number", "x-bhms-unit": "h"},
                    "reactor_temp_c": {"type": "number", "x-bhms-unit": "Cel"},
                },
            }),
        )
        async def advance_aging_hours(ctx, hours: Range(1.0, 48.0, unit="h")) -> dict[str, Any]:
            return self.world.advance_aging(hours)

        return srv

    async def _build_smu_server(self) -> DeviceServer:
        assert self.scpi_driver is not None
        scpi = self.scpi_driver
        srv = DeviceServer("smu-srv", store=None, policy=_gw_upstream_policy())
        dev = srv.device(
            "keithley-sim",
            name="SCPI 4-Point Solar SMU",
            capabilities=["io.bhms.smu.v1"],
            resources=["keithley-sim/channel"],
        )

        @dev.property(schema={"type": "string"}, evidence="measured")
        async def idn(challenge: str | None = None) -> str:
            return (await scpi.idn()).strip()

        @dev.property(unit="Ohm", evidence="measured")
        async def resistance_ohm(challenge: str | None = None) -> float:
            await scpi.write("OUTP ON")
            return round(float((await scpi.query("MEAS:RES?")).strip()), 3)

        @dev.property(unit="1", evidence="measured", description="Manual ND wheel irradiance in suns")
        async def irradiance_sun(challenge: str | None = None) -> float:
            return self.world.irradiance_sun_from_nd()

        @dev.action(
            effect="none",
            idempotency="idempotent",
            requires_lease=True,
            resources=["keithley-sim/channel"],
            max_duration_ms=3000,
            output=Schema({
                "type": "object",
                "additionalProperties": False,
                "required": ["slot", "irradiance_sun", "probe_clamped", "pce_pct", "voc_v", "jsc_ma_cm2", "ff_pct", "blobId", "mediaType", "byteLength", "csv_preview"],
                "properties": {
                    "slot": {"type": "integer", "x-bhms-unit": "1"},
                    "irradiance_sun": {"type": "number", "x-bhms-unit": "1"},
                    "probe_clamped": {"type": "boolean"},
                    "pce_pct": {"type": "number", "x-bhms-unit": "%"},
                    "voc_v": {"type": "number", "x-bhms-unit": "V"},
                    "jsc_ma_cm2": {"type": "number", "x-bhms-unit": "mA"},
                    "ff_pct": {"type": "number", "x-bhms-unit": "%"},
                    "blobId": {"type": "string"},
                    "mediaType": {"type": "string"},
                    "byteLength": {"type": "integer", "x-bhms-unit": "By"},
                    "csv_preview": {"type": "string"},
                },
            }),
        )
        async def run_jv_sweep(
            ctx,
            v_start_v: Range(-0.5, 0.2, unit="V") = -0.1,
            v_stop_v: Range(0.5, 1.5, unit="V") = 1.2,
            points: Range(15, 80, unit="1", integer=True) = 35,
        ) -> dict[str, Any]:
            await scpi.write("OUTP ON")
            raw = (await scpi.query(f"SENS:JV:SWEEP? {v_start_v},{v_stop_v},{points}")).strip()
            await scpi.write("OUTP OFF")
            parts = raw.split("|")
            meta = {}
            for item in parts[:-1]:
                k, _, v = item.partition("=")
                meta[k] = float(v) if "." in v else int(v)
            rows_csv = "voltage_v,current_density_ma_cm2\n" + "\n".join(parts[-1].split(";")) + "\n"
            raw_bytes = rows_csv.encode("utf-8")
            blob = srv.blobs.write(raw_bytes, "text/csv")
            return {
                "slot": int(meta["SLOT"]),
                "irradiance_sun": float(meta["IRR"]),
                "probe_clamped": bool(meta["CLAMP"]),
                "pce_pct": float(meta["PCE"]),
                "voc_v": float(meta["VOC"]),
                "jsc_ma_cm2": float(meta["JSC"]),
                "ff_pct": float(meta["FF"]),
                "blobId": blob["blobId"],
                "mediaType": "text/csv",
                "byteLength": len(raw_bytes),
                "csv_preview": "\n".join(rows_csv.splitlines()[:8]),
            }

        @dev.action(
            effect="none",
            idempotency="idempotent",
            requires_lease=True,
            resources=["keithley-sim/channel"],
            max_duration_ms=2000,
            output=Schema({
                "type": "object",
                "additionalProperties": False,
                "required": ["resistance_ohm"],
                "properties": {"resistance_ohm": {"type": "number", "x-bhms-unit": "Ohm"}},
            }),
        )
        async def measure_resistance(ctx) -> dict[str, Any]:
            await scpi.write("OUTP ON")
            r_val = float((await scpi.query("MEAS:RES?")).strip())
            await scpi.write("OUTP OFF")
            return {"resistance_ohm": round(r_val, 3)}

        return srv

    async def _build_lab_server(self) -> DeviceServer:
        assert (
            self.i2c_sht31 is not None
            and self.i2c_ina219 is not None
            and self.i2c_bmp280 is not None
            and self.i2c_mcp is not None
            and self.can_stage is not None
        )
        sht31_drv = self.i2c_sht31
        ina_drv = self.i2c_ina219
        bmp_drv = self.i2c_bmp280
        mcp_drv = self.i2c_mcp
        can_drv = self.can_stage

        srv = DeviceServer("lab-srv", store=None, policy=_gw_upstream_policy())

        # ---------------- 1. lab/microscope-1
        scope = srv.device(
            "microscope-1",
            name="CANopen Perovskite Optical Microscope",
            capabilities=["io.bhms.microscope.v1", "io.bhms.camera.v1"],
            resources=["microscope-1/stage", "microscope-1/optics"],
        )
        scope.stream("camera_live", media_type="image/png", description="Live thin-lens brightfield/PL PNG stream")

        @scope.property(unit="um", evidence="measured")
        async def z_um(challenge: str | None = None) -> float:
            raw = await can_drv.sdo_read_u32(0x6066)
            return round(struct.unpack("<i", struct.pack("<I", raw))[0] / 10.0, 2)

        @scope.property(unit="%", evidence="measured", description="Glovebox RH% via I2C SHT31 + CRC-8")
        async def chamber_rh_pct(challenge: str | None = None) -> float:
            raw = await sht31_drv.read_register(0x24, 6)
            _, rh = SHT31Chip.decode_frame(raw)
            return round(rh, 1)

        @scope.property(unit="Cel", evidence="measured", description="Glovebox temp via I2C SHT31 + CRC-8")
        async def chamber_temp_c(challenge: str | None = None) -> float:
            raw = await sht31_drv.read_register(0x24, 6)
            tc, _ = SHT31Chip.decode_frame(raw)
            return round(tc, 2)

        @scope.property(schema={"type": "boolean"}, evidence="measured")
        async def polarizer_engaged(challenge: str | None = None) -> bool:
            return self.world.polarizer_engaged

        @scope.property(unit="deg", evidence="measured")
        async def lamp_dimmer_deg(challenge: str | None = None) -> float:
            return round(self.world.lamp_dimmer_deg, 1)

        @scope.action(
            effect="reversible",
            idempotency="idempotent",
            requires_lease=True,
            resources=["microscope-1/stage"],
            max_duration_ms=4000,
            output=Schema({
                "type": "object",
                "additionalProperties": False,
                "required": ["x_um", "y_um", "z_um"],
                "properties": {
                    "x_um": {"type": "number", "x-bhms-unit": "um"},
                    "y_um": {"type": "number", "x-bhms-unit": "um"},
                    "z_um": {"type": "number", "x-bhms-unit": "um"},
                },
            }),
        )
        async def move_stage(
            ctx,
            x_um: Range(-2000.0, 2000.0, unit="um", nullable=True) = None,
            y_um: Range(-2000.0, 2000.0, unit="um", nullable=True) = None,
            z_um: Range(-300.0, 300.0, unit="um", nullable=True) = None,
        ) -> dict[str, Any]:
            if x_um is not None:
                await can_drv.sdo_write_u32(0x607A, 0, struct.unpack("<I", struct.pack("<i", round(x_um * 10)))[0])
            if y_um is not None:
                await can_drv.sdo_write_u32(0x607B, 0, struct.unpack("<I", struct.pack("<i", round(y_um * 10)))[0])
            if z_um is not None:
                await can_drv.sdo_write_u32(0x607C, 0, struct.unpack("<I", struct.pack("<i", round(z_um * 10)))[0])
            deadline = asyncio.get_running_loop().time() + 1.5
            while asyncio.get_running_loop().time() < deadline:
                if (await can_drv.sdo_read_u32(0x6041)) & 0x0400:
                    break
                await asyncio.sleep(0.02)
            rx = struct.unpack("<i", struct.pack("<I", await can_drv.sdo_read_u32(0x6064)))[0] / 10.0
            ry = struct.unpack("<i", struct.pack("<I", await can_drv.sdo_read_u32(0x6065)))[0] / 10.0
            rz = struct.unpack("<i", struct.pack("<I", await can_drv.sdo_read_u32(0x6066)))[0] / 10.0
            return {"x_um": round(rx, 2), "y_um": round(ry, 2), "z_um": round(rz, 2)}

        @scope.action(
            effect="none",
            idempotency="idempotent",
            max_duration_ms=3000,
            output=Schema({
                "type": "object",
                "additionalProperties": False,
                "required": ["blobId", "mediaType", "byteLength", "slot", "sharpness", "mean_brightness_u8", "lamp_dimmer_deg", "polarizer_engaged", "stage_z_um"],
                "properties": {
                    "blobId": {"type": "string"},
                    "mediaType": {"type": "string"},
                    "byteLength": {"type": "integer", "x-bhms-unit": "By"},
                    "slot": {"type": "integer", "x-bhms-unit": "1"},
                    "sharpness": {"type": "number", "x-bhms-unit": "1"},
                    "mean_brightness_u8": {"type": "number", "x-bhms-unit": "1"},
                    "lamp_dimmer_deg": {"type": "number", "x-bhms-unit": "deg"},
                    "polarizer_engaged": {"type": "boolean"},
                    "stage_z_um": {"type": "number", "x-bhms-unit": "um"},
                },
            }),
        )
        async def snap(ctx) -> dict[str, Any]:
            png, meta = self.world.render_microscope_png()
            blob = srv.blobs.write(png, "image/png")
            await srv.streams.push("microscope-1", "camera_live", png, media_type="image/png")
            return {
                "blobId": blob["blobId"],
                "mediaType": "image/png",
                "byteLength": len(png),
                "slot": meta["slot"],
                "sharpness": meta["sharpness"],
                "mean_brightness_u8": meta["mean_brightness_u8"],
                "lamp_dimmer_deg": meta["lamp_dimmer_deg"],
                "polarizer_engaged": meta["polarizer_engaged"],
                "stage_z_um": meta["stage_z_um"],
            }

        # ---------------- 2. lab/cell-cam-1 (Overhead gauge vision + physical station map)
        cam = srv.device(
            "cell-cam-1",
            name="Overhead Workspace Camera & Station Map",
            capabilities=["io.bhms.camera.v1"],
            resources=["cell-cam-1/sensor"],
        )
        cam.stream("overhead_live", media_type="image/png", description="512x384 benchtop rotary dial & gauge view")

        @cam.property(schema={"type": "string"}, evidence="reported", description="JSON map of physical knob/button/dock poses and tools")
        async def station_map_json(challenge: str | None = None) -> str:
            return json.dumps(STATION_MAP, separators=(",", ":"))

        @cam.property(unit="1", evidence="measured")
        async def active_slot(challenge: str | None = None) -> int:
            return self.world.active_slot

        @cam.action(
            effect="none",
            idempotency="idempotent",
            max_duration_ms=2500,
            output=Schema({
                "type": "object",
                "additionalProperties": False,
                "required": ["blobId", "mediaType", "byteLength", "spin_dial_deg", "n2_valve_deg", "lamp_dimmer_deg", "nd_wheel_deg", "active_slot", "docked_tool"],
                "properties": {
                    "blobId": {"type": "string"},
                    "mediaType": {"type": "string"},
                    "byteLength": {"type": "integer", "x-bhms-unit": "By"},
                    "spin_dial_deg": {"type": "number", "x-bhms-unit": "deg"},
                    "n2_valve_deg": {"type": "number", "x-bhms-unit": "deg"},
                    "lamp_dimmer_deg": {"type": "number", "x-bhms-unit": "deg"},
                    "nd_wheel_deg": {"type": "number", "x-bhms-unit": "deg"},
                    "active_slot": {"type": "integer", "x-bhms-unit": "1"},
                    "docked_tool": {"type": "string"},
                },
            }),
        )
        async def snap_overhead(ctx) -> dict[str, Any]:
            png, meta = OverheadCameraRenderer.render_png(self.world)
            blob = srv.blobs.write(png, "image/png")
            await srv.streams.push("cell-cam-1", "overhead_live", png, media_type="image/png")
            return {
                "blobId": blob["blobId"],
                "mediaType": "image/png",
                "byteLength": len(png),
                "spin_dial_deg": meta["spin_dial_deg"],
                "n2_valve_deg": meta["n2_valve_deg"],
                "lamp_dimmer_deg": meta["lamp_dimmer_deg"],
                "nd_wheel_deg": meta["nd_wheel_deg"],
                "active_slot": meta["active_slot"],
                "docked_tool": meta["docked_tool"],
            }

        @cam.action(
            effect="reversible",
            idempotency="idempotent",
            max_duration_ms=2500,
            output=Schema({
                "type": "object",
                "additionalProperties": False,
                "required": ["slot", "pce_pct", "grain_um", "pinhole_pct", "r_shunt_ohm"],
                "properties": {
                    "slot": {"type": "integer", "x-bhms-unit": "1"},
                    "pce_pct": {"type": "number", "x-bhms-unit": "%"},
                    "grain_um": {"type": "number", "x-bhms-unit": "um"},
                    "pinhole_pct": {"type": "number", "x-bhms-unit": "%"},
                    "r_shunt_ohm": {"type": "number", "x-bhms-unit": "Ohm"},
                },
            }),
        )
        async def deposit_recipe_wafer(
            ctx,
            slot: Range(1, 6, unit="1", integer=True),
            precursor_ratio: Range(0.85, 1.25, unit="1"),
            precursor_ul: Range(20.0, 120.0, unit="uL"),
            antisolvent_ul: Range(10.0, 120.0, unit="uL"),
            anneal_temp_c: Range(60.0, 140.0, unit="Cel"),
        ) -> dict[str, Any]:
            w = self.world.deposit_and_anneal_recipe(
                slot=slot,
                precursor_ratio=precursor_ratio,
                precursor_ul=precursor_ul,
                antisolvent_ul=antisolvent_ul,
                anneal_temp_c=anneal_temp_c,
            )
            return {
                "slot": w.slot,
                "pce_pct": w.pce_pct,
                "grain_um": w.grain_um,
                "pinhole_pct": w.pinhole_pct,
                "r_shunt_ohm": w.r_shunt_ohm,
            }

        @cam.action(
            effect="reversible",
            idempotency="idempotent",
            max_duration_ms=1000,
            output=Schema({
                "type": "object",
                "additionalProperties": False,
                "required": ["active_slot"],
                "properties": {"active_slot": {"type": "integer", "x-bhms-unit": "1"}},
            }),
        )
        async def select_active_slot(ctx, slot: Range(0, 6, unit="1", integer=True)) -> dict[str, Any]:
            self.world.active_slot = slot
            return {"active_slot": slot}

        # ---------------- 3. lab/tool-dock-1 (Automatic tool-ID changer rack for sim_arm)
        dock = srv.device(
            "tool-dock-1",
            name="Arm Magnetic Tool-Changer Rack",
            capabilities=["io.bhms.tool-rack.v1"],
            resources=["tool-dock-1/bay"],
        )

        @dock.property(schema={"type": "string"}, evidence="measured")
        async def docked_tool(challenge: str | None = None) -> str:
            return self.world.docked_tool

        @dock.action(
            effect="reversible",
            idempotency="idempotent",
            requires_lease=True,
            resources=["tool-dock-1/bay"],
            max_duration_ms=2500,
            output=Schema({
                "type": "object",
                "additionalProperties": False,
                "required": ["tool_name", "tool_id_ohm", "station"],
                "properties": {
                    "tool_name": {"type": "string"},
                    "tool_id_ohm": {"type": "number", "x-bhms-unit": "Ohm"},
                    "station": {"type": "string"},
                },
            }),
        )
        async def mate_tool(
            ctx,
            tool_name: Schema({"type": "string", "enum": ["gripper", "knob_turner", "button_presser", "none"]}),
        ) -> dict[str, Any]:
            if tool_name == "none":
                if self.include_subprocesses:
                    self.inject_arm_ctl("tool none")
                self.world.docked_tool = "none"
                await asyncio.sleep(0.08)
                return {"tool_name": "none", "tool_id_ohm": 0.0, "station": self.world.active_station}
            ohm = _TOOL_OHMS[tool_name]
            if self.include_subprocesses:
                self.inject_arm_ctl(f"tool {int(ohm)}")
            self.world.docked_tool = tool_name
            await asyncio.sleep(0.1)  # allow C firmware ADC debounce to settle
            return {"tool_name": tool_name, "tool_id_ohm": ohm, "station": self.world.active_station}

        # ---------------- 4. lab/pump-1 (Microfluidic syringe pump over I2C BMP280 & INA219)
        pump_dev = srv.device(
            "pump-1",
            name="I2C Dual-Channel Fluidics Pump",
            capabilities=["io.bhms.fluidics.v1"],
            resources=["pump-1/plunger"],
        )

        @pump_dev.property(unit="kPa", evidence="measured")
        async def line_pressure_kpa(challenge: str | None = None) -> float:
            calib = await bmp_drv.read_register(0x88, 24)
            burst = await bmp_drv.read_register(0xF7, 6)
            adc_p = (burst[0] << 12) | (burst[1] << 4) | (burst[2] >> 4)
            adc_t = (burst[3] << 12) | (burst[4] << 4) | (burst[5] >> 4)
            press_pa, _ = BMP280Chip.compensate(adc_p, adc_t, calib)
            return round(press_pa / 1000.0, 3)

        @pump_dev.property(unit="mA", evidence="measured")
        async def motor_current_ma(challenge: str | None = None) -> float:
            return float(struct.unpack(">h", await ina_drv.read_register(0x04, 2))[0])

        @pump_dev.property(unit="uL", evidence="measured")
        async def dispensed_total_ul(challenge: str | None = None) -> float:
            return round(self.pump.dispensed_total_ul, 2)

        @pump_dev.action(
            effect="reversible",
            idempotency="idempotent",
            requires_lease=True,
            resources=["pump-1/plunger"],
            max_duration_ms=2000,
            output=Schema({
                "type": "object",
                "additionalProperties": False,
                "required": ["primed", "line_pressure_kpa"],
                "properties": {
                    "primed": {"type": "boolean"},
                    "line_pressure_kpa": {"type": "number", "x-bhms-unit": "kPa"},
                },
            }),
        )
        async def prime(ctx) -> dict[str, Any]:
            res = self.pump.prime()
            return {"primed": res["primed"], "line_pressure_kpa": res["line_pressure_kpa"]}

        @pump_dev.action(
            effect="reversible",
            idempotency="idempotent",
            requires_lease=True,
            resources=["pump-1/plunger"],
            max_duration_ms=2500,
            output=Schema({
                "type": "object",
                "additionalProperties": False,
                "required": ["clog_cleared", "line_pressure_kpa"],
                "properties": {
                    "clog_cleared": {"type": "boolean"},
                    "line_pressure_kpa": {"type": "number", "x-bhms-unit": "kPa"},
                },
            }),
        )
        async def clear_line_clog(ctx) -> dict[str, Any]:
            self.pump.clog_factor = 1.0
            self.pump.overpressure_fault = False
            self.pump.line_pressure_pa = self.pump.p_atm_pa + 250.0
            self.pump._sync_chips()
            return {"clog_cleared": True, "line_pressure_kpa": round(self.pump.line_pressure_pa / 1000.0, 3)}

        @pump_dev.action(
            effect="irreversible",
            idempotency="relative",
            requires_lease=True,
            resources=["pump-1/plunger"],
            max_duration_ms=3000,
            output=Schema({
                "type": "object",
                "additionalProperties": False,
                "required": ["dispensed_ul", "peak_pressure_kpa", "reservoir_ul"],
                "properties": {
                    "dispensed_ul": {"type": "number", "x-bhms-unit": "uL"},
                    "peak_pressure_kpa": {"type": "number", "x-bhms-unit": "kPa"},
                    "reservoir_ul": {"type": "number", "x-bhms-unit": "uL"},
                },
            }),
        )
        async def dispense(
            ctx,
            volume_ul: Range(1.0, 200.0, unit="uL"),
            rate_ul_s: Range(1.0, 80.0, unit="uL/s") = 25.0,
        ) -> dict[str, Any]:
            try:
                return self.pump.dispense(volume_ul, rate_ul_s=rate_ul_s)
            except Exception as exc:
                raise DeviceFault(
                    str(exc),
                    effect="unknown",
                    hint="Clear clog via clear_line_clog and verify BMP280 line_pressure_kpa",
                ) from exc

        @pump_dev.action(
            effect="irreversible",
            idempotency="relative",
            requires_lease=True,
            resources=["pump-1/plunger"],
            max_duration_ms=3000,
            output=Schema({
                "type": "object",
                "additionalProperties": False,
                "required": ["purged_ul"],
                "properties": {"purged_ul": {"type": "number", "x-bhms-unit": "uL"}},
            }),
        )
        async def purge(ctx, volume_ul: Range(10.0, 300.0, unit="uL") = 100.0) -> dict[str, Any]:
            res = self.pump.purge(volume_ul)
            return {"purged_ul": res["purged_ul"]}

        # ---------------- 5. lab/interlock-1 & lab/laser-1
        ilock = srv.device(
            "interlock-1",
            name="I2C MCP23017 Safety Interlock",
            capabilities=["io.bhms.safety.v1"],
            resources=["interlock-1/bus"],
        )

        @ilock.property(schema={"type": "boolean"}, evidence="measured")
        async def safe_for_laser(challenge: str | None = None) -> bool:
            a = (await mcp_drv.read_register(MCP23017Chip.GPIOA, 1))[0]
            return bool(
                (a & MCP23017Chip.BIT_DOOR_CLOSED)
                and (a & MCP23017Chip.BIT_KEYSWITCH_ARMED)
                and not (a & MCP23017Chip.BIT_LEAK_FAULT)
                and (a & MCP23017Chip.BIT_ESTOP_HEALTHY)
            )

        @ilock.property(schema={"type": "boolean"}, evidence="measured")
        async def door_closed(challenge: str | None = None) -> bool:
            return bool((await mcp_drv.read_register(MCP23017Chip.GPIOA, 1))[0] & MCP23017Chip.BIT_DOOR_CLOSED)

        @ilock.action(
            effect="reversible",
            idempotency="idempotent",
            requires_lease=True,
            resources=["interlock-1/bus"],
            max_duration_ms=2000,
            output=Schema({
                "type": "object",
                "additionalProperties": False,
                "required": ["shutter_open", "safe_for_laser"],
                "properties": {
                    "shutter_open": {"type": "boolean"},
                    "safe_for_laser": {"type": "boolean"},
                },
            }),
        )
        async def arm_laser_shutter(ctx, open_shutter: bool) -> dict[str, Any]:
            a = (await mcp_drv.read_register(MCP23017Chip.GPIOA, 1))[0]
            safe = bool(
                (a & MCP23017Chip.BIT_DOOR_CLOSED)
                and (a & MCP23017Chip.BIT_KEYSWITCH_ARMED)
                and not (a & MCP23017Chip.BIT_LEAK_FAULT)
                and (a & MCP23017Chip.BIT_ESTOP_HEALTHY)
            )
            if open_shutter and not safe:
                raise DeviceFault("Safety interlock open on MCP23017", effect="none", proof="GPIOA door/estop unsafe")
            cur_b = (await mcp_drv.read_register(MCP23017Chip.OLATB, 1))[0]
            nxt = (cur_b | MCP23017Chip.OUT_LASER_SHUTTER) if open_shutter else (cur_b & ~MCP23017Chip.OUT_LASER_SHUTTER)
            await mcp_drv.write_register(MCP23017Chip.OLATB, bytes([nxt]))
            return {"shutter_open": bool(nxt & MCP23017Chip.OUT_LASER_SHUTTER), "safe_for_laser": safe}

        laser = srv.device(
            "laser-1",
            name="UV Edge-Isolation Scribing Laser",
            capabilities=["io.bhms.laser.v1"],
            resources=["laser-1/emitter"],
        )

        @laser.action(
            effect="hazardous",
            idempotency="relative",
            requires_lease=True,
            resources=["laser-1/emitter"],
            max_duration_ms=3000,
            output=Schema({
                "type": "object",
                "additionalProperties": False,
                "required": ["slot", "energy_mj", "total_scribed_mj", "r_shunt_before_ohm", "r_shunt_after_ohm"],
                "properties": {
                    "slot": {"type": "integer", "x-bhms-unit": "1"},
                    "energy_mj": {"type": "number", "x-bhms-unit": "mJ"},
                    "total_scribed_mj": {"type": "number", "x-bhms-unit": "mJ"},
                    "r_shunt_before_ohm": {"type": "number", "x-bhms-unit": "Ohm"},
                    "r_shunt_after_ohm": {"type": "number", "x-bhms-unit": "Ohm"},
                },
            }),
        )
        async def fire_trim_pulse(ctx, energy_mj: Range(1.0, 25.0, unit="mJ")) -> dict[str, Any]:
            a = (await mcp_drv.read_register(MCP23017Chip.GPIOA, 1))[0]
            safe = bool(
                (a & MCP23017Chip.BIT_DOOR_CLOSED)
                and (a & MCP23017Chip.BIT_KEYSWITCH_ARMED)
                and not (a & MCP23017Chip.BIT_LEAK_FAULT)
                and (a & MCP23017Chip.BIT_ESTOP_HEALTHY)
            )
            try:
                return self.world.apply_laser_scribe(energy_mj, safe_interlock=safe)
            except InterlockFaultError as exc:
                raise DeviceFault(
                    str(exc),
                    effect="none",
                    proof="MCP23017 GPIOA hardware safety interlock blocked laser pulse",
                    hint="Verify door_closed and safe_for_laser on lab/interlock-1",
                ) from exc

        return srv

    async def __aenter__(self) -> "FabLabCell":
        try:
            state_dir = self.work_dir / "gw_state"
            state_dir.mkdir(parents=True, exist_ok=True)

            mb_port = await self.modbus_server.start()
            scpi_port = await self.scpi_server.start()

            self.modbus_client = ModbusTcpClient("127.0.0.1", mb_port)
            await self.modbus_client.connect()

            self.scpi_channel = TcpByteChannel("127.0.0.1", scpi_port)
            self.scpi_driver = SCPIDriver(f"TCPIP::127.0.0.1::{scpi_port}::SOCKET", channel=self.scpi_channel)
            await self.scpi_driver.connect()

            backend = self.i2c.make_backend()
            self.i2c_sht31 = I2CDriver("i2c-1", 0x44, backend=backend, bus_lock=self.i2c.lock)
            self.i2c_ina219 = I2CDriver("i2c-1", 0x40, backend=backend, bus_lock=self.i2c.lock)
            self.i2c_bmp280 = I2CDriver("i2c-1", 0x76, backend=backend, bus_lock=self.i2c.lock)
            self.i2c_mcp = I2CDriver("i2c-1", 0x20, backend=backend, bus_lock=self.i2c.lock)
            for drv in (self.i2c_sht31, self.i2c_ina219, self.i2c_bmp280, self.i2c_mcp):
                await drv.connect()

            self.can_stage = CANOpenDriver("can0", node_id=3, exchange_fn=self.stage_node.exchange)
            await self.can_stage.connect()

            self.thermal_srv = await self._build_thermal_server()
            self.smu_srv = await self._build_smu_server()
            self.lab_srv = await self._build_lab_server()
            await self.thermal_srv.start()
            await self.smu_srv.start()
            await self.lab_srv.start()

            upstreams_toml = ""
            expected = {
                "thermal/reactor-1",
                "smu/keithley-sim",
                "lab/microscope-1",
                "lab/cell-cam-1",
                "lab/tool-dock-1",
                "lab/pump-1",
                "lab/interlock-1",
                "lab/laser-1",
            }
            if self.include_subprocesses:
                if not DEFAULT_SIM_ARM.is_file() or not DEFAULT_SIM_BENCH.is_file() or not TS_CAROUSEL.is_file():
                    raise FileNotFoundError("Missing compiled sim_arm, sim_bench, or carousel_server.mjs")
                fifo = self.work_dir / "arm_ctl"
                if fifo.exists():
                    fifo.unlink()
                os.mkfifo(fifo)
                self.ctl_fd = os.open(fifo, os.O_RDWR | os.O_NONBLOCK)
                upstreams_toml = f"""
[[upstream]]
name = "arm"
type = "compact"
port = "spawn:{DEFAULT_SIM_ARM} --epoch {state_dir / 'arm.epoch'} --ctl {fifo}"
sidecar = "{ARM_SIDECAR}"
reply_timeout_ms = 350
hello_timeout_ms = 1000

[[upstream]]
name = "mcu"
type = "compact"
port = "spawn:{DEFAULT_SIM_BENCH} --epoch {state_dir / 'mcu.epoch'}"
sidecar = "{BENCH_SIDECAR}"
reply_timeout_ms = 350
hello_timeout_ms = 1000

[[upstream]]
name = "carousel"
stdio = "node {TS_CAROUSEL} --memory"
"""
                expected |= {"arm/bhms-arm", "mcu/bench-rig", "carousel/carousel-1"}

            cfg_path = self.work_dir / "fab_gateway.toml"
            cfg_path.write_text(
                f"""
[gateway]
id = "autonomous-perovskite-fab"
state_dir = "{state_dir}"
connect_wait_ms = 10000
upstream_timeout_ms = 10000
trust_same_uid = false
max_blob_bytes = 4194304
max_concurrent_streams = 16
instructions = "Autonomous Perovskite Thin-Film Lab Cell."

[topology]
exclusiveWith = {{ "arm/bhms-arm/joints" = ["lab/microscope-1/stage", "carousel/carousel-1/rotor"], "lab/laser-1/emitter" = ["arm/bhms-arm/joints"] }}

{upstreams_toml}

[principals.agent]
tokens = ["{_sha(TOK_AGENT)}"]
scopes = [
  "read",
  "lease",
  "programs:run",
  "invoke:arm/*/*",
  "invoke:arm/bhms-arm/enable",
  "invoke:arm/bhms-arm/grip",
  "invoke:arm/bhms-arm/turn",
  "invoke:arm/bhms-arm/press",
  "invoke:arm/bhms-arm/release_torque",
  "invoke:mcu/*/*",
  "invoke:carousel/*/*",
  "invoke:thermal/*/*",
  "invoke:smu/*/*",
  "invoke:lab/microscope-1/*",
  "invoke:lab/cell-cam-1/*",
  "invoke:lab/tool-dock-1/*",
  "invoke:lab/interlock-1/*",
  "invoke:lab/laser-1/*",
  "invoke:lab/laser-1/fire_trim_pulse",
  "invoke:lab/pump-1/prime",
  "invoke:lab/pump-1/clear_line_clog",
  "invoke:lab/pump-1/dispense",
  "stop"
]
bounds = {{ "lab/pump-1/dispense" = {{ volume_ul = {{ maximum = 200 }} }}, "lab/laser-1/fire_trim_pulse" = {{ energy_mj = {{ maximum = 25.0 }} }} }}
budgets = [{{ id = "reagent", action = "lab/pump-1/dispense", quantity = "/volume_ul", unit = "uL", total = 800, windowMs = 3600000 }}]

[principals.safety]
tokens = ["{_sha(TOK_SAFETY)}"]
scopes = ["read", "stop"]

[principals.operator]
tokens = ["{_sha(TOK_OPERATOR)}"]
scopes = ["admin"]
""",
                encoding="utf-8",
            )

            base_cfg = load_config(cfg_path)
            t_srv, s_srv, l_srv = self.thermal_srv, self.smu_srv, self.lab_srv
            assert t_srv is not None and s_srv is not None and l_srv is not None
            inproc = (
                UpstreamConfig(name="thermal", connector=lambda s=t_srv: connect_in_process(s.rpc)),  # type: ignore[arg-type]
                UpstreamConfig(name="smu", connector=lambda s=s_srv: connect_in_process(s.rpc)),      # type: ignore[arg-type]
                UpstreamConfig(name="lab", connector=lambda s=l_srv: connect_in_process(s.rpc)),      # type: ignore[arg-type]
            )
            cfg = GatewayConfig(
                **{k: getattr(base_cfg, k) for k in GatewayConfig.__dataclass_fields__ if k != "upstreams"},
                upstreams=base_cfg.upstreams + inproc,
            )
            self.gateway = Gateway(cfg)
            await self.gateway.start()
            self.gateway.journal.listeners.append(self._on_gateway_journal_change)

            ws_listener = await self.gateway.listen("ws://127.0.0.1:0")
            http_listener = await self.gateway.listen("http://127.0.0.1:0/bhms")
            octet_listener = await self.gateway.listen_http_octet("http://127.0.0.1:0")

            self.ws_url = f"ws://127.0.0.1:{ws_listener.address[1]}"
            self.http_url = f"http://127.0.0.1:{http_listener.address[1]}/bhms"
            self.octet_url = f"http://127.0.0.1:{octet_listener.address[1]}"

            for _ in range(160):
                if expected.issubset(set(self.gateway.catalog)) and all(up.available for up in self.gateway.upstreams.values()):
                    break
                await asyncio.sleep(0.05)
            if not expected.issubset(set(self.gateway.catalog)):
                raise RuntimeError(f"Gateway missing devices: {expected - set(self.gateway.catalog)}")
            if not await self.gateway.wait_validated(timeout=15.0):
                raise RuntimeError("Gateway validation failed")
            return self
        except BaseException:
            await self.__aexit__(None, None, None)
            raise

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if self.gateway is not None:
            await self.gateway.close()
            self.gateway = None
        for srv in (self.lab_srv, self.smu_srv, self.thermal_srv):
            if srv is not None:
                with contextlib.suppress(Exception):
                    await srv.close()
        if self.can_stage is not None:
            with contextlib.suppress(Exception):
                await self.can_stage.disconnect()
        for drv in (self.i2c_sht31, self.i2c_ina219, self.i2c_bmp280, self.i2c_mcp):
            if drv is not None:
                with contextlib.suppress(Exception):
                    await drv.disconnect()
        if self.scpi_driver is not None:
            with contextlib.suppress(Exception):
                await self.scpi_driver.disconnect()
        if self.modbus_client is not None:
            with contextlib.suppress(Exception):
                await self.modbus_client.close()
        await self.scpi_server.close()
        await self.modbus_server.close()
        if self.ctl_fd is not None:
            with contextlib.suppress(OSError):
                os.close(self.ctl_fd)
            self.ctl_fd = None
