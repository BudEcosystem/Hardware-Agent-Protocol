"""Deterministic verification of chip, bus, wire-protocol, physics, and 9-device Gateway emulators."""

from __future__ import annotations

import asyncio
import base64
import struct
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[3]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from bhms.bridges.core import AgentBridge
from bhms.client.client import Client
from bhms.drivers.bus import I2CDriver
from bhms.drivers.instruments import CANOpenDriver, SCPIDriver
from examples.bhms.hifi_lab.chips import (
    BMP280Chip,
    CANopenStageNode,
    INA219Chip,
    MCP23017Chip,
    SHT31Chip,
    VirtualI2CBus,
)
from examples.bhms.hifi_lab.hifi_cell import (
    DEFAULT_SIM_ARM,
    DEFAULT_SIM_BENCH,
    TOK_AGENT,
    TOK_OPERATOR,
    TS_CAROUSEL,
    HiFiLabCell,
)
from examples.bhms.hifi_lab.observer import SystemObserver
from examples.bhms.hifi_lab.optics_fluidics import (
    FluidicsPumpPhysics,
    OpticalMicroscopePhysics,
)
from examples.bhms.hifi_lab.wire_instruments import (
    InterlockFaultError,
    LaserTrimDutPhysics,
    ModbusTcpClient,
    ModbusTcpError,
    ModbusThermalServer,
    ScpiSmuServer,
    TcpByteChannel,
)


async def test_i2c_chips_crc8_bosch_compensation_and_bus_mutex():
    bus = VirtualI2CBus("i2c-1")
    sht = SHT31Chip(0x44, temp_c=31.25, rh_pct=52.0, noisy=False)
    ina = INA219Chip(0x40, bus_v=24.0, current_a=1.85)
    bmp = BMP280Chip(0x76, pressure_pa=118_450.0, temp_c=29.4)
    mcp = MCP23017Chip(0x20)
    for chip in (sht, ina, bmp, mcp):
        bus.attach(chip)

    backend = bus.make_backend()
    drv_sht = I2CDriver("i2c-1", 0x44, backend=backend, bus_lock=bus.lock)
    drv_ina = I2CDriver("i2c-1", 0x40, backend=backend, bus_lock=bus.lock)
    drv_bmp = I2CDriver("i2c-1", 0x76, backend=backend, bus_lock=bus.lock)
    drv_mcp = I2CDriver("i2c-1", 0x20, backend=backend, bus_lock=bus.lock)
    for d in (drv_sht, drv_ina, drv_bmp, drv_mcp):
        await d.connect()

    # SHT31 CRC-8 verification + corrupted frame check
    raw_sht = await drv_sht.read_register(0x24, 6)
    t_c, rh = SHT31Chip.decode_frame(raw_sht)
    assert abs(t_c - 31.25) < 0.02 and abs(rh - 52.0) < 0.05
    corrupted = bytearray(raw_sht)
    corrupted[2] ^= 0x01
    with pytest.raises(ValueError, match="CRC-8"):
        SHT31Chip.decode_frame(bytes(corrupted))

    # BMP280 NVM calibration + 20-bit burst inversion accuracy
    assert (await drv_bmp.read_register(0xD0, 1)) == b"\x58"
    calib = await drv_bmp.read_register(0x88, 24)
    burst = await drv_bmp.read_register(0xF7, 6)
    adc_p = (burst[0] << 12) | (burst[1] << 4) | (burst[2] >> 4)
    adc_t = (burst[3] << 12) | (burst[4] << 4) | (burst[5] >> 4)
    p_pa, bt_c = BMP280Chip.compensate(adc_p, adc_t, calib)
    assert abs(p_pa - 118_450.0) < 3.0 and abs(bt_c - 29.4) < 0.05

    # INA219 voltage + current
    v_raw = struct.unpack(">H", await drv_ina.read_register(0x02, 2))[0]
    i_raw = struct.unpack(">h", await drv_ina.read_register(0x04, 2))[0]
    assert abs(((v_raw >> 3) * 4) / 1000.0 - 24.0) < 0.02
    assert abs(i_raw - 1850) <= 1

    # MCP23017 interlock lines + NACK on absent address
    assert mcp.is_safe_for_laser() is True
    mcp.set_interlock(door_closed=False)
    assert mcp.is_safe_for_laser() is False
    drv_missing = I2CDriver("i2c-1", 0x55, backend=backend, bus_lock=bus.lock)
    await drv_missing.connect()
    with pytest.raises(OSError, match="NACK"):
        await drv_missing.read_register(0x00, 1)

    # Concurrent bus storm must preserve max_concurrency == 1
    await asyncio.gather(
        *[drv_sht.read_register(0x24, 6) for _ in range(8)],
        *[drv_bmp.read_register(0xF7, 6) for _ in range(8)],
    )
    assert bus.max_concurrency == 1 and bus.transactions >= 20


async def test_canopen_stage_and_thin_lens_defocus_optics():
    stage = CANopenStageNode(node_id=3, speed_um_s=1500.0, accel_um_s2=6000.0)
    drv = CANOpenDriver("can0", node_id=3, exchange_fn=stage.exchange)
    await drv.connect()

    # Out-of-range SDO write aborts cleanly
    rx_id, rx_data = await stage.exchange(0x603, struct.pack("<BHBi", 0x23, 0x607C, 0, 90_000))
    assert rx_id == 0x583 and rx_data[0] == 0x80

    # Command move to z_true = 42 um
    optics = OpticalMicroscopePhysics(stage, z_true_um=42.0)
    samples: dict[float, float] = {}
    for z in (-80.0, 0.0, 42.0, 120.0):
        await drv.sdo_write_u32(0x607C, 0, struct.unpack("<I", struct.pack("<i", round(z * 10)))[0])
        stage.step_immediate()
        png, meta = optics.capture_frame()
        assert png.startswith(b"\x89PNG\r\n\x1a\n")
        samples[z] = meta["sharpness"]

    assert samples[42.0] > samples[0.0] * 1.4
    assert samples[42.0] > samples[-80.0] * 1.8
    assert samples[42.0] > samples[120.0] * 1.8


async def test_modbus_tcp_thermal_ode_and_scpi_smu_laser_trim():
    ina = INA219Chip(0x40)
    mb_srv = ModbusThermalServer(ina219=ina, time_scale=25.0)
    mb_port = await mb_srv.start()
    mb_cli = ModbusTcpClient("127.0.0.1", mb_port)
    await mb_cli.connect()
    try:
        await mb_cli.write_register(0, 4500)  # 45.00 C
        await mb_cli.write_register(1, 1)     # PID_AUTO
        await mb_cli.write_coil(0, True)      # heater enable
        for _ in range(40):
            mb_srv.step_dt(0.5)
        regs = await mb_cli.read_input_registers(0, 6)
        t_sample = struct.unpack(">h", struct.pack(">H", regs[0]))[0] / 100.0
        assert 43.0 <= t_sample <= 47.0
        assert ina.current_a > 0.4

        with pytest.raises(ModbusTcpError) as exc_info:
            await mb_cli.write_register(99, 123)
        assert exc_info.value.exception_code == 0x02
    finally:
        await mb_cli.close()
        await mb_srv.close()

    dut = LaserTrimDutPhysics(initial_ohm=860.0, target_ohm=1000.0, best_z_um=42.0)
    scpi_srv = ScpiSmuServer(dut)
    scpi_port = await scpi_srv.start()
    chan = TcpByteChannel("127.0.0.1", scpi_port)
    scpi = SCPIDriver(f"TCPIP::127.0.0.1::{scpi_port}::SOCKET", channel=chan)
    await scpi.connect()
    try:
        assert "SMU-2450-SIM" in (await scpi.idn())
        await scpi.write("OUTP ON")
        r0 = float((await scpi.query("MEAS:RES?")).strip())
        assert abs(r0 - 860.0) < 1.0

        with pytest.raises(InterlockFaultError):
            dut.fire_pulse(energy_mj=5.0, stage_z_um=42.0, safe_interlock=False)

        # Iterative trim to 1000 +- 5 Ohm
        for _ in range(12):
            r_now = float((await scpi.query("MEAS:RES?")).strip())
            if r_now >= 996.0:
                break
            e_mj = min(12.0, max(0.3, (1000.0 - r_now) / 7.5))
            dut.fire_pulse(energy_mj=e_mj, stage_z_um=42.0, safe_interlock=True)
        r_final = float((await scpi.query("MEAS:RES?")).strip())
        assert 990.0 <= r_final <= 1012.0
    finally:
        await scpi.disconnect()
        await scpi_srv.close()


async def test_fluidics_pump_coupled_bmp280_and_overpressure():
    bmp = BMP280Chip(0x76)
    ina = INA219Chip(0x40)
    pump = FluidicsPumpPhysics(bmp280=bmp, ina219=ina)
    p = pump.prime()
    assert p["primed"] is True
    d = pump.dispense(40.0, rate_ul_s=30.0)
    assert 39.5 <= d["dispensed_ul"] <= 40.5 and d["peak_pressure_kpa"] > 110.0

    pump.clog_factor = 4.0
    with pytest.raises(RuntimeError, match="Overpressure"):
        pump.dispense(20.0, rate_ul_s=60.0)


@pytest.mark.asyncio
async def test_full_9_device_hifi_cell_gateway_and_observer(tmp_path: Path):
    include_subs = DEFAULT_SIM_ARM.is_file() and DEFAULT_SIM_BENCH.is_file() and TS_CAROUSEL.is_file()
    async with HiFiLabCell(tmp_path, include_subprocesses=include_subs) as cell:
        obs = SystemObserver(cell, operator_token=TOK_OPERATOR)
        await obs.start()
        try:
            async with await Client.connect(cell.ws_url, token=TOK_AGENT) as agent:
                devices = {d.device_id: d async for d in agent.iter_devices()}
                assert {
                    "thermal/reactor-1",
                    "smu/keithley-sim",
                    "lab/microscope-1",
                    "lab/pump-1",
                    "lab/interlock-1",
                    "lab/laser-1",
                }.issubset(devices)
                if include_subs:
                    assert {"arm/bhms-arm", "mcu/bench-rig", "carousel/carousel-1"}.issubset(devices)

                bridge = AgentBridge(agent, session_lease_tool=True, stream_tools=True)
                try:
                    # 1. Microscope move + multimodal snap via AgentBridge
                    r1 = await bridge.call("bhms_invoke", {
                        "device_id": "lab/microscope-1",
                        "action": "move_stage",
                        "arguments": {"z_um": 42.0},
                    })
                    assert not r1.is_error, r1.error
                    snap = await bridge.call("bhms_invoke", {
                        "device_id": "lab/microscope-1",
                        "action": "snap",
                        "arguments": {},
                    })
                    assert not snap.is_error and len(snap.images) == 1
                    assert base64.b64decode(snap.images[0][0]).startswith(b"\x89PNG\r\n\x1a\n")

                    # 2. Fluidics BMP280 read + dispense + RBAC purge refusal
                    pres = await bridge.call("bhms_read", {"device_id": "lab/pump-1", "property": "line_pressure_kpa"})
                    assert not pres.is_error and pres.data["observation"]["value"] > 95.0

                    denied = await bridge.call("bhms_invoke", {
                        "device_id": "lab/pump-1",
                        "action": "purge",
                        "arguments": {"volume_ul": 50.0},
                    })
                    assert denied.is_error and denied.error["bhmsCode"] == "UNAUTHORIZED"

                    # 3. Interlock blocks laser when door open -> known DEVICE_FAULT (mayHaveActed=False) -> passes once closed
                    cell.mcp23017.set_interlock(door_closed=False)
                    blocked = await bridge.call("bhms_invoke", {
                        "device_id": "lab/laser-1",
                        "action": "fire_trim_pulse",
                        "arguments": {"energy_mj": 2.0},
                    })
                    assert blocked.is_error and blocked.failed
                    assert blocked.data["operation"]["error"]["bhmsCode"] == "DEVICE_FAULT"
                    assert blocked.data["operation"]["error"]["mayHaveActed"] is False

                    cell.mcp23017.set_interlock(door_closed=True)
                    ok_pulse = await bridge.call("bhms_invoke", {
                        "device_id": "lab/laser-1",
                        "action": "fire_trim_pulse",
                        "arguments": {"energy_mj": 2.0},
                    })
                    assert not ok_pulse.is_error, ok_pulse.error

                    # 4. Topology exclusivity conflict check & C/TS cross-runtime invocations
                    if include_subs:
                        held = await bridge.call(
                            "bhms_lease",
                            {"operation": "acquire", "resources": ["lab/microscope-1/stage"]},
                        )
                        assert not held.is_error, held.error
                        with pytest.raises(Exception) as lease_err:
                            await agent.leases_acquire(["arm/bhms-arm/joints"], 3000, wait_ms=0)
                        assert lease_err.value.bhms_code == "LEASE_CONFLICT"  # type: ignore[attr-defined]
                        rel = await bridge.call("bhms_lease", {"operation": "release"})
                        assert not rel.is_error, rel.error

                        # Exercise TS carousel, C sim_bench, and C sim_arm
                        rot = await bridge.call(
                            "bhms_invoke",
                            {"device_id": "carousel/carousel-1", "action": "rotate", "arguments": {"slot": 2}},
                        )
                        assert not rot.is_error, rot.error

                        bench = await bridge.call(
                            "bhms_invoke",
                            {"device_id": "mcu/bench-rig", "action": "set_level", "arguments": {"value": 1}},
                        )
                        assert not bench.is_error, bench.error

                        en_arm = await bridge.call(
                            "bhms_invoke",
                            {"device_id": "arm/bhms-arm", "action": "enable", "arguments": {}},
                        )
                        assert not en_arm.is_error, en_arm.error
                        mv_arm = await bridge.call(
                            "bhms_invoke",
                            {
                                "device_id": "arm/bhms-arm",
                                "action": "move_joints",
                                "arguments": {
                                    "base_yaw": 10.0,
                                    "shoulder_pitch": 15.0,
                                    "elbow_pitch": 25.0,
                                    "wrist_pitch": 0.0,
                                    "wrist_roll": 0.0,
                                    "speed_pct": 50,
                                },
                            },
                        )
                        assert not mv_arm.is_error, mv_arm.error
                finally:
                    await bridge.aclose()

            await asyncio.sleep(0.05)
            snap_end = obs.snapshot_wires("post-test")
            assert snap_end["i2c"]["transactions"] >= 3
            assert snap_end["i2c"]["max_concurrency"] == 1
            assert snap_end["canopen"]["sdo_frames"] >= 5
            assert snap_end["optics_frames"] == 1
        finally:
            await obs.close()


@pytest.mark.parametrize("sign", [-1, 1])
def test_simulated_encoder_stops_at_the_target_when_a_step_crosses_it(monkeypatch, sign):
    from types import SimpleNamespace

    from examples.bhms.hifi_lab import chips

    now = 0.0
    monkeypatch.setattr(chips, "time", SimpleNamespace(monotonic=lambda: now))
    stage = CANopenStageNode()
    stage.target_counts[2] = sign
    now += .01  # one integration step would travel 2.4 counts
    assert stage.position_um()[2] == sign * 0.1
    assert stage.vel_counts_s[2] == 0 and stage.od[(0x6041, 0)] & 0x0400


async def test_feedback_focus_from_projected_pngs(tmp_path):
    from examples.bhms.hifi_lab.focus_experiment import simulate

    result = await simulate(tmp_path, -26.5, full_cell=False)
    assert result["verified"], result["focus_um"]
    assert result["observationEvidence"] == "simulated"
    assert result["challengedReads"] == 40
    assert len({s["sha256"] for s in result["samples"]}) == 34
    assert result["trace"][-1] == "bhms_lease"
