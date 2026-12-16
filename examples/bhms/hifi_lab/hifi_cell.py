"""Combined 9-device multi-runtime Physical AI Lab Cell running behind one BHMS Gateway."""

import asyncio
import contextlib
import hashlib
import os
import struct
import time
from pathlib import Path
from typing import Any

from bhms.drivers.bus import I2CDriver
from bhms.drivers.instruments import CANOpenDriver, SCPIDriver
from bhms.gateway import Gateway, GatewayConfig, UpstreamConfig, load_config
from bhms.runtime.authority import Policy
from bhms.server.context import DeviceFault
from bhms.server.decorators import OneOf, Range, Schema
from bhms.server.server import DeviceServer
from bhms.testing.memory import connect_in_process
from examples.bhms.hifi_lab.chips import (
    BMP280Chip,
    CANopenStageNode,
    INA219Chip,
    MCP23017Chip,
    SHT31Chip,
    VirtualI2CBus,
)
from examples.bhms.hifi_lab.optics_fluidics import (
    FluidicsPumpPhysics,
    OpticalMicroscopePhysics,
)
from examples.bhms.hifi_lab.wire_instruments import (
    InterlockFaultError,
    LaserTrimDutPhysics,
    ModbusTcpClient,
    ModbusThermalServer,
    ScpiSmuServer,
    TcpByteChannel,
)

REPO = Path(__file__).resolve().parents[3]
LAB_CELL = REPO / "examples" / "bhms" / "lab_cell"
ARM_SIDECAR = REPO / "hardware" / "actuator" / "firmware" / "arm.sidecar.json"
BENCH_SIDECAR = REPO / "sdk" / "c" / "tests" / "host" / "bench.sidecar.json"
DEFAULT_SIM_ARM = Path(os.environ.get("BHMS_SIM_ARM", "/tmp/build_arm_fw/sim_arm"))
DEFAULT_SIM_BENCH = Path(os.environ.get("BHMS_SIM_BENCH", "/tmp/build_sdk_c/sim_bench"))
TS_CAROUSEL = LAB_CELL / "carousel_server.mjs"

TOK_AGENT = "hifi-agent-token"
TOK_SAFETY = "hifi-safety-token"
TOK_OPERATOR = "hifi-operator-token"


def _sha(tok: str) -> str:
    return "sha256:" + hashlib.sha256(tok.encode()).hexdigest()


def _gw_upstream_policy() -> Policy:
    return Policy({"gateway": {"uids": [os.getuid()], "scopes": ["admin"], "gateway": True}})


class HiFiLabCell:
    """Async context manager booting C firmware, Node TS, Modbus TCP, SCPI TCP, I2C, and CANopen."""

    def __init__(
        self,
        work_dir: Path,
        *,
        z_true_um: float = 42.0,
        sim_arm: Path = DEFAULT_SIM_ARM,
        sim_bench: Path = DEFAULT_SIM_BENCH,
        include_subprocesses: bool = True,
    ) -> None:
        self.work_dir = Path(work_dir)
        self.z_true_um = z_true_um
        self.sim_arm = sim_arm
        self.sim_bench = sim_bench
        self.include_subprocesses = include_subprocesses

        # Virtual silicon / wire / physics core
        self.i2c = VirtualI2CBus("i2c-1")
        self.sht31 = SHT31Chip(0x44, temp_c=23.2, rh_pct=44.5)
        self.ina219 = INA219Chip(0x40, bus_v=24.0, current_a=0.18)
        self.bmp280 = BMP280Chip(0x76, pressure_pa=101_325.0, temp_c=23.2)
        self.mcp23017 = MCP23017Chip(0x20)
        for chip in (self.sht31, self.ina219, self.bmp280, self.mcp23017):
            self.i2c.attach(chip)

        self.stage_node = CANopenStageNode(node_id=3, speed_um_s=800.0, accel_um_s2=3200.0)
        self.microscope = OpticalMicroscopePhysics(self.stage_node, z_true_um=z_true_um)
        self.pump = FluidicsPumpPhysics(bmp280=self.bmp280, ina219=self.ina219)
        self.dut = LaserTrimDutPhysics(initial_ohm=860.0, target_ohm=1000.0, best_z_um=z_true_um)

        self.modbus_server = ModbusThermalServer(ina219=self.ina219, time_scale=18.0)
        self.scpi_server = ScpiSmuServer(self.dut)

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
        self.ws_url: str = ""
        self.http_url: str = ""
        self.octet_url: str = ""
        self.ctl_fd: int | None = None
        self.fifo_path: Path | None = None

    def inject_arm_ctl(self, line: str) -> None:
        """Send a hardware fault/stimulus line to ``sim_arm --ctl`` FIFO (e.g. ``estop 1``)."""
        if self.ctl_fd is None:
            raise RuntimeError("sim_arm control FIFO not enabled")
        payload = line if line.endswith("\n") else line + "\n"
        os.write(self.ctl_fd, payload.encode("utf-8"))

    async def _build_thermal_server(self) -> DeviceServer:
        assert self.modbus_client is not None
        mb = self.modbus_client
        srv = DeviceServer("thermal-srv", store=None, policy=_gw_upstream_policy())
        dev = srv.device(
            "reactor-1",
            name="Modbus PID Thermal Reactor",
            capabilities=["io.bhms.thermal.v1"],
            tags=["simulator"],
            resources=["reactor-1/heater"],
        )

        @dev.property(unit="Cel", evidence="simulated", description="Sample vessel temperature via Modbus IR 0")
        async def temperature_c(challenge: str | None = None) -> float:
            reg = (await mb.read_input_registers(0, 1))[0]
            return round(struct.unpack(">h", struct.pack(">H", reg))[0] / 100.0, 2)

        @dev.property(unit="Cel", evidence="simulated", description="Heater cartridge temperature via Modbus IR 1")
        async def block_temp_c(challenge: str | None = None) -> float:
            reg = (await mb.read_input_registers(1, 1))[0]
            return round(struct.unpack(">h", struct.pack(">H", reg))[0] / 100.0, 2)

        @dev.property(unit="Cel", evidence="simulated", description="Active PID setpoint via Modbus HR 0")
        async def setpoint_c(challenge: str | None = None) -> float:
            reg = (await mb.read_holding_registers(0, 1))[0]
            return round(reg / 100.0, 2)

        @dev.property(unit="W", evidence="simulated", description="Instantaneous heater power via Modbus IR 2")
        async def heater_power_w(challenge: str | None = None) -> float:
            reg = (await mb.read_input_registers(2, 1))[0]
            return round(reg / 10.0, 2)

        @dev.property(unit="%", evidence="simulated", description="Cooling fan duty via Modbus IR 4")
        async def fan_pct(challenge: str | None = None) -> float:
            reg = (await mb.read_input_registers(4, 1))[0]
            return round(reg / 10.0, 1)

        @dev.property(schema={"type": "string"}, evidence="simulated")
        async def status(challenge: str | None = None) -> str:
            flags = (await mb.read_input_registers(5, 1))[0]
            if flags & 2:
                return "overtemp_trip"
            if flags & 4:
                return "settled"
            return "ramping" if (flags & 1) else "idle"

        @dev.action(
            effect="reversible",
            idempotency="idempotent",
            requires_lease=True,
            resources=["reactor-1/heater"],
            max_duration_ms=10_000,
            output=Schema({
                "type": "object",
                "additionalProperties": False,
                "required": ["setpoint_c", "sample_c", "heater_power_w", "settled"],
                "properties": {
                    "setpoint_c": {"type": "number", "x-bhms-unit": "Cel"},
                    "sample_c": {"type": "number", "x-bhms-unit": "Cel"},
                    "heater_power_w": {"type": "number", "x-bhms-unit": "W"},
                    "settled": {"type": "boolean"},
                },
            }),
        )
        async def set_temperature(
            ctx,
            target_c: Range(15.0, 100.0, unit="Cel"),
            enable: bool = True,
            wait_settled: bool = True,
            timeout_s: Range(0.1, 8.0, unit="s") = 4.0,
        ) -> dict[str, Any]:
            await mb.write_register(0, round(target_c * 100))
            await mb.write_register(1, 1)
            await mb.write_coil(0, enable)
            deadline = asyncio.get_running_loop().time() + timeout_s
            while wait_settled and asyncio.get_running_loop().time() < deadline:
                regs = await mb.read_input_registers(0, 6)
                t_cur = struct.unpack(">h", struct.pack(">H", regs[0]))[0] / 100.0
                if abs(t_cur - target_c) <= 0.5:
                    break
                await asyncio.sleep(0.05)
            regs = await mb.read_input_registers(0, 6)
            t_cur = struct.unpack(">h", struct.pack(">H", regs[0]))[0] / 100.0
            pwr = regs[2] / 10.0
            return {
                "setpoint_c": round(target_c, 2),
                "sample_c": round(t_cur, 2),
                "heater_power_w": round(pwr, 2),
                "settled": abs(t_cur - target_c) <= 0.6,
            }

        @dev.action(
            effect="reversible",
            idempotency="idempotent",
            requires_lease=True,
            resources=["reactor-1/heater"],
            max_duration_ms=2000,
            output=Schema({
                "type": "object",
                "additionalProperties": False,
                "required": ["fan_pct"],
                "properties": {"fan_pct": {"type": "number", "x-bhms-unit": "%"}},
            }),
        )
        async def set_cooling(ctx, fan_pct: Range(0.0, 100.0, unit="%")) -> dict[str, Any]:
            await mb.write_register(2, round(fan_pct * 10))
            return {"fan_pct": round(fan_pct, 1)}

        return srv

    async def _build_smu_server(self) -> DeviceServer:
        assert self.scpi_driver is not None
        scpi = self.scpi_driver
        srv = DeviceServer("smu-srv", store=None, policy=_gw_upstream_policy())
        dev = srv.device(
            "keithley-sim",
            name="SCPI Source-Measure Unit",
            capabilities=["io.bhms.smu.v1"],
            tags=["simulator"],
            resources=["keithley-sim/channel"],
        )

        @dev.property(schema={"type": "string"}, evidence="simulated")
        async def idn(challenge: str | None = None) -> str:
            return (await scpi.idn()).strip()

        @dev.property(schema={"type": "boolean"}, evidence="simulated")
        async def output_enabled(challenge: str | None = None) -> bool:
            return (await scpi.query("OUTP?")).strip() == "1"

        @dev.property(unit="Ohm", evidence="simulated")
        async def resistance_ohm(challenge: str | None = None) -> float:
            # This simulator can report resistance passively. Never energize an output on a property read.
            return round(float((await scpi.query("MEAS:RES?")).strip()), 3)

        @dev.action(
            effect="reversible",
            idempotency="idempotent",
            requires_lease=True,
            resources=["keithley-sim/channel"],
            max_duration_ms=2500,
            output=Schema({
                "type": "object",
                "additionalProperties": False,
                "required": ["resistance_ohm", "current_a", "voltage_v", "scpi_err"],
                "properties": {
                    "resistance_ohm": {"type": "number", "x-bhms-unit": "Ohm"},
                    "current_a": {"type": "number", "x-bhms-unit": "A"},
                    "voltage_v": {"type": "number", "x-bhms-unit": "V"},
                    "scpi_err": {"type": "string"},
                },
            }),
        )
        async def measure_resistance(
            ctx,
            source_v: Range(0.1, 10.0, unit="V") = 1.0,
            curr_limit_a: Range(0.001, 0.2, unit="A") = 0.05,
        ) -> dict[str, Any]:
            await scpi.write(f"SOUR:VOLT {source_v}")
            await scpi.write(f"SOUR:CURR:LIM {curr_limit_a}")
            was_on = (await scpi.query("OUTP?")).strip() == "1"
            try:
                if not was_on:
                    await scpi.write("OUTP ON")
                r_ohm = float((await scpi.query("MEAS:RES?")).strip())
                i_a = float((await scpi.query("MEAS:CURR?")).strip())
                v_v = float((await scpi.query("MEAS:VOLT?")).strip())
                err = (await scpi.query("SYST:ERR?")).strip()
            finally:
                if not was_on:
                    await scpi.write("OUTP OFF")
            return {
                "resistance_ohm": round(r_ohm, 3),
                "current_a": round(i_a, 7),
                "voltage_v": round(v_v, 5),
                "scpi_err": err,
            }

        @dev.action(
            effect="reversible",
            idempotency="idempotent",
            requires_lease=True,
            resources=["keithley-sim/channel"],
            max_duration_ms=1500,
            output=Schema({
                "type": "object",
                "additionalProperties": False,
                "required": ["output_enabled"],
                "properties": {"output_enabled": {"type": "boolean"}},
            }),
        )
        async def set_output(ctx, enabled: bool) -> dict[str, Any]:
            await scpi.write(f"OUTP {'ON' if enabled else 'OFF'}")
            return {"output_enabled": (await scpi.query("OUTP?")).strip() == "1"}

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
        stream_origin_ns = time.monotonic_ns()

        # ---------------- 1. lab/microscope-1 (CANopen stage + thin-lens optics + SHT31)
        scope = srv.device(
            "microscope-1",
            name="CANopen Optical Microscope",
            capabilities=["io.bhms.microscope.v1", "io.bhms.camera.v1"],
            tags=["simulator"],
            resources=["microscope-1/stage", "microscope-1/optics"],
        )
        scope.stream("camera_live", media_type="image/png", description="Brightfield optical PNG frames")

        @scope.property(unit="um", evidence="simulated")
        async def x_um(challenge: str | None = None) -> float:
            raw = await can_drv.sdo_read_u32(0x6064)
            return round(struct.unpack("<i", struct.pack("<I", raw))[0] / 10.0, 2)

        @scope.property(unit="um", evidence="simulated")
        async def y_um(challenge: str | None = None) -> float:
            raw = await can_drv.sdo_read_u32(0x6065)
            return round(struct.unpack("<i", struct.pack("<I", raw))[0] / 10.0, 2)

        @scope.property(unit="um", evidence="simulated")
        async def z_um(challenge: str | None = None) -> float:
            raw = await can_drv.sdo_read_u32(0x6066)
            return round(struct.unpack("<i", struct.pack("<I", raw))[0] / 10.0, 2)

        @scope.property(unit="1", evidence="simulated")
        async def objective_x(challenge: str | None = None) -> int:
            return self.microscope.objective_x

        @scope.property(unit="1", evidence="simulated")
        async def sharpness(challenge: str | None = None) -> float:
            return round(self.microscope.last_focus_metric, 2)

        @scope.property(unit="Cel", evidence="simulated", description="Chamber temp read over I2C SHT31 + CRC-8")
        async def chamber_temp_c(challenge: str | None = None) -> float:
            raw = await sht31_drv.read_register(0x24, 6)
            t_c, _ = SHT31Chip.decode_frame(raw)
            return round(t_c, 2)

        @scope.property(unit="%", evidence="simulated", description="Chamber RH% read over I2C SHT31 + CRC-8")
        async def chamber_rh_pct(challenge: str | None = None) -> float:
            raw = await sht31_drv.read_register(0x24, 6)
            _, rh = SHT31Chip.decode_frame(raw)
            return round(rh, 1)

        @scope.action(
            effect="reversible",
            idempotency="idempotent",
            requires_lease=True,
            resources=["microscope-1/stage"],
            max_duration_ms=4000,
            output=Schema({
                "type": "object",
                "additionalProperties": False,
                "required": ["x_um", "y_um", "z_um", "target_reached"],
                "properties": {
                    "x_um": {"type": "number", "x-bhms-unit": "um"},
                    "y_um": {"type": "number", "x-bhms-unit": "um"},
                    "z_um": {"type": "number", "x-bhms-unit": "um"},
                    "target_reached": {"type": "boolean"},
                },
            }),
        )
        async def move_stage(
            ctx,
            x_um: Range(-4500.0, 4500.0, unit="um", nullable=True) = None,
            y_um: Range(-4500.0, 4500.0, unit="um", nullable=True) = None,
            z_um: Range(-500.0, 500.0, unit="um", nullable=True) = None,
        ) -> dict[str, Any]:
            if x_um is not None:
                c = struct.unpack("<I", struct.pack("<i", round(x_um * 10)))[0]
                await can_drv.sdo_write_u32(0x607A, 0, c)
            if y_um is not None:
                c = struct.unpack("<I", struct.pack("<i", round(y_um * 10)))[0]
                await can_drv.sdo_write_u32(0x607B, 0, c)
            if z_um is not None:
                c = struct.unpack("<I", struct.pack("<i", round(z_um * 10)))[0]
                await can_drv.sdo_write_u32(0x607C, 0, c)
            deadline = asyncio.get_running_loop().time() + 1.8
            reached = False
            while asyncio.get_running_loop().time() < deadline:
                sw = await can_drv.sdo_read_u32(0x6041)
                if sw & 0x0400:
                    reached = True
                    break
                await asyncio.sleep(0.025)
            rx = struct.unpack("<i", struct.pack("<I", await can_drv.sdo_read_u32(0x6064)))[0] / 10.0
            ry = struct.unpack("<i", struct.pack("<I", await can_drv.sdo_read_u32(0x6065)))[0] / 10.0
            rz = struct.unpack("<i", struct.pack("<I", await can_drv.sdo_read_u32(0x6066)))[0] / 10.0
            return {"x_um": round(rx, 2), "y_um": round(ry, 2), "z_um": round(rz, 2), "target_reached": reached}

        @scope.action(
            effect="reversible",
            idempotency="idempotent",
            requires_lease=True,
            resources=["microscope-1/optics"],
            max_duration_ms=2000,
            output=Schema({
                "type": "object",
                "additionalProperties": False,
                "required": ["objective_x", "exposure_ms", "led_pct"],
                "properties": {
                    "objective_x": {"type": "integer", "x-bhms-unit": "1"},
                    "exposure_ms": {"type": "number", "x-bhms-unit": "ms"},
                    "led_pct": {"type": "number", "x-bhms-unit": "%"},
                },
            }),
        )
        async def set_optics(
            ctx,
            objective_x: Schema({"type": ["integer", "null"], "enum": [4, 10, 20, 40, None], "x-bhms-unit": "1"}) = None,
            exposure_ms: Range(1.0, 2000.0, unit="ms", nullable=True) = None,
            led_pct: Range(0.0, 100.0, unit="%", nullable=True) = None,
        ) -> dict[str, Any]:
            self.microscope.set_optics(objective_x=objective_x, exposure_ms=exposure_ms, led_pct=led_pct)
            return {
                "objective_x": self.microscope.objective_x,
                "exposure_ms": self.microscope.exposure_ms,
                "led_pct": self.microscope.led_pct,
            }

        @scope.action(
            effect="none",
            idempotency="idempotent",
            max_duration_ms=3000,
            output=Schema({
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "blobId",
                    "mediaType",
                    "byteLength",
                    "width_px",
                    "height_px",
                    "sharpness",
                    "mean_counts",
                    "objective_x",
                    "stage_z_um",
                ],
                "properties": {
                    "blobId": {"type": "string"},
                    "mediaType": {"type": "string"},
                    "byteLength": {"type": "integer", "x-bhms-unit": "By"},
                    "width_px": {"type": "integer", "x-bhms-unit": "1"},
                    "height_px": {"type": "integer", "x-bhms-unit": "1"},
                    "sharpness": {"type": "number", "x-bhms-unit": "1"},
                    "mean_counts": {"type": "number", "x-bhms-unit": "1"},
                    "objective_x": {"type": "integer", "x-bhms-unit": "1"},
                    "stage_z_um": {"type": "number", "x-bhms-unit": "um"},
                },
            }),
        )
        async def snap(ctx) -> dict[str, Any]:
            png, meta = self.microscope.capture_frame()
            blob = srv.blobs.write(png, "image/png")
            await srv.streams.push("microscope-1", "camera_live", png, media_type="image/png",
                                   pts_ns=time.monotonic_ns() - stream_origin_ns)
            return {
                "blobId": blob["blobId"],
                "mediaType": "image/png",
                "byteLength": len(png),
                "width_px": meta["width_px"],
                "height_px": meta["height_px"],
                "sharpness": meta["sharpness"],
                "mean_counts": meta["mean_counts"],
                "objective_x": meta["objective_x"],
                "stage_z_um": meta["stage_z_um"],
            }

        # ---------------- 2. lab/pump-1 (Hagen-Poiseuille + BMP280 & INA219 over I2C)
        pump_dev = srv.device(
            "pump-1",
            name="I2C Syringe Fluidics Pump",
            capabilities=["io.bhms.fluidics.v1"],
            tags=["simulator"],
            resources=["pump-1/plunger"],
        )

        @pump_dev.property(unit="uL", evidence="simulated")
        async def reservoir_ul(challenge: str | None = None) -> float:
            return round(self.pump.reservoir_ul, 2)

        @pump_dev.property(unit="uL", evidence="simulated")
        async def dispensed_total_ul(challenge: str | None = None) -> float:
            return round(self.pump.dispensed_total_ul, 2)

        @pump_dev.property(unit="kPa", evidence="simulated", description="Line pressure via I2C BMP280 NVM compensation")
        async def line_pressure_kpa(challenge: str | None = None) -> float:
            calib = await bmp_drv.read_register(0x88, 24)
            burst = await bmp_drv.read_register(0xF7, 6)
            adc_p = (burst[0] << 12) | (burst[1] << 4) | (burst[2] >> 4)
            adc_t = (burst[3] << 12) | (burst[4] << 4) | (burst[5] >> 4)
            press_pa, _ = BMP280Chip.compensate(adc_p, adc_t, calib)
            return round(press_pa / 1000.0, 3)

        @pump_dev.property(unit="mA", evidence="simulated", description="Pump rail current via I2C INA219")
        async def motor_current_ma(challenge: str | None = None) -> float:
            raw = await ina_drv.read_register(0x04, 2)
            return float(struct.unpack(">h", raw)[0])

        @pump_dev.property(schema={"type": "boolean"}, evidence="simulated")
        async def primed(challenge: str | None = None) -> bool:
            return self.pump.primed

        @pump_dev.action(
            effect="reversible",
            idempotency="idempotent",
            requires_lease=True,
            resources=["pump-1/plunger"],
            max_duration_ms=2500,
            output=Schema({
                "type": "object",
                "additionalProperties": False,
                "required": ["primed", "reservoir_ul", "line_pressure_kpa"],
                "properties": {
                    "primed": {"type": "boolean"},
                    "reservoir_ul": {"type": "number", "x-bhms-unit": "uL"},
                    "line_pressure_kpa": {"type": "number", "x-bhms-unit": "kPa"},
                },
            }),
        )
        async def prime(ctx) -> dict[str, Any]:
            return self.pump.prime()

        @pump_dev.action(
            effect="irreversible",
            idempotency="relative",
            requires_lease=True,
            resources=["pump-1/plunger"],
            max_duration_ms=4000,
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
            volume_ul: Range(0.5, 250.0, unit="uL"),
            rate_ul_s: Range(1.0, 100.0, unit="uL/s") = 25.0,
        ) -> dict[str, Any]:
            try:
                return self.pump.dispense(volume_ul, rate_ul_s=rate_ul_s)
            except Exception as exc:
                raise DeviceFault(
                    str(exc),
                    effect="unknown",
                    hint="Check line clog and BMP280 line_pressure_kpa",
                ) from exc

        @pump_dev.action(
            effect="irreversible",
            idempotency="relative",
            requires_lease=True,
            resources=["pump-1/plunger"],
            max_duration_ms=4000,
            output=Schema({
                "type": "object",
                "additionalProperties": False,
                "required": ["purged_ul", "reservoir_ul"],
                "properties": {
                    "purged_ul": {"type": "number", "x-bhms-unit": "uL"},
                    "reservoir_ul": {"type": "number", "x-bhms-unit": "uL"},
                },
            }),
        )
        async def purge(ctx, volume_ul: Range(10.0, 500.0, unit="uL") = 100.0) -> dict[str, Any]:
            return self.pump.purge(volume_ul)

        # ---------------- 3. lab/interlock-1 (MCP23017 + INA219 + SHT31)
        ilock = srv.device(
            "interlock-1",
            name="I2C Safety Interlock & Power Bus",
            capabilities=["io.bhms.safety.v1"],
            tags=["simulator"],
            resources=["interlock-1/bus"],
        )

        async def _read_gpio_a() -> int:
            return (await mcp_drv.read_register(MCP23017Chip.GPIOA, 1))[0]

        @ilock.property(schema={"type": "boolean"}, evidence="simulated")
        async def safe_for_laser(challenge: str | None = None) -> bool:
            a = await _read_gpio_a()
            return bool(
                (a & MCP23017Chip.BIT_DOOR_CLOSED)
                and (a & MCP23017Chip.BIT_KEYSWITCH_ARMED)
                and not (a & MCP23017Chip.BIT_LEAK_FAULT)
                and (a & MCP23017Chip.BIT_ESTOP_HEALTHY)
                and (a & MCP23017Chip.BIT_EXTRACTOR_OK)
            )

        @ilock.property(schema={"type": "boolean"}, evidence="simulated")
        async def door_closed(challenge: str | None = None) -> bool:
            return bool((await _read_gpio_a()) & MCP23017Chip.BIT_DOOR_CLOSED)

        @ilock.property(schema={"type": "boolean"}, evidence="simulated")
        async def keyswitch_armed(challenge: str | None = None) -> bool:
            return bool((await _read_gpio_a()) & MCP23017Chip.BIT_KEYSWITCH_ARMED)

        @ilock.property(schema={"type": "boolean"}, evidence="simulated")
        async def leak_detected(challenge: str | None = None) -> bool:
            return bool((await _read_gpio_a()) & MCP23017Chip.BIT_LEAK_FAULT)

        @ilock.property(schema={"type": "boolean"}, evidence="simulated")
        async def estop_healthy(challenge: str | None = None) -> bool:
            return bool((await _read_gpio_a()) & MCP23017Chip.BIT_ESTOP_HEALTHY)

        @ilock.property(unit="V", evidence="simulated")
        async def rail_voltage_v(challenge: str | None = None) -> float:
            raw = struct.unpack(">H", await ina_drv.read_register(0x02, 2))[0]
            return round(((raw >> 3) * 4) / 1000.0, 3)

        @ilock.property(unit="mA", evidence="simulated")
        async def rail_current_ma(challenge: str | None = None) -> float:
            raw = await ina_drv.read_register(0x04, 2)
            return float(struct.unpack(">h", raw)[0])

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
            a = await _read_gpio_a()
            safe = bool(
                (a & MCP23017Chip.BIT_DOOR_CLOSED)
                and (a & MCP23017Chip.BIT_KEYSWITCH_ARMED)
                and not (a & MCP23017Chip.BIT_LEAK_FAULT)
                and (a & MCP23017Chip.BIT_ESTOP_HEALTHY)
                and (a & MCP23017Chip.BIT_EXTRACTOR_OK)
            )
            if open_shutter and not safe:
                raise DeviceFault(
                    "Cannot open laser shutter: MCP23017 safety interlock open",
                    effect="none",
                    proof="MCP23017 GPIOA hardware interlock lines unsafe",
                    hint="Verify door_closed, estop_healthy, keyswitch_armed, no leak",
                )
            cur_b = (await mcp_drv.read_register(MCP23017Chip.OLATB, 1))[0]
            nxt_b = (cur_b | MCP23017Chip.OUT_LASER_SHUTTER) if open_shutter else (cur_b & ~MCP23017Chip.OUT_LASER_SHUTTER)
            await mcp_drv.write_register(MCP23017Chip.OLATB, bytes([nxt_b]))
            return {"shutter_open": bool(nxt_b & MCP23017Chip.OUT_LASER_SHUTTER), "safe_for_laser": safe}

        # ---------------- 4. lab/laser-1 (MCP23017 hardware-interlocked ablation laser)
        laser = srv.device(
            "laser-1",
            name="UV Ablation Trim Laser",
            capabilities=["io.bhms.laser.v1"],
            tags=["simulator"],
            resources=["laser-1/emitter"],
        )

        @laser.property(unit="1", evidence="simulated")
        async def pulses_fired(challenge: str | None = None) -> int:
            return self.dut.pulses_fired

        @laser.property(unit="mJ", evidence="simulated")
        async def total_energy_mj(challenge: str | None = None) -> float:
            return round(self.dut.total_energy_mj, 3)

        @laser.property(schema={"type": "boolean"}, evidence="simulated")
        async def shutter_open(challenge: str | None = None) -> bool:
            latb = (await mcp_drv.read_register(MCP23017Chip.OLATB, 1))[0]
            return bool(latb & MCP23017Chip.OUT_LASER_SHUTTER)

        @laser.action(
            effect="hazardous",
            idempotency="relative",
            requires_lease=True,
            resources=["laser-1/emitter"],
            max_duration_ms=3000,
            output=Schema({
                "type": "object",
                "additionalProperties": False,
                "required": ["pulse_index", "energy_mj", "coupling", "delta_ohm", "post_ohm"],
                "properties": {
                    "pulse_index": {"type": "number", "x-bhms-unit": "1"},
                    "energy_mj": {"type": "number", "x-bhms-unit": "mJ"},
                    "coupling": {"type": "number", "x-bhms-unit": "1"},
                    "delta_ohm": {"type": "number", "x-bhms-unit": "Ohm"},
                    "post_ohm": {"type": "number", "x-bhms-unit": "Ohm"},
                },
            }),
        )
        async def fire_trim_pulse(ctx, energy_mj: Range(0.2, 40.0, unit="mJ")) -> dict[str, Any]:
            gpio_a = (await mcp_drv.read_register(MCP23017Chip.GPIOA, 1))[0]
            safe = bool(
                (gpio_a & MCP23017Chip.BIT_DOOR_CLOSED)
                and (gpio_a & MCP23017Chip.BIT_KEYSWITCH_ARMED)
                and not (gpio_a & MCP23017Chip.BIT_LEAK_FAULT)
                and (gpio_a & MCP23017Chip.BIT_ESTOP_HEALTHY)
                and (gpio_a & MCP23017Chip.BIT_EXTRACTOR_OK)
            )
            _, _, z_um = self.stage_node.position_um()
            try:
                return self.dut.fire_pulse(energy_mj=energy_mj, stage_z_um=z_um, safe_interlock=safe)
            except InterlockFaultError as exc:
                raise DeviceFault(
                    str(exc),
                    effect="none",
                    proof="MCP23017 GPIOA interlock check blocked firing prior to pulse emission",
                    hint="Hardware safety interlock open; clear fault and verify lab/interlock-1",
                ) from exc

        return srv

    async def __aenter__(self) -> "HiFiLabCell":
        try:
            state_dir = self.work_dir / "gw_state"
            state_dir.mkdir(parents=True, exist_ok=True)

            # 1. Start wire servers (Modbus TCP & SCPI TCP)
            mb_port = await self.modbus_server.start()
            scpi_port = await self.scpi_server.start()

            # 2. Connect real chip / bus / socket drivers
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

            # 3. Build & start Python DeviceServers
            self.thermal_srv = await self._build_thermal_server()
            self.smu_srv = await self._build_smu_server()
            self.lab_srv = await self._build_lab_server()
            await self.thermal_srv.start()
            await self.smu_srv.start()
            await self.lab_srv.start()

            # 4. Write gateway TOML config (mounting real C sim_arm, C sim_bench, Node TS carousel if enabled)
            upstreams_toml = ""
            expected = {
                "thermal/reactor-1",
                "smu/keithley-sim",
                "lab/microscope-1",
                "lab/pump-1",
                "lab/interlock-1",
                "lab/laser-1",
            }
            if self.include_subprocesses:
                if not self.sim_arm.is_file() or not self.sim_bench.is_file() or not TS_CAROUSEL.is_file():
                    raise FileNotFoundError("Missing compiled sim_arm, sim_bench, or carousel_server.mjs")
                fifo = self.work_dir / "arm_ctl"
                if fifo.exists():
                    fifo.unlink()
                os.mkfifo(fifo)
                self.fifo_path = fifo
                self.ctl_fd = os.open(fifo, os.O_RDWR | os.O_NONBLOCK)
                upstreams_toml = f"""
[[upstream]]
name = "arm"
type = "compact"
port = "spawn:{self.sim_arm} --epoch {state_dir / 'arm.epoch'} --ctl {fifo}"
sidecar = "{ARM_SIDECAR}"
reply_timeout_ms = 350
hello_timeout_ms = 1000

[[upstream]]
name = "mcu"
type = "compact"
port = "spawn:{self.sim_bench} --epoch {state_dir / 'mcu.epoch'}"
sidecar = "{BENCH_SIDECAR}"
reply_timeout_ms = 350
hello_timeout_ms = 1000

[[upstream]]
name = "carousel"
stdio = "node {TS_CAROUSEL} --memory"
"""
                expected |= {"arm/bhms-arm", "mcu/bench-rig", "carousel/carousel-1"}

            cfg_path = self.work_dir / "hifi_gateway.toml"
            cfg_path.write_text(
                f"""
[gateway]
id = "hifi-physical-ai-cell"
state_dir = "{state_dir}"
connect_wait_ms = 10000
upstream_timeout_ms = 10000
trust_same_uid = false
max_blob_bytes = 4194304
max_concurrent_streams = 16
instructions = "High-Fidelity Multi-Runtime Physical AI Lab Cell."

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
  "invoke:mcu/*/*",
  "invoke:carousel/*/*",
  "invoke:thermal/*/*",
  "invoke:smu/*/*",
  "invoke:lab/microscope-1/*",
  "invoke:lab/interlock-1/*",
  "invoke:lab/laser-1/*",
  "invoke:lab/laser-1/fire_trim_pulse",
  "invoke:lab/pump-1/prime",
  "invoke:lab/pump-1/dispense",
  "stop"
]
bounds = {{ "lab/pump-1/dispense" = {{ volume_ul = {{ maximum = 250 }} }}, "lab/laser-1/fire_trim_pulse" = {{ energy_mj = {{ maximum = 40.0 }} }} }}
budgets = [{{ id = "reagent", action = "lab/pump-1/dispense", quantity = "/volume_ul", unit = "uL", total = 400, windowMs = 3600000 }}]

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
            thermal_srv = self.thermal_srv
            smu_srv = self.smu_srv
            lab_srv = self.lab_srv
            assert thermal_srv is not None and smu_srv is not None and lab_srv is not None

            inproc_upstreams = (
                UpstreamConfig(name="thermal", connector=lambda s=thermal_srv: connect_in_process(s.rpc)),  # type: ignore[arg-type]
                UpstreamConfig(name="smu", connector=lambda s=smu_srv: connect_in_process(s.rpc)),          # type: ignore[arg-type]
                UpstreamConfig(name="lab", connector=lambda s=lab_srv: connect_in_process(s.rpc)),          # type: ignore[arg-type]
            )
            cfg = GatewayConfig(
                **{
                    k: getattr(base_cfg, k)
                    for k in GatewayConfig.__dataclass_fields__
                    if k != "upstreams"
                },
                upstreams=base_cfg.upstreams + inproc_upstreams,
            )

            self.gateway = Gateway(cfg)
            await self.gateway.start()
            ws_listener = await self.gateway.listen("ws://127.0.0.1:0")
            http_listener = await self.gateway.listen("http://127.0.0.1:0/bhms")
            octet_listener = await self.gateway.listen_http_octet("http://127.0.0.1:0")

            self.ws_url = f"ws://127.0.0.1:{ws_listener.address[1]}"
            self.http_url = f"http://127.0.0.1:{http_listener.address[1]}/bhms"
            self.octet_url = f"http://127.0.0.1:{octet_listener.address[1]}"

            for _ in range(160):
                if expected.issubset(set(self.gateway.catalog)) and all(
                    up.available for up in self.gateway.upstreams.values()
                ):
                    break
                await asyncio.sleep(0.05)
            if not expected.issubset(set(self.gateway.catalog)):
                raise RuntimeError(f"Gateway catalog missing devices: {expected - set(self.gateway.catalog)}")
            ok = await self.gateway.wait_validated(timeout=15.0)
            if not ok:
                raise RuntimeError("Gateway failed conformance self-validation across mounted upstreams")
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
